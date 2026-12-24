"""Regression coverage for lock handling in the shared token cache."""

import json
import pickle  # noqa: S403
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from eth_defi import sqlite_cache
from eth_defi.sqlite_cache import PersistentKeyValueStore, SQLiteCacheBusy
from eth_defi.token import TokenDiskCache
from eth_defi.vault.rpc_scan_state import classify_rpc_scan_failure

pytestmark = pytest.mark.usefixtures("short_busy_wait")


@pytest.fixture()
def short_busy_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bound each test lock attempt while exercising the normal retry path."""
    monkeypatch.setattr(sqlite_cache, "_BUSY_TIMEOUT", 0.01)
    monkeypatch.setattr(sqlite_cache, "_BUSY_RETRY_DELAYS", (0.01, 0.02))


@pytest.mark.parametrize("begin", ["BEGIN IMMEDIATE", "BEGIN"], ids=["busy-write", "busy-commit"])
def test_failed_token_write_releases_cache_locks(tmp_path: Path, begin: str) -> None:
    """Release both an implicit failed write and a pending failed commit.

    A RESERVED lock prevents the upsert in the first case. A SHARED read
    transaction prevents the commit after a successful upsert in the second.
    The original bad write and the following lookup must leave no transaction
    behind before another connection tries to publish.
    """
    path = tmp_path / "tokens.sqlite"
    with closing(TokenDiskCache(path)) as cache, closing(sqlite3.connect(path, timeout=0.1)) as holder:
        cache["asset"] = {"symbol": "OLD", "decimals": 6}
        holder.execute(begin)
        holder.execute("SELECT value FROM kv").fetchall()

        with pytest.raises(SQLiteCacheBusy, match=r"write.*after 3 attempts") as raised:
            cache["asset"] = {"symbol": "NEW", "decimals": 18}

        assert classify_rpc_scan_failure(raised.value) == "transient"
        # Joblib may serialise errors between worker processes and the main
        # scanner. The category and original SQLite code still matter there.
        restored = pickle.loads(pickle.dumps(raised.value))  # noqa: S301
        assert classify_rpc_scan_failure(restored) == "transient"
        assert restored.sqlite_errorcode == sqlite3.SQLITE_BUSY
        assert not cache.conn.in_transaction
        assert cache["asset"]["symbol"] == "OLD"
        assert not cache.conn.in_transaction

        with closing(TokenDiskCache(path)) as neighbour:
            assert neighbour["asset"]["decimals"] == 6
        holder.rollback()
        with closing(TokenDiskCache(path)) as neighbour:
            neighbour["asset"] = {"symbol": "RECOVERED", "decimals": 6}
        assert cache["asset"]["symbol"] == "RECOVERED"


def test_owned_write_retries_after_busy_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Replay the upsert only after discarding its failed transaction."""
    path = tmp_path / "tokens.sqlite"
    with closing(TokenDiskCache(path)) as cache, closing(sqlite3.connect(path, timeout=0.1)) as holder:
        cache["asset"] = {"symbol": "OLD"}
        holder.execute("BEGIN")
        holder.execute("SELECT value FROM kv").fetchall()
        sleeps = []

        def release_holder(delay: float) -> None:
            """Check transaction ownership at the actual retry boundary."""
            assert not cache.conn.in_transaction
            assert json.loads(holder.execute("SELECT value FROM kv WHERE key = 'asset'").fetchone()[0])["symbol"] == "OLD"
            sleeps.append(delay)
            holder.rollback()

        monkeypatch.setattr(sqlite_cache.time, "sleep", release_holder)
        cache["asset"] = {"symbol": "NEW"}
        assert len(sleeps) == 1
        with closing(TokenDiskCache(path)) as fresh:
            assert fresh["asset"]["symbol"] == "NEW"


@pytest.mark.parametrize("connected", [False, True], ids=["connection-setup", "lookup"])
def test_locked_cache_read_recovers_after_release(tmp_path: Path, connected: bool) -> None:
    """Recover a cold or warm connection after exhausting its read retries."""
    path = tmp_path / "tokens.sqlite"
    with closing(TokenDiskCache(path)) as original:
        original["asset"] = {"symbol": "USDC"}
    with closing(sqlite3.connect(path, timeout=0.1)) as holder, closing(TokenDiskCache(path)) as cache:
        if connected:
            assert cache.get("asset")["symbol"] == "USDC"
        holder.execute("BEGIN EXCLUSIVE")
        with pytest.raises(SQLiteCacheBusy, match="lookup" if connected else "connection setup"):
            cache.get("asset")
        holder.rollback()
        assert cache.get("asset")["symbol"] == "USDC"

        assert cache.get("missing", 42) == 42


def test_cache_io_error_does_not_schedule_chain_retry(tmp_path: Path) -> None:
    """A missing directory stays distinct from cache lock contention."""
    with closing(PersistentKeyValueStore(tmp_path / "absent" / "cache.sqlite")) as missing:
        with pytest.raises(sqlite3.OperationalError) as raised:
            missing.get("asset")
        assert classify_rpc_scan_failure(raised.value) == "internal"


@pytest.mark.parametrize("release", [True, False], ids=["retry-commit", "discard-batch"])
def test_explicit_cache_batch_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release: bool) -> None:
    """Commit a staged batch without replaying statements, or discard it in full."""
    path = tmp_path / "cache.sqlite"
    with closing(PersistentKeyValueStore(path, autocommit=False)) as cache, closing(sqlite3.connect(path, timeout=0.1)) as holder:
        cache["existing"] = "old"
        cache.commit()
        holder.execute("BEGIN")
        holder.execute("SELECT value FROM kv").fetchall()
        cache["existing"] = "new"
        cache["additional"] = "value"
        assert holder.execute("SELECT count(*) FROM kv").fetchone() == (1,)

        if release:

            def release_reader(_delay: float) -> None:
                """Let the commit continue while the original batch is open."""
                assert cache.conn.in_transaction
                holder.rollback()

            monkeypatch.setattr(sqlite_cache.time, "sleep", release_reader)
            cache.commit()
            expected = {"existing": "new", "additional": "value"}
        else:
            with pytest.raises(SQLiteCacheBusy, match="batch discarded"):
                cache.commit()
            assert not cache.conn.in_transaction
            holder.rollback()
            expected = {"existing": "old"}
        assert dict(holder.execute("SELECT key, value FROM kv")) == expected


def test_closed_cache_iterator_releases_reader_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Retry cursor setup and release its lock when the consumer stops."""
    path = tmp_path / "cache.sqlite"
    with closing(PersistentKeyValueStore(path)) as cache, closing(PersistentKeyValueStore(path)) as neighbour:
        cache["first"] = "one"
        cache["second"] = "two"
        cache.conn.row_factory = sqlite3.Row
        neighbour.conn.execute("BEGIN EXCLUSIVE")

        def release_writer(_delay: float) -> None:
            """Release the first lock so the initial SELECT can retry."""
            neighbour.conn.rollback()

        monkeypatch.setattr(sqlite_cache.time, "sleep", release_writer)
        with closing(cache.iteritems()) as rows:
            key, value = next(rows)
            assert cache[key] == value
        neighbour["third"] = "three"
        assert cache["third"] == "three"
        assert set(cache.items()) == {("first", "one"), ("second", "two"), ("third", "three")}
