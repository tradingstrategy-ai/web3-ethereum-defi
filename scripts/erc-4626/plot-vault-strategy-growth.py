"""Generate standalone charts for reviewing the growth of vault strategies and curators.

Refreshes the production JSON, cleaned hourly and daily prices and vault
registry using the monthly report's trusted private R2 configuration.
Rejects inputs older than three days. Keep the checkout up to date with
the production scanner so it can deserialise the registry.

The charts use 105 completed weeks, giving observations 104 weeks apart.
The TVL series uses the website's weekly aggregation and latest known
balances, including tokenised funds and untagged vaults in the overview.
Deployment counts include all recorded vaults across denominations,
even when they never had a price or a positive balance. The market chart
compares these counts with cumulative US mutual fund and ETF openings
since 2018, the first year of recorded vault deployments. Current tags
and flags apply retrospectively. Curator counts use the same snapshot's
attributions and combine each curator's stablecoin TVL across chains.
The profit chart ranks vaults separately within each protocol on their
2026 annualised returns through the last completed week of the snapshot.
Each protocol contributes at least one vault, rounding its top quarter up.
Where the external fee schedule is incomplete, use the share-price return.

Run from the repository root with the production R2 credentials configured::

    source .local-test.env
    OUTPUT_DIR=/tmp/vault-strategy-growth poetry run python scripts/erc-4626/plot-vault-strategy-growth.py

Set `CACHE_DIR` to override the report download cache. The output directory
defaults to its `strategy-growth` subdirectory and receives one branded
PNG per metric and group, the full protocol ranking as a CSV and a JSON
summary for the PR comments. For Euler Earn, configure the relevant JSON_RPC_*
archive endpoints. MAX_WORKERS limits concurrent withdrawal queue reads (default 4).
Lending vaults without verified withdrawal capacity are omitted.
"""

import datetime
import json
import logging
import math
import os
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb
import pandas as pd
import plotly.graph_objects as go
from eth_typing import HexAddress
from joblib import Parallel, delayed
from web3.exceptions import Web3Exception

from eth_defi.cloudflare_r2 import create_r2_client, fetch_r2_object_head
from eth_defi.compat import native_datetime_utc_now
from eth_defi.provider.env import read_json_rpc_url
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.research.vault_metrics import calculate_net_profit
from eth_defi.types import Percent
from eth_defi.utils import setup_console_logging
from eth_defi.vault import vaultdb
from eth_defi.vault.fee import FeeData, VaultFeeMode
from eth_defi.vault.flag import BAD_FLAGS, get_vault_special_flags
from eth_defi.vault.strategy_tag import BASIS_TRADE_ALIAS, STRATEGY_TAG_METADATA, StrategyTag
from eth_defi.vault_report.benchmarks import fetch_treasury_bill_yields, get_latest_yield
from eth_defi.vault_report.branding import CHART_SCALE, PANEL_WIDTH, compose_chart_panel
from eth_defi.vault_report.charts import chart_renderer, render_figure_png
from eth_defi.vault_report.data import PERP_DEX_TRADING_VAULT_FLAG, TVL_OUTLIER_THRESHOLD, VaultReportData, fetch_r2_report_file, fetch_vault_report_data_from_r2
from eth_defi.vault_report.sections import ANNUAL_MIN_HISTORY, LENDING, LENDING_PROTOCOL_SLUGS, LENDING_STRATEGY_TAGS, RWA_STRATEGY_TAGS, TOKENISED_FUND_FLAG, ReportCriteria, exclude_chart_risks, exclude_withdrawal_capacity_warnings, is_blacklisted, select_tvl_history_vaults
from eth_defi.vault_report.theme import DARK_THEME, apply_theme
from eth_defi.vault_report.vault_probes import CALL_ERRORS, fetch_euler_earn_facts

logger = logging.getLogger(__name__)

# Match the website's denomination fallback when the feed has no USD quote.
NON_USD_CURRENCIES = ("eur", "gbp", "jpy", "cad", "chf", "aud", "try", "sgd", "brl", "mxn", "zar")
MAX_AGE = datetime.timedelta(days=3)
WEEK_COUNT = 105
MIN_CURATOR_TVL_USD = 10_000
MIN_PROFIT_TVL_USD = 25_000
MIN_REDEEMABLE_SHARE = Decimal("0.15")
# The report assigns only one group. Include credit vaults listed under RWA
# and lending wrappers whose adapters had no strategy tags in this export.
CREDIT_TAGS = LENDING_STRATEGY_TAGS | {StrategyTag.rwa_credit, StrategyTag.rwa_lending, StrategyTag.unsecured_credit, StrategyTag.lending_looping}
CREDIT_PROTOCOLS = LENDING_PROTOCOL_SLUGS | {"maple", "truefi", "wildcat", "csigma-finance", "bulla-network", "kiln", "superform", "cap", "usdai"}
# Keep the AQRU receivables pool out pending review of the overdue loans,
# even if a future export records a temporary cash buffer. No catalogue ban.
# https://alearesearch.io/reports/benchmark/maple-q3-2026
AQRU_POOL_ID = "1-0xe9d33286f0e37f517b1204aa6da085564414996d"
PROFIT_YEAR = 2026
QUARTILES = 4
USD_PER_BILLION = 1e9
USD_PER_MILLION = 1e6
STRATEGY_TYPES = set(StrategyTag) - {StrategyTag.unknown, StrategyTag.staff_pick, StrategyTag.podcast_available}
#: Annual gross openings from the Investment Company Institute's
#: `2026 Investment Company Fact Book, figure 2.11 <https://www.ici.org/system/files/2026-04/2026-factbook.pdf#page=35>`_.
#: Start with the first year in the vault registry and append completed years as ICI publishes them.
US_FUND_OPENINGS = {2018: 605, 2019: 536, 2020: 598, 2021: 749, 2022: 696, 2023: 690, 2024: 913, 2025: 1_233}
#: Gross openings from January to September 2026 in the
#: `ISS Market Intelligence breakdown <https://www.issmarketintelligence.com/wp-content/uploads/2026/11/image.png>`_.
#: Include active and passive mutual funds and ETFs. Exclude the 40 semi-liquid funds.
US_FUND_OPENINGS_SEP_2026 = 84 + 15 + 933 + 183
# Each image needs its own context when shared outside the PR.
CHARTS = {
    "vault-strategy-types-growth": {
        "Distinct strategy types": ("vault-strategy-types", "Strategy types utilised by vaults", "Distinct strategies in funded stablecoin vaults"),
        "Curators": ("vault-curators", "Number of vault curators", f"${MIN_CURATOR_TVL_USD:,}+ in stablecoin TVL per curator"),
        "TVL (USD)": ("vault-economic-growth", "Economic growth", "Stablecoin TVL in vaults and tokenised funds"),
        "Deployed vaults": ("vault-innovation-growth", "Vaults deployed", "Cumulative launches since 2018, including unfunded vaults"),
    },
    "rwa-growth": {
        "TVL (USD)": ("rwa-economic-growth", "RWA vault total TVL", "Stablecoin TVL in real-world asset vaults"),
        "Deployed vaults": ("rwa-innovation-growth", "RWA vault count", "Total real-world asset vaults deployed"),
    },
    "trading-growth": {
        "TVL (USD)": ("trading-economic-growth", "Perpetual futures DEX vault TVL", "Stablecoin TVL in perpetual futures DEX vaults"),
        "Deployed vaults": ("trading-innovation-growth", "Actively trading vault count", "Perpetual futures DEX vault deployments, including inactive vaults"),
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


def validate_snapshot(data: VaultReportData) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Check unique vault IDs, export generation time and the latest price timestamp.

    :param data: Production report inputs downloaded together from R2.
    :return: JSON generation time and price observation time, both in naive UTC.
    :raises ValueError: Vault IDs repeat or an input timestamp is missing, future dated or stale.
    """
    if not data.vaults_df.index.is_unique:
        message = "Production vault IDs must be unique"
        raise ValueError(message)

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
    :raises ValueError: A week in the chart window has no usable balances.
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
    usd = usd.where(usd <= TVL_OUTLIER_THRESHOLD)
    if usd.reindex(weeks).isna().all(axis=1).any():
        message = "Production price history has a week without any TVL observations"
        raise ValueError(message)
    return usd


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


def annualise_vault_return(row: pd.Series) -> Percent:
    """Annualise the return over a vault's actual price history in the calendar year.

    :param row: Compounded growth factor, UTC timestamps and exported net fees.
    :return: Fractional CAGR after known fees, or share-price CAGR for incomplete fees.
    """
    fees = row["net_fees"]
    gain = row["growth"] - 1
    if fees and fees["fee_mode"]:
        # The net schedule only charges fees still due outside the share price.
        schedule = FeeData(**{**fees, "fee_mode": VaultFeeMode(fees["fee_mode"])})
        if schedule.can_calculate_investor_net_performance():
            gain = calculate_net_profit(row["start_at"], row["end_at"], 1.0, row["growth"], schedule.management, schedule.performance, schedule.deposit, schedule.withdraw)
    years = (row["end_at"] - row["start_at"]) / pd.Timedelta(days=365.25)
    return max(0.0, 1 + gain) ** (1 / years) - 1


def has_redemption_warning(row: pd.Series) -> bool:
    """Check the export's current withdrawal pause, including older undifferentiated warnings.

    The export stores the combined pause warning in the limit and the
    affected direction in the observation. A deposit-only pause still
    allows withdrawals.

    :param row: Vault metadata with optional withdrawal limit and observation.
    :return: Whether withdrawals are paused or an older pause warning has no scope.
    """
    limit = row.get("withdrawal_capacity_limit")
    observation = row.get("withdrawal_capacity_observation")
    limit = limit if isinstance(limit, dict) else {}
    observation = observation if isinstance(observation, dict) else {}
    if limit.get("withdrawals_paused") or observation.get("withdrawals_paused"):
        return True
    paused = limit.get("pause_warning") or observation.get("pause_warning")
    deposits = limit.get("deposits_paused") or observation.get("deposits_paused")
    return bool(paused and not deposits and limit.get("withdrawals_paused") is None and observation.get("withdrawals_paused") is None)


def has_lending_capacity(row: pd.Series) -> bool:
    """Require a measured withdrawal limit for lending and credit strategies.

    :param row: Exported vault metadata, including the report group and tags.
    :return: True for other strategies or lenders meeting the immediate exit threshold.
    """
    tags = row.get("strategy_tags")
    credit = isinstance(tags, (list, tuple, set, frozenset)) and not CREDIT_TAGS.isdisjoint(tags)
    if not credit and row.get("group") != LENDING and row.get("protocol_slug") not in CREDIT_PROTOCOLS:
        return True

    limit = row.get("withdrawal_capacity_limit")
    observation = row.get("withdrawal_capacity_observation")
    if not isinstance(limit, dict) or not isinstance(observation, dict) or observation.get("status") != "measured":
        return False
    if limit.get("capacity_warning") is not False:
        return False
    # Compare the same observation's two denomination-token amounts. Idle
    # cash and stale observations cannot prove capacity. As in the export's
    # assess_withdrawal_capacity(), reject amounts above the entire balance.
    try:
        assets = Decimal(str(limit.get("current_tvl")))
        available = Decimal(str(limit.get("current_capacity")))
    except InvalidOperation:
        return False
    return assets.is_finite() and available.is_finite() and assets > 0 and MIN_REDEEMABLE_SHARE * assets <= available <= assets


def fetch_euler_earn_capacity(vault_id: str, block: int) -> bool:
    """Check all Euler Earn strategies at the closing price block.

    :param vault_id: Chain ID and vault address separated by a hyphen.
    :param block: Historical block recorded with the closing balance.
    :return: False for inaccessible strategies, blacklisted positions or failed reads.
    :raises ValueError: If the required chain has no RPC endpoint or the chain ID differs.
    """
    chain, address = vault_id.split("-", 1)
    chain_id = int(chain)
    # Configuration errors must stop the report instead of silently removing
    # an entire chain from the ranking.
    web3 = create_multi_provider_web3(read_json_rpc_url(chain_id))
    if web3.eth.chain_id != chain_id:
        raise ValueError(f"Expected an RPC endpoint for chain {chain_id}")
    try:
        positions, total, idle = fetch_euler_earn_facts(web3, HexAddress(address), chain_id, block)
    except (*CALL_ERRORS, Web3Exception, OSError, RuntimeError) as exc:
        logger.warning("Excluding %s: cannot verify Euler Earn withdrawals at block %d (%s)", vault_id, block, type(exc).__name__)
        return False

    available = idle
    for position in positions:
        if position.kind != "euler_strategy":
            continue
        if position.redeemable is None or get_vault_special_flags(position.market) & BAD_FLAGS:
            return False
        available += position.redeemable
    return total > 0 and math.isfinite(available) and available >= float(MIN_REDEEMABLE_SHARE) * total


def filter_lending_capacity(candidates: pd.DataFrame, blocks: pd.Series, max_workers: int) -> pd.DataFrame:
    """Screen lenders before computing the size of each protocol's quartile.

    :param candidates: Funded vaults with enough history and no active warnings.
    :param blocks: Closing block numbers indexed by vault ID.
    :param max_workers: Maximum concurrent Euler Earn strategy reads.
    :return: Eligible vaults with the original index.
    """
    keep = candidates.apply(has_lending_capacity, axis=1)
    # Euler Earn exports have no owner-independent capacity reader. Only
    # replace an unsupported observation, never override a measured failure.
    pending = []
    for vault_id, row in candidates.loc[~keep].iterrows():
        observation = row.get("withdrawal_capacity_observation")
        features = row.get("features")
        if row.get("protocol_slug") != "euler" or not isinstance(features, (list, tuple, set)) or "euler_earn_like" not in features:
            continue
        if not isinstance(observation, dict) or observation.get("status") != "unsupported":
            continue
        if pd.notna(blocks[vault_id]):
            pending.append(vault_id)
    if pending:
        keep.loc[pending] = Parallel(n_jobs=max_workers, backend="threading")(delayed(fetch_euler_earn_capacity)(vault_id, int(blocks[vault_id])) for vault_id in pending)
    return candidates.loc[keep]


def read_annual_returns(prices_path: Path, vault_ids: pd.Index, through: pd.Timestamp, max_data_age: datetime.timedelta) -> pd.DataFrame:
    """Compound cleaned returns and read each vault's closing balance.

    The first price of the year is the starting point. Its own hourly
    return spans the year boundary and must not enter the product.

    :param prices_path: Cleaned stablecoin share price Parquet.
    :param vault_ids: Eligible chain-qualified IDs.
    :param through: Last completed Sunday in UTC, inclusive.
    :param max_data_age: Maximum age of the final observation at the end of the window.
    :return: Growth factors, start and end times, closing assets and blocks
        indexed by vault ID for vaults with enough history and a recent balance.
    """
    query = """
        WITH intervals AS (
            SELECT id, "timestamp", total_assets, block_number,
                   CASE WHEN isfinite(returns_1h) AND returns_1h >= -1 THEN 1 + returns_1h END AS factor,
                   lag("timestamp") OVER (PARTITION BY id ORDER BY "timestamp") AS previous_at
            FROM read_parquet(?)
            WHERE "timestamp" >= ? AND "timestamp" < ? AND id IN (SELECT unnest(?))
        )
        SELECT id, min(previous_at) FILTER (WHERE factor IS NOT NULL) AS start_at,
               max("timestamp") FILTER (WHERE factor IS NOT NULL) AS end_at,
               product(factor) AS growth, arg_max_null(total_assets, "timestamp") AS closing_assets,
               arg_max_null(block_number, "timestamp") AS closing_block
        FROM intervals
        WHERE previous_at IS NOT NULL
        GROUP BY id
        HAVING end_at - start_at >= ? AND max("timestamp") >= ?
    """
    start = pd.Timestamp(PROFIT_YEAR, 1, 1)
    stop = min(through + pd.Timedelta(days=1), pd.Timestamp(PROFIT_YEAR + 1, 1, 1))
    with duckdb.connect() as connection:
        return connection.execute(query, [str(prices_path), start, stop, vault_ids.tolist(), ANNUAL_MIN_HISTORY, stop - max_data_age]).df().set_index("id")


def calculate_protocol_profit(prices_path: Path, vaults: pd.DataFrame, rates: pd.Series, through: pd.Timestamp, *, max_workers: int = 4) -> pd.DataFrame:
    """Average the highest quarter of vault CAGRs in each identified protocol.

    Exclude blacklist entries, active withdrawal-capacity warnings and
    redemption pauses. Lenders must have at least 15% redeemable. Require
    at least $25,000 in the latest balance at the cutoff, using the same
    conversion rates as the TVL charts. Apply the annual report's maximum
    data age to the closing balance, even if its return is missing.
    Use the annual report's minimum history and chart risk rules. Compound
    cleaned returns only for intervals wholly inside the year. A direct
    share price ratio would reintroduce jumps filtered by the price cleaner.
    Rank every identified protocol with at least one eligible vault.
    Round the selected count up and split boundary ties, which have identical returns.

    :param prices_path: Cleaned stablecoin share price Parquet.
    :param vaults: Snapshot metadata indexed by chain-qualified vault id.
    :param rates: USD per denomination unit indexed by vault id.
    :param through: Last completed Sunday in UTC, inclusive.
    :param max_workers: Maximum concurrent Euler Earn strategy reads.
    :return: Average fractional CAGR (descending) indexed by protocol name,
        with selected and eligible vault counts.
    """
    flagged = vaults["flags"].apply(lambda flags: bool(BAD_FLAGS.intersection(flags or ())))
    eligible = vaults["protocol_identified"] & ~is_blacklisted(vaults) & ~flagged & (vaults.index != AQRU_POOL_ID)
    criteria = ReportCriteria()
    candidates = exclude_chart_risks(vaults.loc[eligible], criteria)
    candidates = exclude_withdrawal_capacity_warnings(candidates)
    if not candidates.empty:
        candidates = candidates.loc[~candidates.apply(has_redemption_warning, axis=1)]
    if candidates.empty:
        raise ValueError(f"No eligible vault candidates in {PROFIT_YEAR}")
    prices = read_annual_returns(prices_path, candidates.index, through, criteria.max_data_age)
    # Keep the final balance even if its return is missing. An earlier peak
    # must not qualify a vault that has since lost its deposits.
    tvl = prices["closing_assets"] * rates.reindex(prices.index)
    prices = prices.loc[tvl.ge(MIN_PROFIT_TVL_USD) & tvl.le(TVL_OUTLIER_THRESHOLD)]
    if prices.empty:
        raise ValueError(f"No funded vaults with enough price history in {PROFIT_YEAR}")
    candidates = filter_lending_capacity(candidates.loc[prices.index], prices["closing_block"], max_workers)
    if candidates.empty:
        message = "No vaults pass the withdrawal capacity checks"
        raise ValueError(message)
    returns = prices.loc[candidates.index].join(candidates[["protocol_label", "net_fees"]])
    returns["cagr"] = returns.apply(annualise_vault_return, axis=1)
    groups = returns.groupby("protocol_label")["cagr"]
    counts = groups.transform("size")
    limit = (counts + QUARTILES - 1) // QUARTILES
    selected = returns.loc[groups.rank(method="first", ascending=False) <= limit]
    result = selected.groupby("protocol_label")["cagr"].agg(average_cagr="mean", selected="size")
    result["eligible"] = groups.size()
    return result.sort_values("average_cagr", ascending=False, kind="stable")


def render_protocol_profit(profit: pd.DataFrame, treasury_bill_yield: Percent, output_dir: Path) -> None:
    """Render the highest average top-quartile CAGRs and export the full ranking.

    :param profit: Ranked protocol returns from :func:`calculate_protocol_profit`.
    :param treasury_bill_yield: Latest 3-month US Treasury bill yield on or before the chart cutoff.
    :param output_dir: Destination for the standalone branded PNG and CSV.
    """
    theme = DARK_THEME
    top = profit.head(ReportCriteria().yield_top_protocols).iloc[::-1]
    fig = go.Figure()
    apply_theme(fig, theme, PANEL_WIDTH, 54 * len(top) + 60)
    fig.update_layout(showlegend=True, margin={"l": 350, "r": 130, "t": 55, "b": 45}, legend={"orientation": "h", "x": 1, "xanchor": "right", "y": 1.025, "yanchor": "bottom"}, bargap=0.4)
    fig.add_trace(
        go.Bar(
            y=top.index,
            x=top["average_cagr"],
            showlegend=False,
            orientation="h",
            marker_color=[theme.positive if value >= 0 else theme.negative for value in top["average_cagr"]],
            texttemplate="<b>%{x:.1%}</b>",
            textposition="outside",
            cliponaxis=False,
            textfont={"size": 24, "color": theme.text},
        )
    )
    fig.add_vline(x=treasury_bill_yield, line_color=theme.benchmark, line_width=3, line_dash="dash", showlegend=True, name=f"US 3M T-bill · {treasury_bill_yield:.2%}")
    for row in top.itertuples():
        fig.add_annotation(xref="paper", x=0, xshift=-330, xanchor="left", y=row.Index, text=f"<b>{row.Index}</b>", font={"size": 23, "color": theme.text}, showarrow=False)
    labels = [f"{row.selected} of {row.eligible}  " for row in top.itertuples()]
    fig.update_yaxes(side="left", tickvals=top.index, ticktext=labels, tickfont={"size": 21}, showgrid=False)
    fig.update_xaxes(rangemode="tozero", tickformat=".0%", nticks=6, showgrid=True, gridcolor=theme.grid)
    path = output_dir / "vault-protocol-profit.png"
    render_figure_png(fig, path, scale=CHART_SCALE)
    compose_chart_panel(path, theme, "Top 25% most profitable vaults on most profitable protocols", f"Average {PROFIT_YEAR} CAGR · Stablecoin vaults · ${MIN_PROFIT_TVL_USD:,}+ TVL · Lending ≥{MIN_REDEEMABLE_SHARE:.0%} redeemable · Counts rounded up", "", "tradingstrategy.ai/vaults", path)
    profit.assign(average_cagr=profit["average_cagr"] * 100).to_csv(path.with_suffix(".csv"), index_label="Protocol", header=[f"Average {PROFIT_YEAR} CAGR (%)", "Selected vaults", "Eligible vaults"], float_format="%.4f")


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


def annotate_endpoints(fig: go.Figure, values: pd.Series, plotted: pd.Series, *, label_above: bool = False) -> None:
    """Label the first and last weekly values without covering the opening line.

    :param fig: Figure to annotate in place.
    :param values: Unscaled weekly balances or counts.
    :param plotted: The same series in display units.
    :param label_above: Reserve space below the opening value for the fund comparison.
    """
    opening = plotted.iloc[:12]
    below = not label_above and opening.min() > plotted.max() * 0.15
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


def add_us_fund_launches(fig: go.Figure, first: pd.Timestamp, last: pd.Timestamp) -> None:
    """Compare cumulative launches on the same axis as vault deployments.

    Add the provisional ISS figure to the previous ICI year-end total after
    accumulating annual openings so it cannot inflate subsequent years.

    :param fig: Market deployment chart with the vault line and endpoint markers.
    :param first: First week ending in the chart window.
    :param last: Last completed week ending in the chart window.
    """
    launches = pd.Series(US_FUND_OPENINGS).sort_index().cumsum()
    launches.index = pd.to_datetime(launches.index.astype(str) + "-12-31")
    provisional_date = pd.Timestamp("2026-09-30")
    launches.loc[provisional_date] = launches.loc["2025-12-31"] + US_FUND_OPENINGS_SEP_2026
    launches = launches.sort_index()
    visible = launches.loc[first:last]
    if visible.empty:
        return

    fig.update_traces(name="Vaults", showlegend=True, selector={"mode": "lines"})
    fig.update_traces(showlegend=False, selector={"mode": "markers"})
    fig.add_trace(
        go.Scatter(
            name="US mutual funds and ETFs launched (ICI, ISS)",
            x=visible.index,
            y=visible,
            mode="lines+markers+text",
            line={"color": DARK_THEME.benchmark, "width": 4, "dash": "dash"},
            marker={"size": 12},
            text=[f"<b>{count:,}</b> (provisional)" if date == provisional_date else f"<b>{count:,}</b>" for date, count in visible.items()],
            textposition="top center",
            textfont={"size": 23, "color": DARK_THEME.text},
            cliponaxis=False,
        )
    )
    fig.update_layout(showlegend=True, legend={"orientation": "h", "x": 0, "y": 1.05, "yanchor": "bottom"}, height=580, margin_t=90)


def render_growth_chart(values: pd.Series, name: str, output_dir: Path) -> None:
    """Render a weekly metric with month and year labels at calendar quarters.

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
    fig.update_yaxes(side="left", rangemode="tozero", nticks=6, **axis)
    first, last = values.index[[0, -1]]
    compare_funds = name == "vault-strategy-types-growth" and metric == "Deployed vaults"
    if compare_funds:
        add_us_fund_launches(fig, first, last)
    annotate_endpoints(fig, values, plotted, label_above=compare_funds)
    fig.update_xaxes(
        range=[first - pd.Timedelta(weeks=2), last + pd.Timedelta(days=5)],
        # Anchor the three-month spacing to the final observation's month.
        tick0=last.to_period("M").start_time,
        dtick="M3",
        tickformat="%b %Y",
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


def fetch_benchmark_yield(cache_dir: Path, through: pd.Timestamp) -> Percent:
    """Get the last three-month US Treasury bill yield available at the chart cutoff.

    :param cache_dir: Report cache for historical yields.
    :param through: Last completed Sunday in UTC, inclusive.
    :return: Annual yield as a fraction.
    :raises ValueError: If the benchmark series has no data through the cutoff.
    """
    yields = fetch_treasury_bill_yields(cache_dir)
    if yields is None or yields.loc[:through].empty:
        raise ValueError(f"No US Treasury bill yield through {through.date()}")
    return get_latest_yield(yields.loc[:through])


def main() -> None:
    """Refresh production vault data, aggregate weekly growth and render the PNGs."""
    setup_console_logging("info")
    cache_dir = Path(os.environ.get("CACHE_DIR", "~/.cache/tradingstrategy/vault-report")).expanduser()
    output_dir = Path(os.environ.get("OUTPUT_DIR", str(cache_dir / "strategy-growth"))).expanduser()
    data = fetch_vault_report_data_from_r2(cache_dir / "downloads", max_age=datetime.timedelta())
    metadata_time, price_time = validate_snapshot(data)
    weeks = pd.date_range(end=min(metadata_time, price_time, pd.Timestamp(data.data_end_at)).to_period("W").start_time, periods=WEEK_COUNT + 1, freq="W-MON")[:-1]
    vaults = select_tvl_history_vaults(data.vaults_df)
    rates = vaults.apply(denomination_usd_rate, axis=1)
    weekly = read_weekly_balances(data.prices_path, rates, weeks)
    tvl = weekly.ffill().loc[weeks]
    tvl.index += pd.Timedelta(days=6)
    charts, present = fetch_growth_charts(vaults, tvl, data.prices_path)
    ranking_vaults = data.vaults_df.loc[~is_blacklisted(data.vaults_df)]
    ranking_rates = ranking_vaults.apply(denomination_usd_rate, axis=1)
    profit = calculate_protocol_profit(data.prices_path, ranking_vaults, ranking_rates, tvl.index[-1], max_workers=int(os.environ.get("MAX_WORKERS", "4")))
    treasury_bill_yield = fetch_benchmark_yield(cache_dir, tvl.index[-1])
    output_dir.mkdir(parents=True, exist_ok=True)
    with chart_renderer():
        for name, series in charts.items():
            # Keep funded counts in the audit summary only.
            for metric in CHARTS[name]:
                render_growth_chart(series[metric], name, output_dir)
        render_protocol_profit(profit, treasury_bill_yield, output_dir)

    summary = {
        "export_count": len(data.vaults_df),
        **summarise_coverage(vaults, rates, tvl),
        "vault_json_generated_at_utc": metadata_time.isoformat(),
        "latest_price_at_utc": price_time.isoformat(),
        "first_week_ending": tvl.index[0].date().isoformat(),
        "last_week_ending": tvl.index[-1].date().isoformat(),
        "charts": summarise_charts(charts, vaults, weekly.loc[weeks]),
        "protocol_profit": {"year": PROFIT_YEAR, "minimum_tvl_usd": MIN_PROFIT_TVL_USD, "minimum_lending_redeemable_share": float(MIN_REDEEMABLE_SHARE), "treasury_bill_yield": treasury_bill_yield, "protocols": profit.to_dict(orient="index")},
        "newly_represented_strategy_types": [STRATEGY_TAG_METADATA[StrategyTag(tag)]["label"] for tag in present.columns[present.iloc[-1] & ~present.iloc[0]]],
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    logger.info("Wrote standalone charts and source timestamps to %s", output_dir)


if __name__ == "__main__":
    main()
