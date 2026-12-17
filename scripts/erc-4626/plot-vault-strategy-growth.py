"""Generate standalone charts for reviewing the growth of vault strategies and curators.

Refreshes the production JSON, cleaned hourly and daily prices and vault
registry using the monthly report's trusted private R2 configuration.
Rejects inputs older than three days. Keep the checkout up to date with
the production scanner so it can deserialise the registry.

The charts use 105 completed weeks, giving observations 104 weeks apart.
The TVL series uses the website's weekly aggregation and latest known
balances, including tokenised funds and untagged vaults in the overview.
Innovation growth counts all recorded deployments across denominations,
even when they never had a price or a positive balance. Current tags
and flags apply retrospectively. Curator counts use the same snapshot's
attributions and combine each curator's stablecoin TVL across chains.

Run from the repository root with the production R2 credentials configured::

    source .local-test.env
    OUTPUT_DIR=/tmp/vault-strategy-growth poetry run python scripts/erc-4626/plot-vault-strategy-growth.py

Set `CACHE_DIR` to override the report download cache. The output directory
defaults to its `strategy-growth` subdirectory and receives one branded
PNG per metric and group and a JSON summary for the PR comments.
"""

import datetime
import json
import logging
import math
import os
from pathlib import Path

import duckdb
import pandas as pd
import plotly.graph_objects as go

from eth_defi.cloudflare_r2 import create_r2_client, fetch_r2_object_head
from eth_defi.compat import native_datetime_utc_now
from eth_defi.utils import setup_console_logging
from eth_defi.vault import vaultdb
from eth_defi.vault.strategy_tag import BASIS_TRADE_ALIAS, STRATEGY_TAG_METADATA, StrategyTag
from eth_defi.vault_report.branding import CHART_SCALE, PANEL_WIDTH, compose_chart_panel
from eth_defi.vault_report.charts import chart_renderer, render_figure_png
from eth_defi.vault_report.data import PERP_DEX_TRADING_VAULT_FLAG, TVL_OUTLIER_THRESHOLD, VaultReportData, fetch_r2_report_file, fetch_vault_report_data_from_r2
from eth_defi.vault_report.sections import RWA_STRATEGY_TAGS, TOKENISED_FUND_FLAG
from eth_defi.vault_report.theme import DARK_THEME, apply_theme

logger = logging.getLogger(__name__)

# Match the website's denomination fallback when the feed has no USD quote.
NON_USD_CURRENCIES = ("eur", "gbp", "jpy", "cad", "chf", "aud", "try", "sgd", "brl", "mxn", "zar")
BLACKLISTED_RISK_SCORE = 999
MAX_AGE = datetime.timedelta(days=3)
WEEK_COUNT = 105
MIN_CURATOR_TVL_USD = 10_000
USD_PER_BILLION = 1e9
USD_PER_MILLION = 1e6
STRATEGY_TYPES = set(StrategyTag) - {StrategyTag.unknown, StrategyTag.staff_pick, StrategyTag.podcast_available}
# Each image needs its own context when shared outside the PR.
CHARTS = {
    "vault-strategy-types-growth": {
        "Distinct strategy types": ("vault-strategy-types", "The growth of vault strategy types over time", "Distinct strategies in funded stablecoin vaults"),
        "Curators": ("vault-curators", "Number of vault curators", f"${MIN_CURATOR_TVL_USD:,}+ in stablecoin TVL per curator"),
        "TVL (USD)": ("vault-economic-growth", "Economic growth", "Stablecoin TVL in vaults and tokenised funds"),
        "Deployed vaults": ("vault-innovation-growth", "Innovation growth", "Total vaults deployed across all assets"),
    },
    "rwa-growth": {
        "TVL (USD)": ("rwa-economic-growth", "The growth of RWA", "Stablecoin TVL in real-world asset vaults"),
        "Deployed vaults": ("rwa-innovation-growth", "The growth of RWA", "Total real-world asset vaults deployed"),
    },
    "trading-growth": {
        "TVL (USD)": ("trading-economic-growth", "The growth of trading", "Stablecoin TVL in perpetual futures DEX vaults"),
        "Deployed vaults": ("trading-innovation-growth", "The growth of trading", "Total perpetual futures DEX vaults deployed"),
    },
}


def fetch_deployment_inputs(directory: Path) -> tuple[Path, Path]:
    """Download the full registry and daily crypto history from the report's private bucket.

    Only the scanner's trusted registry can be used because it is a Python pickle.
    The monthly report loader has already validated the R2 configuration.

    :param directory: Source-specific download cache beside the hourly prices.
    :return: Registry and daily price paths, refreshed on every run.
    :raises ValueError: A production object is absent or older than three days.
    """
    client = create_r2_client(
        endpoint_url=os.environ.get("R2_DATA_ENDPOINT_URL") or os.environ["R2_VAULT_METADATA_ENDPOINT_URL"],
        access_key_id=os.environ.get("R2_DATA_ACCESS_KEY_ID") or os.environ["R2_VAULT_METADATA_ACCESS_KEY_ID"],
        secret_access_key=os.environ.get("R2_DATA_SECRET_ACCESS_KEY") or os.environ["R2_VAULT_METADATA_SECRET_ACCESS_KEY"],
    )
    bucket = os.environ["R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME"]
    registry = directory / "vault-metadata-db.pickle"
    crypto = directory / "crypto-cleaned-vault-prices-1d.parquet"
    for path in (registry, crypto):
        key = os.environ.get("UPLOAD_PREFIX", "") + path.name
        head = fetch_r2_object_head(client, bucket, key)
        if not head or not datetime.timedelta() <= native_datetime_utc_now() - head["LastModified"].astimezone(datetime.UTC).replace(tzinfo=None) <= MAX_AGE:
            raise ValueError(f"Missing or stale production object: {key}")
        fetch_r2_report_file(client, bucket, key, path, max_age=datetime.timedelta())
    return registry, crypto


def read_deployments(registry: Path, price_paths: list[Path]) -> pd.DataFrame:
    """Find the earliest evidence of each deployment, independently of funding.

    Scanner discovery sometimes postdates imported history. Earlier price rows
    can move an ID's first observation back, but a price is never required.
    Omit unresolved leads and failed scan placeholders using the scanner's rule.

    :param registry: Trusted production vault database.
    :param price_paths: Cleaned hourly and daily Parquet histories.
    :return: Unique chain-qualified IDs with naive UTC first_seen, rwa and trading flags.
    """
    database = vaultdb.VaultDatabase.read(registry)
    records = [
        {
            "id": spec.as_string_id(),
            "first_seen": row["_detection_data"].first_seen_at,
            "rwa": bool(RWA_STRATEGY_TAGS.intersection(row.get("_strategy_tags") or ())),
            "trading": PERP_DEX_TRADING_VAULT_FLAG in (row.get("_flags") or ()),
        }
        for spec, row in database.rows.items()
        if not vaultdb._is_broken_row(row)
    ]
    if not records:
        message = "No deployments found in the production registry"
        raise ValueError(message)
    deployments = pd.DataFrame.from_records(records).set_index("id")
    if not deployments.index.is_unique:
        message = "Deployment IDs must be unique across the full registry"
        raise ValueError(message)
    logger.info("Found %d deployments, omitted %d failed scans and %d leads", len(deployments), len(database.rows) - len(deployments), len(database.leads))
    with duckdb.connect() as connection:
        prices = connection.execute('SELECT id, min("timestamp") AS first_price FROM read_parquet(?, union_by_name=true) GROUP BY id', [[str(path) for path in price_paths]]).df()
    dates = deployments[["first_seen"]].join(prices.set_index("id"))
    deployments["first_seen"] = dates.min(axis=1)
    if deployments["first_seen"].isna().any():
        message = "Expected dated deployments in the production registry"
        raise ValueError(message)
    return deployments


def count_deployments(deployments: pd.DataFrame, sundays: pd.DatetimeIndex) -> pd.DataFrame:
    """Count all vaults recorded before the next Monday, including pre-window deployments.

    :param deployments: One row per vault from :func:`read_deployments`.
    :param sundays: Week-ending dates at midnight UTC.
    :return: Cumulative deployment counts indexed by Sunday, with one column per chart.
    """
    starts = deployments["first_seen"]
    cutoffs = sundays + pd.Timedelta(days=1)
    cohorts = {
        "vault-strategy-types-growth": starts,
        "rwa-growth": starts[deployments["rwa"]],
        "trading-growth": starts[deployments["trading"]],
    }
    return pd.DataFrame({name: dates.sort_values().searchsorted(cutoffs, side="left") for name, dates in cohorts.items()}, index=sundays)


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


def denomination_usd_rate(vault: pd.Series) -> float:
    """Resolve the USD value of a denomination unit using the website's rate rules.

    See the frontend's `getVaultDenominationUsdRate
    <https://github.com/tradingstrategy-ai/frontend/blob/35d58a25c/src/lib/top-vaults/helpers.ts>`_.

    :param vault: Export record with denomination fields and an optional rate object.
    :return: USD per unit, or NaN for an unpriced non-USD currency.
    """
    if vault["protocol_slug"] == "kinexys" or vault["denomination"].strip().lower() == "usd":
        return 1.0
    quote = vault["denomination_token_rate"] or {}
    rate = quote.get("usd_rate")
    if rate is not None and math.isfinite(rate) and rate > 0:
        return rate
    currency = quote.get("native_rate_currency") or quote.get("source_currency")
    if currency:
        return 1.0 if currency.lower() == "usd" else math.nan
    names = [(vault[field] or "").strip().lower() for field in ("denomination_slug", "denomination", "normalised_denomination")]
    if any("usd" in name for name in names):
        return 1.0
    for code in NON_USD_CURRENCIES:
        if any(name.startswith(code) or name.endswith(code) or f"-{code}" in name or f"{code}-" in name for name in names):
            return math.nan
    return 1.0


def read_weekly_balances(prices_path: Path, rates: pd.Series, weeks: pd.DatetimeIndex) -> pd.DataFrame:
    """Aggregate all completed weekly balances as on the website's TVL by asset type page.

    Read the full history to seed the first displayed week. The website applies
    the current denomination rate to historical balances and carries the last
    valid weekly value forward even after the final observation.
    See `historical-tvl.ts <https://github.com/tradingstrategy-ai/frontend/blob/35d58a25c/src/lib/echarts/historical-tvl.ts>`_.

    :param prices_path: Production cleaned hourly Parquet.
    :param rates: USD per unit for each non-blacklisted vault id.
    :param weeks: Consecutive Monday dates in the chart window.
    :return: Weekly USD balances before carry-forward, including earlier weeks for seeding.
    """
    query = """
        WITH daily AS (
            SELECT id, CAST("timestamp" AS DATE) AS day, arg_max(total_assets, "timestamp") AS balance
            FROM read_parquet(?)
            WHERE total_assets >= 0 AND "timestamp" < ? AND id IN (SELECT unnest(?))
            GROUP BY id, day
        )
        SELECT id, date_trunc('week', day) AS week, avg(balance) AS balance
        FROM daily GROUP BY id, week
    """
    with duckdb.connect() as connection:
        weekly = connection.execute(query, [str(prices_path), weeks[-1] + pd.Timedelta(weeks=1), rates.index.tolist()]).df()
    balances = weekly.pivot(index="week", columns="id", values="balance").sort_index()
    usd = balances.mul(rates.loc[balances.columns], axis="columns")
    return usd.where(usd <= TVL_OUTLIER_THRESHOLD)


def summarise_cohort(tvl: pd.DataFrame) -> pd.DataFrame:
    """Summarise the weekly USD TVL and count of funds with positive weekly TVL.

    :param tvl: Weekly USD TVL, with one column per distinct vault id.
    :return: Weekly USD TVL and funded vault counts for this cohort.
    """
    return pd.DataFrame({"TVL (USD)": tvl.sum(axis=1), "Funded vaults": tvl.gt(0).sum(axis=1)})


def build_growth_series(vaults: pd.DataFrame, tvl: pd.DataFrame) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    """Measure the full export, RWA and perpetual futures DEX cohorts.

    Strategy memberships can overlap. Count each vault once in a cohort,
    and count a strategy type when at least one member vault is funded.

    :param vaults: Latest eligible export metadata indexed by unique vault id.
    :param tvl: Weekly USD TVL with one column per indexed vault with history.
    :return: Chart series and a weekly Boolean matrix of present strategy tags.
    """
    # The export publishes both names for the same strategy.
    tags = vaults["strategy_tags"].explode().dropna().replace({BASIS_TRADE_ALIAS: StrategyTag.carry_trade.value})
    memberships = tags[tags.isin(STRATEGY_TYPES)]
    tagged_tvl = tvl.loc[:, tvl.columns.intersection(memberships.index)]
    observed = memberships[memberships.index.isin(tagged_tvl.columns)]
    present = tagged_tvl.loc[:, observed.index].gt(0).T.groupby(observed.to_numpy(), sort=True).any().T
    all_strategies = summarise_cohort(tvl)
    all_strategies.insert(0, "Distinct strategy types", present.sum(axis=1))
    # Group by the export's curator slug across chains before applying the
    # threshold. Pandas drops vaults without an identified curator.
    curator_tvl = tvl.T.groupby(vaults["curator_slug"].replace("", None)).sum()
    all_strategies["Curators"] = curator_tvl.ge(MIN_CURATOR_TVL_USD).sum(axis=0)

    rwa_ids = tags[tags.isin(RWA_STRATEGY_TAGS)].index
    perp_ids = vaults.index[vaults["is_perp_dex"]]
    return {
        "vault-strategy-types-growth": all_strategies,
        "rwa-growth": summarise_cohort(tvl.loc[:, tvl.columns.intersection(rwa_ids)]),
        "trading-growth": summarise_cohort(tvl.loc[:, tvl.columns.intersection(perp_ids)]),
    }, present


def format_endpoint(value: float, metric: str) -> str:
    """Format a chart endpoint in USD or whole units.

    :param value: Unscaled weekly observation.
    :param metric: Column name distinguishing balances from counts.
    :return: Compact label for the first or last observation.
    """
    if metric != "TVL (USD)":
        return f"{value:,.0f}"
    if value >= USD_PER_BILLION:
        return f"${value / USD_PER_BILLION:.2f}B"
    if value >= USD_PER_MILLION:
        return f"${value / USD_PER_MILLION:.2f}M"
    return f"${value:,.0f}"


def annotate_endpoints(fig: go.Figure, values: pd.Series, plotted: pd.Series) -> None:
    """Label the first and last weekly values without covering the opening line.

    :param fig: Figure to annotate in place.
    :param values: Unscaled weekly balances or counts.
    :param plotted: The same series in display units.
    """
    opening = plotted.iloc[:12]
    below = opening.min() > plotted.max() * 0.15
    start_y = opening.min() if below else opening.max()
    for position, y, xshift, yshift in ((0, start_y, 0, -34 if below else 34), (-1, plotted.iloc[-1], 14, 0)):
        fig.add_annotation(
            x=values.index[position],
            y=y,
            text=f"<b>{format_endpoint(values.iloc[position], values.name)}</b>",
            showarrow=False,
            xanchor="left",
            xshift=xshift,
            yshift=yshift,
            font={"color": DARK_THEME.text, "size": 25},
        )


def render_growth_chart(values: pd.Series, name: str, output_dir: Path) -> None:
    """Render a single weekly metric with elapsed months, units and endpoint labels.

    :param values: Weekly USD balances or counts, indexed by Sunday and named by metric.
    :param name: Group key selecting the chart caption.
    :param output_dir: Destination for the standalone branded PNG.
    """
    theme = DARK_THEME
    metric = values.name
    filename, title, subtitle = CHARTS[name][metric]
    output_path = output_dir / f"{filename}.png"
    colour = theme.series_colours[("Distinct strategy types", "TVL (USD)", "Deployed vaults", "Curators").index(metric)]
    fig = go.Figure()
    apply_theme(fig, theme, PANEL_WIDTH, 510)
    # Dollar labels need more space to the right of the final point than counts.
    fig.update_layout(showlegend=False, margin={"l": 100, "r": 155 if metric == "TVL (USD)" else 110, "t": 28, "b": 60})
    axis = {"tickformat": ",d"}
    plotted = values
    if metric == "TVL (USD)":
        divisor, suffix = (USD_PER_BILLION, "B") if values.max() >= USD_PER_BILLION else (USD_PER_MILLION, "M")
        plotted = values.div(divisor)
        axis = {"tickformat": "~g", "tickprefix": "$", "ticksuffix": suffix}

    fig.add_trace(go.Scatter(x=values.index, y=plotted, mode="lines", line={"color": colour, "width": 4}))
    fig.add_trace(go.Scatter(x=values.index[[0, -1]], y=plotted.iloc[[0, -1]], mode="markers", marker={"color": colour, "size": 12}))
    # Place the opening label clear of price swings in the first few weeks.
    annotate_endpoints(fig, values, plotted)
    fig.update_yaxes(side="left", rangemode="tozero", nticks=6, **axis)
    first, last = values.index[[0, -1]]
    # Each 13-week quarter spans three months in the two-year window.
    ticks = values.index[::13]
    fig.update_xaxes(
        range=[first - pd.Timedelta(weeks=2), last + pd.Timedelta(days=5)],
        tickmode="array",
        tickvals=ticks,
        ticktext=[f"Month {quarter * 3}" for quarter in range(len(ticks))],
    )
    render_figure_png(fig, output_path, scale=CHART_SCALE)
    compose_chart_panel(output_path, theme, title, subtitle, "", "tradingstrategy.ai/vaults", output_path)


def summarise_coverage(vaults: pd.DataFrame, rates: pd.Series, tvl: pd.DataFrame) -> dict:
    """Reconcile the website's current snapshot with the chart populations.

    :param vaults: Non-blacklisted vaults in the latest export.
    :param rates: USD conversion rates indexed by vault id.
    :param tvl: Weekly USD balances including carried values.
    :return: Current NAV totals, fund NAV and historical tagged subsets.
    """
    # The website's headline is a snapshot, separate from the last completed week.
    current = vaults["current_nav"] * rates
    current = current[current.between(0, TVL_OUTLIER_THRESHOLD)]
    funds = vaults["flags"].apply(lambda flags: TOKENISED_FUND_FLAG in (flags or []))
    tagged = vaults["strategy_tags"].explode().isin(STRATEGY_TYPES | {BASIS_TRADE_ALIAS}).groupby(level=0).any()
    tagged_history = summarise_cohort(tvl.loc[:, tagged.reindex(tvl.columns)])
    return {
        "non_blacklisted_count": len(vaults),
        "current_count": len(current),
        "current_tvl_usd": current.sum(),
        "current_fund_nav_usd": current[funds.reindex(current.index)].sum(),
        "latest_week_fund_nav_usd": tvl.loc[:, funds.reindex(tvl.columns)].iloc[-1].sum(),
        "tagged_vaults": {"first": tagged_history.iloc[0].to_dict(), "last": tagged_history.iloc[-1].to_dict()},
    }


def summarise_charts(charts: dict[str, pd.DataFrame], vaults: pd.DataFrame, observed_tvl: pd.DataFrame) -> dict:
    """Compare chart endpoints with balances observed in those weeks.

    :param charts: Plotted weekly series with carried balances.
    :param vaults: Non-blacklisted export records indexed by vault id.
    :param observed_tvl: Weekly USD balances before filling missing weeks.
    :return: First and last metrics with and without carried balances per chart.
    """
    observed, _ = build_growth_series(vaults, observed_tvl.iloc[[0, -1]])
    return {
        name: {
            "first": series.iloc[0].to_dict(),
            "last": series.iloc[-1].to_dict(),
            "first_without_carry": observed[name].iloc[0].to_dict(),
            "last_without_carry": observed[name].iloc[-1].to_dict(),
        }
        for name, series in charts.items()
    }


def fetch_growth_charts(vaults: pd.DataFrame, tvl: pd.DataFrame, prices_path: Path) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    """Combine stablecoin economics with deployments from the complete registry.

    :param vaults: Non-blacklisted stablecoin export rows.
    :param tvl: Weekly USD balances indexed by Sunday.
    :param prices_path: Cleaned hourly Parquet in the production download cache.
    :return: Metrics per chart, including funded counts for comparison, and strategy presence.
    """
    charts, present = build_growth_series(vaults, tvl)
    registry, crypto = fetch_deployment_inputs(prices_path.parent)
    counts = count_deployments(read_deployments(registry, [prices_path, crypto]), tvl.index)
    for name, series in charts.items():
        series["Deployed vaults"] = counts[name]
    return charts, present


def main() -> None:
    """Refresh production vault data, aggregate weekly growth and render the PNGs."""
    setup_console_logging("info")
    cache_dir = Path(os.environ.get("CACHE_DIR", "~/.cache/tradingstrategy/vault-report")).expanduser()
    output_dir = Path(os.environ.get("OUTPUT_DIR", str(cache_dir / "strategy-growth"))).expanduser()
    data = fetch_vault_report_data_from_r2(cache_dir / "downloads", max_age=datetime.timedelta())
    metadata_time, price_time = validate_freshness(data)
    end_at = min(metadata_time, price_time, pd.Timestamp(data.data_end_at))
    weeks = pd.date_range(end=end_at.to_period("W").start_time, periods=WEEK_COUNT + 1, freq="W-MON")[:-1]
    # Use the export's risk classification from the same snapshot as its tags.
    vaults = data.vaults_df.loc[data.vaults_df["risk_numeric"] != BLACKLISTED_RISK_SCORE]
    if not data.vaults_df.index.is_unique:
        message = "Production vault ids must be unique"
        raise ValueError(message)
    rates = vaults.apply(denomination_usd_rate, axis=1)
    weekly = read_weekly_balances(data.prices_path, rates, weeks)
    if weekly.reindex(weeks).isna().all(axis=1).any():
        message = "Production price history has a week without any TVL observations"
        raise ValueError(message)
    tvl = weekly.ffill().loc[weeks]
    tvl.index += pd.Timedelta(days=6)
    charts, present = fetch_growth_charts(vaults, tvl, data.prices_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    with chart_renderer():
        for name, series in charts.items():
            # Keep funded counts in the audit summary only.
            for metric in CHARTS[name]:
                render_growth_chart(series[metric], name, output_dir)

    summary = {
        "export_count": len(data.vaults_df),
        **summarise_coverage(vaults, rates, tvl),
        "vault_json_generated_at_utc": metadata_time.isoformat(),
        "latest_price_at_utc": price_time.isoformat(),
        "first_week_ending": tvl.index[0].date().isoformat(),
        "last_week_ending": tvl.index[-1].date().isoformat(),
        "charts": summarise_charts(charts, vaults, weekly.loc[weeks]),
        "newly_represented_strategy_types": [STRATEGY_TAG_METADATA[StrategyTag(tag)]["label"] for tag in present.columns[present.iloc[-1] & ~present.iloc[0]]],
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    logger.info("Wrote standalone charts and source timestamps to %s", output_dir)


if __name__ == "__main__":
    main()
