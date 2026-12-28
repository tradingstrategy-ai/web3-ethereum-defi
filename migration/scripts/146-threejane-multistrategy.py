# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Refresh both tranches of 3Jane's mixed credit pool.

Purpose: Mark the combination of crypto credit lines and real-world receivables.
Scope: Only _strategy_tags for Ethereum USD3 and sUSD3.
Branch: notes/ember-third-eye-and-vault-pricing
PR title: notes: blacklist stale Ember Third Eye and MI4 prices and correct mWIN returns
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1911
Preserves: Existing tags, other rows, flags, prices, leads and reader state.
Expected: Up to two changed fields across two rows. Report absent deployments.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import collect_strategy_tag_updates

#: Migration 029 already ran before the mixed strategy review.
TARGETS = (
    VaultSpec(1, "0x056b269eb1f75477a8666ae8c7fe01b64dd55ecc"),  # USD3
    VaultSpec(1, "0xf689555121e529ff0463e191f9bd9d1e496164a7"),  # sUSD3
)


def migrate(context: MigrationContext) -> None:
    """Add the reviewed tags using the same classification as the scanner.

    Validate each present tranche before staging changes. The runner owns
    backups and writes the metadata only on apply.

    :param context: Guarded migration attempt and shared metadata database.
    :raises ValueError: If a tranche has incompatible metadata or unresolved tags.
    :return: None after reporting the number of updated rows.
    """
    database = context.metadata()
    rows = {spec: database.rows[spec] for spec in TARGETS if spec in database.rows}
    for spec, row in rows.items():
        detection = row.get("_detection_data")
        if row.get("Protocol") != "3Jane" or not isinstance(detection, ERC4262VaultDetection) or detection.get_spec() != spec or ERC4626Feature.threejane_like not in detection.features:
            message = f"Expected a 3Jane tranche for {spec.as_string_id()}"
            raise ValueError(message)

    updates, skipped, invalid = collect_strategy_tag_updates(VaultDatabase(rows=rows))
    if skipped or invalid or any(StrategyTag.multistrategy not in (update.new_tags or ()) for update in updates):
        message = "Could not resolve mixed strategy tags for the reviewed 3Jane tranches"
        raise ValueError(message)

    changed = 0
    for update in updates:
        # Retain independent tags even when the adapter does not supply them.
        tags = set(update.old_tags or ()) | update.new_tags
        if tags != update.old_tags:
            rows[update.spec]["_strategy_tags"] = tags
            changed += 1

    context.report(inspected_rows=len(rows), changed_rows=changed, updated_fields=changed, missing_specs=[spec.as_string_id() for spec in TARGETS if spec not in rows])
    context.commit_metadata()
