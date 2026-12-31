"""Repair native MON units in the reviewed historical observations.

Purpose: Correct raw denomination amounts misread with zero decimals.
Scope: aprMON and official shMON on chain 143 in the audited block intervals.
Branch: fix-monad-native-vault-denomination
PR title: fix: restore Monad native-denominated vault pricing
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1916
Issue: https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1915
Preserves: Raw row identities, other vaults, share units and reader cursors.
Expected: 4,057 aprMON and 1,644 shMON rows in the audited snapshot.

LLM-generated operational migration. Review before apply.
"""

import math
import os
import pickle
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from tqdm_loggable.auto import tqdm
from web3 import Web3

from eth_defi.event_reader.timestamp_storage import file_digest, sync_directory
from eth_defi.token import NATIVE_ASSET_ADDRESS, fetch_erc20_details, is_native_vault_denomination
from eth_defi.vault.base import VaultSpec, vault_price_parquet_options, verify_parquet_file
from eth_defi.vault.monad_native import MONAD_NATIVE_REPAIR_VAULTS
from eth_defi.vault.publication_state import publish_verified_parquet, write_publication_state
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.price_backfill import PRICE_FILE_NAME, READER_STATE_FILE_NAME, check_pending_reader_publication

# ruff: noqa: N999 - numbered migration module

#: First, exclusive last block, and independently reviewed MON price band.
# The historical values came from 18-decimal shares with denomination scale
# zero. The bands cover observed prices of 1–1.112 and 1–1.670 respectively
# and are disjoint from the same economics expressed in base units.
SCOPES = dict(zip(MONAD_NATIVE_REPAIR_VAULTS, [(36_466_519, 132_791_209, 0.9, 1.2), (37_114_519, 133_025_209, 0.9, 1.8)], strict=True))
SCALE = 10**18
AMOUNTS = ("share_price", "total_assets", "max_deposit")


def _unit_status(spec: VaultSpec, price: float) -> bool:
    """Classify a proven historical share price by this vault's MON band.

    :param spec: Reviewed native Monad vault.
    :param price: Finite positive observed price.
    :return: True for legacy base units and false for already-correct MON.
    :raises ValueError: If the observation falls outside both unit bands.
    """
    _, _, low, high = SCOPES[spec]
    if low <= price <= high:
        return False
    if low * SCALE <= price <= high * SCALE:
        return True
    raise ValueError(f"Unknown price units for {spec.as_string_id()}: {price}")


def _prepare_prices(path: Path, candidate: Path) -> list[dict]:
    """Stage price rows and freeze their changed values in the recovery manifest.

    Iterate Arrow batches to preserve the original schema, stored case and
    row order. Audit the entire history of the two targets for unproven
    units. All other data passes through the writer without transformation.

    :param path: Original raw Parquet.
    :param candidate: Staged Parquet.
    :return: JSON-safe original/corrected fields keyed by vault and block.
    """
    source = pq.ParquetFile(path)
    schema = source.schema_arrow
    required = {"chain", "address", "block_number", "available_liquidity", *AMOUNTS}
    if not required.issubset(schema.names) or any(not pa.types.is_float64(schema.field(name).type) for name in AMOUNTS):
        raise ValueError("Unexpected raw price schema for Monad native repair")

    manifest = []
    observed = set()
    addresses = pa.array([spec.vault_address for spec in SCOPES])
    with pq.ParquetWriter(candidate, schema, **vault_price_parquet_options(schema)) as writer:
        # Walk the full file in bounded batches. Production keeps many
        # chains in this Parquet, so preserve each unrelated row in place.
        batches = source.iter_batches(batch_size=131_072)
        for batch in tqdm(batches, desc="Verifying Monad native price units", unit="batch"):
            # Match canonical vault identities while retaining the stored
            # address casing and the order of the original observations.
            mask = pc.and_(pc.equal(batch["chain"], 143), pc.is_in(pc.utf8_lower(batch["address"]), value_set=addresses))
            indices = pc.indices_nonzero(mask)
            if len(indices):
                rows = batch.select(["address", "block_number", "available_liquidity", *AMOUNTS]).take(indices).to_pylist()
                changed_indices = []
                corrected = {name: [] for name in AMOUNTS}
                for index, row in zip(indices.to_pylist(), rows, strict=True):
                    spec = VaultSpec(143, row["address"])
                    block = row["block_number"]
                    key = (spec, block)
                    if block is None or key in observed:
                        raise ValueError(f"Missing or duplicated Monad price key {key}")
                    observed.add(key)
                    price = row["share_price"]
                    if price is None or not math.isfinite(price):
                        # Neither audited history had an incomplete price.
                        # Reject unknown provenance rather than guessing NAV units.
                        raise ValueError(f"Unpriced Monad observation {key}")
                    if not _unit_status(spec, price):
                        # The reviewed MON and base-unit price bands are
                        # disjoint. A valid MON row is already repaired.
                        continue
                    first, end, _, _ = SCOPES[spec]
                    if not first <= block < end:
                        raise ValueError(f"Unscaled Monad observation outside reviewed range {key}")
                    liquidity = row["available_liquidity"]
                    if liquidity is not None and not math.isnan(liquidity) and liquidity != 0:
                        raise ValueError(f"Unknown liquidity units for {key}")
                    changes = {}
                    # These fields use denomination units. Supply and share
                    # limits already use the independent ERC-20 share scale.
                    for name in AMOUNTS:
                        old = row[name]
                        if old is not None and not math.isnan(old) and (not math.isfinite(old) or old < 0):
                            raise ValueError(f"Unexpected {name} for {key}")
                        new = None if old is None else old / SCALE
                        corrected[name].append(new)
                        if old is not None and math.isfinite(old):
                            changes[name] = [old, new]
                    manifest.append({"vault": spec.as_string_id(), "block": block, "amounts": changes})
                    changed_indices.append(index)
                if changed_indices:
                    # Replace only the cells identified in the manifest.
                    # The verified writer retains the original schema.
                    replace = pc.is_in(pa.array(range(len(batch))), value_set=pa.array(changed_indices))
                    for name, values in corrected.items():
                        column = schema.get_field_index(name)
                        batch = batch.set_column(column, schema.field(column), pc.replace_with_mask(batch[column], replace, pa.array(values, type=pa.float64())))
            writer.write_batch(batch)
    if {spec for spec, _ in observed} != set(SCOPES):
        raise ValueError("Missing Monad histories in the reviewed raw Parquet")
    verify_parquet_file(candidate, expected_rows=source.metadata.num_rows, expected_schema=schema)
    return manifest


def _prepare_reader_states(path: Path, candidate: Path) -> None:
    """Clear affected adaptive USD history while retaining every reader cursor.

    :param path: Existing hourly reader-state pickle.
    :param candidate: New reader-state pickle to publish after validation.
    """
    with path.open("rb") as stream:
        states = pickle.load(stream)  # noqa: S301 - trusted scanner data.
    for spec in SCOPES:
        state = states[spec]
        if not is_native_vault_denomination(spec.chain_id, state.get("denomination_token_address") or ""):
            raise ValueError(f"Unexpected saved denomination for {spec.as_string_id()}")
        price = state.get("last_share_price")
        if price is not None and price > 0 and _unit_status(spec, float(price)):
            state["last_share_price"] = price / SCALE
        # Preserve sampled block and timestamp checkpoints. Only the price
        # units and the derived USD scheduling state need correction.
        state.update(last_tvl=None, max_tvl=Decimal(0), peaked_at=None, peaked_tvl=None, faded_at=None, vault_poll_frequency="unverified_tvl", token_symbol="MON", unsupported_token=True)
    with candidate.open("wb") as stream:
        pickle.dump(states, stream, protocol=4)


def _metadata_updates(context: MigrationContext) -> dict[VaultSpec, dict]:
    """Validate metadata and calculate updates without changing the catalogue.

    :param context: Numbered runner's shared staging context.
    :return: Corrected records to merge once scope and original files validate.
    """
    rows = context.metadata().rows
    token = fetch_erc20_details(Web3(), NATIVE_ASSET_ADDRESS, chain_id=143, native_vault_asset=True, cache=None)
    updates = {}
    for spec in SCOPES:
        record = rows[spec]
        denomination = record["_denomination_token"]
        if not is_native_vault_denomination(spec.chain_id, denomination["address"]):
            raise ValueError(f"Unexpected catalogue asset for {spec.as_string_id()}")
        decimals, symbol = denomination["decimals"], denomination.get("symbol")
        if decimals == token.decimals and symbol == token.symbol and record.get("Denomination") == token.symbol:
            # The new scanner may have refreshed this catalogue row during
            # the healthy catch-up. Its NAV already uses MON in that case.
            continue
        if decimals != 0 or symbol or record.get("Denomination"):
            raise ValueError(f"Unknown catalogue denomination units for {spec.as_string_id()}")
        updated = {**record, "Denomination": token.symbol, "_denomination_token": token.export()}
        nav = record.get("NAV")
        if nav is not None:
            if nav < 0 or not math.isfinite(nav):
                raise ValueError(f"Unexpected legacy NAV for {spec.as_string_id()}")
            updated["NAV"] = nav / SCALE
        for field in ("_minimum_deposit", "_available_liquidity", "_high_water_mark"):
            # These slots were empty on both recorded generic adapters.
            # Do not silently convert an input with independent provenance.
            if record.get(field) not in (0, None):
                raise ValueError(f"Unreviewed legacy {field} for {spec.as_string_id()}")
        updates[spec] = updated
    return updates


def _check_recovery(context: MigrationContext, records: dict[str, dict]) -> None:
    """Verify the durable input or output for each file before resuming.

    :param context: Guarded runner with the resolved production data path.
    :param records: Journalled file paths, backups and checksums from preparation.
    :raises ValueError: If the recorded files or their contents disagree.
    """
    expected_names = {PRICE_FILE_NAME, READER_STATE_FILE_NAME}
    if set(records) != {str(context.data_dir / name) for name in expected_names}:
        raise ValueError("Unexpected file inventory for interrupted Monad unit repair")
    for name, entry in records.items():
        path = Path(name)
        digest = file_digest(path)
        if file_digest(Path(entry["backup"])) != entry["source_hash"]:
            raise ValueError(f"Monad repair backup changed: {path}")
        if digest == entry["candidate_hash"]:
            # The rename may have completed before the runner saved progress.
            continue
        if digest != entry["source_hash"] or file_digest(Path(entry["candidate"])) != entry["candidate_hash"]:
            raise ValueError(f"Monad repair input or stage changed: {path}")


def migrate(context: MigrationContext) -> None:
    """Repair the reviewed histories and resume safely between file commits.

    :param context: Guarded numbered migration attempt. Preview stages in
        scratch only, while apply retains backups and a row-level manifest.
    """
    directory = context.data_dir
    # Replacing the Parquet would invalidate a live-scanner recovery receipt
    # tied to its file identity. Recover that progress before any repair.
    check_pending_reader_publication(directory)
    updates = _metadata_updates(context)
    originals = [directory / PRICE_FILE_NAME, directory / READER_STATE_FILE_NAME]
    records = context.other_data.get("storage_recovery", {})
    if not records:
        # Keep prepared files after a failed apply so the next attempt can
        # recognise each original or its verified byte-for-byte replacement.
        with tempfile.TemporaryDirectory(dir=directory, prefix=".monad-native-preview-") as scratch:
            stages = [Path(scratch) / path.name for path in originals]
            rows = _prepare_prices(originals[0], stages[0])
            _prepare_reader_states(originals[1], stages[1])
            counts = Counter(row["vault"] for row in rows)
            context.report(price_rows_changed=len(rows), price_rows_changed_by_vault=dict(sorted(counts.items())))
            if not context.dry_run:
                recovery = Path(tempfile.mkdtemp(dir=directory, prefix=".monad-native-recovery-"))
                for source, stage in zip(originals, stages, strict=True):
                    # Keep the original file under a second name before
                    # atomically replacing its live path during commit.
                    backup = recovery / f"{source.name}.before"
                    os.link(source, backup)
                    context.record_modified_file(backup, backup=True)
                    candidate = recovery / stage.name
                    publish_verified_parquet(stage, candidate)
                    records[str(source)] = {
                        "source_hash": file_digest(source),
                        "candidate_hash": file_digest(candidate),
                        "backup": str(backup),
                        "candidate": str(candidate),
                        "phase": "prepared",
                    }
                manifest = recovery / "price-units-manifest.json"
                write_publication_state(manifest, {"version": 1, "rows": rows})
                sync_directory(recovery)
                sync_directory(directory)
                # Persist the original and candidate identities before the
                # first live file changes. A retry can recognise either.
                context.record_modified_file(manifest, backup=True)
                context.report(storage_recovery=records, manifest=str(manifest))
    if records:
        _check_recovery(context, records)

    # The runner handles the metadata backup and staged catalogue itself.
    # Its records are independently idempotent by reviewed token identity
    # and decimals, including metadata already refreshed by the new runtime.
    context.metadata().rows.update(updates)
    context.commit_metadata()

    if not context.dry_run:
        for path in originals:
            entry = records[str(path)]
            # A crash can land after the rename and before the journal
            # update. Compare bytes to recognise a completed replacement.
            if file_digest(path) != entry["candidate_hash"]:
                publish_verified_parquet(Path(entry["candidate"]), path)
            context.record_modified_file(path)
            entry["phase"] = "published"
            context.report(storage_recovery=records)
