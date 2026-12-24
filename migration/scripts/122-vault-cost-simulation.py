# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Initialise the vault cost observation store.

Purpose: Persist resumable vault cost measurements for the all-chains scanner.
Scope: Vault cost SQLite schema and optional local inspection of five protocols.
Branch: feat/vault-cost-simulation
PR title: feat: publish simulated vault entry and exit costs
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1857
Preserves: Vault catalogue, price history and previous cost observations.
Expected: Create the additive simulation schema and leave existing measurements intact.
"""

import os
from contextlib import closing
from pathlib import Path

from eth_defi.vault.cost_worker import DATABASE, inspect_inventory, open_store
from eth_defi.vault_protocols.migration import MigrationContext


def migrate(context: MigrationContext) -> None:
    """Initialise the schema on apply and report the target path on an ordinary preview.

    The local preview script sets a report path to request a fork run through
    :func:`~eth_defi.vault.cost_worker.inspect_inventory` on its staged copy.
    Applying the migration only needs filesystem access.

    :param context: Numbered runner context owning preview and apply state.
    """
    report_path = os.environ.get("VAULT_COST_LOCAL_REPORT")
    if context.dry_run and report_path:
        context.report(**inspect_inventory(context.data_dir, Path(report_path)))
        return
    if context.dry_run:
        context.report(cost_store=str(context.data_dir / DATABASE))
        return
    path = context.data_dir / DATABASE
    with closing(open_store(path)):
        context.record_modified_file(path)
