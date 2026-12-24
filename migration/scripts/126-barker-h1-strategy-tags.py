"""Refresh the persisted strategy metadata for Barker H1 Vault.

Purpose: Classify Barker H1 as a leveraged HYPE carry strategy that borrows against collateral.
Scope: Only _strategy_tags, _description and _short_description for Barker H1 Vault on HyperEVM.
Branch: categorise-barker-h1-vault-strategy
PR title: feat: classify Barker H1 as a basis trade
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1873
Preserves: Other metadata, prices, leads, reader state and timestamp caches.
Expected: At most one changed row and three changed fields. Report a missing vault.

LLM-generated operational migration. Changes require human review.
Run after merge through vault-migrate with the scanner stopped.
"""

# ruff: noqa: N999 - Numbered migration filenames are required by the runner.

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.barker.vault import BARKER_H1_DESCRIPTION, BARKER_H1_SHORT_DESCRIPTION, BARKER_H1_VAULT_ADDRESS
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import collect_strategy_tag_updates

#: Barker H1 Vault on HyperEVM.
TARGET = VaultSpec(999, BARKER_H1_VAULT_ADDRESS)


def migrate(context: MigrationContext) -> None:
    """Refresh the target vault using the maintained Barker strategy tags.

    Validate the saved vault identity before staging the change. A missing
    vault will receive its current tags when the scanner discovers it.

    :param context: Guarded migration attempt and staged metadata database.
    :return: None after staging the preview or committing the refresh.
    :raises ValueError: If the target lacks Barker identity or resolvable tags.
    """
    database = context.metadata()
    row = database.rows.get(TARGET)
    if row is None:
        context.report(inspected_rows=0, updated_fields=0, missing_specs=[TARGET.as_string_id()])
        context.commit_metadata()
        return

    detection = row.get("_detection_data")
    if row.get("Protocol") != "Barker" or not isinstance(detection, ERC4262VaultDetection) or detection.get_spec() != TARGET or ERC4626Feature.barker_like not in detection.features:
        raise ValueError(f"Target {TARGET.as_string_id()} is not classified as Barker")

    updates, skipped, legacy_rows = collect_strategy_tag_updates(VaultDatabase(rows={TARGET: row}))
    if skipped or any(update.new_tags is None for update in updates):
        raise ValueError(f"Could not resolve strategy tags for {TARGET.as_string_id()}")

    for update in updates:
        row["_strategy_tags"] = set(update.new_tags)

    descriptions = {"_description": BARKER_H1_DESCRIPTION, "_short_description": BARKER_H1_SHORT_DESCRIPTION}
    changed_descriptions = {field: value for field, value in descriptions.items() if row.get(field) != value}
    row.update(changed_descriptions)
    context.report(inspected_rows=1, updated_fields=len(updates) + len(changed_descriptions), legacy_tag_rows=legacy_rows, missing_specs=[])
    context.commit_metadata()
