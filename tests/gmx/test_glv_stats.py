"""
Tests for GMX GLV Stats Data Retrieval Module.
"""

import math
from decimal import Decimal


import pytest

from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.gmx.core.glv_stats import GlvStats
from eth_defi.token import fetch_erc20_details

#: Dust-supply MET market that exposed invalid GM price ceilings on 2026-10-22.
MET_MARKET = "0xbA30e198CFFeBEf0A84D6943cC8B2e356E324112"


def test_glv_price_calculation(get_glv_stats: GlvStats) -> None:
    """Check finite GLV prices and balance-weighted composition values.

    GM and GLV share supplies are independent. A dust GM supply can produce
    an enormous per-token price while its actual GLV holding has modest value.

    :param get_glv_stats: Live GLV statistics provider.
    :return: ``None`` after checking non-empty valuation coverage.
    """
    results = get_glv_stats.get_glv_stats_multicall()

    assert any("glv_price" in data for data in results.values()), "No GLVs with price data"
    for glv_address, glv_data in results.items():
        assert glv_data["glv_address"] == glv_address
        price = glv_data.get("glv_price")
        if price is not None:
            assert math.isfinite(price) and price > 0
            assert glv_data["markets_metadata"], "No market composition available"

        total_value = 0.0
        for address, market in glv_data.get("markets_metadata", {}).items():
            assert address == market["address"]
            assert address in glv_data["glv_market_addresses"]
            assert market["market symbol"]
            balance = market["balance"]
            gm_price = market["gm price"]
            assert math.isfinite(balance) and balance >= 0
            assert math.isfinite(gm_price)
            total_value += balance * gm_price
        if price is not None:
            assert math.isfinite(total_value) and total_value > 0


def test_empty_glv_handling(gmx_config):
    """Test handling of empty GLV data."""

    # Create a mock GLV reader that returns empty data
    class MockGlvReader:
        def call(self):
            return []

    # Replace the GLV reader contract with our mock
    class MockGlvStats(GlvStats):
        def __init__(self, config, filter_swap_markets=True):
            super().__init__(config, filter_swap_markets)
            self._glv_reader_contract = MockGlvReader()

        def _get_glv_info_list(self):
            return {}

    # Run the test
    glv_stats = MockGlvStats(gmx_config)
    results = glv_stats.get_glv_stats_multicall()

    # Should return empty dictionary
    assert results == {}, "Empty GLV data should return empty dictionary"


def test_gm_price_matches_pool_value(get_glv_stats: GlvStats) -> None:
    """Verify real GM reader prices against pool value and same-block supply.

    Check a representative market and Arbitrum's dust-supply MET market.
    The reader uses signed pool value and a one-dollar zero-supply default:
    https://github.com/gmx-io/gmx-synthetics/blob/main/contracts/market/MarketUtils.sol.

    :param get_glv_stats: Live GLV statistics provider.
    :return: ``None`` after checking the reader formula and decoded USD price.
    """
    results = get_glv_stats.get_glv_stats_multicall()
    assert results, "No GLVs found"
    glv_address, glv_data = next(iter(results.items()))
    assert glv_data["markets_metadata"], "No market composition available"
    market_addresses = {next(iter(glv_data["markets_metadata"]))}
    if get_glv_stats.config.chain == "arbitrum":
        market_addresses.add(MET_MARKET)

    web3 = get_glv_stats.config.web3
    block = web3.eth.block_number
    for market_address in sorted(market_addresses):
        call = get_glv_stats.create_gm_price_call(glv_address, market_address)
        assert call is not None, f"No price call for {market_address}"
        result = call.call_as_result(web3, block_identifier=block)
        assert result.success, f"Price read failed for {market_address}"
        price_raw = int.from_bytes(result.result[:32], "big", signed=True)
        pool_value_raw = int.from_bytes(result.result[32:64], "big", signed=True)
        token = fetch_erc20_details(web3, market_address)
        supply_raw = token.contract.functions.totalSupply().call(block_identifier=block)
        if supply_raw == 0:
            assert price_raw == 10**30
        else:
            # Solidity signed division truncates towards zero.
            expected_raw = abs(pool_value_raw) * 10**18 // supply_raw
            if pool_value_raw < 0:
                expected_raw = -expected_raw
            assert price_raw == expected_raw

        price = get_glv_stats.extract_gm_price({f"gm_price_{market_address}": result}, market_address)
        assert math.isfinite(price)
        assert price == pytest.approx(float(Decimal(price_raw) / Decimal(10**30)))


@pytest.mark.parametrize("price_raw", [15 * 10**29, 239 * 10**49, 10**30, 0, -2 * 10**30], ids=["ordinary", "dust-supply", "zero-supply-default", "zero", "negative"])
def test_extract_gm_price_signed(price_raw: int) -> None:
    """Decode ordinary, dust-supply, zero and distressed GM prices.

    Construct signed ABI results without a provider, so unsigned decoding or
    clamping fails deterministically even when live pool conditions change.

    :param price_raw: Signed reader price with 30 decimal places.
    :return: ``None`` after checking the decoded USD value.
    """
    call = EncodedCall(address=MET_MARKET, data=b"", func_name="getMarketTokenPrice", extra_data={})
    result = EncodedCallResult(call=call, success=True, result=price_raw.to_bytes(32, "big", signed=True) + bytes(32), block_identifier=1)
    stats = GlvStats.__new__(GlvStats)
    price = stats.extract_gm_price({f"gm_price_{MET_MARKET}": result}, MET_MARKET)
    assert price == pytest.approx(float(Decimal(price_raw) / Decimal(10**30)))
