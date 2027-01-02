"""Eligibility for the 2026 chain vault rankings."""

import runpy
from pathlib import Path

import pandas as pd
import pytest

SCRIPT_PATH = Path(__file__).parents[2] / "scripts/erc-4626/plot-chain-vault-returns-2026.py"


def test_closed_windows_qualify_and_duplicate_listings_do_not(tmp_path: Path) -> None:
    """Keep closed windows and accepted warnings, and drop repeated portfolios and vaults that failed the review.

    :param tmp_path: Directory for synthetic hourly price observations.
    """
    script = runpy.run_path(str(SCRIPT_PATH))
    rank_vaults = script["rank_vaults"]
    end_at = pd.Timestamp("2026-12-23")
    ids = ["redemptions-closed", "deposits-closed", "open", "stale", "short-history", "blacklisted", "illiquid"]
    vaults = pd.DataFrame(
        {
            "id": ids,
            "name": ids,
            "address": ids,
            "protocol": "Example",
            "deposit_permission": "permissionless",
            "protocol_identified": True,
            "flags": [None] * len(ids),
            "group": "other",
            "risk": "Low",
            "risk_numeric": 1,
            "denomination": "USDC",
            "current_nav": 100_000,
            "one_year_cagr_best": 0.1,
            "end_date": end_at,
            "deposit_closed_reason": [None, "Funding phase closed", None, None, None, None, None],
            "redemption_closed_reason": ["Epoch in progress", None, None, None, None, None, None],
            "redemption_request_observation": [{"status": "closed"}, None, None, None, None, None, None],
            "withdrawal_capacity_limit": [{"pause_warning": True}, None, None, None, None, None, {"capacity_warning": True}],
        },
        index=ids,
    )
    vaults.at["blacklisted", "risk"] = "Blacklisted"
    vaults.at["open", "current_nav"] = 200_000
    prices = []
    for vault_id in ids:
        first = pd.Timestamp("2026-09-01" if vault_id == "short-history" else "2026-01-01")
        last = pd.Timestamp("2026-12-01") if vault_id == "stale" else end_at
        closing_price = 1.1 if vault_id in ids[:3] else 2.0
        prices.extend([(vault_id, first, 1.0), (vault_id, last, closing_price)])
    prices.extend([("deposits-closed", end_at, float("inf")), ("deposits-closed", end_at + pd.Timedelta(days=1), 2.0)])
    path = tmp_path / "prices.parquet"
    pd.DataFrame(prices, columns=["id", "timestamp", "share_price"]).to_parquet(path)

    edition = script["RankingEdition"]("Example", "example", duplicate_listings={"open": "stale"}, **script["PUBLISHED_RULES"])
    ranked, _ = rank_vaults(vaults, path, end_at, edition)
    assert ranked.index.tolist() == ["open", "deposits-closed", "redemptions-closed"]
    assert ranked["annualised_return_pct"].tolist() == pytest.approx([100 * (1.1 ** (365.25 / 356) - 1)] * 3)
    assert ranked["cumulative_return_pct"].tolist() == pytest.approx([10.0] * 3)

    edition = script["RankingEdition"]("Example", "example", duplicate_listings={"open": "deposits-closed"}, excluded_vaults={"redemptions-closed": "Withdrawals frozen", "stale": "Unlisted"}, **script["PUBLISHED_RULES"])
    ranked, _ = rank_vaults(vaults, path, end_at, edition)
    assert ranked.index.tolist() == ["deposits-closed"]

    edition = script["RankingEdition"]("Example", "example", accepted_warnings={"illiquid": "Withdrawals are paid"}, **script["PUBLISHED_RULES"])
    ranked, _ = rank_vaults(vaults, path, end_at, edition)
    assert ranked.index.tolist() == ["illiquid", "open", "deposits-closed", "redemptions-closed"]

    edition = script["RankingEdition"]("Example", "example", min_tvl=150_000, min_opening_tvl=None)
    ranked, _ = rank_vaults(vaults.assign(current_nav=vaults["current_nav"].where(vaults["id"] != "illiquid", 150_000)), path, end_at, edition)
    assert ranked.index.tolist() == ["illiquid", "open"]

    vaults.at["illiquid", "deposit_permission"] = "whitelisted"
    edition = script["RankingEdition"]("Example", "example", min_opening_tvl=None)
    ranked, _ = rank_vaults(vaults, path, end_at, edition)
    assert ranked.index.tolist() == ["open", "deposits-closed", "redemptions-closed"]


def test_opening_tvl_ignores_launch_prices(tmp_path: Path) -> None:
    """Start returns when a vault first holds the minimum TVL, and keep later dips below it.

    :param tmp_path: Directory for synthetic hourly price observations.
    """
    drop_launch_prices = runpy.run_path(str(SCRIPT_PATH))["drop_launch_prices"]
    rows = [
        ("launch-swing", "2026-04-02", 1.0, 100.0),
        ("launch-swing", "2026-04-03", 1.3, 400.0),
        ("launch-swing", "2026-05-04", 1.1, 100_000.0),
        ("launch-swing", "2026-08-01", 1.15, 60_000.0),
        ("launch-swing", "2026-12-20", 1.2, 120_000.0),
        ("never-funded", "2026-04-02", 1.0, 100.0),
        ("never-funded", "2026-12-20", 2.0, 99_999.0),
    ]
    data = pd.DataFrame(rows, columns=["id", "timestamp", "share_price", "total_assets"]).astype({"timestamp": "datetime64[ns]"})
    path = tmp_path / "prices.parquet"
    # Production files store timestamp as the pandas index
    data.set_index("timestamp").to_parquet(path)

    kept = drop_launch_prices(data[["id", "timestamp", "share_price"]], path, 100_000)
    assert kept["id"].unique().tolist() == ["launch-swing"]
    assert kept["share_price"].tolist() == pytest.approx([1.1, 1.15, 1.2])


def test_performance_fees_reduce_gains_only() -> None:
    """Charge the fee on the gain since the first price, and leave losses unchanged."""
    deduct_performance_fees = runpy.run_path(str(SCRIPT_PATH))["deduct_performance_fees"]
    prices = pd.DataFrame(
        [("fee", 0.001), ("fee", 0.0008), ("fee", 0.0015), ("free", 2.0), ("free", 3.0)],
        columns=["id", "share_price"],
    )
    net = deduct_performance_fees(prices, pd.Series({"fee": 0.2, "free": 0.0}))
    assert net["share_price"].tolist() == pytest.approx([1.0, 0.8, 1.4, 1.0, 1.5])
    with pytest.raises(ValueError, match="Unknown performance fee"):
        deduct_performance_fees(prices, pd.Series({"free": 0.0}))


def test_repeated_names_show_token_or_address() -> None:
    """Tell same-name vaults apart by deposit token, or by address when the token is also the same."""
    make_display_names = runpy.run_path(str(SCRIPT_PATH))["make_display_names"]
    leaders = pd.DataFrame(
        [("Prime", "USDC", "0x797dd8"), ("Prime", "USDT", "0x313603"), ("Core", "USDC", "0xaaaa11"), ("Core", "USDC", "0xbbbb22"), ("Solo", "USDC", "0xcccc33")],
        columns=["name", "denomination", "address"],
    )
    assert make_display_names(leaders).tolist() == ["Prime (USDC)", "Prime (USDT)", "Core (0xaaaa)", "Core (0xbbbb)", "Solo"]
