# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Refresh the warning for the stale Ethereum Centrifuge JAAA route.

Purpose: Exclude a repeated stale valuation of the JAAA share token.
Scope: Only _flags and _notes on the reviewed Ethereum USDC vault.
Branch: notes/ember-third-eye-and-vault-pricing
PR title: notes: blacklist stale Ember Third Eye and MI4 prices and correct mWIN returns
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1911
Preserves: Independent flags, other vaults, price history and reader state.
Expected: Up to two changed fields in one row. Safe to retry.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags
from eth_defi.vault_protocols.migration import MigrationContext

TARGET = VaultSpec(1, "0xe9d1f733f406d4bbbdfac6d4cfcd2e13a6ee1d01")
PROTOCOL = "Centrifuge"


def migrate(context: MigrationContext) -> None:
    """Persist the reviewed evidence and flag without replacing other flags.

    :param context: Guarded metadata migration attempt.
    :raises ValueError: If the expected route or warning is missing.
    """
    row = context.metadata().rows.get(TARGET)
    if row is None or row.get("Protocol") != PROTOCOL:
        raise ValueError(f"Expected a {PROTOCOL} vault row for {TARGET}")
    flags = get_vault_special_flags(TARGET.vault_address, PROTOCOL)
    notes = get_notes(TARGET.vault_address, chain_id=TARGET.chain_id, protocol_name=PROTOCOL, include_defaults=False)
    if VaultFlag.stale_share_price not in flags or not notes:
        raise ValueError(f"Expected a stale share price flag and note for {TARGET}")

    changes = {"_flags": set(row.get("_flags") or ()) | flags, "_notes": notes}
    changes = {key: value for key, value in changes.items() if row.get(key) != value}
    row.update(changes)
    context.report(inspected_rows=1, changed_rows=int(bool(changes)), updated_fields=len(changes))
    context.commit_metadata()
