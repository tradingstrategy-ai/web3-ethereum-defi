"""Generate the monthly vault report bundle and publish it as a Ghost draft.

This module is the orchestration layer of the monthly "The best-performing
stablecoin vaults" blog post. It ties together the data loading
(:py:mod:`~eth_defi.vault_report.data`), the vault selection
(:py:mod:`~eth_defi.vault_report.sections`, :py:mod:`~eth_defi.vault_report.rankings`), the investability check
(:py:mod:`~eth_defi.vault_report.vault_checks`), the chart rendering
(:py:mod:`~eth_defi.vault_report.panels`),
the post templates (:py:mod:`~eth_defi.vault_report.post`) and the Ghost
client (:py:mod:`~eth_defi.vault_report.ghost`). It is driven by
``scripts/erc-4626/generate-monthly-vault-report.py``.

Pipeline:

1. :py:func:`eth_defi.vault_report.data.fetch_vault_report_data` loads the
   top vaults export (the same JSON the website's vault dashboard renders, so
   the report numbers match the website) and the cleaned vault price Parquet
2. :py:func:`generate_monthly_vault_report` filters and ranks the vaults,
   optionally runs the investability check, renders the tables, branded
   charts and the social hero images, and writes a local output bundle
3. :py:func:`publish_report_draft` uploads the images to Ghost and creates or
   replaces an unpublished draft post, which the editor completes and
   publishes by hand in Ghost Admin

The generation and the publishing are separate steps so the bundle can be
reviewed locally (``preview.html``, ``GHOST_DRAFT=false``) without Ghost
credentials, and so a failed upload never forces the minutes-long check and
rendering to run again.

The post structure and the editorial decisions behind it are described in
``eth_defi/vault_report/README-blog-post-outline.md``; the operator workflow
and the Ghost draft safety rules in ``README-vault-report.md`` and
``README-best-vaults-news.md``.

Output bundle layout::

    {output_dir}/
        post.html          Ghost post body, charts referenced by relative paths
        preview.html       Standalone page for reviewing the report in a browser
        report.json        Title, slug, statistics, changelog candidates, check summary and Ghost draft link
        hero.png           1200 by 630 social image, a ready-made feature image for the editor
        hero-square.png    1080 by 1080 social image for X
        charts/*.png       Branded chart images
        tables/*.html      Individual tables
        tables/*.csv       Raw metrics of the listed vaults
        tables/excluded.csv               Vaults the investability check left out, when it ran
        {date}-excluded-vaults.md         Dated record of the excluded vaults, when the check ran
        vault-check-*                     Investability check round files, when the check ran
        podcasts/*.png     Podcast guest logo tiles and listening service icons
        cache/             Logo and benchmark download cache, unless ``cache_dir`` is given
"""

import datetime
import functools
import hashlib
import json
import logging
import shutil
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import pandas as pd
from tqdm_loggable.auto import tqdm

from eth_defi.vault_report.benchmarks import fetch_treasury_bill_yields
from eth_defi.vault_report.branding import render_logo_tile, render_table_sparkline
from eth_defi.vault_report.charts import chart_renderer
from eth_defi.vault_report.data import VaultReportData, calculate_daily_share_prices, fetch_available_sparklines, get_canonical_vault_links, read_vault_share_prices
from eth_defi.vault_report.ghost import DraftRecord, GhostAdminClient, GhostPost, fingerprint_post_text
from eth_defi.vault_report.logos import load_protocol_logo_path
from eth_defi.vault_report.panels import render_report_charts
from eth_defi.vault_report.podcasts import PODCAST_SERVICES, PodcastEpisode, icon_image_key, logo_image_key
from eth_defi.vault_report.post import PostContext, build_post_html, build_preview_html, make_month_label, make_report_slug, make_report_title
from eth_defi.vault_report.rankings import collect_top_lists, select_table_rows
from eth_defi.vault_report.sections import (
    ANNUAL_MIN_HISTORY,
    CHAIN_TABLE_COLUMNS,
    ReportCriteria,
    ReportingPeriod,
    ReportSection,
    exclude_amm_pools,
    filter_eligible_vaults,
    format_usd,
    render_section_table,
    select_average_yield_vaults,
    select_comparable_vaults,
)
from eth_defi.vault_report.theme import ASSETS_DIR, DARK_THEME, ChartTheme
from eth_defi.vault_report.vault_checks import CheckResult, VaultCheckSettings, apply_check_decisions, excluded_rows, render_excluded_vaults_markdown, run_vault_checks, summarise_checks

logger = logging.getLogger(__name__)

#: Raw metrics columns written to the per-section CSV files.
#:
#: The HTML tables show rounded, formatted values; the CSV files keep the
#: exact export values (both net and gross returns, current and peak TVL,
#: risk) so the editor and reviewers can check a surprising ranking without
#: opening the top vaults JSON. Columns come from
#: :py:func:`eth_defi.vault_report.data.prepare_vault_metrics` and
#: :py:func:`eth_defi.vault_report.sections.classify_vault` (``group``).
CSV_COLUMNS = [
    "id",
    "name",
    "chain",
    "protocol",
    "group",
    "denomination",
    "one_month_cagr",
    "one_month_cagr_net",
    "three_months_cagr",
    "three_months_cagr_net",
    "cagr",
    "cagr_net",
    "three_months_sharpe_best",
    "three_months_volatility",
    "current_nav",
    "peak_nav",
    "years",
    "event_count",
    "risk",
    "trading_strategy_link",
]


@dataclass(slots=True)
class GeneratedReport:
    """Result of :py:func:`generate_monthly_vault_report`.

    Describes the local bundle and keeps the rendering inputs, so
    :py:func:`publish_report_draft` can render the same post again with the
    uploaded Ghost image URLs instead of the bundle's relative paths, without
    repeating the data processing, the investability check or the chart
    rendering. The command line script also reads :py:attr:`sections` and
    :py:attr:`vault_checks` for its summary tables.
    """

    #: Output bundle directory
    output_dir: Path

    #: Post title
    title: str

    #: Post slug
    slug: str

    #: Post excerpt
    excerpt: str

    #: Report data date, naive UTC
    data_end_at: datetime.datetime

    #: Rendering inputs, charts referenced by paths relative to :py:attr:`output_dir`
    context: PostContext

    #: Chart key -> PNG path
    chart_paths: dict[str, Path] = field(default_factory=dict)

    #: Section key -> ranked vaults
    sections: dict[str, ReportSection] = field(default_factory=dict)

    #: Social hero image, or ``None`` when charts were not rendered
    hero_path: Path | None = None

    #: Investability check result, or ``None`` when the check did not run
    vault_checks: CheckResult | None = None

    #: Podcast guest logos and service icons -> PNG path in the bundle,
    #: keyed like :py:attr:`eth_defi.vault_report.post.PostContext.podcast_images`
    podcast_image_paths: dict[str, Path] = field(default_factory=dict)

    #: Dated Markdown record of the vaults the investability check left out, or ``None`` without the check
    excluded_vaults_path: Path | None = None

    #: Changelog entries since the previous report, offered to the editor in ``report.json``
    changelog_entries: list[str] = field(default_factory=list)

    #: Vault ID -> annual sparkline PNG path in the bundle.
    table_sparkline_paths: dict[str, Path] = field(default_factory=dict)

    @property
    def meta_title(self) -> str:
        """Search title identifying the month, separate from the series title."""
        return f"Best stablecoin yields, {self.context.month_label}"

    @property
    def meta_description(self) -> str:
        """Search description summarising what the monthly rankings cover."""
        if self.context.reporting_period == ReportingPeriod.yearly:
            return f"Compare stablecoin vaults by CAGR, risk and total value locked in the {self.context.month_label} annual report."
        return f"Compare {self.context.month_label} stablecoin yields across DeFi vaults, with rankings, risk and total value locked."


def calculate_report_stats(vaults_df: pd.DataFrame, eligible_df: pd.DataFrame, data_end_at: datetime.datetime) -> list[str]:
    """Create the summary statistics bullet points.

    The bullets open the *Report content updates* section of the post, where
    :py:func:`eth_defi.vault_report.post.build_post_html` bolds their figures.
    The blockchain, protocol and vault counts describe the whole export, so
    readers see the coverage of the dataset; the TVL is summed over the
    eligible vaults only, so stale, broken and blacklisted vaults do not inflate it.

    :param vaults_df:
        All vault metrics in the top vaults export,
        :py:attr:`eth_defi.vault_report.data.VaultReportData.vaults_df`.
        Needs the ``chain``, ``protocol_identified`` and ``protocol_slug`` columns.

    :param eligible_df:
        Vaults eligible for listings, output of
        :py:func:`eth_defi.vault_report.sections.filter_eligible_vaults`.
        Needs the ``current_nav`` column, in USD.

    :param data_end_at:
        Report data date.

    :return:
        Plain text bullet points.
    """
    # Plain counts for readers, without qualifiers such as "identified" or "not blacklisted",
    # and no list of denomination stablecoins; see the writing rules in README-blog-post-outline.md.
    # Generic ERC-4626 and unknown protocols are not counted as protocols, but their vaults are counted.
    protocol_count = vaults_df.loc[vaults_df["protocol_identified"], "protocol_slug"].nunique()
    return [
        f"{vaults_df['chain'].nunique()} blockchains and {protocol_count} vault protocols",
        f"The report data is dated {data_end_at.strftime('%Y-%m-%d')}",
        f"{len(vaults_df):,} stablecoin-denominated vaults, of which {len(eligible_df):,} have up-to-date data",
        f"Combined TVL of the vaults is {format_usd(eligible_df['current_nav'].sum())}",
    ]


def _coverage_stats(data: VaultReportData, eligible_df: pd.DataFrame, criteria: ReportCriteria) -> list[str]:
    """Count all up-to-date vaults, including those too young for the annual ranking."""
    if criteria.reporting_period == ReportingPeriod.yearly:
        eligible_df = filter_eligible_vaults(data.vaults_df, data.data_end_at, replace(criteria, reporting_period=ReportingPeriod.monthly))
    return calculate_report_stats(data.vaults_df, eligible_df, data.data_end_at)


def make_criteria_notes(criteria: ReportCriteria) -> dict[str, list[str]]:
    """Describe the selection criteria of the tables for readers.

    Only *The best-performing vaults* has notes: how its tables rank vaults,
    their TVL minimums and a link to the live ranking. Every other section
    relies on its introduction, chart title and subtitle; see the writing
    rules in ``README-blog-post-outline.md`` before adding a note.

    The TVL minimums and the activity requirement are formatted from
    ``criteria``, so the notes cannot drift from the thresholds
    :py:func:`eth_defi.vault_report.sections.select_group` and
    :py:func:`eth_defi.vault_report.sections.select_new_vaults` apply.

    :param criteria:
        Report thresholds.

    :return:
        Section key -> bullet point HTML strings. The strings are inserted
        into the post unescaped, so they may contain links but must not
        contain data from the export.
    """
    active = f"at least {criteria.min_events} deposit and redemption events"
    ranking = "Vaults are ranked by their annualised last one-month returns"
    thresholds = f"Minimum {format_usd(criteria.min_tvl)} TVL in every table, {format_usd(criteria.amm_min_tvl)} for AMM pools and {format_usd(criteria.new_vault_min_tvl)} for new vaults. Lending, RWA and new vaults also need {active}"
    if criteria.reporting_period == ReportingPeriod.yearly:
        ranking = f"Vaults need at least {ANNUAL_MIN_HISTORY.days} days of observed price history. Return rankings use compound annual growth rate (CAGR) over the past year or the available history for younger vaults. CAGR is net of fees when known."
        thresholds = f"Minimum {format_usd(criteria.min_tvl)} TVL in the rankings and {format_usd(criteria.amm_min_tvl)} for AMM pools. Lending and RWA rankings also require {active}"
    return {
        "best": [
            ranking,
            thresholds,
            '<a href="https://tradingstrategy.ai/vaults">View the live vault ranking</a>',
        ],
    }


def run_report_checks(comparable_df: pd.DataFrame, data: VaultReportData, output_dir: Path, settings: VaultCheckSettings, criteria: ReportCriteria) -> CheckResult:
    """Run the investability check on the report's top lists and aggregate charts.

    Some top-ranking vaults are not investable in practice, e.g. a Morpho
    vault lending against a token with no market, and deciding that needs
    research outside the export, so an LLM agent runs the
    ``check-top-list-vaults`` skill, see
    :py:func:`eth_defi.vault_report.vault_checks.run_vault_checks` and the
    *Investability check* section of ``README-vault-report.md``.

    This wrapper binds the report's own list selection,
    :py:func:`~eth_defi.vault_report.rankings.collect_top_lists`, and passes the vaults of the average yield
    charts as ``aggregate_df``: those charts draw every vault as a dot, too
    many to research one by one, so their largest in-scope vaults are
    prescreened with onchain probes and only the vaults that raise signals
    go to the agent.

    :param comparable_df:
        Eligible vaults with an identified protocol.

    :param data:
        Report data, for the data date and the price file.

    :param output_dir:
        Report bundle; the check files are written here.

    :param settings:
        Agent and reuse settings.

    :param criteria:
        Report thresholds, including the ``check_*`` round limits.

    :return:
        Decisions of all rounds.
    """
    return run_vault_checks(
        functools.partial(collect_top_lists, criteria=criteria),
        comparable_df,
        data.data_end_at,
        data.prices_path,
        output_dir,
        settings,
        max_rounds=criteria.check_max_rounds,
        aggregate_df=select_average_yield_vaults(exclude_amm_pools(comparable_df, criteria), criteria),
        prescreen_min_tvl=criteria.check_prescreen_min_tvl,
        max_escalations=criteria.check_max_escalations,
    )


def log_check_summary(result: CheckResult | None) -> None:
    """Tell the operator what the investability check left for the editor.

    The post has no editor callouts, so the check's outcome goes to the log;
    the dated excluded vaults file records it for the editor.

    :param result:
        Check result, or ``None`` when the check did not run.
    """
    if result is None:
        logger.warning("The report was generated without the investability check; run it with VAULT_CHECK_AGENT before publishing, see README-vault-report.md")
        return
    logger.info("The investability check left %d vaults out of the post", len(result.excluded))
    if result.uncertain:
        logger.warning("The check could not decide on %d vaults, which stay in the report; resolve them before publishing: %s", len(result.uncertain), ", ".join(candidate.name for candidate in result.uncertain))


def build_report_sections(eligible_df: pd.DataFrame, criteria: ReportCriteria) -> dict[str, ReportSection]:
    """Select vaults for all report tables.

    The investability check uses the same rows at a greater depth.
    Here the chain table gets its own layout and annual tables get
    column headings matching the reporting period.

    :param eligible_df:
        Output of :py:func:`eth_defi.vault_report.sections.select_comparable_vaults`:
        eligible vaults with an identified protocol, with the vaults the
        investability check excluded already dropped.

    :param criteria:
        Report thresholds.

    :return:
        Section key -> section. Sections without vaults are omitted, which
        leaves their headings out of the post.
    """
    tables = select_table_rows(eligible_df, criteria)
    sections = {}
    for key, rows in tables.items():
        logger.info("Section %s: %d vaults", key, len(rows))
        if not rows.empty:
            sections[key] = ReportSection(rows, CHAIN_TABLE_COLUMNS, numbered=False) if key == "by_chain" else ReportSection(rows)
    if criteria.reporting_period == ReportingPeriod.yearly:
        annual_columns = {"3M ann.": "CAGR", "3M Sharpe": "Sharpe", "3M history": "1Y history"}
        for section in sections.values():
            section.columns = [annual_columns.get(column, column) for column in section.columns]
    return sections


def render_annual_table_sparklines(data: VaultReportData, sections: dict[str, ReportSection], output_dir: Path, theme: ChartTheme) -> dict[str, Path]:
    """Read listed vaults' daily prices and render one annual sparkline per ID.

    :param data: Report snapshot and cleaned price Parquet.
    :param sections: Ranked tables with exclusions already applied.
    :param output_dir: Bundle root for the generated images.
    :param theme: Chart colours.
    :return: Paths to generated sparks, indexed by vault ID.
    """
    vault_ids = {vault_id for section in sections.values() if "1Y history" in section.columns for vault_id in section.vaults_df.index}
    if not vault_ids:
        return {}
    end_at = pd.Timestamp(data.data_end_at).normalize()
    window = datetime.timedelta(days=365)
    prices = calculate_daily_share_prices(read_vault_share_prices(data.prices_path, sorted(vault_ids), start_at=end_at - window), preserve_first_price=True)
    image_dir = output_dir / "sparklines"
    image_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for vault_id, series in prices.items():
        filename = hashlib.sha256(vault_id.encode()).hexdigest()[:20] + ".png"
        path = image_dir / filename
        if render_table_sparkline(series, end_at, window, theme.positive, path):
            paths[vault_id] = path
    return paths


def _relative_urls(paths: dict[str, Path], output_dir: Path) -> dict[str, str]:
    """Keep local image references valid when the bundle moves."""
    return {key: path.relative_to(output_dir).as_posix() for key, path in paths.items()}


def _select_sections(
    data: VaultReportData,
    eligible_df: pd.DataFrame,
    criteria: ReportCriteria,
    output_dir: Path,
    vault_checks: VaultCheckSettings | None,
) -> tuple[dict[str, ReportSection], CheckResult | None]:
    """Apply the optional investability check before selecting the final tables.

    Keep the eligible rows intact for the market charts and dataset statistics.

    :param data: Snapshot used for the check date and price history.
    :param eligible_df: Eligible export rows indexed by vault ID.
    :param criteria: Report thresholds and list depths.
    :param output_dir: Directory for saved review decisions.
    :param vault_checks: Check settings or None to skip the review.
    :return: Tables after exclusions and the decisions to apply to chart rankings.
    """
    comparable_df = select_comparable_vaults(eligible_df)
    check_result = None
    if vault_checks is not None:
        check_result = run_report_checks(comparable_df, data, output_dir, vault_checks, criteria)
        comparable_df = apply_check_decisions(comparable_df, check_result.excluded)
    return build_report_sections(comparable_df, criteria), check_result


def _write_tables(
    data: VaultReportData,
    sections: dict[str, ReportSection],
    output_dir: Path,
    period: ReportingPeriod,
    theme: ChartTheme,
    *,
    check_sparklines: bool,
) -> tuple[dict[str, str], dict[str, Path]]:
    """Write HTML and CSV from the same ranked rows and attach the sparkline references.

    :param data: Snapshot used for annual share prices.
    :param sections: Selected tables. Updated in place for rendering with uploaded URLs later.
    :param output_dir: Report bundle with a tables directory.
    :param period: Edition controlling CSV columns and sparkline source.
    :param theme: Colours for annual sparklines.
    :param check_sparklines: Check published monthly images or generate annual images.
    :return: HTML by section key and generated PNG paths by vault ID.
    """
    paths = {}
    if check_sparklines and period == ReportingPeriod.yearly:
        paths = render_annual_table_sparklines(data, sections, output_dir, theme)
        urls = _relative_urls(paths, output_dir)
        for section in sections.values():
            section.annual_sparkline_urls = urls
    elif check_sparklines:
        ids = [vault_id for section in sections.values() for vault_id in section.vaults_df.index]
        available = frozenset(fetch_available_sparklines(ids))
        for section in sections.values():
            section.sparkline_ids = available

    columns = CSV_COLUMNS
    if period == ReportingPeriod.yearly:
        columns = [*columns, "one_year_cagr", "one_year_cagr_net", "one_year_history_days", "one_year_sharpe_best", "one_year_volatility", "lifetime_return_best"]
    tables = {}
    for key, section in sections.items():
        tables[key] = render_section_table(section)
        (output_dir / "tables" / f"{key}.html").write_text(tables[key])
        section.vaults_df[columns].to_csv(output_dir / "tables" / f"{key}.csv", index=False)
    return tables, paths


def _write_exclusions(result: CheckResult, end_at: datetime.datetime, title: str, output_dir: Path, audit_dir: Path | None) -> Path:
    """Keep excluded vaults in the editor's audit files outside the post body.

    :param result: Decisions across all investability rounds.
    :param end_at: Report timestamp in naive UTC.
    :param title: Edition title used in the audit record.
    :param output_dir: Local bundle with a tables directory.
    :param audit_dir: Optional directory for a second copy of the dated Markdown file.
    :return: Path to the repository copy when requested, otherwise the bundle copy.
    """
    pd.DataFrame(excluded_rows(result)).to_csv(output_dir / "tables" / "excluded.csv", index=False)
    markdown = render_excluded_vaults_markdown(result, end_at, title)
    path = output_dir / f"{end_at:%Y-%m-%d}-excluded-vaults.md"
    path.write_text(markdown)
    if audit_dir is not None:
        audit_dir.mkdir(parents=True, exist_ok=True)
        path = audit_dir / path.name
        path.write_text(markdown)
    logger.info("Excluded vaults written to %s", path)
    return path


def generate_monthly_vault_report(
    data: VaultReportData,
    output_dir: Path,
    criteria: ReportCriteria | None = None,
    previous: GhostPost | None = None,
    changelog_entries: list[str] | None = None,
    *,
    render_charts: bool = True,
    theme: ChartTheme = DARK_THEME,
    cache_dir: Path | None = None,
    check_sparklines: bool = True,
    vault_checks: VaultCheckSettings | None = None,
    podcasts: list[PodcastEpisode] | None = None,
    excluded_vaults_dir: Path | None = None,
) -> GeneratedReport:
    """Generate the report tables, charts and post body into a local bundle.

    The first stage of the monthly workflow; :py:func:`publish_report_draft`
    is the second. The steps run in this order because each one narrows the
    input of the next:

    1. Filter the export to eligible vaults (not blacklisted, known TVL and
       return, data no older than ``max_data_age``) and to comparable vaults
       (identified protocol). The TVL and activity minimums are applied
       later, per table, by the selectors.
    2. Run the investability check, when ``vault_checks`` is given, on the
       buffered rankings. Exclusions affect the tables, performance charts,
       flow charts and hero images. Market TVL still counts their balances.
    3. Select and render the tables with published monthly sparklines
       or locally generated annual sparklines.
    4. Record the excluded vaults in a dated Markdown file. The post never
       lists them; the file is committed with the report's pull request.
    5. Render the charts and hero images, unless ``render_charts`` is off.
    6. Copy the podcast images, render ``post.html`` and ``preview.html``
       with bundle-relative image paths, and write ``report.json``.

    Nothing here talks to the Ghost Admin API, so the bundle can be reviewed
    in a browser before anything is uploaded, and rerun cheaply with cached
    downloads and reused check decisions.

    :param data:
        Loaded vault metrics and prices, output of
        :py:func:`eth_defi.vault_report.data.fetch_vault_report_data`.

    :param output_dir:
        Where to write the bundle. Created if needed.

    :param criteria:
        Report thresholds. Defaults to :py:class:`~eth_defi.vault_report.sections.ReportCriteria` defaults.

    :param previous:
        The previous report post, read with the Ghost Content API. The new
        post links back to it and copies its evergreen sections, see
        :py:func:`eth_defi.vault_report.post.build_post_html`. ``None`` uses
        the default evergreen texts.

    :param changelog_entries:
        Changelog entries since the previous report, see
        :py:func:`eth_defi.vault_report.post.read_changelog_entries`. Written
        to ``report.json`` for the editor, never into the post.

    :param render_charts:
        Render PNG charts and the hero images. Needs Chrome for Kaleido.

    :param theme:
        Chart theme.

    :param cache_dir:
        Cache for logos and benchmark data. Defaults to ``{output_dir}/cache``.

    :param check_sparklines:
        Show price history in the tables. The monthly edition checks the website's
        published 90-day images. The annual edition renders 365-day images from
        the cleaned Parquet.

    :param vault_checks:
        Run the investability check, see :py:mod:`eth_defi.vault_report.vault_checks`.
        ``None`` skips it with a warning in the log.

    :param podcasts:
        Episodes for the podcast section. Monthly editions feature the latest
        episodes and annual editions list podcasts from the edition's calendar year.
        ``None`` or empty leaves the section out.

    :param excluded_vaults_dir:
        Directory, e.g. in the repository, for the dated Markdown record of the
        vaults the investability check left out. A copy is always written to
        the bundle.

    :return:
        Generated report description.
    """
    criteria = criteria or ReportCriteria()
    cache_dir = cache_dir or output_dir / "cache"
    (output_dir / "tables").mkdir(parents=True, exist_ok=True)

    eligible_df = filter_eligible_vaults(data.vaults_df, data.data_end_at, criteria)
    sections, check_result = _select_sections(data, eligible_df, criteria, output_dir, vault_checks)
    tables, table_sparkline_paths = _write_tables(data, sections, output_dir, criteria.reporting_period, theme, check_sparklines=check_sparklines)

    month_label = make_month_label(data.data_end_at)
    title = make_report_title(month_label)

    excluded_vaults_path = _write_exclusions(check_result, data.data_end_at, title, output_dir, excluded_vaults_dir) if check_result is not None else None
    log_check_summary(check_result)

    chart_paths, hero_path = {}, None
    if render_charts:
        # One shared headless Chrome for the whole batch instead of one browser per image
        with chart_renderer():
            chart_paths, hero_path = render_report_charts(
                data,
                eligible_df,
                sections,
                criteria,
                theme,
                output_dir=output_dir,
                cache_dir=cache_dir,
                tbill_yields=fetch_treasury_bill_yields(cache_dir),
                excluded=check_result.excluded if check_result else frozenset(),
            )

    podcast_image_paths = prepare_podcast_images(podcasts or [], theme, output_dir) if criteria.reporting_period == ReportingPeriod.monthly else {}
    context = PostContext(
        month_label=month_label,
        reporting_period=criteria.reporting_period,
        stats=_coverage_stats(data, eligible_df, criteria),
        tables=tables,
        charts=_relative_urls(chart_paths, output_dir),
        criteria_notes=make_criteria_notes(criteria),
        previous=previous,
        vault_urls=get_canonical_vault_links(data.vaults_df) if previous else {},
        podcasts=podcasts or [],
        podcast_images=_relative_urls(podcast_image_paths, output_dir),
    )
    report = GeneratedReport(
        output_dir=output_dir,
        title=title,
        slug=make_report_slug(data.data_end_at),
        excerpt=f"The best stablecoin yield in DeFi, {month_label} report.",
        data_end_at=data.data_end_at,
        context=context,
        chart_paths=chart_paths,
        sections=sections,
        hero_path=hero_path,
        vault_checks=check_result,
        podcast_image_paths=podcast_image_paths,
        table_sparkline_paths=table_sparkline_paths,
        excluded_vaults_path=excluded_vaults_path,
        changelog_entries=changelog_entries or [],
    )

    _write_post_bundle(report)
    return report


def _write_post_bundle(report: GeneratedReport) -> None:
    """Save both local HTML views and the manifest before any Ghost upload."""
    output_dir = report.output_dir
    post_html = build_post_html(report.context)
    (output_dir / "post.html").write_text(post_html)
    (output_dir / "preview.html").write_text(build_preview_html(report.title, post_html, report.hero_path.relative_to(output_dir).as_posix() if report.hero_path else None))
    write_report_manifest(report)
    logger.info("Report bundle written to %s", output_dir)


def prepare_podcast_images(episodes: list[PodcastEpisode], theme: ChartTheme, output_dir: Path) -> dict[str, Path]:
    """Write the podcast guests' logos and the service icons into the report bundle.

    Images for the *Latest podcasts* section of the post, rendered by
    :py:func:`eth_defi.vault_report.podcasts.render_podcast_episodes`. The
    logos come from the protocol and curator logo collection, so the post
    does not depend on the website serving them, and are drawn on dark tiles,
    because many logos are white and would disappear in light newsletter
    emails, see :py:func:`eth_defi.vault_report.branding.render_logo_tile`. The YouTube
    and Spotify icons are PNG renders of ``assets/podcast/*.svg``.
    :py:func:`publish_report_draft` uploads them to Ghost with the charts.

    :param episodes:
        Podcast episodes.

    :param theme:
        Theme of the blog page, for the logo variant.

    :param output_dir:
        Report bundle directory.

    :return:
        Image key -> PNG path in ``podcasts/``, keyed by
        :py:func:`~eth_defi.vault_report.podcasts.logo_image_key` and
        :py:func:`~eth_defi.vault_report.podcasts.icon_image_key`. Guests
        without a logo are left out. Empty when there are no episodes.
    """
    paths = {}
    if not episodes:
        return paths
    for service in PODCAST_SERVICES:
        target = output_dir / "podcasts" / "icons" / f"{service}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ASSETS_DIR / "podcast" / f"{service}.png", target)
        paths[icon_image_key(service)] = target
    # A guest may appear in several episodes: render each logo once, in episode order
    for slug in dict.fromkeys(episode.logo_slug for episode in episodes if episode.logo_slug):
        source = load_protocol_logo_path(slug, theme)
        if source is None:
            logger.warning("No logo for podcast guest %s", slug)
            continue
        paths[logo_image_key(slug)] = render_logo_tile(source, theme, output_dir / "podcasts" / f"{slug}.png")
    return paths


def write_report_manifest(report: GeneratedReport, ghost_post: GhostPost | None = None, editor_url: str | None = None) -> Path:
    """Write ``report.json`` describing the bundle.

    The machine-readable summary of a run, for the people and tools that
    finish the post rather than for readers: the editor takes the changelog
    candidates for *Report content updates* from it, the pull request review
    comment takes the investability check results from it (see
    ``README-best-vaults-news.md``), and the Ghost editor link points at the
    draft to finish. Paths are relative to the
    bundle, except the excluded vaults record, which may live in the
    repository.

    Written twice: by :py:func:`generate_monthly_vault_report` without a
    draft, then again by :py:func:`publish_report_draft` with the draft id,
    slug and editor link, so a bundle-only run still has a complete manifest.

    :param report:
        Generated report.

    :param ghost_post:
        The Ghost draft, if one was created or updated.

    :param editor_url:
        Ghost Admin editor link of the draft.

    :return:
        Manifest path.
    """
    previous = report.context.previous
    manifest = {
        "title": report.title,
        "slug": report.slug,
        "excerpt": report.excerpt,
        "meta_title": report.meta_title,
        "meta_description": report.meta_description,
        "data_end_at": report.data_end_at.isoformat(),
        "reporting_period": report.context.reporting_period.value,
        "stats": report.context.stats,
        "changelog_entries": report.changelog_entries,
        "excluded_vaults": str(report.excluded_vaults_path) if report.excluded_vaults_path else None,
        "sections": {key: len(section.vaults_df) for key, section in report.sections.items()},
        "charts": report.context.charts,
        "hero": report.hero_path.relative_to(report.output_dir).as_posix() if report.hero_path else None,
        # render_report_charts() always writes the square image next to hero.png
        "hero_square": "hero-square.png" if report.hero_path else None,
        "previous_report_slug": previous.slug if previous else None,
        "ghost_draft": {"id": ghost_post.id, "slug": ghost_post.slug, "editor_url": editor_url} if ghost_post else None,
        "vault_checks": summarise_checks(report.vault_checks) if report.vault_checks else None,
        "podcasts": [{**asdict(episode), "published_at": episode.published_at.isoformat() if episode.published_at else None} for episode in report.context.podcasts],
    }
    path = report.output_dir / "report.json"
    path.write_text(json.dumps(manifest, indent=2))
    return path


def publish_report_draft(
    report: GeneratedReport,
    admin_client: GhostAdminClient,
    tags: list[str] | None = None,
    *,
    overwrite_draft: bool = False,
    force_overwrite: bool = False,
    draft_record_path: Path | None = None,
    existing_slug: str | None = None,
) -> GhostPost:
    """Upload the images and create the Ghost draft post.

    The second stage of the monthly workflow, after
    :py:func:`generate_monthly_vault_report`. Uses the
    `Ghost Admin API <https://ghost.org/docs/admin-api/>`__ through
    :py:class:`~eth_defi.vault_report.ghost.GhostAdminClient`.

    Safety properties, see the *Ghost post draft* section of
    ``README-best-vaults-news.md``:

    - The draft is never published: publishing is a manual step in Ghost.
    - A published or scheduled post with the same slug is never touched.
    - An existing draft with the same slug is replaced only with
      ``overwrite_draft``, and only when the record of the pipeline's last
      write shows nobody has edited it since, because replacing it would lose
      the editor's work in Ghost. ``force_overwrite`` skips the comparison.
    - The feature image is left for the editor to choose and never sent, so
      a replaced draft keeps it; the bundle's ``hero.png`` is a ready-made option.

    Order of operations: the overwrite guard runs first, so a refused write
    fails before any image is uploaded and leaves no orphan images in the
    Ghost media library. The guard runs again inside
    :py:meth:`~eth_defi.vault_report.ghost.GhostAdminClient.create_or_update_draft`,
    right before the write, in case the editor saved the draft during the
    uploads. The post is then rendered again from the same
    :py:class:`~eth_defi.vault_report.post.PostContext` with the uploaded
    image URLs, so the draft and the local ``post.html`` differ only in
    their image sources.

    After the write the :py:class:`~eth_defi.vault_report.ghost.DraftRecord`
    is updated, so the next run can tell its own write from an editor's edit,
    and ``report.json`` gets the draft link.

    :param report:
        Output of :py:func:`generate_monthly_vault_report`.

    :param admin_client:
        Ghost Admin API client.

    :param tags:
        Tag names for the post.

    :param overwrite_draft:
        Replace an existing draft with the same slug if it is unedited.

    :param force_overwrite:
        Replace an existing draft without checking it for edits.

    :param draft_record_path:
        JSON record of the pipeline's last write to this draft, see
        :py:class:`~eth_defi.vault_report.ghost.DraftRecord`; the script keeps
        it at ``{CACHE_DIR}/ghost-drafts/{slug}.json``. Without it, an
        existing draft is replaced only with ``force_overwrite``.

    :param existing_slug:
        Explicit waiting draft to update and rename to the report's new month.
        The overwrite and manual edit protections still apply.

    :return:
        The Ghost draft post.

    :raise eth_defi.vault_report.ghost.GhostAPIError:
        The slug belongs to a published or scheduled post, or to a draft that
        may not be overwritten, or a Ghost request failed.
    """
    last_write = DraftRecord.load(draft_record_path) if draft_record_path else None
    # Fail before uploading images if the draft cannot be written
    admin_client.fetch_writable_draft(report.slug, overwrite_draft=overwrite_draft, last_write=last_write, force=force_overwrite, existing_slug=existing_slug)
    # Every run uploads fresh copies, so a replaced draft never points at the images of an earlier run
    chart_urls = {key: admin_client.upload_image(path) for key, path in tqdm(report.chart_paths.items(), desc="Uploading charts")}
    podcast_image_urls = {key: admin_client.upload_image(path) for key, path in report.podcast_image_paths.items()}
    tables = report.context.tables
    if report.table_sparkline_paths:
        sparkline_urls = {vault_id: admin_client.upload_image(path) for vault_id, path in tqdm(report.table_sparkline_paths.items(), desc="Uploading table sparklines")}
        tables = {key: render_section_table(replace(section, annual_sparkline_urls=sparkline_urls)) for key, section in report.sections.items()}
    body = build_post_html(replace(report.context, charts=chart_urls, podcast_images=podcast_image_urls, tables=tables))
    post = admin_client.create_or_update_draft(
        title=report.title,
        slug=report.slug,
        html=body,
        custom_excerpt=report.excerpt,
        meta_title=report.meta_title,
        meta_description=report.meta_description,
        tags=tags,
        overwrite_draft=overwrite_draft,
        last_write=last_write,
        force=force_overwrite,
        existing_slug=existing_slug,
    )
    if draft_record_path:
        # Fingerprint the HTML we sent, not Ghost's converted HTML: the fingerprint is designed to be equal
        # for both. updated_at and the feature image come from Ghost's response, so any later save triggers
        # the text comparison and a feature image the editor adds counts as an edit.
        DraftRecord(post_id=post.id, updated_at=post.updated_at, fingerprint=fingerprint_post_text(body), title=report.title, custom_excerpt=report.excerpt, feature_image=post.feature_image, meta_title=post.meta_title, meta_description=post.meta_description).save(draft_record_path)
    write_report_manifest(report, post, admin_client.get_editor_url(post))
    return post
