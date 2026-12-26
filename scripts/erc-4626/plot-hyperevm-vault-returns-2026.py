r"""Generate the HyperEVM 2026 stablecoin vault rankings for X.

Run from the repository root with the matched production snapshot files::

    TOP_VAULTS_JSON=/path/to/top_vaults_by_chain.json \
    VAULT_PRICES_PARQUET=/path/to/cleaned-vault-prices-1h.parquet \
    OUTPUT_DIR=/tmp/hyperevm-vault-returns-2026 \
    poetry run python scripts/erc-4626/plot-hyperevm-vault-returns-2026.py

The renderer writes a PNG, CSV and X draft for editorial review. Set `CACHE_DIR` to
override the shared report cache for Treasury yields and the chain logo.
"""

import datetime
import logging
import os
from pathlib import Path

import numpy as np
import pandas as pd

from eth_defi.token import is_stablecoin_like
from eth_defi.utils import setup_console_logging
from eth_defi.vault_report.benchmarks import TREASURY_BILL, calculate_treasury_bill_index, fetch_treasury_bill_yields
from eth_defi.vault_report.branding import CHART_SCALE, compose_chart_panel
from eth_defi.vault_report.charts import PerformanceSeries, chart_renderer, create_performance_figure, render_figure_png
from eth_defi.vault_report.data import calculate_daily_share_prices, load_vault_report_data, read_vault_share_prices
from eth_defi.vault_report.logos import fetch_chain_logo_uri, load_benchmark_logo_uri
from eth_defi.vault_report.panels import make_vault_properties
from eth_defi.vault_report.sections import ANNUAL_MIN_HISTORY, ReportCriteria, exclude_amm_pools, exclude_chart_risks, filter_eligible_vaults, select_comparable_vaults
from eth_defi.vault_report.theme import DARK_THEME

logger = logging.getLogger(__name__)

CHAIN_ID = 999
START_AT = pd.Timestamp("2026-01-01")
STOP_AT = pd.Timestamp("2027-01-01")
REPORT_NAME = "hyperevm-vault-returns-2026"
# Fix the published edition's thresholds so newsletter defaults do not change
# a regenerated ranking.
CRITERIA = ReportCriteria(
    reporting_period="1Y",
    min_tvl=100_000,
    max_data_age=datetime.timedelta(days=7),
    performance_chart_vaults=8,
)

# Handles verified for this edition. New curators or protocols use their names.
X_HANDLES = {
    "clearstar-labs": "@ClearstarLabs",
    "d2-finance": "@D2_Finance",
    "euler": "@eulerfinance",
    "felix": "@felixprotocol",
    "hypurrfi": "@HypurrFi",
    "morpho": "@Morpho",
}

# The 24 December export lacks short descriptions for these vaults. Felix
# describes its lending markets at https://forum.morpho.org/t/introducing-felix-vaults/2047.
# The HypurrFi and Clearstar allocations are documented in eth_defi/vault/flag.py
# and the Clearstar Yield snapshot description.
X_DESCRIPTION_FALLBACKS = {
    "clearstar-yield-6": "Lending in isolated markets for HYPE-related assets.",
    "felix-usdc-frontier": "USDC lending in Frontier markets on Morpho.",
    "felix-usde": "USDe lending against established crypto collateral.",
    "felix-usdt0": "USDT0 lending in established markets with liquid collateral.",
    "felix-usdt0-frontier": "USDT0 lending against newer or more volatile collateral, with tighter risk limits.",
    "hypurrfi-earn-usdc": "USDC lending through Euler Earn, with allocation to Clearstar Yield.",
}


def build_x_post(leaders: pd.DataFrame) -> str:
    """Write ranked vaults with their short descriptions for editorial review.

    :param leaders: Vault metrics in ranking order, with unrounded annualised returns.
    :return: X draft with one description below each entry where available.
    """
    paragraphs = [
        "BEST VAULTS ON HYPEREVM 2026",
        "Stablecoin vaults ranked by annualised return, with at least $100k TVL and 180 days of observed price history. Vaults with closed deposit or redemption windows were eligible.",
    ]
    medals = ("🥇", "🥈", "🥉")
    duplicates = leaders["name"].duplicated(keep=False)
    for rank, (vault_id, row) in enumerate(leaders.iterrows(), start=1):
        prefix = medals[rank - 1] if rank <= len(medals) else f"{rank}."
        name = f"{row['name']} ({row['address'][:6]})" if duplicates.loc[vault_id] else row["name"]
        curator = X_HANDLES.get(row.get("curator_slug"), row.get("curator_name"))
        protocol = X_HANDLES.get(row.get("protocol_slug"), row["protocol"])
        attribution = f"by {curator} on {protocol}" if isinstance(curator, str) and curator and curator != protocol else f"by {protocol}"
        entry = f"{prefix} {name} {attribution} {row['annualised_return_pct']:+.1f}%"
        description = row.get("short_description")
        if not isinstance(description, str) or not description.strip():
            description = X_DESCRIPTION_FALLBACKS.get(row.get("vault_slug"))
        if description:
            entry += "\n" + " ".join(description.split())
        paragraphs.append(entry)
    paragraphs.append("More 2026 vault statistics here: https://x.com/TradingProtocol/status/2135692161056129168")
    return "\n\n".join(paragraphs) + "\n"


def rank_vaults(vaults: pd.DataFrame, prices_path: Path, end_at: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rank eligible vaults by calendar-year CAGR.

    Closed deposit or redemption windows do not disqualify a vault from this
    historical comparison. The standard withdrawal capacity warning still applies.

    :param vaults: Prepared HyperEVM vault metrics indexed by chain-qualified ID.
    :param prices_path: Cleaned hourly share-price Parquet.
    :param end_at: Latest HyperEVM observation in the 2026 snapshot, in UTC.
    :return: Ranked metrics with first and last observations and percentage
        returns, followed by the usable hourly prices for drawing curves.
    """
    eligible = filter_eligible_vaults(vaults, end_at, CRITERIA)
    eligible = exclude_chart_risks(exclude_amm_pools(select_comparable_vaults(eligible), CRITERIA), CRITERIA)
    stablecoin = eligible["denomination"].map(lambda symbol: isinstance(symbol, str) and is_stablecoin_like(symbol))
    eligible = eligible.loc[stablecoin & eligible["current_nav"].ge(CRITERIA.min_tvl)]
    if eligible.empty:
        message = "No HyperEVM vaults meet the 2026 snapshot eligibility criteria"
        raise ValueError(message)

    prices = read_vault_share_prices(prices_path, eligible.index.tolist(), START_AT)
    valid = np.isfinite(prices["share_price"]) & prices["share_price"].gt(0) & prices["timestamp"].le(end_at) & prices["timestamp"].lt(STOP_AT)
    prices = prices.loc[valid].sort_values("timestamp", kind="stable")
    observations = prices.groupby("id").agg(
        first_observation_utc=("timestamp", "first"),
        last_observation_utc=("timestamp", "last"),
        opening_price=("share_price", "first"),
        closing_price=("share_price", "last"),
    )
    span = observations["last_observation_utc"] - observations["first_observation_utc"]
    fresh = observations["last_observation_utc"].ge(end_at - CRITERIA.max_data_age)
    observations = observations.loc[span.ge(ANNUAL_MIN_HISTORY) & fresh].copy()
    years = span.loc[observations.index] / pd.Timedelta(days=365.25)
    growth = observations["closing_price"] / observations["opening_price"]
    observations["cumulative_return_pct"] = growth.sub(1).mul(100)
    observations["annualised_return_pct"] = growth.pow(1 / years).sub(1).mul(100)

    ranked = eligible.join(observations, how="inner").sort_values(["annualised_return_pct", "current_nav", "id"], ascending=[False, False, True])
    return ranked, prices


def render_chart(leaders: pd.DataFrame, prices: pd.DataFrame, end_at: pd.Timestamp, cache_dir: Path, path: Path) -> None:
    """Render the cumulative returns of the ranked vaults and Treasury bills.

    :param leaders: Ranked vault metrics in display order.
    :param prices: Usable hourly prices in long format.
    :param end_at: Snapshot cutoff in UTC.
    :param cache_dir: Cache for Treasury yields and logos.
    :param path: Output PNG, overwritten by the branded panel.
    :raise ValueError: If Treasury yields do not cover the report window.
    """
    daily = calculate_daily_share_prices(prices.loc[prices["id"].isin(leaders.index)], preserve_first_price=True)
    chart_end = end_at.normalize()
    yields = fetch_treasury_bill_yields(cache_dir)
    if yields is None or yields.index.min() > START_AT or yields.loc[:chart_end].index.max() < chart_end - CRITERIA.max_data_age:
        raise ValueError(f"Treasury yields do not cover the ranking window through {chart_end.date()}")
    treasury_bills = calculate_treasury_bill_index(yields, chart_end)

    chain_logo = fetch_chain_logo_uri("Hyperliquid (EVM)", cache_dir / "logos")
    duplicates = leaders["name"].duplicated(keep=False)
    display_names = leaders["name"].where(~duplicates, leaders["name"] + " (" + leaders["address"].str[:6] + ")")
    series = [
        PerformanceSeries(
            vault_id,
            display_names.loc[vault_id],
            make_vault_properties(row, DARK_THEME, lambda _chain: chain_logo),
            (TREASURY_BILL,),
            ranking_cagr=row["annualised_return_pct"] / 100,
        )
        for vault_id, row in leaders.iterrows()
    ]

    with chart_renderer():
        figure = create_performance_figure(
            series,
            daily,
            {TREASURY_BILL: treasury_bills},
            DARK_THEME,
            window=(chart_end - START_AT).to_pytimedelta(),
            # Show the full observed gain for texasHedge as well as its annualised legend value.
            outlier_ratio=float("inf"),
            benchmark_logos={TREASURY_BILL: load_benchmark_logo_uri(TREASURY_BILL)},
            data_end_at=chart_end,
        )
        ticks = pd.date_range(START_AT, chart_end, freq="2MS").union([chart_end])
        figure.update_xaxes(tickvals=ticks, tickformat="%b %Y", tickfont_size=19)
        render_figure_png(figure, path, scale=CHART_SCALE)
    compose_chart_panel(
        path,
        DARK_THEME,
        "HyperEVM vaults with the highest returns (2026)",
        "Stablecoin vaults by CAGR · $100k+ TVL · At least 180 days of history",
        "",
        "tradingstrategy.ai/vaults",
        path,
        scale=CHART_SCALE,
    )


def main() -> None:
    """Read the explicit snapshot and write the chart, CSV and X draft."""
    setup_console_logging("info")
    cache_dir = Path(os.environ.get("CACHE_DIR", "~/.cache/tradingstrategy/vault-report")).expanduser()
    output_dir = Path(os.environ["OUTPUT_DIR"]).expanduser()
    data = load_vault_report_data(Path(os.environ["TOP_VAULTS_JSON"]).expanduser(), Path(os.environ["VAULT_PRICES_PARQUET"]).expanduser())
    vaults = data.vaults_df.loc[data.vaults_df["chain_id"].eq(CHAIN_ID)]
    end_at = vaults["end_date"].max()
    if pd.isna(end_at) or not START_AT < end_at < STOP_AT:
        message = "Expected a HyperEVM snapshot with a 2026 cutoff"
        raise ValueError(message)

    ranked, prices = rank_vaults(vaults, data.prices_path, end_at)
    leaders = ranked.head(CRITERIA.performance_chart_vaults)
    if leaders.empty:
        message = "No eligible HyperEVM vaults have enough 2026 share-price history"
        raise ValueError(message)
    logger.info("%d vaults qualified through %s UTC", len(ranked), end_at)
    output_dir.mkdir(parents=True, exist_ok=True)
    render_chart(leaders, prices, end_at, cache_dir, output_dir / f"{REPORT_NAME}.png")

    columns = {
        "name": "name",
        "protocol": "protocol",
        "current_nav": "tvl_usd",
        "first_observation_utc": "first_observation_utc",
        "last_observation_utc": "last_observation_utc",
        "annualised_return_pct": "annualised_return_pct",
        "cumulative_return_pct": "cumulative_return_pct",
        "trading_strategy_link": "vault_url",
        "deposit_closed_reason": "deposit_closed_reason",
        "redemption_closed_reason": "redemption_closed_reason",
    }
    summary = leaders.reindex(columns=list(columns)).rename(columns=columns)
    summary.index = pd.RangeIndex(1, len(summary) + 1, name="rank")
    summary.to_csv(output_dir / f"{REPORT_NAME}.csv", float_format="%.4f")
    (output_dir / "x-post.txt").write_text(build_x_post(leaders), encoding="utf-8")


if __name__ == "__main__":
    main()
