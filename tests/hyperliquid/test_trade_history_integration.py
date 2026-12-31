"""Integration tests for Hyperliquid trade history reconstruction.

Tests trade history reconstruction, DuckDB persistence, and sync resume
for an active HLP strategy vault. Account classification is covered offline.

Requires network access to the Hyperliquid API.

.. warning::

    These tests query the live Hyperliquid API. Funding checks use seven
    days. Fill-dependent tests use a short window on an HLP strategy vault
    because the API only retains the most recent fills for busy accounts.

"""

import datetime
from dataclasses import dataclass
from pathlib import Path

import flaky
import pytest
from eth_typing import HexAddress
from pytest_mock import MockerFixture

from eth_defi.compat import native_datetime_utc_now
from eth_defi.hyperliquid.api import fetch_portfolio
from eth_defi.hyperliquid.constants import HLP_STRATEGY_A_ADDRESS, HLP_STRATEGY_B_ADDRESS, HLP_VAULT_ADDRESS_MAINNET
from eth_defi.hyperliquid.position import fetch_vault_fills
from eth_defi.hyperliquid.session import HyperliquidSession, create_hyperliquid_session
from eth_defi.hyperliquid.trade_history import (
    fetch_account_funding,
    fetch_account_trade_history,
)
from eth_defi.hyperliquid.trade_history_db import HyperliquidTradeHistoryDatabase

#: Live Hyperliquid API tests are long-running and can crash xdist workers in
#: the main parallel CI job. Run them in the serial slow workflow instead.
pytestmark = pytest.mark.slow

#: Growi HF vault, which still receives funding on its open positions.
FUNDING_ACCOUNT = HexAddress("0x1e37a337ed460039d1b15bd3bc489de789768d5e")

#: Bound the funding query to seven complete days.
TEST_END = datetime.datetime.now(datetime.UTC).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None) - datetime.timedelta(days=1)
TEST_START = TEST_END - datetime.timedelta(days=7)


@dataclass(slots=True)
class TradeWindow:
    """A recent window of observed fills for one vault."""

    #: Strategy vault address.
    account: HexAddress
    #: Inclusive start in UTC.
    start: datetime.datetime
    #: Inclusive end in UTC.
    end: datetime.datetime
    #: Distinct fill timestamps in milliseconds, earliest first.
    fill_times: list[int]


@pytest.fixture(scope="module")
def session() -> HyperliquidSession:
    """Create a shared HTTP session for all tests in this module."""
    return create_hyperliquid_session()


@pytest.fixture(scope="module")
def trade_window(session: HyperliquidSession) -> TradeWindow:
    """Find a recent HLP strategy window with fills on both sides of a resume point.

    :param session: Live Hyperliquid API session.
    :return: Strategy vault address, window bounds in UTC and observed timestamps in milliseconds.
    """
    end = native_datetime_utc_now().replace(second=0, microsecond=0) - datetime.timedelta(minutes=1)
    start = end - datetime.timedelta(minutes=10)
    for account in (HLP_STRATEGY_A_ADDRESS, HLP_STRATEGY_B_ADDRESS):
        fill_times = sorted({fill.timestamp_ms for fill in fetch_vault_fills(session, account, start_time=start, end_time=end) if fill.trade_id is not None})
        if len(fill_times) > 1:
            return TradeWindow(account, start, end, fill_times)
    pytest.fail(f"Neither HLP strategy vault returned fills at two distinct timestamps from {start} to {end} UTC")


# Flaky: Hyperliquid API retries exceeded the 60-second timeout in PR #1313 CI on 2026-07-18; the immediate rerun passed.
@flaky.flaky
@pytest.mark.timeout(60)
def test_fetch_account_funding(session: HyperliquidSession) -> None:
    """Fetch funding payments for a known active account."""
    payments = list(
        fetch_account_funding(
            session,
            FUNDING_ACCOUNT,
            start_time=TEST_START,
            end_time=TEST_END,
        )
    )
    assert len(payments) > 0, "Expected funding payments for an active account"

    # Verify chronological order
    for i in range(1, len(payments)):
        assert payments[i].timestamp_ms >= payments[i - 1].timestamp_ms

    # Verify fields are populated
    first = payments[0]
    assert first.coin
    assert first.timestamp_ms > 0


# Flaky: Hyperliquid did not answer before the 120-second timeout in PR #1512 CI on 2026-08-24;
# the isolated test passed locally and the regular test-suite retry passed.
@flaky.flaky
@pytest.mark.timeout(120)
def test_reconstruct_vault_trade_history(session: HyperliquidSession, tmp_path: Path, trade_window: TradeWindow) -> None:
    """Reconstruct trade history for an active account and verify fill data."""
    account = trade_window.account
    db = HyperliquidTradeHistoryDatabase(tmp_path / "trade-history.duckdb")
    try:
        db.add_account(account, is_vault=True)
        db.sync_account_fills(session, account, start_time=trade_window.start, end_time=trade_window.end)

        history = fetch_account_trade_history(
            session,
            account,
            start_time=trade_window.start,
            end_time=trade_window.end,
        )

        assert len(history.fills) > 0
        assert len(history.closed_trades) + len(history.open_trades) > 0

        # Closed trades should have realised PnL
        for trade in history.closed_trades:
            assert trade.realised_pnl is not None

        # Sync state recorded
        state = db.get_sync_state(account)
        assert "fills" in state
        assert state["fills"]["row_count"] > 0
    finally:
        db.close()


@pytest.mark.timeout(60)
def test_sync_fills_idempotent(session: HyperliquidSession, tmp_path: Path, trade_window: TradeWindow) -> None:
    """Verify that a persisted fill watermark avoids duplicate rows on a second sync.

    The follow-up query begins at the stored fill watermark and discards
    the overlapping fill returned by the API.
    """
    account = trade_window.account
    db = HyperliquidTradeHistoryDatabase(tmp_path / "trade-history.duckdb")
    try:
        db.add_account(account, is_vault=True)

        # First sync: fetch a bounded page of real fill data.
        first_count = db.sync_account_fills(
            session,
            account,
            start_time=trade_window.start,
            end_time=trade_window.end,
        )
        db.save()

        assert first_count > 0, "Expected fills on first sync"
        first_state = db.get_sync_state(account)

        # Omit start_time so sync resumes at the persisted fill watermark.
        second_count = db.sync_account_fills(
            session,
            account,
            end_time=trade_window.end,
        )
        db.save()

        assert second_count == 0, f"Expected 0 new fills on re-sync, got {second_count}"

        # Row count should be unchanged.
        second_state = db.get_sync_state(account)
        assert second_state["fills"]["row_count"] == first_state["fills"]["row_count"]
    finally:
        db.close()


@pytest.mark.timeout(120)
def test_trade_history_sync_resume(session: HyperliquidSession, tmp_path: Path, mocker: MockerFixture, trade_window: TradeWindow) -> None:
    """Verify sync resumes correctly after interruption.

    Choose the partial-sync cutoff from observed fills. Resume without an
    explicit start time to exercise the stored fill watermark.

    :param session:
        Live Hyperliquid API session.
    :param tmp_path:
        Directory for the file-backed test database.
    :param trade_window:
        The strategy vault, window bounds and observed fill timestamps.
    :param mocker:
        Spy on real API requests without replacing their responses.
    :return:
        ``None``. Assertions verify new fills, preservation and deduplication.

    .. seealso::
        `Hyperliquid info endpoint
        <https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint>`_.
    """
    account = trade_window.account
    db = HyperliquidTradeHistoryDatabase(tmp_path / "trade-history.duckdb")
    try:
        db.add_account(account, is_vault=True)

        # Select a real timestamp with at least one later fill in this window.
        cutoff_ms = trade_window.fill_times[(len(trade_window.fill_times) - 1) // 2]
        cutoff = datetime.datetime.fromtimestamp(cutoff_ms / 1000, datetime.UTC).replace(tzinfo=None)

        # First sync: stop within the observed fills (partial/interrupted sync).
        db.sync_account_fills(
            session,
            account,
            start_time=trade_window.start,
            end_time=cutoff,
        )
        db.save()

        first_state = db.get_sync_state(account)
        assert "fills" in first_state
        assert first_state["fills"]["row_count"] > 0, "Initial segment must contain fills"
        first_count = first_state["fills"]["row_count"]
        assert first_state["fills"]["newest_ts"] <= cutoff_ms

        # Read first-run fills for comparison
        first_fills = db.get_fills(account)

        # Reopen the database to prove the watermark survived interruption.
        db.close()
        db = HyperliquidTradeHistoryDatabase(tmp_path / "trade-history.duckdb")
        assert db.get_sync_state(account)["fills"] == first_state["fills"]

        # Spy delegates to the real provider; verify resume avoids a full rescan.
        request_spy = mocker.spy(session, "post_info")
        inserted_count = db.sync_account_fills(session, account, end_time=trade_window.end)
        assert request_spy.call_args_list[0].args[0]["startTime"] == first_state["fills"]["newest_ts"]
        db.save()

        second_state = db.get_sync_state(account)
        second_count = second_state["fills"]["row_count"]

        # Resume must add fills from the observed later segment.
        assert second_count > first_count, f"Resume must add fills beyond {first_count}, got {second_count}"

        # The persisted fill watermark must advance after resume.
        assert second_state["fills"]["newest_ts"] > first_state["fills"]["newest_ts"]

        # Original fills should still be present (no data loss)
        second_fills = db.get_fills(account)
        first_trade_ids = {f.trade_id for f in first_fills}
        second_trade_ids = {f.trade_id for f in second_fills}
        assert first_trade_ids.issubset(second_trade_ids), "Resume lost fills from first sync"

        # Insert counts must exclude the overlapping watermark fill.
        assert inserted_count == second_count - first_count
        assert second_state["fills"]["oldest_ts"] == first_state["fills"]["oldest_ts"]
        assert second_count == len(second_trade_ids), "Duplicate fills detected after resume"
    finally:
        db.close()


@pytest.mark.timeout(60)
def test_fetch_portfolio_first_activity(session: HyperliquidSession) -> None:
    """Verify that the portfolio endpoint returns account first activity date.

    Uses the HLP vault (Hyperliquidity Provider) which is one of the
    earliest accounts on Hyperliquid, active since late 2023.

    The ``pnlHistory`` array in the portfolio response is aggregated
    data covering the full account lifetime — unlike fills which are
    capped at ~10K entries. The first entry's timestamp gives a
    reliable account creation / first activity date.
    """
    portfolio = fetch_portfolio(session, HLP_VAULT_ADDRESS_MAINNET)

    assert portfolio is not None, "Portfolio fetch failed"
    assert portfolio.first_activity_at is not None, "Expected first_activity_at from pnlHistory"
    assert portfolio.all_time_pnl is not None
    assert portfolio.all_time_volume is not None

    # HLP has been active since late 2023
    before_2024 = datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC).replace(tzinfo=None)
    assert portfolio.first_activity_at < before_2024, f"HLP first activity {portfolio.first_activity_at} should be before 2024-01-01"
