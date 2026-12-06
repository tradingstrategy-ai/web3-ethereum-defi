# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Invalidate vault cost observations that failed because a token could not be funded.

Purpose: Until #1869, the Anvil funding helper only found Solidity balance
    mappings at slots 0–19. Vaults in 89 stablecoins, such as USD₮0, USDC.e,
    AUSD and crvUSD, failed with ``funding_balance_slot_unavailable`` for the
    investor or ``ERC20BalanceSlotNotFound`` in a settlement top-up. Their
    failed attempts wait in retry backoff and are published as failures. This
    clears them so the next scan measures these vaults with the fixed helper.
Scope: Rows of the ``observation`` table in ``vault-cost-simulations.sqlite``
    whose latest attempt failed with one of those two reasons. Rows without an
    earlier success are deleted, so the vault is due as if never measured.
    Rows with an earlier success get that success back as their latest
    attempt, with the retry backoff cleared.
Branch: fix/invalidate-unfunded-cost-observations
PR title: fix: remeasure vault costs that failed on token funding
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1870
Preserves: Successful measurements, other failure reasons, chain inventories,
    the vault catalogue and price history.
Expected: The listing published at 16:56 UTC on 6 December 2026 showed 1,048
    such rows (524 vaults, entry and blocked exit) on six chains, all without
    an earlier success, so about 1,048 deletions and no resets. Zero on a store
    without funding failures. Safe to rerun.
"""

import sqlite3
from contextlib import closing

from eth_defi.compat import native_datetime_utc_now
from eth_defi.vault.cost_worker import DATABASE
from eth_defi.vault_protocols.migration import MigrationContext

#: Failure reasons recorded when the old helper could not fund the denomination token.
FUNDING_REASONS: tuple[str, ...] = ("funding_balance_slot_unavailable", "ERC20BalanceSlotNotFound")

#: Rows whose latest attempt failed for a funding reason.
MATCH: str = f"json_extract(attempt, '$.reason') IN ({', '.join('?' * len(FUNDING_REASONS))})"


def migrate(context: MigrationContext) -> None:
    """Delete or reset the observations that failed on token funding.

    A preview counts the affected rows without writing. Apply backs up the
    store with SQLite's online backup, then deletes and resets the rows in
    one transaction.

    :param context: Numbered runner context owning preview and apply state.
    """
    path = context.data_dir / DATABASE
    if not path.exists():
        context.report(deleted_rows=0, reset_rows=0, cost_store="missing")
        return
    with closing(sqlite3.connect(path)) as connection:
        deleted, reset = (connection.execute(f"SELECT COUNT(*) FROM observation WHERE {MATCH} AND success IS {condition}", FUNDING_REASONS).fetchone()[0] for condition in ("NULL", "NOT NULL"))
        if context.dry_run or not (deleted or reset):
            context.report(deleted_rows=deleted, reset_rows=reset)
            return
        backup_path = path.with_name(f"{path.name}.{native_datetime_utc_now():%Y%m%dT%H%M%S}.backup")
        with closing(sqlite3.connect(backup_path)) as backup:
            connection.backup(backup)
        context.record_modified_file(backup_path, backup=True)
        with connection:
            # Without an earlier success there is nothing to keep: the vault becomes due immediately.
            connection.execute(f"DELETE FROM observation WHERE {MATCH} AND success IS NULL", FUNDING_REASONS)
            # Keep the published measurement and drop the funding failure and its backoff.
            connection.execute(f"UPDATE observation SET attempt = success, retry_at = NULL, failures = 0 WHERE {MATCH} AND success IS NOT NULL", FUNDING_REASONS)
        context.record_modified_file(path)
    context.report(deleted_rows=deleted, reset_rows=reset)
