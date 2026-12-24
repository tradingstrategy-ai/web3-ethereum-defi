# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Correct the persisted listing status, website and descriptions for Regime Vault.

Purpose: Use the verified operator website for BTC DCA - Regime Vault.
Scope: One existing Base Lagoon vault, limited to its link, flags, notes and descriptions.
Branch: review-rvdca-vault-blacklist-flag
PR title: fix: verify and describe Regime Vault
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1846
Preserves: Other flags, custom notes, prices, leads and scanner state.
Expected: At most one updated metadata row. Safe to retry.

LLM-generated operational migration. Review before applying.
"""

from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_VERIFIED_OPERATOR_SITES
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.flag import MISSING_IN_PROTOCOL_FRONTEND, UNCONFIRMED_PROTOCOL_LISTING, VaultFlag, get_vault_special_flags
from eth_defi.vault.handwritten_metadata import REGIME_VAULT_METADATA
from eth_defi.vault_protocols.migration import MigrationContext

#: BTC DCA - Regime Vault on Base.
TARGET = VaultSpec(8453, "0x87b433543660001cf64ad50afc51cc2a27e73e1d")


def migrate(context: MigrationContext) -> None:
    """Replace the catalogue-derived warning on the reviewed Lagoon vault.

    Keep manual flags and notes while matching the scanner's website override.

    :param context: Runner-owned metadata and preview state.
    :return: None after recording the metadata change.
    :raises ValueError: If the existing row belongs to another protocol.
    """
    database = context.metadata()
    row = database.rows.get(TARGET)
    if row is None:
        context.report(updated_rows=0, missing_specs=[TARGET.as_string_id()])
        return

    protocol = row.get("Protocol")
    if protocol != "Lagoon Finance":
        raise ValueError(f"{TARGET.as_string_id()} has conflicting protocol {protocol!r}")

    key = (TARGET.chain_id, TARGET.vault_address)
    metadata = REGIME_VAULT_METADATA[key]
    description = normalise_vault_description(metadata.description)
    updates = {
        "Link": LAGOON_VERIFIED_OPERATOR_SITES[key],
        "_description": description,
        "_short_description": normalise_vault_short_description(metadata.short_description),
    }
    flags = set(row.get("_flags") or ())
    if VaultFlag.unofficial in flags and VaultFlag.unofficial not in get_vault_special_flags(TARGET.vault_address, protocol):
        updates["_flags"] = flags - {VaultFlag.unofficial}
    if row.get("_notes") in {None, MISSING_IN_PROTOCOL_FRONTEND, UNCONFIRMED_PROTOCOL_LISTING, row.get("_description")}:
        updates["_notes"] = description

    changed = any(row.get(field) != value for field, value in updates.items())
    if changed:
        row.update(updates)
        context.commit_metadata()
    context.report(updated_rows=int(changed))
