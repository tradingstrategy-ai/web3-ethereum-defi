"""Regression tests for the JSON decoding path patched into web3.py."""

import gzip
import math

import pytest
from web3 import HTTPProvider

from eth_defi.event_reader.fast_json_rpc import PartialHttpResponseException, patch_provider


@pytest.fixture
def provider() -> HTTPProvider:
    """Patch the decoder that the web3.py provider uses for replies."""
    provider = HTTPProvider()
    patch_provider(provider)
    return provider


def test_fast_json_rpc_decodes_response(provider: HTTPProvider) -> None:
    """The fast reader returns the ordinary JSON-RPC response mapping."""
    response = provider.decode_rpc_response(b'{"jsonrpc":"2.0","id":1,"result":"0x2a"}')

    assert response == {"jsonrpc": "2.0", "id": 1, "result": "0x2a"}


@pytest.mark.parametrize(
    "response",
    [
        b'{"jsonrpc":"2.0","id":1,"result":',
        gzip.compress(b'{"jsonrpc":"2.0","id":1,"result":"0x2a"}'),
    ],
)
def test_fast_json_rpc_signals_invalid_response(provider: HTTPProvider, response: bytes) -> None:
    """web3.py receives its partial-read signal for malformed replies."""
    with pytest.raises(PartialHttpResponseException):
        provider.decode_rpc_response(response)


def test_fast_json_rpc_accepts_non_finite_numbers(provider: HTTPProvider) -> None:
    """The patched provider preserves the decoder's relaxed numeric behaviour."""
    response = provider.decode_rpc_response(b'{"jsonrpc":"2.0","id":1,"result":[NaN,1e400]}')

    assert math.isnan(response["result"][0])
    assert response["result"][1] == math.inf
