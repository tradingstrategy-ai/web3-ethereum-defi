# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Refresh fees of TokenizedAccount and LendingPool Upshift vaults.

Purpose: The adapter returned no fee mode, management fee or performance fee
    for non-multi-asset Upshift vaults, although their verified contracts
    expose managementFeePercent() and have no performance fee. Trade Executor
    treated these vaults as having incomplete fee data.
Scope: Every existing metadata row on Ethereum, BNB Chain, Monad and Avalanche
    whose detection has upshift_like without upshift_multi_asset_like. Only
    _fees, Mgmt fee, Perf fee, Deposit fee, Withdraw fee and Protocol fee change.
Branch: fix/upshift-tokenized-account-fees
PR title: fix: read Upshift TokenizedAccount and LendingPool fees
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1882
Preserves: Multi-asset Upshift rows, other protocols, unrelated metadata,
    prices, leads, reader state and timestamp caches.
Expected: The 2026-12-08 catalogue lists 18 such vaults: 15 on Ethereum and
    one each on BNB Chain, Monad and Avalanche. All run reviewed
    implementations and gain internalised_skimming, a management fee and a
    zero performance fee. Rows behind an unreviewed implementation keep
    unknown fees. Repeating the transformation is idempotent.

This metadata-only repair adds no discoveries or early price gaps, so no price
backfill is needed. Reads finish before staging changes; a failed read fails
the migration. LLM-generated operational migration; changes require human
review. DRY_RUN is the only migration-specific input. JSON_RPC_ETHEREUM,
JSON_RPC_BINANCE, JSON_RPC_MONAD and JSON_RPC_AVALANCHE supply current state.
"""

from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.upshift import refresh_upshift_fees


def migrate(context: MigrationContext) -> None:
    """Stage the Upshift fee refresh through the guarded runner.

    The context owns preview, backups, persistence, journalling and locks.

    :param context: Guarded migration context and shared staged database.
    :return: ``None`` after reporting and commit or preview staging.
    """
    context.report(**refresh_upshift_fees(context.metadata()))
    context.commit_metadata()
