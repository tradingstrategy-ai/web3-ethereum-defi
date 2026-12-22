"""Test vault metrics calculations and charts."""

import datetime
import json
import logging
import os.path
import pickle
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Literal
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pyarrow as pa
import pytest
import zstandard as zstd
from plotly.graph_objects import Figure

from eth_defi.derive.v3_vault_data_export import create_derive_v3_vault_row
from eth_defi.erc_4626 import scan as scan_module
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.d2.vault import D2_PROTOCOL_NAME, D2Vault, format_d2_vault_note
from eth_defi.erc_4626.vault_protocol.shift.vault import ShiftVault
from eth_defi.erc_4626.vault_protocol.veranta.constants import VERANTA_VAULT_ADDRESS, VERANTA_VAULT_MANAGER_ADDRESS
from eth_defi.erc_4626.vault_protocol.veranta.vault import VerantaVault
from eth_defi.grvt.vault_data_export import create_grvt_vault_row
from eth_defi.hibachi.vault_data_export import create_hibachi_vault_row
from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID
from eth_defi.hyperliquid.vault_data_export import create_hyperliquid_vault_row
from eth_defi.lighter.constants import LIGHTER_ETHEREUM, LIGHTER_ROBINHOOD, LighterAPIConfig
from eth_defi.lighter.vault_data_export import create_lighter_pool_row
from eth_defi.research import vault_metrics
from eth_defi.research.k_ratio import calculate_k_ratio
from eth_defi.research.sparkline import export_sparkline_as_png, export_sparkline_as_svg, extract_vault_price_data, render_sparkline_simple
from eth_defi.research.vault_benchmark import visualise_vault_return_benchmark
from eth_defi.research.vault_metrics import (
    CryptoUSDConversionContext,
    PeriodMetrics,
    apply_abnormal_value_checks,
    apply_morpho_not_in_api_check,
    calculate_annualised_volatility_from_daily_returns,
    calculate_crypto_usd_period_results,
    calculate_hourly_returns_for_all_vaults,
    calculate_lifetime_metrics,
    calculate_period_metrics,
    calculate_returns,
    calculate_sharpe_ratio_from_returns,
    calculate_sparse_daily_returns_for_all_vaults,
    cross_check_data,
    display_vault_chart_and_tearsheet,
    export_lifetime_row,
    format_lifetime_table,
    make_vault_display_flags,
    prepare_daily_share_price_series,
    resample_returns,
)
from eth_defi.research.wrangle_vault_prices import forward_fill_vault, materialise_daily_crypto_prices, process_raw_vault_scan_data
from eth_defi.token import USDC_NATIVE_TOKEN
from eth_defi.types import Percent
from eth_defi.vault.base import VaultSpec, WithdrawalDelayType, WithdrawalPeriod
from eth_defi.vault.fee import FeeData, HighWaterMark, VaultFeeMode
from eth_defi.vault.flag import CHAIN_SCOPED_VAULT_NOTES, NOT_IN_MORPHO_API, PROTOCOL_FLAGS_AND_NOTES, PROTOCOL_NOTES, SUMMER_FI_ILLIQUID, VAULT_FLAGS_AND_NOTES, VAULT_NOTES, VaultFlag
from eth_defi.vault.handwritten_metadata import VERANTA_VAULT_METADATA
from eth_defi.vault.price_source import PriceSource
from eth_defi.vault.risk import VaultTechnicalRisk
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase


def test_sparse_share_prices_are_regularised_once_for_daily_risk_metrics() -> None:
    """Accept forward filling as the common sparse-series approximation."""

    observations = pd.Series(
        [100.0, 121.0],
        index=pd.to_datetime(["2026-01-01 12:00:00", "2026-01-04 12:00:00"]),
    )

    daily_prices, daily_returns = prepare_daily_share_price_series(observations)

    # The accepted approximation makes unobserved days flat and assigns the
    # complete intervening movement to the next observed day.
    assert daily_prices.tolist() == [100.0, 100.0, 100.0, 121.0]
    assert pd.isna(daily_returns.iloc[0])
    assert daily_returns.iloc[1:].tolist() == pytest.approx([0.0, 0.0, 0.21])
    assert calculate_annualised_volatility_from_daily_returns(daily_returns) == pytest.approx(daily_returns.dropna().std() * 365**0.5)
    assert calculate_sharpe_ratio_from_returns(daily_returns) == pytest.approx(daily_returns.dropna().mean() / daily_returns.dropna().std() * 365**0.5)


@pytest.mark.parametrize("period, lookback_days", [("1W", 7), ("1M", 30), ("3M", 90), ("6M", 180), ("1Y", 365), ("lifetime", None)])
def test_period_k_ratio_uses_complete_daily_price_window(period: vault_metrics.Period, lookback_days: int | None) -> None:
    """Fit every lookback's prices, including its first day, on the existing fee basis."""
    index = pd.date_range("2025-01-01 12:00:00", periods=401, freq="D")
    t = np.arange(len(index))
    observations = pd.Series(np.exp(0.0005 * t + 0.01 * np.sin(t / 5)), index=index)
    daily_prices, daily_returns = prepare_daily_share_price_series(observations)
    fees = FeeData(fee_mode=VaultFeeMode.externalised, management=0.02, performance=0.2, deposit=0.0, withdraw=0.0)

    result = calculate_period_metrics(
        period=period,
        gross_fee_data=fees,
        net_fee_data=fees.get_net_fees(),
        share_price_hourly=observations,
        share_price_daily=daily_prices,
        daily_returns=daily_returns,
        tvl=pd.Series(1_000.0, index=index),
        now_=index[-1],
    )

    window = daily_prices if lookback_days is None else daily_prices.iloc[-(lookback_days + 1) :]
    assert result.error_reason is None
    assert result.daily_samples == len(window)
    assert result.k_ratio == pytest.approx(calculate_k_ratio(window))
    assert result.k_ratio != pytest.approx(calculate_k_ratio(window.iloc[1:]))
    exported = export_lifetime_row(pd.Series({"period_results": [result]}))
    assert exported["period_results"][0]["k_ratio"] == result.k_ratio
    json.dumps(exported, allow_nan=False)


def test_period_k_ratio_preserves_forward_filled_days() -> None:
    """Sparse prices fit a consecutive daily curve rather than compressed observations."""
    observations = pd.Series([100.0, 108.0, 104.0, 112.0], index=pd.to_datetime(["2026-01-01 12:00:00", "2026-01-04 12:00:00", "2026-01-10 12:00:00", "2026-01-16 12:00:00"]))
    daily_prices, daily_returns = prepare_daily_share_price_series(observations)
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0.0, performance=0.0, deposit=0.0, withdraw=0.0)

    result = calculate_period_metrics(
        period="lifetime",
        gross_fee_data=fees,
        net_fee_data=fees,
        share_price_hourly=observations,
        share_price_daily=daily_prices,
        daily_returns=daily_returns,
        tvl=pd.Series(1_000.0, index=observations.index),
        now_=observations.index[-1],
    )

    assert result.error_reason is None
    assert result.daily_samples == 16
    assert result.k_ratio == pytest.approx(calculate_k_ratio(daily_prices))
    assert result.k_ratio != pytest.approx(calculate_k_ratio(observations))


@pytest.mark.parametrize("curve", ["flat", "exponential", "zero", "negative", "nan", "infinite"])
def test_period_k_ratio_exports_undefined_curves_as_null(curve: str) -> None:
    """An unusable wealth curve leaves the score null without discarding the period."""
    index = pd.date_range("2026-01-01", periods=20, freq="D")
    t = np.arange(len(index))
    prices = np.ones(len(index)) if curve == "flat" else np.exp(0.001 * t)
    if curve not in {"flat", "exponential"}:
        prices *= np.exp(0.01 * np.sin(t))
    observations = pd.Series(prices, index=index)
    daily_prices = observations.copy()
    if curve in {"zero", "negative", "nan", "infinite"}:
        daily_prices.iloc[5] = {"zero": 0.0, "negative": -1.0, "nan": np.nan, "infinite": np.inf}[curve]
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0.0, performance=0.0, deposit=0.0, withdraw=0.0)

    result = calculate_period_metrics(
        period="lifetime",
        gross_fee_data=fees,
        net_fee_data=fees,
        share_price_hourly=observations,
        share_price_daily=daily_prices,
        daily_returns=daily_prices.pct_change(fill_method=None),
        tvl=pd.Series(1_000.0, index=index),
        now_=index[-1],
    )

    assert result.error_reason is None
    assert result.k_ratio is None
    exported = export_lifetime_row(pd.Series({"period_results": [result]}))
    assert exported["period_results"][0]["k_ratio"] is None
    json.dumps(exported, allow_nan=False)


def test_calculate_sharpe_requires_two_weeks_and_ten_price_samples() -> None:
    """Reject short or sparse histories before they become ranking signals.

    1. Supply enough returns over fewer than 14 calendar days.
    2. Supply fewer than ten price observations over 14 calendar days.
    3. Confirm only the eligible series yields a Sharpe ratio.
    """

    returns = pd.Series([0.001, 0.002] * 5)

    # 1. A short launch history must not be annualised.
    assert (
        vault_metrics.calculate_sharpe_ratio_from_returns(
            returns,
            sample_duration=pd.Timedelta(days=13),
        )
        is None
    )

    # 2. A sparse history must not be annualised either.
    assert (
        vault_metrics.calculate_sharpe_ratio_from_returns(
            returns.iloc[:8],
            sample_duration=pd.Timedelta(days=14),
        )
        is None
    )

    # 3. Ten price observations over two weeks are eligible.
    assert vault_metrics.calculate_sharpe_ratio_from_returns(
        returns.iloc[:9],
        sample_duration=pd.Timedelta(days=14),
    ) == pytest.approx(52.35986588557648)


def test_period_metrics_rejects_empty_share_price_series_cleanly() -> None:
    """A raw vault group without usable prices must not abort the batch."""

    empty = pd.Series(index=pd.DatetimeIndex([]), dtype="float64")
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0, performance=0, deposit=0, withdraw=0)

    result = calculate_period_metrics(
        period="lifetime",
        gross_fee_data=fees,
        net_fee_data=fees,
        share_price_hourly=empty,
        share_price_daily=empty,
        daily_returns=empty,
        tvl=empty,
        now_=pd.Timestamp("2026-01-01"),
    )

    assert result.error_reason == "Vault has no usable share-price observations"
    assert result.raw_samples == 0
    assert result.k_ratio is None


@pytest.mark.parametrize("period", ["1M", "3M", "lifetime"])
def test_launch_returns_are_absolute_without_annualised_ranking_signals(period: str) -> None:
    """Keep launch-week absolute returns without annualised ranking signals.

    Incomplete fixed windows and short lifetime histories still expose the
    observed gain, together with the reason annualisation is withheld.

    :param period:
        Requested fixed lookback or lifetime period.
    :return:
        ``None`` after checking the absolute and annualised return fields.
    """
    prices = pd.Series([100.0, 111.1264819464673], index=pd.to_datetime(["2026-09-24 12:00", "2026-10-01 19:00"]))
    daily, returns = prepare_daily_share_price_series(prices)
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0, performance=0, deposit=0, withdraw=0)
    result = calculate_period_metrics(period, fees, fees, prices, daily, returns, prices * 1000, now_=prices.index[-1])
    assert result.error_reason is None
    assert result.returns_gross == pytest.approx(0.11126481946467304)
    assert result.cagr_gross is None
    assert result.cagr_net is None
    assert result.annualisation_error_reason


def test_same_day_observations_keep_absolute_return() -> None:
    """Retain the first trading day's observed loss.

    The initial price establishes both the absolute return and drawdown
    basis before a full day or an annualisation window is available.

    :return:
        ``None`` after checking launch-day returns and drawdown.
    """
    prices = pd.Series([100.0, 80.0], index=pd.to_datetime(["2026-09-24 12:00", "2026-09-24 18:00"]))
    daily, returns = prepare_daily_share_price_series(prices)
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0, performance=0, deposit=0, withdraw=0)
    result = calculate_period_metrics("lifetime", fees, fees, prices, daily, returns, prices * 1000, now_=prices.index[-1])
    assert result.returns_gross == pytest.approx(-0.2)
    assert result.max_drawdown == pytest.approx(-0.2)
    assert result.cagr_gross is None


def test_annualisation_uses_fractional_elapsed_days() -> None:
    """Use the complete elapsed time when annualising returns.

    Intraday endpoint times must retain the fractional day in a 30.5-day
    holding period rather than inflating CAGR by rounding down.

    :return:
        ``None`` after checking CAGR against the elapsed-time formula.
    """
    prices = pd.Series([100.0, 110.0], index=pd.to_datetime(["2026-01-01 00:00", "2026-01-31 12:00"]))
    daily, returns = prepare_daily_share_price_series(prices)
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0, performance=0, deposit=0, withdraw=0)
    result = calculate_period_metrics("lifetime", fees, fees, prices, daily, returns, prices * 1000, now_=prices.index[-1])
    assert result.cagr_gross == pytest.approx(1.1 ** (365.25 / 30.5) - 1)


def test_zero_initial_price_does_not_publish_a_zero_return(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Withhold returns when the initial observation cannot establish a basis.

    A zero starting NAV followed by a positive price has no defined percentage
    return. Neither the period nor the legacy export should claim zero profit.

    :param vault_db:
        Metadata fixture supplying the required vault fields.
    :param price_df:
        Timestamp-indexed price fixture supplying accounting columns.
    :return:
        ``None`` after checking period errors and null exported returns.
    """
    source = pd.concat([price_df.iloc[:1]] * 2).copy()
    source.index = pd.to_datetime(["2026-01-01 12:00", "2026-02-01 12:00"])
    source["share_price"] = [0.0, 1.0]
    metrics = calculate_lifetime_metrics(source, vault_db).iloc[0]
    lifetime = vault_metrics.get_period_metrics(metrics["period_results"], "lifetime")
    assert lifetime.error_reason == "Returns require a non-zero starting share price"
    assert metrics["lifetime_return"] is None
    assert metrics["cagr"] is None


def test_zero_basis_fixed_periods_do_not_publish_legacy_zero_returns(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Withhold fixed-period fields independently from a valid lifetime basis.

    A vault can start above zero, reach zero and recover. Fixed windows that
    begin at zero must retain null legacy fields alongside their period error.

    :param vault_db:
        Metadata fixture supplying the required vault fields.
    :param price_df:
        Timestamp-indexed price fixture supplying accounting columns.
    :return:
        ``None`` after checking valid lifetime and invalid fixed-period fields.
    """
    end = pd.Timestamp("2026-10-01 18:00")
    source = pd.concat([price_df.iloc[:1]] * 4).copy()
    source.index = pd.DatetimeIndex([end - pd.Timedelta(days=180), end - pd.Timedelta(days=90), end - pd.Timedelta(days=30), end])
    source["share_price"] = [100.0, 0.0, 0.0, 110.0]
    metrics = calculate_lifetime_metrics(source, vault_db).iloc[0]
    assert metrics["lifetime_return"] == pytest.approx(0.1)
    for period in ("1M", "3M"):
        result = vault_metrics.get_period_metrics(metrics["period_results"], period)
        assert result.share_price_start == 0
        assert result.error_reason == "Returns require a non-zero starting share price"
    columns = (
        "one_month_returns",
        "one_month_returns_net",
        "one_month_cagr",
        "one_month_cagr_net",
        "three_months_returns",
        "three_months_returns_net",
        "three_months_cagr",
        "three_months_cagr_net",
        "three_months_volatility",
        "three_months_sharpe",
        "three_months_sharpe_net",
    )
    assert all(metrics[column] is None for column in columns)


def test_single_observation_keeps_legacy_returns_unavailable(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Withhold legacy returns until a second observation establishes performance.

    One price supplies current assets but cannot establish an absolute return,
    annualised return or risk series. Those fields must remain unavailable.

    :param vault_db:
        Metadata fixture supplying the required vault fields.
    :param price_df:
        Timestamp-indexed price fixture supplying accounting columns.
    :return:
        ``None`` after checking null lifetime and fixed-period exports.
    """
    metrics_df = calculate_lifetime_metrics(price_df.iloc[:1], vault_db)
    metrics = metrics_df.iloc[0]
    columns = ("lifetime_return", "cagr", "one_month_returns", "one_month_cagr", "three_months_returns", "three_months_cagr", "three_months_volatility", "three_months_sharpe")
    assert all(metrics[column] is None for column in columns)
    formatted = format_lifetime_table(metrics_df, drop_blacklisted=False)
    assert formatted.iloc[0]["3M volatility"] == "---"


@pytest.mark.parametrize(
    ("mode", "presentation", "gross", "net", "expected"),
    [
        ("percent", "split", [None, 0.0, 0.1], [None, None, 0.0], ["--- (---)", "--- (0.0%)", "0.0% (10.0%)"]),
        ("percent", "net_only", [None, 0.0, 0.1], [None, None, 0.0], ["---", "0.0% (g)", "0.0% (n)"]),
        ("usd", "split", [None, 0.0, 10.0], [None, None, 0.0], ["--- (---)", "--- (0)", "0 (10)"]),
    ],
)
def test_return_display_distinguishes_missing_and_zero_values(
    mode: Literal["percent", "usd"],
    presentation: Literal["split", "net_only"],
    gross: list[float | None],
    net: list[float | None],
    expected: list[str],
) -> None:
    """Display unavailable metrics without hiding genuine zero returns or assets.

    Percentage and asset presentations preserve the distinction between an
    unknown value, a known zero and the fallback from net to gross returns.

    :param mode:
        Percentage-return or asset-value presentation.
    :param presentation:
        Combined net/gross or preferred-net presentation.
    :param gross:
        Numeric or missing gross returns, or peak assets.
    :param net:
        Numeric or missing net returns, or current assets.
    :param expected:
        Correct display strings for the supplied observations.
    :return:
        ``None`` after checking the rendered text.
    """
    actual = vault_metrics.combine_return_columns(pd.Series(gross, dtype=object), pd.Series(net, dtype=object), mode=mode, profit_presentation=presentation)
    assert actual.tolist() == expected


def test_lifetime_cleaning_keeps_nullable_cagr() -> None:
    """Keep eligible young records when CAGR uses a nullable numeric dtype.

    Nullable comparisons produce an unknown boolean for missing CAGR. The
    analysis filter must retain that row while rejecting excessive known CAGR.

    :return:
        ``None`` after checking unavailable, ordinary and excessive returns.
    """
    names = ["young", "eligible", "excessive"]
    metrics = pd.DataFrame(
        {"cagr": pd.Series([None, 0.1, 5.0], index=names, dtype="Float64"), "peak_nav": [1000.0] * 3, "event_count": [25] * 3, "protocol_slug": ["example"] * 3, "address": ["0x0000000000000000000000000000000000000001"] * 3},
        index=names,
    )
    cleaned = vault_metrics.clean_lifetime_metrics(metrics, logger=lambda _message: None)
    assert cleaned.index.tolist() == ["young", "eligible"]


def test_flat_initial_interval_is_included_in_daily_risk_metrics() -> None:
    """Treat a flat partial first day consistently with a moving first day.

    Both observed daily intervals contribute to dispersion; omitting the
    initial zero return would falsely report zero volatility for this curve.

    :return:
        ``None`` after checking volatility against both observed returns.
    """
    prices = pd.Series([100.0, 100.0, 110.0], index=pd.to_datetime(["2026-01-01 12:00", "2026-01-01 18:00", "2026-01-02 18:00"]))
    daily, returns = prepare_daily_share_price_series(prices)
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0, performance=0, deposit=0, withdraw=0)
    metrics = calculate_period_metrics("lifetime", fees, fees, prices, daily, returns, prices * 1000, now_=prices.index[-1])
    assert metrics.volatility == pytest.approx(np.std([0.0, 0.1], ddof=1) * np.sqrt(365))


@pytest.mark.parametrize("elapsed", [pd.Timedelta(hours=6), pd.Timedelta(days=30, hours=6)])
def test_native_and_usd_metrics_align_real_observations(vault_db: VaultDatabase, price_df: pd.DataFrame, elapsed: pd.Timedelta) -> None:
    """Align native and USD return windows and asset observations.

    Launch-day and mature intraday histories use the same endpoints. USD TVL
    must use their real observation times rather than midnight state labels.

    :param vault_db:
        Metadata fixture supplying the required vault fields.
    :param price_df:
        Timestamp-indexed price fixture supplying accounting columns.
    :param elapsed:
        Observed holding duration, including its fractional day.
    :return:
        ``None`` after checking aligned windows, annualisation and USD assets.
    """
    start = pd.Timestamp("2026-01-01 12:00")
    source = pd.concat([price_df.iloc[:1]] * 2).copy()
    source.index = pd.DatetimeIndex([start, start + elapsed])
    source["share_price"] = [1.0, 1.1]
    source["total_assets"] = [2.0, 3.0]
    spec = VaultSpec.parse_string(source["id"].iloc[0])
    metadata = dict(vault_db.rows[spec])
    metadata["Denomination"] = "ETH"
    rates = pd.Series(2000.0, index=pd.date_range(start.normalize(), source.index[-1].normalize(), freq="D"))
    context = CryptoUSDConversionContext(rates_by_family={"eth": rates}, errors_by_family={}, vault_families={spec.as_string_id(): "eth"})
    metrics = calculate_lifetime_metrics(source.resample("D").last(), {spec: metadata}, price_observations=source, crypto_usd_conversion_context=context).iloc[0]
    native = vault_metrics.get_period_metrics(metrics["period_results"], "1M")
    usd = vault_metrics.get_period_metrics(metrics["periodic_metrics_usd"], "1M")
    assert usd.samples_start_at == native.samples_start_at == start
    assert usd.period_end_at == native.period_end_at == source.index[-1]
    assert usd.tvl_start == pytest.approx(4000.0)
    assert usd.tvl_end == pytest.approx(6000.0)
    if elapsed >= pd.Timedelta(days=30):
        assert usd.cagr_gross == pytest.approx(native.cagr_gross)
    else:
        assert usd.cagr_gross is native.cagr_gross is None


def test_performance_filter_keeps_young_vaults(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Keep young vaults in the analysis helper while CAGR is unavailable.

    NAV and activity thresholds still apply, but a missing annualised return
    must not discard an otherwise eligible launch-period record.

    :param vault_db:
        Metadata fixture supplying the required vault fields.
    :param price_df:
        Timestamp-indexed price fixture supplying accounting columns.
    :return:
        ``None`` after checking the surviving absolute-return record.
    """
    source = pd.concat([price_df.iloc[:1]] * 2).copy()
    source.index = pd.to_datetime(["2026-01-01 12:00", "2026-01-08 18:00"])
    source["share_price"] = [1.0, 1.1]
    metrics = vault_metrics.calculate_performance_metrics_for_all_vaults(vault_db, source, lifetime_min_nav_threshold=0, min_events=0, logger=lambda _message: None)
    assert len(metrics) == 1
    assert metrics.iloc[0]["lifetime_return"] == pytest.approx(0.1)
    assert metrics.iloc[0]["cagr"] is None


def test_mwin_export_starts_after_oracle_reset(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Keep the first comparable mWIN price even if the next mint occurs later.

    :param vault_db: Supplies the scanner metadata fields.
    :param price_df: Supplies the raw accounting columns.
    :return: None after checking the cleaned observations and exported returns.
    """
    spec = VaultSpec(1, "0x4e72025984424e52838cf8953e2863eff036b67a")
    metadata = dict(next(iter(vault_db.rows.values())))
    metadata.update(Name="Midas Wellington Income Opportunities", Address=spec.vault_address, Protocol="Midas", Denomination="USDC", _strategy_tags=None)
    metadata["_detection_data"] = replace(metadata["_detection_data"], chain=1, address=spec.vault_address, features={ERC4626Feature.midas_like})
    rows = {spec: metadata}
    # Production samples either side of the 29 July oracle change. Supply
    # changed before the reset, so the usual inactive-period filter is insufficient.
    times = pd.to_datetime(["2026-06-11 10:35:47", "2026-07-28 14:17:35", "2026-08-04 16:51:23", "2026-08-05 00:53:11", "2026-08-05 09:55:11", "2026-12-16 01:03:59"])
    source = pd.concat([price_df.iloc[:1]] * len(times), ignore_index=True)
    source["timestamp"] = times
    source["chain"] = spec.chain_id
    source["address"] = spec.vault_address
    source["id"] = spec.as_string_id()
    source["share_price"] = [1.0, 1.00175916, 130329.53068702, 130329.53068702, 130390.39729105, 132147.27653458]
    source["block_number"] = [25293655, 25631864, 25682864, 25685264, 25687964, 26639471]
    source["total_supply"] = [100.0, 7.706079, 8.706079, 8.706079, 9.779778, 60.003273]
    source["total_assets"] = source["share_price"] * source["total_supply"]
    cleaned = process_raw_vault_scan_data(rows, source)
    assert cleaned.index.equals(times[2:])
    daily = calculate_hourly_returns_for_all_vaults(cleaned)
    metrics = calculate_lifetime_metrics(daily, rows, price_observations=cleaned[["id", "share_price", "total_assets", "block_number"]]).iloc[0]
    exported = export_lifetime_row(metrics)
    assert exported["first_updated_at"] == "2026-08-04T16:51:23"
    assert exported["lifetime_return"] == pytest.approx(0.013947306017124017)
    assert exported["cagr"] == pytest.approx(0.0386693488884724)
    assert vault_metrics.get_period_metrics(metrics["period_results"], "6M").cagr_gross is None


@pytest.mark.parametrize("crypto_bundle", [False, True])
def test_arcus_export_uses_real_prices_before_daily_aggregation(vault_db: VaultDatabase, price_df: pd.DataFrame, *, crypto_bundle: bool) -> None:
    """Preserve the GME launch loss through both metric export paths.

    Four onchain-verified production observations reproduce the sign reversal
    caused by dropping the initial price before daily aggregation.

    :param vault_db:
        Metadata fixture supplying the required vault fields.
    :param price_df:
        Timestamp-indexed price fixture supplying accounting columns.
    :param crypto_bundle:
        Whether to exercise the sparse private daily price bundle.
    :return:
        ``None`` after checking endpoints, returns, tags and drawdown.
    """
    spec = VaultSpec(4663, "0x1a596466cb593bee293be8366d9ce493582189c2")
    metadata = dict(next(iter(vault_db.rows.values())))
    metadata.update(Name="Arcus GME (5x Short)", Address=spec.vault_address, Protocol="Arcus", Denomination="USDG", _strategy_tags=None)
    metadata["_detection_data"] = replace(metadata["_detection_data"], chain=4663, address=spec.vault_address, features={ERC4626Feature.arcus_like})
    times = pd.to_datetime(["2026-09-24 12:10:57", "2026-09-24 16:36:28", "2026-09-24 18:37:08", "2026-10-01 19:24:45"])
    source = pd.concat([price_df.iloc[:1]] * 4).copy()
    source.index = times
    source["id"] = spec.as_string_id()
    source["chain"] = spec.chain_id
    source["address"] = spec.vault_address
    source["share_price"] = [96.606690, 88.349833, 76.246850, 84.730442]
    source["block_number"] = [71359229, 71517629, 71589629, 77623230]
    source["total_supply"] = [104.999132, 105.112491, 105.366829, 1147.696450]
    source["total_assets"] = source["share_price"] * source["total_supply"]
    if crypto_bundle:
        source.index.name = "timestamp"
        source = materialise_daily_crypto_prices(source)
    daily = calculate_sparse_daily_returns_for_all_vaults(source) if crypto_bundle else calculate_hourly_returns_for_all_vaults(source)
    metrics = calculate_lifetime_metrics(daily, {spec: metadata}, price_observations=source).iloc[0]
    assert metrics["lifetime_return"] == pytest.approx(-0.12293401212690346)
    assert metrics["first_updated_at"] == times[0]
    assert metrics["first_updated_block"] == 71359229  # noqa: PLR2004 - Verified production block.
    assert metrics["last_updated_at"] == times[-1]
    assert metrics["lifetime_samples"] == len(source)
    assert metrics["one_month_cagr"] is None
    assert metrics["three_months_cagr"] is None
    assert metrics["strategy_tags"] == ["directional_leverage", "perpetual_futures"]
    lifetime = vault_metrics.get_period_metrics(metrics["period_results"], "lifetime")
    assert lifetime.max_drawdown == pytest.approx(-0.2107497938289782)
    assert lifetime.ranking_overall is None


def test_usd_period_fee_path_does_not_charge_performance_fee_on_eth_appreciation() -> None:
    """USD fee composition applies externalised fees to native vault returns only."""
    index = pd.to_datetime(["2026-01-01", "2026-01-05"])
    native_prices = pd.Series([1.0, 1.0], index=index)
    usd_prices = pd.Series([1_000.0, 2_000.0], index=index)
    daily_usd_prices, daily_usd_returns = prepare_daily_share_price_series(usd_prices)
    native_fees = FeeData(
        fee_mode=VaultFeeMode.externalised,
        management=0.0,
        performance=0.2,
        deposit=0.0,
        withdraw=0.0,
    )
    usd_metrics = calculate_period_metrics(
        period="lifetime",
        gross_fee_data=native_fees,
        net_fee_data=native_fees,
        share_price_hourly=usd_prices,
        share_price_daily=daily_usd_prices,
        daily_returns=daily_usd_returns,
        tvl=pd.Series([1_000.0, 2_000.0], index=index),
        now_=index[-1],
        native_fee_share_price=native_prices,
        exchange_rate=pd.Series([1_000.0, 2_000.0], index=index),
    )

    assert usd_metrics.returns_gross == pytest.approx(1.0)
    assert usd_metrics.returns_net == pytest.approx(1.0)
    assert usd_metrics.tvl_end == pytest.approx(2_000.0)


def test_usd_period_metrics_include_underlying_exchange_rate_endpoints() -> None:
    """BTC/ETH USD metrics expose the precise underlying prices they used."""
    index = pd.to_datetime(["2026-01-01", "2026-01-05"])
    native_prices = pd.Series([1.0, 1.0], index=index)
    daily_native_prices, _ = prepare_daily_share_price_series(native_prices)
    rates = pd.Series([1_000.0, 1_250.0, 1_500.0, 1_750.0, 2_000.0], index=pd.date_range("2026-01-01", "2026-01-05", freq="D"))
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0.0, performance=0.0, deposit=0.0, withdraw=0.0)
    metrics = calculate_crypto_usd_period_results(
        context=CryptoUSDConversionContext(
            rates_by_family={"eth": rates},
            errors_by_family={},
            vault_families={"1-0xeth": "eth"},
        ),
        vault_id="1-0xeth",
        native_share_price_observations=native_prices,
        native_daily_share_prices=daily_native_prices,
        native_total_assets=pd.Series([2.0, 2.0], index=index),
        gross_fee_data=fees,
        net_fee_data=fees,
    )

    assert metrics is not None
    lifetime = next(metric for metric in metrics if metric.period == "lifetime")
    assert lifetime.exchange_rate_start == pytest.approx(1_000.0)
    assert lifetime.exchange_rate_end == pytest.approx(2_000.0)
    assert lifetime.k_ratio == pytest.approx(calculate_k_ratio(daily_native_prices * rates))
    assert np.isnan(calculate_k_ratio(daily_native_prices))
    exported = export_lifetime_row(pd.Series({"periodic_metrics_usd": metrics}))
    assert all("k_ratio" in metric for metric in exported["periodic_metrics_usd"])
    assert next(metric for metric in exported["periodic_metrics_usd"] if metric["period"] == "lifetime")["k_ratio"] == lifetime.k_ratio
    json.dumps(exported, allow_nan=False)


def test_usd_period_metrics_restart_lifetime_after_long_rate_gap() -> None:
    """A rate gap longer than the bounded fill excludes older USD history."""
    index = pd.date_range("2026-01-01", "2026-01-12", freq="D")
    rates = pd.Series([1_000.0] * 3 + [float("nan")] * 4 + [2_000.0] * 5, index=index)
    observations = pd.Series([1.0, 1.0, 1.0], index=pd.to_datetime(["2026-01-01", "2026-01-08", "2026-01-12"]))
    daily_native_prices, _ = prepare_daily_share_price_series(observations)
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0.0, performance=0.0, deposit=0.0, withdraw=0.0)

    metrics = calculate_crypto_usd_period_results(
        context=CryptoUSDConversionContext(
            rates_by_family={"eth": rates},
            errors_by_family={},
            vault_families={"1-0xeth": "eth"},
        ),
        vault_id="1-0xeth",
        native_share_price_observations=observations,
        native_daily_share_prices=daily_native_prices,
        native_total_assets=pd.Series([1.0, 1.0, 1.0], index=observations.index),
        gross_fee_data=fees,
        net_fee_data=fees,
    )

    assert metrics is not None
    lifetime = next(metric for metric in metrics if metric.period == "lifetime")
    assert lifetime.samples_start_at == pd.Timestamp("2026-01-08")
    assert lifetime.exchange_rate_start == pytest.approx(2_000.0)


def test_return_resampling_preserves_missing_calendar_days() -> None:
    """General return helpers produce zero returns for unobserved days."""

    index = pd.to_datetime(["2026-01-01 12:00:00", "2026-01-04 12:00:00"])
    prices = pd.Series([100.0, 121.0], index=index)
    sparse_returns = prices.pct_change(fill_method=None).fillna(0.0)

    assert calculate_returns(prices).tolist() == pytest.approx([0.0, 0.0, 0.0, 0.21])
    assert resample_returns(sparse_returns).tolist() == pytest.approx([0.0, 0.0, 0.0, 0.21])


def test_daily_vault_resampling_does_not_forward_fill_flow_totals() -> None:
    """Daily price filling must not duplicate deposits on missing days."""

    vault_id = "1-0x1234"
    rows = pd.DataFrame(
        {
            "chain": [1, 1],
            "address": ["0x1234", "0x1234"],
            "id": [vault_id, vault_id],
            "share_price": [100.0, 110.0],
            "total_assets": [100.0, 110.0],
            "total_supply": [1.0, 1.0],
            "daily_deposit_usd": [10.0, 20.0],
        },
        index=pd.to_datetime(["2026-01-01 12:00:00", "2026-01-03 12:00:00"]),
    )

    daily = calculate_hourly_returns_for_all_vaults(rows)

    assert daily["share_price"].tolist() == [100.0, 100.0, 110.0]
    assert daily["id"].tolist() == [vault_id, vault_id, vault_id]
    assert daily[vault_metrics.VAULT_STATE_OBSERVED_COLUMN].fillna(False).tolist() == [True, False, True]
    assert pd.isna(daily["daily_deposit_usd"].iloc[1])
    assert daily["daily_deposit_usd"].sum() == pytest.approx(30.0)


def test_sparse_daily_return_preparation_matches_resampling() -> None:
    """Preserve calendar gaps, sparse flows and partial accounting states."""
    rows = pd.DataFrame(
        {
            "chain": [1, 1, 1, 2, 2],
            "address": ["0xaaa", "0xaaa", "0xaaa", "0xbbb", "0xbbb"],
            "id": ["1-0xaaa"] * 3 + ["2-0xbbb"] * 2,
            "share_price": [1.0, 1.1, 1.2, 2.0, 2.2],
            "total_assets": [100.0, np.nan, 120.0, 200.0, 220.0],
            "total_supply": [100.0, 100.0, 100.0, 100.0, 100.0],
            "daily_deposit_usd": [10.0, np.nan, 20.0, 5.0, 7.0],
            "daily_withdrawal_count": [0, 1, 2, 0, 1],
        },
        index=pd.to_datetime(["2026-01-01 12:00", "2026-01-03 23:00", "2026-01-05 02:00", "2026-01-02 08:00", "2026-01-04 08:00"]),
    )
    rows.index.name = "timestamp"
    rows = rows.iloc[[2, 0, 4, 1, 3]]

    expected = calculate_hourly_returns_for_all_vaults(rows)
    actual = calculate_sparse_daily_returns_for_all_vaults(rows)

    pd.testing.assert_frame_equal(actual, expected, check_dtype=False)


@pytest.mark.parametrize(
    "timestamps",
    [
        ["2026-01-01 12:00", "2026-01-01 12:00"],
        ["2026-01-01 12:00", "2026-01-02 12:00", "2026-01-02 23:00"],
        ["2026-01-01 12:00", "2026-01-01 18:00", "2026-01-01 23:00"],
    ],
)
def test_sparse_daily_return_preparation_rejects_duplicate_days(timestamps: list[str]) -> None:
    """Reject ambiguous observations in the sparse daily bundle.

    Only the initial observation and its distinct first-day close may share
    a day. Other duplicates would hide prices during daily regularisation.

    :param timestamps:
        Invalid timestamp sequence for one vault's price observations.
    :return:
        ``None`` after checking that regularisation rejects the sequence.
    """
    rows = pd.DataFrame(
        {"chain": [1] * len(timestamps), "address": ["0xaaa"] * len(timestamps), "share_price": [1.0] * len(timestamps)},
        index=pd.to_datetime(timestamps),
    )

    with pytest.raises(ValueError, match="Duplicate sparse daily observations"):
        calculate_sparse_daily_returns_for_all_vaults(rows)


def test_sparse_daily_return_preparation_fills_arrow_nan(tmp_path: Path) -> None:
    """Treat Arrow IEEE NaN as a missing value during forward fill."""
    rows = pd.DataFrame(
        {
            "chain": [1, 1, 1],
            "address": ["0xaaa"] * 3,
            "share_price": [1.0, 1.1, 1.2],
            "total_assets": pd.arrays.ArrowExtensionArray(pa.array([100.0, float("nan"), 120.0], type=pa.float64(), from_pandas=False)),
            "total_supply": [100.0, 100.0, 100.0],
        },
        index=pd.to_datetime(["2026-01-01 12:00", "2026-01-03 12:00", "2026-01-05 12:00"]),
    )

    parquet_path = tmp_path / "sparse-daily.parquet"
    rows.to_parquet(parquet_path)
    restored_rows = pd.read_parquet(parquet_path, dtype_backend="pyarrow")
    restored_rows.index = pd.DatetimeIndex(pd.to_datetime(restored_rows.index))

    actual = calculate_sparse_daily_returns_for_all_vaults(restored_rows)
    expected = calculate_hourly_returns_for_all_vaults(restored_rows)

    assert actual["total_assets"].tolist() == [100.0, 100.0, 100.0, 100.0, 120.0]
    pd.testing.assert_frame_equal(actual, expected, check_dtype=False)


def _estimate_erc4626_flows(prices: pd.DataFrame) -> np.ndarray | None:
    """Run the ERC-4626 flow estimator on a single-vault test frame.

    Converts the frame the same way :func:`calculate_lifetime_metrics` does,
    so the estimator sees the same time-ordered arrays as in production.
    """
    price_frame = vault_metrics._prepare_vault_price_frame(prices)
    vault = vault_metrics._select_vault_arrays(price_frame, np.arange(len(prices)))
    return vault_metrics._estimate_erc4626_daily_flows(
        vault.timestamp_ns,
        vault.columns.get("total_assets"),
        vault.columns.get("total_supply"),
        vault.columns.get("share_price"),
        vault.state_observed,
    )


def test_erc4626_state_deltas_derive_estimated_net_flows() -> None:
    """Separate yield from netted ERC-4626 deposits and redemptions."""
    prices = pd.DataFrame(
        {
            "total_assets": [100.0, 111.1, 107.1],
            "total_supply": [100.0, 110.0, 105.0],
            "share_price": [1.0, 1.01, 1.02],
            vault_metrics.VAULT_STATE_OBSERVED_COLUMN: [True, True, True],
        },
        index=pd.date_range("2026-01-01", periods=3, freq="D"),
    )

    result = _estimate_erc4626_flows(prices)

    # Only a signed net flow is estimated: state snapshots cannot separate
    # gross deposits from redemptions, so no directional values exist.
    assert np.isnan(result[0])
    assert result[1] == pytest.approx(10.1)
    assert result[2] == pytest.approx(-5.1)


def test_erc4626_flow_state_validation_uses_relative_and_absolute_tolerances() -> None:
    """Allow rounding dust without accepting materially inconsistent states."""
    state = pd.DataFrame(
        {
            "total_assets": [100.0, 100.0, 1e-7, 1e-7],
            "total_supply": [100.05, 100.2, 5e-7, 2e-6],
            "share_price": [1.0, 1.0, 1.0, 1.0],
        }
    )

    valid = vault_metrics._get_valid_erc4626_flow_states(
        state["total_assets"].to_numpy(),
        state["total_supply"].to_numpy(),
        state["share_price"].to_numpy(),
    )

    assert valid.tolist() == [True, False, True, False]


def test_erc4626_state_deltas_include_fee_share_mints() -> None:
    """Treat fee-share issuance as flow because state snapshots cannot separate it."""
    prices = pd.DataFrame(
        {
            "total_assets": [100.0, 100.0],
            "total_supply": [100.0, 110.0],
            "share_price": [1.0, 100.0 / 110.0],
            vault_metrics.VAULT_STATE_OBSERVED_COLUMN: [True, True],
        },
        index=pd.date_range("2026-01-01", periods=2, freq="D"),
    )

    result = _estimate_erc4626_flows(prices)

    assert result[1] == pytest.approx(100.0 / 11.0)


def test_erc4626_state_deltas_reject_forward_filled_scanner_gaps() -> None:
    """Do not publish zero flow for a day without a scanner observation."""
    vault_id = "1-0x1234"
    sparse_prices = pd.DataFrame(
        {
            "chain": [1, 1],
            "address": ["0x1234", "0x1234"],
            "id": [vault_id, vault_id],
            "total_assets": [100.0, 122.4],
            "total_supply": [100.0, 120.0],
            "share_price": [1.0, 1.02],
        },
        index=pd.to_datetime(["2026-01-01 12:00:00", "2026-01-03 12:00:00"]),
    )
    daily_prices = calculate_hourly_returns_for_all_vaults(sparse_prices)

    result = _estimate_erc4626_flows(daily_prices)

    assert np.isnan(result).all()


def test_erc4626_state_deltas_reject_partial_scanner_states() -> None:
    """Do not estimate flow across a day with an incomplete accounting read."""
    vault_id = "1-0x1234"
    prices = pd.DataFrame(
        {
            "chain": [1, 1, 1],
            "address": ["0x1234", "0x1234", "0x1234"],
            "id": [vault_id, vault_id, vault_id],
            "total_assets": [100.0, np.nan, 122.4],
            "total_supply": [100.0, 110.0, 120.0],
            "share_price": [1.0, 1.01, 1.02],
        },
        index=pd.date_range("2026-01-01", periods=3, freq="D"),
    )
    daily_prices = calculate_hourly_returns_for_all_vaults(prices)

    result = _estimate_erc4626_flows(daily_prices)

    assert daily_prices[vault_metrics.VAULT_STATE_OBSERVED_COLUMN].tolist() == [True, False, True]
    assert np.isnan(result).all()


def test_erc4626_state_deltas_reject_inconsistent_accounting_states(caplog: pytest.LogCaptureFixture) -> None:
    """Do not treat a broken assets/supply/share-price identity as investor flow."""
    prices = pd.DataFrame(
        {
            "total_assets": [100.0, 120.0],
            "total_supply": [100.0, 100.0],
            "share_price": [1.0, 1.01],
            vault_metrics.VAULT_STATE_OBSERVED_COLUMN: [True, True],
        },
        index=pd.date_range("2026-01-01", periods=2, freq="D"),
    )

    with caplog.at_level(logging.DEBUG, logger=vault_metrics.__name__):
        result = _estimate_erc4626_flows(prices)

    assert np.isnan(result).all()
    assert caplog.record_tuples == [
        (
            vault_metrics.__name__,
            logging.DEBUG,
            "ERC-4626 flow estimate rejected 1/1 observed intervals for <unknown> because vault accounting states were invalid or inconsistent",
        ),
    ]


def test_get_trading_strategy_links_use_canonical_vault_routes():
    """Generated Trading Strategy links use canonical flat vault routes."""
    vault_link = vault_metrics._get_trading_strategy_vault_link(
        vault_slug="texashedge",
    )

    assert vault_link == "https://tradingstrategy.ai/vaults/texashedge"
    assert vault_metrics._get_trading_strategy_chain_link("Ethereum") == "https://tradingstrategy.ai/vaults/chains/ethereum"
    assert vault_metrics._get_trading_strategy_chain_link("Hypercore") == "https://tradingstrategy.ai/vaults/chains/hyperliquid"


def test_calculate_vault_rankings_includes_per_curator_ranks_at_one_hundred_dollars() -> None:
    """Rank eligible vaults within each curator while excluding smaller and unknown groups.

    Curator cohorts deliberately use the lower $100 TVL eligibility threshold,
    independently of the $10,000 threshold for chain and protocol cohorts.
    """
    results_df = pd.DataFrame(
        {
            "chain": ["Ethereum"] * 5,
            "protocol_slug": ["morpho"] * 5,
            "curator_slug": ["alpha", "alpha", "beta", "alpha", None],
            "risk": [VaultTechnicalRisk.negligible] * 5,
            "period_results": [
                [PeriodMetrics(period="1W", cagr_net=0.10, tvl_end=100)],
                [PeriodMetrics(period="1W", cagr_net=0.20, tvl_end=100)],
                [PeriodMetrics(period="1W", cagr_net=0.30, tvl_end=100)],
                [PeriodMetrics(period="1W", cagr_net=0.40, tvl_end=99)],
                [PeriodMetrics(period="1W", cagr_net=0.50, tvl_end=100)],
            ],
        },
        index=["alpha-lower", "alpha-higher", "beta", "alpha-too-small", "unknown"],
    )

    vault_metrics.calculate_vault_rankings(results_df)

    expected_lower_rank = 2
    expected_best_rank = 1
    assert results_df.loc["alpha-lower", "period_results"][0].ranking_curator == expected_lower_rank
    assert results_df.loc["alpha-higher", "period_results"][0].ranking_curator == expected_best_rank
    assert results_df.loc["beta", "period_results"][0].ranking_curator == expected_best_rank
    assert results_df.loc["alpha-too-small", "period_results"][0].ranking_curator is None
    assert results_df.loc["unknown", "period_results"][0].ranking_curator is None


def test_calculate_vault_rankings_excludes_disabled_gmx_products() -> None:
    """Keep disabled GMX history queryable without ranking it as investable."""

    active = PeriodMetrics(period="1W", cagr_net=0.10, tvl_end=100_000)
    disabled = PeriodMetrics(period="1W", cagr_net=0.20, tvl_end=100_000)
    results_df = pd.DataFrame(
        {
            "chain": ["Arbitrum", "Arbitrum"],
            "protocol": ["GMX", "GMX"],
            "protocol_slug": ["gmx", "gmx"],
            "curator_slug": ["gmx", "gmx"],
            "risk": [VaultTechnicalRisk.low, VaultTechnicalRisk.low],
            "deposit_closed_reason": [None, "GMX product disabled"],
            "period_results": [[active], [disabled]],
        },
    )

    vault_metrics.calculate_vault_rankings(results_df)

    assert active.ranking_overall == 1
    assert active.ranking_chain == 1
    assert active.ranking_protocol == 1
    assert active.ranking_curator == 1
    assert disabled.ranking_overall is None
    assert disabled.ranking_chain is None
    assert disabled.ranking_protocol is None
    assert disabled.ranking_curator is None


def test_calculate_vault_rankings_hyperliquid_lower_chain_protocol_threshold() -> None:
    """Rank Hyperliquid native vaults from $5,000 TVL in chain and protocol cohorts.

    Hyperliquid native vaults are typically small, so their chain and protocol
    rankings use a $5,000 threshold instead of the default $10,000. Other
    protocols and the $50,000 overall threshold must stay unchanged.

    1. Build a $6,800 Hyperliquid vault, a $4,999 Hyperliquid vault and a $6,800 Morpho vault
    2. Calculate rankings
    3. Check only the $6,800 Hyperliquid vault gets chain and protocol rankings, and no vault gets an overall ranking
    """
    # 1. Build a $6,800 Hyperliquid vault, a $4,999 Hyperliquid vault and a $6,800 Morpho vault
    hyperliquid = PeriodMetrics(period="1W", cagr_net=0.10, tvl_end=6_800)
    hyperliquid_too_small = PeriodMetrics(period="1W", cagr_net=0.20, tvl_end=4_999)
    morpho = PeriodMetrics(period="1W", cagr_net=0.10, tvl_end=6_800)
    results_df = pd.DataFrame(
        {
            "chain": ["Hypercore", "Hypercore", "Ethereum"],
            "protocol_slug": ["hyperliquid", "hyperliquid", "morpho"],
            "curator_slug": [None, None, None],
            "risk": [VaultTechnicalRisk.negligible] * 3,
            "period_results": [[hyperliquid], [hyperliquid_too_small], [morpho]],
        },
    )

    # 2. Calculate rankings
    vault_metrics.calculate_vault_rankings(results_df)

    # 3. Check only the $6,800 Hyperliquid vault gets chain and protocol rankings, and no vault gets an overall ranking
    assert hyperliquid.ranking_chain == 1
    assert hyperliquid.ranking_protocol == 1
    assert hyperliquid.ranking_overall is None
    assert hyperliquid_too_small.ranking_chain is None
    assert hyperliquid_too_small.ranking_protocol is None
    assert morpho.ranking_chain is None
    assert morpho.ranking_protocol is None
    assert morpho.ranking_overall is None


def test_calculate_net_profit_accepts_one_hundred_percent_performance_fee() -> None:
    """Euler vaults may charge the valid 100% performance-fee boundary."""
    start = pd.Timestamp("2026-01-01").to_pydatetime()
    end = pd.Timestamp("2026-01-02").to_pydatetime()

    net_profit = vault_metrics.calculate_net_profit(
        start=start,
        end=end,
        share_price_start=100.0,
        share_price_end=110.0,
        management_fee_annual=0.0,
        performance_fee=1.0,
        deposit_fee=0.0,
        withdrawal_fee=0.0,
    )

    assert net_profit == 0.0


def test_calculate_lifetime_metrics_skips_invalid_vault_record(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One persisted malformed fee record does not abort the full export."""
    valid_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    invalid_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    valid_spec = VaultSpec.parse_string(valid_id)
    invalid_spec = VaultSpec.parse_string(invalid_id)
    invalid_row = dict(vault_db.rows[invalid_spec])
    source_fees = invalid_row["_fees"]
    invalid_fees = FeeData(
        fee_mode=source_fees.fee_mode,
        management=source_fees.management,
        performance=source_fees.performance,
        deposit=source_fees.deposit,
        withdraw=source_fees.withdraw,
    )
    invalid_fees.performance = 1.01  # Simulate an old pickle that bypassed FeeData validation.
    invalid_row["_fees"] = invalid_fees

    metrics = calculate_lifetime_metrics(
        price_df.loc[price_df["id"].isin((valid_id, invalid_id))],
        {
            valid_spec: dict(vault_db.rows[valid_spec]),
            invalid_spec: invalid_row,
        },
    )

    assert metrics["id"].tolist() == [valid_id]
    assert f"Skipping invalid vault metrics record for {invalid_id}" in caplog.text


def test_calculate_lifetime_metrics_filters_pyarrow_nan_share_price(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """An IEEE NaN scanner result does not discard an otherwise valid vault.

    PyArrow stores an IEEE NaN as a double value instead of a nullable Arrow
    cell. The metric preparation must therefore explicitly use finite-value
    validation rather than relying on ``dropna()``.
    """
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_spec = VaultSpec.parse_string(vault_id)
    prices = price_df.loc[price_df["id"] == vault_id].copy()
    share_prices = prices["share_price"].astype("float64").to_numpy(copy=True)
    share_prices[-1] = float("nan")
    prices["share_price"] = pd.Series(pd.arrays.ArrowExtensionArray(pa.array(share_prices, type=pa.float64())), index=prices.index)
    assert prices["share_price"].isna().sum() == 0

    metrics = calculate_lifetime_metrics(prices, {vault_spec: dict(vault_db.rows[vault_spec])})

    assert metrics["id"].tolist() == [vault_id]
    lifetime = vault_metrics.get_period_metrics(metrics.iloc[0]["period_results"], "lifetime")
    assert lifetime is not None
    assert lifetime.error_reason is None
    assert lifetime.raw_samples == len(prices) - 1
    assert metrics.iloc[0]["last_share_price"] == pytest.approx(share_prices[-2])
    assert metrics.iloc[0]["last_updated_block"] == prices.iloc[-2]["block_number"]


def test_calculate_crypto_usd_period_results_filters_pyarrow_nan_share_price() -> None:
    """USD conversion uses valid endpoint prices after a PyArrow NaN read failure."""
    vault_id = "1-0x0000000000000000000000000000000000000001"
    dates = pd.date_range("2026-01-01", periods=5, freq="D")
    native_prices = pd.Series(
        pd.arrays.ArrowExtensionArray(pa.array([1.0, float("nan"), 1.02, 1.03, 1.04], type=pa.float64())),
        index=dates,
    )
    assert native_prices.isna().sum() == 0
    native_daily, _daily_returns = prepare_daily_share_price_series(native_prices)
    context = CryptoUSDConversionContext(
        rates_by_family=MappingProxyType({"eth": pd.Series(2_000.0, index=dates)}),
        errors_by_family=MappingProxyType({}),
        vault_families=MappingProxyType({vault_id: "eth"}),
    )
    fees = FeeData(
        fee_mode=VaultFeeMode.externalised,
        management=0.0,
        performance=0.0,
        deposit=0.0,
        withdraw=0.0,
    )

    metrics = calculate_crypto_usd_period_results(
        context=context,
        vault_id=vault_id,
        native_share_price_observations=native_prices,
        native_daily_share_prices=native_daily,
        native_total_assets=pd.Series(10.0, index=dates),
        gross_fee_data=fees,
        net_fee_data=fees,
    )

    assert metrics is not None
    lifetime = vault_metrics.get_period_metrics(metrics, "lifetime")
    assert lifetime is not None
    assert lifetime.error_reason is None
    assert lifetime.raw_samples == len(native_prices) - 1
    assert lifetime.share_price_end == pytest.approx(2_080.0)


def test_export_lifetime_row_converts_non_finite_numpy_scalars_to_null() -> None:
    """Strict JSON export cannot be blocked by NumPy share-price sentinels."""
    exported = export_lifetime_row(pd.Series({"last_share_price": np.float64("nan"), "current_nav": np.float64("inf")}))

    assert exported["last_share_price"] is None
    assert exported["current_nav"] is None


def test_export_lifetime_row_sorts_flags() -> None:
    """Unordered scanner flags produce a stable JSON list."""
    exported = export_lifetime_row(pd.Series({"flags": {VaultFlag.redeem, VaultFlag.deposit, VaultFlag.paused}}))

    assert exported["flags"] == ["deposit", "paused", "redeem"]


def test_cross_check_data_preserves_distinct_identity_errors() -> None:
    """Repeated, mismatched-ID and missing-value rows keep the old contract.

    :return: ``None`` after checking one message per missing chain/address pair.
    """
    vault_db = VaultDatabase(rows={VaultSpec(chain_id=1, vault_address="0xaaa"): {}})
    prices = pd.DataFrame(
        {
            "chain": [1, 1, 1, 2, 2, pd.NA, 1, float("nan")],
            "address": ["0xaaa", "0xaaa", "0xaaa", "0xbbb", "0xbbb", "0xccc", pd.NA, "0xddd"],
            "id": ["wrong", "1-0xaaa", "1-0xaaa", "2-0xbbb", "2-0xbbb", "missing", "missing", "missing"],
        }
    )
    messages: list[str] = []

    # The old full-row expression defines the behaviour for each supported
    # pandas version, including how its string conversion handles nulls.
    legacy_ids = set(prices["chain"].astype(str) + "-" + prices["address"].astype(str))
    expected = {f"Price data has entry {entry} that is not in vault database" for entry in legacy_ids if entry != "1-0xaaa"}

    assert cross_check_data(vault_db, prices, printer=messages.append) == len(expected)
    assert set(messages) == expected
    assert "Price data has entry 2-0xbbb that is not in vault database" in messages


def test_calculate_lifetime_metrics_prepares_daily_series_once_per_vault(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All period metrics reuse one daily price and return pair per vault."""

    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec = VaultSpec.parse_string(vault_id)
    calls = 0
    original = vault_metrics._prepare_daily_share_price_arrays

    def count_preparations(observation_ns: np.ndarray, observation_prices: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        nonlocal calls
        calls += 1
        return original(observation_ns, observation_prices)

    monkeypatch.setattr(vault_metrics, "_prepare_daily_share_price_arrays", count_preparations)
    calculate_lifetime_metrics(price_df.loc[price_df["id"] == vault_id], {spec: dict(vault_db.rows[spec])})

    assert calls == 1


def test_net_return_calculations_accept_decimal_fees() -> None:
    """Cached Decimal fee metadata is compatible with float price returns."""
    start = pd.Timestamp("2026-01-01").to_pydatetime()
    end = pd.Timestamp("2026-01-02").to_pydatetime()
    expected_return = (1 - 0.01) * (1 + 0.1) * (1 - 0.02) - 1

    net_profit = vault_metrics.calculate_net_profit(
        start=start,
        end=end,
        share_price_start=100.0,
        share_price_end=110.0,
        management_fee_annual=Decimal("0"),
        performance_fee=Decimal("0"),
        deposit_fee=Decimal("0.01"),
        withdrawal_fee=Decimal("0.02"),
    )
    assert net_profit == pytest.approx(expected_return)

    net_returns = vault_metrics.calculate_net_returns_from_price(
        name="Decimal fee vault",
        share_price=pd.Series(
            [100.0, 110.0],
            index=pd.date_range("2026-01-01", periods=2, freq="D"),
        ),
        management_fee_annual=Decimal("0"),
        performance_fee=Decimal("0"),
        deposit_fee=Decimal("0.01"),
        withdrawal_fee=Decimal("0.02"),
    )
    assert net_returns.iloc[-1] == pytest.approx(expected_return)


def test_calculate_lifetime_metrics_normalises_pickled_decimal_fees(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Old pickled FeeData with Decimal values exports as floating-point fees."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[vault_spec])
    legacy_fees = FeeData(
        fee_mode=VaultFeeMode.externalised,
        management=0.0,
        performance=0.0,
        deposit=0.0,
        withdraw=0.0,
    )
    legacy_fees.management = Decimal("0")
    legacy_fees.performance = Decimal("0.15")
    legacy_fees.deposit = Decimal("0.01")
    legacy_fees.withdraw = Decimal("0.02")
    vault_row["_fees"] = legacy_fees

    metrics = calculate_lifetime_metrics(
        price_df.loc[price_df["id"] == vault_id],
        {vault_spec: vault_row},
    )

    result = metrics.iloc[0]
    assert result["mgmt_fee"] == 0.0
    assert result["perf_fee"] == 0.15
    assert result["deposit_fee"] == 0.01
    assert result["withdraw_fee"] == 0.02


def test_calculate_lifetime_metrics_normalises_legacy_decimal_fee_columns(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Old metadata columns with Decimal fees can rebuild FeeData safely."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[vault_spec])
    vault_row["_fees"] = None
    vault_row["Mgmt fee"] = Decimal("0")
    vault_row["Perf fee"] = Decimal("0.15")
    vault_row["Deposit fee"] = Decimal("0.01")
    vault_row["Withdrawal fee"] = Decimal("0.02")

    metrics = calculate_lifetime_metrics(
        price_df.loc[price_df["id"] == vault_id],
        {vault_spec: vault_row},
    )

    result = metrics.iloc[0]
    assert result["mgmt_fee"] == 0.0
    assert result["perf_fee"] == 0.15
    assert result["deposit_fee"] == 0.01
    assert result["withdraw_fee"] == 0.02


@pytest.mark.parametrize(("protocol", "structured_fees"), [("Lagoon Finance", True), ("Lagoon", False)])
def test_lagoon_vault_json_preserves_settled_fee_adjusted_returns(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
    protocol: str,
    structured_fees: bool,
) -> None:
    """Apply entry and exit fees to Lagoon's settled share price.

    Old structured records used an externalised mode, and earlier snapshots
    stored only scalar fee rates. Both paths must preserve share-price returns
    after already minted management and performance fees.

    :param vault_db: Catalogue supplying a representative priced vault row.
    :param price_df: Historical share price and asset observations.
    :param protocol: Lagoon scanner name used by this snapshot.
    :param structured_fees: Whether the snapshot contains a FeeData record.
    """
    spec = VaultSpec.parse_string("43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883")
    row = dict(vault_db.rows[spec])
    row.update(
        Protocol=protocol,
        _detection_data=replace(row["_detection_data"], features={ERC4626Feature.lagoon_like}),
        _fees=FeeData(fee_mode=VaultFeeMode.externalised, management=0.01, performance=0.20, deposit=0.01, withdraw=0.02) if structured_fees else None,
        _high_water_mark=HighWaterMark.vault_shared,
    )
    row.update({"Mgmt fee": 0.01, "Perf fee": 0.20, "Deposit fee": 0.01, "Withdraw fee": 0.02})
    prices = price_df.loc[price_df["id"] == spec.as_string_id()]
    exported = export_lifetime_row(calculate_lifetime_metrics(prices, {spec: row}).iloc[0])

    assert exported["fee_mode"] == "internalised_minting"
    assert exported["fee_internalised"] is True
    assert exported["high_water_mark"] == "vault_shared"
    assert exported["gross_fees"]["management"] == 0.01
    assert exported["gross_fees"]["performance"] == 0.20
    assert exported["net_fees"] == {"fee_mode": "internalised_minting", "management": 0.0, "performance": 0.0, "deposit": 0.01, "withdraw": 0.02, "protocol": 0.0}
    assert exported["lifetime_return"] > 0
    assert exported["lifetime_return_net"] == pytest.approx((1 + exported["lifetime_return"]) * 0.99 * 0.98 - 1)


@pytest.fixture
def pear_vault(vault_db: VaultDatabase) -> tuple[VaultSpec, dict]:
    """Build a Pear catalogue entry with a cached fee schedule predating fee modes."""
    source = VaultSpec.parse_string("43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883")
    spec = VaultSpec.parse_string("999-0x65c9f4665c7d9ce96f53aafc67796dcad46f4096")
    row = dict(vault_db.rows[source])
    row.update(
        Address=spec.vault_address,
        Protocol="Pear",
        Denomination="USDC",
        _denomination_token={"address": USDC_NATIVE_TOKEN[999], "decimals": 6},
        _risk=None,
        _notes=None,
        _detection_data=replace(row["_detection_data"], chain=spec.chain_id, address=spec.vault_address, features={ERC4626Feature.pear_like}),
        _fees=FeeData(fee_mode=None, management=0, performance=0.10, deposit=0, withdraw=0.005),
        _high_water_mark=HighWaterMark.investor_level,
        _deposit_permission="unsupported_protocol",
        _deposit_manager={
            "can_deposit": False,
            "can_redeem": False,
            "deposit_unsupported_reason": "pear_unverified_contract_source",
            "redemption_unsupported_reason": "pear_unverified_contract_source",
        },
        _pear={"hypercore_address": "0x2e9d9f8bc560c3eafa336d774c14c196a6af6500", "minimum_withdrawal_fee": Decimal("0.001")},
    )
    return spec, row


def test_pear_period_returns_and_fee_export(pear_vault: tuple[VaultSpec, dict], price_df: pd.DataFrame) -> None:
    """Compare gross prices and redemption values of the same shares across every period."""
    spec, row = pear_vault
    end = pd.Timestamp("2026-11-30")
    days = [400, 365, 180, 90, 30, 7, 0]
    prices = pd.concat([price_df.iloc[:1]] * len(days)).assign(id=spec.as_string_id(), chain=spec.chain_id, address=spec.vault_address)
    prices.index = end - pd.to_timedelta(days, unit="D")
    prices["share_price"] = [1.25, 1.0, 1.25, 1.5, 1.375, 1.46, 1.46]
    exported = export_lifetime_row(calculate_lifetime_metrics(prices, {spec: row}).iloc[0])

    assert exported["other_data"]["pear"] == {
        "hypercore_address": "0x2e9d9f8bc560c3eafa336d774c14c196a6af6500",
        "minimum_withdrawal_fee": 0.001,
        "example_deposit": 10_000,
    }
    assert exported["fee_mode"] == "externalised"
    assert exported["fee_internalised"] is False
    assert exported["high_water_mark"] == "investor_level"
    assert exported["withdraw_fee"] == pytest.approx(0.005)
    assert exported["gross_fees"]["performance"] == pytest.approx(0.10)
    assert exported["gross_fees"]["fee_mode"] == "externalised"
    assert exported["net_fees"] == {"fee_mode": "externalised", "management": 0.0, "performance": None, "deposit": 0.0, "withdraw": None, "protocol": None}
    assert exported["risk"] == "Dangerous"
    assert "https://github.com/orgs/pear-protocol/repositories" in exported["notes"]
    assert exported["deposit_permission"] == "unsupported_protocol"
    assert exported["deposit_manager"]["can_deposit"] is False
    assert exported["deposit_manager"]["deposit_unsupported_reason"] == "pear_unverified_contract_source"
    # The deposit buys 8,000 shares. At 1.46 the payout is 11,680 less
    # 168 performance fee and 58.40 withdrawal fee. A flat week costs nothing extra.
    periods = {period["period"]: period for period in exported["period_results"]}
    openings = {
        "lifetime": (400, 1.25, 10_000),
        "1Y": (365, 1.0, 7_960),
        "6M": (180, 1.25, 9_950),
        "3M": (90, 1.5, 11_740),
        "1M": (30, 1.375, 10_845),
        "1W": (7, 1.46, 11_453.60),
    }
    for label, (duration, start_price, opening_value) in openings.items():
        period = periods[label]
        gross = 1.46 / start_price - 1
        net = 11_453.60 / opening_value - 1
        assert period["returns_gross"] == pytest.approx(gross)
        assert period["returns_net"] == pytest.approx(net)
        assert period["cagr_gross"] == pytest.approx((1 + gross) ** (365.25 / duration) - 1)
        assert period["cagr_net"] == pytest.approx((1 + net) ** (365.25 / duration) - 1)

    assert exported["lifetime_return_net"] == pytest.approx(0.14536)
    assert exported["cagr_net"] == pytest.approx(periods["lifetime"]["cagr_net"])
    assert exported["three_months_sharpe"] is not None
    assert exported["three_months_sharpe_net"] is None
    for prefix, label in (("one_month", "1M"), ("three_months", "3M")):
        assert exported[f"{prefix}_returns_net"] == pytest.approx(periods[label]["returns_net"])
        assert exported[f"{prefix}_cagr_net"] == pytest.approx(periods[label]["cagr_net"])


@pytest.mark.parametrize(
    ("minimum_fee", "end_price", "denomination", "expected_return"),
    [
        (Decimal("80"), 1.168, "USDC", 0.1432),
        (Decimal("0.001"), 0.9, "USDC", -0.1045),
        (None, 1.168, "USDC", None),
        ("-", 1.168, "USDC", None),
        (False, 1.168, "USDC", None),
        (Decimal("NaN"), 1.168, "USDC", None),
        (Decimal("Infinity"), 1.168, "USDC", None),
        (Decimal("-1"), 1.168, "USDC", None),
        (Decimal("0.001"), 1.168, "HYPE", None),
    ],
)
def test_pear_short_history(
    pear_vault: tuple[VaultSpec, dict],
    price_df: pd.DataFrame,
    minimum_fee: Decimal | str | bool | None,
    end_price: float,
    denomination: str,
    expected_return: Percent | None,
) -> None:
    """Use the initial deposit for truncated windows and withhold premature annualisation."""
    spec, row = pear_vault
    row["_pear"]["minimum_withdrawal_fee"] = minimum_fee
    row["Denomination"] = denomination
    row.pop("_denomination_token")
    prices = pd.concat([price_df.iloc[:1]] * 2).assign(id=spec.as_string_id(), chain=spec.chain_id, address=spec.vault_address)
    prices.index = pd.to_datetime(["2026-11-01", "2026-11-06"])
    prices["share_price"] = [1.0, end_price]
    exported = export_lifetime_row(calculate_lifetime_metrics(prices, {spec: row}).iloc[0])
    assert exported["gross_fees"]["fee_mode"] == "externalised"
    assert exported["net_fees"]["fee_mode"] == ("externalised" if expected_return is not None else None)
    for period in exported["period_results"]:
        assert period["returns_gross"] == pytest.approx(end_price - 1)
        if expected_return is None:
            assert period["returns_net"] is None
        else:
            assert period["returns_net"] == pytest.approx(expected_return)
        assert period["cagr_net"] is None


@pytest.mark.parametrize(
    ("withdrawal_rate", "management_rate", "expected_lifetime"),
    [(0.005, 0, 0.14536), (None, 0, None), (0.005, 0.01, None)],
)
def test_pear_legacy_fees_and_zero_opening_value(
    pear_vault: tuple[VaultSpec, dict],
    price_df: pd.DataFrame,
    withdrawal_rate: Percent | None,
    management_rate: Percent,
    expected_lifetime: Percent | None,
) -> None:
    """Read legacy rates and guard a window where the minimum consumes the opening payout."""
    spec, row = pear_vault
    for key in ("_fees", "Withdrawal fee", "Withdraw fee"):
        row.pop(key, None)
    row.update({"Mgmt fee": management_rate, "Perf fee": 0.1, "Deposit fee": 0})
    if withdrawal_rate is not None:
        row["Withdraw fee"] = withdrawal_rate
    row["_pear"]["minimum_withdrawal_fee"] = Decimal("50")
    prices = pd.concat([price_df.iloc[:1]] * 3).assign(id=spec.as_string_id(), chain=spec.chain_id, address=spec.vault_address)
    prices.index = pd.to_datetime(["2026-01-01", "2026-03-01", "2026-03-31"])
    prices["share_price"] = [1.0, 0.005, 1.168]
    exported = export_lifetime_row(calculate_lifetime_metrics(prices, {spec: row}).iloc[0])

    assert exported["one_month_returns"] == pytest.approx(232.6)
    assert exported["one_month_cagr"] is not None
    assert exported["one_month_returns_net"] is None
    assert exported["one_month_cagr_net"] is None
    assert exported["gross_fees"]["fee_mode"] == "externalised"
    assert exported["net_fees"]["fee_mode"] is None
    if expected_lifetime is None:
        assert exported["lifetime_return_net"] is None
    else:
        assert exported["lifetime_return_net"] == pytest.approx(expected_lifetime)


def test_apply_morpho_not_in_api_check_blacklists_vault():
    """Morpho API missing flag blacklists the vault in metrics."""
    risk, notes, flags = apply_morpho_not_in_api_check(
        risk=VaultTechnicalRisk.negligible,
        notes=None,
        flags={VaultFlag.not_in_morpho_api},
    )

    assert risk == VaultTechnicalRisk.blacklisted
    assert notes == NOT_IN_MORPHO_API
    assert flags == {VaultFlag.not_in_morpho_api}


def test_apply_morpho_not_in_api_check_preserves_existing_note():
    """Morpho API missing flag does not replace higher-priority notes."""
    risk, notes, flags = apply_morpho_not_in_api_check(
        risk=VaultTechnicalRisk.negligible,
        notes="Existing manual note",
        flags={VaultFlag.not_in_morpho_api},
    )

    assert risk == VaultTechnicalRisk.blacklisted
    assert notes == "Existing manual note"
    assert flags == {VaultFlag.not_in_morpho_api}


def test_make_vault_display_flags_builds_generic_warning_contract() -> None:
    """Generic vault display flags use a compact JSON-safe warning contract.

    1. Build display flags from red and yellow warning type strings.
    2. Assert the output preserves severity, type and source in order.
    3. Assert empty inputs produce an empty list for clean vaults.
    """

    # 1. Build display flags from red and yellow warning type strings.
    display_flags = make_vault_display_flags(
        red_flags=["bad_debt_unrealized", "short_timelock"],
        yellow_flags=["not_whitelisted"],
        source="morpho",
    )

    # 2. The output preserves severity, type and source in order.
    assert display_flags == [
        {"severity": "red", "type": "bad_debt_unrealized", "source": "morpho"},
        {"severity": "red", "type": "short_timelock", "source": "morpho"},
        {"severity": "yellow", "type": "not_whitelisted", "source": "morpho"},
    ]

    # 3. Clean vaults do not emit display flags.
    assert make_vault_display_flags(red_flags=[], yellow_flags=[], source="morpho") == []


def test_get_latest_vault_poll_frequency_returns_newest_non_empty_value() -> None:
    """Latest vault scan cycle is read from the newest populated price row."""
    prices_df = pd.DataFrame(
        {
            "vault_poll_frequency": ["", None, pd.NA, "small_tvl", "peaked"],
        }
    )

    assert vault_metrics.get_latest_vault_poll_frequency(prices_df) == "peaked"
    assert vault_metrics.get_latest_vault_poll_frequency(pd.DataFrame({"share_price": [1.0]})) is None


def test_extend_notes_with_vault_scan_cycle_appends_lower_cycle_note() -> None:
    """Lower scan cycles add context without replacing existing notes."""
    notes = vault_metrics.extend_notes_with_vault_scan_cycle("Manual note", "peaked")

    assert notes.startswith("Manual note; ")
    assert "Manual note" in notes
    assert "The vault data might be updated infrequently because" in notes
    assert "historical peak" in notes

    small_tvl_notes = vault_metrics.extend_notes_with_vault_scan_cycle(None, "small_tvl")
    assert "The vault data might be updated infrequently because" in small_tvl_notes
    assert "active-vault threshold" in small_tvl_notes

    assert vault_metrics.extend_notes_with_vault_scan_cycle("Manual note", "large_tvl") == "Manual note"
    assert vault_metrics.extend_notes_with_vault_scan_cycle(None, None) is None


@pytest.fixture
def vault_db() -> VaultDatabase:
    """Load sample vault database for testing.

    To generate:

    .. code-block:: shell

        zstd -22 --ultra -f -o tests/research/vault-metadata-db.pickle.zstd ~/.tradingstrategy/vaults/vault-metadata-db.pickle

    """
    path = Path(os.path.dirname(__file__)) / "vault-metadata-db.pickle.zstd"
    with zstd.open(path, "rb") as f:
        return pickle.load(f)


@pytest.fixture(scope="module")
def price_df() -> pd.DataFrame:
    """Load price data for testing.

    - Use a small sample of Hemi chain data taken with extract-single-chain.py
    """

    path = Path(os.path.dirname(__file__)) / "chain-hemi-prices-1h.parquet"
    return pd.read_parquet(path)


def test_calculate_lifetime_metrics(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Check lifetime metrics against the pinned Hemi price snapshot.

    The snapshot exercises fractional-day annualisation, insufficient fixed
    lookbacks and the initial observation's contribution to risk metrics.

    :param vault_db:
        Metadata fixture containing the Hemi vaults in the price snapshot.
    :param price_df:
        Timestamp-indexed Hemi observations with prices and accounting state.
    :return:
        ``None`` after checking the exported metrics and rankings.
    """

    hemi_vaults = [row for row in vault_db.values() if row["_detection_data"].chain == 43111]
    assert len(hemi_vaults) > 0, "No Hemi vaults found in test data"

    ids = price_df["id"].unique()
    assert set(ids) == {"43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883", "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f", "43111-0x1324285bb2ddadfc9bebc2f8fc5049d7985312c0"}

    metrics = calculate_lifetime_metrics(
        price_df,
        vault_db,
    )

    # We should get data for 4 vaults
    assert len(metrics) == 3

    sample_row = metrics.set_index("id").loc["43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"]
    assert sample_row["chain"] == "Hemi"
    assert sample_row["years"] == pytest.approx(0.1137348847821127)
    assert sample_row["name"] == "Clearstar USDC.e"

    assert sample_row["last_updated_at"] == pd.Timestamp("2025-10-24 06:34:11")
    assert sample_row["last_updated_block"] == 2_951_745

    assert sample_row["perf_fee"] == 0.15
    assert sample_row["mgmt_fee"] == 0
    assert sample_row["deposit_fee"] == 0
    assert sample_row["withdraw_fee"] == 0
    # assert sample_row["risk"] == VaultTechnicalRisk.negligible
    assert sample_row["current_nav"] == pytest.approx(2345373.103418)
    assert sample_row["fee_label"] == "0% / 15% (int.)"

    # Token decimals must be carried into the export from the on-chain
    # metadata. Regression: previously dropped entirely, which made downstream
    # consumers default a missing value to 18 and break raw-amount math (a
    # 6-decimal USDC burn scaled by 10**18 reverts on-chain). The denomination
    # token (USDC.e) is 6 decimals, distinct from the share token (CSUSDCE) at 18.
    assert sample_row["denomination_decimals"] == 6
    assert sample_row["share_token_decimals"] == 18

    assert sample_row["lifetime_return"] == pytest.approx(0.002758)
    assert sample_row["cagr"] == pytest.approx(0.024511586033353794)
    assert sample_row["cagr_net"] == pytest.approx(0.024511586033353794)

    # The 41-day history supports absolute returns and risk metrics, but
    # cannot establish a three-month annualised return.
    assert pd.isna(sample_row["three_months_cagr"])
    assert sample_row["three_months_cagr_net"] is None
    # Sparse change-only observations are expanded to consecutive calendar
    # days before annualising the risk metrics.
    assert sample_row["three_months_sharpe"] == pytest.approx(16.22943922726163)
    assert sample_row["three_months_sharpe_net"] == pytest.approx(16.22943922726163)

    assert sample_row["one_month_returns"] == pytest.approx(0.0018523254977500514)
    assert sample_row["one_month_returns_net"] == pytest.approx(0.0018523254977500514)
    assert sample_row["one_month_cagr"] == pytest.approx(0.02210391100632525)
    assert sample_row["one_month_cagr_net"] == pytest.approx(0.02210391100632525)

    assert sample_row["features"] == ["morpho_like"]
    assert sample_row["protocol_slug"] == "morpho"
    assert sample_row["vault_slug"] == "clearstar-usdc-e"

    # Link feature was not in the sample data when generated
    assert sample_row["link"] is None

    # Verify period_results contains structured period metrics
    period_results = sample_row["period_results"]
    assert isinstance(period_results, list)
    assert len(period_results) == 6  # 1W, 1M, 3M, 6M, 1Y, lifetime
    assert sample_row["netflow"] is None
    assert all(period.flow_value is None for period in period_results)
    assert all(period.deposit_value is None for period in period_results)
    assert all(period.redeem_value is None for period in period_results)
    assert all(period.deposit_count is None for period in period_results)
    assert all(period.redemption_count is None for period in period_results)

    # Check one period (1M) from period_results
    one_month_result = next(p for p in period_results if p.period == "1M")
    assert isinstance(one_month_result, PeriodMetrics)
    assert one_month_result.period == "1M"
    # The 1M period should have data (matching legacy one_month_returns)
    assert one_month_result.raw_samples > 0

    # Check lifetime period
    lifetime_result = next(p for p in period_results if p.period == "lifetime")
    assert isinstance(lifetime_result, PeriodMetrics)
    assert lifetime_result.period == "lifetime"
    assert lifetime_result.raw_samples > 0
    # Lifetime returns should approximately match the legacy lifetime_return
    assert lifetime_result.returns_gross == pytest.approx(sample_row["lifetime_return"], rel=0.01)

    # Verify rankings are stored in PeriodMetrics objects for all periods
    for pm in period_results:
        assert hasattr(pm, "ranking_overall")
        assert hasattr(pm, "ranking_chain")
        assert hasattr(pm, "ranking_protocol")
        assert hasattr(pm, "ranking_curator")
        # avg_utilisation must be present on every period (None for non-lending vaults)
        assert hasattr(pm, "avg_utilisation")

    # # Check 3M period rankings - vault has valid CAGR and TVL so should have rankings
    # three_month_result = next(p for p in period_results if p.period == "3M")
    # # If CAGR is valid and TVL >= 10k, vault should have rankings
    # if three_month_result.cagr_net is not None and (three_month_result.tvl_end or 0) >= 10_000:
    #     assert three_month_result.ranking_overall is not None
    #     assert three_month_result.ranking_chain is not None
    #     assert three_month_result.ranking_protocol is not None
    # else:
    #     assert three_month_result.ranking_overall is None

    # Lending statistics columns should be present in raw metrics
    # (may be None/NaN if not available in test data)
    assert "available_liquidity" in metrics.columns
    assert "utilisation" in metrics.columns
    assert "vault_poll_frequency" in metrics.columns

    # We can get human readable output
    formatted = format_lifetime_table(
        metrics,
        add_index=True,
        add_address=True,
    )
    # assert len(formatted) == 3

    # Lending statistics should be present in formatted table with proper column names
    assert "Available liquidity" in formatted.columns
    assert "Utilisation" in formatted.columns
    assert "deposit_permission" not in formatted.columns
    assert "whitelist" not in formatted.columns

    # Verify period_results is not in formatted output
    # assert "period_results" not in formatted.columns


def test_morpho_daily_state_pipeline_exports_estimated_period_flows(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Export exact estimated flow values from scanned Morpho vault states."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec = VaultSpec.parse_string(vault_id)
    daily_prices = calculate_hourly_returns_for_all_vaults(price_df.loc[price_df["id"] == vault_id])

    metrics = calculate_lifetime_metrics(daily_prices, {spec: vault_db.rows[spec]})
    sample_row = metrics.iloc[0]
    period_results = sample_row["period_results"]
    one_week_flow = next(period for period in period_results if period.period == "1W")
    one_month_flow = next(period for period in period_results if period.period == "1M")

    assert sample_row["protocol_slug"] == "morpho"
    assert one_week_flow.flow_value == pytest.approx(115_060.93560058785)
    assert one_month_flow.flow_value == pytest.approx(2_345_306.5537264165)
    assert one_week_flow.deposit_value is None
    assert one_week_flow.redeem_value is None
    assert one_month_flow.deposit_value is None
    assert one_month_flow.redeem_value is None
    assert one_week_flow.deposit_count is None
    assert one_week_flow.redemption_count is None

    # The deprecated 7d and 30d records alias the canonical period results.
    legacy_netflow = {flow.period: flow for flow in sample_row["netflow"]}
    assert legacy_netflow["7d"].net_flow_usd == pytest.approx(one_week_flow.flow_value)
    assert legacy_netflow["30d"].net_flow_usd == pytest.approx(one_month_flow.flow_value)
    assert legacy_netflow["7d"].deposit_usd is None
    assert legacy_netflow["7d"].withdrawal_usd is None
    assert legacy_netflow["30d"].deposit_usd is None
    assert legacy_netflow["30d"].withdrawal_usd is None


def test_event_observed_gmx_exports_approximated_daily_metrics(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Keep sparse GMX history out of Sharpe rankings while retaining other metrics.

    1. Create six calendar days from three event-observed GMX prices.
    2. Calculate the forward-filled risk metrics used by the vault report.
    3. Confirm volatility remains measurable but the insufficient history has no Sharpe.

    :param vault_db:
        Metadata fixture used to construct an event-observed GMX record.
    :param price_df:
        Timestamp-indexed price fixture supplying accounting columns.
    :return:
        ``None`` after checking absolute returns and sparse risk metrics.
    """

    address = "0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec = VaultSpec(43111, address)
    row = vault_db.rows[spec].copy()
    row["Protocol"] = "GMX"
    row["_deposit_closed_reason"] = None
    row["_detection_data"] = replace(
        row["_detection_data"],
        features={ERC4626Feature.gmx_gm, ERC4626Feature.share_price_equivalence},
    )
    gmx_db = VaultDatabase(rows={spec: row})
    gmx_prices = price_df[price_df["id"] == f"43111-{address}"].iloc[:3].copy()
    gmx_prices.index = pd.to_datetime(["2026-01-01", "2026-01-03", "2026-01-06"])
    gmx_prices["share_price"] = [1.0, 1.1, 1.21]
    gmx_prices["total_supply"] = [100.0, 200.0, 150.0]
    gmx_prices["total_assets"] = gmx_prices["share_price"] * gmx_prices["total_supply"]

    result = calculate_lifetime_metrics(gmx_prices, gmx_db).iloc[0]
    three_months = next(period for period in result["period_results"] if period.period == "3M")

    # Forward filling produces returns [0%, 10%, 0%, 0%, 10%]. The supply
    # changes do not affect the supply-normalised price or its return series.
    expected_returns = pd.Series([0.0, 0.1, 0.0, 0.0, 0.1])
    expected_volatility = expected_returns.std() * 365**0.5
    assert three_months.volatility == pytest.approx(expected_volatility)
    assert three_months.sharpe is None

    for period in result["period_results"]:
        if period.error_reason is not None:
            continue
        available_metrics = (
            period.returns_gross,
            period.returns_net,
            period.volatility,
            period.max_drawdown,
            period.tvl_start,
            period.tvl_end,
            period.tvl_low,
            period.tvl_high,
        )
        assert all(value is not None and pd.notna(value) for value in available_metrics), period.period
        assert period.cagr_gross is None
        assert period.cagr_net is None
        assert period.annualisation_error_reason

    assert pd.notna(result["three_months_volatility"])
    assert pd.isna(result["three_months_sharpe"])


def test_calculate_lifetime_metrics_exports_deposit_permission(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Lifetime reports add scan permission without mutating stored capability data."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[vault_spec])
    stored_manager = {"can_deposit": True, "can_redeem": True, "deposit_flow": "synchronous", "redemption_flow": "synchronous"}
    vault_row["_deposit_manager"] = stored_manager
    vault_row["_deposit_permission"] = "whitelisted"
    vault_row["_whitelist_notes"] = "No permissioned hook checks were performed"

    metrics = calculate_lifetime_metrics(price_df.loc[price_df["id"] == vault_id], {vault_spec: vault_row})

    assert metrics.iloc[0]["deposit_manager"] == stored_manager | {"deposit_permission": "whitelisted", "min_deposit": None, "min_deposit_raw": None}
    assert metrics.iloc[0]["deposit_permission"] == "whitelisted"
    assert metrics.iloc[0]["whitelist"] == {
        "status": "whitelisted",
        "notes": "No permissioned hook checks were performed",
    }
    assert stored_manager == {"can_deposit": True, "can_redeem": True, "deposit_flow": "synchronous", "redemption_flow": "synchronous"}


def test_calculate_lifetime_metrics_exports_withdrawal_period(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Lifetime export preserves withdrawal bounds and availability mechanism."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[vault_spec])
    vault_row["_withdrawal_period"] = WithdrawalPeriod(
        min_period=datetime.timedelta(days=1),
        max_period=datetime.timedelta(days=3),
        delay_type=WithdrawalDelayType.delay,
        estimated_settlement=datetime.timedelta(days=2),
    )

    metrics = calculate_lifetime_metrics(price_df.loc[price_df["id"] == vault_id], {vault_spec: vault_row})
    exported = export_lifetime_row(metrics.iloc[0])

    assert exported["lockup"] == 259_200
    assert exported["min_withdrawal_period"] == 86_400
    assert exported["max_withdrawal_period"] == 259_200
    assert exported["withdrawal_delay_type"] == "delay"
    assert exported["estimated_settlement"] == 172_800


def test_calculate_lifetime_metrics_defaults_legacy_deposit_permission_to_unknown(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Old metadata pickles with a manager receive a safe report default."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[vault_spec])
    vault_row["_deposit_manager"] = {"can_deposit": True, "can_redeem": True, "deposit_flow": "synchronous", "redemption_flow": "synchronous"}
    vault_row.pop("_deposit_permission", None)

    metrics = calculate_lifetime_metrics(price_df.loc[price_df["id"] == vault_id], {vault_spec: vault_row})

    assert metrics.iloc[0]["deposit_manager"]["deposit_permission"] == "unknown"
    assert metrics.iloc[0]["deposit_permission"] == "unknown"
    assert metrics.iloc[0]["whitelist"] == {"status": "unknown", "notes": None}


def test_calculate_lifetime_metrics_exports_permission_for_refusing_manager(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Permissioned funds retain policy metadata while refusing public flows."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[vault_spec])
    vault_row["_deposit_manager"] = {"can_deposit": False, "can_redeem": False}
    vault_row["_deposit_permission"] = "whitelisted"

    metrics = calculate_lifetime_metrics(price_df.loc[price_df["id"] == vault_id], {vault_spec: vault_row})

    assert metrics.iloc[0]["deposit_manager"] == {
        "can_deposit": False,
        "can_redeem": False,
        "deposit_permission": "whitelisted",
        "min_deposit": None,
        "min_deposit_raw": None,
    }
    assert metrics.iloc[0]["deposit_permission"] == "whitelisted"
    assert metrics.iloc[0]["whitelist"] == {"status": "whitelisted", "notes": None}


def test_calculate_lifetime_metrics_preserves_null_deposit_manager(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Keep admission and minimum metadata available without a manager."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[vault_spec])
    vault_row["_deposit_manager"] = None
    vault_row["_deposit_permission"] = "permissionless"
    vault_row["_minimum_deposit"] = Decimal("12.5")
    vault_row["_denomination_token"] = (vault_row.get("_denomination_token") or {}) | {"decimals": 6}

    metrics = calculate_lifetime_metrics(price_df.loc[price_df["id"] == vault_id], {vault_spec: vault_row})

    exported = export_lifetime_row(metrics.iloc[0])
    assert exported["deposit_manager"] is None
    assert exported["minimum_deposit"] == pytest.approx(12.5)
    assert exported["minimum_deposit_raw"] == "12500000"
    assert exported["deposit_permission"] == "permissionless"
    assert exported["whitelist"] == {"status": "permissionless", "notes": None}


@pytest.mark.parametrize(
    ("deployment", "expected_slug", "expected_deployment_chain_id", "expected_whitelist"),
    (
        (LIGHTER_ETHEREUM, "ethereum", 1, {"status": "permissionless", "notes": None}),
        (
            LIGHTER_ROBINHOOD,
            "robinhood",
            4663,
            {
                "status": "whitelisted",
                "notes": "Public deposits are closed. Native perp DEX compatibility status: public deposits are unavailable; this does not imply an approved-account deposit route.",
            },
        ),
    ),
)
def test_calculate_lifetime_metrics_exports_lighter_deployment_chain(
    price_df: pd.DataFrame,
    deployment: LighterAPIConfig,
    expected_slug: str,
    expected_deployment_chain_id: int,
    expected_whitelist: dict,
) -> None:
    """Keep Lighter dataset identity separate from its associated EVM chain."""
    source_vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec, vault_row = create_lighter_pool_row(
        account_index=281474976710654,
        name="Lighter Liquidity Provider (LLP)",
        description="Lighter protocol liquidity and insurance pool.",
        tvl=1_000_000.0,
        created_at=None,
        is_llp=True,
        status=0,
        deployment=deployment,
    )
    vault_prices = price_df.loc[price_df["id"] == source_vault_id].copy()
    vault_prices["id"] = spec.as_string_id()
    vault_prices["chain"] = deployment.chain_id

    metrics = calculate_lifetime_metrics(vault_prices, {spec: vault_row})

    row = metrics.iloc[0]
    # The synthetic ID must remain unchanged because it keys the Lighter price
    # partition; the added fields identify Ethereum versus Robinhood Lighter.
    assert row["chain_id"] == deployment.chain_id
    assert row["deployment"] == expected_slug
    assert row["deployment_chain_id"] == expected_deployment_chain_id

    exported = export_lifetime_row(row)
    assert exported["chain_id"] == deployment.chain_id
    assert exported["deployment"] == expected_slug
    assert exported["deployment_chain_id"] == expected_deployment_chain_id
    assert exported["deposit_permission"] == expected_whitelist["status"]
    assert exported["whitelist"] == expected_whitelist
    assert exported["minimum_deposit"] == pytest.approx(5)
    assert exported["minimum_deposit_raw"] == "5000000"
    assert exported["deposit_manager"] is None


@pytest.mark.parametrize(
    ("tvl", "relationship_type", "expected_amount", "expected_raw"),
    [
        (100_000_000, "normal", 5, "5000000"),
        (100_000_001, "parent", 10, "10000000"),
        (100_000_001, "child", None, None),
        (None, "normal", None, None),
    ],
)
def test_calculate_lifetime_metrics_exports_hyperliquid_deposit_metadata(price_df: pd.DataFrame, tvl: float | None, relationship_type: str, expected_amount: int | None, expected_raw: str | None) -> None:
    """Export Hyperliquid's amount floor independently of deposit availability."""
    source_vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec, vault_row = create_hyperliquid_vault_row(
        vault_address="0x1111111111111111111111111111111111111111",
        name="Closed Hyperliquid vault",
        description=None,
        tvl=tvl,
        create_time=None,
        is_closed=True,
        relationship_type=relationship_type,
    )
    vault_prices = price_df.loc[price_df["id"] == source_vault_id].copy()
    vault_prices["id"] = spec.as_string_id()
    vault_prices["chain"] = HYPERCORE_CHAIN_ID

    metrics = calculate_lifetime_metrics(vault_prices, {spec: vault_row})
    exported = export_lifetime_row(metrics.iloc[0])

    assert exported["deposit_permission"] == "whitelisted"
    assert exported["whitelist"] == {
        "status": "whitelisted",
        "notes": "Vault is permanently closed. Native perp DEX compatibility status: public deposits are unavailable; this does not imply an approved-account deposit route.",
    }
    if expected_amount is None:
        assert exported["minimum_deposit"] is None
    else:
        assert exported["minimum_deposit"] == pytest.approx(expected_amount)
    assert exported["minimum_deposit_raw"] == expected_raw
    assert exported["deposit_manager"] is None


def test_native_vaults_export_unresolved_deposit_minimums(price_df: pd.DataFrame) -> None:
    """Keep the vault deposit amount null where the public metadata gives no floor."""
    source_vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    prices = price_df.loc[price_df["id"] == source_vault_id]
    native_rows = (
        create_grvt_vault_row("VLT:test", 1, "GRVT strategy", None, 1_000_000.0, discoverable=True, status="active"),
        create_hibachi_vault_row(1, "GAV", "Hibachi vault", None, 1_000_000.0),
        create_derive_v3_vault_row(
            {
                "network": "mainnet",
                "subaccount_id": 1,
                "deposit_spot_asset": "0x1111111111111111111111111111111111111111",
                "deposit_symbol": "WBTC",
                "deposit_decimals": 8,
                "observed_at": datetime.datetime.fromisoformat("2026-12-01"),
                "whitelist_only": False,
                "closed": False,
                "management_fee_bps": 100,
                "performance_fee_bps": 1_000,
                "curator": "0x2222222222222222222222222222222222222222",
                "name": "Derive strategy",
                "description": None,
                "total_shares": "1000",
                "cooldown_sec": 86_400,
            }
        ),
    )
    for spec, row in native_rows:
        assert row["_minimum_deposit"] is None
        vault_prices = prices.assign(id=spec.as_string_id(), chain=spec.chain_id)
        metrics = calculate_lifetime_metrics(vault_prices, {spec: row})
        exported = export_lifetime_row(metrics.iloc[0])
        assert exported["minimum_deposit"] is None
        assert exported["minimum_deposit_raw"] is None


@pytest.mark.parametrize(
    ("bad_flag", "expected_note"),
    [
        (VaultFlag.unofficial, "Vault has bad scan flags: unofficial"),
        (VaultFlag.stale_share_price, "Vault has bad scan flags: stale_share_price"),
        (VaultFlag.morpho_issues, "Vault has bad scan flags: morpho_issues"),
    ],
)
def test_calculate_lifetime_metrics_blacklists_scanned_bad_flags(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
    bad_flag: VaultFlag,
    expected_note: str,
):
    """Scanned bad flags override a cached non-blacklisted risk classification."""
    vault_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[spec])
    vault_row["_risk"] = VaultTechnicalRisk.low
    vault_row["_flags"] = {bad_flag}
    vault_rows = {spec: vault_row}
    vault_prices = price_df.loc[price_df["id"] == vault_id]

    metrics = calculate_lifetime_metrics(
        vault_prices,
        vault_rows,
    )

    row = metrics.iloc[0]
    assert row["risk"] == VaultTechnicalRisk.blacklisted
    assert row["risk_numeric"] == VaultTechnicalRisk.blacklisted.value
    assert row["flags"] == {bad_flag}
    assert row["notes"] == expected_note


def test_calculate_lifetime_metrics_nullifies_period_net_returns_when_fee_mode_unknown(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Unknown Securitize fee data never produces implied zero-fee net returns."""
    source_vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_address = "0x671642Ac281C760e34251d51bC9eEF27026F3B7a"
    vault_spec = VaultSpec(5000, vault_address)
    vault_row = dict(vault_db.rows[VaultSpec.parse_string(source_vault_id)])
    vault_row.update(
        {
            "Name": "Mantle Index Four",
            "Address": vault_address,
            "Protocol": "Securitize",
            "_fees": FeeData(
                fee_mode=None,
                management=None,
                performance=None,
                deposit=None,
                withdraw=None,
            ),
        }
    )
    vault_prices = price_df.loc[price_df["id"] == source_vault_id].copy()
    vault_prices["id"] = vault_spec.as_string_id()
    vault_prices["chain"] = 5000

    metrics = calculate_lifetime_metrics(vault_prices, {vault_spec: vault_row})
    row = metrics.iloc[0]

    assert row["fee_mode"] is None
    assert row["cagr_net"] is None
    assert row["lifetime_return_net"] is None
    assert row["one_month_returns_net"] is None
    assert row["three_months_returns_net"] is None

    period_results = row["period_results"]
    assert all(period.returns_net is None for period in period_results)
    assert all(period.cagr_net is None for period in period_results)
    assert any(period.returns_gross is not None for period in period_results)
    assert any(period.cagr_gross is not None for period in period_results)

    exported = export_lifetime_row(row)
    json.dumps(exported)
    assert exported["high_water_mark"] is None
    assert all(period["returns_net"] is None for period in exported["period_results"])
    assert all(period["cagr_net"] is None for period in exported["period_results"])


@pytest.mark.parametrize("spec", [VaultSpec(42161, "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004"), VaultSpec(4663, "0x3a87f340c7aa52694c3dd806ba13d1b2ebf48dd8")])
def test_calculate_lifetime_metrics_uses_scanned_d2_notes(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
    spec: VaultSpec,
) -> None:
    """Preserve D2 summaries, Markdown and notes through individual JSON export.

    Reuse sample price history under the actual D2 deployment identity, with
    display fields obtained from the adapter as they are during scanning.

    :param vault_db: Sample scanner metadata database.
    :param price_df: Sample prices remapped to the reviewed D2 deployment.
    :param spec: Alpha Strategies or GlobalMacro deployment.
    :return: ``None`` after checking public display fields and attribution.
    """
    vault_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    address = spec.vault_address
    vault = D2Vault(None, spec, features={ERC4626Feature.d2_like})
    vault_row = dict(vault_db.rows[VaultSpec.parse_string(vault_id)])
    vault_row["Protocol"] = D2_PROTOCOL_NAME
    vault_row["protocol_slug"] = "d2-finance"
    vault_row["Address"] = address
    vault_row["_risk"] = VaultTechnicalRisk.negligible
    vault_row["_flags"] = set()
    vault_row["_notes"] = format_d2_vault_note(address)
    vault_row["_short_description"] = vault.short_description
    vault_row["_description"] = vault.description
    vault_row["_detection_data"] = replace(vault_row["_detection_data"], chain=spec.chain_id, address=address, features={ERC4626Feature.d2_like})
    vault_prices = price_df.loc[price_df["id"] == vault_id].copy()
    vault_prices["id"] = spec.as_string_id()
    vault_prices["chain"] = spec.chain_id

    metrics = calculate_lifetime_metrics(
        vault_prices,
        {spec: vault_row},
    )

    lifetime_row = metrics.iloc[0]
    note = lifetime_row["notes"]
    assert "#### Withdrawal restrictions" in note
    assert "**Summary:**" not in note
    assert f"[investment strategy](https://d2.finance/strategies/{address})" in note

    assert lifetime_row["curator_slug"] == "d2-finance"
    assert lifetime_row["curator_name"] == "D2 Finance"
    assert bool(lifetime_row["protocol_curator"]) is True

    exported = json.loads(json.dumps(export_lifetime_row(lifetime_row)))
    assert exported["protocol"] == "D2 Finance"
    assert exported["protocol_slug"] == "d2-finance"
    assert exported["curator_slug"] == "d2-finance"
    assert exported["curator_name"] == "D2 Finance"
    assert exported["protocol_curator"] is True

    assert exported["short_description"] == vault.short_description
    assert exported["description"] == vault.description


@pytest.mark.parametrize("manual_note_source", [None, "flag", "address", "chain", "protocol", "default"])
def test_calculate_lifetime_metrics_exports_nova_pool_fee_mode(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
    monkeypatch: pytest.MonkeyPatch,
    manual_note_source: str | None,
) -> None:
    """Resolve cached unknown Nova fees through the reviewed fee matrix.

    Use sample prices to verify that the public export recognises the direct
    pool's feeless accounting without a metadata rescan. App funding charges
    are outside this contract-level calculation.

    :param vault_db: Sample scanner metadata database.
    :param price_df: Sample prices remapped to Nova's Arbitrum deployment.
    :param monkeypatch: Isolated changes to maintained manual note tables.
    :param manual_note_source: A manual warning added after the strategy scan.
    :return: ``None`` after checking the public fee schedule.
    """
    source_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    source_spec = VaultSpec.parse_string(source_id)
    spec = VaultSpec(42161, "0x9ca80193712f372e2ff33a00127292884f6f8598")
    vault_row = dict(vault_db.rows[source_spec])
    vault_row.update(
        {
            "Name": "Nova Conviction Pool",
            "Address": spec.vault_address,
            "Protocol": "Nova Markets",
            "protocol_slug": "nova-markets",
            "_risk": VaultTechnicalRisk.low,
            "_notes": "Cached Conviction Pool strategy",
            "_fees": FeeData(fee_mode=None, management=0.0, performance=0.0, deposit=0.0, withdraw=0.0),
            "_detection_data": replace(vault_row["_detection_data"], chain=spec.chain_id, address=spec.vault_address, features={ERC4626Feature.nova_markets_like}),
        }
    )
    vault_prices = price_df.loc[price_df["id"] == source_id].copy()
    vault_prices["id"] = spec.as_string_id()
    vault_prices["chain"] = spec.chain_id

    warning = "New manual warning added after scanning"
    if manual_note_source == "flag":
        monkeypatch.setitem(VAULT_FLAGS_AND_NOTES, spec.vault_address, (VaultFlag.long_duration, warning))
    elif manual_note_source == "address":
        monkeypatch.setitem(VAULT_NOTES, spec.vault_address, warning)
    elif manual_note_source == "chain":
        monkeypatch.setitem(CHAIN_SCOPED_VAULT_NOTES, (spec.chain_id, spec.vault_address), warning)
    elif manual_note_source == "protocol":
        monkeypatch.setitem(PROTOCOL_FLAGS_AND_NOTES, "Nova Markets", (VaultFlag.long_duration, warning))
    elif manual_note_source == "default":
        monkeypatch.setitem(PROTOCOL_NOTES, "Nova Markets", "Generic protocol default")

    metrics = calculate_lifetime_metrics(vault_prices, {spec: vault_row})
    exported = json.loads(json.dumps(export_lifetime_row(metrics.iloc[0])))

    assert exported["fee_mode"] == "feeless"
    assert exported["risk"] == "Dangerous"
    assert exported["risk_numeric"] == VaultTechnicalRisk.dangerous.value
    assert exported["net_fees"] == {"fee_mode": "feeless", "management": 0.0, "performance": 0.0, "deposit": 0.0, "withdraw": 0.0, "protocol": 0.0}
    assert exported["lifetime_return_net"] is not None
    assert exported["notes"] == (warning if manual_note_source in {"flag", "address", "chain", "protocol"} else "Cached Conviction Pool strategy")


@pytest.mark.parametrize("cached_risk", [VaultTechnicalRisk.low, VaultTechnicalRisk.blacklisted])
def test_tori_export_resolves_net_fees_and_current_disclosures(vault_db: VaultDatabase, price_df: pd.DataFrame, cached_risk: VaultTechnicalRisk, monkeypatch: pytest.MonkeyPatch) -> None:
    """Export Tori's known net accounting while retaining unknown gross retention.

    Older scan metadata can lack both fee mode and current disclosures. The
    export must resolve those from maintained data without double-charging
    the investor or weakening a cached blacklist. Existing manual warnings
    must survive alongside the new disclosure.

    :param vault_db: Sample scanner metadata to remap to native strUSD.
    :param price_df: Existing historical prices for exercising export only.
    :param cached_risk: Older scanner rating, including a stronger exclusion.
    :param monkeypatch: Temporary manual warning table entry.
    :return: ``None`` after checking the public JSON contract.
    """
    source_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    source = VaultSpec.parse_string(source_id)
    spec = VaultSpec(1, "0x280839980a7ed0d7717f64125fe241012e5f5815")
    row = dict(vault_db.rows[source])
    row.update(
        {
            "Name": "Staked trUSD",
            "Address": spec.vault_address,
            "Protocol": "Tori Finance",
            "protocol_slug": "tori",
            "Denomination": "trUSD",
            "_risk": cached_risk,
            "_notes": "Old cached strategy",
            "_fees": FeeData(None, 0.0, None, 0.0, 0.0),
            "_detection_data": replace(row["_detection_data"], chain=1, address=spec.vault_address, features={ERC4626Feature.tori_like}),
        }
    )
    prices = price_df.loc[price_df["id"] == source_id].copy()
    prices["id"] = spec.as_string_id()
    prices["chain"] = 1
    monkeypatch.setitem(VAULT_NOTES, spec.vault_address, "Existing manual warning.")
    metrics = calculate_lifetime_metrics(prices, {spec: row})
    exported = json.loads(json.dumps(export_lifetime_row(metrics.iloc[0])))
    assert exported["fee_mode"] == "internalised_skimming"
    assert exported["gross_fees"]["performance"] is None
    assert exported["net_fees"]["performance"] == 0.0
    assert exported["lifetime_return_net"] is not None
    assert exported["risk"] == ("Blacklisted" if cached_risk is VaultTechnicalRisk.blacklisted else "High")
    assert exported["notes"].startswith("Existing manual warning.")
    assert "retains an undisclosed share" in exported["notes"]
    assert "https://docs.tori.finance/products/strusd" in exported["notes"]
    assert "retained percentage" in exported["notes"]
    assert "Old cached strategy" not in exported["notes"]


@pytest.mark.parametrize("warning_source", ["red", "missing", "bad_flag", "cached"])
def test_tori_disclosure_preserves_morpho_warning_text(vault_db: VaultDatabase, price_df: pd.DataFrame, warning_source: str) -> None:
    """Append Tori terms after live Morpho warnings and cached explanations.

    Product copy must not short-circuit the warning resolver. Cover the richer
    RED explanation, missing API and generic scan exclusions, and an existing
    cached incident note, retaining the blacklist in every case.

    :param vault_db: Scanner fixture metadata to remap to a Tori lender.
    :param price_df: Sample historical prices used only for export coverage.
    :param warning_source: Warning path exercised before disclosure append.
    :return: ``None`` after checking warnings and product copy coexist.
    """
    source_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    spec = VaultSpec(1, "0x3bd9adae6643ddcddd02746b8b60075e56df9478")
    row = dict(vault_db.rows[VaultSpec.parse_string(source_id)])
    row.update(
        {
            "Name": "RockawayX Tori Ecosystem",
            "Address": spec.vault_address,
            "Protocol": "Morpho",
            "protocol_slug": "morpho",
            "_risk": VaultTechnicalRisk.low,
            "_notes": "Existing cached incident warning." if warning_source == "cached" else None,
            "_flags": {VaultFlag.not_in_morpho_api} if warning_source == "missing" else {VaultFlag.morpho_issues},
            "_morpho_offchain_data": {"market_warnings": [{"level": "RED", "type": "bad_debt_unrealized"}]} if warning_source == "red" else None,
            "_detection_data": replace(row["_detection_data"], chain=1, address=spec.vault_address, features={ERC4626Feature.morpho_like}),
        }
    )
    prices = price_df.loc[price_df["id"] == source_id].copy()
    prices["id"] = spec.as_string_id()
    prices["chain"] = 1
    metrics = calculate_lifetime_metrics(prices, {spec: row})
    exported = json.loads(json.dumps(export_lifetime_row(metrics.iloc[0])))
    expected = {
        "red": "Morpho has flagged this vault with the following issues: bad_debt_unrealized",
        "missing": "Vault has bad scan flags: not_in_morpho_api",
        "bad_flag": "Vault has bad scan flags: morpho_issues",
        "cached": "Existing cached incident warning.",
    }
    assert exported["notes"].startswith(expected[warning_source])
    assert "These loans have Tori-related collateral exposure" in exported["notes"]
    assert exported["risk"] == "Blacklisted"


@pytest.mark.parametrize("cached_risk", [VaultTechnicalRisk.low, VaultTechnicalRisk.blacklisted])
def test_calculate_lifetime_metrics_exports_nova_nlp_protocol_curator(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
    cached_risk: VaultTechnicalRisk,
) -> None:
    """Export Nova NLP with Lagoon infrastructure and Nova protocol curation.

    Reuse fixture prices solely to exercise the export pipeline. Cached rows
    lacking Lagoon manager enrichment must still receive the reviewed curator
    and its protocol-curator flag, without changing the vault's protocol.

    :param vault_db: Sample scanner metadata database.
    :param price_df: Sample hourly prices remapped to the NLP deployment.
    :param cached_risk: Previous scan rating, including a stricter blacklist.
    :return: ``None`` after validating the serialised public vault record.
    """
    source_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    source_spec = VaultSpec.parse_string(source_id)
    spec = VaultSpec(999, "0xeeed7bb939d65938fe8f40dd898cd5942e32f09e")
    vault_row = dict(vault_db.rows[source_spec])
    vault_row.update(
        {
            "Name": "Nova NLP",
            "Share token": "sNLP",
            "Address": spec.vault_address,
            "Protocol": "Lagoon Finance",
            "protocol_slug": "lagoon-finance",
            "_risk": cached_risk,
            "_manager_name": None,
            "_curator_slug": None,
            "_detection_data": replace(vault_row["_detection_data"], chain=999, address=spec.vault_address, features={ERC4626Feature.lagoon_like, ERC4626Feature.erc_7540_like}),
        }
    )
    vault_prices = price_df.loc[price_df["id"] == source_id].copy()
    vault_prices["id"] = spec.as_string_id()
    vault_prices["chain"] = 999

    metrics = calculate_lifetime_metrics(vault_prices, {spec: vault_row})
    exported = json.loads(json.dumps(export_lifetime_row(metrics.iloc[0])))

    assert exported["chain_id"] == spec.chain_id
    assert exported["protocol"] == "Lagoon Finance"
    assert exported["protocol_slug"] == "lagoon-finance"
    assert exported["curator_slug"] == "nova-markets"
    assert exported["curator_name"] == "Nova Markets"
    assert exported["protocol_curator"] is True
    expected_risk = max(cached_risk, VaultTechnicalRisk.dangerous, key=lambda level: level.value)
    assert exported["risk"] == expected_risk.get_risk_level_name()
    assert exported["risk_numeric"] == expected_risk.value


def test_calculate_lifetime_metrics_uses_declared_curator_slug(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Carry a reviewed adapter curator declaration into the public export."""

    vault_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[spec])
    vault_row["Name"] = "Unbranded tokenised fund"
    vault_row["Share token"] = "TEST"
    vault_row["Protocol"] = "Tokenisation platform"
    vault_row["protocol_slug"] = "tokenisation-platform"
    vault_row["_manager_name"] = None
    vault_row["_curator_slug"] = "wellington-management"
    vault_prices = price_df.loc[price_df["id"] == vault_id]

    metrics = calculate_lifetime_metrics(vault_prices, {spec: vault_row})

    assert metrics.iloc[0]["curator_slug"] == "wellington-management"
    assert metrics.iloc[0]["curator_name"] == "Wellington Management"


def test_calculate_lifetime_metrics_does_not_infer_yearn_curator_for_excluded_vault(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """The Yearn exclusion marker also blocks name-based Yearn curation."""

    vault_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[spec])
    vault_row["Name"] = "Sturdy GHO/yearn curve strategy"
    vault_row["Protocol"] = "ERC-4626"
    vault_row["protocol_slug"] = "erc-4626"
    vault_row["_curator_slug"] = None
    detection = vault_row["_detection_data"]
    vault_row["_detection_data"] = replace(
        detection,
        features=set(detection.features) | {ERC4626Feature.yearn_v3_like, ERC4626Feature.yearn_registry_excluded},
    )
    vault_prices = price_df.loc[price_df["id"] == vault_id]

    metrics = calculate_lifetime_metrics(vault_prices, {spec: vault_row})

    assert metrics.iloc[0]["curator_slug"] is None
    assert metrics.iloc[0]["curator_name"] is None


@pytest.mark.parametrize("cached_notes", [None, "Cached strategy predating the manual warning"])
def test_calculate_lifetime_metrics_applies_current_protocol_warning(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
    cached_notes: str | None,
) -> None:
    """Apply current manual protocol warnings ahead of cached strategy notes.

    Protocol warnings use the same export precedence as address warnings.
    Cover both older cached text and a row with no scanned note.

    :param vault_db: Sample scanner metadata database.
    :param price_df: Sample price series for the exported row.
    :param cached_notes: Strategy text from a previous scan, if any.
    :return: ``None`` after checking the current protocol warning.
    """
    vault_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[spec])
    vault_row["Protocol"] = "Summer.fi"
    vault_row["_risk"] = VaultTechnicalRisk.negligible
    vault_row["_flags"] = set()
    vault_row["_notes"] = cached_notes
    vault_prices = price_df.loc[price_df["id"] == vault_id]

    metrics = calculate_lifetime_metrics(
        vault_prices,
        {spec: vault_row},
    )

    assert metrics.iloc[0]["notes"] == SUMMER_FI_ILLIQUID
    assert vault_row["_notes"] == cached_notes


def test_calculate_period_metrics(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
):
    """Test period metrics calculation for individual periods.

    - Tests the new structured approach with LOOKBACK_AND_TOLERANCES
    - Tests 1M, 3M, and lifetime periods
    """

    # Use Clearstar vault (has good data quality)
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    vault_spec = VaultSpec.parse_string(vault_id)

    # Extract single vault data
    vault_data = price_df[price_df["id"] == vault_id].copy()
    vault_data = vault_data.sort_index()

    # Get fee data from vault_db (same pattern as calculate_lifetime_metrics)
    vault_row = vault_db.rows[vault_spec]
    fee_data = vault_row.get("_fees")
    if fee_data is None:
        # Legacy fallback
        fee_data = FeeData(
            fee_mode=VaultFeeMode.externalised,
            management=vault_row["Mgmt fee"],
            performance=vault_row["Perf fee"],
            deposit=vault_row.get("Deposit fee", 0),
            withdraw=vault_row.get("Withdrawal fee", 0),
        )
    net_fee_data = fee_data.get_net_fees()

    # Prepare inputs
    share_price_hourly = vault_data["share_price"]
    share_price_daily, daily_returns = prepare_daily_share_price_series(share_price_hourly)
    tvl = vault_data["total_assets"]
    now_ = vault_data.index.max()

    # Test 1M period
    metrics_1m = calculate_period_metrics(
        period="1M",
        gross_fee_data=fee_data,
        net_fee_data=net_fee_data,
        share_price_hourly=share_price_hourly,
        share_price_daily=share_price_daily,
        daily_returns=daily_returns,
        tvl=tvl,
        now_=now_,
    )
    assert metrics_1m.period == "1M"
    assert metrics_1m.error_reason is None, f"1M period failed: {metrics_1m.error_reason}"
    assert metrics_1m.raw_samples > 0
    # Compare with existing test values from test_calculate_lifetime_metrics
    assert metrics_1m.returns_gross == pytest.approx(0.0018523254977500514, rel=0.01)
    assert metrics_1m.tvl_end > 0

    # Test 3M period (may have sparse data issue based on test data)
    metrics_3m = calculate_period_metrics(
        period="3M",
        gross_fee_data=fee_data,
        net_fee_data=net_fee_data,
        share_price_hourly=share_price_hourly,
        share_price_daily=share_price_daily,
        daily_returns=daily_returns,
        tvl=tvl,
        now_=now_,
    )
    assert metrics_3m.period == "3M"
    # 3M may have error due to sparse data in test dataset
    # The test data spans ~41 days, so 3M lookback will use all available data

    # Test lifetime period
    metrics_lifetime = calculate_period_metrics(
        period="lifetime",
        gross_fee_data=fee_data,
        net_fee_data=net_fee_data,
        share_price_hourly=share_price_hourly,
        share_price_daily=share_price_daily,
        daily_returns=daily_returns,
        tvl=tvl,
        now_=now_,
    )
    assert metrics_lifetime.period == "lifetime"
    assert metrics_lifetime.error_reason is None, f"Lifetime period failed: {metrics_lifetime.error_reason}"
    # Compare with existing test values from test_calculate_lifetime_metrics
    assert metrics_lifetime.returns_gross == pytest.approx(0.002758, rel=0.01)
    assert metrics_lifetime.raw_samples > 0
    assert metrics_lifetime.daily_samples > 0
    assert metrics_lifetime.tvl_start > 0
    assert metrics_lifetime.tvl_end > 0

    # When no utilisation series is provided, avg_utilisation must be None for all periods
    assert metrics_1m.avg_utilisation is None
    assert metrics_lifetime.avg_utilisation is None

    # Test avg_utilisation with a synthetic utilisation series (lending vault scenario).
    # All samples are 0.75 so the mean must equal 0.75 exactly.
    utilisation_uniform = pd.Series(0.75, index=vault_data.index).resample("D").last().ffill()
    metrics_util_lifetime = calculate_period_metrics(
        period="lifetime",
        gross_fee_data=fee_data,
        net_fee_data=net_fee_data,
        share_price_hourly=share_price_hourly,
        share_price_daily=share_price_daily,
        daily_returns=daily_returns,
        tvl=tvl,
        now_=now_,
        utilisation=utilisation_uniform,
    )
    assert metrics_util_lifetime.avg_utilisation == pytest.approx(0.75)

    # Test that varying utilisation values are averaged correctly.
    # Assign linearly spaced values 0.6 … 0.8 across the vault index; the mean is 0.7.
    n = len(vault_data)
    utilisation_varying = (
        pd.Series(
            [0.6 + 0.2 * i / (n - 1) for i in range(n)],
            index=vault_data.index,
        )
        .resample("D")
        .last()
        .ffill()
    )
    metrics_util_varying = calculate_period_metrics(
        period="lifetime",
        gross_fee_data=fee_data,
        net_fee_data=net_fee_data,
        share_price_hourly=share_price_hourly,
        share_price_daily=share_price_daily,
        daily_returns=daily_returns,
        tvl=tvl,
        now_=now_,
        utilisation=utilisation_varying,
    )
    assert metrics_util_varying.avg_utilisation == pytest.approx(utilisation_varying.mean())


def test_apply_abnormal_value_checks_handles_pandas_na():
    """Regression test for pandas.NA values in numeric comparisons."""

    risk, notes, flags = apply_abnormal_value_checks(
        risk=VaultTechnicalRisk.negligible,
        notes="",
        flags=set(),
        current_nav=pd.NA,
        current_share_price=pd.NA,
        three_months_volatility=pd.NA,
    )

    assert risk == VaultTechnicalRisk.negligible
    assert notes == ""
    assert flags == set()

    risk, notes, flags = apply_abnormal_value_checks(
        risk=VaultTechnicalRisk.negligible,
        notes="",
        flags=set(),
        current_nav=100_000_000_001,
        current_share_price=1_000_001,
        three_months_volatility=10_001,
    )

    assert risk == VaultTechnicalRisk.blacklisted
    assert notes
    assert VaultFlag.abnormal_tvl in flags
    assert VaultFlag.abnormal_share_price in flags
    assert VaultFlag.abnormal_volatility in flags


def test_vault_charts(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
):
    """Draw vault chart figures."""

    spec = VaultSpec.parse_string("43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883")
    display_vault_chart_and_tearsheet(
        spec,
        prices_df=price_df,
        vault_db=vault_db,
        render=False,
    )


def test_render_vault_sparkline(
    price_df: pd.DataFrame,
):
    """Render spark line chart."""

    spec = VaultSpec.parse_string("43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883")
    vault_prices_df = extract_vault_price_data(spec, price_df)
    fig = render_sparkline_simple(
        vault_prices_df,
        width=128,
        height=32,
    )
    png_data = export_sparkline_as_png(
        fig,
    )
    assert type(png_data) == bytes

    svg_data = export_sparkline_as_svg(
        fig,
    )
    assert type(svg_data) == bytes


@pytest.mark.skipif(os.environ.get("R2_SPARKLINE_BUCKET_NAME") is None, reason="R2_SPARKLINE_BUCKET_NAME not set")
def test_upload_vault_sparkline(
    price_df: pd.DataFrame,
):
    """Render spark line chart."""

    spec = VaultSpec.parse_string("43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883")
    vault_prices_df = extract_vault_price_data(spec, price_df)
    fig = render_sparkline_simple(
        vault_prices_df,
        width=128,
        height=32,
    )
    png_data = export_sparkline_as_png(fig)
    assert type(png_data) == bytes

    object_name = f"test-{spec.as_string_id()}.png"
    bucket_name = os.environ.get("R2_SPARKLINE_BUCKET_NAME")
    access_key_id = os.environ.get("R2_SPARKLINE_ACCESS_KEY_ID")
    secret_access_key = os.environ.get("R2_SPARKLINE_SECRET_ACCESS_KEY")
    endpoint_url = os.environ.get("R2_SPARKLINE_ENDPOINT_URL")

    from eth_defi.research.sparkline import upload_to_r2_compressed

    upload_to_r2_compressed(
        payload=png_data,
        bucket_name=bucket_name,
        object_name=object_name,
        endpoint_url=endpoint_url,
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
        content_type="image/png",
    )


def test_vault_benchmark(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
):
    """Draw the vault chart benchmark chart.

    - Only 1 vault to benchmark
    """

    spec = VaultSpec.parse_string("43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883")
    fig, df = visualise_vault_return_benchmark(
        [spec],
        prices_df=price_df,
        vault_db=vault_db,
    )
    assert isinstance(fig, Figure)
    assert isinstance(df, pd.DataFrame)


def test_export_lifetime_metrics(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
):
    """Export lifetime metrics for the frontend"""

    metrics = calculate_lifetime_metrics(
        price_df,
        vault_db,
    )
    rows = [export_lifetime_row(r) for _, r in metrics.iterrows()]
    # Ensure everything is JSON serializable
    json.dumps(rows)

    r = rows[0]
    assert r["name"] == "Clearstar USDC.e"
    assert r["chain"] == "Hemi"

    # Lending statistics fields should be present in exported data
    # Values may be None if not available in test data
    assert "available_liquidity" in r
    assert "utilisation" in r
    assert "vault_poll_frequency" in r
    # Verify they serialize to JSON properly (None becomes null)
    assert r["available_liquidity"] is None or isinstance(r["available_liquidity"], (int, float))
    assert r["utilisation"] is None or isinstance(r["utilisation"], (int, float))

    assert {pm["period"] for pm in r["period_results"]} == {"1W", "1M", "3M", "6M", "1Y", "lifetime"}
    assert all("k_ratio" in pm for pm in r["period_results"])
    observations = price_df.loc[price_df["id"] == r["id"], "share_price"].sort_index()
    daily_prices, _ = prepare_daily_share_price_series(observations)
    lifetime = next(pm for pm in r["period_results"] if pm["period"] == "lifetime")
    assert lifetime["k_ratio"] == pytest.approx(calculate_k_ratio(daily_prices))
    json.dumps(rows, allow_nan=False)


def test_calculate_lifetime_metrics_exports_share_price_source(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Adapter price-source metadata reaches the DataFrame and JSON export."""

    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[spec])
    vault_row["_share_price_source"] = PriceSource.smart_contract_state

    metrics = calculate_lifetime_metrics(
        price_df.loc[price_df["id"] == vault_id],
        {spec: vault_row},
    )

    assert metrics.iloc[0]["share_price_source"] == "smart-contract-state"
    assert export_lifetime_row(metrics.iloc[0])["share_price_source"] == "smart-contract-state"


def test_calculate_lifetime_metrics_exports_strategy_tags_to_json(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
) -> None:
    """Persisted strategy tags survive lifetime calculation and JSON export."""

    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[spec])
    vault_row["_strategy_tags"] = {StrategyTag.lending, StrategyTag.algorithmic_trading}

    metrics = calculate_lifetime_metrics(
        price_df.loc[price_df["id"] == vault_id],
        {spec: vault_row},
    )

    assert metrics.iloc[0]["strategy_tags"] == ["algorithmic_trading", "lending"]
    exported = export_lifetime_row(metrics.iloc[0])
    encoded = json.dumps(exported)
    decoded = json.loads(encoded)

    assert decoded["strategy_tags"] == ["algorithmic_trading", "lending"]


@pytest.mark.parametrize(
    ("minimum_deposit", "decimals", "expected_raw", "minimum_redemption", "expected_deposit", "expected_redemption"),
    [
        (Decimal("12.5"), 6, "12500000", Decimal(0), 12.5, 0.0),
        (Decimal(0), 6, "0", None, 0.0, None),
        (Decimal(0), None, "0", None, 0.0, None),
        (None, 6, None, None, None, None),
        (Decimal("1123.000000000000000001"), 18, "1123000000000000000001", None, 1123.0, None),
        (Decimal("12.5"), None, None, None, 12.5, None),
        (Decimal("0.0000001"), 6, None, None, 1e-7, None),
    ],
)
def test_calculate_lifetime_metrics_exports_vault_minimums(
    vault_db: VaultDatabase,
    price_df: pd.DataFrame,
    minimum_deposit: Decimal | None,
    decimals: int | None,
    expected_raw: str | None,
    minimum_redemption: Decimal | None,
    expected_deposit: float | None,
    expected_redemption: float | None,
) -> None:
    """Export exact raw amounts even when the JSON display number rounds."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec = VaultSpec.parse_string(vault_id)
    vault_row = dict(vault_db.rows[spec])
    stored_manager = {"can_deposit": True, "can_redeem": True, "deposit_flow": "synchronous", "redemption_flow": "synchronous"}
    vault_row["_deposit_manager"] = stored_manager
    vault_row["_denomination_token"] = (vault_row.get("_denomination_token") or {}) | {"decimals": decimals}
    vault_row.pop("_minimum_deposit", None)
    vault_row.pop("_minimum_redemption", None)
    if minimum_deposit is not None:
        vault_row["_minimum_deposit"] = minimum_deposit
    if minimum_redemption is not None:
        vault_row["_minimum_redemption"] = minimum_redemption
    vault_prices = price_df.loc[price_df["id"] == vault_id]

    metrics = calculate_lifetime_metrics(vault_prices, {spec: vault_row})
    row = metrics.iloc[0]
    exported = json.loads(json.dumps(export_lifetime_row(row), allow_nan=False))

    assert row["minimum_deposit"] == minimum_deposit
    assert row["minimum_redemption"] == minimum_redemption
    assert row["deposit_manager"]["min_deposit"] == minimum_deposit
    assert exported["minimum_deposit"] == pytest.approx(expected_deposit)
    assert exported["minimum_deposit_raw"] == expected_raw
    assert exported["minimum_redemption"] == pytest.approx(expected_redemption)
    assert exported["deposit_manager"]["min_deposit"] == pytest.approx(expected_deposit)
    assert exported["deposit_manager"]["min_deposit_raw"] == expected_raw
    assert "min_deposit" not in stored_manager
    assert "min_deposit_raw" not in stored_manager


def test_export_lifetime_row_nat_serialization():
    """Test that NaT values are properly serialized as None/null, not the string "NaT".

    This is a regression test for a bug where pd.NaT values were being converted
    to the string "NaT" instead of null in JSON output.
    """
    # Create a test DataFrame with NaT values in various columns
    # We need to explicitly set dtypes to force pandas to convert None to NaT
    test_data = {
        "name": ["Test Vault"],
        "chain": ["test-chain"],
        "current_nav": [1000.0],
        "lockup": [None],
        "one_month_start": [None],
        "one_month_end": [None],
        "three_months_start": [None],
        "three_months_end": [None],
        "cagr": [0.05],
        "event_count": [100],
    }

    df = pd.DataFrame(test_data)
    # Force datetime columns to datetime64[ns] dtype, which converts None to NaT
    df["one_month_start"] = pd.to_datetime(df["one_month_start"])
    df["one_month_end"] = pd.to_datetime(df["one_month_end"])
    df["three_months_start"] = pd.to_datetime(df["three_months_start"])
    df["three_months_end"] = pd.to_datetime(df["three_months_end"])
    # Force lockup to float, which also converts None to NaT in this context
    df["lockup"] = df["lockup"].astype("float64")

    row = df.iloc[0]

    # Verify that pandas has converted None to NaT for datetime fields
    # (this is the precondition that caused the bug)
    row_dict = row.to_dict()
    assert row_dict["one_month_start"] is pd.NaT
    # For numeric columns, None becomes NaN which also gets represented as NaT in to_dict()
    assert pd.isna(row_dict["lockup"])

    # Export the row
    result = export_lifetime_row(row)

    # Verify the result is JSON serializable
    json_str = json.dumps(result)

    # Parse it back to verify the actual values
    parsed = json.loads(json_str)

    # These fields should be null in JSON, NOT the string "NaT"
    assert parsed["lockup"] is None, f"lockup should be null, got {parsed['lockup']!r}"
    assert parsed["one_month_start"] is None, f"one_month_start should be null, got {parsed['one_month_start']!r}"
    assert parsed["one_month_end"] is None, f"one_month_end should be null, got {parsed['one_month_end']!r}"
    assert parsed["three_months_start"] is None, f"three_months_start should be null, got {parsed['three_months_start']!r}"
    assert parsed["three_months_end"] is None, f"three_months_end should be null, got {parsed['three_months_end']!r}"

    # Verify that the JSON string does not contain the literal string "NaT"
    assert '"NaT"' not in json_str, f"JSON output should not contain the string 'NaT', but got: {json_str}"

    # Verify other fields are still properly serialized
    assert parsed["name"] == "Test Vault"
    assert parsed["current_nav"] == 1000.0


def test_export_lifetime_row_preserves_flow_fees_without_annual_fees() -> None:
    """Export deposit and withdrawal fees even when annual fees are unknown."""

    row = pd.Series(
        {
            "name": "Test Vault",
            "mgmt_fee": None,
            "perf_fee": None,
            "deposit_fee": 0.01,
            "withdraw_fee": 0.02,
        }
    )

    result = export_lifetime_row(row)

    assert result["management_fee"] is None
    assert result["performance_fee"] is None
    assert result["deposit_fee"] == 0.01
    assert result["withdraw_fee"] == 0.02


def test_export_lifetime_row_converts_nested_decimals_to_strict_json_floats() -> None:
    """Export Decimal-based vault metadata as strict JSON numeric values."""
    row = pd.Series(
        {
            "deposit_fee": Decimal("0.015"),
            "withdraw_fee": Decimal("NaN"),
            "deposit_manager": {
                "min_deposit": Decimal("12.50"),
                "fee_tiers": [Decimal("0.001"), Decimal("Infinity")],
            },
        }
    )

    result = export_lifetime_row(row)

    assert result["deposit_fee"] == pytest.approx(0.015)
    assert isinstance(result["deposit_fee"], float)
    assert result["withdraw_fee"] is None
    assert result["deposit_manager"] == {
        "min_deposit": 12.5,
        "fee_tiers": [0.001, None],
    }
    json.dumps(result, allow_nan=False)


def _build_regularisation_frame(first_vault_has_gap: bool) -> pd.DataFrame:
    """Build a small multi-vault frame covering the daily regularisation cases.

    - Vault ``0xa`` sorts first. It either skips a calendar day or not, which
      decides the concatenated dtype of NumPy bool columns in pandas.
    - Vault ``0xb`` has two rows on one day, an Arrow null and an Arrow IEEE
      ``NaN`` in ``total_assets``, a sparse flow value and a calendar gap.
    - Vault ``0xc`` has a single row.
    """
    first_vault_times = ["2026-01-01 01:00", "2026-01-03 01:00"] if first_vault_has_gap else ["2026-01-01 01:00", "2026-01-02 01:00"]
    times = pd.to_datetime([*first_vault_times, "2026-01-01 03:00", "2026-01-01 09:00", "2026-01-02 05:00", "2026-01-04 05:00", "2026-01-02 12:00"]).as_unit("ms")
    return pd.DataFrame(
        {
            "id": ["1-0xa", "1-0xa", "1-0xb", "1-0xb", "1-0xb", "1-0xb", "1-0xc"],
            "chain": pd.array([1] * 7, dtype="uint32[pyarrow]"),
            "address": ["0xa", "0xa", "0xb", "0xb", "0xb", "0xb", "0xc"],
            "share_price": [1.0, 1.1, 2.0, 2.1, np.nan, 2.3, 5.0],
            # Arrow keeps an IEEE NaN distinct from a null; pandas' resample
            # treats the two differently, which the array path must reproduce.
            "total_assets": pd.arrays.ArrowExtensionArray(pa.array([10.0, 11.0, 20.0, float("nan"), None, 23.0, 50.0], from_pandas=False)),
            "total_supply": [10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0],
            "event_count": np.array([1, 2, 1, 2, 3, 4, 1], dtype="int64"),
            "daily_deposit_usd": pd.array([None, None, 5.0, None, None, 7.0, None], dtype="double[pyarrow]"),
            "vault_poll_frequency": pd.array(["hourly", None, "daily", "daily", None, "daily", None], dtype="string"),
        },
        index=pd.DatetimeIndex(times, name="timestamp"),
    )


@pytest.mark.parametrize("first_vault_has_gap", [True, False])
def test_daily_regularisation_arrays_match_per_vault_reference(first_vault_has_gap: bool) -> None:
    """The whole-frame daily regularisation reproduces the per-vault pandas loop exactly.

    Both orders matter: pandas concatenates a bool column with float64
    vault results to float64 or object depending on the first vault.
    """
    frame = _build_regularisation_frame(first_vault_has_gap)
    assert vault_metrics._can_regularise_daily_with_arrays(frame)

    expected = vault_metrics._regularise_daily_per_vault(frame, "returns_1h", sparse_daily_input=False)
    actual = vault_metrics._regularise_daily_with_arrays(frame, "returns_1h")

    pd.testing.assert_frame_equal(actual, expected, check_exact=True)


def test_period_metrics_start_at_first_duplicate_timestamp() -> None:
    """Several observations sharing the start timestamp all belong to the period."""
    index = pd.DatetimeIndex(pd.to_datetime(["2026-01-01", "2026-01-01", "2026-01-10", "2026-01-20"]))
    share_price = pd.Series([1.0, 1.5, 1.6, 2.0], index=index)
    daily_prices, daily_returns = prepare_daily_share_price_series(share_price)
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0, performance=0, deposit=0, withdraw=0)

    result = calculate_period_metrics(
        period="lifetime",
        gross_fee_data=fees,
        net_fee_data=fees,
        share_price_hourly=share_price,
        share_price_daily=daily_prices,
        daily_returns=daily_returns,
        tvl=pd.Series([100.0, 110.0, 120.0, 130.0], index=index),
        now_=index[-1],
    )

    assert result.error_reason is None
    assert result.raw_samples == 4
    assert result.share_price_start == 1.0
    assert result.returns_gross == pytest.approx(1.0)
    assert result.tvl_start == 100.0
    assert result.tvl_low == 100.0
    assert result.tvl_high == 130.0


def test_calculate_vault_record_sorts_rows_by_time(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Shuffled price rows give the same period metrics as time-ordered rows."""
    vault_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec = VaultSpec.parse_string(vault_id)
    rows = price_df.loc[price_df["id"] == vault_id]
    metadata = {spec: dict(vault_db.rows[spec])}
    vault_metrics.slugify_vaults(metadata)

    # Keep the last row last: values such as the current TVL come from the
    # last row in source order, as they always have.
    rng = np.random.default_rng(1)
    shuffled = pd.concat([rows.iloc[:-1].iloc[rng.permutation(len(rows) - 1)], rows.iloc[-1:]])

    ordered = vault_metrics.calculate_vault_record(rows, metadata, vault_id=vault_id)
    reordered = vault_metrics.calculate_vault_record(shuffled, metadata, vault_id=vault_id)

    assert reordered["period_results"] == ordered["period_results"]
    assert reordered["current_nav"] == ordered["current_nav"]
    assert reordered["first_updated_block"] == ordered["first_updated_block"]
    assert reordered["last_updated_block"] == ordered["last_updated_block"]


def test_prepare_daily_share_price_series_ignores_rows_without_timestamp() -> None:
    """A row without a timestamp is ignored, as pandas resample() ignored it."""
    prices = pd.Series([1.0, 2.0, 3.0], index=pd.DatetimeIndex(["2024-01-01", None, "2024-01-03"]))

    daily_prices, _daily_returns = prepare_daily_share_price_series(prices)

    assert daily_prices.tolist() == [1.0, 1.0, 3.0]


def test_period_metrics_reject_unsorted_or_missing_timestamps() -> None:
    """Unsorted or NaT observation timestamps fail instead of giving wrong metrics."""
    index = pd.date_range("2024-01-01", periods=60, freq="D")
    prices = pd.Series(np.linspace(1, 2, 60), index=index)
    daily_prices, daily_returns = prepare_daily_share_price_series(prices)
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0, performance=0, deposit=0, withdraw=0)
    unsorted = prices.iloc[[0, 2, 1, *range(3, 60)]]
    missing_time = pd.Series(prices.to_numpy(), index=pd.DatetimeIndex([*index[:30], pd.NaT, *index[31:]]))

    for observations in (unsorted, missing_time):
        with pytest.raises(ValueError, match="sorted by time without NaT"):
            calculate_period_metrics("1M", fees, fees, observations, daily_prices, daily_returns, observations, index[-1])


def test_period_metrics_daily_window_starts_at_first_duplicate_day() -> None:
    """A duplicated daily label at the period start belongs to the daily window."""
    index = pd.date_range("2024-01-01", periods=40, freq="D")
    observations = pd.Series(np.linspace(1, 2, 40), index=index)
    daily_prices = pd.Series([0.5, *np.linspace(1, 2, 40)], index=pd.DatetimeIndex([index[0], *index]))
    fees = FeeData(fee_mode=VaultFeeMode.feeless, management=0, performance=0, deposit=0, withdraw=0)

    result = calculate_period_metrics(
        "lifetime",
        fees,
        fees,
        observations,
        daily_prices,
        daily_prices.pct_change(fill_method=None),
        observations,
        index[-1],
    )

    assert result.daily_samples == 41


@pytest.mark.parametrize("already_slugged", [False, True])
def test_calculate_lifetime_metrics_skips_vault_without_usable_share_price(vault_db: VaultDatabase, price_df: pd.DataFrame, *, already_slugged: bool) -> None:
    """Skip an unusable vault while exporting a healthy one from mixed metadata.

    Exercise both fresh metadata and a batch whose first vault already has a
    public URL, independently of the order in which other tests have run.

    :param vault_db: Isolated metadata snapshot.
    :param price_df: Historical observations for the snapshot vaults.
    :param already_slugged: Whether only the first row has been exported before.
    :return: None after checking the surviving vault identity.
    """
    vault_ids = sorted(price_df["id"].unique())[:2]
    broken_id, healthy_id = vault_ids
    prices = price_df.loc[price_df["id"].isin(vault_ids)].copy()
    prices.loc[prices["id"] == broken_id, "share_price"] = np.nan
    metadata = {spec: dict(row) for spec, row in vault_db.rows.items() if spec.as_string_id() in vault_ids}
    if already_slugged:
        first_spec = next(iter(metadata))
        vault_metrics.slugify_vaults({first_spec: metadata[first_spec]})

    metrics = calculate_lifetime_metrics(prices, metadata)

    assert metrics["id"].tolist() == [healthy_id]


def test_slugify_vaults_preserves_existing_urls_and_reserves_their_names(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Fill mixed metadata without renaming public URLs or duplicating slugs.

    An older newly encountered vault may share the name of an already published
    vault. Keep the published URL and assign the next available suffix.

    :param vault_db: Isolated metadata snapshot.
    :param price_df: Snapshot identifying two representative vaults.
    :return: None after checking stable URLs and complete protocol slugs.
    """
    specs = [VaultSpec.parse_string(value) for value in sorted(price_df["id"].unique())[:2]]
    existing, new = (dict(vault_db.rows[spec]) for spec in specs)
    existing.update({"Name": "Shared vault", "vault_slug": "shared-vault", "protocol_slug": "published-protocol"})
    new.update({"Name": "Shared vault", "Protocol": "Morpho"})
    new.pop("vault_slug", None)
    new.pop("protocol_slug", None)
    metadata = dict(zip(specs, (existing, new), strict=True))

    vault_metrics.slugify_vaults(metadata)

    assert existing["vault_slug"] == "shared-vault"
    assert existing["protocol_slug"] == "published-protocol"
    assert new["vault_slug"] == "shared-vault-2"
    assert new["protocol_slug"] == "morpho"
    assert vault_metrics.slugify_vaults(metadata) is None


@pytest.mark.parametrize("reviewed", [True, False])
def test_veranta_scanner_descriptions_reach_individual_vault_export(vault_db: VaultDatabase, price_df: pd.DataFrame, monkeypatch: pytest.MonkeyPatch, reviewed: bool) -> None:
    """Carry real adapter copy through the scanner, metrics and public JSON.

    Keep contract reads deterministic while exercising the production text
    path. This catches the original gap where only protocol metadata had copy.
    Historical price fixture rows supply id, chain, timestamp, share_price and
    total_assets inputs for the metrics calculation.

    :param vault_db: Existing sample detection and catalogue metadata.
    :param price_df: Historical price DataFrame with the scanner price schema.
    :param monkeypatch: Replace network reads without replacing text accessors.
    :param reviewed: Whether the manager implementation has verified fee paths.
    :return: None after checking both website-facing description fields.
    """
    source_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    source = VaultSpec.parse_string(source_id)
    spec = VaultSpec(8453, VERANTA_VAULT_ADDRESS)
    detection = replace(vault_db.rows[source]["_detection_data"], chain=8453, address=spec.vault_address, features={ERC4626Feature.veranta_like})
    web3 = Mock()
    web3.eth.chain_id = 8453
    manager_impl = "f0207407beb82902186321e3dd84a7050add275a" if reviewed else "11" * 20
    web3.eth.get_storage_at.side_effect = lambda address, *args, **kwargs: bytes.fromhex("00" * 12 + (manager_impl if address.lower() == VERANTA_VAULT_MANAGER_ADDRESS else "e79184763b27fa8bb0eb2d6af1f0123d43af0e89"))
    vault = VerantaVault(web3, spec, features=detection.features, default_block_identifier=123)
    contract = Mock()
    contract.functions.vaultManager.return_value.call.return_value = VERANTA_VAULT_MANAGER_ADDRESS
    contract.functions.feesOn.return_value.call.return_value = True
    contract.functions.balancingFee.return_value.call.return_value = 0
    contract.functions.collateralHealthFee.return_value.call.return_value = 1500
    vault.__dict__["vault_contract"] = contract
    for key, symbol, name in (("share_token", "avUSDC", "Avantis USDC Vault"), ("denomination_token", "USDC", "USD Coin")):
        token = Mock(symbol=symbol)
        token.name = name
        token.export.return_value = {"symbol": symbol, "name": name, "address": spec.vault_address, "decimals": 6, "chain_id": 8453}
        vault.__dict__[key] = token
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *args, **kwargs: vault)
    monkeypatch.setattr(vault, "fetch_total_assets", lambda *args: Decimal(100))
    monkeypatch.setattr(vault, "fetch_total_supply", lambda *args: Decimal(100))
    monkeypatch.setattr(vault, "fetch_deposit_open", lambda: None)
    monkeypatch.setattr(vault, "get_flags", lambda: set())
    row = scan_module.create_vault_scan_record(web3, detection, 123, token_cache=None)
    metadata = VERANTA_VAULT_METADATA[8453, VERANTA_VAULT_ADDRESS]
    assert row["_description"] == metadata.description
    assert row["_short_description"] == metadata.short_description
    assert row["Name"] == "Avantis USDC Vault"
    prices = price_df.loc[price_df["id"] == source_id].copy()
    prices["id"] = spec.as_string_id()
    prices["chain"] = 8453
    metrics = calculate_lifetime_metrics(prices, {spec: row})
    exported = json.loads(json.dumps(export_lifetime_row(metrics.iloc[0])))
    assert exported["description"] == metadata.description
    assert exported["short_description"] == metadata.short_description
    assert "\n\n#### Payouts and withdrawals\n\n" in exported["description"]
    assert exported["vault_slug"] == "veranta-usdc-vault"
    assert exported["fee_mode"] == "externalised"
    assert exported["gross_fees"]["management"] == (0.0 if reviewed else None)
    assert exported["gross_fees"]["performance"] == (0.0 if reviewed else None)
    assert exported["gross_fees"]["withdraw"] == pytest.approx(0.005)
    if reviewed:
        assert exported["net_fees"]["performance"] == 0.0
        # Only the explicit withdrawal charge affects the measured return.
        assert exported["lifetime_return_net"] == pytest.approx((1 + exported["lifetime_return"]) * (1 - 0.005) - 1)
    else:
        assert exported["lifetime_return_net"] is None


@pytest.mark.parametrize("publication_age_days, expected_stale", [(1, False), (30, True)])
def test_buoy_nav_provenance_and_null_flows(vault_db: VaultDatabase, price_df: pd.DataFrame, monkeypatch: pytest.MonkeyPatch, publication_age_days: int, expected_stale: bool) -> None:
    """Retain published values but exclude stale Buoy returns from rankings.

    Reuse genuine price/metadata fixture shapes while changing only the
    protocol identity and source publication time. Unsupported Router flows
    must remain unknown despite complete supply/asset snapshots.

    :param vault_db: Sample metadata database.
    :param price_df: Sample historical observations.
    :param monkeypatch: Freeze the export horizon.
    :param publication_age_days: Age of the cached NAV publication.
    :param expected_stale: Expected freshness policy result.
    """
    source_id = "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"
    source = VaultSpec.parse_string(source_id)
    metadata = dict(vault_db.rows[source])
    metadata["_detection_data"] = replace(metadata["_detection_data"], features={ERC4626Feature.buoy_like})
    metadata["Protocol"] = "Buoy"
    metadata["protocol_slug"] = "buoy"
    frame = price_df.loc[price_df["id"] == source_id].copy()
    horizon = frame.index.max()
    publication = horizon - pd.Timedelta(days=publication_age_days)
    frame["nav_timestamp"] = np.minimum(frame.index.to_numpy(), publication.to_datetime64())
    monkeypatch.setattr(vault_metrics, "native_datetime_utc_now", lambda: horizon.to_pydatetime())
    record = calculate_lifetime_metrics(frame, {source: metadata}).iloc[0]
    exported = export_lifetime_row(record)
    assert record["nav_stale"] == expected_stale
    assert pd.Timestamp(exported["nav_timestamp"]) == publication
    assert record["nav_age_seconds"] == publication_age_days * 86400
    for period in record["period_results"]:
        assert period.flow_value is None
        assert period.deposit_value is None
        assert period.redeem_value is None
        if expected_stale:
            assert period.error_reason == "Published NAV is stale or its publication time is unknown"
    if expected_stale:
        assert record["cagr"] is None
        assert record["last_share_price"] is not None


@pytest.mark.parametrize("tvl", [499, 500])
def test_buoy_raw_nav_survives_cleaning_resampling_and_metrics(vault_db: VaultDatabase, price_df: pd.DataFrame, monkeypatch: pytest.MonkeyPatch, tvl: int) -> None:
    """Keep the source publication through the actual raw-to-public pipeline.

    Sparse polls reuse an old NAV before a final publication. Hourly filling
    must carry the old publication time, and current exports must use the new
    one. Legacy rows without the new field retain an unknown publication.

    :param vault_db: Production-shaped metadata fixture.
    :param price_df: Cleaned price fixture used to seed canonical raw fields.
    :param monkeypatch: Freeze the metrics horizon.
    :param tvl: Source TVL at or immediately below the Buoy threshold.
    :return: None after provenance and freshness assertions.
    """
    source = VaultSpec.parse_string("43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f")
    metadata = dict(vault_db.rows[source])
    metadata["_detection_data"] = replace(metadata["_detection_data"], features={ERC4626Feature.buoy_like})
    metadata["Protocol"] = "Buoy"
    frame = price_df.loc[price_df["id"] == source.as_string_id()].copy()
    # The cleaner expects raw observations with timestamp as a column. Keep
    # the existing fixture's genuine economic inputs and sparse sampling.
    frame = frame.iloc[::24].copy()
    frame["total_assets"] = float(tvl)
    frame["chain"] = source.chain_id
    frame["address"] = source.vault_address
    frame["timestamp"] = frame.index
    old_nav = frame.index.min() - pd.Timedelta(days=30)
    frame["nav_timestamp"] = old_nav
    frame.loc[frame.index[-1], "nav_timestamp"] = frame.index[-1]
    cleaned = process_raw_vault_scan_data({source: metadata}, frame, logger=lambda _: None)
    assert not cleaned.empty
    assert cleaned["tvl_filtering_mask"].eq(tvl < 500).all()
    filled = forward_fill_vault(cleaned)
    assert len(filled) > len(cleaned)
    assert (filled.iloc[:-1]["nav_timestamp"] == old_nav).all()
    assert filled.iloc[-1]["nav_timestamp"] == cleaned.index[-1]
    horizon = cleaned.index[-1].to_pydatetime()
    monkeypatch.setattr(vault_metrics, "native_datetime_utc_now", lambda: horizon)
    record = calculate_lifetime_metrics(filled, {source: metadata}).iloc[0]
    assert not record["nav_stale"]
    assert record["nav_age_seconds"] == 0
    assert pd.Timestamp(export_lifetime_row(record)["nav_timestamp"]) == cleaned.index[-1]
    legacy = process_raw_vault_scan_data({source: metadata}, frame.drop(columns="nav_timestamp"), logger=lambda _: None)
    assert legacy["nav_timestamp"].isna().all()


def test_buoy_rankings_use_five_hundred_dollar_threshold() -> None:
    """Rank small funded Buoy vaults while retaining normal and freshness filters.

    Exercise all four ranking cohorts at and below the inclusive threshold.
    A stale valuation, a blacklist and another protocol remain excluded.

    :return: None after checking cohort eligibility and unchanged defaults.
    """
    periods = [PeriodMetrics(period="1W", cagr_net=0.10, tvl_end=tvl) for tvl in (500, 499, 500, 500, 500)]
    periods[2].error_reason = "Published NAV is stale or its publication time is unknown"
    frame = pd.DataFrame({"chain": ["HyperEVM"] * 5, "protocol_slug": ["buoy"] * 4 + ["morpho"], "curator_slug": ["leader"] * 5, "risk": [None, None, None, VaultTechnicalRisk.blacklisted, None], "period_results": [[period] for period in periods]})
    vault_metrics.calculate_vault_rankings(frame)
    assert (periods[0].ranking_overall, periods[0].ranking_chain, periods[0].ranking_protocol, periods[0].ranking_curator) == (1, 1, 1, 1)
    for period in periods[1:4]:
        assert period.ranking_overall is period.ranking_chain is period.ranking_protocol is period.ranking_curator is None
    assert periods[4].ranking_overall is periods[4].ranking_chain is periods[4].ranking_protocol is None
    assert periods[4].ranking_curator == 1


@pytest.mark.parametrize("legacy", [False, True])
def test_buoy_protocol_fee_component_survives_json_export(vault_db: VaultDatabase, price_df: pd.DataFrame, legacy: bool) -> None:
    """Retain the included referral component through fee normalisation and JSON.

    Exercise both typed scanner fees and the legacy column fallback. A 1%
    protocol component sits inside the 10% performance fee; investor net
    returns must not deduct either internalised fee again.

    :param vault_db: Production-shaped metadata fixture.
    :param price_df: Price history used to exercise real metrics and export.
    :param legacy: Whether to use the legacy scalar fee columns.
    :return: None after checking all existing public fee fields.
    """
    spec = VaultSpec.parse_string("43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f")
    metadata = dict(vault_db.rows[spec])
    metadata["Protocol"] = "Buoy"
    metadata["_detection_data"] = replace(metadata["_detection_data"], features={ERC4626Feature.buoy_like})
    metadata["_fees"] = FeeData(VaultFeeMode.internalised_minting, 0.0, 0.1, 0.0, 0.0, protocol=0.01)
    if legacy:
        metadata.pop("_fees")
        metadata.update({"Mgmt fee": 0.0, "Perf fee": 0.1, "Deposit fee": 0.0, "Withdrawal fee": 0.0, "Protocol fee": 0.01})
    prices = price_df.loc[price_df["id"] == spec.as_string_id()].copy()
    exported = export_lifetime_row(calculate_lifetime_metrics(prices, {spec: metadata}).iloc[0])
    assert exported["gross_fees"]["protocol"] == 0.01
    assert exported["gross_fees"]["performance"] == exported["performance_fee"] == 0.1
    assert exported["fee_internalised"] is True
    assert exported["net_fees"]["protocol"] == exported["net_fees"]["performance"] == 0.0
    for field in ("management_fee", "performance_fee", "deposit_fee", "withdraw_fee", "fee_mode", "fee_internalised", "fee_label"):
        assert exported[field] is not None
    assert all(value is not None for value in exported["gross_fees"].values())
    assert all(value is not None for value in exported["net_fees"].values())


def test_export_redemption_request_observation(vault_db: VaultDatabase, price_df: pd.DataFrame) -> None:
    """Keep the request clock and epoch rule without claiming a settlement bound."""
    source_id = "43111-0x05c2e246156d37b39a825a25dd08d5589e3fd883"
    spec = VaultSpec.parse_string(source_id)
    row = dict(vault_db.rows[spec])
    row["_withdrawal_period"] = WithdrawalPeriod(
        min_period=datetime.timedelta(hours=6),
        max_period=datetime.timedelta(hours=18),
        delay_type=WithdrawalDelayType.delay,
        estimated_settlement=datetime.timedelta(days=2),
    )
    clock = {
        "status": "closed",
        "block_number": 56688126,
        "observed_at": "2026-11-13T00:00:00Z",
        "nominal_epoch_seconds": 259200,
        "unlock_epochs_min": 1,
        "unlock_epochs_max": 3,
    }
    row["_redemption_request_observation"] = clock
    row["_redemption_next_open"] = None
    metrics = calculate_lifetime_metrics(price_df.loc[price_df["id"] == source_id], {spec: row})
    exported = export_lifetime_row(metrics.iloc[0])
    assert exported["redemption_request_observation"] == clock
    assert exported["redemption_next_open"] is None
    assert exported["min_withdrawal_period"] is None
    assert exported["max_withdrawal_period"] is None
    assert exported["lockup"] is None
    assert exported["withdrawal_delay_type"] is None
    assert exported["estimated_settlement"] == 172800
    display = vault_metrics.format_lifetime_table(metrics, drop_blacklisted=False).iloc[0]
    assert display["Redemption request status"] == "closed (2026-11-13T00:00:00Z)"
    assert display["Withdrawal unlock epochs"] == "1–3"


@pytest.mark.parametrize(("age", "stale"), [(4200, False), (4201, True)], ids=["freshness-boundary", "expired"])
def test_shift_metrics_export_classification_and_quote_age(vault_db: VaultDatabase, price_df: pd.DataFrame, monkeypatch: pytest.MonkeyPatch, *, age: int, stale: bool) -> None:
    """Export Shift availability and publication age without suppressing returns."""
    source = VaultSpec.parse_string("43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f")
    spec = VaultSpec(42161, "0x956bdd9c18b786b082fd50c52722d254f0cb6964")
    metadata = dict(vault_db.rows[source])
    metadata.update(
        {
            "Protocol": "Shift",
            "Address": spec.vault_address,
            "Name": "Shift ltLLP",
            "_detection_data": replace(metadata["_detection_data"], chain=spec.chain_id, address=spec.vault_address, features={ERC4626Feature.shift_like}),
            "_flags": set(),
            "_shift_nav_freshness_seconds": 4200,
            "_deposit_permission": "permissionless",
            "_whitelist_notes": ShiftVault.whitelist_notes,
            "_deposit_manager": {"can_deposit": False, "can_redeem": False},
            "_deposit_closed_reason": None,
            "_redemption_closed_reason": None,
            "_deposits_open": None,
        }
    )
    frame = price_df.loc[price_df["id"] == source.as_string_id()].iloc[::24].copy()
    frame["id"] = spec.as_string_id()
    frame["chain"] = spec.chain_id
    frame["address"] = spec.vault_address
    frame["timestamp"] = frame.index
    horizon = frame.index[-1]
    publication = horizon - pd.Timedelta(seconds=age)
    frame["nav_timestamp"] = np.minimum(frame.index.to_numpy(), publication.to_datetime64())

    cleaned = process_raw_vault_scan_data({spec: metadata}, frame, logger=lambda _: None)
    filled = forward_fill_vault(cleaned)
    monkeypatch.setattr(vault_metrics, "native_datetime_utc_now", lambda: horizon.to_pydatetime())
    record = calculate_lifetime_metrics(filled, {spec: metadata}).iloc[0]
    exported = export_lifetime_row(record)
    assert record["nav_stale"] == stale
    assert record["nav_age_seconds"] == age
    assert pd.Timestamp(exported["nav_timestamp"]) == publication
    assert record["cagr"] is not None
    assert "tokenised_fund" not in exported["flags"]
    assert exported["deposit_permission"] == "permissionless"
    assert exported["whitelist"] == {"status": "permissionless", "notes": ShiftVault.whitelist_notes}
    assert exported["deposit_manager"] == {"can_deposit": False, "can_redeem": False, "deposit_permission": "permissionless", "min_deposit": None, "min_deposit_raw": None}
    assert exported["deposit_closed_reason"] is None
    assert exported["redemption_closed_reason"] is None
