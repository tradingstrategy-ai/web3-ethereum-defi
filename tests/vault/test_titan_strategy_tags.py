"""Exercise the Titan Vault tag refresh through the numbered migration runner."""

import datetime

from eth_typing import HexAddress

from eth_defi.hyperliquid.tags import get_strategy_tags
from eth_defi.hyperliquid.vault_data_export import create_hyperliquid_vault_row
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag

#: Reviewed deployment and numbered repair under test.
TARGET = VaultSpec(9999, "0x4b0eab9444a75a03f1ef340c8beac737afa5ab09")


def test_titan_export_strategy_tags() -> None:
    """Export the maintained high-win-rate classification with its required tags.

    Case variants must resolve identically, and callers must receive a fresh
    tag set so they cannot mutate future classifications.

    :return: ``None`` after validating exported and resolved tags.
    """
    expected = {StrategyTag.staff_pick, StrategyTag.perpetual_futures, StrategyTag.algorithmic_trading, StrategyTag.high_frequency_high_win_rate}
    for address in (TARGET.vault_address, TARGET.vault_address.upper()):
        _, row = create_hyperliquid_vault_row(HexAddress(address), "Titan Vault", None, 1_000, datetime.datetime(2026, 11, 9))  # noqa: DTZ001 - Repository timestamps use naive UTC.
        assert row["_strategy_tags"] == expected
        assert get_strategy_tags(address) == expected
    get_strategy_tags(TARGET.vault_address).clear()
    assert get_strategy_tags(TARGET.vault_address) == expected
    assert get_strategy_tags("0x0000000000000000000000000000000000000001") == {StrategyTag.perpetual_futures}
