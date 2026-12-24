"""Repair native ETH units in the reviewed Mellow catalogue and prices.

Purpose: Correct denomination metadata and amounts recorded with zero decimals.
Scope: Ethereum Mellow stRATEGY, Lido Earn ETH and Theoriq AlphaVault ETH;
raw blocks 25,453,361 through 26,639,171 from the 24 December 2026 snapshot.
Branch: fix/scanner-native-eth-1921
PR title: fix: recover native ETH prices for three Mellow vaults
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1921
Preserves: Missing valuations, share supply, fees, unrelated rows, Parquet
schema and reader state. Normal incremental cleaning refreshes changed histories.
Expected: 530, 618 and 417 corrected price/NAV pairs, or already repaired values.

LLM-generated operational migration. Review before apply.
"""

import math
import pickle
import tempfile
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from eth_typing import HexAddress
from tqdm_loggable.auto import tqdm
from web3 import Web3

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.token import NATIVE_ASSET_ADDRESS, fetch_erc20_details
from eth_defi.vault.base import VaultSpec, vault_price_parquet_options, verify_parquet_file
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.price_backfill import PRICE_FILE_NAME, READER_STATE_FILE_NAME, check_pending_reader_publication, publish_staged_price_backfill

# ruff: noqa: N999 - numbered migration module


@dataclass(slots=True, frozen=True)
class ReviewedHistory:
    """Identity and acceptance bounds for one audited raw history."""

    #: Expected ShareManager contract address.
    share_manager: HexAddress
    #: Total saved rows, including incomplete valuations.
    rows: int
    #: Rows with neither share price nor NAV.
    missing_pairs: int
    #: Inclusive ETH per share bounds.
    price_band: tuple[float, float]
    #: Inclusive accepted catalogue NAV in ETH.
    nav_band: tuple[float, float]


#: Fixed migration inventory. Keep independent of later adapter additions.
SCOPES = {
    VaultSpec(1, "0x277c6a642564a91ff78b008022d65683cee5ccc5"): ReviewedHistory(HexAddress("0xcd3c0f51798d1daa92fb192e57844ae6cee8a6c7"), 531, 1, (1.03, 1.07), (70_000, 110_000)),
    VaultSpec(1, "0x6a37725ca7f4ce81c004c955f7280d5c704a249e"): ReviewedHistory(HexAddress("0xbbfc8683c8fe8cf73777fede7ab9574935fea0a4"), 620, 2, (1, 1.04), (70_000, 110_000)),
    VaultSpec(1, "0xdbc81b33a23375a90c8ba4039d5738cb6f56fe8d"): ReviewedHistory(HexAddress("0x4076d217faa2813165235b4f0d9c03b67bff9355"), 444, 27, (1.01, 1.06), (10, 150)),
}
FIRST_BLOCK = 25_453_361
LAST_BLOCK = 26_639_171
SCALE = 10**18
AMOUNTS = ("share_price", "total_assets")
ANCILLARY = ("available_liquidity", "utilisation", "max_deposit", "max_redeem")


def _missing(value: float | None) -> bool:
    """Identify null and NaN observations without accepting infinities."""
    return value is None or math.isnan(value)


def _metadata_updates(context: MigrationContext) -> dict[VaultSpec, dict]:
    """Validate persisted token identities and stage only denomination and NAV.

    :param context: Guarded migration attempt sharing the staged catalogue.
    :return: Replacement records for legacy rows whose units can be verified.
    """
    updates = {}
    rows = context.metadata().rows
    for spec, history in SCOPES.items():
        minimum_nav, maximum_nav = history.nav_band
        row = rows[spec]
        detection = row["_detection_data"]
        if row.get("Protocol") != "Mellow" or (detection.chain, detection.address.lower()) != (spec.chain_id, spec.vault_address) or ERC4626Feature.mellow_like not in detection.features:
            raise ValueError(f"Unexpected Mellow catalogue identity for {spec}")
        share = row["_share_token"]
        if (share["chain"], share["address"].lower(), share["decimals"]) != (spec.chain_id, history.share_manager, 18):
            raise ValueError(f"Unexpected Mellow ShareManager for {spec}")
        denomination = row["_denomination_token"]
        if (denomination["chain"], denomination["address"].lower(), denomination.get("total_supply")) != (spec.chain_id, NATIVE_ASSET_ADDRESS, None):
            raise ValueError(f"Unexpected Mellow denomination for {spec}")
        for field in ("_minimum_deposit", "_available_liquidity", "_high_water_mark"):
            if row.get(field) not in (0, None):
                raise ValueError(f"Unexpected {field} for {spec}")

        denomination_units = (denomination["decimals"], denomination.get("symbol"), row.get("Denomination"))
        nav = row["NAV"]
        if not isinstance(nav, (float, int, Decimal)) or not math.isfinite(nav):
            raise ValueError(f"Missing or non-finite Mellow NAV for {spec}")
        if denomination_units == (18, "ETH", "ETH") and minimum_nav <= nav <= maximum_nav:
            continue
        if denomination_units != (0, None, None) or denomination.get("name") is not None or not minimum_nav <= nav / SCALE <= maximum_nav:
            raise ValueError(f"Unexpected Mellow denomination or NAV units for {spec}")
        token = fetch_erc20_details(Web3(), NATIVE_ASSET_ADDRESS, chain_id=spec.chain_id, native_vault_asset=True, native_vault_address=spec.vault_address, cache=None)
        updates[spec] = {**row, "Denomination": token.symbol, "_denomination_token": token.export(), "NAV": nav / SCALE}
    return updates


def _check_reader_states(path: Path) -> None:
    """Verify that the existing target readers need no persisted unit repair.

    :param path: Trusted hourly reader-state pickle. Opened read-only.
    """
    with path.open("rb") as stream:
        states = pickle.load(stream)  # noqa: S301 - trusted scanner data.
    for spec, history in SCOPES.items():
        state = states[spec]
        identity = (
            state["chain_id"],
            state["vault_address"].lower(),
            (state.get("denomination_token_address") or "").lower(),
            (state.get("share_token_address") or "").lower(),
        )
        expected_identity = spec.chain_id, spec.vault_address, NATIVE_ASSET_ADDRESS, history.share_manager
        if identity != expected_identity:
            raise ValueError(f"Unexpected valuation or identity in the saved reader for {spec}")

        # These readers must still be empty. Any observed values or progress
        # require a fresh audit before reusing this migration's fixed bounds.
        observed_fields = ("last_tvl", "first_block", "last_block", "first_read_at", "last_call_at", "peaked_at", "peaked_tvl", "faded_at")
        zero_fields = ("last_share_price", "max_tvl", "entry_count")
        symbol = state.get("token_symbol")
        has_token_symbol = symbol is not None and symbol != ""
        if any(state.get(field) is not None for field in observed_fields) or any(state.get(field) != 0 for field in zero_fields) or has_token_symbol:
            raise ValueError(f"Unexpected valuation or identity in the saved reader for {spec}")


def _prepare_prices(path: Path, candidate: Path) -> Counter[VaultSpec]:
    """Validate the audited slice and stage only the affected float cells.

    Stream batches to preserve stored row order, address casing, all other
    columns and the existing Arrow schema, including its metadata. The
    original Parquet remains intact if any batch fails validation.

    :param path: Source hourly price Parquet.
    :param candidate: Scratch price Parquet on the same filesystem.
    :return: Count of corrected finite valuation pairs by vault.
    """
    source = pq.ParquetFile(path)
    schema = source.schema_arrow
    required = {"chain", "address", "block_number", "total_supply", *AMOUNTS, *ANCILLARY}
    if not required.issubset(schema.names) or any(schema.field(name).type != pa.float64() for name in AMOUNTS):
        raise ValueError("Unexpected raw price schema for Mellow native ETH repair")

    observed = {spec: set() for spec in SCOPES}
    missing = Counter()
    changed = Counter()
    legacy_units = set()
    addresses = pa.array([spec.vault_address for spec in SCOPES])
    with pq.ParquetWriter(candidate, schema, **vault_price_parquet_options(schema)) as writer:
        for batch in tqdm(source.iter_batches(batch_size=131_072), desc="Checking Mellow native ETH prices", unit="batch"):
            target = pc.and_(pc.equal(batch["chain"], 1), pc.is_in(pc.utf8_lower(batch["address"]), value_set=addresses))
            in_range = pc.and_(pc.greater_equal(batch["block_number"], FIRST_BLOCK), pc.less_equal(batch["block_number"], LAST_BLOCK))
            if pc.any(pc.and_(target, pc.invert(pc.fill_null(in_range, False)))).as_py():
                raise ValueError("Mellow prices outside the reviewed interval need a fresh unit audit")
            indices = pc.indices_nonzero(target)
            if len(indices):
                rows = batch.select(["address", "block_number", "total_supply", *AMOUNTS, *ANCILLARY]).take(indices).to_pylist()
                changed_indices = []
                corrected_prices = []
                corrected_assets = []
                for index, row in zip(indices.to_pylist(), rows, strict=True):
                    spec = VaultSpec(1, row["address"])
                    block = row["block_number"]
                    if block in observed[spec]:
                        raise ValueError(f"Duplicate Mellow price key for {spec} at {block}")
                    observed[spec].add(block)
                    if any(not _missing(row[name]) for name in ANCILLARY):
                        raise ValueError(f"Unexpected ancillary amount for {spec} at {block}")
                    price, assets, supply = (row["share_price"], row["total_assets"], row["total_supply"])
                    if supply is None or not math.isfinite(supply) or supply <= 0:
                        raise ValueError(f"Invalid ShareManager supply for {spec} at {block}")
                    if _missing(price) and _missing(assets):
                        missing[spec] += 1
                        continue
                    if _missing(price) or _missing(assets) or not math.isfinite(assets) or not math.isclose(assets, price * supply, rel_tol=1e-12):
                        raise ValueError(f"Inconsistent Mellow NAV for {spec} at {block}")

                    low, high = SCOPES[spec].price_band
                    if low <= price <= high:
                        legacy_units.add(False)
                        continue
                    if not low <= price / SCALE <= high:
                        raise ValueError(f"Unknown ETH price units for {spec} at {block}: {price}")
                    legacy_units.add(True)
                    changed[spec] += 1
                    changed_indices.append(index)
                    corrected_prices.append(price / SCALE)
                    corrected_assets.append(assets / SCALE)
                if changed_indices:
                    mask = pc.is_in(pa.array(range(len(batch))), value_set=pa.array(changed_indices))
                    for name, values in zip(AMOUNTS, (corrected_prices, corrected_assets), strict=True):
                        column = schema.get_field_index(name)
                        batch = batch.set_column(column, schema.field(column), pc.replace_with_mask(batch[column], mask, pa.array(values, type=pa.float64())))
            writer.write_batch(batch)

    for spec, history in SCOPES.items():
        blocks = observed[spec]
        if len(blocks) != history.rows or missing[spec] != history.missing_pairs or not {FIRST_BLOCK, LAST_BLOCK} <= blocks:
            raise ValueError(f"Unexpected audited Mellow price inventory for {spec}: {len(blocks)} rows, {missing[spec]} missing pairs")
    if len(legacy_units) != 1:
        raise ValueError("Mixed native ETH price units in the reviewed Parquet rows")
    verify_parquet_file(candidate, expected_rows=source.metadata.num_rows, expected_schema=schema)
    return changed


def migrate(context: MigrationContext) -> None:
    """Validate, persist and report the three reviewed native ETH histories.

    Each file is replaced atomically. A retry recognises the corrected
    catalogue and/or price units if an earlier attempt finished a write.

    :param context: Guarded migration attempt. Preview uses scratch Parquet.
    """
    directory = context.data_dir
    check_pending_reader_publication(directory)
    updates = _metadata_updates(context)
    _check_reader_states(directory / READER_STATE_FILE_NAME)
    source = directory / PRICE_FILE_NAME
    with tempfile.TemporaryDirectory(dir=directory, prefix="mellow-native-eth-") as scratch:
        candidate = Path(scratch) / PRICE_FILE_NAME
        changed = _prepare_prices(source, candidate)
        context.report(price_rows_changed=sum(changed.values()), price_rows_changed_by_vault={spec.as_string_id(): changed[spec] for spec in SCOPES})
        context.metadata().rows.update(updates)
        context.commit_metadata()
        if changed and not context.dry_run:
            publish_staged_price_backfill(context, source, candidate)
