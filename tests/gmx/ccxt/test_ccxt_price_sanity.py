"""
Integration tests for price sanity checks in CCXT exchange.

This test suite makes real API calls to verify price sanity check integration
with the CCXT exchange wrapper.
"""

import pytest

from eth_defi.gmx.ccxt.exchange import GMX
from eth_defi.gmx.config import GMXConfig
from eth_defi.gmx.price_sanity import (
    PriceSanityAction,
    PriceSanityCheckConfig,
)
from eth_defi.provider.multi_provider import create_multi_provider_web3


def test_fetch_ticker_with_price_sanity_default(chain_rpc_url):
    """Test fetch_ticker includes price sanity check with default config.

    Makes real API calls to GMX on Arbitrum.
    """
    # Create GMX exchange with default price sanity config
    web3 = create_multi_provider_web3(chain_rpc_url)
    config = GMXConfig(web3)

    # Initialize exchange (uses default PriceSanityCheckConfig)
    gmx = GMX(config=config)
    gmx.load_markets()

    # Fetch ticker for ETH/USDC:USDC
    ticker = gmx.fetch_ticker("ETH/USDC:USDC")

    # Verify ticker structure
    assert ticker is not None
    assert "last" in ticker
    assert "info" in ticker

    # Verify price sanity check was performed
    assert "price_sanity_check" in ticker["info"]

    sanity_check = ticker["info"]["price_sanity_check"]
    assert "passed" in sanity_check
    assert "deviation_percent" in sanity_check
    assert "oracle_price_usd" in sanity_check
    assert "ticker_price_usd" in sanity_check
    assert "action_taken" in sanity_check

    # Verify prices are reasonable
    assert sanity_check["oracle_price_usd"] > 0
    assert sanity_check["ticker_price_usd"] > 0

    print(f"ETH/USDC:USDC - Oracle: ${sanity_check['oracle_price_usd']:.2f}, Ticker: ${sanity_check['ticker_price_usd']:.2f}, Deviation: {sanity_check['deviation_percent']:.4%}")


def test_fetch_ticker_with_custom_sanity_config(chain_rpc_url):
    """Test fetch_ticker with custom price sanity configuration.

    Makes real API calls with custom threshold.
    """
    web3 = create_multi_provider_web3(chain_rpc_url)
    config = GMXConfig(web3)

    # Create custom sanity config with strict threshold
    sanity_config = PriceSanityCheckConfig(
        enabled=True,
        threshold_percent=0.01,  # 1%
        action=PriceSanityAction.use_oracle_warn,
    )

    gmx = GMX(config=config, price_sanity_config=sanity_config)
    gmx.load_markets()

    ticker = gmx.fetch_ticker("ETH/USDC:USDC")

    assert ticker is not None
    assert "price_sanity_check" in ticker["info"]

    sanity_check = ticker["info"]["price_sanity_check"]

    # Even if check fails, should still return ticker (with oracle price if action is use_oracle_warn)
    assert ticker["last"] > 0


def test_fetch_ticker_disabled_sanity_check(chain_rpc_url):
    """Test fetch_ticker with disabled price sanity check.

    Makes real API calls but sanity check should be bypassed.
    """
    web3 = create_multi_provider_web3(chain_rpc_url)
    config = GMXConfig(web3)

    # Disable sanity checks
    sanity_config = PriceSanityCheckConfig(enabled=False)

    gmx = GMX(config=config, price_sanity_config=sanity_config)
    gmx.load_markets()

    ticker = gmx.fetch_ticker("ETH/USDC:USDC")

    assert ticker is not None
    assert ticker["last"] > 0

    # When disabled, price_sanity_check should not be in info
    # (or if present, should indicate it was skipped)
    if "price_sanity_check" in ticker["info"]:
        # If the check ran anyway, that's a bug
        pytest.fail("Price sanity check should not run when disabled")


def test_fetch_ticker_multiple_markets(chain_rpc_url):
    """Test price sanity checks work for multiple markets.

    Makes real API calls for different markets.
    """
    web3 = create_multi_provider_web3(chain_rpc_url)
    config = GMXConfig(web3)

    gmx = GMX(config=config)
    gmx.load_markets()

    # Test multiple markets
    markets_to_test = ["ETH/USDC:USDC", "BTC/USDC:USDC"]

    for symbol in markets_to_test:
        if symbol not in gmx.markets:
            continue

        ticker = gmx.fetch_ticker(symbol)

        assert ticker is not None
        assert ticker["last"] > 0

        # All should have sanity checks
        if "price_sanity_check" in ticker["info"]:
            sanity_check = ticker["info"]["price_sanity_check"]
            assert "passed" in sanity_check
            assert "deviation_percent" in sanity_check

            print(f"{symbol} - Deviation: {sanity_check['deviation_percent']:.4%}")
