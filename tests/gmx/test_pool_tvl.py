"""Validate the live GMX pool TVL and market-token mapping."""

from eth_utils import is_address
from flaky import flaky

from eth_defi.gmx.contracts import NETWORK_TOKENS
from eth_defi.gmx.core.pool_tvl import GetPoolTVL


@flaky(max_runs=3, min_passes=1)
def test_get_pool_tvl_direct_call(chain_name: str, get_pool_tvl: GetPoolTVL) -> None:
    """Check reported TVL, two-token pairs and synthetic pools from one read.

    The GMX DataStore read can return an empty result during provider outages.
    Keep the existing retry budget and require a populated response.

    :param chain_name: Chain for the expected collateral token addresses.
    :param get_pool_tvl: Reader bound to the configured live chain.
    """
    markets = get_pool_tvl.get_data()
    assert markets, f"No pool TVL returned for {chain_name}"

    tokens = NETWORK_TOKENS[chain_name]
    eth_tokens = {tokens["WETH"].lower(), tokens["wstETH"].lower()}
    btc_token = tokens["WBTC"].lower()
    usdc_token = tokens["USDC"].lower()

    for market, details in markets.items():
        tvl = details["total_tvl"]
        long_token = details["long_token"]
        short_token = details["short_token"]
        assert isinstance(tvl, (float, int)) and tvl >= 0, market
        assert long_token.startswith("0x") and is_address(long_token), market
        assert short_token.startswith("0x") and is_address(short_token), market
        long_token = long_token.lower()
        short_token = short_token.lower()

        if market.endswith("2") or "BTC2" in market or "ETH2" in market:
            assert long_token == short_token, market
            if "BTC2" in market or "ETH2" in market:
                assert tvl > 0, market
        elif "UNKNOWN" not in market:
            assert long_token != short_token, market

        if "ETH" in market and "2" not in market:
            assert long_token in eth_tokens, market
        if "BTC" in market and "2" not in market:
            assert (long_token, short_token) == (btc_token, usdc_token), market
        if "USDC" in market:
            assert (long_token, short_token) == (usdc_token, usdc_token), market
