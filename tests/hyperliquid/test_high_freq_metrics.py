"""Integration test: high-frequency Hyperliquid vault metrics pipeline.

Tests the HF pipeline end-to-end:

1. Create HF database and scan a real vault
2. Verify DuckDB has timestamp-precision rows
3. Verify resume: scan twice with/without cutoff, confirm overlap upsert
4. Verify lifecycle: tombstone and disappeared vault handling
5. Verify Phase 1 proxy fix: _make_request() routes through post_info()
6. Verify DuckDB cursor-per-call avoids the shared-connection thread race

Requires network access to the Hyperliquid API for scans; the
concurrency regression test is offline and uses synthetic rows only.
"""

import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd
import pytest
import requests
from joblib import Parallel, delayed

from eth_defi.compat import native_datetime_utc_now
from eth_defi.hyperliquid.deposit import fetch_vault_deposits
from eth_defi.hyperliquid.high_freq_metrics import (
    HyperliquidHighFreqMetricsDatabase,
    HyperliquidHighFreqPriceRow,
    fetch_and_store_vault_high_freq,
    run_high_freq_scan,
)
from eth_defi.hyperliquid.session import HyperliquidSession, create_hyperliquid_session
from eth_defi.hyperliquid.vault import HyperliquidVault, PortfolioHistory, VaultSummary, fetch_all_vaults
from eth_defi.hyperliquid.vault_metrics_db import HyperliquidScanCoverage


def test_high_freq_scan_collects_perp_vault_observations(tmp_path) -> None:
    """Ensure the production HF path writes shared position observations.

    Production selects ``HYPERCORE_MODE=high_freq``. The collector must run in
    that path, rather than only in the inactive daily compatibility scanner.

    :param tmp_path:
        Temporary DuckDB database location supplied by pytest.
    """
    summary = VaultSummary(
        name="Test vault",
        vault_address="0x0000000000000000000000000000000000000001",
        leader="0x0000000000000000000000000000000000000002",
        tvl=Decimal("10000"),
        is_closed=False,
        relationship_type="normal",
    )
    session = SimpleNamespace(proxy_enabled=False)

    def clone_for_worker(proxy_start_index: int) -> SimpleNamespace:
        """Return the single fake session used by this one-worker test."""
        assert proxy_start_index == 0
        return session

    session.clone_for_worker = clone_for_worker
    db_path = tmp_path / "hf-perp-observations.duckdb"

    with (
        patch("eth_defi.hyperliquid.high_freq_metrics.fetch_all_vaults", return_value=[summary]),
        patch("eth_defi.hyperliquid.high_freq_metrics.fetch_and_store_vault_high_freq", return_value=True),
        patch("eth_defi.hyperliquid.high_freq_metrics.collect_hyperliquid_vault_observations", return_value=1) as collect,
    ):
        db = run_high_freq_scan(
            session,
            db_path=db_path,
            max_workers=1,
            min_tvl=0,
            flow_backfill_days=0,
        )

    try:
        collect.assert_called_once_with(
            session,
            db.con,
            [summary],
            max_workers=1,
            timeout=30.0,
            time_budget=None,
        )
        assert db.scan_coverage == HyperliquidScanCoverage(attempted=1, successful=1)
    finally:
        db.close()


def test_high_freq_scan_stops_at_time_budget(tmp_path) -> None:
    """An expired time budget ends both phases and reports unread vaults.

    The scan shares its hourly tick with all other chains, so an API outage
    must not hold it up. Saving still runs, and the caller sees from the
    coverage that the scan failed.
    """
    summaries = [
        VaultSummary(
            name=f"Test vault {index}",
            vault_address=f"0x{index:040x}",
            leader="0x00000000000000000000000000000000000000ff",
            tvl=Decimal("10000"),
            is_closed=False,
            relationship_type="normal",
        )
        for index in range(1, 4)
    ]
    session = create_hyperliquid_session(rate_limit_db_path=tmp_path / "rate-limit.sqlite")
    expired = datetime.timedelta(0)

    with (
        patch("eth_defi.hyperliquid.high_freq_metrics.fetch_all_vaults", return_value=summaries),
        patch.object(HyperliquidSession, "post_info") as post_info,
    ):
        db = run_high_freq_scan(
            session,
            db_path=tmp_path / "hf.duckdb",
            max_workers=2,
            min_tvl=0,
            details_time_budget=expired,
            positions_time_budget=expired,
        )

    try:
        post_info.assert_not_called()
        assert db.scan_coverage == HyperliquidScanCoverage(attempted=3, successful=0)
        assert db.con.execute("SELECT count(*) FROM perp_vault_account_observations").fetchone()[0] == 0
    finally:
        db.close()


def test_deposit_pagination_stops_when_api_repeats_a_page() -> None:
    """An API that ignores the end time must not keep the reader looping."""
    page = [{"time": 1_700_000_000_000 + i, "hash": "0x00", "delta": {"type": "deposit", "usdc": "1"}} for i in range(2000)]
    session = SimpleNamespace(post_info=Mock(return_value=SimpleNamespace(raise_for_status=lambda: None, json=lambda: page)))

    with pytest.raises(ValueError, match="do not advance"):
        list(fetch_vault_deposits(session, "0x0000000000000000000000000000000000000001", start_time=datetime.datetime(2023, 11, 1), end_time=datetime.datetime(2023, 12, 1)))

    assert session.post_info.call_count == 2


def test_failed_reads_keep_stored_flows_and_refresh_tvl(tmp_path) -> None:
    """A failed request must not replace good data with zeroes or old values.

    1. Scan a vault with a deposit and store its daily flow
    2. Scan again while the deposit history fails, and check the stored flow
    3. Scan again while the vault details fail, and check that TVL still follows the bulk listing
    """
    address = "0x0000000000000000000000000000000000000001"
    now = native_datetime_utc_now()
    yesterday = datetime.datetime.combine(now.date() - datetime.timedelta(days=1), datetime.time(12))
    points = [(yesterday - datetime.timedelta(days=1), Decimal(10_000)), (yesterday, Decimal(10_100))]
    history = PortfolioHistory(period="allTime", account_value_history=points, pnl_history=[(points[0][0], Decimal(0)), (points[1][0], Decimal(100))], volume=Decimal(0))
    info = SimpleNamespace(
        name="Test vault",
        leader="0x00000000000000000000000000000000000000ff",
        description="",
        is_closed=False,
        allow_deposits=True,
        relationship_type="normal",
        create_time=None,
        commission_rate=None,
        leader_fraction=None,
        leader_commission=None,
        max_distributable=None,
        max_withdrawable=None,
        followers=[],
        portfolio={"allTime": history},
    )

    def scan(tvl: int, *, details: object = info, deposits: object = None) -> HyperliquidHighFreqMetricsDatabase:
        """Run one scan with the given API results."""
        summary = VaultSummary(name="Test vault", vault_address=address, leader=info.leader, tvl=Decimal(tvl), is_closed=False, relationship_type="normal")
        with (
            patch("eth_defi.hyperliquid.high_freq_metrics.fetch_all_vaults", return_value=[summary]),
            patch("eth_defi.hyperliquid.high_freq_metrics.fetch_vault_deposits", side_effect=deposits, return_value=[]),
            patch("eth_defi.hyperliquid.high_freq_metrics.aggregate_daily_flows", return_value={yesterday.date(): (1, 0, 500.0, 0.0)}),
            patch("eth_defi.hyperliquid.high_freq_metrics.collect_hyperliquid_vault_observations", return_value=0),
            patch.object(HyperliquidHighFreqMetricsDatabase, "fetch_vault_metadata", return_value=details),
        ):
            return run_high_freq_scan(SimpleNamespace(proxy_enabled=False, clone_for_worker=lambda **_: SimpleNamespace()), db_path=tmp_path / "hf.duckdb", max_workers=1, min_tvl=0)

    def read(db: HyperliquidHighFreqMetricsDatabase) -> tuple[float, float]:
        """Return the latest stored daily deposits and the vault TVL, then close the database."""
        try:
            deposit = db.con.execute("SELECT deposit_usd FROM vault_high_freq_prices ORDER BY timestamp DESC LIMIT 1").fetchone()[0]
            return deposit, db.con.execute("SELECT tvl FROM vault_metadata").fetchone()[0]
        finally:
            db.close()

    # 1. Scan a vault with a deposit and store its daily flow
    assert read(scan(10_100)) == pytest.approx((500, 10_100))
    # 2. Scan again while the deposit history fails, and check the stored flow
    assert read(scan(10_100, deposits=requests.Timeout("slow"))) == pytest.approx((500, 10_100))
    # 3. Scan again while the vault details fail, and check that TVL still follows the bulk listing
    assert read(scan(12_000, details=None)) == pytest.approx((500, 12_000))


@pytest.mark.timeout(180)
def test_high_freq_metrics_scan_and_resume(tmp_path):
    """Scan a vault in HF mode, then rescan to verify resume and overlap.

    1. Create HF database and scan a vault with a cutoff timestamp
    2. Verify DuckDB has timestamp-precision rows (not date)
    3. Rescan without cutoff — verify new rows added beyond cutoff
    4. Verify overlapping timestamps have identical share prices (COALESCE)
    5. Verify written_at and leader metrics columns are present
    """
    duckdb_path = tmp_path / "hf-metrics.duckdb"
    vault_address = "0x3df9769bbbb335340872f01d8157c779d73c6ed0"

    session = create_hyperliquid_session()

    # 1. Find the vault in the bulk listing
    all_vaults = list(fetch_all_vaults(session))
    target_summary = None
    for s in all_vaults:
        if s.vault_address.lower() == vault_address.lower():
            target_summary = s
            break

    assert target_summary is not None, f"Vault {vault_address} not found in bulk listing"

    # 2. First scan with cutoff
    cutoff = datetime.datetime(2025, 12, 15, 0, 0, 0)

    db = HyperliquidHighFreqMetricsDatabase(duckdb_path)
    try:
        result = fetch_and_store_vault_high_freq(
            session,
            db,
            target_summary,
            cutoff_timestamp=cutoff,
            flow_backfill_days=0,
        )
        assert result, "First scan: failed to fetch and store vault"
        db.save()

        # 3. Verify timestamp precision
        first_df = db.get_vault_high_freq_prices(vault_address)
        assert len(first_df) > 0, "First scan produced no data"
        assert "timestamp" in first_df.columns, "Expected timestamp column, not date"

        first_last_ts = db.get_vault_last_timestamp(vault_address)
        assert first_last_ts is not None
        assert first_last_ts <= cutoff, f"First scan stored data beyond cutoff: {first_last_ts}"

        first_prices = dict(zip(first_df["timestamp"], first_df["share_price"]))
        first_count = len(first_df)

        # 4. Second scan without cutoff — should add data beyond cutoff
        result = fetch_and_store_vault_high_freq(
            session,
            db,
            target_summary,
            cutoff_timestamp=None,
            flow_backfill_days=0,
        )
        assert result, "Second scan: failed to fetch and store vault"
        db.save()

        second_df = db.get_vault_high_freq_prices(vault_address)
        second_count = len(second_df)
        second_last_ts = db.get_vault_last_timestamp(vault_address)

        assert second_count > first_count, f"Second scan did not add data: first={first_count}, second={second_count}"
        assert second_last_ts > cutoff, f"Second scan did not extend beyond cutoff: {second_last_ts}"

        # 5. Overlapping timestamps should have identical share prices
        second_prices = dict(zip(second_df["timestamp"], second_df["share_price"]))
        for ts, first_price in first_prices.items():
            second_price = second_prices.get(ts)
            assert second_price is not None, f"Timestamp {ts} missing in second run"
            assert first_price == pytest.approx(second_price, rel=1e-10), f"Share price mismatch at {ts}"

        # 6. Verify columns
        assert "leader_fraction" in second_df.columns
        assert "leader_commission" in second_df.columns
        assert "written_at" in second_df.columns
        assert second_df["written_at"].notna().all()

    finally:
        db.close()


@pytest.mark.timeout(30)
def test_high_freq_lifecycle(tmp_path):
    """Verify tombstone and disappeared vault handling.

    1. Create HF database with synthetic vault data
    2. Call mark_vaults_disappeared() with empty known set
    3. Verify tombstone row was written with timestamp key
    4. Verify tombstone carries forward share_price
    """
    duckdb_path = tmp_path / "hf-lifecycle.duckdb"
    db = HyperliquidHighFreqMetricsDatabase(duckdb_path)

    try:
        # 1. Insert synthetic metadata and price row
        db.upsert_vault_metadata(
            vault_address="0xdeadbeef",
            name="Test Vault",
            leader="0xleader",
            description=None,
            is_closed=False,
            relationship_type="normal",
            create_time=None,
            commission_rate=None,
            follower_count=10,
            tvl=50000.0,
            apr=0.05,
        )

        now = native_datetime_utc_now()
        price_row = HyperliquidHighFreqPriceRow(
            vault_address="0xdeadbeef",
            timestamp=now - datetime.timedelta(hours=8),
            share_price=1.25,
            tvl=50000.0,
            cumulative_pnl=5000.0,
            data_source="api",
            written_at=now - datetime.timedelta(hours=8),
        )
        db.upsert_high_freq_prices([price_row])
        db.save()

        # 2. Mark vault as disappeared (empty known set)
        db.mark_vaults_disappeared(known_addresses=set())

        # 3. Verify tombstone row was written
        prices_df = db.get_vault_high_freq_prices("0xdeadbeef")
        assert len(prices_df) == 2, f"Expected 2 rows (original + tombstone), got {len(prices_df)}"

        tombstone = prices_df[prices_df["data_source"] == "tombstone"]
        assert len(tombstone) == 1, "Expected exactly 1 tombstone row"

        # 4. Verify tombstone carries forward share_price and has tvl=0
        assert tombstone.iloc[0]["share_price"] == pytest.approx(1.25)
        assert tombstone.iloc[0]["tvl"] == pytest.approx(0.0)
        assert tombstone.iloc[0]["cumulative_pnl"] == pytest.approx(5000.0)

    finally:
        db.close()


def test_high_freq_resume_uses_persisted_anchor_for_shifted_timestamps(tmp_path) -> None:
    """HF return uses the persisted anchor when the API window timestamps shift.

    The reconstructed curve has observations either side of the last persisted
    timestamp, but none exactly at it. Its scale is interpolated to the anchor;
    the first appended row must calculate its return from that anchor rather
    than the older stored observation.
    """
    vault_address = "0x0000000000000000000000000000000000000001"
    anchor_timestamp = datetime.datetime(2026, 1, 1, 11)
    db = HyperliquidHighFreqMetricsDatabase(tmp_path / "hf-resume.duckdb")
    db.upsert_high_freq_prices(
        [
            HyperliquidHighFreqPriceRow(vault_address, anchor_timestamp - datetime.timedelta(hours=1), 1.0, 100.0, 0.0),
            HyperliquidHighFreqPriceRow(vault_address, anchor_timestamp, 1.1, 110.0, 10.0),
        ]
    )

    summary = VaultSummary(
        name="Test vault",
        vault_address=vault_address,
        leader="0x0000000000000000000000000000000000000002",
        tvl=Decimal("120"),
        is_closed=False,
        relationship_type="normal",
    )
    all_time = PortfolioHistory(
        period="allTime",
        account_value_history=[(anchor_timestamp - datetime.timedelta(hours=1), Decimal("100")), (anchor_timestamp, Decimal("110"))],
        pnl_history=[(anchor_timestamp - datetime.timedelta(hours=1), Decimal("0")), (anchor_timestamp, Decimal("10"))],
        volume=Decimal("0"),
    )
    info = SimpleNamespace(
        name=summary.name,
        leader=summary.leader,
        description="",
        followers=[],
        portfolio={"allTime": all_time},
        commission_rate=None,
        leader_fraction=None,
        leader_commission=None,
        is_closed=False,
        allow_deposits=True,
        relationship_type="normal",
    )
    reconstructed_curve = pd.DataFrame(
        {
            "share_price": [1.0, 1.2],
            "total_assets": [100.0, 120.0],
            "cumulative_pnl": [0.0, 20.0],
            "pnl_update": [0.0, 20.0],
            "epoch_reset": [False, False],
        },
        index=pd.to_datetime([anchor_timestamp - datetime.timedelta(hours=1), anchor_timestamp + datetime.timedelta(hours=1)]),
    )

    try:
        with (
            patch.object(HyperliquidVault, "fetch_metadata", return_value=info),
            patch(
                "eth_defi.hyperliquid.high_freq_metrics.portfolio_to_combined_dataframe",
                return_value=reconstructed_curve,
            ),
        ):
            assert fetch_and_store_vault_high_freq(object(), db, summary, flow_backfill_days=0)

        prices = db.get_vault_high_freq_prices(vault_address)
        appended = prices.iloc[-1]
        expected_share_price = 1.2 * 1.1 / (1.0 * 1.2) ** 0.5
        assert appended["share_price"] == pytest.approx(expected_share_price)
        assert appended["daily_return"] == pytest.approx((expected_share_price - 1.1) / 1.1)
    finally:
        db.close()


def test_high_freq_resume_after_zero_price_lifecycle_boundary(tmp_path) -> None:
    """A terminal zero price must not abort a later HF scan."""
    vault_address = "0x0000000000000000000000000000000000000001"
    anchor_timestamp = datetime.datetime(2026, 1, 1, 11)
    db = HyperliquidHighFreqMetricsDatabase(tmp_path / "hf-zero-anchor.duckdb")
    db.upsert_high_freq_prices([HyperliquidHighFreqPriceRow(vault_address, anchor_timestamp, 0.0, 0.0, -100.0, daily_return=-1.0)])

    summary = VaultSummary(
        name="Recapitalised test vault",
        vault_address=vault_address,
        leader="0x0000000000000000000000000000000000000002",
        tvl=Decimal("100"),
        is_closed=False,
        relationship_type="normal",
    )
    all_time = PortfolioHistory(
        period="allTime",
        account_value_history=[(anchor_timestamp, Decimal("0")), (anchor_timestamp + datetime.timedelta(hours=1), Decimal("100"))],
        pnl_history=[(anchor_timestamp, Decimal("-100")), (anchor_timestamp + datetime.timedelta(hours=1), Decimal("-100"))],
        volume=Decimal("0"),
    )
    info = SimpleNamespace(
        name=summary.name,
        leader=summary.leader,
        description="",
        followers=[],
        portfolio={"allTime": all_time},
        commission_rate=None,
        leader_fraction=None,
        leader_commission=None,
        is_closed=False,
        allow_deposits=True,
        relationship_type="normal",
    )
    reconstructed_curve = pd.DataFrame(
        {
            "share_price": [0.0, 1.0],
            "total_assets": [0.0, 100.0],
            "cumulative_pnl": [-100.0, -100.0],
            "pnl_update": [0.0, 0.0],
            "epoch_reset": [False, True],
        },
        index=pd.to_datetime([anchor_timestamp, anchor_timestamp + datetime.timedelta(hours=1)]),
    )

    try:
        with (
            patch.object(HyperliquidVault, "fetch_metadata", return_value=info),
            patch(
                "eth_defi.hyperliquid.high_freq_metrics.portfolio_to_combined_dataframe",
                return_value=reconstructed_curve,
            ),
        ):
            assert fetch_and_store_vault_high_freq(object(), db, summary, flow_backfill_days=0)

        prices = db.get_vault_high_freq_prices(vault_address)
        assert prices["share_price"].tolist() == pytest.approx([0.0, 1.0])
        assert prices.iloc[0]["daily_return"] == pytest.approx(-1.0)
        assert prices.iloc[-1]["daily_return"] == pytest.approx(0.0)
        assert bool(prices.iloc[-1]["epoch_reset"])
    finally:
        db.close()


@pytest.mark.timeout(30)
def test_post_info_proxy_fix():
    """Verify _make_request() and fetch_vault_deposits() route through post_info().

    1. Create a session
    2. Patch session.post_info and call vault.fetch_info()
    3. Assert post_info was called (not raw post)
    """
    session = create_hyperliquid_session()

    # We mock post_info to return a valid-looking response
    import requests

    mock_response = requests.Response()
    mock_response.status_code = 200

    # Test _make_request via HyperliquidVault
    vault = HyperliquidVault(
        session=session,
        vault_address="0x3df9769bbbb335340872f01d8157c779d73c6ed0",
    )

    # Test _make_request via vault.fetch_metadata()
    with patch.object(session, "post_info", return_value=mock_response) as mock_post_info:
        mock_post_info.return_value._content = b'{"name": "test", "portfolio": [], "followers": []}'
        try:
            vault.fetch_metadata()
        except Exception:
            pass  # Response parsing may fail, but we only care that post_info was called
        assert mock_post_info.called, "_make_request() should call session.post_info(), not session.post()"

    # Test fetch_vault_deposits() also routes through post_info()
    mock_response_deposits = requests.Response()
    mock_response_deposits.status_code = 200
    mock_response_deposits._content = b"[]"

    with patch.object(session, "post_info", return_value=mock_response_deposits) as mock_post_info:
        try:
            list(
                fetch_vault_deposits(
                    session,
                    "0x3df9769bbbb335340872f01d8157c779d73c6ed0",
                    start_time=datetime.datetime(2025, 1, 1),
                    end_time=datetime.datetime(2025, 1, 2),
                )
            )
        except Exception:
            pass
        assert mock_post_info.called, "fetch_vault_deposits() should call session.post_info(), not session.post()"


@pytest.mark.timeout(60)
def test_high_freq_concurrent_db_writes(tmp_path):
    """Regression: HF database must survive many concurrent worker threads.

    The HF scan orchestrator drives a shared ``HyperliquidHighFreqMetricsDatabase``
    from ``joblib.Parallel(backend="threading")``.  Before the cursor-per-call
    fix, multiple threads calling ``execute(...).fetchone()`` on the same
    underlying DuckDB connection would clobber each other's result sets and
    raise ``Invalid Input Error: No open result set``.

    This test reproduces that workload offline with synthetic rows and
    asserts that the full upsert + read cycle completes cleanly and the
    data ends up on disc.

    1. Open a fresh HF database in a temp dir
    2. Fire many worker threads that each: upsert metadata, read
       ``get_vault_last_timestamp``, upsert a batch of price rows, and
       read ``get_vault_high_freq_prices``
    3. Assert no exception was raised and the row counts match
    """
    duckdb_path = tmp_path / "hf-concurrent.duckdb"
    db = HyperliquidHighFreqMetricsDatabase(duckdb_path)

    num_vaults = 40
    rows_per_vault = 20
    base_time = datetime.datetime(2026, 1, 1, 0, 0, 0)

    def _worker(vault_index: int) -> int:
        # Distinct address per worker so upserts don't collide.
        vault_address = f"0x{vault_index:040x}"

        # Metadata write — uses self.con.cursor() under the fix.
        db.upsert_vault_metadata(
            vault_address=vault_address,
            name=f"Vault {vault_index}",
            leader="0x0000000000000000000000000000000000000001",
            description=None,
            is_closed=False,
            relationship_type="normal",
            create_time=None,
            commission_rate=None,
            follower_count=1,
            tvl=1000.0,
            apr=0.1,
        )

        # Read: this was the hot spot for the race.
        last_ts = db.get_vault_last_timestamp(vault_address)
        assert last_ts is None, f"Fresh vault {vault_index} should have no rows"

        # Bulk upsert of synthetic HF rows.
        rows = [
            HyperliquidHighFreqPriceRow(
                vault_address=vault_address,
                timestamp=base_time + datetime.timedelta(hours=i),
                share_price=1.0 + 0.001 * i,
                tvl=1000.0 + i,
                cumulative_pnl=float(i),
                data_source="api",
                written_at=base_time,
            )
            for i in range(rows_per_vault)
        ]
        db.upsert_high_freq_prices(rows)

        # Another read that hits the same connection.
        df = db.get_vault_high_freq_prices(vault_address)
        return len(df)

    try:
        # Match the scan orchestrator: threading backend, many workers.
        results = Parallel(n_jobs=16, backend="threading")(delayed(_worker)(i) for i in range(num_vaults))
        db.save()

        # Every worker must have seen its full batch.
        assert all(n == rows_per_vault for n in results), f"Row counts per worker: {results}"

        # And the aggregated totals on disc must match what we wrote.
        all_prices = db.get_all_high_freq_prices()
        assert len(all_prices) == num_vaults * rows_per_vault
        assert all_prices["vault_address"].nunique() == num_vaults
    finally:
        db.close()
