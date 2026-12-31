"""Preserve persisted Lagoon descriptions when provider copy is missing."""

import copy
import logging

import pytest

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.vaultdb import VaultDatabase

TARGET = VaultSpec(1, "0x16b85563902556d205f5c2b4485df3d26b153f96")
OTHER = VaultSpec(8453, TARGET.vault_address)


@pytest.mark.parametrize("outcome", ["unavailable", "success"])
def test_scanner_retains_repaired_text_after_empty_read(outcome: str, caplog: pytest.LogCaptureFixture) -> None:
    """A fresh production cache cannot erase a migration-filled description.

    Only Lagoon rows opt into this merge; normal provider deletion of text is
    reported for review rather than silently wiping a published description.
    """
    caplog.set_level(logging.INFO)
    row = {"Name": "Known vault", "Protocol": "Lagoon Finance", "features": {ERC4626Feature.lagoon_like}, "_description": "Repaired long text.", "_short_description": "Repaired summary.", "_notes": "Operator note"}
    database = VaultDatabase(rows={TARGET: copy.deepcopy(row)})
    new = row | {"_description": None, "_short_description": "", "_lagoon_metadata_outcome": outcome, "_lagoon_metadata_fetched_at": None}
    database._merge_rows({TARGET: new})
    assert database.rows[TARGET]["_description"] == row["_description"]
    assert database.rows[TARGET]["_short_description"] == row["_short_description"]
    assert database.rows[TARGET]["_notes"] == row["_notes"]
    assert "age unknown" in caplog.text
    database._merge_rows({TARGET: new | {"_description": "Updated provider strategy."}})
    assert database.rows[TARGET]["_description"] == "Updated provider strategy."
    # Other protocols retain their previous replacement semantics.
    database.rows[OTHER] = row | {"features": set()}
    database._merge_rows({OTHER: new | {"features": set()}})
    assert database.rows[OTHER]["_description"] is None
