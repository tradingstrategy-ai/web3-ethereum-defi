# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Publish the researched description and strategy tags for Pallas Basis & Funding.

Purpose: The vault had no "About the vault" text, listing summary or strategy
    classification. Copy the new handwritten descriptions and the maintained
    strategy tags into the stored row.
Scope: One exact deployment, Pallas Basis & Funding on Arbitrum. Only
    ``_description``, ``_short_description`` and ``_strategy_tags`` change. A
    missing row is reported and left for the scanner, which reads the same
    copy and tags through the Pallas adapter.
Branch: pallas-basis-funding-description
PR title: feat: describe and classify the Pallas Basis & Funding vault
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1908
Preserves: Every other field of the row, other Pallas vaults, unrelated rows,
    price history, leads, reader state and caches.
Expected: One row with up to three changed fields. Migration 133 must have
    classified the row as Pallas first; it runs earlier in the same batch when
    still pending. A rerun changes nothing.

LLM-generated operational migration; changes require human review.
Run after merge through vault-migrate with the scanner stopped.
"""

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.pallas.constants import ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import collect_strategy_tag_updates

#: Reviewed deployment whose descriptions and tags are published.
TARGET = VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT)


def migrate(context: MigrationContext) -> None:
    """Stage the maintained descriptions and strategy tags for the reviewed Pallas vault.

    The text is normalised exactly as the scanner does in
    :py:func:`eth_defi.erc_4626.scan.create_vault_scan_record`, and the tags
    come from the resolver the scanner's adapter uses, so a later metadata
    refresh leaves the stored fields unchanged.

    :param context: Guarded migration attempt and shared metadata database.
    :return: None after reporting and committing or previewing the change.
    :raise ValueError: If the stored row is not a Pallas vault, or the maintained copy or tags are missing.
    """
    database = context.metadata()
    row = database.rows.get(TARGET)
    if row is None:
        context.report(missing_specs=[TARGET.as_string_id()], changed_fields=0)
        context.commit_metadata()
        return

    detection = row.get("_detection_data")
    if row.get("Protocol") != "Pallas" or not isinstance(detection, ERC4262VaultDetection) or detection.get_spec() != TARGET or ERC4626Feature.pallas_like not in detection.features:
        message = f"{TARGET.as_string_id()} is stored as {row.get('Protocol')!r} without Pallas detection data; run migration 133 first"
        raise ValueError(message)

    metadata = get_handwritten_vault_metadata(TARGET.chain_id, TARGET.vault_address)
    if metadata is None:
        message = f"{TARGET.as_string_id()} has no maintained description"
        raise ValueError(message)

    # An empty update list means the stored tags already match the maintained ones.
    updates, skipped, legacy_tag_rows = collect_strategy_tag_updates(VaultDatabase(rows={TARGET: row}))
    if skipped or any(update.new_tags is None for update in updates):
        message = f"Could not resolve strategy tags for {TARGET.as_string_id()}"
        raise ValueError(message)

    changes = {
        "_description": normalise_vault_description(metadata.description),
        "_short_description": normalise_vault_short_description(metadata.short_description),
    }
    changes = {field: value for field, value in changes.items() if row.get(field) != value}
    if updates:
        changes["_strategy_tags"] = set(updates[0].new_tags)
    database.rows[TARGET] = row | changes
    context.report(missing_specs=[], changed_fields=len(changes), legacy_tag_rows=legacy_tag_rows)
    context.commit_metadata()
