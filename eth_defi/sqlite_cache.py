"""A simple key-value persistent disk cache based on SQLite.

See :py:class:`PersistentKeyValueStore`
"""

import logging
import os
import random
import sqlite3
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import closing
from pathlib import Path
from threading import get_ident
from typing import Any, TypeVar

logger = logging.getLogger(__name__)
T = TypeVar("T")

#: Timeout in seconds for each SQLite lock wait. Each retry of an automatic
#: write can wait separately for the statement and its commit.
_BUSY_TIMEOUT = 2.0
_BUSY_RETRY_DELAYS = (0.05, 0.15)


class SQLiteCacheBusy(sqlite3.OperationalError):
    """Report a cache operation whose SQLite busy wait was exhausted.

    Preserve the original SQLite error as the cause. The message and error
    attributes can also pass through a worker process to the scanner.
    """


class PersistentKeyValueStore(dict):
    """A simple key-value cache for sqlite3, honouring Python dictionary interface.

    Designed to cache
    - JSON blobs from integrated API services like TokenSniffer
    - Token metadata with :py:func:`~eth_defi.token.fetch_erc20_details`

    Based on https://stackoverflow.com/questions/47237807/use-sqlite-as-a-keyvalue-store

    - Disk cache can grow over time (supports append)
    - Cache keys must be strings
    - Cache values must be string-encodeable via :py:meth:`encode_value` and :py:meth:`decode_value` hooks
    - Can be used across threads
    """

    def __init__(self, filename: Path, autocommit: bool = True) -> None:
        """Configure a disk cache with lazy per-thread connections.

        :param filename: Local SQLite database file.
        :param autocommit: Commit a cache assignment immediately. When false,
            the caller owns the batch until :meth:`commit` or :meth:`close`.
        """
        super().__init__()
        self.autocommit = autocommit
        assert isinstance(filename, Path)
        self.filename = filename
        self.thread_connection_map: dict[int, sqlite3.Connection] = {}

    def _retry_busy(self, operation: str, action: Callable[[], T], *, retry: bool = True) -> T:
        """Retry an isolated operation after a competing connection releases its lock.

        :param operation: Description for logs and the exhaustion error.
        :param action: Operation that can be retried from its initial state.
        :param retry: Allow local retries. Caller-owned transactions opt out
            when replaying a statement could depend on an obsolete read.
        :return: Result of the successful attempt.
        :raises SQLiteCacheBusy: A busy operation failed within the wait budget.
        """
        delays = iter(_BUSY_RETRY_DELAYS if retry else ())
        started = time.monotonic()
        attempt = 0
        while True:
            attempt += 1
            try:
                return action()
            except sqlite3.OperationalError as error:
                # The low byte identifies the primary error, including for
                # extended BUSY codes. LOCKED has a different primary code.
                code = getattr(error, "sqlite_errorcode", 0) or 0
                if (code & 0xFF) != sqlite3.SQLITE_BUSY:
                    raise
                delay = next(delays, None)
                if delay is None:
                    message = f"SQLite cache busy during {operation} on {self.filename} after {attempt} attempts in {time.monotonic() - started:.2f}s (pid {os.getpid()}, thread {get_ident()})"
                    exhausted = SQLiteCacheBusy(message)
                    exhausted.sqlite_errorcode = code
                    exhausted.sqlite_errorname = getattr(error, "sqlite_errorname", "SQLITE_BUSY")
                    raise exhausted from error
                logger.warning("SQLite cache busy during %s on %s, retrying (attempt %d)", operation, self.filename, attempt)
                # Workers in the same scan may time out together. Vary their
                # delay so they do not all request the next writer lock at once.
                time.sleep(delay * random.uniform(0.5, 1.5))  # noqa: S311

    def _open_connection(self) -> sqlite3.Connection:
        """Open an initialised connection or close it on setup failure.

        :return: Connection owned by the current thread.
        """
        # Explicitly retain Python's implicit-BEGIN transaction mode. The
        # cache's autocommit flag controls when assignments call commit().
        # Python 3.11 provides only legacy transaction control.
        options = {"autocommit": sqlite3.LEGACY_TRANSACTION_CONTROL} if hasattr(sqlite3, "LEGACY_TRANSACTION_CONTROL") else {}
        connection = sqlite3.connect(self.filename, timeout=_BUSY_TIMEOUT, **options)
        try:
            # Even a schema lookup needs a read lock. Keep it inside the
            # connection retry and avoid DDL when the cache already exists.
            with closing(connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'kv'")) as cursor:
                table_exists = cursor.fetchone() is not None
            if not table_exists:
                # Another process can create the table after the lookup.
                connection.execute("CREATE TABLE IF NOT EXISTS kv (key text unique, value text)").close()
        except BaseException:
            connection.close()
            raise
        return connection

    @property
    def conn(self) -> sqlite3.Connection:
        """Return the initialised connection owned by this thread."""
        thread_id = get_ident()
        if thread_id not in self.thread_connection_map:
            connection = self._retry_busy("connection setup", self._open_connection)
            self.thread_connection_map[thread_id] = connection
        return self.thread_connection_map[thread_id]

    def encode_value(self, value: Any) -> str:
        """Hook to convert Python objects to cache format"""
        return value

    def decode_value(self, value: str) -> Any:
        """Hook to convert SQLite values to Python objects"""
        return value

    def _rollback(self, connection: sqlite3.Connection) -> None:
        """Release any transaction started by a failed cache write.

        :param connection: Current thread's connection. Remove it from the
            cache if rollback itself fails so it cannot retain or reuse locks.
        """
        try:
            connection.rollback()
        except sqlite3.Error as error:
            logger.exception("Cannot roll back SQLite cache transaction on %s, discarding connection", self.filename)
            self.thread_connection_map.pop(get_ident(), None)
            connection.close()
            # A failed rollback is a connection failure. Retrying the write
            # would execute against the discarded connection.
            raise RuntimeError(f"Cannot roll back SQLite cache transaction on {self.filename}") from error

    def close(self) -> None:
        """Flush pending writes and close the current thread's connection.

        Close even if the final commit fails. An unused cache requires no
        connection or schema access.
        """
        thread_id = get_ident()
        if thread_id not in self.thread_connection_map:
            return
        try:
            self.commit()
        finally:
            connection = self.thread_connection_map.pop(thread_id, None)
            if connection is not None:
                connection.close()

    def commit(self) -> None:
        """Flush pending writes, retrying commit without replaying the batch.

        A busy commit leaves SQLite's transaction open. If the commit cannot
        succeed within the wait budget, roll back and report that the batch
        was discarded. Callers must replay the batch from the start. Close
        any write cursor opened directly on :attr:`conn` before committing.
        """
        connection = self.conn
        try:
            self._retry_busy("commit (pending batch discarded on failure)", connection.commit)
        except BaseException:
            self._rollback(connection)
            raise

    def _iter_rows(self, sql: str) -> Generator[tuple, None, None]:
        """Open a streaming query with retries before any rows are yielded.

        :param sql: Cache query executed on the current thread's connection.
        :return: Raw SQLite rows. Closing the iterator releases its cursor.
        """
        connection = self.conn
        with closing(connection.cursor()) as cursor:
            self._retry_busy("iterator setup", lambda: cursor.execute(sql), retry=not connection.in_transaction)
            # Once the caller can see results, restarting the query could
            # yield duplicate keys or different values from a later snapshot.
            yield from cursor

    def iterkeys(self) -> Iterator[str]:
        """Stream keys and close the SQLite cursor when iteration ends."""
        with closing(self._iter_rows("SELECT key FROM kv")) as rows:
            for row in rows:
                yield row[0]

    def itervalues(self) -> Iterator[str]:
        """Stream encoded values and close the cursor when iteration ends."""
        with closing(self._iter_rows("SELECT value FROM kv")) as rows:
            for row in rows:
                yield row[0]

    def iteritems(self) -> Iterator[tuple[str, str]]:
        """Stream keys and encoded values, keeping the cursor open while consumed."""
        with closing(self._iter_rows("SELECT key, value FROM kv")) as rows:
            for row in rows:
                yield row[0], row[1]

    def keys(self) -> list[str]:
        return list(self.iterkeys())

    def values(self) -> list[str]:
        return list(self.itervalues())

    def items(self) -> list[tuple[str, str]]:
        return list(self.iteritems())

    def _fetch_row(self, sql: str, params: tuple = ()) -> tuple | None:
        """Read a single row and release the cursor before decoding the result.

        :param sql: Parameterised cache lookup.
        :param params: Values bound to the SQL placeholders.
        :return: Raw SQLite row or None if absent.
        """
        connection = self.conn

        def fetch() -> tuple | None:
            with closing(connection.execute(sql, params)) as cursor:
                return cursor.fetchone()

        return self._retry_busy("lookup", fetch, retry=not connection.in_transaction)

    def __contains__(self, key: str) -> bool:
        return self._fetch_row("SELECT 1 FROM kv WHERE key = ?", (key,)) is not None

    def __getitem__(self, key: str) -> Any:
        assert type(key) is str, f"Only string keys allowed, got {key}"
        item = self._fetch_row("SELECT value FROM kv WHERE key = ?", (key,))
        if item is None:
            raise KeyError(key)
        return self.decode_value(item[0])

    def _write(self, sql: str, params: tuple, *, commit: bool) -> None:
        """Run a cache mutation, rolling back a failed owned transaction.

        :param sql: Parameterised cache mutation.
        :param params: Values bound to the SQL placeholders.
        :param commit: Commit this write and any previously staged changes.
        """
        connection = self.conn
        owns_transaction = not connection.in_transaction

        def write() -> None:
            try:
                connection.execute(sql, params).close()
                if commit and owns_transaction:
                    connection.commit()
            except BaseException:
                if owns_transaction:
                    # SQLite can leave an implicit BEGIN open after a failed
                    # statement, and a failed commit can block fresh readers.
                    # Release either lock before retrying or propagating.
                    self._rollback(connection)
                raise

        self._retry_busy("write", write, retry=owns_transaction)
        if commit and not owns_transaction:
            # Earlier staged operations form a batch. Retry only its commit,
            # since replaying the last statement alone cannot rebuild it.
            self.commit()

    def __setitem__(self, key: str, value: Any) -> None:
        assert type(key) is str, f"Only string keys allowed, got {key}"
        value = self.encode_value(value)
        assert type(value) is str, f"Only string values allowed, got {value}"
        self._write("REPLACE INTO kv (key, value) VALUES (?,?)", (key, value), commit=self.autocommit)

    def __delitem__(self, key: str) -> None:
        if key not in self:
            raise KeyError(key)
        self._write("DELETE FROM kv WHERE key = ?", (key,), commit=False)

    def __iter__(self) -> Iterator[str]:
        return self.iterkeys()

    def __len__(self) -> int:
        row = self._fetch_row("SELECT COUNT(*) FROM kv")
        return row[0] if row is not None else 0

    def get(self, key: str, default: Any = None) -> Any:
        """Return a decoded value or a default using one SQLite lookup.

        :param key: Cache key.
        :param default: Value to return when the key is absent.
        :return: Decoded stored value or the supplied default.
        """
        assert type(key) is str, f"Only string keys allowed, got {key}"
        item = self._fetch_row("SELECT value FROM kv WHERE key = ?", (key,))
        return self.decode_value(item[0]) if item is not None else default

    def purge(self) -> None:
        """Delete all keys and save."""
        self._write("DELETE FROM kv", (), commit=True)

    def get_file_size(self) -> int:
        return self.filename.stat().st_size
