"""Tests for JSON-RPC request accounting."""

import datetime
import pickle
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import duckdb
import pytest
import requests
from web3 import HTTPProvider, Web3

from eth_defi.provider.fallback import FallbackProvider
from eth_defi.provider.rpcdb import (
    RPCOperationRecorder,
    RPCRequestStats,
    RPCUsageDatabase,
    format_rpc_usage_report,
    normalise_rpc_error,
    resolve_rpc_tracking_database_path,
)


@pytest.fixture()
def rpc_usage_database(tmp_path: Path):
    """Create a tracking database that is always explicitly closed."""

    database = RPCUsageDatabase(tmp_path / "rpc-tracking.duckdb")
    try:
        yield database
    finally:
        database.close()


def test_rpc_request_stats_threaded_and_pickle_safe() -> None:
    """Thread workers share counters and subprocess transport recreates them."""

    stats = RPCRequestStats()

    def record_batch(_: int) -> None:
        """Record one deterministic worker batch."""

        stats.record_call("rpc.example.com", "eth_call", 10)
        stats.record_error("rpc.example.com", "http_429", "rate limited")

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(record_batch, range(100)))

    restored = pickle.loads(pickle.dumps(stats))
    calls, errors = restored.export()
    assert calls == {("rpc.example.com", "eth_call"): 1_000}
    assert errors == {("rpc.example.com", "http_429", "rate limited"): 100}

    restored.record_call("rpc.example.com", "eth_blockNumber")
    calls, _ = restored.export()
    assert calls[("rpc.example.com", "eth_blockNumber")] == 1


def test_operation_recorders_share_counters_without_ambient_state() -> None:
    """Concurrent providers attribute attempts explicitly to one shared sink.

    Each worker receives a fixed-label recorder instead of a mutable operation
    override. Synchronising their first requests exercises concurrent use of
    distinct labels; errors remain in the same legacy counter schema. Pickling
    the sink and both recorders together must preserve their shared identity.

    :return: None; verify partitioned totals, errors and process serialisation.
    """
    stats = RPCRequestStats(operation="phase")
    regular = RPCOperationRecorder(stats, "regular")
    greylist = RPCOperationRecorder(stats, "greylist")
    barrier = Barrier(2)

    def record(recorder: RPCOperationRecorder) -> None:
        """Interleave worker-owned labels against the shared locked counters.

        :param recorder: Fixed operation binding assigned to this worker.
        :return: None; retain physical attempts and failures in the shared sink.
        """
        barrier.wait(timeout=10)
        for _ in range(100):
            recorder.record_call("rpc.example", "eth_call")
        recorder.record_error("rpc.example", "http_429", "rate limited")
        stats.record_call("rpc.example", "eth_chainId")

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(record, [regular, greylist]))
    restored, restored_regular, restored_greylist = pickle.loads(pickle.dumps((stats, regular, greylist)))
    assert restored_regular.stats is restored_greylist.stats is restored
    assert restored.operation == stats.operation == "phase"
    assert restored.calls["rpc.example", "eth_call"] == 200
    assert restored.operation_calls["regular", "rpc.example", "eth_call"] == 100
    assert restored.operation_calls["greylist", "rpc.example", "eth_call"] == 100
    assert restored.operation_calls["phase", "rpc.example", "eth_chainId"] == 2
    assert restored.errors["rpc.example", "http_429", "rate limited"] == 2
    restored_greylist.record_call("rpc.example", "eth_call")
    assert restored.operation_calls["greylist", "rpc.example", "eth_call"] == 101
    assert sum(restored.operation_calls.values()) == sum(restored.calls.values())


def test_rpc_error_normalisation() -> None:
    """Stored errors retain provider diagnostics and stable error codes."""

    code, message = normalise_rpc_error({"code": -32005, "message": "limit trace_id=abc123"})
    assert code == "-32005"
    assert message == "limit trace_id=abc123"

    response = requests.Response()
    response.status_code = 429
    http_error = requests.HTTPError("429 from https://user:pass@rpc.example.com/private/api-key?token=secret", response=response)
    code, message = normalise_rpc_error(http_error)
    assert code == "http_429"
    assert message == "429 from https://user:pass@rpc.example.com/private/api-key?token=secret"


def test_rpc_tracking_database_path_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shared resolver expands a configured home-relative path."""

    monkeypatch.setenv("RPC_TRACKING_DATABASE_PATH", "~/custom-rpc.duckdb")
    assert resolve_rpc_tracking_database_path() == Path.home() / "custom-rpc.duckdb"


def test_fallback_provider_accepts_endpointless_custom_provider() -> None:
    """Accounting support does not tighten the base provider interface."""

    provider = HTTPProvider("https://rpc.example", exception_retry_configuration=None)
    del provider.endpoint_uri

    fallback = FallbackProvider([provider])

    assert fallback.rpc_provider_domains[id(provider)] == "unknown"


def test_invalid_active_provider_index_reports_configuration() -> None:
    """Expose the invalid selection when a fallback cannot dispatch a request."""
    provider = FallbackProvider([HTTPProvider("https://rpc.example", exception_retry_configuration=None)])
    provider.currently_active_provider = 1
    with pytest.raises(IndexError, match="index 1 is out of range for configured providers 1"):
        provider.get_active_provider()


@pytest.mark.parametrize("labelled", [False, True])
def test_fallback_provider_tracks_physical_attempt_domains(monkeypatch: pytest.MonkeyPatch, labelled: bool) -> None:
    """A recovered fallback records failed and successful physical attempts."""

    primary = HTTPProvider("https://primary.example/private-key", exception_retry_configuration=None)
    fallback = HTTPProvider("https://fallback.example/another-key", exception_retry_configuration=None)

    def primary_request(method: str, params: list) -> dict:
        """Fail the requested method but support switchover verification."""

        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": 1, "result": "0x1"}
        raise requests.ConnectionError("primary unavailable")

    def fallback_request(method: str, params: list) -> dict:
        """Return deterministic chain and block responses."""

        result = "0x1" if method == "eth_chainId" else "0x10"
        return {"jsonrpc": "2.0", "id": 1, "result": result}

    monkeypatch.setattr(primary, "make_request", primary_request)
    monkeypatch.setattr(fallback, "make_request", fallback_request)

    stats = RPCRequestStats()
    recorder = RPCOperationRecorder(stats, "isolated") if labelled else stats
    provider = FallbackProvider([primary, fallback], retries=1, sleep=0, rpc_request_stats=recorder)
    provider.set_rpc_request_stats(recorder)
    web3 = Web3(provider)

    assert web3.eth.block_number == 16
    calls, errors = stats.export()
    expected_operation = "isolated" if labelled else "unclassified"
    assert all(operation == expected_operation for operation, _domain, _method in stats.operation_calls)
    assert sum(stats.operation_calls.values()) == sum(calls.values())
    assert calls[("primary.example", "eth_blockNumber")] == 1
    assert calls[("primary.example", "eth_chainId")] == 1
    assert calls[("fallback.example", "eth_chainId")] == 1
    assert calls[("fallback.example", "eth_blockNumber")] == 1
    assert errors[("primary.example", "ConnectionError", "primary unavailable")] == 1
    assert provider.api_call_counts[1]["eth_blockNumber"] == 1


def test_metadata_rpc_profile_counts_physical_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep only selector attribution when one provider attempt fails."""

    endpoint = HTTPProvider("https://rpc.example/private-key", exception_retry_configuration=None)
    stats = RPCRequestStats(operation="metadata", metadata_adapter="EulerVault")
    provider = FallbackProvider([endpoint], retries=1, sleep=0, rpc_request_stats=stats)
    attempts = 0

    def request(method: str, _params: list) -> dict:
        """Fail the first read at the same endpoint, then recover."""
        nonlocal attempts
        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": 1, "result": "0x1"}
        attempts += 1
        if attempts == 1:
            message = "endpoint unavailable"
            raise requests.ConnectionError(message)
        return {"jsonrpc": "2.0", "id": 1, "result": "0x"}

    monkeypatch.setattr(endpoint, "make_request", request)

    provider.make_request("eth_call", [{"data": "0xAABBCCDD" + "ff" * 32}, "latest"])

    merged = RPCRequestStats()
    merged.merge(pickle.loads(pickle.dumps(stats)))  # noqa: S301 - round-trip this test's own counters
    assert merged.metadata_calls == {("EulerVault", "eth_call", "0xaabbccdd"): 2}
    assert merged.calls == {("rpc.example", "eth_call"): 2}
    assert merged.operation_calls == {("metadata", "rpc.example", "eth_call"): 2}
    assert merged.metadata_calls.total() == merged.calls.total()


def test_fallback_provider_records_json_rpc_error_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A JSON-RPC error keeps its protocol code without duplicate recording."""

    upstream = HTTPProvider("https://rpc.example/private-key", exception_retry_configuration=None)
    monkeypatch.setattr(
        upstream,
        "make_request",
        lambda method, params: {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {"code": -32005, "message": "rate limited request_id=secret"},
        },
    )
    stats = RPCRequestStats()
    provider = FallbackProvider([upstream], retries=0, sleep=0, rpc_request_stats=stats)

    with pytest.raises(ValueError):
        provider.make_request("eth_call", [])

    calls, errors = stats.export()
    assert calls == {("rpc.example", "eth_call"): 1}
    assert errors == {("rpc.example", "-32005", "rate limited request_id=secret"): 1}


def test_rpc_usage_database_append_only_aggregates(rpc_usage_database: RPCUsageDatabase) -> None:
    """Retries append while cycle and daily queries avoid item multiplication."""

    cycle_started = datetime.date(2026, 7, 20)
    assert rpc_usage_database.allocate_cycle() == 1

    first_attempt = RPCRequestStats()
    first_attempt.record_call("primary.example", "eth_call", 2)
    first_attempt.record_call("fallback.example", "eth_getBlockByNumber")
    first_attempt.record_error("fallback.example", "http_429", "rate limited")
    rpc_usage_database.record_scan(1, "lead_discovery", cycle_started, 1, first_attempt, 10)

    retry_attempt = RPCRequestStats()
    retry_attempt.record_call("primary.example", "eth_call")
    rpc_usage_database.record_scan(1, "lead_discovery", cycle_started, 1, retry_attempt, 8)

    price_attempt = RPCRequestStats()
    price_attempt.record_call("primary.example", "eth_call", 4)
    rpc_usage_database.record_scan(1, "price_scan", cycle_started, 2, price_attempt, 3)

    assert rpc_usage_database.allocate_cycle() == 3
    assert rpc_usage_database.fetch_cycle_calls(1, cycle_started, 1) == [
        ("lead_discovery", "fallback.example", "eth_getBlockByNumber", 1, 10),
        ("lead_discovery", "primary.example", "eth_call", 3, 10),
    ]
    assert rpc_usage_database.fetch_daily_totals(1, cycle_started) == [
        ("lead_discovery", "fallback.example", 1, 10),
        ("lead_discovery", "primary.example", 3, 10),
        ("price_scan", "primary.example", 4, 3),
    ]
    assert rpc_usage_database.fetch_cycle_errors(1, cycle_started, 1) == [
        ("lead_discovery", "fallback.example", "http_429", "rate limited", 1),
    ]

    report = format_rpc_usage_report(rpc_usage_database, 1, cycle_started, 1)
    assert "lead_discovery" in report
    assert "fallback.example" in report
    assert "UTC daily-to-date totals" in report


def test_rpc_usage_database_zero_call_marker(rpc_usage_database: RPCUsageDatabase) -> None:
    """A completed zero-call phase remains visible with its item count."""

    cycle_started = datetime.date(2026, 7, 20)
    rpc_usage_database.record_scan(8453, "price_scan", cycle_started, 1, RPCRequestStats(), 0)

    assert rpc_usage_database.fetch_cycle_calls(8453, cycle_started, 1) == [
        ("price_scan", "none", "none", 0, 0),
    ]
    report = format_rpc_usage_report(rpc_usage_database, 8453, cycle_started, 1)
    assert "price_scan" in report


def test_rpc_usage_database_rolls_back_both_tables(rpc_usage_database: RPCUsageDatabase) -> None:
    """An error-row failure rolls back call rows from the same attempt."""

    cycle_started = datetime.date(2026, 7, 20)
    stats = RPCRequestStats()
    stats.record_call("rpc.example", "eth_call")
    stats.record_error("rpc.example", "http_429", "rate limited")
    rpc_usage_database.connection.execute("DROP TABLE vault_rpc_api_errors")

    with pytest.raises(duckdb.Error):
        rpc_usage_database.record_scan(1, "price_scan", cycle_started, 1, stats, 1)

    rpc_usage_database._create_schema()
    assert rpc_usage_database.fetch_cycle_calls(1, cycle_started, 1) == []
    assert rpc_usage_database.fetch_cycle_errors(1, cycle_started, 1) == []


def test_rpc_usage_database_cycle_survives_restart(rpc_usage_database: RPCUsageDatabase) -> None:
    """Cycle allocation is persistent and closed connections fail clearly."""

    cycle_started = datetime.date(2026, 7, 20)
    database_path = rpc_usage_database.path
    rpc_usage_database.record_scan(1, "lead_discovery", cycle_started, 1, RPCRequestStats(), 0)
    rpc_usage_database.close()

    with pytest.raises(RuntimeError):
        rpc_usage_database.fetch_cycle_calls(1, cycle_started, 1)

    with RPCUsageDatabase(database_path) as reopened:
        assert reopened.allocate_cycle() == 2
