"""Exercise the packaged repair and publication gate with recorded native rows."""

import datetime
import pickle
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from web3 import Web3

from eth_defi.erc_4626.core import ERC4262VaultDetection
from eth_defi.token import NATIVE_ASSET_ADDRESS
from eth_defi.vault import publication_state
from eth_defi.vault.base import VaultHistoricalRead, VaultSpec
from eth_defi.vault.incremental_cleaning import cleaning_inputs, cleaning_snapshot
from eth_defi.vault.monad_native import MONAD_NATIVE_REPAIR_VAULTS, MONAD_UNVERIFIED_NATIVE_VAULT, monad_native_price_holds
from eth_defi.vault.rpc_scan_state import save_reader_publication_journal
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext, discover_migrations, run_pending_migrations
from eth_defi.vault_protocols.repairs import price_backfill
from eth_defi.vault_protocols.repairs.price_backfill import PriceBackfillOutcome, PriceBackfillTarget

REPAIR = "145-monad-native-price-units.py"
BACKFILL = "146-monad-native-price-backfill.py"
RAW = "vault-prices-1h.parquet"
META = "vault-metadata-db.pickle"
STATES = "vault-reader-state-1h.pickle"
STAMP = datetime.datetime(2026, 12, 24)
OTHER = VaultSpec(143, "0x" + "9" * 40)


@pytest.fixture()
def monad_data(tmp_path: Path) -> tuple[Path, Path, list[dict]]:
    """Stage old and corrected MON rows and several out-of-scope histories."""
    data = tmp_path / "data"
    scripts = tmp_path / "scripts"
    data.mkdir()
    scripts.mkdir()
    for spec in discover_migrations():
        if spec.name in (REPAIR, BACKFILL):
            (scripts / spec.name).write_bytes(spec.source)
    metadata = {}
    states = {}
    rows = []
    apr, shmon = MONAD_NATIVE_REPAIR_VAULTS
    same_address_other_chain = VaultSpec(1, apr.vault_address)
    for spec, block, price, nav, max_deposit in (
        (apr, 132_791_208, 1.1e18, 11e24, 30e18),
        (apr, 133_150_000, 1.12, 11e6, None),
        (shmon, 133_025_208, 1.67e18, 370e24, 0.0),
        (MONAD_UNVERIFIED_NATIVE_VAULT, 132_791_208, 1.71e36, 2e18, None),
        (OTHER, 133_250_000, 1.2, 1e4, None),
        (same_address_other_chain, 132_791_208, 2.0, 20e6, None),
    ):
        marker = Web3.to_checksum_address(NATIVE_ASSET_ADDRESS)
        if spec not in metadata:
            detection = ERC4262VaultDetection(chain=spec.chain_id, address=spec.vault_address, features=set(), first_seen_at_block=1, first_seen_at=STAMP, updated_at=STAMP, deposit_count=100, redeem_count=0)
            metadata[spec] = {"_detection_data": detection, "Name": spec.as_string_id(), "Protocol": "ERC-4626", "NAV": Decimal(str(nav)), "Denomination": None, "_denomination_token": {"address": marker, "chain": spec.chain_id, "symbol": None, "decimals": 0}}
            states[spec] = {"last_block": 133_070_208 if spec in MONAD_NATIVE_REPAIR_VAULTS else block, "last_call_at": STAMP, "denomination_token_address": marker, "share_token_address": spec.vault_address, "last_share_price": Decimal(str(price)), "max_tvl": Decimal(str(nav)), "last_tvl": Decimal(str(nav)), "peaked_at": STAMP}
        address = Web3.to_checksum_address(spec.vault_address) if spec == apr else spec.vault_address
        rows.append(dict(chain=spec.chain_id, address=address, block_number=block, timestamp=STAMP, share_price=price, total_assets=nav, max_deposit=max_deposit, total_supply=1e6, max_redeem=29.0))
    VaultDatabase(rows=metadata).write(data / META)
    (data / STATES).write_bytes(pickle.dumps(states))
    table = pa.Table.from_pylist(rows, schema=VaultHistoricalRead.to_pyarrow_schema()).replace_schema_metadata({b"vault.native_revisions": b'{"9992":[42]}'})
    pq.write_table(table, data / RAW)
    return data, scripts, pq.read_table(data / RAW).to_pylist()


def test_monad_repair_protects_pending_scanner_progress(monad_data: tuple[Path, Path, list[dict]]) -> None:
    """Preview without writes and block apply when scanner progress is pending."""
    data, scripts, _ = monad_data
    (scripts / BACKFILL).unlink()
    files = (data / RAW, data / STATES, data / META)
    original = [path.read_bytes() for path in files]
    assert run_pending_migrations(dry_run=True, data_dir=data, scripts_dir=scripts) == [REPAIR]
    assert [path.read_bytes() for path in files] == original
    assert not (data / "migration.json").exists()

    price = data / RAW
    journal = (data / STATES).with_suffix(".publication.pickle")
    save_reader_publication_journal(journal, price, price, {OTHER: {"last_block": 133_250_001}})
    before = price.stat()
    with pytest.raises(ValueError, match="Recover pending committed reader progress"):
        run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts)
    assert price.stat().st_ino == before.st_ino
    assert journal.exists()


@pytest.mark.parametrize("interrupted_file", [META, RAW, STATES])
def test_monad_repair_recovers_before_releasing_prices(monad_data: tuple[Path, Path, list[dict]], interrupted_file: str) -> None:
    """Recover a crash after each replacement without rescaling twice."""
    data, scripts, original_rows = monad_data
    (scripts / BACKFILL).unlink()
    original_states = pickle.loads((data / STATES).read_bytes())

    if interrupted_file == META:
        original_write = VaultDatabase.write

        def fail_metadata(database: VaultDatabase, path: Path) -> None:
            """Interrupt after the catalogue rename completes."""
            original_write(database, path)
            raise RuntimeError("interrupted metadata")

        fault = patch.object(VaultDatabase, "write", fail_metadata)
    else:
        original_publish = publication_state.publish_verified_parquet

        def fail_publication(staged: Path, destination: Path) -> None:
            """Interrupt after the target rename and before its journal update."""
            original_publish(staged, destination)
            if destination == data / interrupted_file:
                raise RuntimeError("interrupted price or reader publication")

        fault = patch.object(publication_state, "publish_verified_parquet", fail_publication)

    with fault, pytest.raises(RuntimeError, match="interrupted"):
        run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts)
    assert run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts) == [REPAIR]
    rows = pq.read_table(data / RAW).to_pylist()
    assert [row["share_price"] for row in rows[:3]] == pytest.approx([1.1, 1.12, 1.67])
    assert [row["total_assets"] for row in rows[:3]] == pytest.approx([11e6, 11e6, 370e6])
    assert [row["max_deposit"] for row in rows[:3]] == [30.0, None, 0.0]
    repaired = {"share_price", "total_assets", "max_deposit"}
    assert [{k: v for k, v in row.items() if k not in repaired} for row in rows[:3]] == [{k: v for k, v in row.items() if k not in repaired} for row in original_rows[:3]]
    assert rows[3:] == original_rows[3:]
    assert pq.read_schema(data / RAW).metadata[b"vault.native_revisions"] == b'{"9992":[42]}'
    states = pickle.loads((data / STATES).read_bytes())
    catalogue = VaultDatabase.read(data / META)
    for spec, expected_nav in zip(MONAD_NATIVE_REPAIR_VAULTS, (Decimal(11_000_000), Decimal(370_000_000)), strict=True):
        assert states[spec]["last_block"] == original_states[spec]["last_block"]
        assert states[spec]["last_call_at"] == original_states[spec]["last_call_at"]
        assert states[spec]["last_tvl"] is None and states[spec]["max_tvl"] == 0 and states[spec]["peaked_at"] is None
        row = catalogue.rows[spec]
        assert row["Denomination"] == "MON"
        assert row["_denomination_token"]["decimals"] == 18
        assert row["NAV"] == expected_nav
    assert states[MONAD_UNVERIFIED_NATIVE_VAULT] == original_states[MONAD_UNVERIFIED_NATIVE_VAULT]
    assert monad_native_price_holds(data) == frozenset((*MONAD_NATIVE_REPAIR_VAULTS, MONAD_UNVERIFIED_NATIVE_VAULT))
    assert run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts) == []


def test_monad_release_requires_a_valid_staged_gap(monad_data: tuple[Path, Path, list[dict]], monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep bad backfills held and unhide valid histories only after apply."""
    data, scripts, _ = monad_data
    status = "wrong_units"
    observed = []
    initial_end = 133_250_001

    def fake_backfill(context: MigrationContext, targets: list[PriceBackfillTarget], *, validate_staged: Callable[[Path, list[PriceBackfillOutcome]], None]) -> list[PriceBackfillOutcome]:
        """Supply bounded results through the release migration's validation."""
        observed.append([(t.vault_address, t.start_block, t.end_block) for t in targets])
        staged = data / "test-candidate.parquet"
        observed_targets = targets[:1] if status == "unavailable" else targets
        rows = [dict(chain=143, address=t.vault_address, block_number=t.end_block - 1, share_price=1.12e18 if status == "wrong_units" else 1.12, total_assets=11e6, total_supply=1e6) for t in observed_targets]
        pq.write_table(pa.Table.from_pylist(rows), staged)
        outcomes = []
        for target in targets:
            written = int(target in observed_targets)
            outcomes.append(
                PriceBackfillOutcome(
                    vault=target.as_spec().as_string_id(),
                    status="written" if written else "monad_state_unavailable",
                    planned_start_block=target.start_block,
                    planned_end_block=target.end_block,
                    scanned_start_block=target.start_block + 20 if written else None,
                    rows_deleted=0,
                    rows_written=written,
                    price_rows_written=written,
                    preserved_later_rows=0,
                    first_written_at=STAMP.isoformat() if written else None,
                    last_written_at=STAMP.isoformat() if written else None,
                )
            )
        validate_staged(staged, outcomes)
        return outcomes

    monkeypatch.setattr(price_backfill, "run_price_backfill", fake_backfill)
    with pytest.raises(ValueError, match="Unusable native price"):
        run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts)
    status = "unavailable"
    with pytest.raises(ValueError, match="monad_state_unavailable"):
        run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts)
    assert observed[0] == observed[1]
    assert len(monad_native_price_holds(data)) == 3
    assert {end for _, _, end in observed[0]} == {initial_end}

    state_path = data / STATES
    states = pickle.loads(state_path.read_bytes())
    states[OTHER]["last_block"] -= 1
    state_path.write_bytes(pickle.dumps(states))
    with pytest.raises(ValueError, match="predates the previous backfill attempt"):
        run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts)
    assert len(observed) == 2

    # A new healthy scan after provider trouble gives the migration a fresh
    # upper bound. It still fills from the original start, with eviction clipping.
    states[OTHER]["last_block"] = initial_end + 99
    resumed_state = pickle.dumps(states)
    state_path.write_bytes(resumed_state)
    status = "written"
    assert run_pending_migrations(dry_run=True, data_dir=data, scripts_dir=scripts) == [BACKFILL]
    assert len(monad_native_price_holds(data)) == 3

    # Use a publishable catalogue projection to isolate the cleaning hold
    # from MON's family classification. The migration still reads real MON
    # metadata from the canonical catalogue and writes the actual receipt.
    raw, metadata, settlements = data / RAW, data / "publishable.pickle", data / "settlements.duckdb"
    catalogue = VaultDatabase.read(data / META)
    for row in catalogue.rows.values():
        row["Denomination"] = "USDC"
    catalogue.write(metadata)
    inputs_before = cleaning_inputs(raw, metadata, settlements)
    hidden = cleaning_snapshot(raw, metadata, settlements)
    repaired_ids = {spec.as_string_id() for spec in MONAD_NATIVE_REPAIR_VAULTS}
    held_id = MONAD_UNVERIFIED_NATIVE_VAULT.as_string_id()
    assert not (set(hidden["vaults"]) & (repaired_ids | {held_id}))
    assert OTHER.as_string_id() in hidden["vaults"]

    assert run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts) == [BACKFILL]
    assert observed[2] == observed[3]
    assert {start for attempt in observed for _, start, _ in attempt} == {133_070_209}
    assert {end for _, _, end in observed[3]} == {initial_end + 100}
    assert state_path.read_bytes() == resumed_state
    assert monad_native_price_holds(data) == {MONAD_UNVERIFIED_NATIVE_VAULT}
    assert cleaning_inputs(raw, metadata, settlements) != inputs_before
    visible = cleaning_snapshot(raw, metadata, settlements)
    assert set(visible["vaults"]) == set(hidden["vaults"]) | repaired_ids
