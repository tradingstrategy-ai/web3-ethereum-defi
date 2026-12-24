"""Exercise the numbered Mellow ETH repairs through a guarded migration batch."""

import math
import pickle
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from eth_defi.testing.mellow_native import CURSOR, FIRST, LAST, REVIEWED, STAMP, build_legacy_mellow_native_eth_rows
from eth_defi.vault.base import VaultBase, VaultHistoricalRead, VaultSpec
from eth_defi.vault.incremental_cleaning import cleaning_snapshot
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext, discover_migrations, load_state, run_pending_migrations
from eth_defi.vault_protocols.repairs import price_backfill

REPAIR = "151-mellow-native-eth-price-units.py"
BACKFILL = "152-mellow-native-eth-price-backfill.py"
RAW = "vault-prices-1h.parquet"
META = "vault-metadata-db.pickle"
STATES = "vault-reader-state-1h.pickle"
OTHER = VaultSpec(42161, REVIEWED[0][0].vault_address)
CURSOR_VAULT = VaultSpec(1, "0x" + "1" * 40)
NATIVE_REVISION = {b"vault.native_revisions": b'{"9992":[42]}'}


@pytest.fixture()
def mellow_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Stage representative native prices, metadata and reader cursors.

    The rows use the production keys and counts, with finite pairs, both
    missing encodings and a distinct chain sharing one of the reviewed addresses.
    """
    data = tmp_path / "data"
    scripts = tmp_path / "scripts"
    timestamp_cache = tmp_path / "timestamps"
    for folder in (data, scripts, timestamp_cache):
        folder.mkdir()
    for spec in discover_migrations():
        if spec.name in {REPAIR, BACKFILL}:
            (scripts / spec.name).write_bytes(spec.source)
    (timestamp_cache / "1-timestamps.duckdb").write_bytes(b"fixture cache")
    monkeypatch.setenv("TIMESTAMP_CACHE", str(timestamp_cache))
    monkeypatch.delenv(price_backfill.BACKFILL_BLOCKS_ENV, raising=False)

    metadata, states, rows = build_legacy_mellow_native_eth_rows()
    states.update({CURSOR_VAULT: {"last_block": CURSOR}, OTHER: {"last_block": CURSOR + 10_000}})
    metadata[OTHER] = {"Name": "Deferred Arbitrum vault", "Protocol": "Mellow", "Denomination": None}
    rows.append({"chain": OTHER.chain_id, "address": OTHER.vault_address, "block_number": FIRST, "timestamp": STAMP, "share_price": 1e18, "total_assets": 1e24, "total_supply": 1e6})
    VaultDatabase(rows=metadata).write(data / META)
    (data / STATES).write_bytes(pickle.dumps(states))
    pq.write_table(pa.Table.from_pylist(rows, schema=VaultHistoricalRead.to_pyarrow_schema()).replace_schema_metadata(NATIVE_REVISION), data / RAW)
    return data, scripts


def test_mellow_migration_batch_preview_failure_and_retry(mellow_pipeline: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """Preview both scripts, reject a bad gap, then retry after a price-file rename."""
    data, scripts = mellow_pipeline
    files = [data / name for name in (RAW, META, STATES)]
    metadata_path, state_path = data / META, data / "migration.json"
    original_bytes = [path.read_bytes() for path in files]
    original_snapshots = cleaning_snapshot(data / RAW, metadata_path, data / "settlements.duckdb")
    original_rows = pq.read_table(data / RAW)
    calls = []
    valid_gap = True

    def fake_scan(*, output_fname: Path, vaults: list[VaultBase], start_block: int, end_block: int, **_kwargs: object) -> dict:
        """Supply one gap sample via the ordinary staged backfill helper."""
        (vault,) = vaults
        address = vault.address.lower()
        calls.append((address, start_block, end_block))
        table = pq.read_table(output_fname)
        rows = table.to_pylist()
        kept = [row for row in rows if not (row["chain"] == 1 and row["address"] == address and start_block <= row["block_number"] < end_block)]
        price = 1.05 if valid_gap else 1.05e18
        kept.append({"chain": 1, "address": address, "block_number": end_block - 1, "timestamp": STAMP, "share_price": price, "total_assets": price * 750, "total_supply": 750.0})
        pq.write_table(pa.Table.from_pylist(kept, schema=table.schema), output_fname)
        return {"chain_id": 1, "start_block": start_block, "end_block": end_block, "rows_deleted": len(rows) + 1 - len(kept), "existing_row_count": len(kept) - 1, "rows_written": 1, "rows_written_by_vault": {address: 1}, "price_rows_written_by_vault": {address: 1}}

    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=1, get_code=lambda *_args, **_kwargs: b"\x01"))
    monkeypatch.setattr(price_backfill, "read_json_rpc_url", lambda _chain_id: "https://rpc.example")
    monkeypatch.setattr(price_backfill, "create_multi_provider_web3", lambda _url: web3)
    monkeypatch.setattr(price_backfill, "MultiProviderWeb3Factory", lambda _url: None)
    monkeypatch.setattr(price_backfill, "get_almost_latest_block_number", lambda _web3: CURSOR + 10)
    monkeypatch.setattr(price_backfill, "configure_hypersync_from_env", lambda _web3: SimpleNamespace(hypersync_client=None))
    monkeypatch.setattr(price_backfill, "scan_historical_prices_to_parquet", fake_scan)

    options = {"data_dir": data, "scripts_dir": scripts}
    assert run_pending_migrations(dry_run=True, **options) == [REPAIR, BACKFILL]
    assert [path.read_bytes() for path in files] == original_bytes
    assert not state_path.exists()
    assert not list(data.glob("*.bak-*"))

    valid_gap = False
    with pytest.raises(ValueError, match="Invalid Mellow ETH valuation"):
        run_pending_migrations(dry_run=False, **options)
    journal = load_state(state_path)
    assert journal[REPAIR]["success"] and not journal[BACKFILL]["success"]
    assert pq.read_table(data / RAW).num_rows == original_rows.num_rows
    assert files[2].read_bytes() == original_bytes[2]
    repaired_inputs = cleaning_snapshot(data / RAW, metadata_path, data / "settlements.duckdb")
    assert set(repaired_inputs["vaults"]) == {spec.as_string_id() for spec, *_ in REVIEWED}
    assert not original_snapshots["vaults"]

    valid_gap = True
    publish = price_backfill.publish_staged_price_backfill

    def interrupt_publication(context: MigrationContext, path: Path, candidate: Path) -> None:
        """Simulate a retry after the staged raw history reached its final path."""
        publish(context, path, candidate)
        raise RuntimeError("interrupted after publishing the gap")

    with monkeypatch.context() as patch:
        patch.setattr(price_backfill, "publish_staged_price_backfill", interrupt_publication)
        with pytest.raises(RuntimeError, match="interrupted after publishing the gap"):
            run_pending_migrations(dry_run=False, **options)
    assert not load_state(state_path)[BACKFILL]["success"]
    assert run_pending_migrations(dry_run=False, **options) == [BACKFILL]
    assert run_pending_migrations(dry_run=False, **options) == []

    expected_calls = [(spec.vault_address, LAST + 1, CURSOR + 1) for spec, *_ in REVIEWED]
    assert calls == expected_calls * 4
    journal = load_state(state_path)
    assert journal[BACKFILL]["success"]
    assert journal[REPAIR]["other_data"]["price_rows_changed"] == 1_565
    assert journal[BACKFILL]["other_data"]["price_backfill_published"]
    assert files[2].read_bytes() == original_bytes[2]
    table = pq.read_table(data / RAW)
    assert table.schema.equals(original_rows.schema, check_metadata=True)
    assert table.num_rows == original_rows.num_rows + 3
    assert table.filter(pa.compute.equal(table["chain"], OTHER.chain_id)).equals(original_rows.filter(pa.compute.equal(original_rows["chain"], OTHER.chain_id)))
    catalogue = VaultDatabase.read(metadata_path)
    for spec, _, row_count, missing_count, price, supply, nav in REVIEWED:
        row = catalogue.rows[spec]
        assert row["NAV"] == nav and row["Denomination"] == row["_denomination_token"]["symbol"] == "ETH"
        assert row["_denomination_token"]["decimals"] == 18

        rows = table.filter(pa.compute.and_(pa.compute.equal(table["address"], spec.vault_address), pa.compute.equal(table["chain"], 1))).to_pylist()
        historical = [row for row in rows if row["block_number"] <= LAST]
        assert len(historical) == row_count
        assert sum(row["share_price"] is None or math.isnan(row["share_price"]) for row in historical) == missing_count
        for observation in historical:
            assert observation["total_supply"] == pytest.approx(supply)
            assert observation["performance_fee"] == pytest.approx(0.25)
            if observation["share_price"] is None:
                assert observation["total_assets"] is None
            elif math.isnan(observation["share_price"]):
                assert math.isnan(observation["total_assets"])
            else:
                assert observation["share_price"] == pytest.approx(price)
                assert observation["total_assets"] == pytest.approx(price * supply)
        (gap,) = [row for row in rows if row["block_number"] == CURSOR]
        assert gap["share_price"] == pytest.approx(1.05)


@pytest.mark.parametrize(("damage", "reason"), [("mixed", "Mixed native ETH price units"), ("missing_block", "outside the reviewed interval")])
def test_mellow_unit_repair_rejects_invalid_history(mellow_pipeline: tuple[Path, Path], damage: str, reason: str) -> None:
    """Reject mixed units and missing block keys before writing either file."""
    data, scripts = mellow_pipeline
    raw = data / RAW
    original = pq.read_table(raw)
    rows = original.to_pylist()
    if damage == "mixed":
        rows[0]["share_price"] /= 10**18
        rows[0]["total_assets"] /= 10**18
    else:
        rows[1]["block_number"] = None
    pq.write_table(pa.Table.from_pylist(rows, schema=original.schema), raw)
    before = [path.read_bytes() for path in (raw, data / META, data / STATES)]

    with pytest.raises(ValueError, match=reason):
        run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts)
    assert [path.read_bytes() for path in (raw, data / META, data / STATES)] == before
    assert not list(data.glob("*.bak-*"))


def test_mellow_unit_repair_retries_after_both_writes(mellow_pipeline: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """A retry recognises corrected catalogue and price units without rewriting either file."""
    data, scripts = mellow_pipeline
    (scripts / BACKFILL).unlink()
    publish = price_backfill.publish_staged_price_backfill

    def interrupt_publication(context: MigrationContext, path: Path, candidate: Path) -> None:
        """Simulate the data files landing before their migration acknowledgement."""
        publish(context, path, candidate)
        raise RuntimeError("interrupted after repairing the units")

    options = {"data_dir": data, "scripts_dir": scripts, "dry_run": False}
    with monkeypatch.context() as patch:
        patch.setattr(price_backfill, "publish_staged_price_backfill", interrupt_publication)
        with pytest.raises(RuntimeError, match="interrupted after repairing the units"):
            run_pending_migrations(**options)

    original = [path.read_bytes() for path in (data / RAW, data / META)]
    assert run_pending_migrations(**options) == [REPAIR]
    assert [path.read_bytes() for path in (data / RAW, data / META)] == original
    journal = load_state(data / "migration.json")
    assert journal[REPAIR]["success"]
    assert journal[REPAIR]["other_data"]["price_rows_changed"] == 0
