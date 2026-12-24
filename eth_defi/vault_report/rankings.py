"""Rank vaults for the newsletter and its investability check.

The check needs the same lists in ranking order, with spare candidates
to replace excluded vaults. Keep these selections independent of HTML,
chart rendering, network requests and the Ghost draft.
"""

from dataclasses import dataclass, replace

import pandas as pd

from eth_defi.vault_report.post import BEST_SECTIONS, BestSection
from eth_defi.vault_report.sections import (
    BEST_RETURNS,
    ReportCriteria,
    ReportingPeriod,
    exclude_amm_pools,
    exclude_chart_risks,
    rank_vaults,
    select_chain_chart_vaults,
    select_group,
    select_new_vaults,
    select_vaults_by_chain,
    select_yield_vaults,
)
from eth_defi.vault_report.vault_checks import candidate_depth

#: Vaults shown on both versions of the social preview.
HERO_VAULTS = 5


def _best_sections(criteria: ReportCriteria) -> tuple[BestSection, ...]:
    """Return the groups in editorial order, including Best returns only in annual editions."""
    if criteria.reporting_period == ReportingPeriod.yearly:
        return BEST_SECTIONS
    return tuple(section for section in BEST_SECTIONS if section.key != BEST_RETURNS)


def table_ranking_metric(section: BestSection, criteria: ReportCriteria) -> str:
    """Select the ranking column shared by the table and investability check.

    :param section: Section describing the ranking measure.
    :param criteria: Report period and selection thresholds.
    :return: Export column with the best available return or Sharpe ratio.
    """
    if section.measure == "sharpe":
        return "one_year_sharpe_best" if criteria.reporting_period == ReportingPeriod.yearly else section.metric
    return criteria.ranking_return


def select_table_rows(comparable_df: pd.DataFrame, criteria: ReportCriteria, *, sort_by_chain: bool = True) -> dict[str, pd.DataFrame]:
    """Rank the rows of each table before applying display formatting.

    The AMM section always includes pools. Cross-group rankings follow
    the edition's AMM policy. Keep empty frames so the check can record
    the same list names regardless of how many vaults qualified.

    :param comparable_df: Comparable vaults indexed by ID, after exclusions.
    :param criteria: Report period, thresholds and list depths.
    :param sort_by_chain: Alphabetise the chain table for display. The check needs rank order.
    :return: Section keys mapped to ranked rows with the original metric columns.
    """
    tables = {}
    for section in _best_sections(criteria):
        if section.include_table:
            metric = table_ranking_metric(section, criteria)
            tables[section.key] = select_group(comparable_df, criteria, section.group, by=metric).head(criteria.top_n)

    ranked = exclude_amm_pools(comparable_df, criteria)
    if criteria.reporting_period == ReportingPeriod.monthly:
        tables["new"] = select_new_vaults(ranked, criteria)
    tables["by_chain"] = select_vaults_by_chain(ranked, criteria, sort_by_chain=sort_by_chain)
    return tables


def select_performance_chart_vaults(comparable_df: pd.DataFrame, criteria: ReportCriteria, section: BestSection, depth: int) -> pd.DataFrame:
    """Rank by the chart's return or Sharpe ratio and remove risky vaults before truncating.

    :param comparable_df: Comparable vaults indexed by ID, after exclusions.
    :param criteria: Report period and thresholds.
    :param section: Group and measure to chart.
    :param depth: Maximum number of vaults to return.
    :return: Eligible metric rows, best first.
    """
    metric = table_ranking_metric(section, criteria) if section.measure == "sharpe" else criteria.chart_return
    ranked = select_group(comparable_df, criteria, section.group, by=metric)
    return exclude_chart_risks(ranked, criteria).head(depth)


def select_new_chart_vaults(new_vaults_df: pd.DataFrame, criteria: ReportCriteria) -> pd.DataFrame:
    """Select the vaults of the new vaults chart.

    The top of the new vaults table, in its order, leaving out Dangerous and
    worse vaults like every chart. Picking from the table, which the
    investability check already covers, needs no check list of its own.

    :param new_vaults_df:
        The new vaults table, see :py:func:`eth_defi.vault_report.sections.select_new_vaults`.

    :param criteria:
        Report thresholds.

    :return:
        Chart vaults, best first.
    """
    return exclude_chart_risks(new_vaults_df, criteria).head(criteria.performance_chart_vaults)


def select_hero_vaults(yield_universe: pd.DataFrame, criteria: ReportCriteria, depth: int = HERO_VAULTS) -> pd.DataFrame:
    """Choose lower-volatility yield vaults for the social preview.

    :param yield_universe: Yield vaults from :py:func:`eth_defi.vault_report.sections.select_yield_vaults`.
    :param criteria: Return, risk and volatility limits for the edition.
    :param depth: Number of vaults to show or check.
    :return: Eligible metric rows, best return first.
    """
    candidates = yield_universe.loc[(yield_universe[criteria.chart_return] <= criteria.chart_max_return) & (yield_universe[criteria.chart_volatility] <= criteria.hero_max_volatility)]
    return rank_vaults(candidates, criteria.chart_return).pipe(exclude_chart_risks, criteria).head(depth)


@dataclass(slots=True, frozen=True)
class ChartRankings:
    """Ranked chart rows and their underlying populations, indexed by vault ID."""

    #: Comparable vaults subject to the edition's AMM policy.
    ranked: pd.DataFrame
    #: Yield vaults eligible for the hero and risk charts.
    yield_universe: pd.DataFrame
    #: Performance leaders by section, including chart-only groups.
    performance: dict[BestSection, pd.DataFrame]
    #: Winners and runners-up on each chain.
    by_chain: pd.DataFrame
    #: Lower-volatility yield vaults for the social images.
    hero: pd.DataFrame


def select_chart_rankings(comparable_df: pd.DataFrame, criteria: ReportCriteria, *, hero_depth: int = HERO_VAULTS) -> ChartRankings:
    """Rank the charts and social images for publication or a buffered check.

    :param comparable_df: Comparable vaults indexed by ID, after exclusions.
    :param criteria: Report period, thresholds and chart depths.
    :param hero_depth: Number of social image candidates to keep.
    :return: Ranked metric rows for the chart builders and the investability check.
    """
    ranked = exclude_amm_pools(comparable_df, criteria)
    yield_universe = select_yield_vaults(ranked, criteria)
    return ChartRankings(
        ranked=ranked,
        yield_universe=yield_universe,
        performance={section: select_performance_chart_vaults(comparable_df, criteria, section, criteria.performance_chart_vaults) for section in _best_sections(criteria)},
        by_chain=select_chain_chart_vaults(ranked, criteria),
        hero=select_hero_vaults(yield_universe, criteria, hero_depth),
    )


def collect_top_lists(comparable_df: pd.DataFrame, criteria: ReportCriteria) -> dict[str, pd.DataFrame]:
    """Select the newsletter rankings with spare candidates for the investability check.

    Keep table and chart lists interleaved in the original order because
    candidate files and reusable decisions depend on that order. The new
    vaults chart is a subset of its table and needs no separate list.

    :param comparable_df: Comparable vaults indexed by ID, with each round's exclusions applied.
    :param criteria: Display thresholds and the fraction of extra candidates to check.
    :return: Check list names mapped to metric rows in rank order.
    """
    ratio = criteria.check_buffer_ratio
    buffered = replace(
        criteria,
        top_n=candidate_depth(criteria.top_n, ratio),
        performance_chart_vaults=candidate_depth(criteria.performance_chart_vaults, ratio),
        chain_top_n=candidate_depth(criteria.chain_top_n, ratio),
    )
    tables = select_table_rows(comparable_df, buffered, sort_by_chain=False)
    charts = select_chart_rankings(comparable_df, buffered, hero_depth=candidate_depth(HERO_VAULTS, ratio))
    lists = {}
    for section, rows in charts.performance.items():
        if section.include_table:
            lists[f"table:{section.key}"] = tables.pop(section.key)
        lists[f"chart:{section.key}"] = rows
    lists.update({f"table:{key}": rows for key, rows in tables.items()})
    lists["chart:by_chain_best"] = charts.by_chain
    lists["chart:hero"] = charts.hero
    return lists
