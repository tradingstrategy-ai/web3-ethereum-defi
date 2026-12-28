"""Live GM prices for traders, deposits and withdrawals."""

import math

from eth_defi.gmx.core.gm_prices import GetGMPrices


def test_get_gm_prices_comprehensive_data(chain_name: str, get_gm_prices: GetGMPrices) -> None:
    """Expose finite signed prices for each supported pricing mode."""
    data = get_gm_prices.get_data()
    assert data["parameter"] == "gm_prices_all_types"
    assert data["chain"] == chain_name
    assert isinstance(data["timestamp"], int)

    price_types = data["price_types"]
    markets = price_types["traders"].keys()
    assert markets, "No live GM prices returned"
    assert set(data["markets"]) == markets
    assert data["total_markets"] == len(markets)

    for mode in ("traders", "deposits", "withdrawals"):
        prices = price_types[mode]
        assert prices.keys() == markets
        assert data["metadata"][f"total_markets_{mode}"] == len(markets)
        assert all(isinstance(price, float) and math.isfinite(price) for price in prices.values())
