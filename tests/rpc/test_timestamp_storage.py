"""Exercise timestamp layout, exclusive replacement and interrupted publication."""

import os
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from eth_defi.event_reader.timestamp_cache import BlockTimestampDatabase
from eth_defi.event_reader.timestamp_lock import timestamp_access_lock
from eth_defi.event_reader.timestamp_storage import build_timestamp_candidate, file_digest, validate_timestamp_files


def create_cache(path: Path, rows: int = 100_000) -> None:
    """Create an unordered file with compactable integer sequences.

    Multiplication by 7919, coprime to the row counts used here, permutes the
    range without losing rows.

    :param path: New test database.
    :param rows: Number of unique blocks.
    :return: ``None`` after closing the database.
    """
    con = duckdb.connect(str(path))
    try:
        con.execute("CREATE TABLE block_timestamps(block_number UBIGINT,timestamp UINTEGER)")
        con.execute(f"INSERT INTO block_timestamps SELECT (i*7919)%{rows},1700000000+((i*7919)%{rows})//2 FROM range({rows}) r(i)")
    finally:
        con.close()


def test_sorted_candidate_preserves_every_row(tmp_path: Path) -> None:
    """Check exact equality, reopen and a real reduction in a file-backed cache."""
    source, target = tmp_path / "source.duckdb", tmp_path / "target.duckdb"
    create_cache(source)
    before = file_digest(source)
    result = build_timestamp_candidate(source, target, tmp_path)
    assert result["rows"] == 100_000
    assert result["bytes"] < source.stat().st_size
    assert file_digest(source) == before
    assert validate_timestamp_files(source, target, tmp_path) == 100_000


def test_legacy_primary_key_candidate_preserves_every_row(tmp_path: Path) -> None:
    """Accept the legacy constraint while preserving its complete file contents."""
    source, target = tmp_path / "source.duckdb", tmp_path / "target.duckdb"
    create_cache(source)
    con = duckdb.connect(str(source))
    try:
        con.execute("ALTER TABLE block_timestamps ADD PRIMARY KEY (block_number)")
    finally:
        con.close()
    before = file_digest(source)
    result = build_timestamp_candidate(source, target, tmp_path)
    assert result["rows"] == 100_000
    assert result["constraints"] == []
    assert file_digest(source) == before


@pytest.mark.parametrize("anomaly", ["duplicate", "null", "extra", "index", "view"])
def test_invalid_cache_is_rejected(tmp_path: Path, anomaly: str) -> None:
    """Reject ambiguous contents rather than discarding or deduplicating rows."""
    source = tmp_path / "source.duckdb"
    create_cache(source)
    con = duckdb.connect(str(source))
    try:
        con.execute(
            {
                "duplicate": "INSERT INTO block_timestamps VALUES (0,1700000001)",
                "null": "INSERT INTO block_timestamps VALUES (NULL,NULL)",
                "extra": "CREATE TABLE unrelated (value INT)",
                "index": "CREATE INDEX custom_timestamp_index ON block_timestamps(timestamp)",
                "view": "CREATE VIEW timestamp_view AS SELECT * FROM block_timestamps",
            }[anomaly]
        )
    finally:
        con.close()
    before = file_digest(source)
    with pytest.raises(ValueError):
        build_timestamp_candidate(source, tmp_path / "target.duckdb", tmp_path)
    assert before == file_digest(source)


def test_access_lock_excludes_open_cache(tmp_path: Path) -> None:
    """Keep the stable directory locked until the cache connection is closed."""
    database = BlockTimestampDatabase(1, tmp_path / "1-timestamps.duckdb")
    try:
        with pytest.raises(BlockingIOError):
            with timestamp_access_lock(tmp_path, exclusive=True):
                pytest.fail("Exclusive lock acquired while cache is open")
    finally:
        database.close()
    with timestamp_access_lock(tmp_path, exclusive=True):
        with pytest.raises(BlockingIOError):
            BlockTimestampDatabase(1, tmp_path / "1-timestamps.duckdb")


def test_unsigned_ranges_and_ordered_updates(tmp_path: Path) -> None:
    """Preserve inclusive ranges, corrections and values above signed int64."""
    database = BlockTimestampDatabase(1, tmp_path / "1-timestamps.duckdb")
    try:
        maximum = 2**64 - 1
        database.import_chain_data(1, pd.Series([1700000001, 1700000000, 1700000002], index=pd.Index([maximum, 0, maximum - 1], dtype="uint64")))
        database.import_chain_data(1, pd.Series([1800000000], index=pd.Index([maximum], dtype="uint64")))
        assert database.query(-10, 0).index.tolist() == [0]
        assert database.query(-10, -1).empty
        assert database.query(maximum + 1, maximum + 2).empty
        assert database.query(maximum - 1, maximum + 1).index.tolist() == [maximum - 1, maximum]
        assert database.query(maximum, maximum).iloc[0] == pd.Timestamp(1800000000, unit="s")
        assert database.get_missing_block_numbers([maximum, maximum - 2]) == [maximum - 2]
    finally:
        database.close()


def test_large_timestamp_ingestion(tmp_path: Path) -> None:
    """Opt into production-scale file-backed ingestion without live credentials."""
    if not os.environ.get("RUN_LARGE_TIMESTAMP_TEST"):
        pytest.skip("Set RUN_LARGE_TIMESTAMP_TEST=1 for the manual 90-million-row check")
    source = tmp_path / "source.duckdb"
    create_cache(source, 90_000_000)
    target = tmp_path / "target.duckdb"
    build_timestamp_candidate(source, target, tmp_path)
    database = BlockTimestampDatabase(1, target)
    try:
        incoming = pd.Series([1800000000, 1800000001, 1800000002], index=[0, 89_999_999, 90_000_000])
        database.import_chain_data(1, incoming)
        database.import_chain_data(1, incoming)
        assert database.get_count() == 90_000_001
        assert database.query(90_000_000, 90_000_000).iloc[0] == pd.Timestamp(1800000002, unit="s")
    finally:
        database.close()


def test_empty_cache_and_negative_ingestion(tmp_path: Path) -> None:
    """Keep empty caches readable and reject negative blocks before conversion."""
    source = tmp_path / "source.duckdb"
    database = BlockTimestampDatabase(1, source)
    try:
        assert database.query(0, 1).empty
        with pytest.raises(ValueError, match="uint64"):
            database.import_chain_data(1, pd.Series([1700000000], index=[-1]))
    finally:
        database.close()
    assert build_timestamp_candidate(source, tmp_path / "target.duckdb", tmp_path)["rows"] == 0
