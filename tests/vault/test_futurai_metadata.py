"""Check FuturAI Labs attribution, native tags and isolated migration scope."""

import pytest
from eth_typing import HexAddress

from eth_defi.hyperliquid.vault_data_export import create_hyperliquid_vault_row
from eth_defi.vault.curator import identify_curator
from eth_defi.vault.strategy_tag import StrategyTag

#: Two live vaults and their operator's closed breakout vault.
ADDRESSES = (
    "0xb65dd7c56afbf3b272ab5fc49be44b47dca18003",
    "0x53375ca9a649f337d83d0834fec0db97640a2a06",
    "0xbefed76a71682b1dc48cca5a10f397cbc492a216",
)

#: Public native export tags for the reviewed Medium Volatility vault.
MEDIUM_VOLATILITY_TAGS = {
    StrategyTag.staff_pick,
    StrategyTag.perpetual_futures,
    StrategyTag.algorithmic_trading,
    StrategyTag.long_short_portfolio,
    StrategyTag.leveraged_portfolio,
    StrategyTag.daily_rebalance,
}


@pytest.mark.parametrize("address", ADDRESSES)
def test_futurai_attribution_and_native_tags(address: str) -> None:
    """Resolve renamed native vaults while preserving their distinct strategies.

    Exact mappings must work for mixed-case addresses and remain scoped to
    Hypercore. Native exports must carry the same reviewed tags.

    :param address: Reviewed native vault address.
    :return: ``None`` after checking attribution, scope and tags.
    """
    args = {"vault_token_symbol": "", "vault_name": "Renamed vault", "vault_address": address.upper(), "protocol_slug": "hyperliquid"}
    if address == ADDRESSES[0]:
        assert identify_curator(chain_id=9999, **args) == "futurai-labs"
        assert identify_curator(chain_id=999, **args) is None
    _, row = create_hyperliquid_vault_row(HexAddress(address.upper()), "Renamed vault", None, 1_000, None)
    expected = {StrategyTag.staff_pick, StrategyTag.perpetual_futures, StrategyTag.directional_trading}
    if address == ADDRESSES[2]:
        expected.add(StrategyTag.trend_following)
    else:
        expected.update({StrategyTag.algorithmic_trading, StrategyTag.mean_reversion, StrategyTag.high_frequency_high_win_rate, StrategyTag.martingale_like})
    assert row["_strategy_tags"] == (MEDIUM_VOLATILITY_TAGS if address == ADDRESSES[1] else expected)
