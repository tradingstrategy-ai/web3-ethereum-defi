"""Test Hyperliquid sessions when the Webshare proxy pool stops working.

The proxies are local HTTP servers. Mocked responses cannot be used for this:
with proxies configured, the real HTTP adapter turns a 429 response into an
exception, and a refused tunnel never produces a response at all.
"""

import http.server
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from eth_defi.event_reader.webshare import PROXY_POOL_FAILURE_LIMIT, ProxyPoolHealth, ProxyRotator, ProxyStateManager, WebshareProxy
from eth_defi.hyperliquid.session import HyperliquidSession, create_hyperliquid_session

#: Never resolved: requests reach it only through a local proxy.
UNREACHABLE_HOST = "upstream.invalid"


@dataclass(slots=True)
class LocalServer:
    """A local server that acts as a proxy or as the Hyperliquid API."""

    #: TCP port on localhost
    port: int
    #: Status for plain requests, changed by tests
    status: int = 200
    #: Arrival time of each plain request
    arrivals: list[float] = field(default_factory=list)
    #: Number of tunnels refused with HTTP 402
    refused_tunnels: int = 0


@pytest.fixture()
def server() -> Iterator[LocalServer]:
    """Serve plain requests with a chosen status and refuse every tunnel with HTTP 402."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def _reply(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def do_POST(self) -> None:
            local.arrivals.append(time.monotonic())
            self.rfile.read(int(self.headers["Content-Length"]))
            self._reply(local.status)

        def do_CONNECT(self) -> None:
            local.refused_tunnels += 1
            self._reply(402)

        def log_message(self, *args: object) -> None:
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    local = LocalServer(port=httpd.server_address[1])
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield local
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def _create_session(tmp_path: Path, port: int, api_url: str, *, direct_fallback: bool = True, proxies: int = 3, requests_per_second: float = 50, **kwargs: float) -> HyperliquidSession:
    """Create a session whose proxies all listen on one local port.

    :param tmp_path: Directory for the proxy failure file and rate limit database.
    :param port: Port of the local proxy.
    :param api_url: API address requested through the proxy.
    :param direct_fallback: Whether the session may continue without proxies.
    :param proxies: Pool size.
    :param requests_per_second: Rate limit of each connection.
    :param kwargs: Retry settings of the session.
    :return: Session with a real failure file.
    """
    # Backbone proxies share a host and are told apart by username.
    pool = [WebshareProxy(None, port, f"user-{index}", "password", "FI", None) for index in range(proxies)]
    rotator = ProxyRotator(proxies=pool, state_manager=ProxyStateManager(state_path=tmp_path / "proxy-state.json"))
    return create_hyperliquid_session(
        api_url=api_url,
        rotator=rotator,
        requests_per_second=requests_per_second,
        rate_limit_db_path=tmp_path / "rate-limit.sqlite",
        direct_fallback=direct_fallback,
        **kwargs,
    )


@pytest.fixture(autouse=True)
def local_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    """Send backbone proxy traffic to localhost, whatever the operator's own proxy settings."""
    monkeypatch.setattr("eth_defi.event_reader.webshare.BACKBONE_PROXY_HOST", "127.0.0.1")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)


def test_unpaid_account_moves_all_workers_to_direct_connection(server: LocalServer, tmp_path: Path) -> None:
    """One HTTP 402 tunnel refusal ends proxy use for all workers and blocks no proxy."""
    session = _create_session(tmp_path, server.port, f"https://{UNREACHABLE_HOST}")
    first, second = (session.clone_for_worker(proxy_start_index=index) for index in range(2))
    response = MagicMock(status_code=200)

    with patch.object(first._direct_session, "post", return_value=response) as first_direct, patch.object(second._direct_session, "post", return_value=response) as second_direct:
        assert first.post_info({"type": "meta"}) is response
        assert second.post_info({"type": "meta"}) is response

    assert first_direct.call_count == second_direct.call_count == 1
    assert first_direct.call_args.kwargs["proxies"] is None
    assert server.refused_tunnels == 1, "The second worker must not try the pool again"
    assert not session.proxy_enabled
    assert session.rotator.state_manager.get_blocked_count() == 0


def test_unpaid_account_without_fallback_raises_and_blocks_nothing(server: LocalServer, tmp_path: Path) -> None:
    """Callers that did not ask for a direct connection never get one."""
    session = _create_session(tmp_path, server.port, f"https://{UNREACHABLE_HOST}", direct_fallback=False)

    with pytest.raises(requests.exceptions.ProxyError):
        session.post_info({"type": "meta"})

    assert server.refused_tunnels == 4, "One attempt and three rotations"
    assert session.rotator.state_manager.get_blocked_count() == 0


@pytest.mark.parametrize("direct_fallback", [True, False])
def test_throttled_proxy_rotates_without_sleeping(server: LocalServer, tmp_path: Path, direct_fallback: bool) -> None:
    """A real HTTP 429 through a proxy moves to the next proxy at once."""
    session = _create_session(tmp_path, server.port, f"http://{UNREACHABLE_HOST}", direct_fallback=direct_fallback)
    server.status = 429
    rotate = session.rotator.rotate

    def recover_after_rotation(**kwargs: object) -> WebshareProxy:
        """Let the next proxy succeed."""
        server.status = 200
        return rotate(**kwargs)

    with patch.object(ProxyRotator, "rotate", side_effect=recover_after_rotation), patch("eth_defi.hyperliquid.session.time.sleep") as sleep:
        response = session.post_info({"type": "meta"})

    assert response.status_code == 200
    assert len(server.arrivals) == 2
    sleep.assert_not_called()
    assert session.proxy_enabled
    assert session.rotator.state_manager.get_blocked_count() == 0


def test_used_rotations_continue_directly(server: LocalServer, tmp_path: Path) -> None:
    """A call that ran out of rotations goes direct while the pool stays in use."""
    session = _create_session(tmp_path, server.port, f"http://{UNREACHABLE_HOST}")
    server.status = 503
    response = MagicMock(status_code=200)

    with patch.object(session._direct_session, "post", return_value=response) as direct:
        assert session.post_info({"type": "meta"}) is response

    assert len(server.arrivals) == 4, "One attempt and three rotations"
    direct.assert_called_once()
    assert session.proxy_enabled


def test_pool_blames_single_proxies_only_when_others_work(tmp_path: Path) -> None:
    """Connection failures block a proxy only after another request succeeded."""
    manager = ProxyStateManager(state_path=tmp_path / "proxy-state.json")
    proxies = [WebshareProxy(None, 80, f"user-{index}", "password", "FI", None) for index in range(PROXY_POOL_FAILURE_LIMIT)]

    recovered = ProxyPoolHealth(state_manager=manager)
    for proxy in proxies[:-1]:
        recovered.record_failure(proxy, "refused")
    assert manager.get_blocked_count() == 0
    recovered.record_success(proxies[-1])
    assert manager.get_blocked_count() == PROXY_POOL_FAILURE_LIMIT - 1
    recovered.record_failure(proxies[-1], "refused")
    assert not recovered.disabled, "The success must restart the count"

    broken = ProxyPoolHealth(state_manager=ProxyStateManager(state_path=tmp_path / "other-state.json"))
    for proxy in proxies:
        broken.record_failure(proxy, "refused")
    assert broken.disabled
    broken.record_success(proxies[0])
    assert broken.disabled, "A late response must not return workers to the pool"
    assert broken.state_manager.get_blocked_count() == 0


def test_recovered_proxy_does_not_block_itself(tmp_path: Path) -> None:
    """With one usable proxy, a timeout and a success come from the same proxy."""
    manager = ProxyStateManager(state_path=tmp_path / "proxy-state.json")
    proxy = WebshareProxy(None, 80, "user", "password", "FI", None)
    health = ProxyPoolHealth(state_manager=manager)

    health.record_failure(proxy, "timeout")
    health.record_success(proxy)

    assert manager.get_blocked_count() == 0


def test_unwritable_state_file_keeps_successful_response(server: LocalServer, tmp_path: Path) -> None:
    """A full disk loses the failure record, not the response."""
    session = _create_session(tmp_path, server.port, f"http://{UNREACHABLE_HOST}")
    failed = WebshareProxy(None, server.port, "other", "password", "FI", None)
    session._pool_health.record_failure(failed, "refused")

    with patch.object(ProxyStateManager, "save", side_effect=OSError("No space left on device")) as save:
        assert session.post_info({"type": "meta"}).status_code == 200

    save.assert_called_once()
    assert len(server.arrivals) == 1


def test_refused_proxy_exits_fall_back_and_disable_pool(server: LocalServer, tmp_path: Path) -> None:
    """HTTP 403 for every proxy exit must not count as a working pool."""
    session = _create_session(tmp_path, server.port, f"http://{UNREACHABLE_HOST}")
    server.status = 403
    response = MagicMock(status_code=200)

    with patch.object(session._direct_session, "post", return_value=response):
        for _ in range(3):
            assert session.post_info({"type": "meta"}) is response

    assert len(server.arrivals) == PROXY_POOL_FAILURE_LIMIT
    assert not session.proxy_enabled
    assert session.rotator.state_manager.get_blocked_count() == 0


def test_throttling_without_fallback_ends_in_outer_retries(server: LocalServer, tmp_path: Path) -> None:
    """A caller without fallback rotates first, then waits for the API to recover."""
    session = _create_session(tmp_path, server.port, f"http://{UNREACHABLE_HOST}", direct_fallback=False)
    server.status = 429

    def recover(_seconds: float) -> None:
        """End the outage during the first sleep."""
        server.status = 200

    with patch("eth_defi.hyperliquid.session.time.sleep", side_effect=recover) as sleep:
        assert session.post_info({"type": "meta"}).status_code == 200

    sleep.assert_called_once()
    assert len(server.arrivals) == 5, "One attempt, three rotations and one outer retry"


def test_deadline_timeout_is_not_a_proxy_failure(server: LocalServer, tmp_path: Path) -> None:
    """A timeout shortened by the scan deadline must not block a healthy proxy."""
    session = _create_session(tmp_path, server.port, f"http://{UNREACHABLE_HOST}")
    session.request_deadline = time.monotonic() + 0.05

    def time_out(*_args: object, timeout: float, **_kwargs: object) -> None:
        """Use up the whole timeout, as a slow proxy does."""
        assert timeout <= 0.05
        time.sleep(timeout)
        raise requests.Timeout("slow")

    with patch.object(session, "post", side_effect=time_out) as post, pytest.raises(requests.Timeout):
        session.post_info({"type": "meta"})
    post.assert_called_once()

    session.request_deadline = None
    session.rotator.rotate()
    assert session.post_info({"type": "meta"}).status_code == 200
    assert session.rotator.state_manager.get_blocked_count() == 0


def test_payment_refusal_after_deadline_still_disables_pool(server: LocalServer, tmp_path: Path) -> None:
    """The next scan phase must not try an unpaid pool again."""
    session = _create_session(tmp_path, server.port, f"http://{UNREACHABLE_HOST}")
    session.request_deadline = time.monotonic() + 0.05

    def refuse(*_args: object, timeout: float, **_kwargs: object) -> None:
        """Refuse the tunnel just after the deadline."""
        time.sleep(timeout)
        raise requests.exceptions.ProxyError("Tunnel connection failed: 402 Payment Required")

    with patch.object(session, "post", side_effect=refuse) as post, pytest.raises(requests.Timeout):
        session.post_info({"type": "meta"})

    post.assert_called_once()
    assert not session.proxy_enabled


def test_request_deadline_ends_retries(server: LocalServer, tmp_path: Path) -> None:
    """A scan deadline cuts off a request that is already retrying."""
    session = create_hyperliquid_session(
        api_url=f"http://127.0.0.1:{server.port}",
        retries=0,
        requests_per_second=50,
        rate_limit_db_path=tmp_path / "rate-limit.sqlite",
        post_info_retry_attempts=100,
        post_info_retry_backoff_factor=0.05,
    )
    server.status = 503
    started = time.monotonic()
    session.request_deadline = started + 0.5

    with pytest.raises(requests.exceptions.RetryError):
        session.post_info({"type": "meta"})
    assert 1 < len(server.arrivals) < 10
    assert time.monotonic() < session.request_deadline

    session.request_deadline = time.monotonic()
    requests_before = len(server.arrivals)
    with pytest.raises(requests.Timeout):
        session.post_info({"type": "meta"})
    assert len(server.arrivals) == requests_before


def test_direct_workers_share_one_rate_limit(server: LocalServer, tmp_path: Path) -> None:
    """Workers that lose their proxies together stay within the allowance of one IP.

    The API throttles the first requests, because their retries count too.
    """
    rate = 4
    session = _create_session(tmp_path, server.port, f"http://127.0.0.1:{server.port}", requests_per_second=rate, retries=0, post_info_retry_backoff_factor=0.1)
    workers = [session.clone_for_worker(proxy_start_index=index) for index in range(4)]
    session._pool_health.record_failure(session.rotator.current(), "unpaid", tunnel_status=402)

    server.status = 503
    recovery = threading.Timer(0.3, setattr, (server, "status", 200))
    recovery.start()
    with ThreadPoolExecutor(max_workers=len(workers)) as executor:
        responses = list(executor.map(lambda index: workers[index % len(workers)].post_info({"type": "meta"}), range(2 * rate)))
    recovery.join()

    assert all(response.status_code == 200 for response in responses)
    assert len(server.arrivals) > 2 * rate, "Some requests must have been retried"
    arrivals = sorted(server.arrivals)
    # Compare requests one full allowance apart. The margin covers thread scheduling.
    assert all(later - earlier > 0.8 for earlier, later in zip(arrivals, arrivals[rate:], strict=False))


def test_clone_after_fallback_can_use_its_own_rate(tmp_path: Path) -> None:
    """The single perp position worker keeps its faster endpoint limit after fallback."""
    session = _create_session(tmp_path, 1, "http://127.0.0.1:1")
    before = session.clone_for_worker(requests_per_second=9)
    session._pool_health.record_failure(session.rotator.current(), "unpaid", tunnel_status=402)
    after = session.clone_for_worker(requests_per_second=9)

    shared = session._direct_session.get_adapter(session.api_url)
    assert before._direct_session.get_adapter(session.api_url) is shared
    own = after._direct_session.get_adapter(session.api_url)
    assert own is not shared
    assert own.max_retries.total == shared.max_retries.total > 0
    assert after._adapter_config["requests_per_second"] == 9


def test_concurrent_proxy_failures_keep_state_file_complete(tmp_path: Path) -> None:
    """Workers report failures to one manager at the same time."""
    path = tmp_path / "proxy-state.json"
    manager = ProxyStateManager(state_path=path)
    proxies = [WebshareProxy(None, 80, f"user-{index}", "password", "FI", None) for index in range(80)]

    with ThreadPoolExecutor(max_workers=16) as executor:
        # Count while others write: both walk the same dictionary.
        list(executor.map(lambda proxy: (manager.record_failure(proxy, "refused"), manager.get_blocked_count(), manager.record_failure(proxy, "refused")), proxies))

    reloaded = ProxyStateManager(state_path=path)
    reloaded.load()
    assert reloaded.get_blocked_count() == len(proxies)
    assert {entry.failure_count for entry in reloaded._failed_proxies.values()} == {2}
    assert [item.name for item in tmp_path.iterdir()] == [path.name], "No temporary files may remain"
