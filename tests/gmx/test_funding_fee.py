"""Live response coverage for funding APR."""

from eth_defi.gmx.config import GMXConfig
from eth_defi.gmx.core.funding_fee import GetFundingFee


def test_live_response(gmx_config: GMXConfig, chain_name: str) -> None:
    """Check that the live reader produces both sides for supported markets."""
    result = GetFundingFee(gmx_config).get_data()
    expected = {"ETH", "BTC", "ARB"} if chain_name == "arbitrum" else {"AVAX", "ETH", "BTC"}

    assert result["parameter"] == "funding_apr"
    assert expected.intersection(result["long"]), "Missing representative markets"
    assert result["long"].keys() == result["short"].keys()
    assert not any(symbol.startswith("SWAP") for symbol in result["long"])
    for side in ("long", "short"):
        assert all(isinstance(value, float) for value in result[side].values())
