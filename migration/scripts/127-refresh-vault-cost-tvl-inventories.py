# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
# ruff: noqa: S608 - The shared inventory predicate is a constant.
"""Clear unusable cost observations and republish cost inventories.

Purpose: Remeasure entry and exit costs affected by #1872 and apply the
    current-TVL measurement floor without waiting for discovery cache expiry.
Scope: All stored successful routes lacking both chargeable gas and a complete
    native total, superseded Ember routes, Lagoon directions on HyperEVM
    and DeTrade exit without a usable success, and published cost inventories
    without a pending replacement.
Branch: eco-vault-cost-coverage-gaps-1872
PR title: feat: close vault cost simulation and export gaps
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1874
Preserves: Usable observations for unchanged routes, unrelated failures, vault
    metadata and price history. SQLite backup retains the invalidated receipts.
Expected: Cleared directions become immediately due for eligible candidates.
    Each previously published chain gets one pending inventory generation if
    needed. Scan execution and export use the normal scanner path.

LLM-generated operational migration. Changes require human review.
"""

import json
import sqlite3
from collections import Counter
from contextlib import closing

from eth_defi.compat import native_datetime_utc_now
from eth_defi.vault.cost_simulation import get_cost_simulation_adapters
from eth_defi.vault.cost_worker import DATABASE
from eth_defi.vault_protocols.migration import MigrationContext

_PUBLISHED_INVENTORY = "published > 0 AND refreshed = published"


def _find_obsolete_observations(connection: sqlite3.Connection) -> list[tuple[str, str, str, str]]:
    """Find unusable fees and observations superseded by their adapters.

    Use the stored route identity from :func:`~eth_defi.vault.cost_worker._identity`
    to select the adapter that interprets the observation.

    :param connection: Read-only connection to the cost store.
    :return: Observation primary keys to clear, including the direction.
    """
    adapters = get_cost_simulation_adapters()
    obsolete = []
    for vault_id, revision, scenario, direction, raw_success in connection.execute("SELECT vault_id, revision, scenario, direction, success FROM observation"):
        key = (vault_id, revision, scenario, direction)
        last_success = json.loads(raw_success) if raw_success is not None else None
        if raw_success is not None:
            evidence = last_success if isinstance(last_success, dict) else {}
            # Raw receipt gas alone does not price a transaction. A successful
            # route needs chargeable gas per investor step or a complete native total.
            steps = evidence.get("steps") or ()
            chargeable = bool(steps) and all(step.get("chargeable_gas") is not None for step in steps)
            native = any(total.get("total_cost_raw") is not None for total in evidence.get("totals") or ())
            if not (chargeable or native):
                obsolete.append(key)
                continue

        # A legacy revision without a protocol slug can still be checked for
        # usable fee evidence, but has no adapter to interpret its route.
        _, _, protocol_and_features = revision.partition(":")
        protocol, separator, _ = protocol_and_features.partition(":")
        if separator and (adapter := adapters.get(protocol)) is not None and adapter.should_invalidate_cost_observation(vault_id, direction, last_success):
            obsolete.append(key)
    return obsolete


def migrate(context: MigrationContext) -> None:
    """Clear stale cost rows and schedule refreshed inventory publication.

    Deleting a directional observation clears its success and its retry
    deadline together. Apply backs up the store and commits both changes in
    one transaction. Preview reads the same predicates without writing.

    :param context: Numbered runner context owning preview and apply state.
    """
    path = context.data_dir / DATABASE
    if not path.exists():
        context.report(refreshed_inventories=0, cleared_entry_rows=0, cleared_exit_rows=0, cost_store="missing")
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
        count = reader.execute(f"SELECT COUNT(*) FROM chain_inventory WHERE {_PUBLISHED_INVENTORY}").fetchone()[0]
        obsolete = _find_obsolete_observations(reader)
    if not context.dry_run and (count or obsolete):
        backup_path = path.with_name(f"{path.name}.{native_datetime_utc_now():%Y%m%dT%H%M%S%f}.backup")
        with closing(sqlite3.connect(path)) as connection:
            with closing(sqlite3.connect(backup_path)) as backup:
                connection.backup(backup)
            context.record_modified_file(backup_path, backup=True)
            with connection:
                connection.executemany("DELETE FROM observation WHERE vault_id = ? AND revision = ? AND scenario = ? AND direction = ?", obsolete)
                connection.execute(f"UPDATE chain_inventory SET refreshed = published + 1 WHERE {_PUBLISHED_INVENTORY}")
        context.record_modified_file(path)
    cleared = Counter(direction for _, _, _, direction in obsolete)
    context.report(refreshed_inventories=count, cleared_entry_rows=cleared["entry"], cleared_exit_rows=cleared["exit"])
