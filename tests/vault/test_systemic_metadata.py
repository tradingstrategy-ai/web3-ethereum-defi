"""Check Systemic Strategies' maintained vault copy and isolated migration."""

import pytest
from eth_typing import HexAddress

from eth_defi.hyperliquid.vault_data_export import create_hyperliquid_vault_row
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag

#: Exact deployment and later copy repair; tag migration 041 remains separate.
TARGET = VaultSpec(9999, "0x07fd993f0fa3a185f7207adccd29f7a87404689d")


@pytest.mark.parametrize("address", [TARGET.vault_address, TARGET.vault_address.upper()])
def test_systemic_native_copy(address: str) -> None:
    """Use handwritten copy for native rows without changing fees or tags.

    Provider marketing must not displace the maintained copy after a rescan.
    Both address casings resolve to the same reviewed deployment.

    :param address: Lowercase or uppercase native vault address.
    :return: ``None`` after checking copy and existing protocol fields.
    """
    metadata = get_handwritten_vault_metadata(TARGET.chain_id, address)
    assert metadata is not None
    spec, row = create_hyperliquid_vault_row(HexAddress(address), "Keep provider name", "Join the eternal money printer", 1_000, None)
    assert spec == TARGET
    assert row["_description"] == normalise_vault_description(metadata.description)
    assert row["_short_description"] == normalise_vault_short_description(metadata.short_description)
    assert "\n\n#### How the strategy works\n\n" in row["_description"]
    assert "\n" not in row["_short_description"]
    assert "money printer" not in row["_short_description"]
    assert row["Name"] == "Keep provider name"
    assert row["Perf fee"] == pytest.approx(0.10)
    assert StrategyTag.high_frequency_high_win_rate in row["_strategy_tags"]
    assert metadata.link == "https://tradingstrategy.ai/vaults/systemic-strategies-l-s-grids"
    assert get_handwritten_vault_metadata(999, address) is None
    assert get_handwritten_vault_metadata(9999, "0xd6e56265890b76413d1d527eb9b75e334c0c5b42") is None
