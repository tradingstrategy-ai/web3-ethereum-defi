# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Initialise the vault cost observation store.

Purpose: Give the vault cost daemon its own transactional state.
Scope: Vault cost SQLite schema and optional local inspection of five protocols.
Branch: feat/vault-cost-simulation
PR title: feat: publish simulated vault entry and exit costs
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1855
Preserves: Vault catalogue, price history and previous cost observations.
Expected: Create the additive worker schema and leave existing measurements intact.
"""

import os
from contextlib import closing
from pathlib import Path

from eth_defi.utils import wait_other_writers
from eth_defi.vault.cost_worker import DATABASE, inspect_inventory, open_store
from eth_defi.vault_protocols.migration import MigrationContext


def migrate(context: MigrationContext) -> None:
    """Create the worker store, or inspect a disposable local snapshot.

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
    with wait_other_writers(path, timeout=1), closing(open_store(path)):
        context.record_modified_file(path)
