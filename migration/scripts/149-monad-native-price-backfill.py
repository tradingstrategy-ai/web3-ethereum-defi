"""Fill the readable Monad native price gap and release validated histories.

Purpose: Reconnect aprMON and official shMON to routine historical scanning.
Scope: Two chain 143 vaults from the reviewed reader checkpoint to the
guarded apply's committed Monad continuation block, clipped to readable state.
Branch: fix-monad-native-vault-denomination
PR title: fix: restore Monad native-denominated vault pricing
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1916
Issue: https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1915
Preserves: Reader state, earlier unit repairs, unrelated histories and the
unverified ShMonad-labelled vault's publication hold.
Expected: Genuine MON prices inside the available part of the frozen gap.

LLM-generated operational migration. Review before apply.
"""

import math
from pathlib import Path

import pyarrow.parquet as pq

from eth_defi.event_reader.timestamp_storage import file_digest
from eth_defi.token import is_native_vault_denomination
from eth_defi.vault.monad_native import MONAD_NATIVE_RELEASE_FILE, MONAD_NATIVE_REPAIR_VAULTS
from eth_defi.vault.publication_state import read_publication_state, write_publication_state
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.price_backfill import READER_STATE_FILE_NAME, PriceBackfillOutcome, PriceBackfillTarget, check_pending_reader_publication, read_price_cursor, run_price_backfill

# ruff: noqa: N999 - numbered migration module

#: Both reviewed readers last processed 133,070,208 before the outage.
GAP_START = 133_070_209
#: The blocked scan still owned this bulk cursor. Require stage A to advance first.
INCIDENT_RESUME = 133_079_209


def _validate_backfill(path: Path, outcomes: list[PriceBackfillOutcome]) -> None:
    """Check proposed MON observations and the complete reviewed scope.

    :param path: Staged Parquet after the ordinary writer verified its counts.
    :param outcomes: Per-vault backfill results. Both targets must have a price.
    :raises ValueError: If either target lacks a validated priced history.
    """
    by_id = {outcome["vault"]: outcome for outcome in outcomes}
    if len(outcomes) != len(MONAD_NATIVE_REPAIR_VAULTS) or set(by_id) != {spec.as_string_id() for spec in MONAD_NATIVE_REPAIR_VAULTS}:
        raise ValueError("Incomplete Monad native backfill scope")
    for spec in MONAD_NATIVE_REPAIR_VAULTS:
        outcome = by_id[spec.as_string_id()]
        # A failed probe at the committed tip can come from a lagging
        # provider. Keep the hold until both vaults have a readable sample.
        if outcome["status"] != "written" or not outcome["price_rows_written"]:
            raise ValueError(f"No valid backfill outcome for {spec.as_string_id()}: {outcome['status']}")
        # Inspect the rows written in the executable range. Older samples
        # can survive below the clipped start and were repaired by 148.
        rows = pq.read_table(
            path,
            columns=["share_price", "total_assets", "total_supply"],
            filters=[
                ("chain", "=", spec.chain_id),
                ("address", "=", spec.vault_address),
                ("block_number", ">=", outcome["scanned_start_block"]),
                ("block_number", "<", outcome["planned_end_block"]),
            ],
        )
        if rows.num_rows != outcome["rows_written"]:
            raise ValueError(f"Staged native row count disagrees for {spec.as_string_id()}")
        for row in rows.to_pylist():
            price = row["share_price"]
            # The scope is two liquid-staking vaults for which 1 share is
            # worth order-one MON. A broad reviewed band stops a wrong
            # unit or non-economic result while allowing staking accrual.
            if price is None or not 0.9 <= price <= 3:
                raise ValueError(f"Unusable native price for {spec.as_string_id()}: {price}")
            if any(row[key] is None or not math.isfinite(row[key]) or row[key] <= 0 for key in ("total_assets", "total_supply")):
                raise ValueError(f"Incomplete native valuation for {spec.as_string_id()}")


def migrate(context: MigrationContext) -> None:
    """Complete an address-scoped backfill and acknowledge publication.

    :param context: Guarded numbered migration attempt. Preview keeps the
        release hold intact. A failed apply records the attempted end block.
    """
    directory = context.data_dir
    receipt = directory / MONAD_NATIVE_RELEASE_FILE
    released = [spec.as_string_id() for spec in MONAD_NATIVE_REPAIR_VAULTS]
    # A previous attempt can publish the receipt before the numbered
    # runner records success. Acknowledge it without doing the RPC work again.
    completed = read_publication_state(receipt)
    if completed.get("version") == 1 and completed.get("released") == released:
        context.report(already_released=True, price_backfill=completed["outcomes"])
        return

    # Keep the scanner hold in place until the catalogue and the historic
    # prices use the same denomination. Migration 148 owns that conversion.
    for spec in MONAD_NATIVE_REPAIR_VAULTS:
        token = context.metadata().rows[spec]["_denomination_token"]
        if not is_native_vault_denomination(spec.chain_id, token["address"]) or (token["symbol"], token["decimals"]) != ("MON", 18):
            raise ValueError(f"Run the Monad unit repair before releasing {spec.as_string_id()}")

    # Freeze the healthy scanner's upper bound while the writer lock is
    # held. If operators resume the live scanner between attempts, include
    # any newly committed blocks while keeping the original gap start.
    check_pending_reader_publication(directory)
    end = read_price_cursor(directory, 143) + 1
    if end <= INCIDENT_RESUME:
        raise ValueError("Resume healthy Monad pricing before backfilling the held vaults")
    # A lower cursor signals that scanner state changed backwards between
    # guarded attempts. Refuse to shrink the previously reviewed range.
    previous_end = context.other_data.get("storage_recovery", {}).get(str(receipt), {}).get("end_block", 0)
    if end < previous_end:
        raise ValueError("Committed Monad reader cursor predates the previous backfill attempt")
    if not context.dry_run:
        # Record the reader state that supplied this attempt's end block.
        # A later healthy scan can advance that state between attempts.
        state_digest = file_digest(directory / READER_STATE_FILE_NAME)
        context.report(storage_recovery={str(receipt): {"source_hash": state_digest, "phase": "pending", "end_block": end}})
    targets = [PriceBackfillTarget(spec.chain_id, spec.vault_address, GAP_START, end) for spec in MONAD_NATIVE_REPAIR_VAULTS]
    # The shared writer clips the evicted prefix and stages both targets
    # in one Parquet. Scheduled reader cursors and other vault histories
    # stay intact. The validator runs before that file can be published.
    outcomes = run_price_backfill(context, targets, validate_staged=_validate_backfill)
    context.report(price_backfill=outcomes, release_start=GAP_START, release_end=end)
    if not context.dry_run:
        # Publish this last. The next live scan and exporter can lift the
        # hold only after both reviewed histories are in the committed file.
        write_publication_state(receipt, {"version": 1, "released": released, "outcomes": outcomes})
        context.record_modified_file(receipt)
