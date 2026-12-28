"""Check +convexity's native export and isolated persisted tag refresh."""

from eth_typing import HexAddress

from eth_defi.hyperliquid.tags import get_strategy_tags
from eth_defi.hyperliquid.vault_data_export import create_hyperliquid_vault_row
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag

#: Reviewed +convexity native deployment and its field-only migration.
TARGET = VaultSpec(9999, "0x5661a070eb13c7c55ac3210b2447d4bea426cbf5")
EXPECTED_TAGS = {StrategyTag.btc_only, StrategyTag.positive_convexity, StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.perpetual_futures}


def test_convexity_native_export() -> None:
    """Export the assigned strategy profile alongside the native futures default.

    Resolve by address even when a vault is renamed, preserving the default
    classification for unrelated native vaults.

    :return: ``None`` after checking the resolver and exported metadata.
    """
    _, row = create_hyperliquid_vault_row(HexAddress(TARGET.vault_address.upper()), "Renamed vault", None, 1_000, None)
    assert row["_strategy_tags"] == EXPECTED_TAGS
    assert get_strategy_tags(TARGET.vault_address.upper()) == EXPECTED_TAGS
    assert get_strategy_tags("0x0000000000000000000000000000000000000001") == {StrategyTag.perpetual_futures}
