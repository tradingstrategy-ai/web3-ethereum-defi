# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Remove the lending classification from five reviewed Lagoon strategies.

Purpose: Correct the income source used for the December lending comparison.
Scope: Only _strategy_tags for the five Ethereum deployments below.
Branch: feat/december-vault-newsletter
PR title: feat: improve monthly vault reports and add long/short rankings
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1896
Preserves: Independent tags, other rows, flags, prices, leads and reader state.
Expected: Up to five changed rows and fields. Report missing deployments.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import EVM_ADAPTER_FEATURE_PRIORITY, NATIVE_STRATEGY_TAG_RESOLVERS, collect_strategy_tag_updates

#: Reviewed Lagoon share contracts on Ethereum.
TARGETS = (
    VaultSpec(1, "0x01f461a0bbb218bc1943aa027c5bbc424391e541"),  # DeltaUSD
    VaultSpec(1, "0x03d1ec0d01b659b89a87eabb56e4af5cb6e14bfc"),  # 9Summits flagship USDC
    VaultSpec(1, "0x1b2cb79a4564206f53ba80b4d780f251b4ae6765"),  # Syntropia USDC Core
    VaultSpec(1, "0x8df3deba711ae4a9af16cbca5e4fbb1402f036d5"),  # Syntropia Boosted
    VaultSpec(1, "0xd17049ed25d8f99fe3bfd10cef2263da9995cfd8"),  # Syntropia USDC
)


def migrate(context: MigrationContext) -> None:
    """Refresh the reviewed strategies through the scanner's tag resolver.

    Preserve independently assigned tags and the documented borrowing loop.
    The runner stages the changes in preview and persists them on apply.

    :param context: Guarded migration attempt and shared metadata database.
    :raises ValueError: If a target has incompatible detection or unresolved tags.
    :return: None after reporting and staging the updated metadata.
    """
    database = context.metadata()
    rows = {spec: database.rows[spec] for spec in TARGETS if spec in database.rows}
    for spec, row in rows.items():
        detection = row.get("_detection_data")
        if row.get("Protocol") not in {"Lagoon", "Lagoon Finance"} or not isinstance(detection, ERC4262VaultDetection) or detection.get_spec() != spec or ERC4626Feature.lagoon_like not in detection.features:
            raise ValueError(f"Expected a Lagoon vault for {spec.as_string_id()}")
        adapter = next((feature for feature in EVM_ADAPTER_FEATURE_PRIORITY if feature in detection.features), None)
        if adapter != ERC4626Feature.lagoon_like or any(feature in detection.features for feature in NATIVE_STRATEGY_TAG_RESOLVERS):
            raise ValueError(f"Lagoon target {spec.as_string_id()} resolves through an incompatible adapter")

    updates, skipped, invalid = collect_strategy_tag_updates(VaultDatabase(rows=rows))
    if skipped or invalid or any(not update.new_tags or StrategyTag.lending in update.new_tags for update in updates):
        raise ValueError("Could not resolve the reviewed Lagoon strategy tags")

    changed = 0
    for update in updates:
        tags = (set(update.old_tags or ()) - {StrategyTag.lending}) | update.new_tags
        if tags != update.old_tags:
            rows[update.spec]["_strategy_tags"] = tags
            changed += 1

    context.report(inspected_rows=len(rows), changed_rows=changed, updated_fields=changed, missing_specs=[spec.as_string_id() for spec in TARGETS if spec not in rows])
    context.commit_metadata()
