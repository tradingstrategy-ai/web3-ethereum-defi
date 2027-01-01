# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Refresh the cached descriptions of Working USDC.

Purpose: Publish the reviewed description of the Goldstein LP rewards strategy.
Scope: Only _short_description and _description for Working USDC on Arbitrum.
Branch: feat/working-usdc-description
PR title: feat: describe the Working USDC vault
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/compare/master...feat/working-usdc-description
Preserves: Curator attribution, tags, notes, other metadata, prices and reader state.
Expected: Up to two fields updated on one row. Missing rows are left for discovery.

LLM-generated operational migration. Changes require human review.
"""

from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_PROTOCOL_NAMES
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault_protocols.migration import MigrationContext

#: Working USDC on Arbitrum.
TARGET = VaultSpec(42161, HexAddress("0x28d6ca1fb1559ebe3023d668979aad1d477f0777"))


def migrate(context: MigrationContext) -> None:
    """Apply the Lagoon description overlay to stored metadata without network reads.

    :param context: Runner-owned metadata and preview state.
    :return: None after reporting and staging or committing the changes.
    :raises ValueError: If the existing row is not Lagoon or the reviewed text is missing.
    """
    row = context.metadata().rows.get(TARGET)
    if row is None:
        context.report(missing_specs=[TARGET.as_string_id()], updated_fields=0)
        context.commit_metadata()
        return
    if row.get("Protocol") not in LAGOON_PROTOCOL_NAMES:
        raise ValueError(f"Expected Lagoon for {TARGET}, found {row.get('Protocol')!r}")

    metadata = get_handwritten_vault_metadata(TARGET.chain_id, TARGET.vault_address)
    if not metadata or not metadata.description or not metadata.short_description:
        raise ValueError(f"Missing reviewed descriptions for {TARGET}")

    fields = {
        "_description": normalise_vault_description(metadata.description),
        "_short_description": normalise_vault_short_description(metadata.short_description),
    }
    updates = {key: value for key, value in fields.items() if row.get(key) != value}
    row.update(updates)
    context.report(missing_specs=[], changed_rows=int(bool(updates)), updated_fields=len(updates))
    context.commit_metadata()
