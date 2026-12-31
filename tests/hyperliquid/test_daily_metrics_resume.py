"""Integration test: Hyperliquid daily metrics scanner resumes correctly.

Scans a vault with a date cutoff, then re-scans without the cutoff,
and verifies that:
- Data from the first run is preserved
- New data beyond the cutoff is added
- Overlapping dates have identical share prices

Requires network access to the Hyperliquid API.
"""

import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from eth_defi.compat import native_datetime_utc_now
from eth_defi.hyperliquid.daily_metrics import (
    HyperliquidDailyMetricsDatabase,
    fetch_and_store_vault,
)
from eth_defi.hyperliquid.session import create_hyperliquid_session
from eth_defi.hyperliquid.vault import PortfolioHistory, VaultSummary, fetch_all_vaults


@pytest.mark.timeout(120)
def test_daily_metrics_resume(tmp_path):
    """Scan a vault with a date cutoff, then re-scan without cutoff — verify resume."""

    duckdb_path = tmp_path / "daily-metrics.duckdb"
    vault_address = "0x3df9769bbbb335340872f01d8157c779d73c6ed0"

    session = create_hyperliquid_session()

    # Find the vault in the bulk listing
    all_vaults = list(fetch_all_vaults(session))
    target_summary = None
    for s in all_vaults:
        if s.vault_address.lower() == vault_address.lower():
            target_summary = s
            break

    assert target_summary is not None, f"Vault {vault_address} not found in bulk listing"

    # First scan: store data up to cutoff only
    cutoff = datetime.date(2025, 12, 15)

    db = HyperliquidDailyMetricsDatabase(duckdb_path)
    try:
        result = fetch_and_store_vault(
            session,
            db,
            target_summary,
            cutoff_date=cutoff,
        )
        assert result, "First scan: failed to fetch and store vault"
        db.save()

        first_run_count = db.get_vault_daily_price_count(vault_address)
        first_run_last_date = db.get_vault_last_date(vault_address)

        assert first_run_count > 0, "First scan produced no data"
        assert first_run_last_date is not None
        assert first_run_last_date <= cutoff, f"First scan stored data beyond cutoff: last_date={first_run_last_date}, cutoff={cutoff}"

        # Read first run share prices for comparison
        first_run_df = db.get_vault_daily_prices(vault_address)
        first_run_prices = dict(zip(first_run_df["date"], first_run_df["share_price"]))

        # Second scan: no cutoff — should add data beyond the original cutoff
        result = fetch_and_store_vault(
            session,
            db,
            target_summary,
            cutoff_date=None,
        )
        assert result, "Second scan: failed to fetch and store vault"
        db.save()

        second_run_count = db.get_vault_daily_price_count(vault_address)
        second_run_last_date = db.get_vault_last_date(vault_address)

        assert second_run_count > first_run_count, f"Second scan did not add data: first={first_run_count}, second={second_run_count}"
        assert second_run_last_date > cutoff, f"Second scan did not extend beyond cutoff: last_date={second_run_last_date}"

        # Verify data integrity: overlapping dates should have identical share prices
        second_run_df = db.get_vault_daily_prices(vault_address)
        second_run_prices = dict(zip(second_run_df["date"], second_run_df["share_price"]))

        for date_val, first_price in first_run_prices.items():
            second_price = second_run_prices.get(date_val)
            assert second_price is not None, f"Date {date_val} missing in second run"
            assert first_price == pytest.approx(second_price, rel=1e-10), f"Share price mismatch at {date_val}: first={first_price}, second={second_price}"

        # Verify dates are in ascending order (no duplicates or reversals)
        dates = sorted(second_run_df["date"].tolist())
        for i in range(1, len(dates)):
            assert dates[i] > dates[i - 1], f"Date not ascending: {dates[i - 1]} >= {dates[i]}"

        # Verify leader metrics columns are present after both runs
        assert "leader_fraction" in second_run_df.columns, "leader_fraction column missing from daily prices"
        assert "leader_commission" in second_run_df.columns, "leader_commission column missing from daily prices"

        # Verify written_at is filled for all rows
        assert "written_at" in second_run_df.columns, "written_at column missing from daily prices"
        assert second_run_df["written_at"].notna().all(), "written_at should be filled for all rows"

        # Verify flow columns are present after both runs
        for col in ["daily_deposit_count", "daily_withdrawal_count", "daily_deposit_usd", "daily_withdrawal_usd"]:
            assert col in second_run_df.columns, f"{col} column missing from daily prices after resume"

        # Verify that flow data from first run is preserved after resume (COALESCE behaviour).
        # The backfill window for both runs covers the same dates, so values should
        # be consistent — not overwritten with NULL.
        first_run_flow = first_run_df[first_run_df["daily_deposit_count"].notna()]
        second_run_flow = second_run_df[second_run_df["daily_deposit_count"].notna()]
        assert len(second_run_flow) >= len(first_run_flow), "Resume should not lose flow data rows"

    finally:
        db.close()


def test_failed_deposit_read_keeps_stored_daily_flows(tmp_path: Path) -> None:
    """A repeated ledger page must not replace measured flows with zeroes."""
    address = "0x0000000000000000000000000000000000000001"
    yesterday = datetime.datetime.combine(native_datetime_utc_now().date() - datetime.timedelta(days=1), datetime.time(12))
    before = yesterday - datetime.timedelta(days=1)
    history = PortfolioHistory(period="allTime", account_value_history=[(before, Decimal(10_000)), (yesterday, Decimal(10_100))], pnl_history=[(before, Decimal(0)), (yesterday, Decimal(100))], volume=Decimal(0))
    optional = dict.fromkeys(["create_time", "commission_rate", "leader_fraction", "leader_commission", "max_distributable", "max_withdrawable"])
    info = SimpleNamespace(name="Test vault", leader=address, description="", is_closed=False, allow_deposits=True, relationship_type="normal", followers=[], portfolio={"allTime": history}, **optional)
    summary = VaultSummary(name="Test vault", vault_address=address, leader=address, tvl=Decimal(10_100), is_closed=False, relationship_type="normal")

    db = HyperliquidDailyMetricsDatabase(tmp_path / "daily.duckdb")
    try:
        for error in (None, ValueError("Ledger updates do not advance")):
            with (
                patch.object(HyperliquidDailyMetricsDatabase, "fetch_vault_metadata", return_value=info),
                patch("eth_defi.hyperliquid.daily_metrics.fetch_vault_deposits", side_effect=error, return_value=[]),
                patch("eth_defi.hyperliquid.daily_metrics.aggregate_daily_flows", return_value={yesterday.date(): (1, 0, 500.0, 0.0)}),
            ):
                assert fetch_and_store_vault(None, db, summary)
            assert db.get_vault_daily_prices(address)["daily_deposit_usd"].iloc[-1] == pytest.approx(500)
    finally:
        db.close()
