# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Persist reviewed withdrawal warnings for Re7 USD1 and MEV USDT Vault.

Purpose: Refresh the stored illiquid flags and public withdrawal notes.
Scope: Two Lista Moolah vaults indexed as Euler on BNB Smart Chain. Update
only _flags and _notes.
Branch: feat/december-vault-newsletter
PR title: feat: improve monthly vault reports and add long/short rankings
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1896
Preserves: Unrelated flags, metadata, price history, leads, reader state and
timestamp caches. No historical price backfill is needed.
Expected: Two validated vaults and up to four changed fields. Safe to retry.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags
from eth_defi.vault_protocols.migration import MigrationContext

#: Reviewed Re7 USD1 and MEV USDT Vault deployments on BNB Smart Chain.
TARGETS = (
    VaultSpec(56, "0x02a5ca3a749855d1002a78813e679584a96646d0"),
    VaultSpec(56, "0x6402d64f035e18f9834591d3b994dfe41a0f162d"),
)


def migrate(context: MigrationContext) -> None:
    """Stage both reviewed flag and note updates for the existing vault rows.

    Validate the targets and resolve both warnings before editing the staged
    metadata. Preserve all existing flags and let the runner own backups,
    preview staging and atomic persistence.

    :param context: Guarded migration attempt and shared metadata database.
    :raises ValueError: If a reviewed target or its manual warning is missing.
    """
    database = context.metadata()
    changes = {}
    for spec in TARGETS:
        row = database.rows.get(spec)
        if row is None or row.get("Protocol") != "Euler":
            raise ValueError(f"Expected an Euler-indexed Lista vault row for {spec}")
        flags = get_vault_special_flags(spec.vault_address, "Euler")
        notes = get_notes(spec.vault_address, chain_id=spec.chain_id, protocol_name="Euler", include_defaults=False)
        if VaultFlag.illiquid not in flags or not notes:
            raise ValueError(f"Expected a manual illiquidity flag and note for {spec}")
        updates = {"_flags": set(row.get("_flags") or ()) | flags, "_notes": notes}
        changes[spec] = {key: value for key, value in updates.items() if row.get(key) != value}

    for spec, fields in changes.items():
        database.rows[spec].update(fields)
    context.report(inspected_rows=len(TARGETS), changed_rows=sum(bool(fields) for fields in changes.values()), updated_fields=sum(map(len, changes.values())))
    context.commit_metadata()
