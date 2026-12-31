"""Exercise RockSteady's native strategy copy and its isolated metadata refresh."""

import pytest
from eth_typing import HexAddress

from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID
from eth_defi.hyperliquid.vault_data_export import create_hyperliquid_vault_row
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.flag import HYPERCORE_VAULT_NOTE, ROCKSTEADY_VAULT_NOTE, VaultFlag, get_notes, get_vault_special_flags, is_flagged_vault
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata

#: Frozen deployment and migration under test.
TARGET = VaultSpec(HYPERCORE_CHAIN_ID, "0xd321ad79041bdad719ba5ff42fe950e1977df439")


def test_rocksteady_native_description_and_notes() -> None:
    """Replace launch copy on native exports while preserving protocol fields.

    Both address casings must use the maintained Markdown and listing summary.
    Keep native fees, identity, links and classification flags intact.

    :return: ``None`` after checking the current scanner's exported rows.
    """
    metadata = get_handwritten_vault_metadata(TARGET.chain_id, TARGET.vault_address)
    assert metadata is not None
    for address in (TARGET.vault_address, TARGET.vault_address.upper()):
        spec, row = create_hyperliquid_vault_row(HexAddress(address), "Renamed RockSteady", "800 agents tested. Powered by Claude.", 1_000, None)
        assert spec == TARGET
        assert row["_description"] == normalise_vault_description(metadata.description)
        assert "\n\n" in row["_description"]
        assert "mean-reversion" in row["_description"]
        assert "30 markets" in row["_description"]
        assert row["_short_description"] == normalise_vault_short_description(metadata.short_description)
        assert "\n" not in row["_short_description"]
        assert "800 agents" not in row["_short_description"]
        assert row["_notes"] == ROCKSTEADY_VAULT_NOTE
        assert "4 February 2026" in row["_description"]
        assert "Research and testing" not in row["_notes"]
        assert "23.7%" not in row["_notes"]
        assert "testing figures" not in row["_notes"]
        assert "[nuwealth.ai/check](https://nuwealth.ai/check)" in row["_notes"]
        assert "[nuwealth.ai/record](https://nuwealth.ai/record)" in row["_notes"]
        assert row["_notes"].count(HYPERCORE_VAULT_NOTE) == 1
        assert row["Name"] == "Renamed RockSteady"
        assert row["Link"] == f"https://app.hyperliquid.xyz/vaults/{TARGET.vault_address}"
        assert row["Perf fee"] == pytest.approx(0.10)
        assert row["Mgmt fee"] == 0
        assert row["_flags"] == {VaultFlag.perp_dex_trading_vault}


def test_rocksteady_copy_is_address_and_chain_scoped() -> None:
    """Keep the copy descriptive and prevent leakage into unrelated products.

    An unreviewed vault retains its provider description and generic PnL note.
    The reviewed note never flags RockSteady or applies on another chain.

    :return: ``None`` after checking fallback metadata and note isolation.
    """
    address = HexAddress("0x0000000000000000000000000000000000000001")
    _, row = create_hyperliquid_vault_row(address, "Unrelated vault", "Original provider copy.", 1_000, None)
    assert row["_description"] is None
    assert row["_short_description"] == "Original provider copy."
    assert "_notes" not in row
    assert get_notes(address, chain_id=HYPERCORE_CHAIN_ID) == HYPERCORE_VAULT_NOTE
    assert get_handwritten_vault_metadata(999, TARGET.vault_address) is None
    assert get_notes(TARGET.vault_address.upper(), chain_id=TARGET.chain_id, include_defaults=False) == ROCKSTEADY_VAULT_NOTE
    assert get_notes(TARGET.vault_address, chain_id=999, include_defaults=False) is None
    assert get_vault_special_flags(TARGET.vault_address) == set()
    assert not is_flagged_vault(TARGET.vault_address)
