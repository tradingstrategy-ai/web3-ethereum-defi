# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Refresh the reviewed strategy tags for BTC DCA - Regime Vault.

Purpose: Publish the reviewed strategy classification for Regime Vault.
Scope: Only the strategy tags of the exact Base deployment.
Branch: review-rvdca-vault-blacklist-flag
PR title: fix: verify and describe Regime Vault
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1846
Preserves: Other metadata, prices, leads and scanner state.
Expected: At most one updated metadata row. Safe to retry.

LLM-generated operational migration. Review before applying.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import collect_strategy_tag_updates

#: BTC DCA - Regime Vault on Base.
TARGET = VaultSpec(8453, "0x87b433543660001cf64ad50afc51cc2a27e73e1d")


def migrate(context: MigrationContext) -> None:
    """Update the persisted tags using the scanner's chain-aware resolver.

    :param context: Numbered runner context owning preview and persistence.
    :return: None after recording the changes.
    :raises ValueError: If the existing row cannot resolve the reviewed tags.
    """
    database = context.metadata()
    row = database.rows.get(TARGET)
    if row is None:
        context.report(updated_rows=0, missing_specs=[TARGET.as_string_id()])
        return

    if row.get("Protocol") != "Lagoon Finance":
        raise ValueError(f"{TARGET.as_string_id()} does not belong to Lagoon Finance")
    updates, skipped, invalid = collect_strategy_tag_updates(VaultDatabase(rows={TARGET: row}))
    if skipped or any(not update.new_tags for update in updates):
        raise ValueError(f"Could not resolve reviewed strategy tags for {TARGET.as_string_id()}")

    for update in updates:
        row["_strategy_tags"] = set(update.new_tags)
    context.report(updated_rows=len(updates), legacy_tag_rows=invalid)
    context.commit_metadata()
