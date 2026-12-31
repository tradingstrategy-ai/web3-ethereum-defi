from eth_defi.gmx.ccxt.exchange import GMX


def test_describe_ccxt_gmx() -> None:
    """See what features we are supporting and they are correctly marked supported.

    - Go through CCXT feature matrix
    - This will be read by FreqTrade and other libraries when used with CCXT adapters
    """
    exchange = GMX(config=None)
    description = exchange.describe()
    assert description["id"] == "gmx"
    has = description["has"]

    # Check features that are actually marked as True
    assert has["fetchTicker"] is True
    assert has["fetchTrades"] is True
    assert has["publicAPI"] is True
    assert has["privateAPI"] is True
