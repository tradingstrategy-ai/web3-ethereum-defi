"""Refresh the persisted strategy tags for FuturAI Labs Medium Volatility.

Purpose: Publish the current leveraged long-short strategy and daily rebalance tags.
Scope: Only _strategy_tags for the Medium Volatility Hypercore vault.
Branch: retag-futurai-labs-high-sharpe-long-short
PR title: feat: retag FuturAI Labs Medium Volatility as long-short
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1856
Preserves: Other metadata, prices, leads, reader state and timestamp caches.
Expected: At most one updated field. Report the vault if absent.

LLM-generated operational migration. Review before applying.
"""

# ruff: noqa: N999 - Numbered migration filenames are required by the runner.

from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID
from eth_defi.vault.base import VaultSpec
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import stage_hyperliquid_strategy_tags

#: FuturAI Labs - High Sharpe, Medium Volatility on Hypercore.
TARGET = VaultSpec(HYPERCORE_CHAIN_ID, "0x53375ca9a649f337d83d0834fec0db97640a2a06")


def migrate(context: MigrationContext) -> None:
    """Stage the reviewed strategy tags and commit them through the runner.

    :param context: Guarded attempt owning metadata preview and persistence.
    :return: None after recording the refresh.
    :raises ValueError: If the existing row cannot resolve as native Hyperliquid.
    """
    stage_hyperliquid_strategy_tags(context, (TARGET,))
    context.commit_metadata()
