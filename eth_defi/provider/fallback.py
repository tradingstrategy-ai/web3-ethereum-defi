"""JSON-RPC provider fallback and redundancy mechanisms.

- See :py:class:`FallbackProvider`
"""

import enum
import logging
import random
import time
from collections import Counter, defaultdict
from contextvars import ContextVar
from dataclasses import dataclass
from pprint import pformat
from typing import Any, cast

from requests.exceptions import HTTPError
from web3 import Web3
from web3.types import RPCEndpoint, RPCResponse

from eth_defi.event_reader.fast_json_rpc import get_last_headers
from eth_defi.middleware import DEFAULT_RETRYABLE_EXCEPTIONS, DEFAULT_RETRYABLE_HTTP_STATUS_CODES, DEFAULT_RETRYABLE_RPC_ERROR_CODES, ProbablyNodeHasNoBlock, SomeCrappyRPCProviderException, is_retryable_http_exception
from eth_defi.provider.named import BaseNamedProvider, NamedProvider, get_provider_name
from eth_defi.provider.rpc_failure import classify_rpc_failure
from eth_defi.provider.rpcdb import RPCOperationRecorder, RPCRequestStats, normalise_rpc_error
from eth_defi.rpc_url import register_rpc_url
from eth_defi.utils import get_url_domain

logger = logging.getLogger(__name__)


class ExtraValueError(ValueError):
    """A ValueError that is used to signal that the RPC response was not valid.

    Add extra debugging.
    """

    def __init__(self, *args, **kwargs):  # real signature unknown
        self.extra_help = kwargs.pop("extra_help", "")
        super().__init__(*args, **kwargs)

    def __repr__(self):
        return f"{super().__repr__()}\n{self.extra_help}"


class FallbackStrategy(enum.Enum):
    """Different supported fallback strategies."""

    #: Automatically switch to the next provider on an error
    #:
    cycle_on_error = "cycle_on_error"


def _check_provider_middlewares_compat(provider):
    """Check if provider has conflicting retry middleware.

    Retry is handled via ExceptionRetryConfiguration on provider.
    """
    if hasattr(provider, "exception_retry_configuration") and provider.exception_retry_configuration is not None:
        msg = f"Provider {get_provider_name(provider)} {type(provider)} has exception_retry_configuration enabled. This may interfere with FallbackProvider's retry logic. Make sure you disable it before using FallbackProvider."
        logger.warning(msg)
        raise AssertionError(msg)


def _is_tac_provider_madness(error_json_payload: dict) -> bool:
    """F**king RPC providers and their shit"""
    # TAC WTF
    if error_json_payload:
        if "reason: call rate limit exhausted" in str(error_json_payload):
            # Uses HTTP 200 to throttle, not behaving sane
            return True

    return False


class ChainIdMismatch(Exception):
    """Raised when a fallback provider returns a different chain ID after switching.

    This typically happens when an RPC endpoint is misconfigured or its
    backend temporarily routes requests to the wrong chain after an outage.
    """


class ProviderNotAvailable(ChainIdMismatch):
    """Raised when a provider cannot answer chain ID verification.

    This is a recoverable switchover condition when other fallback providers
    are available. It subclasses :py:class:`ChainIdMismatch` for backwards
    compatibility with callers that treat failed chain ID verification as a
    rejected provider selection.
    """


@dataclass(frozen=True, slots=True)
class FallbackRetryConfiguration:
    """Bound selected fallback retries for one optional contract call.

    :py:class:`EncodedCall` uses this context-local configuration while probing
    optional Solidity methods. It preserves the caller's retry budget without
    placing Python exception classes in a JSON-RPC transaction payload.

    :param retry_exceptions:
        Exception classes which remain retryable despite ``ignore_error``.
    :param retries:
        Maximum number of fallback retries after the initial request.
    :param sleep:
        Seconds to wait before each selected retry.
    """

    #: Exception classes which remain retryable despite ``ignore_error``.
    retry_exceptions: tuple[type[Exception], ...]

    #: Maximum number of fallback retries after the initial request.
    retries: int

    #: Seconds to wait before each selected retry.
    sleep: float


class FallbackProvider(BaseNamedProvider):
    """Fault-tolerance for JSON-RPC requests with multiple providers.

    Fall back to the next provider on the list if a JSON-RPC request fails.
    Contains build-in retry logic in round-robin manner.
    We will also recover from situations when we suspect the node does not
    have the block data we are asking yet (but should have shorty).

    See also

    - :py:func:`eth_defi.middlware.exception_retry_middleware`

    - :py:func:`eth_defi.middlware.ProbablyNodeHasNoBlock`

    .. note::

        :py:class:`FallbackProvider` does not call any middlewares installed on the providers themselves.
    """

    def __init__(
        self,
        providers: list[NamedProvider],
        strategy=FallbackStrategy.cycle_on_error,
        retryable_exceptions=DEFAULT_RETRYABLE_EXCEPTIONS,
        retryable_status_codes=DEFAULT_RETRYABLE_HTTP_STATUS_CODES,
        retryable_rpc_error_codes=DEFAULT_RETRYABLE_RPC_ERROR_CODES,
        sleep: float = 5.0,
        backoff: float = 1.6,
        retries: int = 6,
        state_missing_switch_over_delay: float = 12.0,
        switchover_noisiness=logging.WARNING,
        rpc_request_stats: RPCRequestStats | RPCOperationRecorder | None = None,
    ):
        """
        :param providers:
            List of provider we cycle through.

        :param strategy:
            What is the strategy to deal with errors.

            Currently on cycling supported.

        :param retryable_exceptions:
            List of exceptions we can retry.

        :param retryable_status_codes:
            List of HTTP status codes we can retry.

        :param retryable_rpc_error_codes:
            List of GoEthereum error codes we can retry.

        :param sleep:
            Seconds between retries.

        :param backoff:
            Multiplier to increase sleep.

        :param retries:
            How many retries we attempt before giving up.

        :param switchover_noisiness:
            How loud we are about switchover issues.

        :param state_missing_switch_over_delay:
            If we encounter state missing condition at node, what is the minimum time (seconds) we wait before trying to switch to next node.

            See code comments for details.

        """

        super().__init__()

        #: Context-local retry configuration supplied by :py:meth:`EncodedCall.call`.
        #:
        #: Keeping Python exception classes out of the transaction payload prevents
        #: Web3 from serialising them to JSON-RPC.
        self.retry_configuration_context: ContextVar[FallbackRetryConfiguration | None] = ContextVar("fallback_retry_configuration", default=None)

        self.providers = providers

        #: Optional physical request accounting accumulator.
        self.rpc_request_stats = rpc_request_stats

        #: Provider domains cached before any request attempts.
        #:
        #: Custom Web3 providers are not required to expose ``endpoint_uri``.
        #: Keep them usable when accounting is disabled and attribute any later
        #: attached accounting to a stable, credential-free fallback label.
        self.rpc_provider_domains: dict[int, str] = {}
        for provider in providers:
            endpoint_uri = getattr(provider, "endpoint_uri", None)
            if isinstance(endpoint_uri, str):
                register_rpc_url(endpoint_uri)
            try:
                provider_domain = get_url_domain(str(endpoint_uri)) if endpoint_uri else None
            except (TypeError, ValueError):
                provider_domain = None
            self.rpc_provider_domains[id(provider)] = provider_domain or "unknown"

        # Use compatibility function instead of direct assertion
        for provider in providers:
            _check_provider_middlewares_compat(provider)

        #: Currently active provider
        self.currently_active_provider = 0

        self.strategy = strategy

        self.retryable_exceptions = retryable_exceptions
        self.retryable_status_codes = retryable_status_codes
        self.retryable_rpc_error_codes = retryable_rpc_error_codes
        self.sleep = sleep
        self.backoff = backoff
        self.retries = retries

        #: provider number -> API name -> call count mappings.
        # This tracks completed API requests.
        self.api_call_counts = defaultdict(Counter)

        #: provider number-> api method name -> retry counts dict
        self.api_retry_counts = defaultdict(Counter)

        self.retry_count = 0
        self.switchover_noisiness = switchover_noisiness

        # Wait 12 seconds for block missing errors
        self.state_missing_switch_over_delay = 12.0

        #: Expected chain ID, captured from the first successful ``eth_chainId``
        #: response.  Used to verify that a provider switch did not land us on
        #: a different chain.
        self.expected_chain_id: int | None = None

    def set_rpc_request_stats(self, stats: RPCRequestStats | RPCOperationRecorder | None) -> None:
        """Attach or detach a request accumulator on a cached provider.

        Subprocess readers reuse one Web3 connection for several jobs. They
        swap a fresh task-local accumulator in before each job and detach it in
        ``finally`` so a later task cannot mutate an already-returned object.

        :param stats:
            Task/phase accumulator or fixed-label recorder, or ``None`` to disable
            accounting. Each mutable provider connection belongs to one worker;
            concurrent workers may share the underlying locked accumulator.
        """

        assert stats is None or isinstance(stats, (RPCRequestStats, RPCOperationRecorder)), f"Expected request accumulator, operation recorder or None, got {type(stats)}"
        self.rpc_request_stats = stats

    def _get_rpc_provider_domain(self, provider: NamedProvider) -> str:
        """Return the cached domain for a concrete provider.

        :param provider:
            Provider handling the physical request.

        :return:
            Hostname with an optional non-default port.
        """

        return self.rpc_provider_domains[id(provider)]

    def _record_rpc_call(self, provider: NamedProvider, method: str, params: Any = None) -> None:
        """Record one attempt at the boundary that also sees retries.

        Pass arguments to an opted-in metadata profile so it can count the
        selector of the physical request. Verification calls have no selector.

        :param provider: Physical endpoint selected for this attempt.
        :param method: JSON-RPC method name.
        :param params: Optional request arguments, never stored by the recorder.
        :return: None. Both counters refer to the same physical attempt.
        """

        if self.rpc_request_stats is not None:
            self.rpc_request_stats.record_call(self._get_rpc_provider_domain(provider), method, params=params)

    def _record_rpc_error(self, provider: NamedProvider, error: BaseException | dict[str, Any]) -> None:
        """Record one physical request failure when enabled."""

        if self.rpc_request_stats is not None:
            error_code, error_message = normalise_rpc_error(error)
            self.rpc_request_stats.record_error(self._get_rpc_provider_domain(provider), error_code, error_message)

    def __repr__(self):
        names = [get_provider_name(p) for p in self.providers]
        return f"<Fallback provider {', '.join(names)}>"

    def verify_providers(self):
        """Check that all providers return the same chain ID.

        Call this at startup to detect misconfigured RPC endpoints before any
        trading logic runs. Providers that do not answer during startup are
        left in the fallback rotation, because their availability can be
        transient and runtime switching verifies chain ID before selecting
        them.

        :raises ChainIdMismatch:
            If responding providers return different chain IDs, or if no
            provider can be reached at all.
        """
        if len(self.providers) < 2:
            return

        results: dict[str, int] = {}
        unavailable: dict[str, Exception] = {}
        for provider in self.providers:
            name = get_provider_name(provider)
            if name in results or name in unavailable:
                # Same endpoint appears multiple times, skip duplicate
                continue
            try:
                chain_id = self._fetch_chain_id_from_provider(provider)
            except Exception as e:
                unavailable[name] = e
                # Log the redacted provider name + classified failure mode only.
                # The raw exception can embed the full upstream RPC URL (API key in
                # path/query), so it is not logged; get_provider_name(name) and the
                # failure mode carry the actionable signal without the leak.
                logger.warning(
                    "Provider %s did not respond to eth_chainId during startup verification, keeping it in fallback rotation: failure_mode=%s",
                    name,
                    classify_rpc_failure(e).value,
                )
                continue
            results[name] = chain_id

        if not results:
            # Name each provider's redacted name + failure mode so an
            # all-providers-down startup (e.g. every archive endpoint rate
            # limited) is obvious, without leaking the raw URL/key from the
            # exception text.
            detail = ", ".join(f"{name}: failure_mode={classify_rpc_failure(exc).value}" for name, exc in unavailable.items())
            raise ChainIdMismatch(f"No RPC providers responded to eth_chainId during startup verification: {detail}")

        chain_ids = set(results.values())
        if len(chain_ids) > 1:
            detail = ", ".join(f"{name}={cid}" for name, cid in results.items())
            raise ChainIdMismatch(f"RPC providers are connected to different chains: {detail}. All providers must be on the same network.")

        # Pre-populate expected_chain_id for runtime switch checks
        if chain_ids:
            self.expected_chain_id = chain_ids.pop()
            logger.info(
                "Verified %d/%d RPC providers on chain ID %d",
                len(results),
                len(results) + len(unavailable),
                self.expected_chain_id,
            )

    @property
    def endpoint_uri(self):
        """Return the active node URI endpoint.

        For :py:class:`HTTPProvider` compatibility.
        """
        return self.get_active_provider().endpoint_uri

    def has_multiple_providers(self) -> bool:
        """Have we configured multiple providers"""
        return len(self.providers) >= 2

    def reset_switch(self):
        """Reset the provider switch to the first provider.

        - Assume we have main provider and more expensive backup providers
        - Try to switch back to the main provider if we have switched away due to a temporary error
        - Used in batch scan tasks
        """

        provider = self.get_active_provider()
        old_provider_name = get_provider_name(provider)
        self.currently_active_provider = 0
        new_provider_name = get_provider_name(self.get_active_provider())

        if old_provider_name != new_provider_name:
            logger.log(self.switchover_noisiness, "Reset switch toggled for RPC providers %s -> %s\n", old_provider_name, new_provider_name)

    def _fetch_chain_id_from_provider(self, provider: NamedProvider) -> int:
        """Call ``eth_chainId`` directly on a provider, bypassing middleware caches.

        :return:
            The chain ID as an integer.

        :raises Exception:
            If the RPC call fails or returns an empty result.
        """
        self._record_rpc_call(provider, "eth_chainId")
        error_recorded = False
        try:
            resp = provider.make_request("eth_chainId", [])
            error_payload = resp.get("error")
            if error_payload:
                self._record_rpc_error(provider, error_payload)
                error_recorded = True
            result = resp.get("result")
            if not result:
                name = get_provider_name(provider)
                raise ValueError(f"Provider {name} returned empty eth_chainId response: {resp}")
            return int(result, 16)
        except Exception as e:
            if not error_recorded:
                self._record_rpc_error(provider, e)
            raise

    def switch_provider(self, log_level: int = None, randomise=False, cause: str = "<not specified>"):
        """Switch to next available provider.

        After switching, verifies that the new provider returns the same
        ``eth_chainId`` as the previously observed value. Providers that cannot
        answer the verification call are skipped when other alternatives are
        available. Providers that answer with a different chain ID are rejected.

        :param log_level:
            Logging level to be verbose about the switch over

        :param randomise:
            If set switch to a random provider instead of cycling.
        """
        provider_count = len(self.providers)
        if provider_count <= 1:
            self.switch_to_provider_index(self.currently_active_provider, log_level=log_level, cause=cause)
            return

        old_index = self.currently_active_provider
        if randomise:
            candidate_indexes = [idx for idx in range(provider_count) if idx != old_index]
            random.shuffle(candidate_indexes)
        else:
            candidate_indexes = [(old_index + offset) % provider_count for offset in range(1, provider_count)]

        last_unavailable: ProviderNotAvailable | None = None
        for new_index in candidate_indexes:
            try:
                self.switch_to_provider_index(new_index, log_level=log_level, cause=cause)
                return
            except ProviderNotAvailable as e:
                last_unavailable = e
                continue

        if last_unavailable is not None:
            provider = self.get_active_provider()
            logger.warning(
                "No alternative RPC provider could be verified during switchover from %s; keeping current provider. Last verification failure: %s",
                get_provider_name(provider),
                last_unavailable,
            )

    def switch_to_provider_index(self, new_index: int, log_level: int = None, cause: str = "<not specified>"):
        """Switch to a specific provider by index, with the same verification as :py:meth:`switch_provider`.

        Use this when you need to deterministically select one upstream (e.g. to
        fail a chain over to a known-good single node) rather than cycling or
        randomising. Like :py:meth:`switch_provider`, after switching it verifies
        the new provider returns the expected ``eth_chainId`` and rolls back to the
        previous provider (raising :py:class:`ChainIdMismatch`) if it does not, so
        a misconfigured or mis-routing endpoint cannot be silently selected.

        :param new_index:
            Index into :py:attr:`providers` to switch to.

        :param log_level:
            Logging level to be verbose about the switch over.

        :param cause:
            Human-readable reason for the switch, logged for diagnostics.

        :raises ChainIdMismatch:
            If the new provider reports a different chain ID than expected.

        :raises ProviderNotAvailable:
            If the new provider cannot answer ``eth_chainId`` verification.
        """
        assert 0 <= new_index < len(self.providers), f"Provider index {new_index} out of range for {len(self.providers)} providers"

        provider = self.get_active_provider()
        old_provider_name = get_provider_name(provider)
        old_index = self.currently_active_provider

        # Capture expected chain ID from the current provider if not yet known
        if self.expected_chain_id is None:
            try:
                self.expected_chain_id = self._fetch_chain_id_from_provider(provider)
            except Exception as e:
                logger.warning("Could not capture initial chain ID from %s: %s", old_provider_name, e)

        self.currently_active_provider = new_index

        new_provider = self.get_active_provider()
        new_provider_name = get_provider_name(new_provider)

        if log_level is None:
            log_level = self.switchover_noisiness

        if old_provider_name != new_provider_name:
            # Verify the new provider is on the same chain
            if self.expected_chain_id is not None:
                try:
                    new_chain_id = self._fetch_chain_id_from_provider(new_provider)
                except Exception as e:
                    self.currently_active_provider = old_index
                    logger.warning("Keeping provider %s: new provider %s failed eth_chainId: %s", old_provider_name, new_provider_name, e)
                    raise ProviderNotAvailable(f"Provider {new_provider_name} could not be verified (eth_chainId failed: {e}). Kept {old_provider_name}.") from e
                if new_chain_id != self.expected_chain_id:
                    self.currently_active_provider = old_index
                    raise ChainIdMismatch(f"Provider {new_provider_name} returned chain ID {new_chain_id}, but expected {self.expected_chain_id} (from {old_provider_name}). The RPC endpoint may be misconfigured or routing to the wrong chain.")

            logger.log(log_level, "Switched RPC providers %s -> %s, cause: %s\n", old_provider_name, new_provider_name, cause)
        else:
            logger.log(log_level, "No alternative RPC provider configured: %s, cannot switch, sleeping and hoping the issue resolves itself", old_provider_name)

    def get_active_provider(self) -> NamedProvider:
        """Get currently active provider.

        If this provider fails, we are automatically recycled to the next one.
        """
        try:
            return self.providers[self.currently_active_provider]
        except IndexError as e:
            raise IndexError(f"Currently active provider index {self.currently_active_provider} is out of range for configured providers {len(self.providers)}") from e

    def get_provider_context_for_log(self, provider: NamedProvider) -> dict[str, Any]:
        """Get provider diagnostics suitable for warning logs.

        The context includes Anvil launch metadata when the local Anvil
        provider has metadata copied by :py:func:`create_multi_provider_web3`.
        The metadata is registered by :py:func:`eth_defi.provider.anvil.launch_anvil`.
        Upstream RPC URLs are reduced to domains to avoid leaking API keys.

        :param provider:
            Provider that handled the failing JSON-RPC request.

        :return:
            Dictionary safe to include in logs.
        """

        chain_id = getattr(provider, "anvil_chain_id", None)
        if chain_id is None:
            chain_id = self.expected_chain_id

        context: dict[str, Any] = {
            "provider": get_provider_name(provider),
            "chain_id": chain_id,
        }

        upstream_rpc_urls = getattr(provider, "anvil_upstream_rpc_urls", ())
        if upstream_rpc_urls:
            context["anvil_upstream_rpc_providers"] = [get_url_domain(url) for url in upstream_rpc_urls]

        effective_fork_url = getattr(provider, "anvil_effective_fork_url", None)
        if effective_fork_url:
            context["anvil_effective_fork_provider"] = get_url_domain(effective_fork_url)

        fork_block_number = getattr(provider, "anvil_fork_block_number", None)
        if fork_block_number is not None:
            context["anvil_fork_block_number"] = fork_block_number

        return context

    def get_total_api_call_counts(self) -> dict[str, int]:
        """Get API call coubst across all providers"""
        total = Counter()
        for provider, count_dict in self.api_call_counts.items():
            for method, count in count_dict.items():
                total[method] += count
        return total

    def make_request(self, method: RPCEndpoint, params: Any) -> RPCResponse:
        """Make a request.

        - By default use the current active provider

        - If there are errors try cycle through providers and sleep
          between cycles until one provider works

        - ``ignore_error`` marks an expected call failure and disables retries.
          A context-local retry configuration can selectively re-enable matching
          transient exception classes with a bounded retry budget.
        """

        ignore_error = silent_error = False
        param_1 = params[0] if isinstance(params, (tuple, list)) and len(params) > 0 else None
        if param_1 and isinstance(param_1, dict):
            param_1 = param_1.copy()
            params = [param_1, *params[1:]]
            ignore_error = param_1.pop("ignore_error", False)
            silent_error = param_1.pop("silent_error", False)

        retry_configuration = self.retry_configuration_context.get()
        retry_exceptions: tuple[type[Exception], ...] = ()
        retries = self.retries
        current_sleep = self.sleep
        if ignore_error and retry_configuration is not None:
            retry_exceptions = retry_configuration.retry_exceptions
            retries = min(retry_configuration.retries, self.retries)
            current_sleep = retry_configuration.sleep

        for i in range(retries + 1):
            provider = self.get_active_provider()
            self._record_rpc_call(provider, str(method), params)
            error_recorded = False
            try:
                # Call the underlying provider
                resp_data = provider.make_request(method, params)

                # We need to manually raise the exception here,
                # likely was raised by Web3.py itself in pre-6.0 versions.
                # If this behavior is some legacy Web3.py behavior and not present anymore,
                # we should replace this with a custom exception.
                # Might be also related to EthereumTester only code paths.
                error_json_payload = resp_data.get("error")

                if error_json_payload:
                    self._record_rpc_error(provider, error_json_payload)
                    error_recorded = True

                if _is_tac_provider_madness(error_json_payload):
                    raise SomeCrappyRPCProviderException(str(error_json_payload))

                if error_json_payload:
                    # eth_defi.provider.fallback.ExtraValueError: {'code': -32090, 'message': 'Too many requests, reason: call rate limit exhausted, retry in 10s', 'data': {'trace_id': '442bbec5e0e72f6ead9472c52ee9ddb6'}}

                    # {'jsonrpc': '2.0', 'id': 23, 'error': {'code': -32003, 'message': 'nonce too low'}}
                    # This will trigger exception that will be handled by is_retryable_http_exception().
                    # We add extra error message payload to make the exception more understandable in common error situations,
                    # while still maintaining the compatibility with vanilla ValueError()
                    headers = get_last_headers()

                    raise ExtraValueError(
                        error_json_payload,
                        extra_help=f"Error in JSON-RPC response:\n{resp_data['error']}\nignore_error: {ignore_error}\nMethod: {method}\nParams: {pformat(params)}\nReply headers: {pformat(headers)}",
                    )

                _check_faulty_rpc_response(self, method, params, resp_data)

                # Track succeed API counts,
                # see test_fallback_single_fault
                self.api_call_counts[self.currently_active_provider][method] += 1

                return resp_data

            except Exception as e:
                if not error_recorded:
                    self._record_rpc_error(provider, e)
                # dRPC hack, as it is giving out it's custom error messages
                if isinstance(e, HTTPError):
                    if e.response is not None and e.response.status_code == 400:
                        # Likely '{"id":4,"jsonrpc":"2.0","error":{"message":"Can\'t route your request to suitable provider, if you specified certain providers revise the list","code":12}}'
                        # You need to de-select this RPC provider.
                        # We will log this as an error, but the is_retryable_http_exception() should try another provider
                        name = get_provider_name(provider)
                        logger.error("Provider %s: %s", name, e.response.text)

                if ignore_error:
                    if not retry_exceptions or not isinstance(e, retry_exceptions):
                        raise
                    retryable = True
                else:
                    retryable = is_retryable_http_exception(
                        e,
                        retryable_rpc_error_codes=self.retryable_rpc_error_codes,
                        retryable_status_codes=self.retryable_status_codes,
                        retryable_exceptions=self.retryable_exceptions,
                        method=method,
                        params=params,
                    )

                if retryable:
                    if self.has_multiple_providers():
                        self.switch_provider()

                    if i < retries:
                        # Black messes up string new lines here
                        # See https://github.com/psf/black/issues/1837
                        if logger.isEnabledFor(self.switchover_noisiness):
                            headers = get_last_headers()
                            provider_context = self.get_provider_context_for_log(provider)
                            logger.log(
                                self.switchover_noisiness,
                                "Encountered JSON-RPC retryable error %s\nWhen calling RPC method: %s%s\nProvider context: %s\nHeaders are: %s\nRetrying in %f seconds, retry #%d / %d",
                                e,
                                method,
                                params,
                                pformat(provider_context),
                                pformat(headers),
                                current_sleep,
                                i + 1,
                                retries,
                            )
                        time.sleep(current_sleep)
                        current_sleep *= self.backoff
                        self.retry_count += 1
                        self.api_retry_counts[self.currently_active_provider][method] += 1
                        continue
                    else:
                        raise  # Out of retries

                if not silent_error:
                    logger.debug("Will not retry, method %s, as not a retryable exception %s: %s, params %s", method, e.__class__, e, params)

                raise  # Not retryable exception

        raise AssertionError("Should never be reached")


def _check_faulty_rpc_response(
    provider: NamedProvider,
    method: str,
    params: list,
    resp_data: dict,
):
    """Raise an exception on certain bad result conditions.

    We cannot raise this exception during the result format phase,
    because we are outside the fallover logic.
    """

    # A special case of eth_call returning empty result.
    # This happens if you call a smart contract for a block number
    # for which the node does not yet have a data or is still processing data.
    # This happens often on low-quality RPC providers (Ankr)
    # that route your call between different nodes between subsequent calls and those nodes
    # see a different state of EVM.
    # Down the line, not in middleware stack, this would lead to BadFunctionCallOutput
    # output. We work around this by detecting this conditino in middleware
    # stack and trigger middleware fallover node switch if the condition is detected.
    #
    if method == "eth_call":
        # WTF? error
        # ***'code': -32000, 'message': 'state transitaion failed: inverted_index(v1-accounts.0-64.ef) at (0000000000000000000000000000000000000000, 5) returned value 0, but it out-of-bounds 100000000-5501010835. it may signal that .ef file is broke - can detect by `erigon seg integrity --check=InvertedIndex`, or re-download files'***
        args, block_identifier = params
        if block_identifier != "latest":
            result = resp_data["result"]
            if result == "0x" or len(result) == 0:
                # eth_call returned empty response,
                # assume node does not have data yet,
                # switch to another node, wait some extra time
                # to ensure it gets blocks
                # current_sleep = max(self.state_missing_switch_over_delay, current_sleep)
                headers = get_last_headers()
                if block_identifier.startswith("0x"):
                    bi_str = int(block_identifier, 16)
                else:
                    bi_str = block_identifier
                name = get_provider_name(provider)

                raise ProbablyNodeHasNoBlock(f"Empty 0x response for a smart contract call on chain. Provider: {name} Node lacked state data when doing eth_call for block {bi_str}?\nLast response headers\n{pformat(headers)}")

    # BlockNotFound exception gets applied only later with the formatters,
    # so we need to trigger fallover here.
    # LlamaNodes.com: web3.exceptions.BlockNotFound: Block with id: '0x2e4d582' not found.
    if method in (
        "eth_getBlockByNumber",
        "eth_getBlockByHash",
    ):
        block_identifier, *other_args = params
        result = resp_data["result"]
        if result in ("0x", None):
            # eth_call returned empty response,
            # assume node does not have data yet,
            # switch to another node, wait some extra time
            # to ensure it gets blocks
            # current_sleep = max(self.state_missing_switch_over_delay, current_sleep)
            headers = get_last_headers()
            name = get_provider_name(provider)
            raise ProbablyNodeHasNoBlock(f"Node did not have data for block {block_identifier} when calling {method}.\nProvider: {name}\nResponse headers are: {pformat(headers)}")


def get_fallback_provider(web3: Web3) -> FallbackProvider:
    """Get the fallback provider of a Wen3 instance.

    Can be nested in :py:class:`eth_defi.provider.mev_block.MEVBlockerProvider`.

    :param web3:
        Web3 instance

    :raise AssertionError:
        If there is no fallback provider available
    """
    provider = web3.provider
    if isinstance(provider, FallbackProvider):
        return cast(FallbackProvider, provider)

    # MEVBlockerProvider
    call_provider = getattr(provider, "call_provider", None)
    if call_provider:
        return cast(FallbackProvider, call_provider)

    raise AssertionError(f"Does not know how fallback provider is configured: {[provider]}")
