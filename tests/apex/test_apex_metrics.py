"""ApeX DuckDB lifecycle and append-and-correct tests."""

# ruff: noqa: ARG005, DTZ001, PLR2004

import datetime
import logging
import threading
import time
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import duckdb
import pandas as pd
import pytest
from pytest import MonkeyPatch

from eth_defi.apex.metrics import ApexMetricsDatabase, run_scan
from eth_defi.apex.session import ApexAPIError, create_apex_session_pool
from eth_defi.apex.vault import ApexHistoryPoint, ApexVaultConfiguration, ApexVaultSummary
from eth_defi.types import Percent
from eth_defi.vault.fee import FeeData, VaultFeeMode


def _session_pool_mock() -> Mock:
    """Create a pool double with an open exclusive scan scope."""
    session_pool = Mock()
    session_pool.scan_scope.return_value = nullcontext()
    session_pool.worker_scope.return_value = nullcontext()
    session_pool.fetch_json.side_effect = lambda _path, *, validator, **_kwargs: validator({"data": {"vaultConfig": {"freezePurchaseShareDuration": "86400000"}}})
    return session_pool


def _vault(
    vault_id: str,
    *,
    status: str = "VAULT_IN_PROCESS",
    nav: float = 1.0,
    address: str = "0xdb246af9ef918be85ea7cf98925480ff367a7038",
) -> ApexVaultSummary:
    now = datetime.datetime(2026, 7, 23, 12)
    return ApexVaultSummary(
        vault_id=vault_id,
        synthetic_address=f"apex-vault-{vault_id}",
        reported_ethereum_address=address,
        name=f"Vault {vault_id}",
        description="Fixture",
        status=status,
        vault_type="NOT_COLLECT_VAULT",
        share_price=nav,
        tvl=nav * 100,
        share_count=100,
        created_at=now - datetime.timedelta(days=1),
        source_updated_at=now,
        finished_at=now if status == "VAULT_FINISHED" else None,
        max_amount=1000,
        purchase_fee_rate_raw="0",
        share_profit_ratio_raw="",
    )


@pytest.fixture
def database(tmp_path: Path) -> Iterator[ApexMetricsDatabase]:
    """Yield an owner-thread file-backed ApeX database."""
    db = ApexMetricsDatabase(tmp_path / "apex.duckdb")
    try:
        yield db
    finally:
        if db.con is not None:
            db.close()


@pytest.fixture(autouse=True)
def _disable_official_endpoint_by_default(monkeypatch: MonkeyPatch) -> None:
    """Keep legacy lifecycle tests limited to their ranked-vault fixtures."""
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_official_vaults", lambda *args, **kwargs: ())
    monkeypatch.setattr(
        "eth_defi.apex.metrics.fetch_vault_fees",
        lambda *args, **kwargs: FeeData(fee_mode=VaultFeeMode.externalised, management=0.0, performance=0.1, deposit=0.0, withdraw=0.0),
    )


def test_schema_has_no_art_constraints(database: ApexMetricsDatabase) -> None:
    """Keep the file-backed schema free of ART-backed logical constraints."""
    constraints = database.con.execute(
        """
        SELECT constraint_type
        FROM duckdb_constraints()
        WHERE table_name IN ('vault_metadata', 'vault_prices', 'history_sync')
        """
    ).fetchall()
    assert not any(row[0] in {"PRIMARY KEY", "UNIQUE"} for row in constraints)
    value = database.con.execute("SELECT current_setting('wal_autocheckpoint')").fetchone()[0]
    assert value in {"1.0 TiB", "931.3 GiB"}


def test_existing_metadata_schema_migrates_redemption_delay(tmp_path: Path) -> None:
    """Append the new metadata field without relying on physical column order."""
    path = tmp_path / "pre-redemption-delay.duckdb"
    con = duckdb.connect(str(path))
    try:
        con.execute("""
            CREATE TABLE vault_metadata (
                vault_id VARCHAR NOT NULL,
                synthetic_address VARCHAR NOT NULL,
                reported_ethereum_address VARCHAR,
                name VARCHAR NOT NULL,
                description VARCHAR,
                status VARCHAR NOT NULL,
                vault_type VARCHAR,
                created_at TIMESTAMP,
                source_updated_at TIMESTAMP,
                finished_at TIMESTAMP,
                max_amount DOUBLE,
                purchase_fee_rate_raw VARCHAR,
                share_profit_ratio_raw VARCHAR,
                current_nav DOUBLE,
                current_tvl DOUBLE,
                current_share_count DOUBLE,
                first_seen TIMESTAMP NOT NULL,
                last_seen TIMESTAMP NOT NULL,
                missing_since TIMESTAMP
            )
        """)
    finally:
        con.close()

    database = ApexMetricsDatabase(path)
    try:
        database.apply_ranking(
            (_vault("1"),),
            datetime.datetime(2026, 7, 23, 12),
            manage_disappearance=True,
            redemption_delays={"1": datetime.timedelta(days=1)},
        )
        metadata = database.get_vault_metadata().set_index("vault_id")
        assert metadata.loc["1", "current_nav"] == pytest.approx(1)
        assert metadata.loc["1", "redemption_delay"] == datetime.timedelta(days=1)
        assert pd.isna(metadata.loc["1", "performance_fee"])
        assert pd.isna(metadata.loc["1", "deposit_fee"])
    finally:
        database.close()


def test_shared_ethereum_address_does_not_merge_vaults(database: ApexMetricsDatabase) -> None:
    """Key vaults by platform ID instead of their shared Ethereum metadata."""
    observed_at = datetime.datetime(2026, 7, 23, 12)
    database.apply_ranking((_vault("1"), _vault("2")), observed_at, manage_disappearance=True)
    metadata = database.get_vault_metadata()
    assert len(metadata) == 2
    assert metadata["reported_ethereum_address"].nunique() == 1
    assert metadata["synthetic_address"].nunique() == 2
    assert len(database.get_vault_prices()) == 2


def test_history_is_append_and_correct_and_precedes_ranking(database: ApexMetricsDatabase) -> None:
    """Preserve omitted history while correcting returned timestamps."""
    timestamp = datetime.datetime(2026, 7, 23, 12)
    database.apply_ranking((_vault("1"),), timestamp, manage_disappearance=True)
    database.apply_history_success(
        "1",
        (
            ApexHistoryPoint(timestamp, 1.25, 125),
            ApexHistoryPoint(timestamp + datetime.timedelta(hours=1), 1.5, 150),
        ),
        timestamp + datetime.timedelta(minutes=1),
    )
    prices = database.get_vault_prices("1")
    assert len(prices) == 2
    assert set(prices["source"]) == {"fund_net_values"}
    assert prices.iloc[0]["share_price"] == pytest.approx(1.25)
    assert pd.isna(prices.iloc[0]["source_updated_at"])

    database.apply_history_success(
        "1",
        (ApexHistoryPoint(timestamp, 1.30, 130),),
        timestamp + datetime.timedelta(hours=2),
    )
    prices = database.get_vault_prices("1")
    assert len(prices) == 2
    assert prices.iloc[0]["share_price"] == pytest.approx(1.30)

    database.apply_history_success("1", (), timestamp + datetime.timedelta(hours=3))
    assert len(database.get_vault_prices("1")) == 2
    sync = database.get_history_sync().iloc[0]
    assert sync["latest_attempt_row_count"] == 0
    assert sync["latest_nonempty_row_count"] == 1
    assert sync["canonical_history_row_count"] == 2


def test_empty_history_when_both_filters_prune_all_row_groups(database: ApexMetricsDatabase) -> None:
    """Keep ranking prices when the newest vault has no canonical history."""
    observed_at = datetime.datetime(2026, 7, 23, 12)
    older_id = "2129180900000000000"
    newer_id = "2130311505932058624"
    # Fill one default DuckDB row group with older canonical prices. The next
    # row group can match the new vault ID but contains only ranking snapshots.
    database.con.execute(
        """
        INSERT INTO vault_prices
        SELECT ?, ?, TIMESTAMP '2026-07-20' + i * INTERVAL '1 second',
               1.0, 100.0, 100.0, 'fund_net_values', NULL, ?
        FROM range(122880) AS rows(i)
        """,
        [older_id, f"apex-vault-{older_id}", observed_at],
    )
    database.apply_ranking((_vault(newer_id),), observed_at, manage_disappearance=True)
    database.checkpoint()
    before = database.get_vault_prices(newer_id)
    attempted_at = observed_at + datetime.timedelta(minutes=1)

    database.apply_history_success(newer_id, (), attempted_at)

    sync = database.get_history_sync().set_index("vault_id").loc[newer_id]
    assert sync["last_successful_attempt_at"] == attempted_at
    assert sync["canonical_history_row_count"] == 0
    assert pd.isna(sync["canonical_history_min_at"])
    assert pd.isna(sync["canonical_history_max_at"])
    assert before["source"].tolist() == ["ranking_snapshot"]
    pd.testing.assert_frame_equal(database.get_vault_prices(newer_id), before)


def test_terminal_reactivation_starts_new_generation(database: ApexMetricsDatabase) -> None:
    """Clear and restart terminal history generations on reactivation."""
    first = datetime.datetime(2026, 7, 23, 12)
    database.apply_ranking((_vault("1", status="VAULT_FINISHED"),), first, manage_disappearance=True)
    database.apply_history_success("1", (ApexHistoryPoint(first, 1, 100),), first + datetime.timedelta(minutes=1))
    sync = database.get_history_sync().iloc[0]
    assert sync["terminal_observed_at"] == first
    assert sync["final_history_sync_at"] == first + datetime.timedelta(minutes=1)
    database.apply_history_success("1", (ApexHistoryPoint(first, 1.1, 110),), first + datetime.timedelta(minutes=2))
    sync = database.get_history_sync().iloc[0]
    assert sync["final_history_sync_at"] == first + datetime.timedelta(minutes=1)

    second = first + datetime.timedelta(hours=1)
    database.apply_ranking((_vault("1"),), second, manage_disappearance=True)
    sync = database.get_history_sync().iloc[0]
    assert pd.isna(sync["terminal_observed_at"])
    assert pd.isna(sync["final_history_sync_at"])

    third = second + datetime.timedelta(hours=1)
    database.apply_ranking((_vault("1", status="VAULT_FINISHED"),), third, manage_disappearance=True)
    sync = database.get_history_sync().iloc[0]
    assert sync["terminal_observed_at"] == third
    assert pd.isna(sync["final_history_sync_at"])


def test_disappearance_and_targeted_reappearance(database: ApexMetricsDatabase) -> None:
    """Clear only the selected missing generation on targeted reappearance."""
    first = datetime.datetime(2026, 7, 23, 12)
    database.apply_ranking((_vault("1"), _vault("2")), first, manage_disappearance=True)
    missing_at = first + datetime.timedelta(hours=1)
    database.apply_ranking((_vault("2"),), missing_at, manage_disappearance=True)
    metadata = database.get_vault_metadata().set_index("vault_id")
    assert metadata.loc["1", "missing_since"] == missing_at

    reappeared_at = missing_at + datetime.timedelta(hours=1)
    database.apply_ranking((_vault("1"),), reappeared_at, manage_disappearance=False)
    metadata = database.get_vault_metadata().set_index("vault_id")
    assert pd.isna(metadata.loc["1", "missing_since"])
    assert pd.isna(metadata.loc["2", "missing_since"])
    sync = database.get_history_sync().set_index("vault_id")
    assert pd.isna(sync.loc["1", "missing_observed_at"])


def test_wrong_thread_database_use_fails(database: ApexMetricsDatabase) -> None:
    """Reject checkpoints attempted outside the creating thread."""
    errors = []

    def worker() -> None:
        try:
            database.checkpoint()
        except RuntimeError as exc:
            errors.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert len(errors) == 1


def test_file_backed_reopen_is_idempotent(tmp_path: Path) -> None:
    """Checkpoint, reopen and repeat many writes without logical duplicates."""
    path = tmp_path / "reopen.duckdb"
    observed_at = datetime.datetime(2026, 7, 23, 12)
    db = ApexMetricsDatabase(path)
    try:
        for hour in range(25):
            timestamp = observed_at + datetime.timedelta(hours=hour)
            vault = _vault("1", nav=1 + hour / 100)
            db.apply_ranking((vault,), timestamp, manage_disappearance=True)
            db.apply_ranking((vault,), timestamp, manage_disappearance=True)
        db.checkpoint()
        assert len(db.get_vault_prices("1")) == 25
    finally:
        db.close()
    reopened = ApexMetricsDatabase(path)
    try:
        assert len(reopened.get_vault_metadata()) == 1
        assert len(reopened.get_vault_prices("1")) == 25
    finally:
        reopened.close()


def test_interrupted_history_transaction_rolls_back_and_recovers(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Roll back an arbitrary interruption and keep the connection usable."""

    class InjectedInterruption(BaseException):
        """Synthetic process interruption raised after history replacement."""

    observed_at = datetime.datetime(2026, 7, 23, 12)
    database.apply_ranking((_vault("1"),), observed_at, manage_disappearance=True)

    def interrupt(_rows: object) -> None:
        raise InjectedInterruption

    with monkeypatch.context() as patch:
        patch.setattr(database, "_replace_sync", interrupt)
        with pytest.raises(InjectedInterruption):
            database.apply_history_success(
                "1",
                (ApexHistoryPoint(observed_at, 1.25, 125),),
                observed_at + datetime.timedelta(minutes=1),
            )

    prices = database.get_vault_prices("1")
    assert len(prices) == 1
    assert prices.iloc[0]["source"] == "ranking_snapshot"
    database.apply_history_success(
        "1",
        (ApexHistoryPoint(observed_at, 1.25, 125),),
        observed_at + datetime.timedelta(minutes=2),
    )
    assert database.get_vault_prices("1").iloc[0]["source"] == "fund_net_values"


def test_history_gate_handles_empty_terminal_refresh_and_missing(database: ApexMetricsDatabase) -> None:
    """Gate incremental, terminal, forced and missing history generations."""
    first = datetime.datetime(2026, 7, 23, 12)
    interval = datetime.timedelta(hours=24)
    database.apply_ranking((_vault("1"), _vault("2")), first, manage_disappearance=True)
    assert database.select_history_candidates({"1", "2"}, first, mode="incremental", refresh_interval=interval, include_missing=True) == ("1", "2")

    database.apply_history_success("1", (), first + datetime.timedelta(minutes=1))
    assert database.select_history_candidates({"1", "2"}, first + datetime.timedelta(hours=1), mode="incremental", refresh_interval=interval, include_missing=True) == ("2",)
    assert database.select_history_candidates({"1", "2"}, first + datetime.timedelta(hours=25), mode="incremental", refresh_interval=interval, include_missing=True) == ("1", "2")

    terminal_at = first + datetime.timedelta(hours=26)
    database.apply_ranking((_vault("1", status="VAULT_FINISHED"), _vault("2")), terminal_at, manage_disappearance=True)
    database.apply_history_success("1", (), terminal_at + datetime.timedelta(minutes=1))
    assert database.select_history_candidates({"1", "2"}, terminal_at + datetime.timedelta(minutes=2), mode="incremental", refresh_interval=interval, include_missing=True) == ("1", "2")
    database.apply_history_success("1", (ApexHistoryPoint(terminal_at, 1, 100),), terminal_at + datetime.timedelta(minutes=3))
    final_sync_at = database.get_history_sync().set_index("vault_id").loc["1", "final_history_sync_at"]
    assert database.select_history_candidates({"1", "2"}, terminal_at + datetime.timedelta(minutes=4), mode="incremental", refresh_interval=interval, include_missing=True) == ("2",)
    assert database.select_history_candidates({"1", "2"}, terminal_at + datetime.timedelta(minutes=4), mode="refresh", refresh_interval=interval, include_missing=True) == ("1", "2")
    database.apply_history_success("1", (ApexHistoryPoint(terminal_at, 1.1, 110),), terminal_at + datetime.timedelta(minutes=5))
    assert database.get_history_sync().set_index("vault_id").loc["1", "final_history_sync_at"] == final_sync_at

    missing_at = terminal_at + datetime.timedelta(hours=1)
    database.apply_ranking((_vault("1", status="VAULT_FINISHED"),), missing_at, manage_disappearance=True)
    assert "2" in database.select_history_candidates({"1"}, missing_at, mode="incremental", refresh_interval=interval, include_missing=True)
    database.apply_history_success("2", (ApexHistoryPoint(missing_at, 1, 100),), missing_at + datetime.timedelta(minutes=1))
    assert "2" not in database.select_history_candidates({"1"}, missing_at + datetime.timedelta(minutes=2), mode="incremental", refresh_interval=interval, include_missing=True)


def test_unchanged_terminal_ranking_is_suppressed(database: ApexMetricsDatabase) -> None:
    """Avoid repeated ranking rows for an unchanged terminal vault."""
    first = datetime.datetime(2026, 7, 23, 12)
    database.apply_ranking((_vault("1", status="VAULT_FINISHED"),), first, manage_disappearance=True)
    database.apply_ranking((_vault("1", status="VAULT_FINISHED"),), first + datetime.timedelta(hours=1), manage_disappearance=True)
    assert len(database.get_vault_prices("1")) == 1


@pytest.mark.parametrize("deposit_fee", (0.0, None))
def test_terminal_vault_with_verified_configuration_skips_refresh(database: ApexMetricsDatabase, deposit_fee: Percent | None) -> None:
    """Refresh terminal rows until a lockup and valid profile have been read.

    Intentionally unknown subscription-fee units remain unknown in metadata,
    but do not cause a finished vault's immutable profile to be read forever.

    :param database:
        Isolated file-backed ApeX database.
    :param deposit_fee:
        Verified zero or an intentionally unknown subscription fee.
    :return:
        None.
    """
    observed_at = datetime.datetime(2026, 7, 23, 12)
    terminal_vault = _vault("1", status="VAULT_FINISHED")
    database.apply_ranking(
        (terminal_vault,),
        observed_at,
        manage_disappearance=True,
        redemption_delays={"1": datetime.timedelta(days=1)},
    )
    assert database.select_configuration_candidates((terminal_vault,), set()) == ("1",)
    database.apply_ranking(
        (terminal_vault,),
        observed_at,
        manage_disappearance=True,
        fee_data={"1": FeeData(fee_mode=VaultFeeMode.externalised, management=0.0, performance=0.1, deposit=deposit_fee, withdraw=0.0)},
    )
    assert database.select_configuration_candidates((terminal_vault,), set()) == ()
    assert database.select_configuration_candidates((_vault("2"),), set()) == ("2",)
    assert database.select_configuration_candidates((_vault("10000"),), {"10000"}) == ()


def test_run_scan_validates_target_before_mutation(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Reject missing target IDs before any database mutation."""
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"),))
    with pytest.raises(ValueError, match="absent"):
        run_scan(_session_pool_mock(), database, vault_ids=("missing",), history_mode="none")
    assert database.get_vault_metadata().empty


def test_run_scan_rejects_empty_all_vault_snapshot(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Refuse to mark a populated database missing after an empty snapshot."""
    observed_at = datetime.datetime(2026, 7, 23, 12)
    database.apply_ranking((_vault("1"),), observed_at, manage_disappearance=True)
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: ())
    with pytest.raises(ApexAPIError, match="empty all-vault snapshot"):
        run_scan(_session_pool_mock(), database, history_mode="none")
    metadata = database.get_vault_metadata().iloc[0]
    assert pd.isna(metadata["missing_since"])
    assert len(database.get_vault_prices("1")) == 1


def test_run_scan_includes_official_liquidity_provider_vaults(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Persist official vaults and use their batch-only history endpoint."""
    official = _vault("10000", nav=1.042)
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"),))
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_official_vaults", lambda *args, **kwargs: (official,))
    batch_calls: list[tuple[str, ...]] = []

    def fetch_batch(_pool: object, vault_ids: tuple[str, ...], *, operation_timeout: float) -> dict[str, tuple[ApexHistoryPoint, ...]]:
        del operation_timeout
        batch_calls.append(vault_ids)
        return {"10000": (ApexHistoryPoint(datetime.datetime(2026, 7, 23, 11), 1.04, 104.0),)}

    monkeypatch.setattr("eth_defi.apex.metrics.fetch_official_vault_histories", fetch_batch)
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_vault_history", lambda *args, **kwargs: ())
    result = run_scan(_session_pool_mock(), database, history_mode="refresh", max_workers=1)

    assert result.discovered_vaults == 2
    assert result.selected_vaults == 2
    assert result.successful_histories == 2
    assert batch_calls == [("10000",)]
    assert set(database.get_vault_metadata()["vault_id"]) == {"1", "10000"}
    official_prices = database.get_vault_prices("10000")
    assert official_prices.iloc[0]["source"] == "fund_net_values"
    source_endpoint = database.con.execute("SELECT source_endpoint FROM perp_vault_account_observations WHERE vault_id = '10000'").fetchone()[0]
    assert source_endpoint == "GET /api/v3/vault/official-vaults"


def test_run_scan_ranking_failure_leaves_database_untouched(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Propagate a ranking failure before mutating any database table."""

    def fail(*_args: object, **_kwargs: object) -> tuple[ApexVaultSummary, ...]:
        message = "ranking unavailable"
        raise ApexAPIError(message)

    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", fail)
    with pytest.raises(ApexAPIError, match="ranking unavailable"):
        run_scan(_session_pool_mock(), database, history_mode="none")
    assert database.get_vault_metadata().empty
    assert database.get_vault_prices().empty


def test_run_scan_records_history_write_failure_and_continues(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Keep the failed vault due and commit the next vault's history."""
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"), _vault("2")))
    point = ApexHistoryPoint(datetime.datetime(2026, 7, 23, 11), 1.25, 125)
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_vault_history", lambda *args, **kwargs: (point,))
    apply_history_success = database.apply_history_success
    error = "INTERNAL Error: Attempted to access index 0 within vector of size 0"

    def fail_first_write(vault_id: str, points: tuple[ApexHistoryPoint, ...], attempted_at: datetime.datetime) -> None:
        if vault_id == "1":
            raise duckdb.InternalException(error)
        apply_history_success(vault_id, points, attempted_at)

    monkeypatch.setattr(database, "apply_history_success", fail_first_write)

    result = run_scan(_session_pool_mock(), database, max_workers=1)

    assert result.successful_histories == 1
    assert result.failed_histories == 1
    assert database.get_history_sync().set_index("vault_id").loc["1", "latest_error_text"] == error
    prices = database.get_vault_prices("2")
    assert prices.loc[prices["source"] == "fund_net_values", "share_price"].to_list() == [pytest.approx(1.25)]
    assert database.select_history_candidates(
        {"1", "2"},
        result.observed_at,
        mode="incremental",
        refresh_interval=datetime.timedelta(hours=4),
        include_missing=False,
    ) == ("1",)


def test_run_scan_records_each_nonterminal_invocation(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Record actual timestamps for every non-terminal scan invocation."""
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"),))
    times = iter((datetime.datetime(2026, 7, 23, 12), datetime.datetime(2026, 7, 23, 12, 30)))
    monkeypatch.setattr("eth_defi.apex.metrics.native_datetime_utc_now", lambda: next(times))
    run_scan(_session_pool_mock(), database, history_mode="none")
    run_scan(_session_pool_mock(), database, history_mode="none")
    assert len(database.get_vault_prices("1")) == 2


def test_run_scan_ingests_public_redemption_delay(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Store the exact configuration delay alongside a ranking observation."""
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"),))
    monkeypatch.setattr(
        "eth_defi.apex.metrics.fetch_vault_configuration",
        lambda *_args, **_kwargs: ApexVaultConfiguration(datetime.timedelta(days=1)),
    )
    run_scan(_session_pool_mock(), database, history_mode="none")
    metadata = database.get_vault_metadata().set_index("vault_id")
    assert metadata.loc["1", "redemption_delay"] == datetime.timedelta(days=1)
    assert metadata.loc["1", "performance_fee"] == pytest.approx(0.1)
    assert metadata.loc["1", "deposit_fee"] == 0.0


def test_run_scan_retains_delay_after_configuration_error(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """Persist the public delay and retain it when a later read fails."""
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"),))
    configuration_calls = 0

    def fetch_configuration(*_args: object, **_kwargs: object) -> ApexVaultConfiguration:
        nonlocal configuration_calls
        configuration_calls += 1
        if configuration_calls == 2:
            message = "configuration unavailable"
            raise ApexAPIError(message)
        return ApexVaultConfiguration(datetime.timedelta(days=1))

    monkeypatch.setattr("eth_defi.apex.metrics.fetch_vault_configuration", fetch_configuration)
    session_pool = _session_pool_mock()
    run_scan(session_pool, database, history_mode="none")
    assert database.get_vault_metadata().set_index("vault_id").loc["1", "redemption_delay"] == datetime.timedelta(days=1)
    monkeypatch.setattr(
        "eth_defi.apex.metrics.fetch_vault_fees",
        lambda *args, **kwargs: FeeData(fee_mode=VaultFeeMode.externalised, management=0.0, performance=0.05, deposit=0.0, withdraw=0.0),
    )
    with caplog.at_level(logging.WARNING, logger="eth_defi.apex.metrics"):
        run_scan(session_pool, database, history_mode="none")
    metadata = database.get_vault_metadata().set_index("vault_id")
    assert metadata.loc["1", "redemption_delay"] == datetime.timedelta(days=1)
    assert metadata.loc["1", "performance_fee"] == pytest.approx(0.05)
    assert "Could not fetch ApeX redemption delay for 1: configuration unavailable" in caplog.messages


def test_run_scan_retains_fees_after_profile_error(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """Retain verified fees independently when the next profile read fails.

    The source's existing ranking placeholder must not erase the actual
    profile fee, and a failed fee read must not prevent a new lockup value.

    :param database:
        Isolated file-backed ApeX database.
    :param monkeypatch:
        Fixture replacing the public reads.
    :param caplog:
        Fixture capturing the deferred profile warning.
    :return:
        None.
    """
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"),))
    run_scan(_session_pool_mock(), database, history_mode="none")
    prices_before = len(database.get_vault_prices())
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_vault_fees", Mock(side_effect=ApexAPIError("profile unavailable")))
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_vault_configuration", lambda *args, **kwargs: ApexVaultConfiguration(datetime.timedelta(days=2)))
    with caplog.at_level(logging.WARNING, logger="eth_defi.apex.metrics"):
        run_scan(_session_pool_mock(), database, history_mode="none")
    row = database.get_vault_metadata().iloc[0]
    assert row["performance_fee"] == pytest.approx(0.1)
    assert row["deposit_fee"] == 0.0
    assert row["redemption_delay"] == datetime.timedelta(days=2)
    assert len(database.get_vault_prices()) == prices_before + 1
    assert "Could not fetch ApeX vault fees for 1: profile unavailable" in caplog.messages


def test_run_scan_unknown_subscription_fee_replaces_old_zero(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Stop publishing net returns when a successful profile loses fee certainty.

    A non-zero subscription fee with unverified units is a source change,
    rather than a network failure. Retaining the previous zero would make the
    exported investor return misleading.

    :param database:
        Isolated file-backed ApeX database.
    :param monkeypatch:
        Fixture replacing the public reads.
    :return:
        None.
    """
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"),))
    run_scan(_session_pool_mock(), database, history_mode="none")
    monkeypatch.setattr(
        "eth_defi.apex.metrics.fetch_vault_fees",
        lambda *args, **kwargs: FeeData(fee_mode=VaultFeeMode.externalised, management=0.0, performance=0.05, deposit=None, withdraw=0.0),
    )
    run_scan(_session_pool_mock(), database, history_mode="none")
    row = database.get_vault_metadata().iloc[0]
    assert row["performance_fee"] == pytest.approx(0.05)
    assert pd.isna(row["deposit_fee"])


def test_run_scan_closes_worker_sessions_after_each_fetch_phase(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Release completed joblib worker sessions after every fetch phase."""
    session_pool = _session_pool_mock()
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"),))
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_vault_history", lambda *args, **kwargs: ())
    run_scan(session_pool, database, history_mode="refresh", max_workers=2)
    run_scan(session_pool, database, history_mode="refresh", max_workers=2)
    assert session_pool.close_worker_sessions.call_count == 4


def test_run_scan_waits_for_workers_before_exception_cleanup(database: ApexMetricsDatabase, monkeypatch: MonkeyPatch) -> None:
    """Do not close sibling sessions while an exceptional worker is unwinding."""
    sibling_started = threading.Event()
    sibling_finished = threading.Event()

    def fetch_history(_pool: object, vault_id: str, *, operation_timeout: float) -> tuple[ApexHistoryPoint, ...]:
        del operation_timeout
        if vault_id == "1":
            assert sibling_started.wait(timeout=1)
            message = "injected worker failure"
            raise RuntimeError(message)
        sibling_started.set()
        time.sleep(0.1)
        sibling_finished.set()
        return ()

    session_pool = create_apex_session_pool(requests_per_second=1000, pool_maxsize=2, retries=0)
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_stabilised_vaults", lambda *args, **kwargs: (_vault("1"), _vault("2")))
    monkeypatch.setattr(
        "eth_defi.apex.metrics.fetch_vault_configuration",
        lambda *_args, **_kwargs: ApexVaultConfiguration(datetime.timedelta(days=1)),
    )
    monkeypatch.setattr("eth_defi.apex.metrics.fetch_vault_history", fetch_history)
    try:
        with pytest.raises(RuntimeError, match="injected worker failure"):
            run_scan(session_pool, database, history_mode="refresh", max_workers=2)
        assert sibling_finished.is_set()
    finally:
        session_pool.close()
