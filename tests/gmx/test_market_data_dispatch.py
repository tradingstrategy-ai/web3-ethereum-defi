"""Verify the public GMX market-data dispatch without repeated live reads."""

from unittest.mock import Mock

import pytest

from eth_defi.gmx import data
from eth_defi.gmx.config import GMXConfig


def test_market_data_reads_dispatch_to_their_own_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forward the configured chain and each market reader's response.

    :param monkeypatch: Replace network readers at the façade's import boundary.
    """
    config = Mock(spec=GMXConfig)
    market_data = data.GMXMarketData(config)
    liquidity = {"parameter": "available_liquidity", "long": {"ETH": 300.0}, "short": {"ETH": 200.0}}
    funding = {"parameter": "funding_apr", "long": {"ETH": 0.02}, "short": {"ETH": -0.02}}
    interest = {"parameter": "open_interest", "long": {"ETH": 500.0}, "short": {"ETH": 700.0}}
    borrow = {"parameter": "borrow_apr", "long": {"ETH": 0.04}, "short": {"ETH": 0.05}}
    prices = {"parameter": "gm_prices", "gm_prices": {"ETH": 1.15}}
    pool_tvl = {"ETH": {"total_tvl": 900.0}}
    glv_stats = {"GLV-USDC": {"price": 1.07}}

    routes = {
        "GetAvailableLiquidity": (market_data.get_available_liquidity, "get_data", liquidity),
        "GetFundingFee": (market_data.get_funding_apr, "get_data", funding),
        "GetOpenInterest": (market_data.get_open_interest, "get_data", interest),
        "GetBorrowAPR": (market_data.get_borrow_apr, "get_data", borrow),
        "GMPrices": (market_data.get_gm_price, "get_prices", prices),
        "GetPoolTVL": (market_data.get_pool_tvl, "get_pool_balances", pool_tvl),
        "GlvStats": (market_data.get_glv_stats, "get_glv_stats", glv_stats),
    }
    for reader_name, (_, reader_method, response) in routes.items():
        reader = Mock()
        getattr(reader.return_value, reader_method).return_value = response
        monkeypatch.setattr(data, reader_name, reader)

    for reader_name, (method, _, response) in routes.items():
        assert method() == response
        getattr(data, reader_name).assert_called_once_with(config)
