"""``fetch_leverage_tiers()`` must not query Subsquid once per market.

Freqtrade calls it inside the main loop at every markets refresh. With one query per market, a slow
indexer blocked the bot for as long as every market took to time out.

All tests are offline.
"""

from unittest.mock import MagicMock

import pytest
import requests

from eth_defi.gmx.ccxt.exchange import GMX

MARKET_COUNT = 137


def _market_token(index: int) -> str:
    """Return a mixed-case address, because markets and Subsquid may use a different case."""
    return f"0xAbC{index:037d}"


def _market_info(index: int) -> dict:
    """Return a Subsquid record with 0.5% minimum collateral and a 100 USD open interest cap."""
    return {
        "marketTokenAddress": _market_token(index).lower(),
        "minCollateralFactor": str(5 * 10**27),
        "minCollateralFactorForOpenInterestLong": "0",
        "minCollateralFactorForOpenInterestShort": str(10**26),
        "longOpenInterestUsd": "0",
        "shortOpenInterestUsd": "0",
        "maxOpenInterestLong": str(100 * 10**30),
        "maxOpenInterestShort": str(100 * 10**30),
    }


@pytest.fixture
def gmx() -> GMX:
    """Exchange with 137 markets and a mocked Subsquid client."""
    gmx = GMX.__new__(GMX)  # bypass __init__ to avoid RPC
    gmx._bulk_market_infos_by_addr = {}
    gmx._bulk_market_infos_ts = 0.0
    gmx.markets = {f"T{i}/USDC:USDC": {"info": {"market_token": _market_token(i)}} for i in range(MARKET_COUNT)}
    gmx.load_markets = MagicMock()
    gmx.market = lambda symbol: gmx.markets[symbol]
    gmx.subsquid = MagicMock()
    gmx.subsquid.get_market_count.return_value = MARKET_COUNT
    gmx.subsquid.get_market_infos.return_value = [_market_info(i) for i in range(MARKET_COUNT)]
    return gmx


def test_all_markets_share_one_query(gmx: GMX):
    """All markets get their tiers from a single request."""
    tiers = gmx.fetch_leverage_tiers()

    assert gmx.subsquid.get_market_infos.call_count == 1
    assert set(tiers) == set(gmx.markets)
    assert all(len(market_tiers) == 5 for market_tiers in tiers.values())
    # 0.5% minimum collateral is 200x, halved by the 2x buffer
    assert tiers["T0/USDC:USDC"][0]["maxLeverage"] == pytest.approx(100)


def test_side_and_tier_count_are_respected(gmx: GMX):
    """``params`` mean the same as for a single market."""
    symbol = "T0/USDC:USDC"
    params = {"side": "short", "num_tiers": 2}

    bulk = gmx.fetch_leverage_tiers([symbol], params)[symbol]

    gmx.subsquid.get_market_infos.return_value = [_market_info(0)]
    assert bulk == gmx.fetch_market_leverage_tiers(symbol, params)
    # The short side needs 1% at the full 100 USD of open interest, the long side always 0.5%
    assert [tier["maxLeverage"] for tier in bulk] == pytest.approx([100, 50])


def test_outage_is_queried_once_and_keeps_earlier_tiers(gmx: GMX):
    """An outage must not multiply the timeout by the number of markets, or lose known tiers."""
    before = gmx.fetch_leverage_tiers()

    gmx._bulk_market_infos_ts = float("-inf")  # expire the cache
    gmx.subsquid.get_market_infos.reset_mock()
    gmx.subsquid.get_market_infos.side_effect = requests.ReadTimeout("Read timed out. (read timeout=30)")

    assert gmx.fetch_leverage_tiers() == before
    assert gmx.subsquid.get_market_infos.call_count == 1


def test_outage_before_the_first_success(gmx: GMX, caplog: pytest.LogCaptureFixture):
    """Without earlier data every market gets an empty list, and the log one summary line."""
    gmx.subsquid.get_market_infos.side_effect = requests.ReadTimeout("Read timed out. (read timeout=30)")

    tiers = gmx.fetch_leverage_tiers()

    assert tiers == {symbol: [] for symbol in gmx.markets}
    assert gmx.subsquid.get_market_infos.call_count == 1
    assert [r.getMessage() for r in caplog.records if "leverage tiers" in r.getMessage()] == ["No market info for 137 of 137 markets, their leverage tiers are empty"]
