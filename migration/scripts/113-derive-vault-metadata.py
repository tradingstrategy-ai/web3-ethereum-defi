# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Refresh reviewed Derive v3 mainnet descriptions and strategy tags.

Purpose: Publish the reviewed strategy classifications and descriptions.
Scope: Two description fields and strategy tags for six native mainnet vaults.
Branch: verify-derive-vault-indexing
PR title: feat: describe and categorise Derive vaults
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1842
Preserves: Other vault metadata, all price history and scanner state.
Expected: Up to six updated rows. Report vaults missing from the catalogue.

LLM-generated operational migration. Review before applying.
"""

from eth_defi.derive.v3_constants import DERIVE_V3_CHAIN_ID, make_derive_v3_vault_address
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import collect_strategy_tag_updates

#: Mainnet subaccounts reviewed for this migration.
TARGETS = tuple(VaultSpec(DERIVE_V3_CHAIN_ID, make_derive_v3_vault_address(vault_id)) for vault_id in (117554, 122172, 123282, 123905, 123984, 124028))


def migrate(context: MigrationContext) -> None:
    """Refresh existing rows from the same mappings as the scanner.

    Validate each present target before changing the staged database. Missing
    targets can pick up the same descriptions and tags on later discovery.

    :param context: Numbered runner context owning preview and persistence.
    :return: None after recording the changes.
    :raises ValueError: If a present target has incompatible detection or
        cannot resolve its reviewed descriptions and strategy tags.
    """
    database = context.metadata()
    rows = {spec: database.rows[spec] for spec in TARGETS if spec in database.rows}
    descriptions = {}
    for spec, row in rows.items():
        detection = row.get("_detection_data")
        if not isinstance(detection, ERC4262VaultDetection) or detection.features != {ERC4626Feature.derive_v3_native}:
            raise ValueError(f"{spec.as_string_id()} lacks Derive v3 vault detection")
        metadata = get_handwritten_vault_metadata(spec.chain_id, spec.vault_address)
        if metadata is None or not metadata.description or not metadata.short_description:
            raise ValueError(f"{spec.as_string_id()} lacks maintained descriptions")
        descriptions[spec] = {
            "_description": normalise_vault_description(metadata.description),
            "_short_description": normalise_vault_short_description(metadata.short_description),
        }

    updates, skipped, invalid = collect_strategy_tag_updates(VaultDatabase(rows=rows))
    if skipped or any(not update.new_tags for update in updates):
        message = "Could not resolve reviewed Derive v3 strategy tags"
        raise ValueError(message)

    updated_specs = {update.spec for update in updates}
    for update in updates:
        rows[update.spec]["_strategy_tags"] = set(update.new_tags)
    for spec, values in descriptions.items():
        row = rows[spec]
        if any(row.get(field) != value for field, value in values.items()):
            row.update(values)
            updated_specs.add(spec)

    context.report(inspected_rows=len(rows), updated_rows=len(updated_specs), legacy_tag_rows=invalid, missing_specs=[spec.as_string_id() for spec in TARGETS if spec not in rows])
    context.commit_metadata()
