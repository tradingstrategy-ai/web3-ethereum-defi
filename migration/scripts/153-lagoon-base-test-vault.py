# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Persist the blacklist entry for the Lagoon test deployment on Base.

Purpose: Exclude the reviewed test vault from public vault exports.
Scope: Only _flags and _notes on the Lagoon Finance deployment below.
Branch: notes/blacklist-lagoon-base-test
PR title: notes: blacklist the Lagoon test vault on Base
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1935
Preserves: Independent flags, other metadata, prices and reader state.
Expected: Up to two fields updated on one row. Safe to retry.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags
from eth_defi.vault_protocols.migration import MigrationContext

#: Reviewed Lagoon Finance test vault on Base.
TARGET = VaultSpec(8453, "0xd8c01557b5a3565a3a188474c54f6d38d243a732")


def migrate(context: MigrationContext) -> None:
    """Stage the manual flag and note on an existing metadata row.

    The runner owns preview staging, backups and persistence. A catalogue
    without the vault needs no refresh because discovery uses the manual flag.

    :param context: Guarded migration attempt and shared metadata database.
    :raises ValueError: If the existing row or manual warning differs from the review.
    """
    row = context.metadata().rows.get(TARGET)
    if row is None:
        context.report(inspected_rows=0, changed_rows=0, updated_fields=0)
        return

    protocol = row.get("Protocol")
    if protocol != "Lagoon Finance":
        raise ValueError(f"Expected Lagoon Finance for {TARGET}, found {protocol}")

    flags = get_vault_special_flags(TARGET.vault_address, protocol)
    notes = get_notes(TARGET.vault_address, chain_id=TARGET.chain_id, protocol_name=protocol, include_defaults=False)
    if VaultFlag.unofficial not in flags or not notes:
        raise ValueError(f"Expected the manual test vault flag and note for {TARGET}")

    updates = {"_flags": set(row.get("_flags") or ()) | flags, "_notes": notes}
    changes = {key: value for key, value in updates.items() if row.get(key) != value}
    row.update(changes)
    context.report(inspected_rows=1, changed_rows=int(bool(changes)), updated_fields=len(changes))
    context.commit_metadata()
