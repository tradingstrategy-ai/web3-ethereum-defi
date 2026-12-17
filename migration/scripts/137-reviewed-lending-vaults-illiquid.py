# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Persist reviewed flags and notes for the Arcadia debt token and Curvance AUSD.

Purpose: Refresh the stored illiquid flags and public withdrawal notes.
Scope: ArcadiaV2 USD Coin Debt on Base and Optimism, and one Curvance AUSD
pool on Monad. Update only _flags and _notes.
Branch: feat/december-vault-newsletter
PR title: feat: improve monthly vault reports and add long/short rankings
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1896
Preserves: Unrelated flags, metadata, price history, leads, reader state and
timestamp caches. No historical price backfill is needed.
Expected: Three validated deployments and up to six changed fields. Safe to retry.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags
from eth_defi.vault_protocols.migration import MigrationContext

#: Reviewed deployments and their scanner protocol labels.
TARGETS = {
    VaultSpec(8453, "0x3ec4a293fb906dd2cd440c20decb250def141df1"): "Arcadia Finance",
    VaultSpec(10, "0x3ec4a293fb906dd2cd440c20decb250def141df1"): "Arcadia Finance",
    VaultSpec(143, "0xad4aa2a713fb86fbb6b60de2af9e32a11db6abf2"): "Curvance",
}


def migrate(context: MigrationContext) -> None:
    """Stage both manual warnings for the three reviewed deployments.

    Validate all targets before editing shared metadata. Preserve unrelated
    flags and let the runner own backups, preview staging and persistence.

    :param context: Guarded migration attempt and shared metadata database.
    :raises ValueError: If a reviewed target or its manual warning is missing.
    """
    database = context.metadata()
    changes = {}
    for spec, protocol in TARGETS.items():
        row = database.rows.get(spec)
        if row is None or row.get("Protocol") != protocol:
            raise ValueError(f"Expected a {protocol} vault row for {spec}")
        flags = get_vault_special_flags(spec.vault_address, protocol)
        notes = get_notes(spec.vault_address, chain_id=spec.chain_id, protocol_name=protocol, include_defaults=False)
        if VaultFlag.illiquid not in flags or not notes:
            raise ValueError(f"Expected a manual illiquidity flag and note for {spec}")
        updates = {"_flags": set(row.get("_flags") or ()) | flags, "_notes": notes}
        changes[spec] = {key: value for key, value in updates.items() if row.get(key) != value}

    for spec, fields in changes.items():
        database.rows[spec].update(fields)
    context.report(inspected_rows=len(TARGETS), changed_rows=sum(bool(fields) for fields in changes.values()), updated_fields=sum(map(len, changes.values())))
    context.commit_metadata()
