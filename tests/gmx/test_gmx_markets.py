"""
Tests for GMX Markets Data Module.

This test suite verifies the functionality of the Markets class
when fetching and processing GMX market information.
"""

from types import SimpleNamespace

import pytest
from eth_utils import to_checksum_address
from eth_defi.gmx.core import markets as markets_module
from eth_defi.gmx.core.markets import Markets
from eth_defi.gmx.contracts import GMXReleaseMismatchError


def test_market_registration_filter_propagates_release_mismatch(monkeypatch):
    """Do not skip market registration filtering for a known incompatible Reader."""
    markets = Markets(SimpleNamespace(chain="arbitrum_sepolia", web3=object()))

    def raise_release_mismatch(*args: object) -> None:
        raise GMXReleaseMismatchError("Sepolia Reader is not migrated")

    monkeypatch.setattr(
        markets_module,
        "get_reader_contract",
        raise_release_mismatch,
    )

    with pytest.raises(GMXReleaseMismatchError, match="Sepolia Reader is not migrated"):
        markets._fetch_onchain_market_addresses()


def test_is_market_disabled(markets):
    """Test checking if markets are disabled."""
    available_markets = markets.get_available_markets()

    if not available_markets:
        pytest.skip("No markets available")

    market_address = next(iter(available_markets.keys()))
    market_address_hex = to_checksum_address(market_address)

    is_disabled = markets.is_market_disabled(market_address_hex)
    assert isinstance(is_disabled, bool)

    # Available markets should generally not be disabled
    assert is_disabled is False

    # Test with invalid address
    assert markets.is_market_disabled("0x0000000000000000000000000000000000000000") is True


def test_market_key_validation(markets):
    """Test error handling for invalid market keys."""
    # Test with invalid market key
    invalid_key = "0x0000000000000000000000000000000000000000"

    assert markets.get_index_token_address(invalid_key) is None
    assert markets.get_long_token_address(invalid_key) is None
    assert markets.get_short_token_address(invalid_key) is None
    assert markets.get_market_symbol(invalid_key) is None
    assert markets.get_market_info(invalid_key) is None

    # Test with invalid key for decimal factor
    with pytest.raises(KeyError):
        markets.get_decimal_factor(invalid_key)

    # Test with invalid key for synthetic check
    with pytest.raises(KeyError):
        markets.is_synthetic(invalid_key)


def test_market_data_consistency(markets):
    """Test consistency of market data across different methods."""
    available_markets = markets.get_available_markets()

    if not available_markets:
        pytest.skip("No markets available")

    market_key, market_data = next(iter(available_markets.items()))
    assert market_data["gmx_market_address"] == market_key == to_checksum_address(market_key)
    assert markets.get_market_symbol(market_key) == market_data["market_symbol"]
    assert markets.get_index_token_address(market_key) == market_data["index_token_address"]
    assert markets.get_long_token_address(market_key) == market_data["long_token_address"]
    assert markets.get_short_token_address(market_key) == market_data["short_token_address"]
    assert markets.get_decimal_factor(market_key) == market_data["market_metadata"].get("decimals", 18)
    assert markets.get_decimal_factor(market_key, long=True) == market_data["long_token_metadata"].get("decimals", 18)
    assert markets.get_decimal_factor(market_key, short=True) == market_data["short_token_metadata"].get("decimals", 18)


def test_special_wsteth_market(markets):
    """Test specific handling of the wstETH market."""
    available_markets = markets.get_available_markets()

    # Look for the specific wstETH market address
    wsteth_market_address = to_checksum_address("0x0Cf1fb4d1FF67A3D8Ca92c9d6643F8F9be8e03E5")

    if wsteth_market_address in available_markets:
        market_data = available_markets[wsteth_market_address]

        # Verify it has the correct symbol
        assert market_data["market_symbol"] == "wstETH"

        # Verify index token address is correct
        expected_index_token = to_checksum_address("0x5979D7b546E38E414F7E9822514be443A4800529")
        assert market_data["index_token_address"] == expected_index_token

        # Verify through market methods
        assert markets.get_market_symbol(wsteth_market_address) == "wstETH"
        assert markets.get_index_token_address(wsteth_market_address) == expected_index_token


def test_btc2_eth2_markets(markets):
    """Test specific handling of BTC2 and ETH2 markets."""
    available_markets = markets.get_available_markets()

    # Find BTC2 and ETH2 markets
    btc2_markets = [m for m, d in available_markets.items() if "BTC2" in d["market_symbol"]]
    eth2_markets = [m for m, d in available_markets.items() if "ETH2" in d["market_symbol"]]

    for market_address in btc2_markets + eth2_markets:
        market_data = available_markets[market_address]

        # Verify long and short tokens are the same
        assert market_data["long_token_address"] == market_data["short_token_address"]

        # Verify market symbol ends with "2"
        assert "2" in market_data["market_symbol"]

        # Verify through market methods
        assert markets.get_long_token_address(market_address) == markets.get_short_token_address(market_address)
        assert "2" in markets.get_market_symbol(market_address)

        # Verify decimal factors are consistent
        long_decimals = markets.get_decimal_factor(market_address, long=True)
        short_decimals = markets.get_decimal_factor(market_address, short=True)
        assert long_decimals == short_decimals


def test_market_metadata_consistency(markets):
    """Test that market metadata is consistent across different access methods."""
    available_markets = markets.get_available_markets()

    if not available_markets:
        pytest.skip("No markets available")

    # Test metadata consistency for multiple markets
    for market_key in list(available_markets.keys())[:3]:
        market_data = available_markets[market_key]

        # Get market info
        market_info = markets.get_market_info(market_key)
        assert market_info is not None

        # Verify metadata consistency
        assert market_info.market_metadata == market_data["market_metadata"]
        assert market_info.long_token_metadata == market_data["long_token_metadata"]
        assert market_info.short_token_metadata == market_data["short_token_metadata"]

        # Verify symbol consistency
        assert market_info.market_symbol == market_data["market_symbol"]

        # Verify address consistency
        assert market_info.index_token_address == market_data["index_token_address"]
        assert market_info.long_token_address == market_data["long_token_address"]
        assert market_info.short_token_address == market_data["short_token_address"]
