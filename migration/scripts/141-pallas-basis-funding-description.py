# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Publish the researched description for Pallas Basis & Funding.

Purpose: The vault had no "About the vault" text or listing summary. Copy the
    new handwritten descriptions into the stored row.
Scope: One exact deployment, Pallas Basis & Funding on Arbitrum. Only
    ``_description`` and ``_short_description`` change. A missing row is
    reported and left for the scanner, which reads the same copy through the
    Pallas adapter.
Branch: pallas-basis-funding-description
PR title: feat: describe the Pallas Basis & Funding vault
PR: Not opened yet; update before merge.
Preserves: Every other field of the row, other Pallas vaults, unrelated rows,
    price history, leads, reader state and caches.
Expected: One row with up to two changed fields. Migration 133 must have
    classified the row as Pallas first; it runs earlier in the same batch when
    still pending. A rerun changes nothing.

LLM-generated operational migration; changes require human review.
Run after merge through vault-migrate with the scanner stopped.
"""

from eth_defi.erc_4626.vault_protocol.pallas.constants import ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault_protocols.migration import MigrationContext

#: Reviewed deployment whose descriptions are published.
TARGET = VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT)


def migrate(context: MigrationContext) -> None:
    """Stage the maintained descriptions for the reviewed Pallas vault.

    The text is normalised exactly as the scanner does in
    :py:func:`eth_defi.erc_4626.scan.create_vault_scan_record`, so a later
    metadata refresh leaves the stored fields unchanged.

    :param context: Guarded migration attempt and shared metadata database.
    :return: None after reporting and committing or previewing the change.
    :raise ValueError: If the stored row is not a Pallas vault or the maintained copy is missing.
    """
    database = context.metadata()
    row = database.rows.get(TARGET)
    changed_fields = 0
    if row is not None:
        if row.get("Protocol") != "Pallas":
            message = f"{TARGET.as_string_id()} is stored as {row.get('Protocol')!r}; run migration 133 first"
            raise ValueError(message)
        metadata = get_handwritten_vault_metadata(TARGET.chain_id, TARGET.vault_address)
        if metadata is None:
            message = f"{TARGET.as_string_id()} has no maintained description"
            raise ValueError(message)
        copy = {
            "_description": normalise_vault_description(metadata.description),
            "_short_description": normalise_vault_short_description(metadata.short_description),
        }
        changed_fields = sum(row.get(field) != value for field, value in copy.items())
        database.rows[TARGET] = row | copy
    context.report(missing_specs=[] if row is not None else [TARGET.as_string_id()], changed_fields=changed_fields)
    context.commit_metadata()
