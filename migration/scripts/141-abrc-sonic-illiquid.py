# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Persist the user-reported ABRC illiquidity warning.

Purpose: Exclude ABRC from investable rankings and publish the liquidity note.
Scope: Only _flags and _notes for the ABRC Euler vault on Sonic.
Branch: mark-abrc-3-vault-illiquid
PR title: notes: mark ABRC on Sonic as illiquid
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/compare/master...mark-abrc-3-vault-illiquid
Preserves: Other flags, metadata, prices, leads, reader state and timestamp caches.
Expected: One validated vault row and at most two changed fields. Safe to retry.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags
from eth_defi.vault_protocols.migration import MigrationContext

#: ABRC Euler vault on Sonic.
TARGET = VaultSpec(146, "0x94e84f3a18a9f318a2915058d4f49c3565bc935e")


def migrate(context: MigrationContext) -> None:
    """Refresh the ABRC illiquidity flag and public note.

    Retain existing scanner flags. The context stages the change for preview
    and owns the backup and atomic write on apply.

    :param context: Guarded attempt and shared vault metadata database.
    :return: None after reporting and staging or persisting the changes.
    :raises ValueError: If the Euler row or the maintained warning is missing.
    """
    row = context.metadata().rows.get(TARGET)
    if row is None or row.get("Protocol") != "Euler":
        raise ValueError(f"Expected an Euler vault row for {TARGET}")

    flags = get_vault_special_flags(TARGET.vault_address, "Euler")
    note = get_notes(TARGET.vault_address, chain_id=TARGET.chain_id, protocol_name="Euler", include_defaults=False)
    if VaultFlag.illiquid not in flags or not note:
        raise ValueError(f"Expected a manual illiquidity flag and note for {TARGET}")

    updates = {"_flags": set(row.get("_flags") or ()) | flags, "_notes": note}
    changes = {key: value for key, value in updates.items() if row.get(key) != value}
    row.update(changes)
    context.report(inspected_rows=1, changed_rows=int(bool(changes)), updated_fields=len(changes))
    context.commit_metadata()
