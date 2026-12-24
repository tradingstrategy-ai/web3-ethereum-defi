"""Assemble the newsletter's branded charts and social images.

Read the chart histories once per edition. Build groups of Plotly figures
with their captions, then write the branded files in a single browser
session. The lower-level plotting functions live in :py:mod:`eth_defi.vault_report.charts`.
"""

import datetime
import functools
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import pandas as pd
from plotly.graph_objects import Figure
from tqdm_loggable.auto import tqdm

from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID
from eth_defi.perp_dex.parquet import PERP_DEX_NATIVE_CHAIN_IDS
from eth_defi.types import Percent
from eth_defi.vault_report.benchmarks import TREASURY_BILL, fetch_benchmark_indices, get_latest_yield, select_benchmarks
from eth_defi.vault_report.branding import CHART_SCALE, HERO_SIZE, SQUARE_HERO_SIZE, compose_chart_panel, render_hero_image
from eth_defi.vault_report.charts import (
    PerformanceSeries,
    VaultProperty,
    create_average_yield_figure,
    create_chain_best_figure,
    create_performance_figure,
    create_protocol_tvl_figure,
    create_protocol_yield_history_figure,
    create_risk_return_figure,
    create_tvl_change_figure,
    rasterise_logos,
    render_figure_png,
    select_moving_vaults,
    trim_logos,
)
from eth_defi.vault_report.data import VaultReportData, calculate_daily_share_prices, read_vault_share_prices, read_vault_tvl_history
from eth_defi.vault_report.logos import fetch_chain_logo_uri, load_benchmark_logo_uri, load_protocol_logo_uri
from eth_defi.vault_report.post import CHART_TITLES, NEW_VAULTS_CHART, BestSection, make_chart_title, make_month_label
from eth_defi.vault_report.rankings import ChartRankings, select_chart_rankings, select_new_chart_vaults
from eth_defi.vault_report.sections import (
    ANNUAL_MIN_HISTORY,
    REPORT_CHAIN_LABELS,
    TOKENISED_FUND,
    ReportCriteria,
    ReportingPeriod,
    ReportSection,
    calculate_chain_tvl_changes,
    calculate_chain_tvl_history,
    calculate_chain_yields,
    calculate_fund_nav_history,
    calculate_high_yield_protocols,
    calculate_protocol_tvl_history,
    calculate_protocol_yield_history,
    calculate_protocol_yields,
    calculate_tvl_changes,
    exclude_chart_risks,
    exclude_withdrawal_capacity_warnings,
    format_usd,
    group_min_tvl,
    select_average_yield_vaults,
    select_comparable_vaults,
    select_risk_return_vaults,
    select_tvl_history_vaults,
)
from eth_defi.vault_report.theme import ChartTheme
from eth_defi.vault_report.vault_checks import apply_check_decisions

logger = logging.getLogger(__name__)


#: Period of the performance charts and hero sparklines
PERFORMANCE_WINDOW = datetime.timedelta(days=90)

#: Rolling window of the Sharpe ratio chart
SHARPE_WINDOW = datetime.timedelta(days=90)

#: Price history read for charts: the performance window, the Sharpe ratio window before it, and a margin
PRICE_HISTORY = PERFORMANCE_WINDOW + SHARPE_WINDOW + datetime.timedelta(days=10)

#: History shown in the TVL by protocol, TVL by blockchain and NAV by tokenised fund charts
TVL_HISTORY = datetime.timedelta(days=365)


@dataclass(slots=True, frozen=True)
class ChartPanel:
    """Header and footer texts of a branded chart panel.

    The Plotly figures carry no titles of their own: Kaleido renders only the
    plot, and :py:func:`eth_defi.vault_report.branding.compose_chart_panel`
    draws these texts with Pillow into the branded frame, so every chart in
    the post has the same header, footer and margins whatever its Plotly
    layout. Following the writing rules in ``README-blog-post-outline.md``,
    the subtitle carries the selection rules that the title, axes and legend
    do not show, which is why most sections need no criteria notes.
    """

    #: Panel title in sentence case
    title: str

    #: One-line description of the data
    subtitle: str

    #: Live chart page shown in the footer, without ``https://``
    link: str


def make_vault_properties(vault: pd.Series, theme: ChartTheme, chain_logo: Callable[[str], str | None]) -> tuple[VaultProperty, ...]:
    """List the curator, protocol and chain shown under a vault name in the charts.

    The curator is left out when the vault has none or when it is the
    protocol itself, e.g. a protocol curating its own vaults, and the chain
    when its name repeats the protocol. Native Hyperliquid vaults use the Core
    chain label in place of the protocol so they are distinct from HyperEVM.
    Protocol and curator logos come from the vault metadata. Chain logos
    come from the website.

    :param vault:
        Vault metrics row with ``curator_name``, ``curator_slug``, ``protocol_label``,
        ``protocol_slug``, ``protocol_identified``, ``chain`` and ``chain_id``.

    :param theme:
        Chart theme, for logo variants.

    :param chain_logo:
        Chain name -> logo data URI, or ``None``.

    :return:
        Properties in the order curator, protocol, chain.
    """
    properties = []
    curator, curator_slug = vault.get("curator_name"), vault.get("curator_slug")
    protocol = vault["protocol_label"]
    # Curator columns are NaN for uncurated vaults; a curator matching the protocol by slug or
    # by name, e.g. a protocol curating its own vaults, would repeat the same label and logo
    if isinstance(curator, str) and curator.strip() and curator_slug != vault["protocol_slug"] and curator.strip().lower() != protocol.lower():
        properties.append(VaultProperty(curator.strip(), load_protocol_logo_uri(curator_slug if isinstance(curator_slug, str) else None, theme)))
    chain_id = vault["chain_id"]
    chain = REPORT_CHAIN_LABELS.get(chain_id, vault["chain"])
    # Native Hyperliquid vaults use the Core chain name in the protocol label.
    core_native = chain_id == HYPERCORE_CHAIN_ID and vault["protocol_slug"] == "hyperliquid"
    properties.append(VaultProperty(chain if core_native else protocol, load_protocol_logo_uri(vault["protocol_slug"], theme) if vault["protocol_identified"] else None))
    if (chain_id not in PERP_DEX_NATIVE_CHAIN_IDS or chain_id in REPORT_CHAIN_LABELS) and not core_native and chain.strip().lower() != protocol.lower():
        properties.append(VaultProperty(chain, chain_logo(chain)))
    return tuple(properties)


def make_performance_panel(section: BestSection, criteria: ReportCriteria) -> ChartPanel:
    """Header and footer texts of a best-performing section's chart.

    :param section:
        Best-performing section.

    :param criteria:
        Report thresholds.

    :return:
        Chart panel texts. The subtitle adds only what the title, axes and
        legend do not show: the ranking, the minimum TVL and, for equity
        curves, that the legend returns are annualised, because the legend
        shows them without a unit label.
    """
    if criteria.reporting_period == ReportingPeriod.yearly:
        ranking = "By rolling Sharpe ratio" if section.measure == "sharpe" else "By CAGR"
        subtitle = f"{ranking}, at least {ANNUAL_MIN_HISTORY.days} days of history and {format_usd(group_min_tvl(section.group, criteria))} TVL"
        return ChartPanel(section.chart_title, subtitle, section.link)
    ranking = section.ranked_by
    subtitle = f"{ranking[0].upper()}{ranking[1:]}, at least {format_usd(group_min_tvl(section.group, criteria))} TVL"
    if section.measure == "equity":
        subtitle += ", returns annualised"
    return ChartPanel(section.chart_title, subtitle, section.link)


def make_new_vaults_panel(criteria: ReportCriteria) -> ChartPanel:
    """Header and footer texts of the new vaults chart.

    The subtitle carries the selection rules, so the section needs no notes.

    :param criteria:
        Report thresholds.

    :return:
        Chart panel texts.
    """
    subtitle = f"Launched in the last {criteria.new_vault_window.days} days, by 1M return, at least {format_usd(criteria.new_vault_min_tvl)} TVL, returns annualised"
    return ChartPanel(CHART_TITLES[NEW_VAULTS_CHART], subtitle, "tradingstrategy.ai/vaults/new-vaults")


type _Figures = dict[str, tuple[Figure, ChartPanel]]
type _VaultLabels = dict[str, tuple[VaultProperty, ...]]


@dataclass(slots=True, frozen=True)
class _ChartHistory:
    """Daily prices and benchmarks shared by the report figures."""

    #: Last observation of the report in naive UTC.
    end_at: datetime.datetime
    #: Length of the displayed return series.
    window: datetime.timedelta
    #: Trailing price window for the rolling Sharpe ratio.
    sharpe_window: datetime.timedelta
    #: Interpolated daily share prices, with one column per vault ID.
    equity: pd.DataFrame
    #: Forward-filled prices for the same vaults, matching the export.
    sharpe: pd.DataFrame
    #: Forward-filled prices for the high-yield protocol cohort.
    yields: pd.DataFrame
    #: Daily benchmark indices by series name.
    benchmarks: dict[str, pd.Series]
    #: Latest annual yield or trailing annual return on rolling bills, as a fraction.
    tbill_reference: Percent | None


def _fetch_chart_history(data: VaultReportData, criteria: ReportCriteria, chart_ids: set[str], history_ids: pd.Index, *, cache_dir: Path, tbill_yields: pd.Series | None) -> _ChartHistory:
    """Read all chart prices once and align the benchmarks to the same window.

    :param data: Snapshot with the Parquet path and report date.
    :param criteria: Edition and maximum age of new vaults.
    :param chart_ids: Vaults named on performance charts and hero images.
    :param history_ids: Vaults in the protocol yield history.
    :param cache_dir: Cache for benchmark downloads.
    :param tbill_yields: Daily Treasury bill yields as fractions, if available.
    :return: Separate daily series for equity, Sharpe and historical yield charts.
    """
    annual = criteria.reporting_period == ReportingPeriod.yearly
    performance_window = datetime.timedelta(days=365) if annual else PERFORMANCE_WINDOW
    sharpe_window = performance_window if annual else SHARPE_WINDOW
    price_history = max(PRICE_HISTORY, performance_window + sharpe_window + datetime.timedelta(days=10), criteria.new_vault_window)
    prices = read_vault_share_prices(data.prices_path, sorted(chart_ids.union(history_ids)), start_at=data.data_end_at - price_history)
    share_prices = prices.loc[prices["id"].isin(chart_ids)]
    # Preserve a young vault's opening price on its first annual chart day.
    # Forward filling matches the exported Sharpe ratio on days without a price.
    daily_prices = calculate_daily_share_prices(share_prices, preserve_first_price=annual)
    sharpe_prices = calculate_daily_share_prices(share_prices, interpolate=False)
    history_prices = calculate_daily_share_prices(prices.loc[prices["id"].isin(history_ids)], interpolate=False, preserve_first_price=annual)
    benchmark_indices = fetch_benchmark_indices(data.data_end_at - price_history, data.data_end_at, cache_dir, tbill_yields)
    if annual:
        tbill = benchmark_indices.get(TREASURY_BILL)
        last_day = pd.Timestamp(data.data_end_at).normalize()
        # Compare annual returns to the return of rolling 3-month bills over the same year.
        boundary = tbill.reindex([last_day - performance_window, last_day]) if tbill is not None else pd.Series(dtype=float)
        tbill_reference = float(boundary.iloc[-1] / boundary.iloc[0] - 1) if len(boundary) and boundary.notna().all() else None
    else:
        tbill_reference = get_latest_yield(tbill_yields) if tbill_yields is not None else None

    return _ChartHistory(
        end_at=data.data_end_at,
        window=performance_window,
        sharpe_window=sharpe_window,
        equity=daily_prices,
        sharpe=sharpe_prices,
        yields=history_prices,
        benchmarks=benchmark_indices,
        tbill_reference=tbill_reference,
    )


def _create_market_figures(tvl_vaults: pd.DataFrame, tvl_history: pd.DataFrame, theme: ChartTheme, chain_logo: Callable[[str], str | None]) -> _Figures:
    """Separate DeFi TVL from tokenised fund NAV before grouping either population.

    :param tvl_vaults: Non-blacklisted export rows indexed by vault ID.
    :param tvl_history: Weekly USD balances, one column per vault with history.
    :param theme: Chart colours and typography.
    :param chain_logo: Cached chain logo lookup.
    :return: Chart panels for the groups with observations.
    """
    figures = {}
    empty = pd.DataFrame()
    # Tokenised funds are offchain money market, treasury and credit funds rather than DeFi strategies:
    # they get their own NAV chart, and the DeFi TVL charts say "tokenised funds excluded"
    is_fund = tvl_vaults["group"] == TOKENISED_FUND
    defi_vaults, fund_vaults = tvl_vaults.loc[~is_fund], tvl_vaults.loc[is_fund]
    defi_history = tvl_history[tvl_history.columns.intersection(defi_vaults.index, sort=False)]
    fund_history = tvl_history[tvl_history.columns.intersection(fund_vaults.index, sort=False)]
    protocol_tvl = calculate_protocol_tvl_history(defi_history, defi_vaults) if len(defi_history.columns) else empty
    chain_tvl = calculate_chain_tvl_history(defi_history, defi_vaults) if len(defi_history.columns) else empty
    fund_nav = calculate_fund_nav_history(fund_history, fund_vaults) if len(fund_history.columns) else empty
    # Unidentified protocols are summed into "Other" by the TVL history helpers and get no logo
    tvl_vault_slugs = defi_vaults.loc[defi_vaults["protocol_identified"]].drop_duplicates("protocol").set_index("protocol")["protocol_slug"]
    # The fund NAV chart labels series by fund name, falling back to the address like the history helper
    fund_slugs = fund_vaults.assign(name=fund_vaults["name"].fillna(fund_vaults["address"])).drop_duplicates("name").set_index("name")["protocol_slug"]
    if len(protocol_tvl):
        figures["protocol_tvl"] = (
            create_protocol_tvl_figure(protocol_tvl, theme, {name: load_protocol_logo_uri(tvl_vault_slugs.get(name), theme) for name in protocol_tvl.columns}),
            ChartPanel(CHART_TITLES["protocol_tvl"], "Weekly over the last 12 months, tokenised funds excluded", "tradingstrategy.ai/vaults/historical-tvl-protocol"),
        )
    if len(chain_tvl):
        figures["chain_tvl"] = (
            create_protocol_tvl_figure(chain_tvl, theme, {chain: chain_logo(chain) for chain in chain_tvl.columns if chain != "Other"}),
            ChartPanel(CHART_TITLES["chain_tvl"], "Weekly over the last 12 months, tokenised funds excluded", "tradingstrategy.ai/vaults/historical-tvl-chain"),
        )
    if len(fund_nav):
        figures["fund_nav"] = (
            create_protocol_tvl_figure(fund_nav, theme, {name: load_protocol_logo_uri(fund_slugs.get(name), theme) for name in fund_nav.columns}, value_label="NAV"),
            ChartPanel(CHART_TITLES["fund_nav"], "Weekly over the last 12 months", "tradingstrategy.ai/vaults/funds"),
        )
    return figures


def _make_vault_labels(vaults: pd.DataFrame, theme: ChartTheme, chain_logo: Callable[[str], str | None]) -> _VaultLabels:
    """Trim shared logos once for the legends, flows and social images.

    :param vaults: Export rows for the named vaults, indexed by vault ID.
    :param theme: Chart appearance used to select the logo variant.
    :param chain_logo: Cached chain logo lookup.
    :return: Curator, protocol and chain properties by vault ID.
    """
    labels = {vault_id: make_vault_properties(vault, theme, chain_logo) for vault_id, vault in vaults.iterrows()}
    trimmed = trim_logos({prop.logo_uri for properties in labels.values() for prop in properties if prop.logo_uri})

    def trim(prop: VaultProperty) -> VaultProperty:
        if prop.logo_uri not in trimmed:
            return prop
        uri, aspect = trimmed[prop.logo_uri]
        return replace(prop, logo_uri=uri, logo_aspect=aspect)

    return {vault_id: tuple(trim(prop) for prop in properties) for vault_id, properties in labels.items()}


def _create_yield_figures(
    average_yield_vaults: pd.DataFrame,
    high_yield_protocols: pd.DataFrame,
    history_protocols: pd.Series,
    history: _ChartHistory,
    tvl_history: pd.DataFrame,
    *,
    protocol_slugs: pd.Series,
    chain_logo: Callable[[str], str | None],
    criteria: ReportCriteria,
    theme: ChartTheme,
) -> _Figures:
    """Use the same protocol ranking for the current yield dots and historical lines.

    :param average_yield_vaults: Vaults eligible for the dot plots, indexed by vault ID.
    :param high_yield_protocols: Report-date ranking indexed by protocol name.
    :param history_protocols: Protocol names indexed by vault ID for the historical cohort.
    :param history: Daily prices and benchmark indices.
    :param tvl_history: Weekly USD balances by vault ID for historical weights.
    :param protocol_slugs: Logo slugs indexed by protocol name.
    :param chain_logo: Cached chain logo lookup.
    :param criteria: Yield thresholds and reporting period.
    :param theme: Chart appearance.
    :return: Three dot plots, plus the history panel when prices are available.
    """
    chain_yields = calculate_chain_yields(average_yield_vaults, criteria)
    protocol_yields = calculate_protocol_yields(average_yield_vaults, criteria)
    chain_logos = {chain: chain_logo(chain) for chain in chain_yields.index}
    protocol_group_logos = {name: load_protocol_logo_uri(protocol_slugs.get(name), theme) for name in protocol_yields.index.union(high_yield_protocols.index)}

    yield_subtitle = "Small dots: vaults · large dots: TVL-weighted average · right: average and TVL"
    figures = {
        "chain_yields": (
            create_average_yield_figure(chain_yields, average_yield_vaults, "chain", theme, chain_logos, history.tbill_reference, criteria.yield_chart_max_return, criteria=criteria),
            ChartPanel(CHART_TITLES["chain_yields"], yield_subtitle, "tradingstrategy.ai/vaults/chains"),
        ),
        "protocol_yields": (
            create_average_yield_figure(protocol_yields, average_yield_vaults, "protocol", theme, protocol_group_logos, history.tbill_reference, criteria.yield_chart_max_return, criteria=criteria),
            ChartPanel(CHART_TITLES["protocol_yields"], yield_subtitle, "tradingstrategy.ai/vaults/protocols"),
        ),
        "protocol_high_yields": (
            create_average_yield_figure(high_yield_protocols, average_yield_vaults, "protocol", theme, protocol_group_logos, history.tbill_reference, criteria.yield_max_return, criteria=criteria),
            ChartPanel(CHART_TITLES["protocol_high_yields"], f"{yield_subtitle} · at least {format_usd(criteria.yield_high_yield_min_protocol_tvl)} TVL per protocol", "tradingstrategy.ai/vaults/protocols"),
        ),
    }
    performance_window = history.window
    yield_history = calculate_protocol_yield_history(history.yields, tvl_history, history_protocols, performance_window, criteria)
    end = pd.Timestamp(history.end_at).normalize()
    start = end - performance_window
    if not yield_history.empty:
        yield_history = yield_history.loc[start:end].reindex(columns=high_yield_protocols.index)
    if not yield_history.dropna(how="all").empty:
        bills = history.benchmarks.get(TREASURY_BILL, pd.Series(dtype=float))
        bill_returns = bills.div(bills.shift(performance_window.days)).pow(365.25 / performance_window.days).sub(1).reindex(yield_history.index)
        figures["protocol_yield_ranking"] = (
            create_protocol_yield_history_figure(yield_history, theme, protocol_group_logos, criteria, start, end, bill_returns),
            ChartPanel(
                CHART_TITLES["protocol_yield_ranking"],
                "Weekly estimates for the report-date leaders · weighted by each week's eligible TVL",
                "tradingstrategy.ai/vaults/yield-protocol",
            ),
        )
    return figures


def _create_performance_figures(
    performance_vaults: dict[BestSection, pd.DataFrame],
    new_chart_vaults: pd.DataFrame,
    history: _ChartHistory,
    vault_properties: _VaultLabels,
    *,
    criteria: ReportCriteria,
    theme: ChartTheme,
) -> _Figures:
    """Build the return and rolling Sharpe charts from the selected rankings.

    :param performance_vaults: Ranked vault rows by section.
    :param new_chart_vaults: Monthly launches selected from the new vaults table.
    :param history: Daily series and benchmarks for the edition.
    :param vault_properties: Labels and logos by vault ID.
    :param criteria: Benchmark rules and reporting period.
    :param theme: Chart appearance.
    :return: Performance panels, empty when price history is unavailable.
    """
    if history.equity.empty:
        logger.warning("No price data for the chart vaults, leaving out the performance charts")
        return {}
    figures = {}
    annual = criteria.reporting_period == ReportingPeriod.yearly
    benchmark_logos = {name: load_benchmark_logo_uri(name) for name in history.benchmarks}

    # Each vault picks its own benchmarks, following the website's rules: calm yield vaults against
    # the T-bill, volatile and perp DEX vaults against BTC and ETH; see README-vault-report.md, Benchmarks
    def performance_series(df: pd.DataFrame) -> list[PerformanceSeries]:
        return [
            PerformanceSeries(
                vault_id=vault_id,
                name=vault["name"] or vault["address"],
                properties=vault_properties[vault_id],
                benchmarks=select_benchmarks(vault, criteria.crypto_benchmark_min_volatility, criteria.crypto_benchmark_max_drawdown),
                ranking_cagr=vault[criteria.ranking_return] if annual else None,
            )
            for vault_id, vault in df.iterrows()
        ]

    for section, df in performance_vaults.items():
        if not len(df):
            continue
        # The Sharpe ratio uses forward-filled prices like the exported 3M Sharpe, so its latest values match the table
        prices = history.sharpe if section.measure == "sharpe" else history.equity
        figure = create_performance_figure(
            performance_series(df),
            prices,
            history.benchmarks,
            theme,
            history.window,
            benchmark_logos=benchmark_logos,
            measure=section.measure,
            sharpe_window=history.sharpe_window,
            split_legend=section.measure == "sharpe",
            sharpe_min_periods=ANNUAL_MIN_HISTORY.days if annual else 30,
            show_negative_sharpe=section.show_negative_sharpe,
            data_end_at=pd.Timestamp(history.end_at) if annual else None,
        )
        figures[section.chart_key] = (figure, make_performance_panel(section, criteria))

    if len(new_chart_vaults):
        figure = create_performance_figure(performance_series(new_chart_vaults), history.equity, history.benchmarks, theme, criteria.new_vault_window, benchmark_logos=benchmark_logos)
        figures[NEW_VAULTS_CHART] = (figure, make_new_vaults_panel(criteria))

    return figures


def _create_flow_figures(
    tvl_changes: pd.DataFrame,
    chain_tvl_changes: pd.DataFrame,
    vault_properties: _VaultLabels,
    fetch_chain_logo: Callable[[str], str | None],
    *,
    criteria: ReportCriteria,
    theme: ChartTheme,
) -> _Figures:
    """Label both flow charts with the period used for their TVL changes.

    :param tvl_changes: Largest USD increases and decreases by vault ID.
    :param chain_tvl_changes: Net USD changes by chain.
    :param vault_properties: Labels and logos by vault ID.
    :param fetch_chain_logo: Cached chain logo lookup.
    :param criteria: Report period and display limits.
    :param theme: Chart appearance.
    :return: Flow panels for non-empty rankings.
    """
    figures = {}
    flow_subtitle = "Inflow/outflow - one year" if criteria.reporting_period == ReportingPeriod.yearly else "Inflow/outflow - 30 days"
    if len(tvl_changes):
        figures["tvl_changes"] = (
            create_tvl_change_figure(tvl_changes, theme, vault_properties, criteria=criteria),
            ChartPanel(CHART_TITLES["tvl_changes"], flow_subtitle, "tradingstrategy.ai/vaults"),
        )
    if len(chain_tvl_changes):
        figures["chain_tvl_changes"] = (
            create_tvl_change_figure(chain_tvl_changes, theme, logos={chain: fetch_chain_logo(chain) for chain in chain_tvl_changes.index}, criteria=criteria),
            ChartPanel(CHART_TITLES["chain_tvl_changes"], flow_subtitle, "tradingstrategy.ai/vaults/chains"),
        )

    return figures


def _create_comparison_figures(
    rankings: ChartRankings,
    categories: dict[str, dict],
    tbill_reference: Percent | None,
    fetch_chain_logo: Callable[[str], str | None],
    *,
    criteria: ReportCriteria,
    theme: ChartTheme,
) -> _Figures:
    """Compare chain leaders and vault returns with the same Treasury benchmark.

    :param rankings: Chart selections after all exclusions.
    :param categories: Exported strategy category metadata by tag.
    :param tbill_reference: Treasury bill yield or annual return as a fraction.
    :param fetch_chain_logo: Cached chain logo lookup.
    :param criteria: Report thresholds and metric columns.
    :param theme: Chart appearance.
    :return: Comparison panels with usable data.
    """
    figures = {}
    if len(rankings.by_chain):
        figures["by_chain_best"] = (
            create_chain_best_figure(rankings.by_chain, theme, {chain: fetch_chain_logo(chain) for chain in rankings.by_chain["chain"].unique()}, tbill_reference, criteria=criteria),
            ChartPanel(
                CHART_TITLES["by_chain_best"],
                f"Large dots: the two best vaults · small dots: the runners-up · at least {format_usd(criteria.chain_min_tvl)} TVL",
                "tradingstrategy.ai/vaults/chains",
            ),
        )

    # The scatter needs both axes and the bubble size; dormant vaults would pile up on the log-scale edge
    risk_return_vaults = select_moving_vaults(
        exclude_chart_risks(select_risk_return_vaults(rankings.yield_universe, rankings.ranked, criteria), criteria),
        criteria=criteria,
    ).dropna(subset=[criteria.chart_volatility, criteria.chart_return, "current_nav"])
    if not len(risk_return_vaults):
        logger.warning("No vault has volatility and return for the chart period, leaving out the risk and return chart")
    else:
        risk_return_figure = create_risk_return_figure(
            risk_return_vaults,
            {tag: category.get("label", tag) for tag, category in categories.items()},
            theme,
            criteria.scatter_max_return,
            tbill_reference,
            criteria=criteria,
        )
        # The subtitle counts the drawn vaults, not the selection: outliers beyond the fitted axes are left out
        drawn = sum(len(trace.x) for trace in risk_return_figure.data)
        figures["risk_return"] = (
            risk_return_figure,
            ChartPanel(CHART_TITLES["risk_return"], f"{drawn} vaults with at least {format_usd(criteria.min_tvl)} TVL, larger bubbles hold more TVL", "tradingstrategy.ai/vaults/yield-risk"),
        )

    return figures


def _write_chart_panels(figures: _Figures, output_dir: Path, theme: ChartTheme, end_at: datetime.datetime, period: ReportingPeriod) -> dict[str, Path]:
    """Render the prepared Plotly figures and frame each PNG in place.

    :param figures: Plot and caption by post template key.
    :param output_dir: Local bundle root.
    :param theme: Chart appearance.
    :param end_at: Report timestamp in naive UTC.
    :param period: Edition used for the title.
    :return: Branded PNG paths by template key.
    """
    data_date = end_at.strftime("%Y-%m-%d")
    month_label = make_month_label(end_at)
    chart_dir = output_dir / "charts"
    chart_paths = {}
    for key, (fig, panel) in tqdm(figures.items(), desc="Rendering charts"):
        path = render_figure_png(fig, chart_dir / f"{key}.png", scale=CHART_SCALE)
        title = make_chart_title(panel.title, month_label, period)
        chart_paths[key] = compose_chart_panel(path, theme, title, panel.subtitle, f"Data {data_date}", panel.link, path, scale=CHART_SCALE)

    return chart_paths


def _write_hero_images(hero_vaults: pd.DataFrame, history: _ChartHistory, vault_properties: _VaultLabels, *, criteria: ReportCriteria, theme: ChartTheme, output_dir: Path) -> Path:
    """Write the landscape and square social images using the chart labels.

    :param hero_vaults: Ranked yield vaults indexed by ID.
    :param history: Interpolated daily prices for the sparklines.
    :param vault_properties: Labels and logos by vault ID.
    :param criteria: Reporting period and TVL threshold.
    :param theme: Chart appearance.
    :param output_dir: Local bundle root.
    :return: Landscape image path. The square image is saved alongside it.
    """
    data_date = history.end_at.strftime("%Y-%m-%d")
    month_label = make_month_label(history.end_at)
    sparkline_start = pd.Timestamp(history.end_at - history.window)
    sparklines = {vault_id: history.equity.loc[history.equity.index >= sparkline_start, vault_id] for vault_id in hero_vaults.index if vault_id in history.equity.columns}
    # The column header already names the return; the risk and outlier filters are not repeated on the image
    hero_subtitle = f"≥ {format_usd(criteria.min_tvl)} TVL · {data_date}"
    # The Plotly charts take logo data URIs, some of them SVG, which Pillow cannot draw, so the hero logos are rasterised
    hero_logos = rasterise_logos({prop.logo_uri for vault_id in hero_vaults.index for prop in vault_properties[vault_id] if prop.logo_uri})
    hero_properties = {vault_id: [(prop.text, hero_logos.get(prop.logo_uri)) for prop in vault_properties[vault_id]] for vault_id in hero_vaults.index}
    hero_path = output_dir / "hero.png"
    for path, size in ((hero_path, HERO_SIZE), (output_dir / "hero-square.png", SQUARE_HERO_SIZE)):
        render_hero_image(hero_vaults, sparklines, month_label, hero_subtitle, theme, path, size=size, properties=hero_properties, reporting_period=criteria.reporting_period)
    return hero_path


def render_report_charts(  # noqa: PLR0917 - Preserve positional calls from existing report scripts.
    data: VaultReportData,
    eligible_df: pd.DataFrame,
    sections: dict[str, ReportSection],
    criteria: ReportCriteria,
    theme: ChartTheme,
    output_dir: Path,
    cache_dir: Path,
    tbill_yields: pd.Series | None = None,
    excluded: frozenset[str] = frozenset(),
) -> tuple[dict[str, Path], Path]:
    """Render all branded report charts and the hero images.

    Build the panel groups from shared prices and weekly TVL. The caller
    owns a single :py:func:`eth_defi.vault_report.charts.chart_renderer`
    session for all PNGs. Missing prices omit performance charts, while
    unaffected tables, flows and yield charts remain available.

    :param data:
        Report data, for the price file, the data date, the full vault list
        and the strategy category labels.

    :param eligible_df:
        Eligible vaults, output of
        :py:func:`eth_defi.vault_report.sections.filter_eligible_vaults`,
        before the investability check: this function applies ``excluded``
        itself, because the TVL totals keep the excluded vaults.

    :param sections:
        Output of :py:func:`eth_defi.vault_report.report.build_report_sections`. Decides which performance
        charts are drawn, and the new vaults chart is picked from the
        ``new`` table.

    :param criteria:
        Report thresholds.

    :param theme:
        Chart theme.

    :param output_dir:
        Bundle directory; charts are written to ``charts/``.

    :param cache_dir:
        Download cache for logos and benchmark data.

    :param tbill_yields:
        US Treasury bill yields, see :py:func:`eth_defi.vault_report.benchmarks.fetch_treasury_bill_yields`.

    :param excluded:
        Vaults the investability check excluded from all rankings and charts.

    :return:
        Tuple (chart key -> PNG path, hero image path). The square hero image is
        written next to the hero image as ``hero-square.png``.
    """
    rankings = select_chart_rankings(apply_check_decisions(select_comparable_vaults(eligible_df), excluded), criteria)
    performance_vaults = {section: rows for section, rows in rankings.performance.items() if section.key in sections or not section.include_table}
    new_chart_vaults = select_new_chart_vaults(sections["new"].vaults_df, criteria) if "new" in sections else pd.DataFrame()

    # The dot plot and the yield history share a report-date cohort and ranking.
    average_yield_vaults = select_average_yield_vaults(exclude_chart_risks(rankings.ranked, criteria), criteria)
    high_yield_protocols = calculate_high_yield_protocols(average_yield_vaults, criteria)
    history_protocols = average_yield_vaults.loc[average_yield_vaults["protocol"].isin(high_yield_protocols.index), "protocol"]

    # Share a single filtered price read across the chart groups.
    chart_ids = set(rankings.hero.index).union(new_chart_vaults.index, *(rows.index for rows in performance_vaults.values()))
    history = _fetch_chart_history(data, criteria, chart_ids, history_protocols.index, cache_dir=cache_dir, tbill_yields=tbill_yields)

    # Scope the logo cache to this edition, including failed lookups.
    @functools.cache
    def fetch_chain_logo(chain: str) -> str | None:
        return fetch_chain_logo_uri(chain, cache_dir / "logos")

    # Count balances across the full market, including vaults excluded from rankings.
    # The market selector handles blacklists and duplicate share tokens.
    tvl_vaults = select_tvl_history_vaults(data.vaults_df)
    tvl_history = read_vault_tvl_history(data.prices_path, list(tvl_vaults.index), start_at=data.data_end_at - TVL_HISTORY, end_at=data.data_end_at)

    # Flows also include unidentified protocols, subject to the same withdrawal and editorial checks.
    flow_vaults = apply_check_decisions(exclude_withdrawal_capacity_warnings(eligible_df), excluded)
    tvl_changes = calculate_tvl_changes(flow_vaults, criteria)
    vault_properties = _make_vault_labels(eligible_df.loc[sorted(chart_ids.union(tvl_changes.index))], theme, fetch_chain_logo)

    figures = _create_yield_figures(
        average_yield_vaults,
        high_yield_protocols,
        history_protocols,
        history,
        tvl_history,
        protocol_slugs=eligible_df.drop_duplicates("protocol").set_index("protocol")["protocol_slug"],
        chain_logo=fetch_chain_logo,
        criteria=criteria,
        theme=theme,
    )
    figures.update(_create_market_figures(tvl_vaults, tvl_history, theme, fetch_chain_logo))
    figures.update(_create_flow_figures(tvl_changes, calculate_chain_tvl_changes(flow_vaults, criteria), vault_properties, fetch_chain_logo, criteria=criteria, theme=theme))
    figures.update(_create_performance_figures(performance_vaults, new_chart_vaults, history, vault_properties, criteria=criteria, theme=theme))
    figures.update(_create_comparison_figures(rankings, data.categories, history.tbill_reference, fetch_chain_logo, criteria=criteria, theme=theme))

    return (
        _write_chart_panels(figures, output_dir, theme, data.data_end_at, criteria.reporting_period),
        _write_hero_images(rankings.hero, history, vault_properties, criteria=criteria, theme=theme, output_dir=output_dir),
    )
