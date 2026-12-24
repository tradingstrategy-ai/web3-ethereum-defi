"""Repair IPOR manager names and refresh reviewed strategy tags.

Purpose: Fix the manager names that the IPOR parser missed or assigned to the wrong vault and save the reviewed strategy tags.
Scope: Three _manager_name corrections and eight _strategy_tags classifications on Ethereum, Base and Katana.
Branch: add-628labs-vault-curator-mapping
PR title: feat: add IPOR Fusion vault curators and strategy classifications
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1898
Preserves: All other metadata, prices, leads, reader state and timestamp caches.
Expected: At most nine changed rows and eleven fields. Missing vaults are reported.

LLM-generated operational migration. Changes require human review.
Run after merge through vault-migrate with the scanner stopped.
"""

# ruff: noqa: N999 - Numbered migration filenames are required by the runner.

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import collect_strategy_tag_updates

#: The old parser assigned Ensuro to a Base test vault and missed both Ethereum managers.
#: Only replace the observed stale values, preserving later manager changes.
MANAGER_CORRECTIONS = {
    VaultSpec(8453, "0xa1572ec30fae1badd504ae44f2e85a09e5bd57a5"): ("Ensuro", None),
    VaultSpec(1, "0xdcd8cb1e2ba62faef6c4c258508d7d959e5f3408"): (None, "Ensuro"),
    VaultSpec(1, "0x5f304564bd957a28c4a4472ded30c91ffeb05fb4"): (None, "BTCD Labs"),
}

#: The scanner currently uses the generic ERC-4626 adapter for avKAT on Katana.
AVKAT = VaultSpec(747474, "0x94ff40197900a6ea5d9d63c691d89e70ac1343d6")

#: Exact deployments with newly documented strategies.
TAG_TARGETS = {
    VaultSpec(1, "0xdcd8cb1e2ba62faef6c4c258508d7d959e5f3408"),
    VaultSpec(1, "0x5f304564bd957a28c4a4472ded30c91ffeb05fb4"),
    VaultSpec(8453, "0x50ccb7301c14e484019a0f2de0732ed5c9557cbf"),
    VaultSpec(8453, "0xb05aab0b437a2776f84fae6ead990420be6fe98d"),
    VaultSpec(8453, "0x45a21fe911b2aea2696c74fdb437205dfa7c0dcb"),
    VaultSpec(8453, "0x1b75f2074a2c07415e148d26f3618d8f44b3a0e9"),
    VaultSpec(8453, "0xcba0fe5a871b197191a0201358d39a2a842ec74e"),
    AVKAT,
}


def migrate(context: MigrationContext) -> None:
    """Stage reviewed manager corrections and resolve tags using the scanner mappings.

    :param context: Guarded migration attempt with a shared staged database.
    :return: None after committing the changes or staging a preview.
    :raises ValueError: If a saved deployment has changed protocol or lacks a tag resolver.
    """
    rows = context.metadata().rows
    targets = TAG_TARGETS | MANAGER_CORRECTIONS.keys()
    present = targets & rows.keys()
    for spec in present:
        row = rows[spec]
        detection = row.get("_detection_data")
        if not isinstance(detection, ERC4262VaultDetection) or detection.get_spec() != spec:
            raise ValueError(f"Unexpected detection for {spec.as_string_id()}")
        if spec == AVKAT and row.get("Protocol") == "ERC-4626":
            continue
        if row.get("Protocol") != "IPOR Fusion" or ERC4626Feature.ipor_like not in detection.features:
            raise ValueError(f"Expected IPOR Fusion for {spec.as_string_id()}")

    scoped = VaultDatabase(rows={spec: rows[spec] for spec in present & TAG_TARGETS})
    updates, skipped, legacy = collect_strategy_tag_updates(scoped)
    if skipped or any(not update.new_tags for update in updates):
        message = "Could not resolve all reviewed IPOR strategy tags"
        raise ValueError(message)

    for update in updates:
        rows[update.spec]["_strategy_tags"] = set(update.new_tags)

    corrected = 0
    for spec, (old, new) in MANAGER_CORRECTIONS.items():
        if spec in present and rows[spec].get("_manager_name") == old:
            rows[spec]["_manager_name"] = new
            corrected += 1

    context.report(
        inspected_rows=len(present),
        updated_managers=corrected,
        updated_tags=len(updates),
        legacy_tag_rows=legacy,
        missing_specs=sorted(spec.as_string_id() for spec in targets - present),
    )
    context.commit_metadata()
