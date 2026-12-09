"""Middleware tests.

Note that request retry middleware is currently a bit hard to test,
so we contain only partial coverage.
"""

import os

import pytest
import requests
from requests import Response, HTTPError
from web3 import HTTPProvider, Web3, EthereumTesterProvider
from web3.exceptions import Web3RPCError

from eth_defi.chain import install_chain_middleware, install_retry_middleware, install_api_call_counter_middleware
from eth_defi.middleware import is_retryable_http_exception
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.provider.rpc_proxy import default_failure_handler

JSON_RPC_POLYGON = os.environ.get("JSON_RPC_POLYGON", "https://polygon-rpc.com")


@pytest.fixture()
def web3():
    """Live Polygon web3 instance."""
    web3 = create_multi_provider_web3(JSON_RPC_POLYGON)
    return web3


def test_too_many_requests_is_retryable():
    """Check if detect too many requests as retryable exception."""

    resp = Response()
    resp.status_code = 429

    exc = HTTPError(response=resp)
    assert is_retryable_http_exception(exc)


def test_connection_error_is_retryable():
    """Check if detect too many requests as retryable exception."""
    exc = requests.exceptions.ConnectionError()
    assert is_retryable_http_exception(exc)


def test_with_retry(web3):
    """Normal API request with retry middleware."""
    assert web3.eth.block_number > 0


def test_pokt_network_broken():
    """Test for Internal server error from Pokt relay."""
    exc = ValueError({"message": "Internal JSON-RPC error.", "code": -32603})
    assert is_retryable_http_exception(exc)


def test_missing_trie_node_is_retryable():
    """Treat missing archive state as a provider failover condition.

    Geth returns the generic ``-32000`` code for both genuine execution errors
    and missing archive state, so the message must drive this classification.

    :return:
        None.
    """
    exc = ValueError(
        {
            "message": "missing trie node a3913821 (path) state is not available",
            "code": -32000,
        }
    )
    assert is_retryable_http_exception(exc)


def test_drpc_pruned_history_is_retryable():
    """Retry dRPC's pruned-replica error through the fallback provider.

    dRPC's load balancer occasionally routes an archive request to a pruned
    node, which answers code ``4444``; the next request reaches another node.
    The payload was seen on Ethereum in CI on 2026-10-29.

    :return:
        None.
    """
    exc = ValueError(
        {
            "code": 4444,
            "message": "pruned history unavailable: requested 21144431, earliest available 26288382",
        }
    )
    assert is_retryable_http_exception(exc)


def test_erpc_block_not_available_is_retryable() -> None:
    """Fail over when an eRPC gateway refuses a block under its own error code.

    Goldsky's eRPC gateway answers ``-32014``, which is not in the retryable
    code list, so the message must drive this classification. The payload was
    seen on HyperEVM on 2026-12-09; see issue #1885.

    :return:
        None.
    """
    exc = ValueError({"code": -32014, "message": "block not available: upstream does not have the requested block yet"})
    assert is_retryable_http_exception(exc)


def test_pruned_node_errors_are_retried_by_rpc_proxy() -> None:
    """Retry other pruned-node wordings through the fallback provider and the Anvil RPC proxy.

    Other pruned nodes behind dRPC's load balancer answer code ``-32000``
    with their client's own message. Anvil forks fetch account state lazily
    through :py:class:`eth_defi.provider.rpc_proxy.RPCProxy`, so an error the
    proxy does not retry fails a fork test with "failed to get account".
    The payloads were seen on Ethereum and Arbitrum in CI on 2026-12-01.

    :return:
        None.
    """
    for message in [
        "old data not available due to pruning: requested block 25598869, history is available from block 26275859",
        "historical state 53fbdd1696d27c777192488cadda5349d6eadb1acdb3336704b8c0df95179cd4 is not available",
    ]:
        error = {"code": -32000, "message": message}
        assert is_retryable_http_exception(ValueError(error))
        assert default_failure_handler(200, {"jsonrpc": "2.0", "id": 1, "error": error})

    # A genuine execution revert with the same code must still fail fast.
    assert not default_failure_handler(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "execution reverted"}})


def test_web3_rpc_error_retryable():
    """Check Web3RPCError uses JSON-RPC codes for retry decisions."""
    exc = Web3RPCError(
        "{'message': 'Internal JSON-RPC error.', 'code': -32603}",
        rpc_response={"jsonrpc": "2.0", "id": 1, "error": {"message": "Internal JSON-RPC error.", "code": -32603}},
    )
    assert is_retryable_http_exception(exc)


def test_web3_rpc_error_not_retryable():
    """Check Web3RPCError does not retry genuine execution reverts."""
    exc = Web3RPCError(
        "{'message': 'execution reverted', 'code': 3}",
        rpc_response={"jsonrpc": "2.0", "id": 1, "error": {"message": "execution reverted", "code": 3}},
    )
    assert not is_retryable_http_exception(exc)


def test_api_counter():
    """Test API counter middleware."""
    tester = EthereumTesterProvider()
    web3 = Web3(tester)

    counter = install_api_call_counter_middleware(web3)

    # Make an API call
    _ = web3.eth.chain_id

    assert counter["total"] == 1
    assert counter["eth_chainId"] == 1

    _ = web3.eth.block_number

    assert counter["total"] == 2
    assert counter["eth_blockNumber"] == 1
