"""Generate three charts for reviewing the growth of vault strategies.

Refreshes the production top-vaults JSON and cleaned hourly price Parquet
using the monthly report's R2 configuration. Rejects either input when its
embedded timestamp is over three days old.

The charts use 105 completed weeks, giving observations 104 weeks apart.
Each funded vault has positive weekly average USD TVL. The monthly report's
TVL reader fills internal gaps and keeps missing values outside observed
history. The latest export supplies vault identities and tags for every
week, so the charts describe the history of the currently indexed cohort.

Run from the repository root with the production R2 credentials configured::

    source .local-test.env
    OUTPUT_DIR=/tmp/vault-strategy-growth poetry run python scripts/erc-4626/plot-vault-strategy-growth.py

Set `CACHE_DIR` to override the report download cache. The output directory
defaults to its `strategy-growth` subdirectory and receives three branded
PNGs and a JSON summary for the PR comments.
"""

import datetime
import json
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from eth_defi.compat import native_datetime_utc_now
from eth_defi.utils import setup_console_logging
from eth_defi.vault.strategy_tag import STRATEGY_TAG_METADATA, StrategyTag
from eth_defi.vault_report.branding import CHART_SCALE, PANEL_WIDTH, compose_chart_panel
from eth_defi.vault_report.charts import chart_renderer, render_figure_png
from eth_defi.vault_report.data import VaultReportData, fetch_vault_report_data_from_r2, read_vault_tvl_history
from eth_defi.vault_report.sections import BLACKLISTED_RISK, RWA_STRATEGY_TAGS
from eth_defi.vault_report.theme import DARK_THEME, apply_theme

logger = logging.getLogger(__name__)

MAX_AGE = datetime.timedelta(days=3)
WEEK_COUNT = 105
USD_PER_BILLION = 1e9
USD_PER_MILLION = 1e6
STRATEGY_TYPES = set(StrategyTag) - {StrategyTag.unknown, StrategyTag.staff_pick, StrategyTag.podcast_available}
CHARTS = {
    "vault-strategy-types-growth": (
        "The growth of vault strategy types over time",
        "Distinct strategy types and the funded vaults using them",
        "tradingstrategy.ai/vaults",
    ),
    "rwa-growth": (
        "The growth of RWA",
        "Funded vaults tagged for real-world asset strategies",
        "tradingstrategy.ai/vaults/strategies/rwa",
    ),
    "trading-growth": (
        "The growth of trading",
        "Funded vaults flagged as perpetual futures DEX trading vaults",
        "tradingstrategy.ai/vaults/strategies/perpetual-futures",
    ),
}


def validate_freshness(data: VaultReportData) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Check the actual export generation time and latest observation in the price Parquet.

    :param data: Production report inputs downloaded together from R2.
    :return: JSON generation time and price observation time, both in naive UTC.
    :raises ValueError: An input timestamp is missing, future dated or stale.
    """
    with data.prices_path.with_name("top_vaults_by_chain.json").open() as stream:
        generated_at = json.load(stream).get("generated_at") or pd.NaT
    with duckdb.connect() as connection:
        (latest_price,) = connection.execute('SELECT max("timestamp") FROM read_parquet(?)', [str(data.prices_path)]).fetchone()

    metadata_time = pd.to_datetime(generated_at, utc=True, errors="coerce").tz_localize(None)
    price_time = pd.to_datetime(latest_price, utc=True).tz_localize(None) if latest_price is not None else pd.NaT
    now = native_datetime_utc_now()
    for name, timestamp in {"Vault JSON generated": metadata_time, "Latest price row": price_time}.items():
        if pd.isna(timestamp) or not datetime.timedelta() <= now - timestamp <= MAX_AGE:
            raise ValueError(f"{name} must be within the last three days: {timestamp}")
        logger.info("%s: %s UTC", name, timestamp)
    return metadata_time, price_time


def summarise_cohort(tvl: pd.DataFrame) -> pd.DataFrame:
    """Summarise the weekly USD TVL and count of funds with positive weekly TVL.

    :param tvl: Weekly USD TVL, with one column per distinct vault id.
    :return: Weekly USD TVL and funded vault counts for this cohort.
    """
    return pd.DataFrame({"TVL (USD)": tvl.sum(axis=1), "Funded vaults": tvl.gt(0).sum(axis=1)})


def build_growth_series(vaults: pd.DataFrame, tvl: pd.DataFrame) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    """Measure the tagged, RWA and perpetual futures DEX cohorts.

    Strategy memberships can overlap. Count each vault once in a cohort,
    and count a strategy type when at least one member vault is funded.

    :param vaults: Latest eligible export metadata indexed by unique vault id.
    :param tvl: Weekly USD TVL with one column per indexed vault with history.
    :return: Chart series and a weekly Boolean matrix of present strategy tags.
    """
    tags = vaults["strategy_tags"].explode().dropna()
    memberships = tags[tags.isin(STRATEGY_TYPES)]
    tagged_tvl = tvl.loc[:, tvl.columns.intersection(memberships.index)]
    observed = memberships[memberships.index.isin(tagged_tvl.columns)]
    present = tagged_tvl.loc[:, observed.index].gt(0).T.groupby(observed.to_numpy(), sort=True).any().T
    all_strategies = summarise_cohort(tagged_tvl)
    all_strategies.insert(0, "Distinct strategy types", present.sum(axis=1))

    rwa_ids = tags[tags.isin(RWA_STRATEGY_TAGS)].index
    perp_ids = vaults.index[vaults["is_perp_dex"]]
    return {
        "vault-strategy-types-growth": all_strategies,
        "rwa-growth": summarise_cohort(tvl.loc[:, tvl.columns.intersection(rwa_ids)]),
        "trading-growth": summarise_cohort(tvl.loc[:, tvl.columns.intersection(perp_ids)]),
    }, present


def render_growth_chart(series: pd.DataFrame, name: str, raw_path: Path, output_path: Path) -> None:
    """Render a branded PNG with a separate axis for each growth metric.

    :param series: Weekly observations with one metric per column.
    :param name: Key selecting the chart title, subtitle and footer link.
    :param raw_path: Temporary PNG path for the unbranded Plotly render.
    :param output_path: Destination for the complete chart PNG.
    """
    theme = DARK_THEME
    rows = len(series.columns)
    fig = make_subplots(rows=rows, cols=1, shared_xaxes=True, vertical_spacing=0.12, subplot_titles=list(series.columns))
    apply_theme(fig, theme, PANEL_WIDTH, 280 * rows)
    fig.update_layout(showlegend=False, margin={"l": 100, "r": 53, "t": 42, "b": 50})
    fig.update_annotations(xanchor="left", x=0, font={"color": theme.text, "size": 24})
    colours = dict(zip(("Distinct strategy types", "TVL (USD)", "Funded vaults"), theme.series_colours[:3], strict=True))
    for row, (metric, values) in enumerate(series.items(), start=1):
        colour = colours[metric]
        axis = {"tickformat": ",d"}
        if metric == "TVL (USD)":
            divisor, suffix = (USD_PER_BILLION, "B") if values.max() >= USD_PER_BILLION else (USD_PER_MILLION, "M")
            values = values.div(divisor)
            axis = {"tickformat": "~g", "tickprefix": "$", "ticksuffix": suffix}
        fig.add_trace(go.Scatter(x=values.index, y=values, mode="lines", line={"color": colour, "width": 4}), row=row, col=1)
        fig.add_trace(
            go.Scatter(x=values.index[[0, -1]], y=values.iloc[[0, -1]], mode="markers", marker={"color": colour, "size": 10}),
            row=row,
            col=1,
        )
        fig.update_yaxes(row=row, col=1, side="left", rangemode="tozero", nticks=5, **axis)
    first, last = series.index[[0, -1]]
    fig.update_xaxes(range=[first - pd.Timedelta(weeks=2), last + pd.Timedelta(days=5)])
    fig.update_xaxes(row=rows, col=1, tickformat="%b %Y", dtick="M4", tick0=first.replace(day=1))
    title, subtitle, link = CHARTS[name]
    render_figure_png(fig, raw_path, scale=CHART_SCALE)
    compose_chart_panel(raw_path, theme, title, subtitle, f"Week ending {series.index[-1]:%Y-%m-%d}", link, output_path)


def main() -> None:
    """Refresh production vault data, aggregate weekly growth and render the PNGs."""
    setup_console_logging("info")
    cache_dir = Path(os.environ.get("CACHE_DIR", "~/.cache/tradingstrategy/vault-report")).expanduser()
    output_dir = Path(os.environ.get("OUTPUT_DIR", str(cache_dir / "strategy-growth"))).expanduser()
    data = fetch_vault_report_data_from_r2(cache_dir / "downloads", max_age=datetime.timedelta())
    metadata_time, price_time = validate_freshness(data)
    end_at = min(metadata_time, price_time, pd.Timestamp(data.data_end_at))
    last_week = end_at.to_period("W").start_time - pd.Timedelta(weeks=1)
    weeks = pd.date_range(end=last_week, periods=WEEK_COUNT, freq="W-MON")
    # Use the export's risk classification from the same snapshot as its tags.
    vaults = data.vaults_df.loc[data.vaults_df["risk"] != BLACKLISTED_RISK]
    if not vaults.index.is_unique:
        message = "Production vault ids must be unique"
        raise ValueError(message)
    tvl = read_vault_tvl_history(data.prices_path, list(vaults.index), weeks[0], end_at).reindex(weeks)
    if tvl.isna().all(axis=1).any():
        message = "Production price history has a week without any TVL observations"
        raise ValueError(message)
    tvl.index += pd.Timedelta(days=6)
    charts, present = build_growth_series(vaults, tvl)
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as temporary, chart_renderer():
        for name, series in charts.items():
            render_growth_chart(series, name, Path(temporary) / f"{name}.png", output_dir / f"{name}.png")

    summary = {
        "vault_json_generated_at_utc": metadata_time.isoformat(),
        "latest_price_at_utc": price_time.isoformat(),
        "first_week_ending": tvl.index[0].date().isoformat(),
        "last_week_ending": tvl.index[-1].date().isoformat(),
        "charts": {name: {"first": series.iloc[0].to_dict(), "last": series.iloc[-1].to_dict()} for name, series in charts.items()},
        "newly_represented_strategy_types": [STRATEGY_TAG_METADATA[StrategyTag(tag)]["label"] for tag in present.columns[present.iloc[-1] & ~present.iloc[0]]],
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    logger.info("Wrote three charts and source timestamps to %s", output_dir)


if __name__ == "__main__":
    main()
