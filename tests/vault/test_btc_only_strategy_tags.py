"""Check Bitcoin-only classifications in the native vault export."""

from eth_typing import HexAddress

from eth_defi.hyperliquid.tags import get_strategy_tags
from eth_defi.hyperliquid.vault_data_export import create_hyperliquid_vault_row
from eth_defi.vault.strategy_tag import STRATEGY_TAG_METADATA, StrategyTag


def test_btc_only_export() -> None:
    """Export Bitcoin-only exposure alongside the existing trading classifications.

    Check the persisted identifier, public copy and normalised native resolver
    together so the new category survives the same path as existing tags.

    :return: ``None`` after checking metadata and exported classifications.
    """
    address = "0x5ce0ce4387679de0335a3e8a1c9a7abb4f150a71"
    assert StrategyTag("btc_only") is StrategyTag.btc_only
    assert STRATEGY_TAG_METADATA[StrategyTag.btc_only] == {"label": "Bitcoin only", "description": "The strategy trades only Bitcoin"}
    expected = {StrategyTag.staff_pick, StrategyTag.perpetual_futures, StrategyTag.algorithmic_trading, StrategyTag.high_frequency_high_win_rate, StrategyTag.btc_only, StrategyTag.martingale_like}
    _, row = create_hyperliquid_vault_row(HexAddress(address.upper()), "Renamed vault", None, 1_000, None)
    assert row["_strategy_tags"] == expected
    assert get_strategy_tags(address.upper()) == expected
    get_strategy_tags(address).clear()
    assert get_strategy_tags(address) == expected
    assert get_strategy_tags("0x0000000000000000000000000000000000000001") == {StrategyTag.perpetual_futures}
