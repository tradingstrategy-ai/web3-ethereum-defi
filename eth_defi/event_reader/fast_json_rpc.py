"""JSON-RPC decoding optimised for web3.py.

Monkey-patches the JSON decoder to use meteorjson.
"""

import logging
import threading
from json import JSONDecodeError
from typing import Any, cast

import meteorjson
from web3 import Web3
from web3._utils.caching.caching_utils import generate_cache_key
from web3.providers import JSONBaseProvider
from web3.providers.rpc import HTTPProvider
from web3.types import RPCEndpoint, RPCResponse

from eth_defi.compat import get_response_from_post_request, sessions
from eth_defi.rpc_url import redact_rpc_urls, register_rpc_url
from eth_defi.utils import get_url_domain

logger = logging.getLogger(__name__)


last_headers_storage = threading.local()


class PartialHttpResponseException(JSONDecodeError):
    """IPCProvider expects JSONDecodeErrors, not value errors."""


def _fast_decode_rpc_response(raw_response: bytes) -> RPCResponse:
    """Decode an RPC response and preserve web3.py's partial-read signal.

    Use a strict decoder because RPC replies containing non-finite numbers
    must keep the same error behaviour as other invalid JSON.
    """
    try:
        decoded = meteorjson.loads(raw_response)
    except ValueError as e:
        # We received partial JSON-RPC response over IPC.
        # Signal the underlying stack to keep reading
        # See IPCProvider.make_request()
        raise PartialHttpResponseException("Suspected partial HTTP response", "", 0) from e
    return cast(RPCResponse, decoded)


def _make_request(self, method: RPCEndpoint, params: Any) -> RPCResponse:
    """Add response headers logging in case of exception raised."""

    register_rpc_url(str(self.endpoint_uri))
    request_data = self.encode_rpc_request(method, params)

    # Clear the last headers
    last_headers_storage.headers = {}

    request_kwargs = self.get_request_kwargs()

    # The requests library accepts timeout as a (connect_timeout, read_timeout) tuple,
    # but this value leaks into web3's HTTPSessionManager.cache_and_return_session()
    # which passes it to threading.Timer() on session cache eviction.
    # threading.Timer expects a single float, not a tuple, causing:
    #   TypeError: '>' not supported between instances of 'tuple' and 'int'
    # We flatten the tuple to the read timeout value to prevent the crash.
    timeout = request_kwargs.get("timeout")
    if isinstance(timeout, tuple):
        request_kwargs = {**request_kwargs, "timeout": timeout[1]}

    try:
        raw_response = get_response_from_post_request(
            self.endpoint_uri,
            data=request_data,
            **request_kwargs,
        )
    except Exception as e:
        # Low level network error like ConnectionErro
        last_headers_storage.headers = {"exception": redact_rpc_urls(str(e)), "method": method, "endpoint_uri": get_url_domain(self.endpoint_uri)}
        raise

    counter = getattr(last_headers_storage, "counter", 0)
    counter += 1
    last_headers_storage.counter = counter

    # Always record headers so they are available for debugging
    # JSON-RPC errors (e.g. -32600) that arrive as HTTP 200
    # as well as HTTP-level errors (status >= 300).
    thread_id = threading.get_ident()
    headers_id = f"{counter}-{thread_id}"
    last_headers_storage.headers = {k: v for k, v in raw_response.headers.items()}
    last_headers_storage.headers["method"] = method
    last_headers_storage.headers["endpoint_uri"] = get_url_domain(self.endpoint_uri)
    last_headers_storage.headers["status_code"] = raw_response.status_code
    last_headers_storage.headers["headers-track-id"] = headers_id
    if raw_response.status_code >= 400:
        last_headers_storage.headers["status_text"] = raw_response.text

    raw_response.raise_for_status()

    try:
        decoded = _fast_decode_rpc_response(raw_response.content)
        return decoded
    except Exception as e:
        logger.error(
            "Unexpected decode RPC response error: %s, current provider ID is %s",
            str(e),
            raw_response.headers.get("x-drpc-provider-id", ""),
            extra={"response_headers": raw_response.headers},
        )
        raise


def patch_provider(provider: JSONBaseProvider):
    """Monkey-patch web3.py provider for faster JSON decoding and additional logging."""
    if isinstance(provider, HTTPProvider):
        provider.make_request = _make_request.__get__(provider)
    provider.decode_rpc_response = _fast_decode_rpc_response


def reset_http_session(provider: HTTPProvider) -> None:
    """Drop the current thread's cached HTTP connection for an endpoint.

    The next patched request creates a new :class:`requests.Session` while
    retaining the provider's middleware, accounting and diagnostics.

    :param provider:
        HTTP provider whose cached connection is reset.
    :return:
        Always ``None``.
    """
    # get_response_from_post_request() uses Web3.py's HTTPSessionManager, whose
    # cache key is exactly the current thread id plus endpoint URI. Reusing this
    # key lets us evict the stale connection without replacing or reconstructing
    # the configured HTTPProvider and its potentially sensitive request settings.
    cache_key = generate_cache_key(f"{threading.get_ident()}:{provider.endpoint_uri}")
    with sessions._lock:
        # Remove the session while holding the manager's own lock so the next
        # request in this thread cannot retrieve the connection being retired.
        session = sessions.session_cache.pop(cache_key)
    if session is not None:
        # Closing after removal releases the old keep-alive socket. The next RPC
        # call will create a new session and may reach a different load-balancer
        # backend, which is the recovery needed by the Derive incident.
        session.close()


def patch_web3(web3: Web3):
    """Monkey-patch web3.py provider for faster JSON decoding and additional logging.

    This greatly improves JSON-RPC API access speeds, when fetching
    multiple and large responses.

    Example:

    .. code-block:: python

        from eth_defi.event_reader.fast_json_rpc import patch_web3

        patch_web3(web3)
    """
    patch_provider(web3.provider)


def get_last_headers() -> dict:
    """Get last HTTP reply headers of the JSON-RPC API call.

    - Debug for RPC providers
    - Gives insight for routing of proxy providers like dRPC so you can disable faulty market place providers

    Example output:

    .. code-block:: none

        {'Date': 'Wed, 09 Apr 2025 14:56:48 GMT', 'Content-Type': 'application/json', 'Content-Length': '112', 'Connection': 'keep-alive', 'access-control-allow-origin': '*', 'Content-Encoding': 'gzip', 'vary': 'Accept-Encoding', 'x-drpc-owner-id': '2580e13b-d8a6-48a3-bdaa-67bc5972c7f5', 'x-drpc-owner-tier': 'paid', 'x-drpc-provider-id': 'drpc-core-free', 'x-drpc-trace-id': '3ac007d0de35bae3d390789476db31cd', 'strict-transport-security': 'max-age=31536000; includeSubDomains', 'cf-cache-status': 'DYNAMIC', 'Server': 'cloudflare', 'CF-RAY': '92dada6e5a7aed3f-SJC'}

    :return:
        Last HTTP reply headers from the JSON-RPC call.
    """
    return getattr(last_headers_storage, "headers", {})
