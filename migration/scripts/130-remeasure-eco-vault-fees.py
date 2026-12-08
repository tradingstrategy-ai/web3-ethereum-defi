# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Queue legacy ECO vault receipts for complete fee measurement.

Purpose: The fee estimator from #1876 can price routes that previously
    saved a successful simulation without a complete network fee. Those
    successes wait 30 to 60 days for an ordinary refresh.
Scope: Thirteen default directions across seven reviewed ECO vaults on
    Base, Arbitrum and Monad, under their published inventory revisions.
Branch: fix/eco-incomplete-vault-fee-backfill
PR title: fix: remeasure legacy ECO vault receipts with incomplete fees
PR: Pending. Tracks https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1872
Preserves: Complete fees, observations from the new estimator, latest
    attempts, non-default routes, other vaults and existing inventories.
    A SQLite backup retains every original receipt.
Expected: Up to seven entries and six exits become due for the next cost
    pass if the vault still qualifies. The following upload publishes the
    remeasurement results. The old unpriced success is absent from the
    catalogue until a new simulation succeeds. The backup retains the
    original receipt. Normal deposit, redemption and TVL checks apply.
    The report lists any reviewed directions that were skipped.

LLM-generated operational migration. Changes require human review.
"""

import json
import sqlite3
from collections import Counter
from contextlib import closing

from eth_defi.compat import native_datetime_utc_now
from eth_defi.vault import cost_worker
from eth_defi.vault.cost_fee import complete_reference_totals, has_reference_fee_evidence
from eth_defi.vault_protocols.migration import MigrationContext

#: Default directions with a legacy success and no complete fee in the
#: 8 December 2026 14:22:42 UTC catalogue used for the ECO coverage audit.
TARGETS: dict[int, dict[str, tuple[str, ...]]] = {
    143: {
        "0x23b148d8f389c5821739381f1ff87bb7e1162566": ("entry", "exit"),  # aHYPER Looping Vault
    },
    8453: {
        "0x1166250d1d6b5a1dbb73526257f6bb2bbe235295": ("entry", "exit"),  # yoUSD Looopeer
        "0x8092ca384d44260ea4feaf7457b629b8dc6f88f0": ("entry", "exit"),  # DeTrade Core USDC
        "0xad20523a7dc37babc1cc74897e4977232b3d02e5": ("entry", "exit"),  # gTrade
    },
    42161: {
        "0x1723cb57af58efb35a013870c90fcc3d60174a4e": ("entry", "exit"),  # Angmar Capital
        "0x58bfc95a864e18e8f3041d2fcd3418f48393fe6a": ("entry", "exit"),  # Plutus Hedge Token
        "0xd3443ee1e91af28e5fb858fbd0d72a63ba8046e0": ("entry",),  # gTrade exit had no success
    },
}


def _find_legacy_directions(connection: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """Find reviewed receipts that still block a fresh measurement.

    Use the same candidate and revision lookup as
    :py:func:`~eth_defi.vault.cost_worker.simulate_published_vault_costs`
    so obsolete adapter revisions stay intact.

    :param connection: Open cost-store connection. This function only reads it.
    :return: Vault ID, revision and direction for each due reset.
    """
    resets = []
    for chain_id, targets in TARGETS.items():
        inventory = connection.execute(
            "SELECT candidates FROM chain_inventory WHERE chain_id = ? AND published > 0",
            (chain_id,),
        ).fetchone()
        if inventory is None:
            continue
        for candidate in cost_worker._published_candidates(chain_id, inventory[0]):
            directions = targets.get(candidate.address.lower())
            if not directions:
                continue
            revision = cost_worker._identity(candidate)
            for direction, raw_success in connection.execute(
                "SELECT direction, success FROM observation WHERE vault_id = ? AND revision = ? AND scenario = 'default' AND success IS NOT NULL",
                (candidate.vault_id, revision),
            ):
                if direction not in directions:
                    continue
                success = json.loads(raw_success)
                if not has_reference_fee_evidence(success) and not complete_reference_totals(success):
                    resets.append((candidate.vault_id, revision, direction))
    return resets


def migrate(context: MigrationContext) -> None:
    """Clear the freshness and retry state for the reviewed legacy receipts.

    The scanner already processes published inventories after a successful
    upload. Clearing the success marker and retry deadline makes the existing
    scheduler pick up these directions.

    :param context: Numbered runner context owning preview and apply state.
    """
    path = context.data_dir / cost_worker.DATABASE
    store_present = path.exists()
    resets = []
    if store_present:
        mode = "ro" if context.dry_run else "rw"
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True)) as connection:
            resets = _find_legacy_directions(connection)
            if resets and not context.dry_run:
                backup_path = path.with_name(f"{path.name}.{native_datetime_utc_now():%Y%m%dT%H%M%S%f}.backup")
                with closing(sqlite3.connect(backup_path)) as backup:
                    connection.backup(backup)
                context.record_modified_file(backup_path, backup=True)
                with connection:
                    connection.executemany(
                        """
                        UPDATE observation SET success = NULL, retry_at = NULL, failures = 0
                        WHERE vault_id = ? AND revision = ? AND scenario = 'default' AND direction = ?
                        """,
                        resets,
                    )
                context.record_modified_file(path)

    counts = Counter(direction for _, _, direction in resets)
    reviewed = {f"{chain_id}-{address}:{direction}" for chain_id, targets in TARGETS.items() for address, directions in targets.items() for direction in directions}
    reset_ids = {f"{vault_id.lower()}:{direction}" for vault_id, _, direction in resets}
    context.report(
        changed_rows=len(resets),
        reset_entry_rows=counts["entry"],
        reset_exit_rows=counts["exit"],
        not_reset=sorted(reviewed - reset_ids),
        cost_store="present" if store_present else "missing",
    )
