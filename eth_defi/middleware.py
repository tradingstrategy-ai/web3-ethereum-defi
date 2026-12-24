"""Web3 middleware.

Most are for dealing with JSON-RPC unreliability issues with retries.

- Taken from exception_retry_request.py from Web3.py

- Modified to support sleep and throttling

- Logs warnings to Python logging subsystem in the case there is need to retry

- See also :py:mod:`eth_defi.provider.broken_provider`.
"""

import logging
import time
from http.client import RemoteDisconnected
from pprint import pformat
from typing import Any, Callable, Collection, Counter, Optional, Tuple, Type, TypeAlias, Union

from eth_utils.toolz import assoc
from requests.exceptions import ChunkedEncodingError, ConnectionError, ContentDecodingError, HTTPError, Timeout, TooManyRedirects
from web3 import Web3
from web3._utils.transactions import get_buffered_gas_estimate
from web3.exceptions import BlockNotFound, Web3RPCError
from web3.middleware import Middleware
from web3.types import RPCEndpoint, RPCResponse

from eth_defi.compat import check_if_retry_on_failure_compat
from eth_defi.compat import exception_retry_middleware as compat_exception_retry_middleware
from eth_defi.tx import get_tx_broadcast_data

logger = logging.getLogger(__name__)


class SomeCrappyRPCProviderException(Exception):
    """Deal with non-standard RPC providers and whatever shitty logic they have invented for error codes"""


#: List of Web3 exceptions we know we should retry after some timeout
#:
#: For ``BlockNotFound`` see also :py:mod:`eth_defi.rpc.broken_provider`.
#:
DEFAULT_RETRYABLE_EXCEPTIONS: Tuple[BaseException] = (
    ConnectionError,
    HTTPError,
    Timeout,
    TooManyRedirects,
    # This happens when you ask web3.eth.block_number from Ankr,
    # but if you use it as `block_identifier` in the following call
    # it gives BlockNotFound. This is a problem with Ankr itself,
    # but we'll add it here just to work around this crappy provider
    # by default.
    BlockNotFound,
    # Spit out by LlamaNodes.
    #
    # Their server give invalid HTTP reply.
    #
    # requests.exceptions.ChunkedEncodingError: ("Connection broken: InvalidChunkLength(got length b'', 0 bytes read)", InvalidChunkLength(got length b'', 0 bytes read))
    #
    ChunkedEncodingError,
    # urllib3.exceptions.ProtocolError: ('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))
    RemoteDisconnected,
    SomeCrappyRPCProviderException,
    # Why in the world a node is serving us broken zstd encoding
    # ContentDecodingError
    # requests.exceptions.ContentDecodingError: ('Received response with content-encoding: zstd, but failed to decode it.', ZstdError('cannot use a decompressobj multiple times'))
    # Hyperliquid
    ContentDecodingError,
)

#: List of HTTP status codes we know we might want to retry after a timeout
#:
#: Taken from https://stackoverflow.com/a/72302017/315168
DEFAULT_RETRYABLE_HTTP_STATUS_CODES = (
    429,
    500,
    502,
    503,
    504,
    525,  # Returned by Alchemy - SSL handshake failed - cause unknown, internal Alchemy failure suspected https://http.dev/525
    520,  # Returned by Alchemy - CloudFlare: Unknown error
    410,  # happens on dRPC: requests.exceptions.HTTPError: 410 Client Error: Gone for url: https://lb.drpc.org/ogrpc?network=avalanche&dkey=xxx
    # dRPC error
    # requests.exceptions.HTTPError: 403 Client Error: Forbidden for url: https://lb.drpc.org/ogrpc?network=polygon&dkey=x/
    403,
    # 400 Client Error: Bad Request for url: https://lb.drpc.org/ogrpc?network=abstract&dkey=AiWA4TvYpkijvapnvFlyx_UuJsZmMjkR8JUBzoXPVSjK')
    # '{"id":4,"jsonrpc":"2.0","error":{"message":"Can\'t route your request to suitable provider, if you specified certain providers revise the list","code":12}}'
    400,
    # 401 Unauthorized - API key might be invalid/expired, but retry in case of transient issues
    401,
)

#: HTTP status codes that indicate potential API key/authentication issues
#: We retry these but log a warning to alert the user
AUTH_WARNING_HTTP_STATUS_CODES = (401, 403)

#: List of ValueError status codes we know we might want to retry after a timeout
#:
#: This is a self-managed list curated by pain.
#:
#: JSON-RPC error might be mapped to :py:class:`ValueError`
#: if nothing else is available.
#:
#: Example from Pokt Network:
#:
#: `ValueError: {'message': 'Internal JSON-RPC error.', 'code': -32603}`
#:
#: We assume this is a broken RPC node and Pokt will reroute the
#: the next retried request to some other node.
#:
#: See GoEthereum error codes https://github.com/ethereum/go-ethereum/blob/master/rpc/errors.go
#:
DEFAULT_RETRYABLE_RPC_ERROR_CODES = (
    # The node provider has corrupted database or something, GoEthereum
    # cannot handle gracefully.
    # F**ing Monad has repurposed this error code for "execution reverted"
    # ValueError: {'message': 'Internal JSON-RPC error.', 'code': -32603}
    # -32603,
    # ValueError: {'code': -32000, 'message': 'nonce too low'}.
    # Might happen when we are broadcasting multiple transactions through multiple RPC providers
    # using eth_sendRawTransaction
    # One provider has not yet seen a transaction broadcast through the other provider.
    # CRAP! -32000 is also Execution reverted on Alchemy.
    # -32000,
    # ValueError: {'code': -32003, 'message': 'nonce too low'}.
    # Anvil variant for nonce too low, same as above
    -32003,
    # Some error we are getting from LlamaNodes eth_getLogs RPC that we do not know what it is all about
    # {'code': -32043, 'message': 'Requested data is not available'}
    -32043,
    # eth_getLogs size limit exceeded for a provider
    # eth_getLogs disabled on some providers
    # https://github.com/bnb-chain/bsc/issues/1215
    # {'code': -32005, 'message': 'limit exceeded'}
    -32005,
    # Some JSON-RPC provider is buying nodes from allondes.com have have screwed it up
    # ValueError: {'code': -32701, 'message': 'Please specify address in your request or, to remove restrictions, order a dedicated full node here: https://www.allnodes.com/bnb/host'}
    -32701,
    # dRPC failure
    # ValueError: {'message': 'There are not enough CUPs left to cover the CU required for current request.', 'code': 42903}g
    42903,
    # Below happened very often with Polygon RPCs, both Alchemy and Quicknode got it
    # {'code': -32002, 'message': 'request timed out'}
    -32002,
    # Arbitrum on "latest" block
    # {'message': 'upstream does not have the requested block yet', 'code': -32603},
    # Polygon:
    # 'code': -32603, 'message': 'failsafe timeout policy exceeded on network-level after 12.1529531s: timeout exceeded'}.
    #
    -32603,
    # dRPC out of credit?
    # {'message': 'message: API key is not allowed to access blockchain, json-rpc code: -32052, rest code: 403', 'code': 0}
    -32052,
    # WTF dRPC
    # Plasma
    #  Provider lb.drpc.live: {"id":7,"jsonrpc":"2.0","error":{"message":"the method eth_blockNumber does not exist/is not available","code":-32601}}
    -32601,
)


#: Because Ethreum JSON-RPC API is horribly broken,
#: we also need to check for error messages besides error codes.
#:
#: See :py:data:`DEFAULT_RETRYABLE_RPC_ERROR_CODES`.
#:
DEFAULT_RETRYABLE_RPC_ERROR_MESSAGES = {
    # When broadcasting batch transactions, the RPC provider
    # has a load balancer that is not internally coherent
    "nonce too low",
    # Some random load balancer error?
    # https://github.com/MetaMask/metamask-extension/issues/7234
    "header not found",
    # Error from Alchemy
    # ValueError: {'code': -32000, 'message': 'execution aborted (timeout = 5s)'}
    "execution aborted (timeout = 5s)",
    # No idea about this one
    # Comes with dRPC
    # https://github.com/onflow/go-ethereum/blob/18406ff59b887a1d132f46068aa0bee2a9234bd7/core/state/reader.go#L303C6-L303C25
    # ValueError: {'message': 'empty reader set', 'code': -32000}
    "empty reader set",
    # dRPC Optimism failure
    #  {'message': 'Parse error', 'code': -32700}.,
    "Parse error",
    # Hyperliquid EVM WTF
    "Unexpected error (code=40000)",
    # Was -32003 error code until Monad messed this up
    "Internal JSON-RPC error",
    # Geth archive node or provider routing failure. The same request can
    # succeed through another provider that retains the requested state.
    # Observed on Arbitrum dRPC in CI on 2026-07-24.
    "missing trie node",
    # dRPC pruned-replica error, JSON-RPC code 4444:
    #
    #   {'code': 4444, 'message': 'pruned history unavailable: requested 21144431, earliest available 26288382'}
    #
    # dRPC (lb.drpc.live) balances each request across a pool of nodes, some
    # of them pruned full nodes that keep only recent state. An eth_call at an
    # old block that lands on one of those gets this error, which names the
    # block we requested and the oldest block that node still has. The next
    # request is routed afresh and usually reaches an archive node, so the
    # fallback provider retries it like the other load-balancer errors here.
    #
    # Matched by message, not by code: 4444 is a dRPC-specific code with no
    # standard meaning, and the message identifies the condition exactly.
    #
    # The multicall batcher has its own copy of this clue in
    # MULTICALL_RETRYABLE_MESSAGE_CLUES, because its eth_calls pass
    # ignore_error and so skip this retry list; see that entry for the full
    # analysis. Observed on Ethereum in CI run 40874580065 on 2026-10-29.
    "pruned history unavailable",
    # Other pruned nodes behind the same dRPC load balancer answer with their
    # client's own wording, JSON-RPC code -32000:
    #
    #   {'code': -32000, 'message': 'old data not available due to pruning: requested block 25598869, history is available from block 26275859'}
    #   {'code': -32000, 'message': 'historical state 53fbdd1696d27c777192488cadda5349d6eadb1acdb3336704b8c0df95179cd4 is not available'}
    #
    # Anvil forks fetch account state lazily through RPCProxy, which uses this
    # list to decide whether to try again. Without these entries the proxy
    # returned the error to Anvil, which failed the test with "failed to get
    # account". Observed on Ethereum and Arbitrum fork tests in trade-executor
    # CI run 46748796556 on 2026-12-01.
    "old data not available due to pruning",
    "historical state",
    # A load balancer or eRPC gateway refusing a block it thinks its upstream
    # nodes lack. Arbitrum sends it under -32603, already retried by code;
    # Goldsky's eRPC gateway sends it under -32014. Multicall eth_calls pass
    # ignore_error and skip this list, so MULTICALL_RETRYABLE_MESSAGE_CLUES
    # has its own copy. See issue #1885.
    "upstream does not have the requested block yet",
}

#: Ethereum JSON-RPC calls where the value never changes
#:
STATIC_CALL_LIST = ("eth_chainId",)


class ProbablyNodeHasNoBlock(Exception):
    """A special exception raised when we suspect JSON-RPC node does not yet have data for a block we asked.

    - Calling a contract on a block before contract was deployed

    - Calling a contract on a block where the node does not have the block data yet

    See :py:mod:`eth_defi.provider.fallback` for details.
    """


def is_retryable_http_exception(
    exc: Exception,
    retryable_exceptions: Tuple[BaseException] = DEFAULT_RETRYABLE_EXCEPTIONS,
    retryable_status_codes: Collection[int] = DEFAULT_RETRYABLE_HTTP_STATUS_CODES,
    retryable_rpc_error_codes: Collection[int] = DEFAULT_RETRYABLE_RPC_ERROR_CODES,
    retryable_rpc_error_messages: Collection[str] = DEFAULT_RETRYABLE_RPC_ERROR_MESSAGES,
    method: str | None = None,
    params: list | None = None,
):
    """Helper to check retryable errors from JSON-RPC calls.

    Retryable reasons are connection timeouts, API throttling and such.

    We support various kind of exceptions and HTTP status codes
    we know we can try.

    :param exc:
        Exception raised by :py:mod:`requests`
        or Web3 machinery.

    :param retryable_exceptions:
        Exception raised by :py:mod:`requests`
        or Web3 machinery.

    :param retryable_status_codes:
        HTTP status codes we can retry. E.g. 429 Too Many requests.

    :param retryable_rpc_error_messages:
        See :py:data:`DEFAULT_RETRYABLE_RPC_ERROR_MESSAGES`.

    :param method:
        JSON-RPC method name we called.

    :param params:
        Method args.

    """

    # Cannot retry mining the block with the same timestamp
    if method == "evm_mine":
        if len(params) >= 1:
            return False

    rpc_error = None
    if isinstance(exc, ValueError):
        # raise ValueError(response["error"])
        # ValueError: {'message': 'Internal JSON-RPC error.', 'code': -32603}
        if len(exc.args) > 0 and type(exc.args[0]) == dict:
            rpc_error = exc.args[0]
    elif isinstance(exc, Web3RPCError):
        rpc_response = getattr(exc, "rpc_response", None)
        if isinstance(rpc_response, dict):
            rpc_error = rpc_response.get("error")

    if rpc_error is not None:
        code = rpc_error.get("code")
        message = rpc_error.get("message", "")

        if code is None or type(code) != int:
            raise RuntimeError(f"Bad RPC error payload: {rpc_error} - {exc}")

        if code in retryable_rpc_error_codes:
            return True

        if message in retryable_rpc_error_messages:
            return True

        for string_check in retryable_rpc_error_messages:
            if string_check in message:
                # Some RPCs add their own crap to the error messages, so exact error
                # message matching does not seem to work
                return True

        return False

    if isinstance(exc, ProbablyNodeHasNoBlock):
        return True

    if isinstance(exc, HTTPError):
        status_code = exc.response.status_code
        if status_code in AUTH_WARNING_HTTP_STATUS_CODES:
            logger.warning(
                "RPC provider returned HTTP %s - this may indicate an invalid/expired API key or insufficient credits. Check your RPC provider configuration. URL: %s",
                status_code,
                exc.response.url if exc.response else "unknown",
            )
        return status_code in retryable_status_codes

    if isinstance(exc, retryable_exceptions):
        return True

    return False


def exception_retry_middleware(
    make_request: Callable[[RPCEndpoint, Any], RPCResponse],
    web3: "Web3",
    retryable_exceptions: Tuple[BaseException],
    retryable_status_codes: Collection[int],
    retryable_rpc_error_codes: Collection[int],
    retries: int = 10,
    sleep: float = 5.0,
    backoff: float = 1.6,
) -> Callable[[RPCEndpoint, Any], RPCResponse]:
    """
    Creates middleware that retries failed HTTP requests. Is a default
    middleware for HTTPProvider.

    MIGRATED: Now uses compat version for v6/v7 compatibility.

    See :py:func:`http_retry_request_with_sleep_middleware` for usage.

    """

    return compat_exception_retry_middleware(
        make_request,
        web3,
        retryable_exceptions,
        retryable_status_codes,
        retryable_rpc_error_codes,
        retries,
        sleep,
        backoff,
    )


def http_retry_request_with_sleep_middleware(
    make_request: Callable[[RPCEndpoint, Any], Any],
    web3: "Web3",
) -> Callable[[RPCEndpoint, Any], Any]:
    """A HTTP retry middleware with sleep and backoff.

    MIGRATED: In web3.py v7+, this function is deprecated in favor of
    ExceptionRetryConfiguration on the provider. However, for backwards
    compatibility, this function still works but may not be called if
    v7 provider retry configuration is used instead.

    If you want to customise timeouts, supported exceptions and such
    you can directly create your own middleware
    using :py:func:`exception_retry_middleware`.

    Usage:

    .. code-block::

        web3.middleware_onion.clear()
        web3.middleware_onion.inject(http_retry_request_with_sleep_middleware, layer=0)

    :param make_request:
        Part of middleware call signature

    :param web3:
        Part of middleware call signature

    :return:
        Web3.py middleware
    """

    return exception_retry_middleware(
        make_request,
        web3,
        retryable_exceptions=DEFAULT_RETRYABLE_EXCEPTIONS,
        retryable_status_codes=DEFAULT_RETRYABLE_HTTP_STATUS_CODES,
        retryable_rpc_error_codes=DEFAULT_RETRYABLE_RPC_ERROR_CODES,
    )


def configure_provider_retry(
    provider,
    retries: int = 10,
    backoff_factor: float = 0.5,
    retryable_exceptions: tuple = None,
):
    """Configure provider retry settings for web3.py v7+.

    This is the recommended way to configure retries in v7+.

    :param provider: HTTPProvider or AsyncHTTPProvider instance
    :param retries: Number of retries to attempt (default 10)
    :param backoff_factor: Initial delay multiplier (default 0.5)
    :param retryable_exceptions: Tuple of exceptions to retry on
    """
    if retryable_exceptions is None:
        # Map our custom exceptions to v7 defaults
        retryable_exceptions = (ConnectionError, HTTPError, Timeout)

    if hasattr(provider, "exception_retry_configuration"):
        from web3.providers.rpc.utils import ExceptionRetryConfiguration

        provider.exception_retry_configuration = ExceptionRetryConfiguration(
            errors=retryable_exceptions,
            retries=retries,
            backoff_factor=backoff_factor,
        )


def raise_on_revert_middleware(
    make_request: Callable[[RPCEndpoint, Any], Any],
    web3: "Web3",
) -> Callable[[RPCEndpoint, Any], Any]:
    """Automatically show the transaction revert reason in Python traceback.

    - Designed to make writing unit tests more productive

    - Transaction will already revert in `eth_estimateGas` call unless you have manually
      set the gas limit for your transaction

    - If a transaction fails, this middleware display its revert reason in Python exception message

    - Tested with Anvil testing backend

    - May interfere with :py:func:`http_retry_request_with_sleep_middleware`, others,
      so don't use in production

    .. code-block::

        from eth_defi.middleware import revert_reason_middleware

        # Fix the web3.py stock gas estimate middlware with smarted one
        web3.middleware_onion.replace("gas_estimate", revert_reason_aware_buffered_gas_estimate_middleware)

        # Now you check the revert reason as the following

    """

    def middleware(method: RPCEndpoint, params: Any) -> RPCResponse:
        if method == "eth_sendTransaction":
            transaction = params[0]
            if "gas" not in transaction:
                transaction = assoc(
                    transaction,
                    "gas",
                    hex(get_buffered_gas_estimate(web3, transaction)),
                )
                return make_request(method, [transaction])
        return make_request(method, params)

    return middleware


#
#
#
# Monkey patch
# https://github.com/ethereum/web3.py/issues/2936
#
#

from eth_utils.toolz import compose
from web3._utils.transactions import fill_nonce, fill_transaction_defaults
from web3.middleware.signing import format_transaction, gen_normalized_accounts


def construct_sign_and_send_raw_middleware_anvil(private_key_or_account) -> Middleware:
    """Capture transactions sign and send as raw transactions - v6/v7 compatible."""
    from eth_defi.compat import construct_sign_and_send_raw_middleware

    # Just use the compat version - it handles both v6 and v7
    return construct_sign_and_send_raw_middleware(private_key_or_account)
    # def construct_sign_and_send_raw_middleware_anvil(
    #     private_key_or_account,
    # ) -> Middleware:
    #     """Capture transactions sign and send as raw transactions
    #
    #     .. note ::
    #
    #         This is web3.py middleware that has been fixed for Anvil/other JSON-RPC compatibility.
    #
    #     Keyword arguments:
    #     private_key_or_account -- A single private key or a tuple,
    #     list or set of private keys. Keys can be any of the following formats:
    #       - An eth_account.LocalAccount object
    #       - An eth_keys.PrivateKey object
    #       - A raw private key as a hex string or byte string
    #     """
    #
    #     accounts = gen_normalized_accounts(private_key_or_account)
    #
    #     def sign_and_send_raw_middleware(make_request: Callable[[RPCEndpoint, Any], Any], w3: "Web3") -> Callable[[RPCEndpoint, Any], RPCResponse]:
    #         format_and_fill_tx = compose(format_transaction, fill_transaction_defaults(w3), fill_nonce(w3))
    #
    #         def middleware(method: RPCEndpoint, params: Any) -> RPCResponse:
    #             if method != "eth_sendTransaction":
    #                 return make_request(method, params)
    #             else:
    #                 transaction = format_and_fill_tx(params[0])
    #
    #             if "from" not in transaction:
    #                 return make_request(method, params)
    #             elif transaction.get("from") not in accounts:
    #                 return make_request(method, params)
    #
    #             account = accounts[transaction["from"]]
    #             signed_tx = account.sign_transaction(transaction)
    #             raw_tx = get_tx_broadcast_data(signed_tx)
    #             return make_request(RPCEndpoint("eth_sendRawTransaction"), [raw_tx.hex()])
    #
    #         return middleware

    return sign_and_send_raw_middleware


from web3.middleware import Web3Middleware


class StaticCallCacheMiddleware(Web3Middleware):
    """Cache JSON-RPC call values that never change.

    The cache is stored on the web3 instance itself, to allow sharing the cache
    between different JSON-RPC providers.
    """

    def __init__(self, w3):
        super().__init__(w3)
        self.w3 = w3

    def wrap_make_request(self, make_request):
        def middleware(method: RPCEndpoint, params: Any) -> RPCResponse:
            cache = getattr(self.w3, "static_call_cache", {})
            if method in STATIC_CALL_LIST:
                cached = cache.get(method)
                if cached:
                    return cached

            resp = make_request(method, params)
            cache[method] = resp
            self.w3.static_call_cache = cache
            return resp

        return middleware


static_call_cache_middleware = StaticCallCacheMiddleware


#: How long, in milliseconds, a send through :py:class:`AnvilSyncSendMiddleware`
#: waits for Anvil to mine the transaction before returning the hash anyway.
#:
#: An automined transaction is mined in about 15 ms. The bound only matters
#: when the transaction cannot be mined at once: automining is off, the fork
#: is on interval mining, there is a nonce gap, or a cold fork read is slow.
#: The caller then gets the hash as with a normal send and polls for the
#: receipt as before.
ANVIL_SYNC_SEND_TIMEOUT_MS = 1000

#: Receipt poll interval, in seconds, after an ``eth_sendTransaction`` in
#: :py:class:`AnvilSyncSendMiddleware`.
ANVIL_SYNC_SEND_POLL_SECONDS = 0.005

#: EIP-7966 error code for a transaction accepted but not mined within the timeout.
#: The error ``data`` carries the transaction hash.
EIP_7966_TIMEOUT_ERROR_CODE = 4


def _get_rpc_error(response_or_exception: RPCResponse | BaseException) -> dict | None:
    """Get the JSON-RPC error payload from a response or a raised provider error.

    The fallback provider raises error replies as ``ValueError(error_dict)``;
    a plain provider returns them in the response.
    """
    if isinstance(response_or_exception, BaseException):
        payload = response_or_exception.args[0] if response_or_exception.args else None
        return payload if isinstance(payload, dict) else None
    return response_or_exception.get("error")


class AnvilSyncSendMiddleware(Web3Middleware):
    """Return from a transaction send only once Anvil has mined the transaction.

    Anvil 1.8 automines asynchronously: ``eth_sendRawTransaction`` and
    ``eth_sendTransaction`` return the hash before the block exists, so the
    first receipt poll misses and every receipt wait sleeps one poll interval,
    one second in our confirmation helpers.

    - ``eth_sendRawTransaction`` goes through the EIP-7966
      ``eth_sendRawTransactionSync`` method, which Anvil answers with the
      receipt once the transaction is mined. The middleware returns the hash,
      as the plain method would.
    - ``eth_sendTransaction`` is sent as is, because Anvil's
      ``eth_sendTransactionSync`` takes no timeout and waits 30 s for a
      transaction that cannot be mined. The middleware then polls the receipt
      every :py:data:`ANVIL_SYNC_SEND_POLL_SECONDS` before returning.
    - Both wait at most :py:data:`ANVIL_SYNC_SEND_TIMEOUT_MS`, then return the
      hash, so tests that mine on demand keep working.
    - On an Anvil without the sync method, raw sends fall back to the plain
      method for the rest of the connection's life.
    - Other errors, such as a nonce or gas error, are passed through unchanged.

    Callers see no API change; their first receipt read succeeds.

    Installed by :py:func:`eth_defi.provider.multi_provider.create_multi_provider_web3`
    for Anvil connections only. It must be the innermost middleware, so that
    the signing middleware's ``eth_sendRawTransaction`` also goes through it.
    """

    def __init__(self, w3: Web3):
        super().__init__(w3)
        self.raw_sync_supported = True

    def wrap_make_request(self, make_request):
        def send_raw_sync(method: RPCEndpoint, params: Any) -> RPCResponse:
            try:
                response = make_request(RPCEndpoint("eth_sendRawTransactionSync"), [params[0], ANVIL_SYNC_SEND_TIMEOUT_MS])
                error = _get_rpc_error(response)
            except ValueError as e:
                error = _get_rpc_error(e)
                if error is None:
                    raise
                response = None

            if error is None:
                return {**response, "result": response["result"]["transactionHash"]}

            if error.get("code") == EIP_7966_TIMEOUT_ERROR_CODE and error.get("data"):
                # A raised error carries no request id. web3 requires the field
                # but only matches ids on persistent connections, not over HTTP.
                request_id = response.get("id", 0) if response is not None else 0
                return {"jsonrpc": "2.0", "id": request_id, "result": error["data"]}

            if error.get("code") == -32601:
                logger.info("Anvil does not support eth_sendRawTransactionSync, using %s", method)
                self.raw_sync_supported = False
                return make_request(method, params)

            if response is not None:
                return response
            raise ValueError(error)

        def send_and_wait(method: RPCEndpoint, params: Any) -> RPCResponse:
            response = make_request(method, params)
            tx_hash = response.get("result")
            if not tx_hash:
                return response
            deadline = time.monotonic() + ANVIL_SYNC_SEND_TIMEOUT_MS / 1000
            while time.monotonic() < deadline:
                if make_request(RPCEndpoint("eth_getTransactionReceipt"), [tx_hash]).get("result"):
                    break
                time.sleep(ANVIL_SYNC_SEND_POLL_SECONDS)
            return response

        def middleware(method: RPCEndpoint, params: Any) -> RPCResponse:
            if method == "eth_sendRawTransaction" and self.raw_sync_supported:
                return send_raw_sync(method, params)
            if method == "eth_sendTransaction":
                return send_and_wait(method, params)
            return make_request(method, params)

        return middleware
