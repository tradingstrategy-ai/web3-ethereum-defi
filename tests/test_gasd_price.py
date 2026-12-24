"""Verify gas token asset selection and quote validation without network calls."""

from unittest.mock import Mock

import pytest
import requests

from eth_defi import gasd_price
from eth_defi.chain import CHAIN_GAS_TOKEN_TICKERS, CHAIN_NAMES, TESTNET_CHAIN_IDS
from eth_defi.gasd_price import get_current_gas_token_price

_NOW = 1_796_493_735
_ETH = "coingecko:ethereum"
_EXCLUDED_CHAIN_IDS = TESTNET_CHAIN_IDS | {4217, 645749, 9992, 9993, 9994, 9995, 9997, 9998, 9999}


@pytest.fixture
def http_get(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Replace the HTTP request and fix the quote validation clock."""
    get = Mock(return_value=Mock(spec=requests.Response))
    monkeypatch.setattr(gasd_price.requests, "get", get)
    monkeypatch.setattr(gasd_price, "time", lambda: _NOW)
    return get


@pytest.mark.parametrize(
    ("chain_id", "asset_key", "price", "age"),
    [
        (1, _ETH, 1356.94, 3600),
        (8453, _ETH, 1356.94, -300),
        (137, "coingecko:polygon-ecosystem-token", 0.06, 0),
        (999, "coingecko:hyperliquid", 28, 0),
        (5042, "coingecko:usd-coin", 0.998, 0),
    ],
)
def test_current_gas_token_price(http_get: Mock, chain_id: int, asset_key: str, price: int | float, age: int) -> None:
    """Resolve the native asset and return its market quote in USD."""
    http_get.return_value.json.return_value = {"coins": {asset_key: {"price": price, "timestamp": _NOW - age}}}

    actual = get_current_gas_token_price(chain_id)

    assert isinstance(actual, float)
    assert actual == pytest.approx(price)
    http_get.assert_called_once_with(f"https://coins.llama.fi/prices/current/{asset_key}", timeout=10)


def test_gas_token_coverage() -> None:
    """Require a provider asset for each supported mainnet and exclude non-priced IDs."""
    assert CHAIN_GAS_TOKEN_TICKERS.keys() <= CHAIN_NAMES.keys()
    assert CHAIN_GAS_TOKEN_TICKERS.keys().isdisjoint(_EXCLUDED_CHAIN_IDS)
    assert set(CHAIN_GAS_TOKEN_TICKERS.values()) <= gasd_price._DEFILLAMA_ASSET_KEYS.keys()


@pytest.mark.parametrize("chain_id", [9999, 998, 31337, True])
def test_unsupported_gas_token_chain(http_get: Mock, chain_id: int) -> None:
    """Reject unsupported IDs without contacting the price service."""
    with pytest.raises(ValueError, match=str(chain_id)):
        get_current_gas_token_price(chain_id)

    http_get.assert_not_called()


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"coins": []}, "missing or malformed"),
        ({"coins": {"coingecko:usd-coin": {"price": 1, "timestamp": _NOW}}}, "missing or malformed"),
        ({"coins": {_ETH: {"price": True, "timestamp": _NOW}}}, "invalid price"),
        ({"coins": {_ETH: {"price": 0, "timestamp": _NOW}}}, "invalid price"),
        ({"coins": {_ETH: {"price": float("inf"), "timestamp": _NOW}}}, "invalid price"),
        ({"coins": {_ETH: {"price": 10**400, "timestamp": _NOW}}}, "invalid price"),
        ({"coins": {_ETH: {"price": 1356.94}}}, "invalid timestamp"),
        ({"coins": {_ETH: {"price": 1356.94, "timestamp": _NOW - 3601}}}, "outside the freshness window"),
        ({"coins": {_ETH: {"price": 1356.94, "timestamp": _NOW + 301}}}, "outside the freshness window"),
    ],
)
def test_invalid_gas_token_quote(http_get: Mock, payload: object, message: str) -> None:
    """Report the chain and provider asset when quote validation fails."""
    http_get.return_value.json.return_value = payload

    with pytest.raises(ValueError, match=rf"chain 1 \(coingecko:ethereum\).*{message}"):
        get_current_gas_token_price(1)


@pytest.mark.parametrize(
    "decode_error",
    [requests.exceptions.JSONDecodeError("Expecting value", "<html>", 0), ValueError("Integer exceeds the decoder limit")],
    ids=["html", "integer-exceeds-decoder-limit"],
)
def test_undecodable_gas_token_quote(http_get: Mock, decode_error: ValueError) -> None:
    """Include quote context when the JSON decoder rejects a response body."""
    http_get.return_value.json.side_effect = decode_error

    with pytest.raises(ValueError, match=r"chain 1 \(coingecko:ethereum\).*invalid JSON"):
        get_current_gas_token_price(1)


def test_gas_token_price_http_error(http_get: Mock) -> None:
    """Surface HTTP 429 before processing any response body."""
    response = requests.Response()
    response.status_code = 429
    http_get.return_value = response

    with pytest.raises(requests.HTTPError) as error:
        get_current_gas_token_price(1)

    assert error.value.response is response


def test_gas_token_price_timeout(http_get: Mock) -> None:
    """Surface a request timeout to the caller."""
    http_get.side_effect = requests.Timeout("Request timed out")

    with pytest.raises(requests.Timeout):
        get_current_gas_token_price(1)
