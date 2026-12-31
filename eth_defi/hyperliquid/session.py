"""HTTP session management for Hyperliquid API.

This module provides session creation with retry logic and rate limiting
for Hyperliquid API requests.

Final vault-deposit observations can supply a monotonic deadline to use a
single bounded public read. That path requires the ``curl`` executable and
intentionally bypasses outage retries, proxy rotation and blocking rate limits.

Rate limiting is thread-safe using SQLite backend, so the session can be
shared across multiple threads when using ``joblib.Parallel`` or similar.

The :py:class:`HyperliquidSession` carries the API URL so that downstream
functions do not need a separate ``server_url`` argument.

Proxy support
-------------

When a :py:class:`~eth_defi.event_reader.webshare.ProxyRotator` is configured
(via :py:meth:`HyperliquidSession.configure_rotator` or the ``rotator``
parameter to :py:func:`create_hyperliquid_session`), the session automatically
routes API requests through proxies. :py:meth:`~HyperliquidSession.post_info`
rotates to the next proxy on connection failures or rate-limit responses, and
records failures via the rotator's
:py:class:`~eth_defi.event_reader.webshare.ProxyStateManager` so that
persistently bad proxies are skipped in future runs.

A session created with ``direct_fallback=True`` continues without proxies when
the pool stops working, see :py:class:`~eth_defi.event_reader.webshare.ProxyPoolHealth`.
All worker clones then share one direct connection limiter.

Rate limiting with proxies
--------------------------

Hyperliquid rate limits are **per IP**. When proxies are used, each worker
thread gets its own session clone (via :py:meth:`HyperliquidSession.clone_for_worker`)
with an **independent rate limiter** so that each proxy IP can use its full
rate allowance independently.
"""

import json
import logging
import os
import shutil
import subprocess  # noqa: S404 -- the bounded public read uses a fixed curl executable, never a shell
import tempfile
import time
from pathlib import Path

import requests as requests_lib
from pyrate_limiter import SQLiteBucket
from requests import Session
from requests.utils import select_proxy
from requests_ratelimiter import LimiterAdapter

from eth_defi.event_reader.webshare import PAYMENT_REQUIRED_STATUS, ProxyPoolHealth, ProxyRotator, WebshareProxy, get_proxy_tunnel_status
from eth_defi.logging_retry import LoggingRetry

logger = logging.getLogger(__name__)

#: Hyperliquid mainnet API URL.
HYPERLIQUID_API_URL: str = "https://api.hyperliquid.xyz"

#: Hyperliquid testnet API URL.
HYPERLIQUID_TESTNET_API_URL: str = "https://api.hyperliquid-testnet.xyz"

#: Default SQLite database path for rate limiting state.
#:
#: Using SQLite ensures thread-safe rate limiting across multiple threads
#: when using ``joblib.Parallel`` or similar parallel processing.
HYPERLIQUID_RATE_LIMIT_SQLITE_DATABASE = Path("~/.tradingstrategy/hyperliquid/rate-limit.sqlite").expanduser()

#: Default number of retries for API requests
DEFAULT_RETRIES = 5

#: Default backoff factor for retries (seconds)
DEFAULT_BACKOFF_FACTOR = 0.5

#: Extra outer retries for ``/info`` calls after urllib3 exhausts its retry budget.
#:
#: Incident note: on 2026-07-04 the live ``hyper-ai`` executor witnessed
#: repeated Hyperliquid ``/info`` HTTP 502 responses while reading
#: ``userVaultEquities`` for HyperCore vault accounting. The earlier retry
#: window was short enough that this read-only account check crashed the live
#: scheduler. Keep the default outage window above 10 minutes for fast 5xx
#: storms, while retaining the lower-level per-request timeout for stuck sockets.
DEFAULT_POST_INFO_RETRY_ATTEMPTS = 6

#: Backoff factor for extra outer ``/info`` retries.
#:
#: With ``DEFAULT_RETRIES=5`` each outer attempt already performs six HTTP
#: attempts. A 10 second outer factor gives sleeps of 10, 20, 40, 80, 160 and
#: 320 seconds, so quick upstream 502/503/504 storms are retried for around
#: twelve minutes before surfacing to the caller.
DEFAULT_POST_INFO_RETRY_BACKOFF_FACTOR = 10.0

#: Default rate limit for Hyperliquid API requests per second.
#:
#: Hyperliquid has a limit of 1200 weight per minute per IP.
#: Most info endpoints have weight 20, so: 1200 / 20 = 60 requests/minute = 1 request/second.
#:
#: See https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits
DEFAULT_REQUESTS_PER_SECOND = 1.0

#: Maximum proxy rotation attempts in a single post_info() call
#: before falling back to direct connection
MAX_PROXY_ROTATIONS = 3

#: Client error statuses that a proxy exit can cause while a direct request works.
#:
#: Used only with direct fallback, together with every 5xx status. Other client
#: errors describe the request itself and are the same on any connection.
PROXY_RELATED_CLIENT_ERRORS = frozenset({403, 407, 408, 429})

#: Curl's documented total-transfer timeout exit code, distinct from HTTP errors.
CURL_OPERATION_TIMED_OUT = 28


def _create_adapter(
    requests_per_second: float,
    retries: int,
    backoff_factor: float,
    pool_maxsize: int,
    rate_limit_db_path: Path,
    retry_log_level: int = logging.WARNING,
) -> LimiterAdapter:
    """Create a :class:`LimiterAdapter` with rate limiting and retry logic.

    :param requests_per_second:
        Maximum requests per second.
    :param retries:
        Maximum retry attempts.
    :param backoff_factor:
        Backoff factor for exponential retry delays.
    :param pool_maxsize:
        Maximum connection pool size.
    :param rate_limit_db_path:
        Path to SQLite database for rate limiting state.
    :return:
        Configured adapter.
    """
    rate_limit_db_path.parent.mkdir(parents=True, exist_ok=True)

    retry_policy = LoggingRetry(
        total=retries,
        backoff_factor=backoff_factor,
        status_forcelist=[429, 500, 502, 503, 504],
        respect_retry_after_header=True,
        logger=logger,
        log_level=retry_log_level,
        allowed_methods=LoggingRetry.DEFAULT_ALLOWED_METHODS | frozenset(["POST"]),
    )

    return LimiterAdapter(
        per_second=requests_per_second,
        max_retries=retry_policy,
        pool_connections=pool_maxsize,
        pool_maxsize=pool_maxsize,
        bucket_class=SQLiteBucket,
        bucket_kwargs={"path": str(rate_limit_db_path)},
    )


class HyperliquidSession(Session):
    """A :py:class:`requests.Session` subclass that carries the Hyperliquid API URL.

    All Hyperliquid API functions accept a ``HyperliquidSession`` and read
    :py:attr:`api_url` from it, removing the need for a separate
    ``server_url`` argument on every call.

    The session optionally manages a
    :py:class:`~eth_defi.event_reader.webshare.ProxyRotator` for automatic
    proxy rotation on failure. Use :py:meth:`configure_rotator` or pass
    ``rotator`` to :py:func:`create_hyperliquid_session`.

    Use :py:func:`create_hyperliquid_session` to create instances.
    """

    #: Hyperliquid API base URL (e.g. ``https://api.hyperliquid.xyz``).
    api_url: str

    def __init__(self, api_url: str = HYPERLIQUID_API_URL):
        super().__init__()
        self.api_url = api_url
        self._rotator: ProxyRotator | None = None
        #: Proxy pool state shared with worker clones. ``None`` without direct fallback.
        self._pool_health: ProxyPoolHealth | None = None
        #: Sends direct fallback requests, whose adapter is shared with worker clones.
        self._direct_session: Session | None = None
        #: Absolute ``time.monotonic()`` limit for :py:meth:`post_info`, including
        #: its retries and sleeps. A scan sets this on its worker clones. Live
        #: executors leave it unset, because they must wait out API outages.
        self.request_deadline: float | None = None
        # Store adapter config so clone_for_worker can create independent rate limiters
        self._adapter_config: dict | None = None
        #: Maximum proxy rotations per post_info() call before giving up
        self.max_proxy_rotations: int = MAX_PROXY_ROTATIONS
        #: Extra outer retry attempts after the HTTP adapter exhausts retries.
        self.post_info_retry_attempts: int = DEFAULT_POST_INFO_RETRY_ATTEMPTS
        #: Backoff factor for extra outer retry attempts.
        self.post_info_retry_backoff_factor: float = DEFAULT_POST_INFO_RETRY_BACKOFF_FACTOR
        #: Total HTTP requests made via post_info()
        self._request_count: int = 0
        #: Total proxy rotations triggered by failures
        self._rotation_count: int = 0

    def __repr__(self) -> str:
        proxy_info = f", proxy={self.active_proxy_url[:30]}..." if self.active_proxy_url else ""
        return f"<HyperliquidSession api_url={self.api_url!r}{proxy_info}>"

    # ──────────────────────────────────────────────
    # Proxy configuration
    # ──────────────────────────────────────────────

    def configure_rotator(self, rotator: ProxyRotator) -> None:
        """Configure proxy rotation using a :class:`ProxyRotator`.

        The rotator provides thread-safe proxy selection and persistent
        failure tracking via its optional
        :py:class:`~eth_defi.event_reader.webshare.ProxyStateManager`.

        :param rotator:
            A :class:`ProxyRotator` (typically from
            :py:func:`~eth_defi.event_reader.webshare.load_proxy_rotator`).
        """
        self._rotator = rotator

    def _configure_direct_fallback(self, pool_health: ProxyPoolHealth, adapter: LimiterAdapter) -> None:
        """Allow requests to continue without proxies.

        A separate session is needed because the adapters mounted on this one
        belong to a proxy IP and have their own rate limiter.

        :param pool_health:
            State shared by all clones of one parent session.
        :param adapter:
            Adapter holding the rate limiter for the direct connection.
        """
        self._pool_health = pool_health
        self._direct_session = Session()
        self._direct_session.mount("http://", adapter)
        self._direct_session.mount("https://", adapter)

    @property
    def rotator(self) -> ProxyRotator | None:
        """The configured :class:`ProxyRotator`, or None if proxies are disabled."""
        return self._rotator

    @property
    def proxy_urls(self) -> list[str]:
        """All configured proxy URLs."""
        if self._rotator is None:
            return []
        return [p.to_proxy_url() for p in self._rotator.proxies]

    @property
    def proxy_count(self) -> int:
        """Number of configured proxies."""
        if self._rotator is None:
            return 0
        return len(self._rotator)

    @property
    def proxy_enabled(self) -> bool:
        """Whether requests currently go through a proxy.

        ``False`` without configured proxies, and after direct fallback has
        disabled the pool.
        """
        if self._pool_health is not None and self._pool_health.disabled:
            return False
        return self._rotator is not None and len(self._rotator) > 0

    @property
    def active_proxy_url(self) -> str | None:
        """Currently active proxy URL, or None if proxies are disabled."""
        if not self.proxy_enabled:
            return None
        return self._rotator.current().to_proxy_url()

    @property
    def proxy_failures(self) -> int:
        """Rotation generation count (increases with each rotation)."""
        if self._rotator is None:
            return 0
        return self._rotator.generation

    @property
    def request_count(self) -> int:
        """Total HTTP requests made via :meth:`post_info`."""
        return self._request_count

    @property
    def rotation_count(self) -> int:
        """Total proxy rotations triggered by failures in :meth:`post_info`."""
        return self._rotation_count

    def _build_proxy_dict(self) -> dict[str, str] | None:
        """Build a ``requests``-compatible proxies dict for the active proxy."""
        url = self.active_proxy_url
        if url is None:
            return None
        return {"http": url, "https": url}

    def _rotate_proxy(self, reason: str = "") -> str | None:
        """Rotate to the next proxy after a failure.

        Records the failure in the :class:`ProxyStateManager` (if one is
        attached to the rotator) so that persistently bad proxies are
        skipped in future runs.

        :param reason:
            Short description of the failure (logged).
        :return:
            The new proxy URL, or None if no rotator is configured.
        """
        if self._rotator is None:
            return None
        self._rotator.rotate(failure_reason=reason)
        return self.active_proxy_url

    def _rotate_after_failure(self, proxy: WebshareProxy, reason: str, rotations: int, *, tunnel_status: int | None = None, connection_failed: bool) -> bool:
        """Report a failed proxied request and move to the next proxy.

        :param proxy:
            Proxy that was used for the request.
        :param reason:
            Short failure description.
        :param rotations:
            Rotations already made for this :py:meth:`post_info` call.
        :param tunnel_status:
            HTTP status if the proxy refused the tunnel.
        :param connection_failed:
            Whether the proxy itself may be at fault, rather than only throttled.
        :return:
            ``False`` if the call has used its rotations.
        """
        if self._pool_health is not None:
            self._pool_health.record_failure(proxy, reason, tunnel_status=tunnel_status, connection_failed=connection_failed)
            if self._pool_health.disabled:
                # The next attempt is direct, so there is nothing to rotate to.
                return True
        if rotations >= self.max_proxy_rotations:
            return False
        self._rotation_count += 1
        # With direct fallback the pool state decides later whether to block
        # the proxy. An unpaid account is never the fault of a single proxy.
        if connection_failed and self._pool_health is None and tunnel_status != PAYMENT_REQUIRED_STATUS:
            self._rotate_proxy(reason=reason)
        else:
            self._rotator.rotate(reason=reason)
        return True

    # ──────────────────────────────────────────────
    # API helpers
    # ──────────────────────────────────────────────

    def _post_info_before_deadline(self, payload: dict, deadline: float) -> requests_lib.Response:
        """Fetch a public Info snapshot without extending a settlement deadline.

        Requests socket timeouts measure inactivity, so neither they nor a
        retry-free adapter bound DNS resolution or a slowly trickling body.
        Curl is already installed in the executor image for health checks. Its
        total transfer timeout, backed by a killable subprocess timeout, gives
        final deposit verification a real elapsed-time budget without leaving
        a worker thread performing reads after the executor has continued.

        This path is deliberately limited to public vault-equity snapshots.
        The caller polls at two-second intervals, below the endpoint's normal
        one-request-per-second allowance. It does not enter the ordinary
        session's blocking rate limiter, rotate proxies or retry 429 responses;
        those outage-recovery policies are useful for market data but cannot
        be allowed to pause settlement beyond its deadline.

        See `curl's total transfer timeout <https://curl.se/docs/manpage.html#-m>`_.

        :param payload: Public ``userVaultEquities`` Info request.
        :param deadline: Absolute ``time.monotonic()`` deadline shared by all polls.
        :return: Fully received response, compatible with existing API decoders.
        :raises requests.Timeout: The transfer could not finish inside the budget.
        :raises requests.ConnectionError: Curl is unavailable or the transfer failed.
        """
        assert payload.get("type") == "userVaultEquities", "Bounded reads are only for vault-equity confirmation"
        url = f"{self.api_url}/info"
        settings = self.merge_environment_settings(url, self._build_proxy_dict() or {}, False, None, None)
        proxy = select_proxy(url, settings["proxies"]) or ""

        # Feed configuration through stdin: a configured proxy can contain
        # credentials, which must not appear in process arguments or errors.
        # Disable .curlrc so operator retry/redirect settings cannot silently
        # change this one-attempt, read-only request into an unbounded wait.
        configuration = [
            f"url = {json.dumps(url)}",
            'header = "Content-Type: application/json"',
            f"data-binary = {json.dumps(json.dumps(payload))}",
            f"proxy = {json.dumps(proxy)}",
        ]
        if isinstance(settings["verify"], str):
            configuration.append(f"cacert = {json.dumps(settings['verify'])}")
        curl_path = shutil.which("curl")
        if curl_path is None:
            raise requests_lib.ConnectionError("Bounded HyperCore equity reads require the curl executable")
        # Measure after preparing the request so setup time cannot renew its
        # remaining budget. The subprocess and curl use that same allowance.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise requests_lib.Timeout("HyperCore equity request deadline reached before starting the transfer")
        self._request_count += 1
        try:
            result = subprocess.run(  # noqa: S603 -- fixed executable, private configuration through stdin, no shell
                [curl_path, "--disable", "--silent", "--config", "-", "--max-time", str(remaining), "--write-out", "\n%{http_code}"],
                input="\n".join(configuration).encode(),
                capture_output=True,
                timeout=remaining,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            # subprocess.run kills and reaps the child before raising. There
            # is no background reader that can outlive the accepted trade.
            raise requests_lib.Timeout("HyperCore equity request exceeded the settlement deadline") from error
        except OSError as error:
            raise requests_lib.ConnectionError("Could not start the bounded HyperCore equity request") from error

        if result.returncode == CURL_OPERATION_TIMED_OUT or time.monotonic() >= deadline:
            raise requests_lib.Timeout("HyperCore equity request did not complete before the settlement deadline")
        if result.returncode != 0:
            # Curl's stderr can describe proxy credentials or other private
            # transport configuration; the exit code suffices for this warning.
            raise requests_lib.ConnectionError(f"Bounded HyperCore equity request failed (curl exit {result.returncode})")
        content, status = result.stdout.rsplit(b"\n", 1)
        response = requests_lib.Response()
        response.status_code = int(status)
        response._content = content
        response.url = url
        return response

    def post_info(self, payload: dict, timeout: float = 30.0, *, deadline: float | None = None) -> requests_lib.Response:
        """POST to the Hyperliquid ``/info`` endpoint with graceful proxy rotation.

        Uses the session's configured proxy (if any). Rotation policy:

        - **Rate-limit / backend overload responses** (HTTP 429, 500,
          502, 503, 504): rotate to the next proxy but do NOT record
          the current proxy as dead — it is only throttled, and will
          recover within minutes. This avoids shrinking the working
          pool across runs via the
          :py:class:`~eth_defi.event_reader.webshare.ProxyStateManager`
          14-day grace period.
        - **Connection errors** (``requests.ConnectionError``,
          ``requests.Timeout``, ``OSError``): rotate AND record the
          current proxy as dead via the state manager, because the
          proxy itself is unreachable. An HTTP 402 tunnel refusal
          concerns the whole Webshare account and blocks no proxy.
        - **Adapter retry exhaustion** (``requests.RetryError``): with
          proxies the adapter has no retries, so this is how a real HTTP
          429 or 5xx arrives. Rotate as above. Without proxies, or after
          the rotations are used, sleep and retry the whole ``/info`` request with a longer outage
          tolerance than the urllib3 adapter alone can provide. This
          handles CI/public-IP bursts where the Hyperliquid API keeps
          returning HTTP 429 longer than the urllib3 retry budget covers.
          It also covers the 2026-07-04 live ``hyper-ai`` incident, where
          ``userVaultEquities`` returned repeated HTTP 502 responses during
          HyperCore vault account checks and the previous short retry window
          allowed a transient read failure to terminate the scheduler.

        After :data:`MAX_PROXY_ROTATIONS` consecutive rotations in a
        single call, returns whatever response comes back (or re-raises
        the last exception) rather than continuing to rotate.

        With direct fallback enabled, the call instead continues on the
        direct connection. The same happens for all calls once
        :py:class:`~eth_defi.event_reader.webshare.ProxyPoolHealth` has
        disabled the pool.

        With :py:attr:`request_deadline` set, no attempt or sleep starts after
        it, and failed direct connections are retried like HTTP errors. The
        limit is approximate: an attempt under way ends by its socket timeout.

        :param payload:
            JSON request body for the ``/info`` endpoint.
        :param timeout:
            HTTP request timeout in seconds. With a deadline, this also caps
            the complete transfer, rather than only socket inactivity.
        :param deadline:
            Optional absolute monotonic deadline for final vault-equity
            confirmation. Uses a single bounded public read rather than the
            session's long outage-recovery retries. Other readers retain their
            existing retry and rate-limit policies.
        :return:
            The :py:class:`requests.Response` object.
        :raises requests.ConnectionError:
            If the request fails and no proxy rotation is available.
        :raises requests.Timeout:
            If the request times out and no proxy rotation is available.
        """
        if deadline is not None:
            return self._post_info_before_deadline(payload, min(deadline, time.monotonic() + timeout))

        # HTTP statuses that signal "slow down / upstream is overloaded",
        # but the proxy itself is fine. Rotate without marking dead.
        throttle_statuses = {429, 500, 502, 503, 504}

        rotations = 0
        outer_retries = 0
        rotations_used = False
        while True:
            attempt_timeout = timeout
            if self.request_deadline is not None:
                remaining = self.request_deadline - time.monotonic()
                if remaining <= 0:
                    msg = f"Time limit reached before Hyperliquid /info request type {payload.get('type')}"
                    raise requests_lib.Timeout(msg)
                attempt_timeout = min(timeout, remaining)

            # Read the pool state once: another worker may disable it at any time.
            proxy = self._rotator.current() if self.proxy_enabled and not rotations_used else None
            proxy_url = proxy.to_proxy_url() if proxy is not None else None
            transport = self
            if proxy is None and self._direct_session is not None:
                transport = self._direct_session
            elif proxy is None:
                # Without direct fallback the current proxy stays in use.
                proxy_url = self.active_proxy_url
            self._request_count += 1
            # Only the transport call belongs in this block: bookkeeping errors
            # must not look like a failed connection.
            try:
                response = transport.post(
                    f"{self.api_url}/info",
                    json=payload,
                    headers={"Content-Type": "application/json"},
                    timeout=attempt_timeout,
                    proxies={"http": proxy_url, "https": proxy_url} if proxy_url else None,
                )
            except requests_lib.exceptions.RetryError as exc:
                if proxy is not None:
                    if self._rotate_after_failure(proxy, "HTTP 429 or 5xx (proxy not marked dead)", rotations, connection_failed=False):
                        rotations += 1
                        continue
                    rotations_used = True
                    if self._direct_session is not None:
                        continue
                if not self._sleep_before_outer_retry(payload, exc, outer_retries):
                    raise
                outer_retries += 1
                continue
            except (requests_lib.ConnectionError, requests_lib.Timeout, OSError) as exc:
                tunnel_status = get_proxy_tunnel_status(exc)
                if tunnel_status is None and self.request_deadline is not None and time.monotonic() >= self.request_deadline:
                    # The deadline shortened the timeout, so this says nothing
                    # about the health of the proxy. An answer from the proxy does.
                    raise
                if proxy is not None:
                    reason = f"proxy tunnel HTTP {tunnel_status}" if tunnel_status else f"{type(exc).__name__}: {exc}"[:80]
                    if self._rotate_after_failure(proxy, reason, rotations, tunnel_status=tunnel_status, connection_failed=True):
                        rotations += 1
                        continue
                    if self._direct_session is not None:
                        rotations_used = True
                        continue
                elif self.request_deadline is not None and self._sleep_before_outer_retry(payload, exc, outer_retries):
                    outer_retries += 1
                    continue
                raise

            if proxy is None:
                return response

            status = response.status_code
            proxy_failed = status in throttle_statuses
            if self._pool_health is not None:
                proxy_failed = proxy_failed or status in PROXY_RELATED_CLIENT_ERRORS or status >= 500
                if status < 400:
                    self._pool_health.record_success(proxy)
            if not proxy_failed:
                return response
            # The proxy is throttled or refused by the target, which can pass,
            # so it must not be blocked.
            if self._rotate_after_failure(proxy, f"HTTP {status} (proxy not marked dead)", rotations, connection_failed=False):
                rotations += 1
            elif self._direct_session is not None:
                rotations_used = True
            else:
                return response

    def _sleep_before_outer_retry(self, payload: dict, exc: Exception, outer_retries: int) -> bool:
        """Wait before repeating a request that failed on its final connection.

        Production incident, 2026-07-04: Hyperliquid returned repeated 502 Bad
        Gateway responses for ``userVaultEquities``. Sleeping outside the
        adapter retry loop lets live trading ride through short upstream
        outages instead of crashing after one urllib3 retry budget.

        :param payload:
            Request body, for the log message.
        :param exc:
            Failure of the last attempt.
        :param outer_retries:
            Outer retries already made for this request.
        :return:
            ``False`` without sleeping if no retry is left, or if the wait
            would pass :py:attr:`request_deadline`.
        """
        if outer_retries >= self.post_info_retry_attempts:
            return False
        sleep_seconds = self.post_info_retry_backoff_factor * (2**outer_retries)
        if self.request_deadline is not None and time.monotonic() + sleep_seconds >= self.request_deadline:
            return False
        logger.warning(
            "Hyperliquid /info request type %s failed: %s. Sleeping %.1f seconds before outer retry %d/%d",
            payload.get("type"),
            exc,
            sleep_seconds,
            outer_retries + 1,
            self.post_info_retry_attempts,
        )
        time.sleep(sleep_seconds)
        return True

    def clone_for_worker(
        self,
        proxy_start_index: int = 0,
        requests_per_second: float | None = None,
    ) -> "HyperliquidSession":
        """Create a lightweight clone for a worker thread.

        The clone shares the same API URL. When proxies are configured, the
        clone gets its own
        :py:class:`~eth_defi.event_reader.webshare.ProxyRotator` starting
        at ``proxy_start_index`` so that each worker hits a different proxy.
        The underlying
        :py:class:`~eth_defi.event_reader.webshare.ProxyStateManager` is
        shared, so failures recorded by any worker are persisted globally.

        With proxies, each clone gets an independent rate limiter because
        Hyperliquid rate limits are per IP and each worker should use its
        proxy IP's full allowance. Without proxies, clones share the parent
        adapters so all direct workers coordinate through the same limiter.

        Passing *requests_per_second* creates a new, worker-local limiter at
        that rate even without a proxy.  Callers must use this only for a
        single bounded worker or an endpoint with a separately justified
        request budget, otherwise direct-IP workers would multiply the
        effective API request rate.

        :param proxy_start_index:
            Starting proxy index for this worker (typically the worker
            ordinal: 0, 1, 2, ...).
        :param requests_per_second:
            Override rate for this clone.  ``None`` preserves the parent
            limiter behaviour.
        :return:
            A new :py:class:`HyperliquidSession` with worker-local proxy
            rotation state. The rate limiter is independent when proxy support
            is enabled or an override rate is supplied.
        """
        clone = HyperliquidSession(api_url=self.api_url)
        pool_disabled = self._pool_health is not None and self._pool_health.disabled

        # With proxies, each worker should have an independent limiter for its
        # proxy IP. Without proxies, every worker shares the same public IP, so
        # clones must share the parent adapter/rate limiter to avoid multiplying
        # the direct-IP request budget.
        if self._adapter_config is not None and (self.proxy_enabled or requests_per_second is not None):
            # Create a fresh adapter with a unique SQLite database for this
            # worker/proxy. A clone made after the pool was disabled sends its
            # requests directly, so it needs the retries that proxy rotation
            # otherwise replaces.
            fd, tmp_path = tempfile.mkstemp(
                suffix=".sqlite",
                prefix=f"hl-rate-limit-worker-{proxy_start_index}-",
                dir=self._adapter_config["rate_limit_db_path"].parent,
            )
            os.close(fd)
            worker_db = Path(tmp_path)
            adapter = _create_adapter(
                requests_per_second=requests_per_second or self._adapter_config["requests_per_second"],
                retries=self._adapter_config["direct_retries"] if pool_disabled else self._adapter_config["retries"],
                backoff_factor=self._adapter_config["backoff_factor"],
                pool_maxsize=self._adapter_config["pool_maxsize"],
                rate_limit_db_path=worker_db,
                retry_log_level=self._adapter_config.get("retry_log_level", logging.WARNING),
            )
            clone.mount("http://", adapter)
            clone.mount("https://", adapter)
            clone._adapter_config = self._adapter_config | {"requests_per_second": requests_per_second or self._adapter_config["requests_per_second"]}
        else:
            # Direct-IP mode, or no adapter config stored: share the parent's
            # adapters so all clones coordinate through one limiter.
            clone.adapters = self.adapters.copy()

        if self._pool_health is not None:
            # An override rate applies to a direct connection only if the pool
            # was already disabled, when the caller uses a single worker.
            # Clones that lose their proxies later share the parent's limiter.
            own_direct_limiter = pool_disabled and requests_per_second is not None
            source = clone if own_direct_limiter else self._direct_session
            clone._configure_direct_fallback(self._pool_health, source.get_adapter(self.api_url))

        # Propagate proxy rotation budget
        clone.max_proxy_rotations = self.max_proxy_rotations
        clone.post_info_retry_attempts = self.post_info_retry_attempts
        clone.post_info_retry_backoff_factor = self.post_info_retry_backoff_factor

        # Each worker gets its own rotator clone starting at a different proxy,
        # but sharing the same ProxyStateManager for persistent failure tracking.
        if self._rotator is not None:
            clone._rotator = self._rotator.clone_for_worker(start_index=proxy_start_index)

        return clone


def create_hyperliquid_session(
    api_url: str = HYPERLIQUID_API_URL,
    retries: int = DEFAULT_RETRIES,
    backoff_factor: float = DEFAULT_BACKOFF_FACTOR,
    requests_per_second: float = DEFAULT_REQUESTS_PER_SECOND,
    pool_maxsize: int = 32,
    rate_limit_db_path: Path = HYPERLIQUID_RATE_LIMIT_SQLITE_DATABASE,
    rotator: ProxyRotator | None = None,
    verbose_throttling: bool | None = None,
    proxy_failure_log_level: int | None = None,
    post_info_retry_attempts: int = DEFAULT_POST_INFO_RETRY_ATTEMPTS,
    post_info_retry_backoff_factor: float = DEFAULT_POST_INFO_RETRY_BACKOFF_FACTOR,
    direct_fallback: bool = False,
) -> HyperliquidSession:
    """Create a :py:class:`HyperliquidSession` configured for Hyperliquid API.

    The session is configured with:

    - The API URL stored in :py:attr:`HyperliquidSession.api_url`
    - Rate limiting to respect Hyperliquid API throttling (thread-safe via SQLite)
    - Retry logic for handling transient errors using exponential backoff
    - Optional proxy support with automatic rotation on failure

    The rate limiter uses SQLite backend for thread-safe coordination across
    multiple threads (e.g., when using ``joblib.Parallel`` with threading backend).

    When proxies are configured and workers are cloned via
    :py:meth:`HyperliquidSession.clone_for_worker`, each worker gets its own
    rate limiter because Hyperliquid rate limits are per IP.

    - `See rate limits here <https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits>`__.

    Example::

        from eth_defi.hyperliquid.session import create_hyperliquid_session, HYPERLIQUID_TESTNET_API_URL

        # Mainnet (default)
        session = create_hyperliquid_session()

        # Testnet
        session = create_hyperliquid_session(api_url=HYPERLIQUID_TESTNET_API_URL)

        # With Webshare rotator (persistent failure tracking via ProxyStateManager)
        from eth_defi.event_reader.webshare import load_proxy_rotator

        rotator = load_proxy_rotator()
        session = create_hyperliquid_session(rotator=rotator)

    :param api_url:
        Hyperliquid API base URL. Defaults to mainnet
        (:py:data:`HYPERLIQUID_API_URL`). Pass
        :py:data:`HYPERLIQUID_TESTNET_API_URL` for testnet.
    :param retries:
        Maximum number of retry attempts for failed requests
    :param backoff_factor:
        Backoff factor for exponential retry delays
    :param requests_per_second:
        Maximum requests per second to avoid rate limiting.
        Defaults to 1.0 based on Hyperliquid's 1200 weight/minute limit
        with most info endpoints having weight 20.
    :param pool_maxsize:
        Maximum number of connections to keep in the connection pool.
        Should be at least as large as max_workers when using parallel requests.
        Defaults to 32.
    :param rate_limit_db_path:
        Path to SQLite database for storing rate limit state.
        Using SQLite ensures thread-safe rate limiting across multiple threads.
        Defaults to ``~/.tradingstrategy/hyperliquid/rate-limit.sqlite``.
    :param rotator:
        Optional :class:`ProxyRotator` (typically from
        :py:func:`~eth_defi.event_reader.webshare.load_proxy_rotator`).
        Provides proxy rotation with persistent failure tracking via
        :class:`~eth_defi.event_reader.webshare.ProxyStateManager`.
    :param verbose_throttling:
        Control rate-limit / throttling log messages.

        - ``None`` (default): off when proxies are used, on otherwise.
          With proxies, every worker thread hits the rate limiter independently
          and the resulting log spam is not useful.
        - ``True``: always log throttling messages.
        - ``False``: always suppress throttling messages.
    :param proxy_failure_log_level:
        Log level for proxy failure/rotation messages (from
        :class:`~eth_defi.event_reader.webshare.ProxyRotator`,
        :class:`~eth_defi.event_reader.webshare.ProxyStateManager`,
        and :class:`~eth_defi.logging_retry.LoggingRetry`).

        - ``None`` (default): ``logging.DEBUG`` when proxies are used,
          ``logging.WARNING`` otherwise.
        - Pass e.g. ``logging.DEBUG`` to suppress or ``logging.WARNING``
          to always show.
    :param post_info_retry_attempts:
        Extra outer retry attempts for ``/info`` calls after the HTTP
        adapter has exhausted its own retry budget.
    :param post_info_retry_backoff_factor:
        Exponential backoff factor, in seconds, for extra outer retries.
    :param direct_fallback:
        Continue without proxies when the pool stops working or a call has used
        its rotations. All clones then share *requests_per_second* on one IP
        address, so enable this only if that rate suits a direct connection.
        No effect without a *rotator*.
    :return:
        Configured :py:class:`HyperliquidSession` with rate limiting and retry logic
    """
    session = HyperliquidSession(api_url=api_url)
    session.post_info_retry_attempts = post_info_retry_attempts
    session.post_info_retry_backoff_factor = post_info_retry_backoff_factor

    # When proxies are enabled, disable urllib3-level retries so that
    # connection failures go straight to post_info() for proxy rotation
    # instead of retrying 5 times through the same broken proxy.
    effective_retries = 0 if rotator is not None else retries

    # Resolve proxy_failure_log_level: None → DEBUG with proxies, WARNING without
    if proxy_failure_log_level is None:
        proxy_failure_log_level = logging.DEBUG if rotator is not None else logging.WARNING

    adapter = _create_adapter(
        requests_per_second=requests_per_second,
        retries=effective_retries,
        backoff_factor=backoff_factor,
        pool_maxsize=pool_maxsize,
        rate_limit_db_path=rate_limit_db_path,
        retry_log_level=proxy_failure_log_level,
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)

    # Store config so clone_for_worker can create independent rate limiters
    session._adapter_config = {
        "requests_per_second": requests_per_second,
        "retries": effective_retries,
        "direct_retries": retries,
        "backoff_factor": backoff_factor,
        "pool_maxsize": pool_maxsize,
        "rate_limit_db_path": rate_limit_db_path,
        "retry_log_level": proxy_failure_log_level,
        "post_info_retry_attempts": post_info_retry_attempts,
        "post_info_retry_backoff_factor": post_info_retry_backoff_factor,
    }

    if rotator is not None:
        session.configure_rotator(rotator)
        # Compensate for disabled adapter retries by allowing more proxy rotations
        session.max_proxy_rotations = min(len(rotator), 10)
        # Apply log level to rotator and its state manager
        rotator.log_level = proxy_failure_log_level
        if rotator.state_manager is not None:
            rotator.state_manager.log_level = proxy_failure_log_level
        if direct_fallback:
            direct_adapter = _create_adapter(
                requests_per_second=requests_per_second,
                retries=retries,
                backoff_factor=backoff_factor,
                pool_maxsize=pool_maxsize,
                rate_limit_db_path=rate_limit_db_path,
            )
            session._configure_direct_fallback(ProxyPoolHealth(state_manager=rotator.state_manager), direct_adapter)

    # Resolve verbose_throttling: None → off with proxies, on without
    if verbose_throttling is None:
        verbose_throttling = rotator is None

    if not verbose_throttling:
        # Silence rate-limiter delay messages and bucket-fill info logs
        logging.getLogger("pyrate_limiter.limit_context_decorator").setLevel(logging.WARNING)
        logging.getLogger("requests_ratelimiter.requests_ratelimiter").setLevel(logging.WARNING)

    return session
