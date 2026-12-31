# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Refresh the strategy tags for two reviewed Arc Morpho V2 vaults.

Purpose: Persist the RWA lending classifications from the current adapter mappings.
Scope: Only _strategy_tags on the Bitwise and Dialectic RWA USDC Arc vaults.
Branch: audit-arc-curators
PR title: feat: map verified Arc vault curators
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1598
Preserves: Independent tags, current curator evidence, unrelated rows, prices and reader state.
Expected: Up to two fields updated. Vaults discovered later use the same tags.

LLM-generated operational migration. Review before apply.
"""

from eth_defi.erc_4626.vault_protocol.morpho.tags import get_strategy_tags
from eth_defi.vault.base import VaultSpec
from eth_defi.vault_protocols.migration import MigrationContext

#: Reviewed Arc Morpho V2 deployments.
TARGETS = (
    VaultSpec(5042, "0x7610094b846657dcf166d59e42973db52c7015f9"),
    VaultSpec(5042, "0x6bdfe1165d5165808d02de05969c9a19e9b7cf30"),
)


def migrate(context: MigrationContext) -> None:
    """Add the reviewed tags to existing Morpho metadata rows.

    :param context: Guarded runner context owning preview and persistence.
    :raises ValueError: If an existing target has an incompatible protocol.
    :return: None after staging the scoped updates.
    """
    rows = context.metadata().rows
    updates = {}
    missing = []
    for spec in TARGETS:
        row = rows.get(spec)
        if row is None:
            missing.append(spec.as_string_id())
            continue
        if row.get("Protocol") != "Morpho":
            raise ValueError(f"Expected a Morpho vault for {spec.as_string_id()}")
        tags = set(row.get("_strategy_tags") or ()) | get_strategy_tags(spec.vault_address, spec.chain_id)
        if tags != row.get("_strategy_tags"):
            updates[spec] = tags

    for spec, tags in updates.items():
        rows[spec]["_strategy_tags"] = tags
    context.report(inspected_rows=len(TARGETS) - len(missing), updated_fields=len(updates), missing_specs=missing)
    context.commit_metadata()
