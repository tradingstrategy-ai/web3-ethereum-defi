# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Add reviewed strategy tags to existing Ember vaults.

Purpose: Publish documented strategy classifications for Ember deployments.
Scope: Existing Ember catalogue rows with a reviewed chain and vault address.
Branch: investigate-ember-vault-mapping
PR title: feat: detect Ember vault contracts across EVM chains
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1845
Preserves: Existing strategy tags, unreviewed rows, other metadata, prices,
    vault leads and reader state.
Expected: Only _strategy_tags can change. Vaults discovered later use the
    same classification from the Ember adapter.

LLM-generated operational migration. Review before applying.
Run after migration 114 with scanner writers stopped. No network reads required.
"""

from eth_defi.erc_4626.vault_protocol.ember.tags import CHAIN_STRATEGY_TAGS
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import collect_strategy_tag_updates


def migrate(context: MigrationContext) -> None:
    """Add the reviewed tags using the same resolver as normal metadata scans.

    :param context: Numbered runner context owning preview and persistence.
    :raises ValueError: If a reviewed Ember row cannot be resolved.
    """
    database = context.metadata()
    rows = {spec: row for spec, row in database.rows.items() if row.get("Protocol") == "Ember" and (spec.chain_id, spec.vault_address) in CHAIN_STRATEGY_TAGS}
    updates, skipped, invalid = collect_strategy_tag_updates(VaultDatabase(rows=rows))
    if skipped or any(not CHAIN_STRATEGY_TAGS[update.spec.chain_id, update.spec.vault_address].issubset(update.new_tags or ()) for update in updates):
        message = "Could not resolve reviewed Ember strategy tags"
        raise ValueError(message)

    changed = 0
    for update in updates:
        tags = set(update.old_tags or ()) | set(update.new_tags or ())
        row = rows[update.spec]
        if row.get("_strategy_tags") != tags:
            row["_strategy_tags"] = tags
            changed += 1
    context.report(inspected_rows=len(rows), updated_fields=changed, legacy_tag_rows=invalid)
    context.commit_metadata()
