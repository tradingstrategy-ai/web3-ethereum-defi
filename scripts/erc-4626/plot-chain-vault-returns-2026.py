r"""Generate a chain's 2026 stablecoin vault rankings for X.

Run from the repository root with the matched production snapshot files::

    CHAIN_ID=8453 \
    TOP_VAULTS_JSON=/path/to/top_vaults_by_chain.json \
    VAULT_PRICES_PARQUET=/path/to/cleaned-vault-prices-1h.parquet \
    OUTPUT_DIR=/tmp/base-vault-returns-2026 \
    poetry run python scripts/erc-4626/plot-chain-vault-returns-2026.py

`CHAIN_ID` selects one of :py:data:`EDITIONS`: 8453 for Base or 999 for HyperEVM.
The renderer writes a PNG, CSV and X draft for editorial review. Set `CACHE_DIR` to
override the shared report cache for Treasury yields and the chain logo.
"""

import datetime
import logging
import os
from dataclasses import dataclass, field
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

START_AT = pd.Timestamp("2026-01-01")
STOP_AT = pd.Timestamp("2027-01-01")
# Fix the published edition's thresholds so newsletter defaults do not change
# a regenerated ranking.
CRITERIA = ReportCriteria(
    reporting_period="1Y",
    min_tvl=100_000,
    max_data_age=datetime.timedelta(days=7),
    performance_chart_vaults=8,
)


@dataclass(slots=True, frozen=True)
class ChainEdition:
    """Chain-specific labels and editorial choices for one annual ranking."""

    #: Chain name in the chart title, X draft and error messages
    name: str

    #: Chain name in the vault export, used to look up the chain logo
    export_name: str

    #: Output file name without an extension
    report_name: str

    #: Vault IDs left out because another listing holds the same portfolio, mapped to the listing that is kept
    duplicate_listings: dict[str, str] = field(default_factory=dict)


EDITIONS = {
    999: ChainEdition("HyperEVM", "Hyperliquid (EVM)", "hyperevm-vault-returns-2026"),
    8453: ChainEdition(
        "Base",
        "Base",
        "base-vault-returns-2026",
        duplicate_listings={
            # SPXA and deSPXA, whose value follows SPXA, track the same S&P 500 fund.
            # Keep deSPXA, which has the longer observed price history.
            "8453-0x99e9092bae6d4394e54034ecb1e45441678323b9": "8453-0x2da40f061536c2f3a8f95f23a5f4c133d07d393a",
            # The wrapper holds shares of the senior tranche. Keep the tranche itself.
            "8453-0xbc10718571fcb3c3f67800e7c0887e450d2ff398": "8453-0xefe32813dba3a783059d50e5358b9e3661218dad",
        },
    ),
}

# Handles verified for the published editions. New curators or protocols use their names.
X_HANDLES = {
    "alphagrowth": "@alphagrowth1",
    "arcadia-finance": "@ArcadiaFi",
    "centrifuge": "@centrifuge",
    "clearstar-labs": "@ClearstarLabs",
    "d2-finance": "@D2_Finance",
    "detrade": "@DeTradeFund",
    "enzyme": "@enzymefinance",
    "euler": "@eulerfinance",
    "felix": "@felixprotocol",
    "gains-network": "@gains_trade",
    "hypurrfi": "@HypurrFi",
    # Anemoy manages the funds, with Janus Henderson as sub-investment manager.
    "janus-henderson-anemoy": "@anemoycapital",
    "lagoon-finance": "@lagoon_finance",
    "morpho": "@Morpho",
    "veranta": "@verantaxyz",
}

# Managers missing from the snapshot, by vault slug.
# https://app.rwa.xyz/assets/OALS2T names Opal Capital as the OpalAccess manager.
CURATOR_FALLBACKS = {"opalaccess-liquidstone-2": "Opal Capital"}

# The 24 December export lacks short descriptions for these vaults. Felix
# describes its lending markets at https://forum.morpho.org/t/introducing-felix-vaults/2047.
# The HypurrFi and Clearstar allocations are documented in eth_defi/vault/flag.py
# and the Clearstar Yield snapshot description. The Base entries come from the
# AlphaGrowth market description in the snapshot, https://app.rwa.xyz/assets/OALS2T
# and https://docs.gains.trade/liquidity-farming-pools/gtoken-vaults.
X_DESCRIPTION_FALLBACKS = {
    "alphagrowth-base-ai-6": "USDC lending market for VVV, VIRTUAL, ZRO, AERO and WETH.",
    "clearstar-yield-6": "Lending in isolated markets for HYPE-related assets.",
    "felix-usdc-frontier": "USDC lending in Frontier markets on Morpho.",
    "felix-usde": "USDe lending against established crypto collateral.",
    "felix-usdt0": "USDT0 lending in established markets with liquid collateral.",
    "felix-usdt0-frontier": "USDT0 lending against newer or more volatile collateral, with tighter risk limits.",
    "gtrade-gains-network-usdc-3": "USDC liquidity backing leveraged trades, with income from trading fees and losses when traders profit.",
    "hypurrfi-earn-usdc": "USDC lending through Euler Earn, with allocation to Clearstar Yield.",
    "opalaccess-liquidstone-2": "Private credit in Brazilian credit card receivables, combined with market-neutral basis trading.",
}


def build_x_post(leaders: pd.DataFrame, edition: ChainEdition) -> str:
    """Write ranked vaults with their short descriptions for editorial review.

    :param leaders: Vault metrics in ranking order, with unrounded annualised returns.
    :param edition: Chain being ranked.
    :return: X draft with one description below each entry where available.
    """
    paragraphs = [
        f"BEST VAULTS ON {edition.name.upper()} 2026",
        "Stablecoin vaults ranked by annualised return, with at least $100k TVL and 180 days of observed price history.",
    ]
    medals = ("🥇", "🥈", "🥉")
    duplicates = leaders["name"].duplicated(keep=False)
    for rank, (vault_id, row) in enumerate(leaders.iterrows(), start=1):
        prefix = medals[rank - 1] if rank <= len(medals) else f"{rank}."
        name = f"{row['name']} ({row['address'][:6]})" if duplicates.loc[vault_id] else row["name"]
        curator = X_HANDLES.get(row.get("curator_slug"), row.get("curator_name"))
        if not isinstance(curator, str):
            curator = CURATOR_FALLBACKS.get(row.get("vault_slug"))
        protocol = X_HANDLES.get(row.get("protocol_slug"), row["protocol"])
        attribution = f"by {curator} on {protocol}" if isinstance(curator, str) and curator and curator != protocol else f"by {protocol}"
        entry = f"{prefix} {name} {attribution} {row['annualised_return_pct']:+.1f}%"
        description = row.get("short_description")
        if not isinstance(description, str) or not description.strip():
            description = X_DESCRIPTION_FALLBACKS.get(row.get("vault_slug"))
        if description:
            entry += "\n" + " ".join(description.split())
        paragraphs.append(entry)
    paragraphs.append("👇 More 2026 top vaults in the thread below.")
    return "\n\n".join(paragraphs) + "\n"


def rank_vaults(vaults: pd.DataFrame, prices_path: Path, end_at: pd.Timestamp, edition: ChainEdition) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rank eligible vaults by calendar-year CAGR.

    Closed deposit or redemption windows do not disqualify a vault from this
    historical comparison. The standard withdrawal capacity warning still applies.
    A duplicate listing is dropped only when the listing it repeats also qualifies.

    :param vaults: Prepared vault metrics for the chain, indexed by chain-qualified ID.
    :param prices_path: Cleaned hourly share-price Parquet.
    :param end_at: Latest observation on the chain in the 2026 snapshot, in UTC.
    :param edition: Chain being ranked, with its duplicate listings.
    :return: Ranked metrics with first and last observations and percentage
        returns, followed by the usable hourly prices for drawing curves.
    """
    eligible = filter_eligible_vaults(vaults, end_at, CRITERIA)
    eligible = exclude_chart_risks(exclude_amm_pools(select_comparable_vaults(eligible), CRITERIA), CRITERIA)
    stablecoin = eligible["denomination"].map(lambda symbol: isinstance(symbol, str) and is_stablecoin_like(symbol))
    eligible = eligible.loc[stablecoin & eligible["current_nav"].ge(CRITERIA.min_tvl)]
    if eligible.empty:
        message = f"No {edition.name} vaults meet the 2026 snapshot eligibility criteria"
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
    redundant = [duplicate for duplicate, kept in edition.duplicate_listings.items() if duplicate in ranked.index and kept in ranked.index]
    return ranked.drop(index=redundant), prices


def render_chart(leaders: pd.DataFrame, prices: pd.DataFrame, end_at: pd.Timestamp, cache_dir: Path, path: Path, edition: ChainEdition) -> None:
    """Render the cumulative returns of the ranked vaults and Treasury bills.

    :param leaders: Ranked vault metrics in display order.
    :param prices: Usable hourly prices in long format.
    :param end_at: Snapshot cutoff in UTC.
    :param cache_dir: Cache for Treasury yields and logos.
    :param path: Output PNG, overwritten by the branded panel.
    :param edition: Chain being ranked.
    :raise ValueError: If Treasury yields do not cover the report window.
    """
    daily = calculate_daily_share_prices(prices.loc[prices["id"].isin(leaders.index)], preserve_first_price=True)
    chart_end = end_at.normalize()
    yields = fetch_treasury_bill_yields(cache_dir)
    if yields is None or yields.index.min() > START_AT or yields.loc[:chart_end].index.max() < chart_end - CRITERIA.max_data_age:
        raise ValueError(f"Treasury yields do not cover the ranking window through {chart_end.date()}")
    treasury_bills = calculate_treasury_bill_index(yields, chart_end)

    chain_logo = fetch_chain_logo_uri(edition.export_name, cache_dir / "logos")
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
        f"{edition.name} vaults with the highest returns (2026)",
        "Stablecoin vaults by CAGR · $100k+ TVL · At least 180 days of history",
        "",
        "tradingstrategy.ai/vaults",
        path,
        scale=CHART_SCALE,
    )


def main() -> None:
    """Read the explicit snapshot and write the chart, CSV and X draft."""
    setup_console_logging("info")
    chain_id = int(os.environ["CHAIN_ID"])
    if chain_id not in EDITIONS:
        message = f"CHAIN_ID must be one of {sorted(EDITIONS)}, got {chain_id}"
        raise ValueError(message)
    edition = EDITIONS[chain_id]
    cache_dir = Path(os.environ.get("CACHE_DIR", "~/.cache/tradingstrategy/vault-report")).expanduser()
    output_dir = Path(os.environ["OUTPUT_DIR"]).expanduser()
    data = load_vault_report_data(Path(os.environ["TOP_VAULTS_JSON"]).expanduser(), Path(os.environ["VAULT_PRICES_PARQUET"]).expanduser())
    vaults = data.vaults_df.loc[data.vaults_df["chain_id"].eq(chain_id)]
    end_at = vaults["end_date"].max()
    if pd.isna(end_at) or not START_AT < end_at < STOP_AT:
        message = f"Expected a {edition.name} snapshot with a 2026 cutoff"
        raise ValueError(message)

    ranked, prices = rank_vaults(vaults, data.prices_path, end_at, edition)
    leaders = ranked.head(CRITERIA.performance_chart_vaults)
    if leaders.empty:
        message = f"No eligible {edition.name} vaults have enough 2026 share-price history"
        raise ValueError(message)
    logger.info("%d vaults qualified through %s UTC", len(ranked), end_at)
    output_dir.mkdir(parents=True, exist_ok=True)
    render_chart(leaders, prices, end_at, cache_dir, output_dir / f"{edition.report_name}.png", edition)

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
    summary.to_csv(output_dir / f"{edition.report_name}.csv", float_format="%.4f")
    (output_dir / "x-post.txt").write_text(build_x_post(leaders, edition), encoding="utf-8")


if __name__ == "__main__":
    main()
