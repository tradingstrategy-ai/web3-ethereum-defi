# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
# ruff: noqa: S608 - Shared SQL predicates are constants and vault IDs are bound parameters.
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

import sqlite3
from contextlib import closing

from eth_defi.compat import native_datetime_utc_now
from eth_defi.hyperliquid.block import HYPEREVM_CHAIN_IDS
from eth_defi.vault.cost_worker import DATABASE
from eth_defi.vault_protocols.migration import MigrationContext

#: Text chain prefixes in the cost store's ``chain_id-address`` vault IDs.
_HYPEREVM_VAULT_CHAIN_IDS = tuple(str(chain_id) for chain_id in sorted(HYPEREVM_CHAIN_IDS))

#: Both directions must use the current queue-based Ember adapter.
_EMBER_QUEUE_VAULTS = (
    "1-0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26",  # TulipaPRWA
    "1-0xbfda6fb6e61bdeb2a2ce3befebbd4939d0d828aa",  # Enigma ONE USD
)

_DETRADE_VAULT = "1-0x7d2c2f54792ad72cb834d298f542145b06b703cb"

# Raw receipt gas alone does not price a transaction. Either every investor
# step has chargeable gas or the observation has a complete native cost.
# Lagoon's settlement gas fix applies across HyperEVM. The observation revision
# stores the protocol slug between its route version and feature flags.
_INVALID_OBSERVATION = f"""
    (success IS NOT NULL
        AND NOT EXISTS (
            SELECT 1 FROM json_each(success, '$.totals')
            WHERE json_extract(value, '$.total_cost_raw') IS NOT NULL
        )
        AND (coalesce(json_array_length(success, '$.steps'), 0) = 0
            OR EXISTS (
                SELECT 1 FROM json_each(success, '$.steps')
                WHERE json_extract(value, '$.chargeable_gas') IS NULL
            )
        )
    )
    OR (vault_id IN (?, ?) AND coalesce(json_extract(success, '$.adapter'), '') != 'EmberQueuedDepositManager')
    OR (success IS NULL AND (
        (substr(vault_id, 1, instr(vault_id, '-') - 1) IN ({", ".join("?" for _ in _HYPEREVM_VAULT_CHAIN_IDS)})
            AND revision GLOB '*:lagoon-finance:*')
        OR (vault_id = ? AND direction = 'exit')
    ))
"""
_OBSERVATION_PARAMETERS = (*_EMBER_QUEUE_VAULTS, *_HYPEREVM_VAULT_CHAIN_IDS, _DETRADE_VAULT)

_PUBLISHED_INVENTORY = "published > 0 AND refreshed = published"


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
        cleared = dict(reader.execute(f"SELECT direction, COUNT(*) FROM observation WHERE {_INVALID_OBSERVATION} GROUP BY direction", _OBSERVATION_PARAMETERS))
    if not context.dry_run and (count or cleared):
        backup_path = path.with_name(f"{path.name}.{native_datetime_utc_now():%Y%m%dT%H%M%S%f}.backup")
        with closing(sqlite3.connect(path)) as connection:
            with closing(sqlite3.connect(backup_path)) as backup:
                connection.backup(backup)
            context.record_modified_file(backup_path, backup=True)
            with connection:
                connection.execute(f"DELETE FROM observation WHERE {_INVALID_OBSERVATION}", _OBSERVATION_PARAMETERS)
                connection.execute(f"UPDATE chain_inventory SET refreshed = published + 1 WHERE {_PUBLISHED_INVENTORY}")
        context.record_modified_file(path)
    context.report(refreshed_inventories=count, cleared_entry_rows=cleared.get("entry", 0), cleared_exit_rows=cleared.get("exit", 0))
