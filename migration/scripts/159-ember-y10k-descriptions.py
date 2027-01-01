# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Refresh the cached descriptions of Ember Y10K.

Purpose: Replace the provider summary and description with the reviewed strategy.
Scope: Only _short_description and _description for eY10K on Ethereum.
Branch: notes/y10k-descriptions
PR title: notes: update Y10K Capital and Ember Y10K descriptions
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1952
Preserves: Curator attribution, tags, notes, other metadata, prices and reader state.
Expected: Up to two fields updated on one row. Missing rows are left for discovery.

LLM-generated operational migration. Changes require human review.
"""

from eth_typing import HexAddress

from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault_protocols.migration import MigrationContext

#: Ember Y10K on Ethereum.
TARGET = VaultSpec(1, HexAddress("0x953972ea0c1703c58f09fb6fd2477fdcf0fee074"))


def migrate(context: MigrationContext) -> None:
    """Stage the same descriptions as the Ember adapter without fetching live data.

    :param context: Runner-owned metadata and preview state.
    :return: None after reporting and staging or committing the changes.
    :raises ValueError: If the existing row is not Ember or the reviewed text is missing.
    """
    row = context.metadata().rows.get(TARGET)
    if row is None:
        context.report(missing_specs=[TARGET.as_string_id()], updated_fields=0)
        context.commit_metadata()
        return
    if row.get("Protocol") != "Ember":
        raise ValueError(f"Expected Ember for {TARGET}, found {row.get('Protocol')!r}")

    metadata = get_handwritten_vault_metadata(TARGET.chain_id, TARGET.vault_address)
    if not metadata or not metadata.description or not metadata.short_description:
        raise ValueError(f"Missing reviewed descriptions for {TARGET}")
    fields = {
        "_description": normalise_vault_description(metadata.description),
        "_short_description": normalise_vault_short_description(metadata.short_description),
    }
    updates = {key: value for key, value in fields.items() if row.get(key) != value}
    row.update(updates)
    context.report(missing_specs=[], updated_fields=len(updates))
    context.commit_metadata()
