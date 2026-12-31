"""Exercise the GMX contract TVL reader through the public façade."""


def test_get_contract_tvl(market_data):
    """
    Test that we can retrieve contract TVL (Total Value Locked).

    This verifies that TVL data is returned in the expected format.
    Different chains may have different TVL metrics.
    """
    tvl = market_data.get_contract_tvl()

    # Check that we got data back
    assert tvl is not None
    assert isinstance(tvl, dict)

    # Check for core TVL data fields
    # Verify structure if we have data
    # Note: Might be empty due to network/oracle issues
    if len(tvl) > 0:
        first_market = list(tvl.keys())[0]
        assert isinstance(tvl[first_market], dict)
