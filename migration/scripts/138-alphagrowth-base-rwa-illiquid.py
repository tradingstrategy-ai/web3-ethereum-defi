# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Replace the AlphaGrowth Base RWA review marker with the liquidity warning.

Purpose: Persist the December withdrawal review in the exported vault metadata.
Scope: Only _flags and _notes for the AlphaGrowth Base RWA Euler pool on Base.
Branch: feat/december-vault-newsletter
PR title: feat: improve monthly vault reports and add long/short rankings
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1896
Preserves: Other flags, metadata, prices, leads, reader state and timestamp caches.
Expected: One reviewed deployment and at most two changed fields. Safe to retry.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags
from eth_defi.vault_protocols.migration import MigrationContext

#: AlphaGrowth's USDC lending pool on Base.
TARGET = VaultSpec(8453, "0x4c1aeda9b43efcf1da1d1755b18802aabe90f61e")


def migrate(context: MigrationContext) -> None:
    """Replace the superseded review flag and refresh the public note.

    Retain independent scanner flags. The runner stages the row in preview
    and owns the backup and metadata write on apply.

    :param context: Guarded migration attempt and shared metadata database.
    :raises ValueError: If the Euler row or reviewed warning is missing.
    """
    row = context.metadata().rows.get(TARGET)
    if row is None or row.get("Protocol") != "Euler":
        raise ValueError(f"Expected an Euler vault row for {TARGET}")
    flags = get_vault_special_flags(TARGET.vault_address, "Euler")
    notes = get_notes(TARGET.vault_address, chain_id=TARGET.chain_id, protocol_name="Euler", include_defaults=False)
    if VaultFlag.illiquid not in flags or not notes:
        raise ValueError(f"Expected a manual illiquidity flag and note for {TARGET}")

    retained = set(row.get("_flags") or ()) - {VaultFlag.review_needed}
    updates = {"_flags": retained | flags, "_notes": notes}
    changes = {key: value for key, value in updates.items() if row.get(key) != value}
    row.update(changes)
    context.report(inspected_rows=1, changed_rows=int(bool(changes)), updated_fields=len(changes))
    context.commit_metadata()
