"""JSON-RPC request accounting and DuckDB persistence.

A caller creates one :class:`RPCRequestStats` for a phase, passes it to Web3
providers, and persists the aggregate with :class:`RPCUsageDatabase`.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

from requests import HTTPError
from tabulate import tabulate

from eth_defi.rpc_url import redact_rpc_urls

try:
    import duckdb
except ImportError:
    duckdb = None

#: Default shared DuckDB path for JSON-RPC request accounting.
DEFAULT_RPC_TRACKING_DATABASE = Path.home() / ".tradingstrategy" / "rpc-tracking.duckdb"

#: Environment variable overriding :data:`DEFAULT_RPC_TRACKING_DATABASE`.
RPC_TRACKING_DATABASE_PATH_ENV = "RPC_TRACKING_DATABASE_PATH"

#: Marker value used to preserve a completed zero-call scan iteration.
ZERO_CALL_MARKER = "none"

#: Only the four-byte method identifier is retained from a contract call.
_CALL_SELECTOR = re.compile(r"0x[0-9a-fA-F]{8}")


def resolve_rpc_tracking_database_path() -> Path:
    """Resolve the shared JSON-RPC tracking DuckDB path.

    The resolver follows the same convention as other repository DuckDB
    modules: a module-level default below ``~/.tradingstrategy`` and an
    environment-variable override with user-home expansion.

    :return:
        Expanded path from ``RPC_TRACKING_DATABASE_PATH`` or the default path.
    """

    path = os.environ.get(RPC_TRACKING_DATABASE_PATH_ENV)
    return Path(path).expanduser() if path else DEFAULT_RPC_TRACKING_DATABASE


def normalise_rpc_error(error: BaseException | dict[str, Any]) -> tuple[str, str]:
    """Convert heterogeneous provider failures to stable aggregation values.

    JSON-RPC response dictionaries use their numeric error code. HTTP failures
    use ``http_<status>``. Other Python failures use the concrete exception
    class name. The provider's original error message is retained.

    :param error:
        A JSON-RPC error dictionary or an exception raised by the provider.

    :return:
        ``(error_code, error_message)`` suitable for
        :meth:`RPCRequestStats.record_error`.
    """

    payload: dict[str, Any] | None = error if isinstance(error, dict) else None
    if payload is None and isinstance(error, BaseException) and error.args and isinstance(error.args[0], dict):
        payload = error.args[0]

    if payload is not None:
        code = str(payload.get("code", "unknown"))
        message = str(payload.get("message", payload))
        return code, redact_rpc_urls(message)

    if isinstance(error, HTTPError) and error.response is not None:
        code = f"http_{error.response.status_code}"
    elif isinstance(error, BaseException):
        code = error.__class__.__name__
    else:
        code = "unknown"

    return code, redact_rpc_urls(str(error))


@dataclass(slots=True)
class RPCRequestStats:
    """Thread-safe, pickle-safe physical JSON-RPC request counters.

    ``calls`` is keyed by ``(rpc_provider_domain, api_call)`` and ``errors`` by
    ``(rpc_provider_domain, error_code, error_message)``. ``operation_calls``
    uses ``(operation, rpc_provider_domain, api_call)`` to attribute those same
    physical attempts to scanner work without increasing the total. Tuple
    positions match the persistence writer's unpacking order. The lock is
    excluded from pickle state and recreated in subprocesses.
    """

    #: Key: ``(rpc_provider_domain, api_call)``; value: physical attempt count.
    #: The domain is the provider hostname with an optional non-default port;
    #: api_call is the JSON-RPC method name, e.g. ``eth_call``.
    calls: Counter[tuple[str, str]] = field(default_factory=Counter)

    #: Key: ``(rpc_provider_domain, error_code, error_message)``; value: failure count.
    #: Codes are normalised by :func:`normalise_rpc_error`; messages retain the
    #: provider's original text so distinct failures remain distinguishable.
    errors: Counter[tuple[str, str, str]] = field(default_factory=Counter)

    #: Key: ``(operation, rpc_provider_domain, api_call)``; value: physical attempt count.
    #: Operation is the scanner work label at request time. These rows describe
    #: the same requests as ``calls`` and must never be added to its totals.
    operation_calls: Counter[tuple[str, str, str]] = field(default_factory=Counter)

    #: Label applied to new physical attempts through this accumulator.
    operation: str = "unclassified"

    #: Adapter selected by a metadata worker, or None when profiling is off.
    metadata_adapter: str | None = None

    #: Key: ``(adapter, api_call, selector)``; value: physical attempts.
    #: Diagnostic subset of the regular counters, kept out of DuckDB.
    metadata_calls: Counter[tuple[str, str, str]] = field(default_factory=Counter)

    #: Synchronises counter updates between worker threads.
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)

    def record_call(self, rpc_provider_domain: str, api_call: str, count: int = 1, *, operation: str | None = None, params: Any = None) -> None:
        """Record physical JSON-RPC request attempts.

        Provider instrumentation calls this for each attempt, including retry
        and failover. Operation labels describe those same attempts; counting
        Multicall subcalls here or adding operation totals would inflate cost.

        :param rpc_provider_domain:
            Provider hostname, optionally including a non-default port.
        :param api_call:
            JSON-RPC method name such as ``eth_call``.
        :param count:
            Positive number of attempts to add.
        :param operation:
            Explicit attribution label from a bound recorder, or ``None`` to use
            this accumulator's phase label. The shared default label is never
            changed, so concurrent providers can use different labels safely.
        :param params:
            Original JSON-RPC arguments. An opted-in metadata worker extracts
            only the four-byte method selector from an ``eth_call``. Other
            methods and unparseable payloads use the ``unknown`` label.
        :return:
            None; both total and operation counters advance together.
        """

        assert rpc_provider_domain, "RPC provider domain must not be empty"
        assert api_call, "JSON-RPC method must not be empty"
        assert count > 0, f"Count must be positive: {count}"
        selector = "unknown"
        if self.metadata_adapter is not None and api_call == "eth_call" and isinstance(params, (list, tuple)) and params and isinstance(params[0], dict):
            calldata = params[0].get("data", params[0].get("input"))
            # Never keep targets, arguments, state overrides or raw values.
            if isinstance(calldata, str) and _CALL_SELECTOR.fullmatch(calldata[:10]):
                selector = calldata[:10].lower()
        with self._lock:
            self.calls[rpc_provider_domain, str(api_call)] += count
            operation_label = self.operation if operation is None else operation
            self.operation_calls[operation_label, rpc_provider_domain, str(api_call)] += count
            if self.metadata_adapter is not None:
                self.metadata_calls[self.metadata_adapter, str(api_call), selector] += count

    def record_error(self, rpc_provider_domain: str, error_code: str, error_message: str, count: int = 1) -> None:
        """Record JSON-RPC request failures.

        :param rpc_provider_domain:
            Provider hostname, optionally including a non-default port.
        :param error_code:
            Stable JSON-RPC, HTTP, or exception-class error code.
        :param error_message:
            Provider error message.
        :param count:
            Positive number of matching failures to add.
        """

        assert rpc_provider_domain, "RPC provider domain must not be empty"
        assert error_code, "RPC error code must not be empty"
        assert count > 0, f"Count must be positive: {count}"
        with self._lock:
            self.errors[rpc_provider_domain, str(error_code), str(error_message)] += count

    def merge(self, other: RPCRequestStats) -> None:
        """Merge another worker or phase aggregate exactly once.

        :param other:
            Detached task statistics to add to this accumulator.
        """

        assert isinstance(other, RPCRequestStats), f"Expected RPCRequestStats, got {type(other)}"
        # Snapshot every breakdown under one lock so requests arriving during
        # a merge cannot appear in the profile without the matching total.
        with other._lock:
            other_calls = other.calls.copy()
            other_errors = other.errors.copy()
            operations = other.operation_calls.copy()
            metadata = other.metadata_calls.copy()
        with self._lock:
            self.calls.update(other_calls)
            self.errors.update(other_errors)
            self.operation_calls.update(operations)
            self.metadata_calls.update(metadata)

    def export(self) -> tuple[Counter[tuple[str, str]], Counter[tuple[str, str, str]]]:
        """Take a detached copy of both counter mappings.

        :return:
            ``(calls, errors)`` safe to iterate without holding the accumulator
            lock. Call keys are ``(rpc_provider_domain, api_call)``; error keys
            are ``(rpc_provider_domain, error_code, error_message)``. Values are
            integer attempt and failure counts respectively. Operation counters
            are excluded from this legacy two-counter interface.
        """

        with self._lock:
            return self.calls.copy(), self.errors.copy()

    def __getstate__(self) -> tuple[Any, ...]:
        """Serialise counters without the non-pickleable thread lock.

        Worker processes transport this positional state rather than the lock.
        Counter key layouts remain those documented on the corresponding fields.

        :return:
            The physical counters, default operation label and optional
            metadata profile. Older state tuples omit the profiling fields.
        """

        with self._lock:
            return dict(self.calls), dict(self.errors), dict(self.operation_calls), self.operation, self.metadata_adapter, dict(self.metadata_calls)

    def __setstate__(self, state: tuple[Any, ...]) -> None:
        """Restore counters and create a process-local thread lock.

        Older worker payloads contain only the two legacy counters. Missing
        operation fields default to an empty breakdown and an unclassified label.

        :param state:
            Physical counters, operation counters and label, then the adapter
            and selector counters from :meth:`__getstate__`. Older workers
            supply only the first two or four fields.
        :return:
            None; counter mappings and the lock are restored on this instance.
        """

        calls, errors = state[:2]
        self.calls = Counter(calls)
        self.errors = Counter(errors)
        self.operation_calls = Counter(state[2]) if len(state) > 2 else Counter()
        self.operation = state[3] if len(state) > 3 else "unclassified"
        profile = state[4:]
        self.metadata_adapter, metadata_calls = profile if profile else (None, {})
        self.metadata_calls = Counter(metadata_calls)
        self._lock = threading.Lock()


@dataclass(slots=True, frozen=True)
class RPCOperationRecorder:
    """Bind a fixed operation label to an existing physical-request accumulator.

    Multicall attaches this lightweight recorder to its worker-owned provider
    for the isolated lane. Regular and isolated recorders share the same locked
    counters: provider retries and verification requests are counted exactly
    once, without thread-local context, copied counters or a later merge step.
    The provider binding is restored by the reader even when a request fails.
    Pickling retains the label and uses the accumulator's existing serialisation,
    which excludes the lock and recreates it inside the receiving process.
    """

    #: Shared accumulator receiving both physical totals and operation breakdowns.
    stats: RPCRequestStats

    #: Fixed attribution label; does not mutate the shared phase's default label.
    operation: str

    def record_call(self, rpc_provider_domain: str, api_call: str, count: int = 1, *, params: Any = None) -> None:
        """Count provider attempts using this recorder's explicit operation label.

        The fallback provider invokes the same interface on an accumulator or a
        recorder. Delegating once keeps operation rows a partition of physical
        totals, including unsuccessful attempts and provider-switch verification.

        :param rpc_provider_domain: Provider hostname with an optional port.
        :param api_call: JSON-RPC method, such as ``eth_call``.
        :param count: Positive number of physical attempts, default one.
        :param params: Optional request arguments for selector attribution.
        :return: None; the shared accumulator updates under its existing lock.
        """
        self.stats.record_call(rpc_provider_domain, api_call, count, operation=self.operation, params=params)

    def record_error(self, rpc_provider_domain: str, error_code: str, error_message: str, count: int = 1) -> None:
        """Keep provider errors in the shared accumulator's existing breakdown.

        Error keys do not include an operation label. Forwarding them unchanged
        preserves the persisted schema and avoids counting one failure in both
        the phase accumulator and a separate lane accumulator.

        :param rpc_provider_domain: Provider hostname with an optional port.
        :param error_code: Normalised RPC/HTTP code or exception class name.
        :param error_message: Original provider error text.
        :param count: Positive number of matching failures, default one.
        :return: None; the shared error counter advances under its existing lock.
        """
        self.stats.record_error(rpc_provider_domain, error_code, error_message, count)


class RPCUsageDatabase:
    """Append-only DuckDB storage for JSON-RPC scan accounting.

    One connection belongs to one externally serialised writer. Callers sharing
    a database across processes must hold their pipeline lock for the complete
    connection lifetime.
    """

    def __init__(self, path: Path) -> None:
        """Open the tracking database and initialise its fixed schema.

        :param path:
            DuckDB file path. Parent directories are created automatically.
        """

        assert isinstance(path, Path), f"Expected Path, got {type(path)}"
        assert not path.is_dir(), f"Expected database file path, got directory: {path}"
        if duckdb is None:
            message = "Install eth-defi with the 'duckdb' extra to use RPCUsageDatabase"
            raise ImportError(message)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.connection: duckdb.DuckDBPyConnection | None = duckdb.connect(str(path))
        self._create_schema()

    def _create_schema(self) -> None:
        """Create the fixed call and error aggregation tables."""

        connection = self._require_connection()
        connection.execute("""
            CREATE TABLE IF NOT EXISTS vault_rpc_api_calls (
                chain INTEGER NOT NULL,
                phase VARCHAR NOT NULL,
                api_call VARCHAR NOT NULL,
                cycle_started DATE NOT NULL,
                cycle_number INTEGER NOT NULL,
                rpc_provider_domain VARCHAR NOT NULL,
                call_count UBIGINT NOT NULL,
                items_scanned INTEGER NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS vault_rpc_api_errors (
                chain INTEGER NOT NULL,
                phase VARCHAR NOT NULL,
                cycle_started DATE NOT NULL,
                cycle_number INTEGER NOT NULL,
                rpc_provider_domain VARCHAR NOT NULL,
                error_code VARCHAR NOT NULL,
                error_message VARCHAR NOT NULL,
                error_count UBIGINT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS vault_rpc_operation_calls (
                chain INTEGER, phase VARCHAR, operation VARCHAR, api_call VARCHAR,
                cycle_started DATE, cycle_number INTEGER, rpc_provider_domain VARCHAR,
                call_count UBIGINT, items_scanned INTEGER, outcome VARCHAR, metrics VARCHAR
            )
        """)

    def _require_connection(self) -> duckdb.DuckDBPyConnection:
        """Return the open connection or fail after explicit close.

        :return:
            Active DuckDB connection.
        """

        if self.connection is None:
            raise RuntimeError(f"RPC usage database is closed: {self.path}")
        return self.connection

    def allocate_cycle(self) -> int:
        """Allocate the next persistent cycle number.

        Allocation uses both tables and must be called while the external
        pipeline-writer lock is held. A crash before the first row is inserted
        may reuse the unpersisted number on the next invocation.

        :return:
            Next positive cycle number.
        """

        row = (
            self._require_connection()
            .execute("""
            SELECT coalesce(max(cycle_number), 0) + 1
            FROM (
                SELECT cycle_number FROM vault_rpc_api_calls
                UNION ALL
                SELECT cycle_number FROM vault_rpc_api_errors
            )
        """)
            .fetchone()
        )
        return int(row[0])

    def record_scan(  # noqa: PLR0917
        self,
        chain: int,
        phase: str,
        cycle_started: datetime.date,
        cycle_number: int,
        stats: RPCRequestStats,
        items_scanned: int,
        metrics: dict | None = None,
    ) -> None:
        """Append one finished phase attempt, including failed or degraded scans.

        Call and error rows are committed in the same transaction. An empty
        call aggregate writes a zero-count marker so the scan iteration and its
        item count remain visible. Unknown item counts on early failures should
        be passed as zero.

        The all-chain phase boundary calls this after its workers have merged
        their counters. Legacy positional schemas remain unchanged for scanner
        rollback; operation labels and outcomes live in a separate detail table.
        A successful function return does not prove full reader coverage, so
        pending candidates and unavailable/overdue readers produce a degraded
        outcome even when the phase did not raise an exception.

        :param chain:
            EVM chain id.
        :param phase:
            Caller-defined scan phase, for example ``lead_discovery``.
        :param cycle_started:
            Naive UTC calendar date on which the logical cycle started.
        :param cycle_number:
            Persistent cycle identifier shared by scanner retries.
        :param stats:
            Physical request and error counters for this attempt only.
        :param items_scanned:
            Non-negative number of logical items submitted during the attempt.
        :param metrics:
            Optional phase diagnostics stored only in the separate detail table.
        """

        assert chain > 0, f"Invalid EVM chain id: {chain}"
        assert phase, "Phase must not be empty"
        assert isinstance(cycle_started, datetime.date), f"Expected date, got {type(cycle_started)}"
        assert cycle_number > 0, f"Invalid cycle number: {cycle_number}"
        assert isinstance(stats, RPCRequestStats), f"Expected RPCRequestStats, got {type(stats)}"
        assert items_scanned >= 0, f"Items scanned must not be negative: {items_scanned}"

        calls, errors = stats.export()
        call_rows = [(chain, phase, api_call, cycle_started, cycle_number, provider_domain, count, items_scanned) for (provider_domain, api_call), count in sorted(calls.items())]
        if not call_rows:
            call_rows.append((chain, phase, ZERO_CALL_MARKER, cycle_started, cycle_number, ZERO_CALL_MARKER, 0, items_scanned))

        error_rows = [(chain, phase, cycle_started, cycle_number, provider_domain, error_code, error_message, count) for (provider_domain, error_code, error_message), count in sorted(errors.items())]

        connection = self._require_connection()
        connection.execute("BEGIN TRANSACTION")
        try:
            connection.executemany(
                "INSERT INTO vault_rpc_api_calls VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                call_rows,
            )
            if error_rows:
                connection.executemany(
                    "INSERT INTO vault_rpc_api_errors VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    error_rows,
                )
            with stats._lock:
                detail_rows = [(chain, phase, operation, method, cycle_started, cycle_number, provider, count, items_scanned, None, None) for (operation, provider, method), count in sorted(stats.operation_calls.items())]
            # Outcome rows have no physical requests. They retain zero-call
            # cache hits and distinguish completed work from partial coverage;
            # readers must not add them to the legacy request totals.
            if metrics and metrics.get("error"):
                outcome = "failed"
            elif metrics and (metrics.get("pending_candidates") or metrics.get("reader_unavailable") or metrics.get("low_activity_unverified") or metrics.get("overdue_vaults") or metrics.get("denomination_unavailable_vaults")):
                outcome = "degraded"
            else:
                outcome = "completed"
            safe_metrics = {key: value for key, value in (metrics or {}).items() if key not in {"error", "traceback"}}
            detail_rows.append((chain, phase, "outcome", ZERO_CALL_MARKER, cycle_started, cycle_number, ZERO_CALL_MARKER, 0, items_scanned, outcome, json.dumps(safe_metrics, default=str)))
            connection.executemany("INSERT INTO vault_rpc_operation_calls VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", detail_rows)
            connection.execute("COMMIT")
        except BaseException:
            # A serialization error or interruption after legacy inserts must
            # roll back the detail rows too. Otherwise the shared connection
            # retains an open transaction and later accounting attempts fail.
            connection.execute("ROLLBACK")
            raise

    def fetch_cycle_calls(self, chain: int, cycle_started: datetime.date, cycle_number: int) -> list[tuple[str, str, str, int, int]]:
        """Fetch current-cycle method rows for one chain.

        :param chain:
            EVM chain id.
        :param cycle_started:
            UTC cycle date.
        :param cycle_number:
            Persistent cycle number.

        :return:
            Rows of ``(phase, provider_domain, api_call, call_count,
            items_scanned)`` aggregated across retry attempts.
        """

        return (
            self._require_connection()
            .execute(
                """
            SELECT phase, rpc_provider_domain, api_call,
                   sum(call_count)::UBIGINT AS call_count,
                   max(items_scanned)::INTEGER AS items_scanned
            FROM vault_rpc_api_calls
            WHERE chain = ? AND cycle_started = ? AND cycle_number = ?
            GROUP BY phase, rpc_provider_domain, api_call
            ORDER BY phase, rpc_provider_domain, api_call
            """,
                [chain, cycle_started, cycle_number],
            )
            .fetchall()
        )

    def fetch_daily_totals(self, chain: int, cycle_started: datetime.date) -> list[tuple[str, str, int, int]]:
        """Fetch daily provider totals without multiplying retry item counts.

        Each cycle contributes the sum of its method rows and the maximum item
        count reported by any retry. Provider rows display provider-specific
        calls with the cycle-level item denominator.

        :return:
            Rows of ``(phase, provider_domain, call_count, items_scanned)``.
        """

        return (
            self._require_connection()
            .execute(
                """
            WITH cycle_items AS (
                SELECT phase, cycle_number, max(items_scanned) AS items_scanned
                FROM vault_rpc_api_calls
                WHERE chain = ? AND cycle_started = ?
                GROUP BY phase, cycle_number
            ), provider_cycles AS (
                SELECT phase, cycle_number, rpc_provider_domain,
                       sum(call_count) AS call_count
                FROM vault_rpc_api_calls
                WHERE chain = ? AND cycle_started = ?
                GROUP BY phase, cycle_number, rpc_provider_domain
            )
            SELECT provider_cycles.phase,
                   provider_cycles.rpc_provider_domain,
                   sum(provider_cycles.call_count)::UBIGINT,
                   sum(cycle_items.items_scanned)::UBIGINT
            FROM provider_cycles
            JOIN cycle_items USING (phase, cycle_number)
            GROUP BY provider_cycles.phase, provider_cycles.rpc_provider_domain
            ORDER BY provider_cycles.phase, provider_cycles.rpc_provider_domain
            """,
                [chain, cycle_started, chain, cycle_started],
            )
            .fetchall()
        )

    def fetch_cycle_errors(self, chain: int, cycle_started: datetime.date, cycle_number: int) -> list[tuple[str, str, str, str, int]]:
        """Fetch current-cycle error totals for one chain.

        :return:
            Rows of ``(phase, provider_domain, error_code, error_message,
            error_count)``.
        """

        return (
            self._require_connection()
            .execute(
                """
            SELECT phase, rpc_provider_domain, error_code, error_message,
                   sum(error_count)::UBIGINT
            FROM vault_rpc_api_errors
            WHERE chain = ? AND cycle_started = ? AND cycle_number = ?
            GROUP BY phase, rpc_provider_domain, error_code, error_message
            ORDER BY phase, rpc_provider_domain, error_code, error_message
            """,
                [chain, cycle_started, cycle_number],
            )
            .fetchall()
        )

    def close(self) -> None:
        """Checkpoint and close the DuckDB connection explicitly."""

        if self.connection is not None:
            connection = self.connection
            self.connection = None
            try:
                connection.execute("CHECKPOINT")
            finally:
                connection.close()

    def __enter__(self) -> Self:
        """Return this database for a managed connection lifetime."""

        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc_value: BaseException | None, traceback: Any) -> None:
        """Close the database when leaving a managed connection lifetime."""

        self.close()


def format_rpc_usage_report(database: RPCUsageDatabase, chain: int, cycle_started: datetime.date, cycle_number: int) -> str:
    """Format current-cycle and daily JSON-RPC usage for one chain.

    The formatter is output-system agnostic: scanners may print the returned
    text, log it, or embed it in another report. Daily rows keep lead discovery
    and price scanning separate through their ``phase`` column.

    :param database:
        Open tracking database.
    :param chain:
        EVM chain id to report.
    :param cycle_started:
        UTC date of the current logical cycle.
    :param cycle_number:
        Current persistent cycle number.

    :return:
        Multi-table plain-text report.
    """

    cycle_calls = database.fetch_cycle_calls(chain, cycle_started, cycle_number)
    # Phase name maps to (summed physical attempts, maximum items scanned).
    # Each provider/method row repeats the item denominator, so sum only calls.
    phase_totals_by_phase: dict[str, tuple[int, int]] = {}
    for phase, _provider, _api_call, call_count, items_scanned in cycle_calls:
        previous_calls, previous_items = phase_totals_by_phase.get(phase, (0, 0))
        phase_totals_by_phase[phase] = previous_calls + call_count, max(previous_items, items_scanned)
    phase_totals = [(phase, *totals) for phase, totals in phase_totals_by_phase.items()]
    daily_totals = database.fetch_daily_totals(chain, cycle_started)
    cycle_errors = database.fetch_cycle_errors(chain, cycle_started, cycle_number)

    sections = [f"JSON-RPC usage for chain {chain}, cycle {cycle_number} ({cycle_started.isoformat()})"]
    sections.append(
        tabulate(
            cycle_calls,
            headers=("Phase", "Provider", "API call", "Calls", "Items scanned"),
            tablefmt="simple",
        )
        if cycle_calls
        else "No current-cycle JSON-RPC usage rows"
    )
    if phase_totals:
        sections.extend(
            (
                "Current-cycle phase totals",
                tabulate(phase_totals, headers=("Phase", "Calls", "Items scanned"), tablefmt="simple"),
            )
        )
    if daily_totals:
        sections.extend(
            (
                "UTC daily-to-date totals",
                tabulate(daily_totals, headers=("Phase", "Provider", "Calls", "Items scanned"), tablefmt="simple"),
            )
        )
    if cycle_errors:
        sections.extend(
            (
                "Current-cycle RPC errors",
                tabulate(cycle_errors, headers=("Phase", "Provider", "Code", "Message", "Errors"), tablefmt="simple"),
            )
        )
    return "\n\n".join(sections)
