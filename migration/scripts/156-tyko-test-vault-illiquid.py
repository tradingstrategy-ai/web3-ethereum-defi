# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Persist the manual illiquidity classification for tyko test vault 3.

Purpose: Exclude the reviewed Euler Earn vault from investable rankings and exports.
Scope: Only _flags and _notes on the Sonic vault below.
Branch: notes/tyko-test-vault-illiquid
PR title: notes: mark tyko test vault 3 as illiquid
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/compare/master...notes/tyko-test-vault-illiquid
Preserves: Independent flags, other metadata, prices and reader state.
Expected: Up to two fields updated on one row. Safe to retry.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags
from eth_defi.vault_protocols.migration import MigrationContext

#: Reviewed Euler Earn deployment on Sonic.
TARGET = VaultSpec(146, "0xac9aeaf6626da8715fde0c82a55b5a40c19c6a01")


def migrate(context: MigrationContext) -> None:
    """Stage the manual flag and note on the existing metadata row.

    A catalogue without the vault needs no refresh because discovery uses the
    manual flag. The runner owns preview staging, backups and persistence.

    :param context: Guarded migration attempt and shared metadata database.
    :raises ValueError: If the existing row or manual warning differs from the review.
    """
    row = context.metadata().rows.get(TARGET)
    if row is None:
        context.report(inspected_rows=0, changed_rows=0, updated_fields=0)
        return

    protocol = row.get("Protocol")
    if protocol != "Euler":
        raise ValueError(f"Expected Euler for {TARGET}, found {protocol}")

    flags = get_vault_special_flags(TARGET.vault_address, protocol)
    notes = get_notes(TARGET.vault_address, chain_id=TARGET.chain_id, protocol_name=protocol, include_defaults=False)
    if VaultFlag.illiquid not in flags or not notes:
        raise ValueError(f"Expected the manual illiquidity flag and note for {TARGET}")

    updates = {"_flags": set(row.get("_flags") or ()) | flags, "_notes": notes}
    changes = {key: value for key, value in updates.items() if row.get(key) != value}
    row.update(changes)
    context.report(inspected_rows=1, changed_rows=int(bool(changes)), updated_fields=len(changes))
    context.commit_metadata()
