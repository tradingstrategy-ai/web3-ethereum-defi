"""Fill the native ETH pricing gap for the three reviewed Mellow vaults.

Purpose: Bridge the last reviewed valuation to the live scanner's Ethereum cursor.
Scope: Ethereum Mellow stRATEGY, Lido Earn ETH and Theoriq AlphaVault ETH,
from block 26,639,172 through the committed Ethereum reader block, inclusive.
Branch: fix/scanner-native-eth-1921
PR title: fix: recover native ETH prices for three Mellow vaults
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1921
Preserves: Earlier prices, unrelated histories, metadata and reader state.
Expected: Valid ETH valuations for each of the three vaults in the reviewed gap.

LLM-generated operational migration. Review before apply.
"""

import math
from pathlib import Path

import pyarrow.parquet as pq

from eth_defi.event_reader.timestamp_storage import file_digest
from eth_defi.token import NATIVE_ASSET_ADDRESS
from eth_defi.vault.base import VaultSpec
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.price_backfill import READER_STATE_FILE_NAME, PriceBackfillOutcome, PriceBackfillTarget, check_pending_reader_publication, read_price_cursor, run_price_backfill

# ruff: noqa: N999 - numbered migration module

#: Freeze the reviewed scope independently of future runtime additions.
MELLOW_NATIVE_ETH_VAULTS = (
    "0x277c6a642564a91ff78b008022d65683cee5ccc5",
    "0x6a37725ca7f4ce81c004c955f7280d5c704a249e",
    "0xdbc81b33a23375a90c8ba4039d5738cb6f56fe8d",
)

#: First block after the previously stored price histories.
GAP_START = 26_639_172


def _validate_backfill(path: Path, outcomes: list[PriceBackfillOutcome]) -> None:
    """Check that the staged gap has the expected keys and genuine ETH prices.

    Suspicious reports remain unpriced. Every vault must still have a valid
    sample and each priced observation must agree with the ShareManager supply.

    :param path: Staged hourly price Parquet, before publication.
    :param outcomes: Result for each target's half-open sampled range.
    """
    by_id = {outcome["vault"]: outcome for outcome in outcomes}
    targets = [VaultSpec(1, address) for address in MELLOW_NATIVE_ETH_VAULTS]
    if len(outcomes) != len(targets) or set(by_id) != {spec.as_string_id() for spec in targets}:
        raise ValueError("Incomplete Mellow native ETH backfill scope")
    for spec in targets:
        outcome = by_id[spec.as_string_id()]
        if outcome["status"] != "written" or not outcome["price_rows_written"] or outcome["scanned_start_block"] != GAP_START:
            raise ValueError(f"No valid Mellow ETH backfill outcome for {spec}")
        rows = pq.read_table(
            path,
            columns=["block_number", "share_price", "total_assets", "total_supply"],
            filters=[
                ("chain", "=", spec.chain_id),
                ("address", "=", spec.vault_address),
                ("block_number", ">=", GAP_START),
                ("block_number", "<", outcome["planned_end_block"]),
            ],
        )
        blocks = set()
        priced = 0
        for row in rows.to_pylist():
            block = row["block_number"]
            if block in blocks:
                raise ValueError(f"Duplicate Mellow backfill block for {spec} at {block}")
            blocks.add(block)
            price, assets, supply = row["share_price"], row["total_assets"], row["total_supply"]
            missing_price = price is None or math.isnan(price)
            missing_assets = assets is None or math.isnan(assets)
            if missing_price and missing_assets:
                continue
            if missing_price or missing_assets or not math.isfinite(assets) or not 0.9 <= price <= 1.25 or supply is None or not math.isfinite(supply) or supply <= 0 or not math.isclose(assets, price * supply, rel_tol=1e-12):
                raise ValueError(f"Invalid Mellow ETH valuation for {spec} at {block}")
            priced += 1
        if rows.num_rows != outcome["rows_written"] or priced != outcome["price_rows_written"]:
            raise ValueError(f"Staged Mellow ETH counts disagree for {spec}")


def migrate(context: MigrationContext) -> None:
    """Backfill the gap after the reviewed catalogue denomination repair.

    A retry replaces the same bounded range, including the last committed
    block. The ordinary writer leaves the scanner's persisted cursors intact.

    :param context: Guarded runner attempt with staged metadata.
    """
    for address in MELLOW_NATIVE_ETH_VAULTS:
        spec = VaultSpec(1, address)
        row = context.metadata().rows[spec]
        token = row["_denomination_token"]
        if row.get("Protocol") != "Mellow" or row.get("Denomination") != "ETH" or (token["address"].lower(), token["symbol"], token["decimals"]) != (NATIVE_ASSET_ADDRESS, "ETH", 18):
            raise ValueError(f"Run the Mellow ETH denomination repair before the backfill for {spec}")

    check_pending_reader_publication(context.data_dir)
    end_block = read_price_cursor(context.data_dir, 1) + 1
    state = context.data_dir / READER_STATE_FILE_NAME
    previous_end = context.other_data.get("storage_recovery", {}).get(str(state), {}).get("end_block", 0)
    if end_block < previous_end or end_block <= GAP_START:
        raise ValueError("Committed Ethereum reader cursor does not cover the reviewed Mellow gap")
    if not context.dry_run:
        context.report(storage_recovery={str(state): {"source_hash": file_digest(state), "phase": "pending", "end_block": end_block}})
    targets = [PriceBackfillTarget(1, address, GAP_START, end_block) for address in MELLOW_NATIVE_ETH_VAULTS]
    run_price_backfill(context, targets, validate_staged=_validate_backfill)
    if not context.dry_run:
        context.other_data["storage_recovery"][str(state)]["phase"] = "unchanged"
