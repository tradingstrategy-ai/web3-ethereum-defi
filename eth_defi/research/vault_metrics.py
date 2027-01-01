"""Vault metrics calculations.

- Calculate various performance reports and charts for vaults.
- `For performance stats see FFN <https://pmorissette.github.io/ffn/quick.html>`__.
"""

import datetime
import logging
import math
import warnings
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass, is_dataclass
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Literal, NotRequired, TypeAlias, TypedDict

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from ffn.core import PerformanceStats, calc_stats
from ffn.utils import fmtn, fmtp
from plotly.graph_objects import Figure
from plotly.subplots import make_subplots
from slugify import slugify
from tqdm_loggable.auto import tqdm

from eth_defi.chain import get_chain_name
from eth_defi.compat import native_datetime_utc_now
from eth_defi.core3.vault_protocol import Core3ExportRecord, Core3VaultSection, build_core3_vault_section
from eth_defi.erc_4626.classification import is_hardcoded_vault
from eth_defi.erc_4626.vault_protocol.buoy.constants import BUOY_MIN_TVL_USD
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.antarctic.constants import ANTARCTIC_BY_ADDRESS, ANTARCTIC_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.arcus.tags import get_strategy_tags as get_arcus_strategy_tags
from eth_defi.erc_4626.vault_protocol.infinit.cleaning import apply_period_gap_exclusions, mask_infinit_gap_returns, mask_infinit_source_gaps
from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_PROTOCOL_NAME, LAGOON_PROTOCOL_NAMES
from eth_defi.erc_4626.vault_protocol.morpho.flag_analytics import MorphoFlagAnalytics, analyze_morpho_flags
from eth_defi.erc_4626.vault_protocol.pear.constants import PEAR_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.tori.disclosures import append_tori_disclosure
from eth_defi.feed.stablecoin_rate import DenominationTokenRate, StablecoinRateFeeder
from eth_defi.perp_dex.export import PERP_DEX_ROW_COLUMNS, build_perp_dex_other_data
from eth_defi.research.k_ratio import MINIMUM_K_RATIO_OBSERVATIONS, calculate_k_ratio
from eth_defi.research.value_table import format_grouped_series_as_multi_column_grid
from eth_defi.research.wrangle_vault_prices import forward_fill_vault, sanitise_share_price_observations
from eth_defi.token import USDC_NATIVE_TOKEN, is_stablecoin_like, normalise_token_symbol
from eth_defi.vault.base import MAX_VAULT_PRICE_ROW_AGE, VaultSpec, WithdrawalPeriod
from eth_defi.vault.curator import get_curator_name, identify_curator, is_protocol_curator
from eth_defi.vault.deposit_redeem import VaultDepositPermission
from eth_defi.vault.fee import FeeData, VaultFeeMode, get_vault_fee_mode
from eth_defi.vault.flag import (
    ABNORMAL_SHARE_PRICE,
    ABNORMAL_TVL,
    ABNORMAL_VOLATILITY,
    BAD_FLAGS,
    NOT_IN_MORPHO_API,
    VaultFlag,
    get_notes,
    get_vault_special_flags,
    is_vault_rankable,
)
from eth_defi.vault.price_source import PriceSource
from eth_defi.vault.risk import VAULT_SPECIFIC_RISK, VaultTechnicalRisk, get_vault_risk
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase, VaultRow

if TYPE_CHECKING:
    from eth_defi.vault.curator_export import CuratorExportRecord

logger = logging.getLogger(__name__)

#: Cleaned-price columns not used by daily returns or lifetime metrics.
#: Select by exclusion so future price fields remain available by default.
UNUSED_METRIC_PRICE_COLUMNS = frozenset(
    {
        "errors",
        "max_deposit",
        "max_redeem",
        "redemption_open",
        "trading",
        "written_at",
        "epoch_reset",
        "hypercore_source",
        "hypercore_repair_status",
        "vault_settlement_at",
        "raw_share_price",
        "avg_assets_by_vault",
        "dynamic_tvl_threshold",
        "tvl_filtering_mask",
        "returns_1h",
        "name",
        "protocol",
        "performance_fee",
        "management_fee",
    }
)

#: Percent as the floating point.
#:
#: 0.01 = 1%
Percent: TypeAlias = float

#: Fee values as received from current and legacy vault metadata.
#:
#: The exported metadata normally uses floats, but cached database rows can
#: contain :class:`decimal.Decimal` values after JSON/YAML deserialisation.
FeeInput: TypeAlias = Percent | Decimal | Literal["-"] | None

Period: TypeAlias = Literal["1W", "1M", "3M", "6M", "1Y", "lifetime"]

#: USDC deposited at the first observed share price for all Pear return periods.
PEAR_EXAMPLE_DEPOSIT = 10_000.0

USDollarAmount: TypeAlias = float

#: Vaults with TVL above this are considered broken smart contracts
MAX_VALID_NAV: USDollarAmount = 100_000_000_000

#: Vaults with share price above this are considered broken smart contracts
MAX_VALID_SHARE_PRICE: USDollarAmount = 1_000_000

#: Vaults with annualised volatility above this are considered broken.
#: This catches low-TVL Hyperliquid vaults with one or few trades
#: that produce extreme volatility numbers.
MAX_VALID_VOLATILITY: Percent = 10_000

#: Minimum calendar duration required before reporting a Sharpe ratio.
#:
#: Short-lived vaults can show mechanically extreme annualised Sharpe ratios
#: because a few nearly identical price observations imply implausibly low
#: volatility. This is a data-quality floor, not a claim that two weeks is a
#: statistically sufficient track record.
MINIMUM_SHARPE_SAMPLE_DURATION = pd.Timedelta(days=14)

#: Lifetime CAGR requires a month of actual history. Fixed lookbacks require
#: their complete requested period; absolute returns remain available sooner.
MINIMUM_LIFETIME_CAGR_SAMPLE_DURATION = pd.Timedelta(days=30)

#: Two real observations establish an absolute return and a launch-day basis.
MINIMUM_RETURN_OBSERVATIONS = 2

#: The daily bundle may retain its initial observation and first day's close.
INITIAL_DAY_PRICE_OBSERVATIONS = 2

#: Minimum price observations required before reporting a Sharpe ratio.
#:
#: The duration floor alone does not reject a sparse series. Ten prices yield
#: nine returns, enough to avoid ranking a vault from only a handful of moves.
MINIMUM_SHARPE_PRICE_SAMPLES = 10

#: Human-readable note suffixes for vault scan cycles slower than active hourly scans.
VAULT_SCAN_CYCLE_NOTES = {
    "early": "The vault data might be updated infrequently because the vault has low TVL and is still in the initial sampling period.",
    "small_tvl": "The vault data might be updated infrequently because the vault TVL is below the active-vault threshold.",
    "peaked": "The vault data might be updated infrequently because the vault TVL has fallen substantially from its historical peak.",
    "faded": "The vault data might be updated infrequently because the vault has not reached sustained TVL traction.",
    "tiny_tvl": "The vault data might be updated infrequently because the vault current TVL is very small.",
}


@dataclass(slots=True)
class PeriodMetrics:
    """Tearsheet metrics for one period.

    :attr:`k_ratio` uses :func:`~eth_defi.research.k_ratio.calculate_k_ratio`
    with the 2013 scaling and 365 observations per year. Its wealth curve is
    the same daily share-price curve used for drawdown, including its first
    price and forward-filled days. It retains the adapter's existing fee
    treatment without constructing a separate investor-net curve. Sparse
    prices make the score an approximation. Undefined scores remain null.

    :attr:`flow_value` is the signed investor flow for the period: deposits
    minus redemptions. It is available from either separately observed flows or
    a state-based estimate. Stablecoin-denominated ERC-4626 vaults use an
    estimate derived from consecutive total-assets, total-supply and
    share-price snapshots. Shares minted as protocol fees are included in this
    state change because they cannot be distinguished from investor deposits
    without event-level data.

    :attr:`deposit_value`, :attr:`redeem_value`, :attr:`deposit_count` and
    :attr:`redemption_count` describe gross directional activity and are only
    available when individual deposit and redemption events have been
    extracted for the complete period. This is not currently supported for
    ERC-4626 vaults or most other protocols. These fields are never inferred
    by splitting the sign of a net state change.

    Monetary flow fields use the vault's native denomination, including ETH or
    BTC where applicable. Flow fields in ``periodic_metrics_usd`` currently
    remain null because historical conversion is not implemented. The current
    ERC-4626 :attr:`flow_value` estimate supports stablecoin-denominated vaults
    only. A day without an actual scanner observation makes the containing
    period unknown; a forward-filled state is never presented as zero flow.

    Lifetime flow values remain unset because the shared dataset does not
    carry flow-coverage boundaries from which a complete lifetime window
    could be established.

    The deprecated top-level ``netflow`` export retains a directly calculated
    1d value and compatibility aliases for the 7d and 30d period values.
    """

    period: Period

    #: Error reason if metrics could not be calculated, None if successful
    error_reason: str | None = None

    #: When was start share price sampled
    period_start_at: pd.Timestamp | None = None

    #: When was end share price sampled
    period_end_at: pd.Timestamp | None = None

    #: Share price at beginning
    share_price_start: USDollarAmount | None = None

    #: Share price at end
    share_price_end: USDollarAmount | None = None

    #: Number of raw datapoints used
    raw_samples: int = 0

    samples_start_at: pd.Timestamp | None = None

    samples_end_at: pd.Timestamp | None = None

    #: Number of daily datapoitns used
    daily_samples: int = 0

    #: How much absolute returns we had
    returns_gross: Percent | None = None

    returns_net: Percent | None = None

    #: Compounding annual returns
    cagr_gross: Percent | None = None

    cagr_net: Percent | None = None

    #: Why annualised returns are unavailable despite valid absolute returns.
    annualisation_error_reason: str | None = None

    #: Annualised volatility based on daily returns. For sparse price sources,
    #: missing days are forward filled and the result is an approximation.
    volatility: Percent | None = None

    #: Sharpe ratio based on daily returns. For sparse price sources, missing
    #: days are forward filled and the result is an approximation. Eligible
    #: periods with no measurable return dispersion use the export value zero.
    sharpe: float | None = None

    #: Kestner's 2013 K-ratio of daily share prices, with 365 observations per
    #: year. Invalid or numerically log-linear curves have no defined score.
    k_ratio: float | None = None

    #: Period maximum drawdown
    max_drawdown: Percent | None = None

    #: TVL at the start of the period
    tvl_start: USDollarAmount | None = None

    #: TVL at the end of the period
    tvl_end: USDollarAmount | None = None

    #: Minimum TVL in the period
    tvl_low: USDollarAmount | None = None

    #: Maximum TVL in the period
    tvl_high: USDollarAmount | None = None

    #: Rank among all vaults (1 = best), based on CAGR
    ranking_overall: int | None = None

    #: Rank among vaults on the same chain (1 = best), based on CAGR
    ranking_chain: int | None = None

    #: Rank among vaults in the same protocol (1 = best), based on CAGR
    ranking_protocol: int | None = None

    #: Rank among vaults managed by the same curator (1 = best), based on CAGR
    ranking_curator: int | None = None

    #: Average utilisation over the period (lending vaults only, 0.0–1.0)
    avg_utilisation: Percent | None = None

    #: Signed flow value: deposits minus redemptions.
    #: For ERC-4626 this is estimated from total assets and total supply.
    flow_value: float | None = None

    #: Gross deposited value, only when individual events were extracted.
    #: Always ``None`` for the current ERC-4626 state-based calculation.
    deposit_value: float | None = None

    #: Gross redeemed value, only when individual events were extracted.
    #: Always ``None`` for the current ERC-4626 state-based calculation.
    redeem_value: float | None = None

    #: Number of individually extracted deposit events during the period.
    #: Always ``None`` for the current ERC-4626 state-based calculation.
    deposit_count: int | None = None

    #: Number of individually extracted redemption events during the period.
    #: Always ``None`` for the current ERC-4626 state-based calculation.
    redemption_count: int | None = None


@dataclass(slots=True)
class USDPeriodMetrics(PeriodMetrics):
    """USD-converted period metrics for one ETH/BTC vault period.

    This JSON-only subtype leaves the public/native :class:`PeriodMetrics`
    schema untouched. The exchange-rate fields are USD per canonical
    underlying unit, e.g. Bitcoin price in US dollars for a BTC vault.
    Flow fields are currently unavailable for ETH/BTC vaults and remain null;
    they are not copied from or converted alongside the price and TVL fields.
    """

    #: USD per canonical underlying unit at ``samples_start_at``.
    exchange_rate_start: float | None = None

    #: USD per canonical underlying unit at ``samples_end_at``.
    exchange_rate_end: float | None = None


#: USD metrics cannot be calculated because an ETH/BTC rate series is absent.
USD_RATE_ERROR_MISSING_SERIES = "USD exchange-rate series is unavailable"

#: USD metrics cannot be calculated because an ETH/BTC rate series failed validation.
USD_RATE_ERROR_INVALID_SERIES = "USD exchange-rate series failed validation"

#: USD metrics cannot be calculated without a contiguous bounded rate window.
USD_RATE_ERROR_INSUFFICIENT_COVERAGE = "USD exchange-rate coverage is insufficient"


@dataclass(frozen=True, slots=True)
class CryptoUSDConversionContext:
    """Cleaned ETH/BTC USD-rate inputs for one crypto metadata build.

    The context is optional in the common metrics pipeline. Public stablecoin
    callers keep their existing behaviour by passing ``None``. Values are keyed
    by denomination family strings (``"eth"`` and ``"btc"``), while the vault
    mapping is built by the crypto bundle before JSON-only canonical-underlying
    fields exist.

    """

    #: Bounded effective-date USD-per-underlying daily rates by family.
    rates_by_family: Mapping[str, pd.Series]

    #: Family-specific validation or absence errors by family.
    errors_by_family: Mapping[str, str]

    #: Vault ID to denomination family mapping from crypto metadata policy.
    vault_families: Mapping[str, str]


@dataclass(slots=True)
class NetflowMetrics:
    """Deprecated legacy top-level deposit and withdrawal flow metrics.

    **Deprecated:** Do not use this dataclass in new integrations. Use
    :class:`PeriodMetrics` and its ``flow_value`` field instead. Gross
    directional values and counts remain available there only when individual
    events were extracted.

    The top-level ``netflow`` export retains this type only for backwards
    compatibility; its 7d and 30d values are aliases filled from the ``1W``
    and ``1M`` :class:`PeriodMetrics` results respectively.

    The 1d legacy entry remains calculated directly because there
    is no matching performance period. Despite their historical ``*_usd``
    names, monetary fields use the same native denomination as
    :class:`PeriodMetrics`. Flow fields in ``periodic_metrics_usd`` currently
    remain null. ``data_complete`` certifies signed net-flow
    coverage; gross legacy fields can still be null when individual events
    were not extracted.
    """

    #: Period label (e.g. ``"1d"``, ``"7d"``, ``"30d"``)
    period: str

    #: Number of individually extracted deposit events in the period.
    deposit_count: int | None = None

    #: Number of individually extracted withdrawal events in the period.
    withdrawal_count: int | None = None

    #: Legacy gross deposit value, only from individually extracted events.
    deposit_usd: float | None = None

    #: Legacy gross withdrawal value, only from individually extracted events.
    withdrawal_usd: float | None = None

    #: Legacy signed flow in the same units as ``PeriodMetrics.flow_value``.
    net_flow_usd: float | None = None

    #: Whether every daily signed-flow observation in the full period is known.
    data_complete: bool = False


#: Period -> period duration, max sparse sample mismatch
LOOKBACK_AND_TOLERANCES: dict[Period, tuple[pd.DateOffset, pd.Timedelta]] = {
    "1W": (pd.DateOffset(days=7), pd.Timedelta(days=7 + 5)),
    "1M": (pd.DateOffset(days=30), pd.Timedelta(days=60)),
    "3M": (pd.DateOffset(days=3 * 30), pd.Timedelta(days=90 + 45)),
    "6M": (pd.DateOffset(days=6 * 30), pd.Timedelta(days=180 + 45)),
    "1Y": (pd.DateOffset(days=365), pd.Timedelta(days=365 + 45)),
    "lifetime": (pd.DateOffset(years=100), pd.Timedelta(days=100 * 365)),
}


class VaultWhitelist(TypedDict):
    """Vault-wide KYC status and its qualification notes."""

    #: Normalised :class:`VaultDepositPermission` value.
    status: str

    #: Optional qualification or known limitation for this status.
    notes: str | None


class VaultMetricsRecord(TypedDict, total=False):
    """Per-vault record in the JSON export.

    Uses ``total=False`` so that only the most critical fields are typed
    explicitly — remaining fields are still present but not enforced by
    the type checker. This is an incremental approach; more fields can
    be promoted to required as the schema stabilises.
    """

    #: Vault display name
    name: str

    #: Chain identifier (integer chain ID)
    chain_id: int

    #: Chain display name, e.g. ``"Ethereum"``
    chain: str

    #: Native protocol deployment slug, or ``None`` for ordinary EVM vaults.
    #:
    #: For now this is populated for Lighter so consumers can distinguish the
    #: original ``ethereum`` deployment from Lighter on ``robinhood`` while
    #: retaining Lighter's synthetic vault-dataset chain ID.
    deployment: str | None

    #: Real EVM chain ID associated with a native protocol deployment.
    #:
    #: For now this is populated for Lighter on Ethereum (1) and Lighter on
    #: Robinhood Chain (4663). Both deployments keep ``chain_id=9998`` because
    #: they share the native Lighter dataset namespace; their synthetic address
    #: prefixes and these deployment fields distinguish individual vaults.
    deployment_chain_id: int | None

    #: Protocol display name, e.g. ``"Morpho"``
    protocol: str

    #: Protocol slug, e.g. ``"morpho"``
    protocol_slug: str

    #: Curator slug, e.g. ``"gauntlet"``. ``None`` when no curator is known.
    curator_slug: str | None

    #: Curator display name, e.g. ``"Gauntlet"``.
    curator_name: str | None

    #: Whether the curator is the vault protocol itself.
    protocol_curator: bool | None

    #: Vault contract address (checksummed hex)
    address: str

    #: Unique vault slug for URLs
    vault_slug: str

    #: Compound Annual Growth Rate (lifetime)
    cagr: float | None

    #: Lifetime total return
    lifetime_return: float | None

    #: 3-month CAGR
    three_months_cagr: float | None

    #: 1-month CAGR
    one_month_cagr: float | None

    #: Annualised volatility
    volatility: float | None

    #: Sharpe ratio
    sharpe: float | None

    #: Technical risk classification
    risk: str | None

    #: Maintained investment strategy classifications, or ``None`` when the
    #: strategy information is missing.
    strategy_tags: list[str] | None

    #: Latest adaptive vault scan cycle, e.g. ``"large_tvl"`` or ``"peaked"``.
    vault_poll_frequency: str | None

    #: Source used to produce the share-price series.
    share_price_source: str | None

    #: Performance-fee scope from :py:class:`~eth_defi.vault.fee.HighWaterMark`, or None when unspecified.
    high_water_mark: str | None

    #: Original NAV publication time for explicitly publication-priced vaults.
    nav_timestamp: pd.Timestamp | None
    #: Age of the published NAV at export time, in seconds.
    nav_age_seconds: float | None
    #: Whether an explicit NAV publication is stale or unverifiable.
    nav_stale: bool | None

    #: Current net asset value in USD
    current_nav: float | None

    #: Peak net asset value in USD
    peak_nav: float | None

    #: Management fee percentage
    management_fee: float | None

    #: Performance fee percentage
    performance_fee: float | None

    #: Denomination (reserve) token ERC-20 decimals, e.g. ``6`` for USDC.
    #: Consumers use this to convert human amounts to raw uint256; a missing
    #: value must NOT be defaulted to 18 (see ``denomination_token_address``).
    denomination_decimals: int | None

    #: Minimum deposit in decimal denomination-token units for display.
    #:
    #: Also available as ``deposit_manager.min_deposit`` when the manager is published.
    #:
    #: Native vault rows can report the floor for the protocol's investor app.
    #: ``0`` means a verified absence of a minimum.
    #: ``None`` means the value is unavailable.
    minimum_deposit: float | None

    #: Exact minimum in the denomination token's smallest units as a decimal integer string.
    #: Also available as ``deposit_manager.min_deposit_raw`` when a manager is published.
    #: ``"0"`` means no minimum. ``None`` means the exact amount is unavailable.
    minimum_deposit_raw: str | None

    #: Minimum redemption in decimal vault-share units.
    #:
    #: ``0`` means the scanner verified that this vault has no minimum.
    #: ``None`` means the value is unavailable; it must not be interpreted as
    #: a zero minimum.
    minimum_redemption: float | None

    #: Deposit/redemption manager support and deposit metadata, or ``None``.
    #:
    #: ``min_deposit`` comes from the scanner's ``_minimum_deposit`` observation.
    #: It is a JSON number in denomination-token units, zero for a confirmed
    #: absence of a minimum, or ``null`` when unknown.
    #: ``min_deposit_raw`` is its exact smallest-unit integer as a string,
    #: or ``null`` when the exact amount is unavailable.
    #:
    #: Current availability and account eligibility require separate checks.
    deposit_manager: dict | None

    #: Vault-wide account-admission policy.
    #:
    #: ``whitelisted`` normally means deposits require prior KYC, manual
    #: identity approval, or a source-proven recipient allowlist.
    #: ``permissionless`` means no prior account approval applies and
    #: ``unknown`` means the scanner has no source-proven result for this
    #: contract version. Open dates, lock-ups, epoch windows, pauses, caps and
    #: token-holding requirements do not change this status. Consult
    #: ``whitelist.notes`` for protocol-specific qualifications.
    #: Native perp DEX vaults use a documented compatibility exception where
    #: closed public participation maps to ``whitelisted`` with a mandatory
    #: qualification note.
    deposit_permission: str

    #: Structured vault-wide account-admission status.
    #:
    #: ``status`` mirrors ``deposit_permission``. ``notes`` contains a
    #: protocol-specific qualification where the scanner must expose one.
    whitelist: VaultWhitelist

    #: Share token ERC-20 decimals (the vault's own ERC-4626 token).
    share_token_decimals: int | None

    #: Protocol-specific extension data (Morpho flags, etc.)
    other_data: dict

    #: Compact Core3 risk summary for the vault's protocol, or ``None``
    #: when no Core3 data is available. See
    #: :py:class:`~eth_defi.core3.vault_protocol.Core3VaultSection`.
    core3: "Core3VaultSection | None"

    #: Stablecoin rate data for the vault denomination token.
    denomination_token_rate: DenominationTokenRate

    #: Per-period tearsheet results
    period_results: list[dict]


class ExportVersionMetadata(TypedDict):
    """Git version stamp of the exporter Docker image.

    Produced by :py:meth:`eth_defi.version_info.VersionInfo.as_dict`.
    All fields are ``None`` when the exporter runs outside a stamped
    Docker image, e.g. from a source checkout.  Individual fields can
    also be ``None`` inside a stamped image when the corresponding
    build ARG was not passed.
    """

    #: Git tag at image build time, e.g. ``v0.30``.
    #:
    #: Often ``None``: only set when the image was built from a tagged
    #: commit with the ``GIT_VERSION_TAG`` build ARG.  Consumers should
    #: rely on :py:attr:`commit_hash` as the primary build identifier.
    tag: str | None

    #: The latest git commit message at image build time.
    commit_message: str | None

    #: Git commit SHA hash at image build time.
    commit_hash: str | None


class ExportMetadata(TypedDict):
    """Provenance metadata for the vault metrics JSON export.

    Identifies which exporter build produced the file so stale
    deployments are diagnosable from the JSON alone.
    """

    #: Git version stamp of the exporter Docker image.
    version: ExportVersionMetadata


class VaultMetricsExport(TypedDict):
    """Top-level structure of the vault metrics JSON export.

    Describes the shape of ``top_vaults_by_chain.json`` uploaded to R2.
    """

    #: ISO 8601 UTC timestamp when the export was generated
    generated_at: str

    #: Export provenance metadata, see :py:class:`ExportMetadata`.
    metadata: ExportMetadata

    #: Core3 risk intelligence keyed by protocol slug.
    #: Only protocols present in the exported vaults are included.
    core3_protocols: dict[str, Core3ExportRecord]

    #: Curator metadata and recent feed entries keyed by curator slug.
    #: Only curators present in the exported vaults are included.
    curators: dict[str, "CuratorExportRecord"]

    #: Strategy category labels, rules, and aggregates keyed by strategy tag.
    #:
    #: Omitted only when best-effort category aggregation fails. The rest of
    #: the public vault export remains valid and publishable in that case.
    categories: NotRequired[dict[str, "StrategyCategoryExportRecord"]]

    #: List of per-vault metric records
    vaults: list[VaultMetricsRecord]


class StrategyCategoryExportRecord(TypedDict):
    """One public strategy category and its aggregate vault metrics."""

    #: Human-readable category label without Markdown links.
    label: str

    #: Exactly two sentences describing the evidence-based category rule.
    description: str

    #: Number of eligible exported vaults carrying this category tag. Excludes
    #: blacklisted or stale rows and rows with missing, invalid, or broken
    #: current TVL.
    vault_count: int

    #: Sum of current USD TVL across eligible exported vaults carrying this
    #: category tag.
    tvl_usd: float

    #: Current-TVL-weighted annualised one-month return, or ``None`` when no
    #: eligible tagged vault has both valid current USD TVL and a complete,
    #: bounded 1M return observation covering at least 28 days. Net return is
    #: preferred when known.
    one_month_apy: float | None


def make_vault_display_flags(
    red_flags: list[str],
    yellow_flags: list[str],
    source: str,
) -> list[dict[str, str]]:
    """Build generic vault warning display entries for JSON export.

    :param red_flags:
        Warning type strings with red severity.
    :param yellow_flags:
        Warning type strings with yellow severity.
    :param source:
        Protocol or data-source slug that produced the warnings.

    :return:
        JSON-safe warning entries suitable for user interfaces.
    """
    return [
        {
            "severity": severity,
            "type": flag_type,
            "source": source,
        }
        for severity, flags in (("red", red_flags), ("yellow", yellow_flags))
        for flag_type in flags
    ]


def fmt_one_decimal_or_int(x: float | None) -> str:
    """Display fees to .1 accuracy if there are .1 fractions, otherwise as int."""

    if x is None or x == "-":
        # "-" is legacy data, should not be used anymore
        return "?"

    y = round(float(x * 100), 1)
    return f"{y:.0f}%" if y.is_integer() else f"{y:.1f}%"


def slugify_protocol(protocol: str) -> str:
    """Create a slug from protocol name for URLs.

    :param protocol:
        The protocol name.
    """

    if "unknown" in protocol.lower() or "not identifier" in protocol.lower():
        return "unknown"

    if protocol == "Tori Finance":
        return "tori"

    # Resolve older cached protocol names to the current canonical slug.
    if protocol == "Avantis":
        return "veranta"

    return slugify(protocol)


def slugify_vault(
    name: str | None,
    symbol: str | None,
    address: str,
    existing_slugs: set[str],
) -> str:
    """Create a slug from vault metadata for URLs."""

    # We have name but no symbol
    if (not name) and symbol and len(symbol) >= 3:
        name = symbol

    if not name or len(name) <= 2:
        return address

    base_slug = slugify(name)

    if base_slug not in existing_slugs:
        return base_slug

    for attempt in range(2, 20):
        new_slug = f"{base_slug}-{attempt}"
        if new_slug not in existing_slugs:
            return new_slug

    return address


#: Map internal chain names to tradingstrategy.ai website slugs.
#:
#: Only chains that differ from ``chain_name.lower()`` need an entry.
_CHAIN_SLUG_OVERRIDES = {
    "hypercore": "hyperliquid",
}


def _get_chain_slug(chain_name: str) -> str:
    """Get the tradingstrategy.ai website slug for a chain name."""
    slug = chain_name.lower()
    return _CHAIN_SLUG_OVERRIDES.get(slug, slug)


def _get_trading_strategy_chain_link(chain_name: str) -> str:
    """Get the tradingstrategy.ai vault listing URL for a chain."""
    chain_slug = _get_chain_slug(chain_name)
    return f"https://tradingstrategy.ai/vaults/chains/{chain_slug}"


def _get_trading_strategy_protocol_link(protocol_slug: str) -> str:
    """Get the tradingstrategy.ai vault listing URL for a protocol."""
    return f"https://tradingstrategy.ai/vaults/protocols/{protocol_slug}"


def _get_trading_strategy_vault_link(
    vault_slug: str,
) -> str:
    """Get the tradingstrategy.ai vault URL.

    Vault pages have a canonical flat route based on their generated slug.
    In particular, this keeps D2 vault links pointed at their Trading Strategy
    vault page instead of an address fragment.

    :param vault_slug:
        Canonical vault page slug.

    :return:
        Canonical Trading Strategy vault page URL.
    """
    return f"https://tradingstrategy.ai/vaults/{vault_slug}"


def create_fee_label(
    fee_data: FeeData,
):
    """Create 2% / 20% style labels to display variosu kinds of vault fees.

    Order is: management / performance / deposit / withdrawal fees.
    """

    management_fee_annual = fee_data.management
    performance_fee: Percent = fee_data.performance
    deposit_fee: Percent = fee_data.deposit
    withdrawal_fee: Percent = fee_data.withdraw

    internalised_label = " (int.)" if fee_data.internalised else ""

    # All fees zero
    if management_fee_annual == 0 and performance_fee == 0 and deposit_fee == 0 and withdrawal_fee == 0:
        return "0% / 0%"

    if deposit_fee in (0, None) and withdrawal_fee in (0, None):
        return f"{fmt_one_decimal_or_int(management_fee_annual)} / {fmt_one_decimal_or_int(performance_fee)}{internalised_label}"

    return f"{fmt_one_decimal_or_int(management_fee_annual)} / {fmt_one_decimal_or_int(performance_fee)} / {fmt_one_decimal_or_int(deposit_fee)} / {fmt_one_decimal_or_int(withdrawal_fee)}{internalised_label}"


def resample_returns(
    returns_1h: pd.Series,
    freq="D",
) -> pd.Series:
    """Calculate regular period returns from a finer-grained return series.

    Empty output periods carry the last wealth value and therefore produce a
    zero return. Any accumulated movement appears in the next observed period.
    This forward-fill convention is an accepted approximation for sparse
    sources and guarantees one value per consecutive period. Risk metrics
    calculated from the result remain sensitive to observation cadence.

    :param returns_1h:
        The original returns series.
    :param freq:
        Pandas resampling frequency. Defaults to daily.
    :return:
        Regular period percentage returns.
    """

    # Wealth index from hourly returns
    wealth = (1.0 + returns_1h).cumprod()
    # Take last wealth per period and compute period-over-period returns
    wealth_resampled = wealth.resample(freq).last().ffill()
    returns = wealth_resampled.pct_change(fill_method=None).fillna(0.0)
    return returns


def calculate_returns(
    share_price: pd.Series,
    freq="D",
) -> pd.Series:
    """Calculate regular period returns from share-price observations.

    Missing output periods are forward filled before percentage changes are
    calculated. An unobserved period therefore receives a zero return and the
    full accumulated movement appears in the next observed period. This is an
    accepted approximation for sparse sources: it provides consecutive inputs
    for common risk metrics, but those metrics remain sensitive to observation
    cadence.

    :param share_price:
        Share-price observations with a :class:`pandas.DatetimeIndex`.
    :param freq:
        Pandas resampling frequency. Defaults to daily.
    :return:
        Regular period percentage returns.
    """

    share_price = share_price.resample(freq).last().ffill()
    returns = share_price.pct_change(fill_method=None).fillna(0.0)
    return returns


def calculate_cumulative_returns(
    cleaned_returns: pd.Series,
    freq="D",
):
    """Takes a returns series and calculates cumulative returns.

    - The cleaned returns series is created by :py:mod:`eth_defi.research.wrangle_vault_prices`.
    """
    assert isinstance(cleaned_returns, pd.Series)
    assert isinstance(cleaned_returns.index, pd.DatetimeIndex), "returns must have DatetimeIndex"

    s = cleaned_returns

    # Wealth index and cumulative returns
    wealth = (1.0 + s).cumprod()
    if freq is None:
        cum = wealth - 1.0
    else:
        # Resample the wealth index correctly, then convert to cumulative returns
        wealth_resampled = wealth.resample(freq).last()
        cum = wealth_resampled - 1.0

    # Make the first point baseline 0.0
    if len(cum) > 0:
        cum.iloc[0] = 0.0
    return cum


def zero_out_near_zero_prices(s: pd.Series, eps: float = 1e-9, clip_negatives: bool = True) -> pd.Series:
    """Replace values with abs(x) < eps by 0. Optionally clip negatives to 0.

    Keeps NaN as-is, turns +/- inf into NaN.
    """
    s = pd.Series(s, dtype="float64").copy()
    s[~np.isfinite(s)] = np.nan
    if clip_negatives:
        s = s.clip(lower=0.0)
    # Zero-out tiny magnitudes
    s = s.where(~np.isclose(s, 0.0, atol=eps), 0.0)
    return s


def _normalise_fee_for_calculation(
    fee: FeeInput,
    fee_name: str,
) -> Percent:
    """Convert a vault fee from metadata to the floating-point metrics representation.

    Vault metadata is persisted independently from the metrics code, so old cache
    rows can contain :class:`~decimal.Decimal` fees. The return calculations use
    floating-point share prices and returns, therefore all fee inputs must be
    converted before arithmetic to avoid mixing ``Decimal`` and ``float``.

    :param fee:
        Fee as stored in vault metadata. ``None`` and the legacy ``"-"`` value
        both represent a zero fee.
    :param fee_name:
        Human-readable fee name used in validation errors.
    :return:
        Fee as a float between zero and one (both inclusive).
    """
    if fee in {None, "-"}:
        return 0.0

    normalised_fee = float(fee)
    assert 0 <= normalised_fee <= 1, f"{fee_name} must be between 0 and 1 inclusive"
    return normalised_fee


def _normalise_fee_for_fee_data(
    fee: FeeInput,
    fee_name: str,
) -> Percent | None:
    """Normalise a historical fee before constructing ``FeeData``.

    :param fee:
        Historical scalar fee value.
    :param fee_name:
        Human-readable fee name used in validation errors.
    :return:
        ``None`` for an unknown fee or a validated floating-point fee.
    """
    if fee is None:
        return None
    return _normalise_fee_for_calculation(fee, fee_name)


def calculate_net_profit(
    start: datetime.datetime,
    end: datetime.datetime,
    share_price_start: float,
    share_price_end: float,
    management_fee_annual: FeeInput,
    performance_fee: FeeInput,
    deposit_fee: FeeInput,
    withdrawal_fee: FeeInput,
    seconds_in_year=365.25 * 86400,
    sample_count: int | None = None,
) -> Percent:
    """Calculate profit after external fees have been reduced from the share price change.

    :param start:
        Start datetime of the investment period.

    :param end:
        End datetime of the investment period.

    :param share_price_start:
        Share price at the start of the investment period.

    :param share_price_end:
        Share price at the end of the investment period.

    :param management_fee_annual:
        Annual management fee as a percent (0.02 = 2% per year).

    :param performance_fee:
        Performance fee as a percent (0.20 = 20% of profits).

    :param deposit_fee:
        Deposit fee as a percent (0.01 = 1% fee), or None if no fee.

    :param withdrawal_fee:
        Withdrawal fee as a percent (0.01 = 1% fee), or None if no fee.

    :param sample_count:
        If we have not enough returns data, do not try to calculate profit.

    :return:
        Net profit as a floating point (0.10 = 10% profit).
    """
    assert isinstance(start, datetime.datetime), f"start must be datetime, got {type(start)}"
    assert isinstance(end, datetime.datetime), f"end must be datetime, got {type(end)}"

    assert end >= start, f"End datetime must be after start datetime: {start} - {end}"

    if start == end:
        # Only 1 sample
        return 0

    if share_price_start == 0:
        # Some broken vaults give zero share price periods
        return 0

    # Min 2 day
    if sample_count is not None and sample_count < 2:
        return 0

    assert math.isfinite(share_price_end) and share_price_end >= 0, "End share price must be finite and non-negative"
    management_fee_annual = _normalise_fee_for_calculation(management_fee_annual, "Management fee")
    performance_fee = _normalise_fee_for_calculation(performance_fee, "Performance fee")
    deposit_fee = _normalise_fee_for_calculation(deposit_fee, "Deposit fee")
    withdrawal_fee = _normalise_fee_for_calculation(withdrawal_fee, "Withdrawal fee")

    delta = end - start
    years = delta.total_seconds() / seconds_in_year
    gross_return = (share_price_end / share_price_start) - 1.0
    return_after_management = gross_return - (management_fee_annual * years)
    if return_after_management > 0:
        net_fund_return = return_after_management * (1 - performance_fee)
    else:
        net_fund_return = return_after_management
    net_profit = (1 - deposit_fee) * (1 + net_fund_return) * (1 - withdrawal_fee) - 1
    return net_profit


def calculate_net_returns_from_price(
    name: str,
    share_price: pd.Series,
    management_fee_annual: FeeInput,
    performance_fee: FeeInput,
    deposit_fee: FeeInput,
    withdrawal_fee: FeeInput,
    seconds_in_year=365.25 * 86400,
    zero_epsilon=0.001,
    freq="h",
) -> pd.Series:
    """Convert a share price series to net return series after fees.

    :param name:
        For debugging

    :param share_price:
        Share price series with datetime index.

    :param management_fee_annual:
        Annual management fee as a percent (0.02 = 2% per year).

    :param performance_fee:
        Performance fee as a percent (0.20 = 20% of profits).

    :param deposit_fee:
        Deposit fee as a percent (0.01 = 1% fee), or None if no fee.

    :param withdrawal_fee:
        Withdrawal fee as a percent (0.01 = 1% fee), or None if no fee.

    :param freq:
        The time series frequency (hourly, daily, etc) for management fee calculation.

    :return:
        Cumulative net profit as a floating point (0.10 = 10% profit).
    """

    assert isinstance(share_price, pd.Series), f"share_price must be pandas Series, got {type(share_price)}"
    assert isinstance(share_price.index, pd.DatetimeIndex), "share_price must have DatetimeIndex"

    management_fee_annual = _normalise_fee_for_calculation(management_fee_annual, "Management fee")
    performance_fee = _normalise_fee_for_calculation(performance_fee, "Performance fee")
    deposit_fee = _normalise_fee_for_calculation(deposit_fee, "Deposit fee")
    withdrawal_fee = _normalise_fee_for_calculation(withdrawal_fee, "Withdrawal fee")

    if len(share_price) == 0:
        return share_price

    if len(share_price) == 1:
        return pd.Series([0], index=share_price.index)

    sp = share_price

    # Epsilon issues
    #
    # array([0.00000000e+00, 2.99184722e-06, 1.99455884e-06, 9.97277433e-07,
    #        9.97276438e-07, 9.97275444e-07, 9.97274449e-07, 9.97273454e-07,
    #        9.97272460e-07, 9.97271465e-07, 9.97270471e-07, 9.97269476e-07,
    #        9.97268482e-07, 9.97267487e-07, 9.97266492e-07, 9.97265498e-07,
    #        9.97264504e-07, 9.97263509e-07, 9.97262514e-07, 9.97261520e-07,
    #        9.97260525e-07, 9.97259531e-07, 9.97258536e-07, 9.97257542e-07,
    #        9.97256547e-07, 9.97255553e-07, 9.97254558e-07, 9.97253564e-07,
    #        9.97252569e-07, 9.97251575e-07, 9.97250580e-07])
    sp = zero_out_near_zero_prices(sp, eps=zero_epsilon)

    # Find first strictly positive, finite price to avoid division by zero
    valid = np.isfinite(sp.values) & (sp.values > 0.0)
    if not valid.any():
        # No valid start price -> return zeros
        return pd.Series(0.0, index=sp.index)

    first_pos_idx = sp.index[np.argmax(valid)]
    sp_slice = sp.loc[first_pos_idx:]

    start_time = sp_slice.index[0]
    share_price_start = sp_slice.iloc[0]

    deltas = sp_slice.index - start_time
    years = deltas.total_seconds() / seconds_in_year

    gross_returns = (sp_slice / share_price_start) - 1.0
    return_after_management = gross_returns - (management_fee_annual * years)

    # Apply performance fee only on positive returns
    net_fund_returns = return_after_management.where(
        return_after_management <= 0.0,
        return_after_management * (1.0 - performance_fee),
    )

    net_profits_slice = (1.0 - deposit_fee) * (1.0 + net_fund_returns) * (1.0 - withdrawal_fee) - 1.0

    # Ensure t0 is 0 return
    net_profits_slice.iloc[0] = 0.0

    # Pre-start values are 0
    out = pd.Series(0.0, index=sp.index, dtype=float)
    out.loc[net_profits_slice.index] = net_profits_slice

    return out


def calculate_net_returns_from_gross(
    name: str,
    cumulative_returns: pd.Series,
    management_fee_annual: FeeInput,
    performance_fee: FeeInput,
    deposit_fee: FeeInput,
    withdrawal_fee: FeeInput,
    seconds_in_year=365.25 * 86400,
) -> pd.Series:
    """Convert a cumulative gross return series to a cumulative net return series after fees.

    This function correctly models a High-Water Mark (HWM) for performance fees,
    which requires an iterative calculation (a loop). This loop operates on
    Numpy arrays for maximum speed.

    - Management fees are accrued based on the time delta of each period.
    - Performance fees are charged only on profits above the highest *net* value.
    - Deposit fees are applied once at the start (t=0).
    - Withdrawal fees are applied once at the end (t=T).

    :param name:
        Name for the returned pandas Series.
    :param cumulative_returns:
        A pandas Series with a DatetimeIndex representing the
        cumulative *gross* return index (e.g., 1.0, 1.02, 1.05) OR
        cumulative *gross* profit (e.g., 0.0, 0.02, 0.05).
    :param management_fee_annual:
        Annual management fee as a decimal (e.g., 0.02 for 2%).
    :param performance_fee:
        Performance fee as a decimal (e.g., 0.20 for 20% of profits
        above the High-Water Mark).
    :param deposit_fee:
        Fee applied to the initial deposit as a decimal (e.g., 0.01 for 1%).
    :param withdrawal_fee:
        Fee applied to the final withdrawal as a decimal (e.g., 0.01 for 1%).
    :param seconds_in_year:
        The number of seconds in a year for precise management fee accrual.
    :return:
        A pandas Series of the cumulative *net profit* (e.g., 0.10 for 10%).
    """
    virtual_share_price = cumulative_returns + 1.0

    return calculate_net_returns_from_price(
        name=name,
        share_price=virtual_share_price,
        management_fee_annual=management_fee_annual,
        performance_fee=performance_fee,
        deposit_fee=deposit_fee,
        withdrawal_fee=withdrawal_fee,
    )


def prepare_daily_share_price_series(
    share_price_observations: pd.Series,
) -> tuple[pd.Series, pd.Series]:
    """Create one regular daily price and return series from sparse observations.

    Vault prices may be persisted only when a configured change threshold is
    exceeded. Some sources, including GMX, also produce valuations only when a
    protocol operation emits an event. Missing calendar days are forward filled
    with the last known price before daily returns are calculated.

    Forward filling is an accepted approximation for these sparse sources. It
    assigns a zero return to each unobserved day and the full intervening price
    movement to the next observed day. This creates a common daily input for
    volatility, Sharpe and drawdown calculations, but the path-dependent
    results are sensitive to event cadence and are not continuous NAV metrics.

    Build this pair once per vault and pass it to every period calculation.

    This pandas entry point shares its calculation with the array path used
    by :func:`calculate_lifetime_metrics`, see
    :func:`_prepare_daily_share_price_arrays`, so both produce the same curve.

    :param share_price_observations:
        Sparse share-price observations with a naive UTC
        :class:`pandas.DatetimeIndex`. Values must be decimal share-price
        levels, not returns.
    :return:
        Approximate regular daily share prices and their daily percentage
        returns, indexed by calendar day with ``freq="D"``. The first return
        is ``NaN`` because no preceding daily price exists.
    """

    assert isinstance(share_price_observations, pd.Series)
    assert isinstance(share_price_observations.index, pd.DatetimeIndex)
    # Calendar days are derived from UTC nanoseconds, which is only correct
    # for the naive UTC timestamps used throughout this package.
    assert share_price_observations.index.tz is None, "Share-price timestamps must be naive UTC"
    observations = sanitise_share_price_observations(share_price_observations).dropna()
    # resample() ignores rows without a timestamp; the array helper needs them removed.
    observations = observations.loc[observations.index.notna()].sort_index(kind="stable")
    if observations.empty:
        empty = pd.Series(index=pd.DatetimeIndex([], name=share_price_observations.index.name), dtype="float64")
        return empty, empty.copy()
    daily_ns, daily_prices, daily_returns = _prepare_daily_share_price_arrays(_datetime_index_to_ns(observations.index), observations.to_numpy())
    # Keep the input's timestamp resolution, as resample() did.
    index_unit = np.datetime_data(observations.index.dtype)[0]
    index = pd.DatetimeIndex(daily_ns.astype("datetime64[ns]"), name=observations.index.name, freq="D").as_unit(index_unit)
    return pd.Series(daily_prices, index=index, name=observations.name), pd.Series(daily_returns, index=index, name=observations.name)


def _finite_returns(daily_returns: np.ndarray) -> np.ndarray:
    """Keep only finite daily returns.

    A zero previous price produces an infinite or ``NaN`` return, and the
    first day has no return at all. Neither is a usable observation for
    volatility or Sharpe.

    :param daily_returns:
        Daily percentage returns as ``float64``.
    :return:
        The finite values, in their original order.
    """
    return daily_returns[np.isfinite(daily_returns)]


def _calculate_annualised_volatility_from_clean_returns(
    clean_returns: np.ndarray,
    annualisation_factor: float = 365,
) -> float:
    """Annualised volatility of already-cleaned daily returns.

    See :func:`calculate_annualised_volatility_from_daily_returns`.

    :param clean_returns:
        Finite daily returns, for example from :func:`_finite_returns`.
    :param annualisation_factor:
        Calendar periods per year.
    :return:
        Annualised sample standard deviation (``ddof=1``, as pandas uses), or
        the integer ``0`` with fewer than two returns or a non-finite result.
        The integer is kept because the value is published as JSON.
    """
    if len(clean_returns) < 2:
        return 0
    volatility = clean_returns.std(ddof=1) * np.sqrt(annualisation_factor)
    return float(volatility) if np.isfinite(volatility) else 0


def _calculate_sharpe_ratio_from_clean_returns(
    clean_returns: np.ndarray,
    risk_free_rate: float = 0.00,
    annualisation_factor: float = 365,
    sample_duration: pd.Timedelta | None = None,
) -> float | None:
    """Annualised Sharpe ratio of already-cleaned daily returns.

    See :func:`calculate_sharpe_ratio_from_returns`.

    :param clean_returns:
        Finite daily returns, for example from :func:`_finite_returns`.
    :param risk_free_rate:
        Annualised risk-free rate.
    :param annualisation_factor:
        Calendar periods per year.
    :param sample_duration:
        Calendar duration covered by the return series, or ``None`` to skip
        the minimum-history checks.
    :return:
        Annualised Sharpe ratio, ``None`` when the history is too short or has
        zero volatility, or ``NaN`` when fewer than two returns exist and no
        ``sample_duration`` was supplied.
    """
    if sample_duration is not None:
        # One more price than returns: n returns come from n + 1 prices.
        if len(clean_returns) + 1 < MINIMUM_SHARPE_PRICE_SAMPLES:
            return None

        if sample_duration < MINIMUM_SHARPE_SAMPLE_DURATION:
            return None

    # Mean and standard deviation of an empty or one-value array are NaN, and
    # the Sharpe ratio becomes NaN, which callers treat as unavailable. NumPy
    # also warns about it; the warning is silenced because NaN is expected.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        mean_daily_return = clean_returns.mean()
        daily_volatility = clean_returns.std(ddof=1)
    annualised_return = mean_daily_return * annualisation_factor
    annualised_volatility = daily_volatility * np.sqrt(annualisation_factor)

    if annualised_volatility == 0:
        return None
    return (annualised_return - risk_free_rate) / annualised_volatility


def calculate_annualised_volatility_from_daily_returns(
    daily_returns: pd.Series,
    annualisation_factor: float = 365,
) -> float:
    """Calculate annualised volatility from regular daily returns.

    :param daily_returns:
        Percentage returns with exactly one observation per consecutive
        calendar day. Call :func:`prepare_daily_share_price_series` first when
        the source price observations are sparse.
    :param annualisation_factor:
        Calendar periods per year. Crypto vaults use 365 daily periods.
    :return:
        Annualised standard deviation, or zero with fewer than two usable
        returns or a non-finite result. For a forward-filled sparse source,
        this is an observation-cadence-sensitive approximation.
    """
    clean = _finite_returns(_series_to_float_array(daily_returns))
    return _calculate_annualised_volatility_from_clean_returns(clean, annualisation_factor)


def calculate_sharpe_ratio_from_returns(
    daily_returns: pd.Series,
    risk_free_rate: float = 0.00,
    annualisation_factor: float = 365,
    sample_duration: pd.Timedelta | None = None,
) -> float | None:
    """Calculate annualised Sharpe ratio from regular daily returns.

    Sparse change-only observations must be converted to one price per
    consecutive calendar day and forward filled before calculating the input
    returns. This accepted approximation treats an unobserved day as flat and
    assigns the accumulated movement to the next observed day. Use
    :func:`prepare_daily_share_price_series` for vault data. The resulting
    Sharpe ratio is therefore sensitive to observation cadence and must not be
    interpreted as a continuously sampled NAV statistic.

    :param daily_returns:
        Percentage returns with exactly one observation per consecutive
        calendar day.
    :param risk_free_rate:
        Annualised risk-free rate. Defaults to zero.
    :param annualisation_factor:
        Calendar periods per year. Crypto vaults use 365 daily periods.
    :param sample_duration:
        Calendar duration covered by the return series. When supplied, it must
        meet :py:data:`MINIMUM_SHARPE_SAMPLE_DURATION`.
    :return:
        Annualised Sharpe ratio, or ``None`` when the available history cannot
        support the ranking statistic.
    """

    assert isinstance(daily_returns, pd.Series), f"daily_returns must be a pandas Series, got {type(daily_returns)}"

    clean = _finite_returns(_series_to_float_array(daily_returns))
    return _calculate_sharpe_ratio_from_clean_returns(clean, risk_free_rate, annualisation_factor, sample_duration)


def slugify_vaults(vaults: dict[VaultSpec, VaultRow]) -> list[VaultRow] | None:
    """Create slugs for a set of vaults.

    Preserve existing public URLs and fill missing slugs in creation order.
    Mixed batches can contain previously exported vaults alongside new ones;
    an existing slug on one row does not establish coverage for the others.

    :param vaults:
        The vault metadata entries.
    :return:
        Rows with missing slugs filled in place, or ``None`` if all are complete.
    """
    used_slugs = {row["vault_slug"] for row in vaults.values() if row.get("vault_slug")}
    if all(row.get("vault_slug") and row.get("protocol_slug") for row in vaults.values()):
        return None

    def _get_creation_date(row: VaultRow) -> datetime.datetime:
        return row["_detection_data"].first_seen_at

    def _slugify(vault_metadata: VaultRow) -> VaultRow:
        existing_slug = vault_metadata.get("vault_slug")
        if existing_slug:
            if not vault_metadata.get("protocol_slug"):
                vault_metadata["protocol_slug"] = slugify_protocol(vault_metadata["Protocol"])
            return vault_metadata

        name = vault_metadata.get("Name")
        # Existing D2 URLs were allocated in share-token name order before
        # the catalogue supplied display names. Keep the same slug input,
        # including the suffix allocation for deployments with equal names.
        if vault_metadata["Protocol"] == "D2 Finance":
            name = (vault_metadata.get("_share_token") or {}).get("name") or name
        # The onchain receipt token retains its former brand. Use the current
        # protocol brand for the public vault URL without changing token data.
        if vault_metadata["Protocol"] == "Veranta" and name == "Avantis USDC Vault":
            name = "Veranta USDC Vault"
        share_token = vault_metadata.get("Share token")
        vault_address = vault_metadata["Address"]

        vault_slug = slugify_vault(
            name=name,
            symbol=share_token,
            address=vault_address,
            existing_slugs=used_slugs,
        )

        protocol_slug = vault_metadata.get("protocol_slug") or slugify_protocol(vault_metadata["Protocol"])

        vault_metadata["vault_slug"] = vault_slug
        vault_metadata["protocol_slug"] = protocol_slug

        used_slugs.add(vault_slug)
        return vault_metadata

    # Sort vaults by creation date
    # To always slugify in the same order
    vaults = sorted(vaults.values(), key=_get_creation_date)

    result = list(map(_slugify, vaults))
    return result


def _unnullify(x: str | None, default: str = "<unknown>") -> str:
    """Make sure we do not pass null value on human readable names beyond this point."""
    if x is None or pd.isna(x):
        return default
    return x


#: Daily directional-flow columns supplied by protocol data sources.
FLOW_AMOUNT_COLUMNS: tuple[str, str] = ("daily_deposit_usd", "daily_withdrawal_usd")

#: Daily signed flow used when gross directional events are unavailable.
FLOW_VALUE_COLUMN: str = "daily_flow_value"

#: Daily event-count columns required before gross flows may be published.
FLOW_COUNT_COLUMNS: tuple[str, str] = ("daily_deposit_count", "daily_withdrawal_count")

#: Vault accounting columns required for an ERC-4626 flow estimate.
ERC4626_FLOW_STATE_COLUMNS: tuple[str, str, str] = ("total_assets", "total_supply", "share_price")

#: Maximum relative divergence between total assets and supply times share price.
MAX_ERC4626_FLOW_STATE_RESIDUAL: Percent = 0.001

#: Whether a regular daily row contains one fresh, complete vault state.
VAULT_STATE_OBSERVED_COLUMN = "_vault_state_observed"


@dataclass(slots=True)
class _FlowWindow:
    """Canonical flow values aggregated over one complete window.

    Gross directional values and counts are present only when the source
    contains complete individual-event data. Signed flow can also come from
    aggregate counters or ERC-4626 state changes.
    """

    #: Signed deposits minus redemptions.
    flow_value: float | None = None

    #: Gross deposits from individually extracted events.
    deposit_value: float | None = None

    #: Gross redemptions from individually extracted events.
    redeem_value: float | None = None

    #: Number of individually extracted deposit events.
    deposit_count: int | None = None

    #: Number of individually extracted redemption events.
    redemption_count: int | None = None


#: Nanoseconds in one calendar day, the unit of the integer timestamps below.
#:
#: The metric helpers work on ``int64`` nanosecond timestamps, because integer
#: comparison and :func:`numpy.searchsorted` are far cheaper than pandas label
#: lookups on a :class:`pandas.DatetimeIndex`. Integer division by this
#: constant gives the UTC calendar day of a naive UTC timestamp.
NANOSECONDS_PER_DAY = 86_400 * 1_000_000_000


def _has_flow_values(flows: Mapping[str, np.ndarray]) -> bool:
    """Check whether a vault has any usable daily flow observation.

    A source may provide separately observed directional amounts or only a
    signed net-flow value. Individual period windows perform their own
    completeness checks after this inexpensive vault-level capability check.

    Values are ``float64`` arrays where a missing observation is ``NaN``. The
    arrays are converted from Arrow-backed columns, which can distinguish an
    Arrow null from an IEEE ``NaN``. The conversion deliberately treats both as
    missing: a ``NaN`` flow is not a usable observation.

    :param flows:
        Flow columns keyed by name. Only columns present in the source frame
        are included.
    :return:
        ``True`` when at least one daily directional or signed flow exists.
    """
    # Directional flow needs both the deposit and withdrawal columns to exist,
    # but one observed value in either of them is enough to consider the
    # source a flow provider.
    has_directional_flow = all(column in flows for column in FLOW_AMOUNT_COLUMNS) and any((~np.isnan(flows[column])).any() for column in FLOW_AMOUNT_COLUMNS)
    has_signed_flow = FLOW_VALUE_COLUMN in flows and bool((~np.isnan(flows[FLOW_VALUE_COLUMN])).any())
    return has_directional_flow or has_signed_flow


def _get_valid_erc4626_flow_states(
    total_assets: np.ndarray,
    total_supply: np.ndarray,
    share_price: np.ndarray,
) -> np.ndarray:
    """Validate ERC-4626 accounting states used for flow estimation.

    A valid row has finite, non-negative assets and supply, a positive share
    price, and satisfies the ERC-4626 accounting identity
    ``total_assets == total_supply * share_price`` within
    :data:`MAX_ERC4626_FLOW_STATE_RESIDUAL` relative tolerance.

    :param total_assets:
        Total assets per daily row, in the denomination token.
    :param total_supply:
        Share supply per daily row, in human-readable share units.
    :param share_price:
        Share price per daily row, in the denomination token.
    :return:
        Boolean array identifying usable accounting states.
    """
    with np.errstate(invalid="ignore"):
        # Comparisons with NaN are False, so any missing value fails the row.
        state_is_valid = np.isfinite(total_assets) & np.isfinite(total_supply) & np.isfinite(share_price) & (total_assets >= 0) & (total_supply >= 0) & (share_price > 0)
        state_residual = np.abs(total_assets - total_supply * share_price)
        # The absolute floor of 1e-6 stops tiny vaults from failing on
        # rounding noise that is large relative to their near-zero assets.
        tolerance = np.maximum(np.abs(total_assets) * MAX_ERC4626_FLOW_STATE_RESIDUAL, 1e-6)
        state_is_consistent = state_residual <= tolerance
    return state_is_valid & state_is_consistent


def _estimate_erc4626_daily_flows(
    timestamp_ns: np.ndarray,
    total_assets: np.ndarray | None,
    total_supply: np.ndarray | None,
    share_price: np.ndarray | None,
    state_observed: np.ndarray | None,
    *,
    vault_id: str | None = None,
) -> np.ndarray | None:
    """Estimate netted ERC-4626 flows from consecutive daily vault states.

    A raw total-assets change includes both investor flows and vault
    performance. Subtracting the value change attributable to the previous
    share supply isolates net share issuance at the current share price::

        net_flow = delta_total_assets - previous_total_supply * delta_share_price

    Deposits and redemptions occurring inside the same scan interval are
    netted, and no gross directional values or event counts can be inferred.
    The caller must only use this estimate when the vault has no direct flow
    observations, because those always take precedence.

    The inputs are the regular daily rows produced by
    :func:`calculate_hourly_returns_for_all_vaults`, sorted by time. Share
    price must be the raw numeric value, not the sanitised observation series,
    because the accounting identity is checked against what the scanner read.

    :param timestamp_ns:
        Daily row timestamps in nanoseconds, ascending.
    :param total_assets:
        Total assets per row, or ``None`` when the column is absent.
    :param total_supply:
        Share supply per row, or ``None`` when the column is absent.
    :param share_price:
        Raw share price per row, or ``None`` when the column is absent.
    :param state_observed:
        Whether each daily row holds a real, complete scanner state rather
        than a forward-filled one, or ``None`` when the marker is absent.
    :param vault_id:
        Optional vault identifier included in diagnostic logging.
    :return:
        Estimated signed flow for each row, with ``NaN`` for the first row and
        rows with unusable state, or ``None`` when an estimate is impossible.
    """
    vault_label = vault_id or "<unknown>"
    if total_assets is None or total_supply is None or share_price is None or state_observed is None:
        logger.debug("ERC-4626 flow estimate skipped for %s: complete daily vault-state columns or freshness marker missing", vault_label)
        return None

    # The calculation is only meaningful between consecutive daily states.
    # Sparse scanner observations would silently combine several days into one
    # interval and then make complete period windows impossible to establish.
    observed_days = timestamp_ns // NANOSECONDS_PER_DAY
    day_steps = np.diff(observed_days)
    if (day_steps == 0).any():
        logger.debug("ERC-4626 flow estimate skipped for %s: duplicate daily vault-state rows", vault_label)
        return None
    if (day_steps != 1).any():
        logger.debug("ERC-4626 flow estimate skipped for %s: vault states are not a consecutive daily series", vault_label)
        return None

    # A more granular Deposit/Withdraw event index could recover separate gross
    # flows and event counts. It is intentionally out of scope here: this path
    # uses only the total-assets, total-supply and share-price state snapshots.
    estimated_net_flow = np.full(len(timestamp_ns), np.nan)
    with np.errstate(invalid="ignore", over="ignore"):
        estimated_net_flow[1:] = np.diff(total_assets) - total_supply[:-1] * np.diff(share_price)

    # A day-to-day change is usable only when both endpoint states are valid
    # and both were really observed. A forward-filled day repeats yesterday's
    # state, and would otherwise produce a fake zero flow.
    valid_state = _get_valid_erc4626_flow_states(total_assets, total_supply, share_price)
    observed_intervals = np.zeros(len(timestamp_ns), dtype=bool)
    observed_intervals[1:] = state_observed[1:] & state_observed[:-1]
    valid = observed_intervals.copy()
    valid[1:] &= valid_state[1:] & valid_state[:-1]
    rejected_interval_count = int((observed_intervals & ~valid).sum())
    if rejected_interval_count:
        logger.debug(
            "ERC-4626 flow estimate rejected %d/%d observed intervals for %s because vault accounting states were invalid or inconsistent",
            rejected_interval_count,
            int(observed_intervals.sum()),
            vault_label,
        )
    estimated_net_flow[~valid] = np.nan

    # Suppress floating-point cancellation dust without hiding economically
    # meaningful small flows. Scanner state values are already floating point.
    with np.errstate(invalid="ignore"):
        dust_tolerance = np.maximum(np.abs(total_assets) * 1e-12, 1e-9)
        estimated_net_flow[np.abs(estimated_net_flow) <= dust_tolerance] = 0.0
    return estimated_net_flow


def _calculate_flow_window(
    timestamp_ns: np.ndarray,
    flows: Mapping[str, np.ndarray],
    *,
    days: int,
    now_: pd.Timestamp,
) -> _FlowWindow:
    """Aggregate one complete calendar-day flow window.

    A usable window contains exactly one row for every UTC calendar day in
    ``(now_ - days, now_]``. The signed result accepts either complete
    directional amounts or a complete signed source column. Gross values
    additionally require complete event counts, which are the current
    evidence that individual events were extracted rather than aggregate
    counters inferred.

    :param timestamp_ns:
        Daily row timestamps in nanoseconds, ascending. These are all rows of
        the vault, including rows whose share price is unusable.
    :param flows:
        Optional directional, count and signed flow columns as ``float64``
        arrays aligned with ``timestamp_ns``. Historical directional column
        names contain ``usd``; the ERC-4626 signed estimate is denominated in
        its stablecoin.
    :param days:
        Number of complete UTC calendar days to aggregate.
    :param now_:
        Last UTC day included in the flow window.
    :return:
        Canonical aggregated values. Incomplete windows have no signed flow;
        gross directional fields additionally require complete individual
        event counts.
    """
    # Rows strictly after the cutoff and at or before now_. With sorted
    # timestamps, two binary searches replace a boolean mask over the frame.
    now_ns = now_.value
    cutoff_ns = (now_ - pd.Timedelta(days=days)).value
    window_start = np.searchsorted(timestamp_ns, cutoff_ns, side="right")
    window_end = np.searchsorted(timestamp_ns, now_ns, side="right")
    if window_end - window_start != days:
        return _FlowWindow()

    # With exactly `days` rows, the window is complete only when they fall on
    # the `days` consecutive calendar days ending on now_'s day, one each.
    window_days = timestamp_ns[window_start:window_end] // NANOSECONDS_PER_DAY
    last_day = now_ns // NANOSECONDS_PER_DAY
    if not np.array_equal(window_days, np.arange(last_day - days + 1, last_day + 1)):
        return _FlowWindow()

    def complete_columns(columns: tuple[str, ...]) -> list[np.ndarray] | None:
        # A missing column or any missing day makes this source unusable,
        # without affecting the alternative signed-flow source.
        if not all(column in flows for column in columns):
            return None
        values = [flows[column][window_start:window_end] for column in columns]
        return values if all(not np.isnan(value).any() for value in values) else None

    directional_amounts = complete_columns(FLOW_AMOUNT_COLUMNS)
    if directional_amounts is not None:
        deposits, withdrawals = directional_amounts
        deposit_value = float(deposits.sum())
        redeem_value = float(withdrawals.sum())
        flow_value = deposit_value - redeem_value
        counts = complete_columns(FLOW_COUNT_COLUMNS)
        if counts is not None:
            deposit_counts, withdrawal_counts = counts
            return _FlowWindow(
                flow_value=flow_value,
                deposit_value=deposit_value,
                redeem_value=redeem_value,
                deposit_count=int(deposit_counts.sum()),
                redemption_count=int(withdrawal_counts.sum()),
            )
        return _FlowWindow(flow_value=flow_value)

    signed_flow = complete_columns((FLOW_VALUE_COLUMN,))
    if signed_flow is not None:
        return _FlowWindow(flow_value=float(signed_flow[0].sum()))
    return _FlowWindow()


def _get_netflow_reference_timestamp(
    now_: pd.Timestamp,
    *,
    exclude_current_utc_day: bool,
) -> pd.Timestamp:
    """Return the last completed flow-observation timestamp for a vault.

    Native sources can publish a current-day row whose deposit and redemption
    values remain provisional. In that case, flow windows must stop at the
    preceding UTC day while the surrounding performance periods continue to
    use their latest price observation.

    :param now_:
        Latest available vault observation timestamp.
    :param exclude_current_utc_day:
        Whether the source marks its current UTC-day flow values provisional.
    :return:
        Timestamp of the final day eligible for flow aggregation.
    """
    if exclude_current_utc_day and now_.date() == native_datetime_utc_now().date():
        return now_ - pd.Timedelta(days=1)
    return now_


def _attach_period_flow_metrics(
    period_results: list[PeriodMetrics],
    timestamp_ns: np.ndarray,
    flows: Mapping[str, np.ndarray],
    *,
    now_: pd.Timestamp,
    exclude_current_utc_day: bool,
) -> None:
    """Attach signed flow and optional gross event data to period results.

    Each fixed lookback uses its full calendar-day window. Lifetime remains
    unset because price history does not establish the beginning of available
    flow coverage. Flow windows can end one day before performance windows for
    sources whose current UTC-day counters are provisional.

    :param period_results:
        Performance results to enrich in place.
    :param timestamp_ns:
        Daily row timestamps in nanoseconds, ascending.
    :param flows:
        Optional signed flow, directional amount and individual event-count
        columns as ``float64`` arrays aligned with ``timestamp_ns``. Pass the
        ERC-4626 estimate under :data:`FLOW_VALUE_COLUMN` when one was derived.
    :param now_:
        Latest vault observation timestamp.
    :param exclude_current_utc_day:
        Whether current-day flow observations are provisional.
    :return:
        ``None``. ``period_results`` is updated in place.
    """
    if len(timestamp_ns) == 0 or not _has_flow_values(flows):
        return
    flow_now = _get_netflow_reference_timestamp(now_, exclude_current_utc_day=exclude_current_utc_day)
    for result in period_results:
        if result.period == "lifetime":
            continue
        lookback, _ = LOOKBACK_AND_TOLERANCES[result.period]
        first_day = (flow_now - lookback).normalize()
        days = (flow_now.normalize() - first_day).days
        flow = _calculate_flow_window(timestamp_ns, flows, days=days, now_=flow_now)
        result.flow_value = flow.flow_value
        result.deposit_value = flow.deposit_value
        result.redeem_value = flow.redeem_value
        result.deposit_count = flow.deposit_count
        result.redemption_count = flow.redemption_count


def _calculate_netflow_metrics(
    timestamp_ns: np.ndarray,
    flows: Mapping[str, np.ndarray],
    period_results: list[PeriodMetrics],
    now_: pd.Timestamp | None = None,
    *,
    exclude_current_utc_day: bool = False,
) -> list[NetflowMetrics] | None:
    """Calculate legacy fixed-window flow metrics.

    The 7d and 30d entries alias the canonical 1W and 1M flow fields. The 1d
    entry is calculated directly because there is no matching period result.

    :param timestamp_ns:
        Daily row timestamps in nanoseconds, ascending.
    :param flows:
        Optional daily flow columns as ``float64`` arrays aligned with
        ``timestamp_ns``.
    :param period_results:
        Canonical results from which to fill the 7d and 30d aliases.
    :param now_:
        Latest vault observation timestamp, defaulting to the final row.
    :param exclude_current_utc_day:
        Whether current-day flow observations are provisional.
    :return:
        Legacy 1d, 7d and 30d records, or ``None`` without flow data.
    """
    if not _has_flow_values(flows):
        return None
    if now_ is None:
        now_ = pd.Timestamp(int(timestamp_ns.max()))
    flow_now = _get_netflow_reference_timestamp(now_, exclude_current_utc_day=exclude_current_utc_day)
    day_flow = _calculate_flow_window(timestamp_ns, flows, days=1, now_=flow_now)
    day_metrics = NetflowMetrics(
        period="1d",
        deposit_count=day_flow.deposit_count,
        withdrawal_count=day_flow.redemption_count,
        deposit_usd=day_flow.deposit_value,
        withdrawal_usd=day_flow.redeem_value,
        net_flow_usd=day_flow.flow_value,
        data_complete=day_flow.flow_value is not None,
    )
    aliases = []
    for label, canonical_period in (("7d", "1W"), ("30d", "1M")):
        metrics = get_period_metrics(period_results, canonical_period)
        assert metrics is not None, f"{canonical_period} period result missing"
        data_complete = metrics.flow_value is not None
        aliases.append(
            NetflowMetrics(
                period=label,
                deposit_count=metrics.deposit_count,
                withdrawal_count=metrics.redemption_count,
                deposit_usd=metrics.deposit_value,
                withdrawal_usd=metrics.redeem_value,
                net_flow_usd=metrics.flow_value,
                data_complete=data_complete,
            )
        )
    return [day_metrics, *aliases]


@dataclass(slots=True)
class _PeriodInputs:
    """One vault's price, return and TVL series as NumPy arrays.

    :func:`calculate_period_metrics` runs six times per vault, once for each
    lookback in :data:`LOOKBACK_AND_TOLERANCES`. Slicing pandas objects by
    timestamp label costs tens of microseconds per operation, and that
    overhead dominated the whole metrics export. The same lookups on sorted
    ``int64`` nanosecond arrays are binary searches with
    :func:`numpy.searchsorted`, so the series are converted once per vault
    and shared by all periods.

    Every ``*_ns`` array is sorted ascending. Value arrays are ``float64``
    and use ``NaN`` for a missing value.
    """

    #: Sparse share-price observation times, in nanoseconds.
    observation_ns: np.ndarray

    #: The same observation times as ``datetime64`` in the source index
    #: unit. Timestamps written to :class:`PeriodMetrics` are created from
    #: these, so they keep the unit the previous pandas code produced.
    observation_times: np.ndarray

    #: Sparse share-price observations.
    observation_prices: np.ndarray

    #: Regular calendar-day timestamps of the forward-filled daily prices.
    daily_ns: np.ndarray

    #: Forward-filled daily share prices.
    daily_prices: np.ndarray

    #: Timestamps of ``daily_returns``. Normally the same array as ``daily_ns``.
    daily_return_ns: np.ndarray

    #: Daily percentage returns of ``daily_prices``; the first value is ``NaN``.
    daily_returns: np.ndarray

    #: Timestamps of the TVL observations. TVL comes from every price row,
    #: including rows whose share price is unusable, so it has its own times.
    tvl_ns: np.ndarray

    #: Total value locked per TVL observation.
    tvl: np.ndarray

    #: Timestamps of the regular daily utilisation series, if any.
    utilisation_ns: np.ndarray | None = None

    #: Forward-filled daily utilisation for lending vaults, if any.
    utilisation: np.ndarray | None = None

    #: Native fee-basis share prices aligned with ``observation_ns``, for the
    #: USD view of an ETH/BTC vault.
    native_fee_prices: np.ndarray | None = None

    #: USD-per-underlying exchange rates aligned with ``observation_ns``.
    exchange_rates: np.ndarray | None = None

    #: Net value of a single investment, aligned with the share-price observations.
    net_values: np.ndarray | None = None


def _datetime_index_to_ns(index: pd.Index) -> np.ndarray:
    """Convert a timestamp index to ``int64`` nanoseconds.

    :param index:
        A :class:`pandas.DatetimeIndex` in any resolution.
    :return:
        Nanoseconds since the Unix epoch.
    """
    return pd.DatetimeIndex(index).as_unit("ns").asi8


def _series_to_float_array(series: pd.Series) -> np.ndarray:
    """Convert a numeric series to ``float64`` with ``NaN`` for missing values.

    ``pd.to_numeric(errors="coerce")`` runs first so that a non-numeric value
    becomes missing instead of raising during the ``float64`` conversion. Arrow nulls and IEEE ``NaN`` values
    both become ``NaN``.

    :param series:
        Numeric, Arrow-backed or object series.
    :return:
        ``float64`` array of the same length.
    """
    return pd.to_numeric(series, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)


def _resample_daily_last_forward_filled(timestamp_ns: np.ndarray, values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Regularise sorted observations to one value per calendar day.

    This is the array form of ``series.resample("D").last().ffill()`` for a
    series without missing values: each UTC calendar day takes its last
    observation, and days without observations repeat the previous day.

    :param timestamp_ns:
        Observation times in nanoseconds, ascending.
    :param values:
        Observed values without ``NaN``.
    :return:
        Midnight timestamps of every calendar day from the first to the last
        observation, and the value for each of those days.
    """
    if len(timestamp_ns) == 0:
        return np.empty(0, dtype="int64"), np.empty(0, dtype="float64")
    days = timestamp_ns // NANOSECONDS_PER_DAY
    # Index of the last observation on each day that has observations.
    last_of_day = np.flatnonzero(np.append(days[1:] != days[:-1], True))
    observed_days = days[last_of_day]
    calendar_days = np.arange(observed_days[0], observed_days[-1] + 1)
    # For each calendar day, the most recent observed day at or before it.
    # This is the forward fill.
    source = np.searchsorted(observed_days, calendar_days, side="right") - 1
    return calendar_days * NANOSECONDS_PER_DAY, values[last_of_day][source]


def _prepare_daily_share_price_arrays(observation_ns: np.ndarray, observation_prices: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Array form of :func:`prepare_daily_share_price_series`.

    The caller passes observations that are already sanitised with
    :func:`~eth_defi.research.wrangle_vault_prices.sanitise_share_price_observations`
    semantics, without missing values and sorted by time, so they are not
    sanitised or sorted again.

    :param observation_ns:
        Valid share-price observation times in nanoseconds, ascending.
    :param observation_prices:
        Valid share prices.
    :return:
        Daily timestamps, forward-filled daily prices and daily returns. The
        first return is ``NaN`` because no preceding daily price exists.
    """
    daily_ns, daily_prices = _resample_daily_last_forward_filled(observation_ns, observation_prices)
    daily_returns = np.full(len(daily_prices), np.nan)
    # Same arithmetic as pandas pct_change(): a zero previous price yields
    # inf or NaN, which the risk metrics later discard as non-finite.
    with np.errstate(divide="ignore", invalid="ignore"):
        daily_returns[1:] = daily_prices[1:] / daily_prices[:-1] - 1
    return daily_ns, daily_prices, daily_returns


def _period_inputs_from_series(
    share_price_hourly: pd.Series,
    share_price_daily: pd.Series,
    daily_returns: pd.Series,
    tvl: pd.Series,
    *,
    utilisation: pd.Series | None = None,
    native_fee_share_price: pd.Series | None = None,
    exchange_rate: pd.Series | None = None,
) -> _PeriodInputs:
    """Convert the pandas period inputs to :class:`_PeriodInputs`.

    Used by the public pandas entry points :func:`calculate_period_metrics`
    and :func:`calculate_period_results`. The lifetime export builds
    :class:`_PeriodInputs` directly from its arrays and skips this conversion.

    :return:
        Array inputs for :func:`_calculate_period_metrics_from_arrays`.
    :raises ValueError:
        If the USD fee-basis prices and exchange rates are not supplied
        together, or are not aligned with ``share_price_hourly``. The array
        path looks them up by position, so misalignment would silently read
        the wrong values. Also raised when a series index is not sorted by
        time or contains ``NaT``: binary search on such an index returns
        plausible but wrong results, where ``Index.asof()`` used to fail.
    """
    for name, series in (("share_price_hourly", share_price_hourly), ("share_price_daily", share_price_daily), ("daily_returns", daily_returns), ("tvl", tvl), ("utilisation", utilisation)):
        if series is not None and (series.index.hasnans or not series.index.is_monotonic_increasing):
            raise ValueError(f"{name} index must be sorted by time without NaT")
    if (native_fee_share_price is None) != (exchange_rate is None):
        raise ValueError("native_fee_share_price and exchange_rate must be supplied together")
    if native_fee_share_price is not None and not native_fee_share_price.index.equals(share_price_hourly.index):
        raise ValueError("native_fee_share_price must align with share_price_hourly")
    if exchange_rate is not None and not exchange_rate.index.equals(share_price_hourly.index):
        raise ValueError("exchange_rate must align with share_price_hourly")

    return _PeriodInputs(
        observation_ns=_datetime_index_to_ns(share_price_hourly.index),
        observation_times=share_price_hourly.index.to_numpy(),
        observation_prices=_series_to_float_array(share_price_hourly),
        daily_ns=_datetime_index_to_ns(share_price_daily.index),
        daily_prices=_series_to_float_array(share_price_daily),
        daily_return_ns=_datetime_index_to_ns(daily_returns.index),
        daily_returns=_series_to_float_array(daily_returns),
        tvl_ns=_datetime_index_to_ns(tvl.index),
        tvl=_series_to_float_array(tvl),
        utilisation_ns=_datetime_index_to_ns(utilisation.index) if utilisation is not None else None,
        utilisation=_series_to_float_array(utilisation) if utilisation is not None else None,
        native_fee_prices=_series_to_float_array(native_fee_share_price) if native_fee_share_price is not None else None,
        exchange_rates=_series_to_float_array(exchange_rate) if exchange_rate is not None else None,
    )


def _pear_net_values(prices: np.ndarray, fees: FeeData, minimum_withdrawal_fee: Decimal | float | None) -> np.ndarray | None:
    """Estimate the redemption value of a single 10,000 USDC deposit in Pear.

    A holder keeps the original cost basis across every lookback. Pear charges
    performance fees on gains and withdrawal fees on gross proceeds. See
    :class:`~eth_defi.erc_4626.vault_protocol.pear.vault.PearVault`.

    :param prices: Chronological share prices in USDC.
    :param fees: Latest configured rates before fee-mode adjustments.
    :param minimum_withdrawal_fee: Minimum charge in USDC for a full redemption.
    :return: Initial deposit followed by net proceeds in USDC, or ``None``
        when the initial price or fee terms cannot support the estimate.
    """
    if len(prices) < 2 or prices[0] <= 0:
        return None
    if fees.fee_mode != VaultFeeMode.externalised or fees.management != 0 or fees.deposit != 0:
        return None
    if fees.performance is None or fees.withdraw is None:
        return None
    if isinstance(minimum_withdrawal_fee, bool) or not isinstance(minimum_withdrawal_fee, (int, float, Decimal)):
        return None
    if isinstance(minimum_withdrawal_fee, Decimal) and not minimum_withdrawal_fee.is_finite():
        return None
    minimum_fee = float(minimum_withdrawal_fee)
    if not math.isfinite(minimum_fee) or minimum_fee < 0:
        return None

    proceeds = PEAR_EXAMPLE_DEPOSIT * (prices / prices[0])
    performance = np.maximum(proceeds - PEAR_EXAMPLE_DEPOSIT, 0) * fees.performance
    withdrawal = np.maximum(proceeds * fees.withdraw, minimum_fee)
    values = np.maximum(proceeds - performance - withdrawal, 0)
    # A window starting at the first observation includes the full exit cost.
    # Later windows compare two possible payouts for the same shares.
    values[0] = PEAR_EXAMPLE_DEPOSIT
    return values


def _calculate_period_metrics_from_arrays(
    period: Period,
    gross_fee_data: FeeData,
    net_fee_data: FeeData,
    inputs: _PeriodInputs,
    now_: pd.Timestamp,
) -> PeriodMetrics:
    """Calculate metrics for one period from array inputs.

    This is the implementation behind :func:`calculate_period_metrics`; see
    that function for the metric definitions. The metrics are defined with
    pandas label operations; each one is computed here as an equivalent
    binary search on sorted nanosecond timestamps:

    - ``index.asof(t)``, the last label at or before ``t``, is position
      ``searchsorted(ns, t, "right") - 1``; ``-1`` means no such label.
    - ``series.loc[a:b]`` is positions ``searchsorted(ns, a, "left")`` up to
      ``searchsorted(ns, b, "right")``. With duplicate timestamps this still
      starts at the first duplicate, like the label slice.

    Timestamps, durations, error messages and number types in the result match
    the pandas definitions exactly, because they are published in the vault
    JSON.

    :param period:
        Period identifier (1W, 1M, 3M, 6M, 1Y, lifetime)
    :param gross_fee_data:
        Fee data before fee mode adjustments
    :param net_fee_data:
        Fee data after fee mode adjustments (for net return calculations)
    :param inputs:
        The vault's price, return and TVL arrays.
    :param now_:
        The reference timestamp (usually the last timestamp in the data)
    :return:
        PeriodMetrics dataclass with calculated metrics
    """
    observation_ns = inputs.observation_ns
    observation_count = len(observation_ns)
    if observation_count == 0:
        return PeriodMetrics(period=period, period_end_at=now_, error_reason="Vault has no usable share-price observations")

    period_duration, period_tolerance = LOOKBACK_AND_TOLERANCES[period]

    if period == "lifetime":
        period_start_at = pd.Timestamp(inputs.observation_times[0])
        period_end_at = now_
    else:
        period_start_at = now_ - period_duration
        period_end_at = now_

    # Find the nearest available sample at or before period_start_at
    start_position = int(np.searchsorted(observation_ns, period_start_at.value, side="right")) - 1

    # Handle case where no sample exists at or before period_start_at
    # (i.e. vault is younger than the requested period)
    if start_position < 0:
        # Fall back to the first available sample and clamp period_start_at
        # so it does not precede the first stored price observation.
        start_position = 0
        samples_start_at = pd.Timestamp(inputs.observation_times[0])
        period_start_at = samples_start_at
    else:
        samples_start_at = pd.Timestamp(inputs.observation_times[start_position])

    # The period's observations run from the first row carrying the start
    # timestamp to the end. Several rows can share one timestamp.
    samples_start_ns = observation_ns[start_position]
    first = int(np.searchsorted(observation_ns, samples_start_ns, side="left"))
    raw_samples = observation_count - first

    samples_end_at = pd.Timestamp(inputs.observation_times[-1])
    samples_end_ns = observation_ns[-1]

    if raw_samples < MINIMUM_RETURN_OBSERVATIONS:
        return PeriodMetrics(
            period=period,
            raw_samples=raw_samples,
            period_start_at=period_start_at,
            period_end_at=period_end_at,
            error_reason="Period contained only one sample",
            samples_start_at=samples_start_at,
            samples_end_at=samples_end_at,
        )

    # Check if sample duration exceeds tolerance. Keep a real Timedelta: its
    # text form is part of the published error message.
    sample_duration = samples_end_at - samples_start_at
    if sample_duration > period_tolerance:
        return PeriodMetrics(
            period=period,
            raw_samples=raw_samples,
            period_start_at=period_start_at,
            period_end_at=period_end_at,
            samples_start_at=samples_start_at,
            samples_end_at=samples_end_at,
            error_reason=f"Sample duration {sample_duration} exceeds tolerance {period_tolerance}",
        )

    # The daily curve starts at the last calendar day at or before the first
    # sample, so the risk metrics see the price level in force at that time.
    daily_start = int(np.searchsorted(inputs.daily_ns, samples_start_ns, side="right")) - 1
    if daily_start >= 0:
        # Like the observation window above, a label slice starts at the
        # first of several rows sharing the start timestamp.
        daily_start = int(np.searchsorted(inputs.daily_ns, inputs.daily_ns[daily_start], side="left"))
    if daily_start < 0:
        return PeriodMetrics(
            period=period,
            raw_samples=raw_samples,
            period_start_at=period_start_at,
            period_end_at=period_end_at,
            error_reason="No daily samples available at or before period start",
            samples_start_at=samples_start_at,
            samples_end_at=samples_end_at,
        )
    daily_start_ns = inputs.daily_ns[daily_start]
    daily_end = int(np.searchsorted(inputs.daily_ns, samples_end_ns, side="right"))
    period_samples_daily = inputs.daily_prices[daily_start:daily_end]
    daily_samples = len(period_samples_daily)

    # Extract start and end share prices as Python floats. Python float
    # exponentiation raises OverflowError, which the CAGR cap below relies on;
    # NumPy scalars would silently return inf instead.
    share_price_start = float(inputs.observation_prices[first])
    share_price_end = float(inputs.observation_prices[-1])
    if math.isnan(share_price_start):
        share_price_start = 0
    if math.isnan(share_price_end):
        share_price_end = 0

    # Calculate gross returns
    if share_price_start == 0:
        return PeriodMetrics(
            period=period,
            raw_samples=raw_samples,
            period_start_at=period_start_at,
            period_end_at=period_end_at,
            samples_start_at=samples_start_at,
            samples_end_at=samples_end_at,
            share_price_start=share_price_start,
            share_price_end=share_price_end,
            error_reason="Returns require a non-zero starting share price",
        )
    returns_gross = (share_price_end / share_price_start) - 1

    # Do not turn unknown fees into zero fees. ``calculate_net_profit()``
    # deliberately accepts ``None`` for legacy callers, but an exported net
    # return is only meaningful when the investor-facing fee model is known.
    returns_net = None
    if inputs.net_values is not None:
        opening_value = float(inputs.net_values[first])
        if opening_value > 0:
            returns_net = float(inputs.net_values[-1]) / opening_value - 1
    elif gross_fee_data.fee_mode is not None and net_fee_data.can_calculate_investor_net_performance():
        # The USD view charges fees on the native-denomination price, so a
        # performance fee is never charged on ETH/BTC market appreciation.
        native_prices = inputs.native_fee_prices
        net_return_native = calculate_net_profit(
            start=samples_start_at,
            end=samples_end_at,
            share_price_start=float(native_prices[first]) if native_prices is not None else share_price_start,
            share_price_end=float(native_prices[-1]) if native_prices is not None else share_price_end,
            management_fee_annual=net_fee_data.management,
            performance_fee=net_fee_data.performance,
            deposit_fee=net_fee_data.deposit,
            withdrawal_fee=net_fee_data.withdraw,
            sample_count=raw_samples,
        )
        if inputs.exchange_rates is None:
            returns_net = net_return_native
        else:
            rate_start = float(inputs.exchange_rates[first])
            rate_end = float(inputs.exchange_rates[-1])
            returns_net = (1.0 + net_return_native) * (rate_end / rate_start) - 1.0

    # Calculate CAGR (gross and net)
    # CAGR formula: (1 + return) ^ (1/years) - 1
    years = sample_duration.total_seconds() / (365.25 * 86400)
    base_gross = 1 + returns_gross
    base_net = 1 + returns_net if returns_net is not None else None

    if base_gross < 0 or (base_net is not None and base_net < 0):
        return PeriodMetrics(
            period=period,
            raw_samples=raw_samples,
            period_start_at=period_start_at,
            period_end_at=period_end_at,
            error_reason=f"Gross base ({base_gross}) or net base ({base_net}) negative, cannot compute CAGR ",
            samples_start_at=samples_start_at,
            samples_end_at=samples_end_at,
        )

    # Two real observations can establish an absolute return, even within one
    # day. Annualisation needs substantially more history and must not turn a
    # launch-week return into a one-month or three-month ranking signal.
    annualisation_error_reason = None
    if period == "lifetime":
        if sample_duration < MINIMUM_LIFETIME_CAGR_SAMPLE_DURATION:
            annualisation_error_reason = "Lifetime annualisation requires at least 30 days of observed history"
    elif samples_start_at > now_ - period_duration:
        annualisation_error_reason = f"Annualisation requires a complete {period} observation window"
    if years <= 0:
        annualisation_error_reason = "Annualisation requires observations at distinct timestamps"

    # Eligible windows can still produce extreme extrapolations or overflow.
    # Retain the existing 10,000% publication cap after the history check.
    max_cagr = 100.0  # 10,000%

    # The exponentiation can overflow for extreme base/years combinations
    # (e.g. huge return over a very short period). Catch OverflowError
    # and clamp to max_cagr.
    cagr_gross = cagr_net = None
    if annualisation_error_reason is None:
        try:
            cagr_gross = min(base_gross ** (1 / years) - 1, max_cagr)
        except OverflowError:
            cagr_gross = max_cagr
        if base_net is not None:
            try:
                cagr_net = min(base_net ** (1 / years) - 1, max_cagr)
            except OverflowError:
                cagr_net = max_cagr

    # Forward filling is intentionally accepted for sparse sources such as
    # GMX: unobserved days become flat and accumulated movement lands on the
    # next event day. Volatility and Sharpe are cadence-sensitive approximations.
    # The daily return at daily_start belongs to the preceding day-to-day
    # interval, which begins outside this period. Exclude it consistently for
    # every return-based risk metric: start strictly after daily_start.
    returns_start = int(np.searchsorted(inputs.daily_return_ns, daily_start_ns, side="right"))
    returns_end = int(np.searchsorted(inputs.daily_return_ns, samples_end_ns, side="right"))
    # Volatility and Sharpe share one cleaned return array instead of each
    # re-cleaning the same slice.
    period_daily_returns = _finite_returns(inputs.daily_returns[returns_start:returns_end])
    # A source observation within the first day precedes that day's closing
    # price. Include that real initial movement instead of discarding it as
    # the undefined return before the first daily bucket.
    first_day_end_ns = (samples_start_ns // NANOSECONDS_PER_DAY + 1) * NANOSECONDS_PER_DAY
    first_day_close = int(np.searchsorted(observation_ns, first_day_end_ns, side="left")) - 1
    if daily_samples and observation_ns[first_day_close] > samples_start_ns:
        first_day_return = period_samples_daily[0] / share_price_start - 1
        if np.isfinite(first_day_return):
            period_daily_returns = np.r_[first_day_return, period_daily_returns]
    volatility = _calculate_annualised_volatility_from_clean_returns(period_daily_returns)
    sharpe = _calculate_sharpe_ratio_from_clean_returns(
        period_daily_returns,
        sample_duration=sample_duration,
    )
    if sharpe is not None and not np.isfinite(sharpe):
        sharpe = None

    # K-ratio fits the complete daily wealth path, including its first price.
    # Keep invalid points in the calendar: removing them would change the
    # sampling frequency and manufacture a different fitted path.
    k_ratio = None
    if len(period_samples_daily) >= MINIMUM_K_RATIO_OBSERVATIONS and np.all(np.isfinite(period_samples_daily)) and np.all(period_samples_daily > 0):
        score = calculate_k_ratio(period_samples_daily)
        if math.isfinite(score):
            k_ratio = score

    # Calculate max drawdown directly from share prices.
    # Forward-filled daily prices put every vault on the same calendar while
    # preserving the observed stepwise equity curve.
    period_prices = np.r_[share_price_start, period_samples_daily[~np.isnan(period_samples_daily)]]
    if len(period_prices) >= 2:
        with np.errstate(divide="ignore", invalid="ignore"):
            running_max = np.maximum.accumulate(period_prices)
            drawdown = (period_prices - running_max) / running_max
        # pandas min() skipped NaN from 0/0; nanmin keeps that behaviour.
        # An all-NaN drawdown gives NaN, which the finiteness check turns to 0.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            max_drawdown = np.nanmin(drawdown)  # Most negative value
        if not np.isfinite(max_drawdown):
            max_drawdown = 0
    else:
        max_drawdown = 0

    # Extract TVL metrics.
    # Convert to Python float, and use 0 for missing values, so no NaN
    # reaches PeriodMetrics consumers such as ``tvl or 0``.
    tvl_start_position = int(np.searchsorted(inputs.tvl_ns, samples_start_ns, side="left"))
    tvl_end_position = int(np.searchsorted(inputs.tvl_ns, samples_end_ns, side="right"))
    period_tvl = inputs.tvl[tvl_start_position:tvl_end_position]
    if len(period_tvl) > 0:
        tvl_start = float(period_tvl[0]) if not np.isnan(period_tvl[0]) else 0
        tvl_end = float(period_tvl[-1]) if not np.isnan(period_tvl[-1]) else 0
        present_tvl = period_tvl[~np.isnan(period_tvl)]
        tvl_low = float(present_tvl.min()) if len(present_tvl) else 0
        tvl_high = float(present_tvl.max()) if len(present_tvl) else 0
    else:
        tvl_start = tvl_end = tvl_low = tvl_high = 0

    # Average utilisation for lending vaults. The input is a regular daily
    # series, so the mean is a calendar-day average for the period.
    avg_utilisation = None
    if inputs.utilisation is not None:
        utilisation_start = int(np.searchsorted(inputs.utilisation_ns, daily_start_ns, side="left"))
        utilisation_end = int(np.searchsorted(inputs.utilisation_ns, samples_end_ns, side="right"))
        period_utilisation = inputs.utilisation[utilisation_start:utilisation_end]
        period_utilisation = period_utilisation[~np.isnan(period_utilisation)]
        if len(period_utilisation) > 0:
            avg_utilisation = float(period_utilisation.mean())

    return PeriodMetrics(
        period=period,
        error_reason=None,
        period_start_at=period_start_at,
        period_end_at=period_end_at,
        share_price_start=share_price_start,
        share_price_end=share_price_end,
        raw_samples=raw_samples,
        samples_start_at=samples_start_at,
        samples_end_at=samples_end_at,
        daily_samples=daily_samples,
        returns_gross=returns_gross,
        returns_net=returns_net,
        cagr_gross=cagr_gross,
        cagr_net=cagr_net,
        annualisation_error_reason=annualisation_error_reason,
        volatility=volatility,
        sharpe=sharpe,
        k_ratio=k_ratio,
        max_drawdown=max_drawdown,
        tvl_start=tvl_start,
        tvl_end=tvl_end,
        tvl_low=tvl_low,
        tvl_high=tvl_high,
        avg_utilisation=avg_utilisation,
    )


def calculate_period_metrics(
    period: Period,
    gross_fee_data: FeeData,
    net_fee_data: FeeData,
    share_price_hourly: pd.Series,
    share_price_daily: pd.Series,
    daily_returns: pd.Series,
    tvl: pd.Series,
    now_: pd.Timestamp,
    utilisation: pd.Series | None = None,
    native_fee_share_price: pd.Series | None = None,
    exchange_rate: pd.Series | None = None,
) -> PeriodMetrics:
    """Calculate metrics for one period.

    This pandas entry point converts its inputs with
    :func:`_period_inputs_from_series` and delegates to
    :func:`_calculate_period_metrics_from_arrays`. Batch calculations should
    convert once per vault and call :func:`calculate_period_results` instead.

    K-ratio uses the 2013 convention on the supplied daily price curve, with
    365 observations per year and no additional fee adjustment. See
    :func:`~eth_defi.research.k_ratio.calculate_k_ratio` and :class:`PeriodMetrics`.

    :param period:
        Period identifier (1W, 1M, 3M, 6M, 1Y, lifetime)

    :param gross_fee_data:
        Fee data before fee mode adjustments

    :param net_fee_data:
        Fee data after fee mode adjustments (for net return calculations)

    :param share_price_hourly:
        Sparse source share-price observations with a DatetimeIndex. The
        historical name is retained for API compatibility; the series is not
        assumed to contain every hour.

    :param share_price_daily:
        Regular, forward-filled daily share-price series prepared once for the
        vault with :func:`prepare_daily_share_price_series`. For sparse sources,
        this is an explicit approximation rather than a continuous NAV series.

    :param daily_returns:
        Regular daily returns derived once from ``share_price_daily``. The same
        series must be passed to every period calculation for the vault.
        Unobserved days have zero return and the next observed day receives the
        accumulated movement.

    :param tvl:
        Total value locked series with DatetimeIndex

    :param now_:
        The reference timestamp (usually the last timestamp in the data)

    :param utilisation:
        Optional regular daily utilisation series (lending vaults only,
        values 0.0–1.0). When provided, ``avg_utilisation`` is a calendar-day
        average for the period rather than an observation-frequency average.

    :param native_fee_share_price:
        Optional sparse native-denomination prices aligned to
        ``share_price_hourly``. USD metrics use these values when calculating
        externalised investor fees, so a vault performance fee is never charged
        on ETH/BTC/USD market appreciation.

    :param exchange_rate:
        Optional USD-per-underlying sparse rate series aligned to
        ``share_price_hourly``. Must be supplied together with
        ``native_fee_share_price``.

    :return:
        PeriodMetrics dataclass with calculated metrics
    """
    inputs = _period_inputs_from_series(
        share_price_hourly,
        share_price_daily,
        daily_returns,
        tvl,
        utilisation=utilisation,
        native_fee_share_price=native_fee_share_price,
        exchange_rate=exchange_rate,
    )
    return _calculate_period_metrics_from_arrays(period, gross_fee_data, net_fee_data, inputs, now_)


def _calculate_period_results_from_arrays(
    *,
    gross_fee_data: FeeData,
    net_fee_data: FeeData,
    inputs: _PeriodInputs,
    now_: pd.Timestamp,
) -> list[PeriodMetrics]:
    """Calculate every established period from one set of array inputs.

    :param gross_fee_data:
        Vault fee schedule before fee-mode adjustments.
    :param net_fee_data:
        Investor-facing fee schedule after fee-mode adjustments.
    :param inputs:
        The vault's price, return and TVL arrays, converted once.
    :param now_:
        Last timestamp of the selected metric segment.
    :return:
        One :class:`PeriodMetrics` instance for each established lookback.
    """
    return [_calculate_period_metrics_from_arrays(period, gross_fee_data, net_fee_data, inputs, now_) for period in LOOKBACK_AND_TOLERANCES]


def calculate_period_results(
    *,
    gross_fee_data: FeeData,
    net_fee_data: FeeData,
    share_price_observations: pd.Series,
    share_price_daily: pd.Series,
    daily_returns: pd.Series,
    tvl: pd.Series,
    now_: pd.Timestamp,
    utilisation: pd.Series | None = None,
    native_fee_share_price: pd.Series | None = None,
    exchange_rate: pd.Series | None = None,
) -> list[PeriodMetrics]:
    """Calculate every established period from paired sparse and daily inputs.

    The sparse observations preserve the established endpoint, raw-sample and
    fee semantics. The daily curve is independently supplied for volatility,
    Sharpe, K-ratio and drawdown. USD metrics reuse this helper with native fee-basis
    prices and matching USD-per-underlying rates.

    The pandas inputs are converted to arrays once and shared by all six
    periods; see :func:`_calculate_period_metrics_from_arrays`.

    :param gross_fee_data:
        Vault fee schedule before fee-mode adjustments.
    :param net_fee_data:
        Investor-facing fee schedule after fee-mode adjustments.
    :param share_price_observations:
        Sparse real price observations used for period endpoints.
    :param share_price_daily:
        Regular covered daily price curve used for risk metrics.
    :param daily_returns:
        Daily returns derived from ``share_price_daily``.
    :param tvl:
        TVL curve aligned to the selected metric view.
    :param now_:
        Last timestamp of the selected contiguous metric segment.
    :param utilisation:
        Optional regular daily utilisation curve.
    :param native_fee_share_price:
        Optional native sparse fee-basis prices for a converted USD view.
    :param exchange_rate:
        Optional sparse USD-per-underlying rates for a converted USD view.
    :return:
        One :class:`PeriodMetrics` instance for each established lookback.
    """
    inputs = _period_inputs_from_series(
        share_price_observations,
        share_price_daily,
        daily_returns,
        tvl,
        utilisation=utilisation,
        native_fee_share_price=native_fee_share_price,
        exchange_rate=exchange_rate,
    )
    return _calculate_period_results_from_arrays(gross_fee_data=gross_fee_data, net_fee_data=net_fee_data, inputs=inputs, now_=now_)


def calculate_crypto_usd_period_results(
    *,
    context: CryptoUSDConversionContext,
    vault_id: str,
    native_share_price_observations: pd.Series,
    native_daily_share_prices: pd.Series,
    native_total_assets: pd.Series,
    gross_fee_data: FeeData,
    net_fee_data: FeeData,
) -> list[USDPeriodMetrics] | None:
    """Calculate JSON-only USD period metrics for an ETH/BTC crypto vault.

    A provider-rate gap longer than the configured bounded fill creates a new
    segment. This function uses only the latest contiguous covered segment and
    filters sparse real vault observations to it before calculating endpoints
    or fees. Stablecoin vaults return ``None`` and retain their native metrics.

    :param context:
        Prepared crypto conversion rates and vault denomination mapping.
    :param vault_id:
        Common ``chain-address`` vault identifier.
    :param native_share_price_observations:
        Sparse real native share-price observations.
    :param native_daily_share_prices:
        Existing forward-filled native daily share-price curve.
    :param native_total_assets:
        Sparse native total-assets observations.
    :param gross_fee_data:
        Vault fee schedule before fee-mode adjustments.
    :param net_fee_data:
        Investor-facing fee schedule after fee-mode adjustments.
    :return:
        USD period metrics for ETH/BTC with USD-per-underlying endpoint rates,
        an errored list when rate input is unavailable, or ``None`` for
        non-crypto-denominated records.
    """
    family = context.vault_families.get(vault_id)
    if family not in {"eth", "btc"}:
        return None

    error_reason = context.errors_by_family.get(family)
    rates = context.rates_by_family.get(family)
    if error_reason is not None or rates is None or rates.empty:
        return _build_usd_rate_error_results(error_reason or USD_RATE_ERROR_MISSING_SERIES)

    segment = _get_latest_contiguous_rate_segment(rates)
    if segment is None:
        return _build_usd_rate_error_results(USD_RATE_ERROR_INSUFFICIENT_COVERAGE)
    segment_start, segment_end = segment

    sparse_dates = native_share_price_observations.index.normalize()
    sparse_rates = rates.reindex(sparse_dates)
    sparse_mask = (sparse_dates >= segment_start) & (sparse_dates <= segment_end) & sparse_rates.notna().to_numpy()
    native_sparse = sanitise_share_price_observations(native_share_price_observations.loc[sparse_mask]).dropna()
    # Price rows occasionally have several observations with the same block
    # timestamp. Preserve the last value, matching daily resampling semantics,
    # before endpoint lookups use timestamp labels.
    native_sparse = native_sparse.loc[~native_sparse.index.duplicated(keep="last")]
    rate_sparse = pd.Series(
        rates.reindex(native_sparse.index.normalize()).to_numpy(),
        index=native_sparse.index,
        dtype="float64",
    )
    if native_sparse.empty:
        return _build_usd_rate_error_results(USD_RATE_ERROR_INSUFFICIENT_COVERAGE)

    daily_native = native_daily_share_prices.loc[segment_start:segment_end]
    daily_rates = rates.loc[segment_start:segment_end]
    daily_rates = daily_rates.reindex(daily_native.index)
    if daily_native.empty or daily_rates.isna().any():
        return _build_usd_rate_error_results(USD_RATE_ERROR_INSUFFICIENT_COVERAGE)
    daily_usd = daily_native * daily_rates
    daily_returns = daily_usd.pct_change(fill_method=None)

    native_tvl = pd.to_numeric(native_total_assets, errors="coerce")
    tvl_dates = native_tvl.index.normalize()
    tvl_rates = rates.reindex(tvl_dates)
    tvl_mask = (tvl_dates >= segment_start) & (tvl_dates <= segment_end) & tvl_rates.notna().to_numpy()
    usd_tvl = pd.Series(
        native_tvl.loc[tvl_mask].to_numpy() * tvl_rates.loc[tvl_mask].to_numpy(),
        index=native_tvl.index[tvl_mask],
        dtype="float64",
    )
    usd_sparse = native_sparse * rate_sparse
    metrics = calculate_period_results(
        gross_fee_data=gross_fee_data,
        net_fee_data=net_fee_data,
        share_price_observations=usd_sparse,
        share_price_daily=daily_usd,
        daily_returns=daily_returns,
        tvl=usd_tvl,
        now_=usd_sparse.index[-1],
        native_fee_share_price=native_sparse,
        exchange_rate=rate_sparse,
    )
    return _attach_usd_exchange_rates(metrics, rate_sparse)


def _get_latest_contiguous_rate_segment(rates: pd.Series) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """Find the latest contiguous non-null effective-rate segment.

    :param rates:
        Daily bounded USD-per-underlying rate series.
    :return:
        Inclusive start and end timestamps of the latest contiguous coverage,
        or ``None`` when no valid rate exists.
    """
    valid = rates.dropna()
    if valid.empty:
        return None
    discontinuities = valid.index.to_series().diff().gt(pd.Timedelta(days=1))
    segment_id = discontinuities.cumsum()
    latest_segment = valid.loc[segment_id == segment_id.iloc[-1]]
    return latest_segment.index[0], latest_segment.index[-1]


def _attach_usd_exchange_rates(
    metrics: list[PeriodMetrics],
    exchange_rates: pd.Series,
) -> list[USDPeriodMetrics]:
    """Attach endpoint USD-underlying prices to converted metric records.

    :param metrics:
        Converted period metrics before endpoint-rate metadata is attached.
    :param exchange_rates:
        Sparse USD-per-underlying rates aligned to metric samples.
    :return:
        JSON-only USD period metrics with endpoint conversion prices.
    """
    results: list[USDPeriodMetrics] = []
    for metric in metrics:
        if metric.samples_start_at is None or metric.samples_end_at is None:
            exchange_rate_start = None
            exchange_rate_end = None
        else:
            exchange_rate_start = float(exchange_rates.loc[metric.samples_start_at])
            exchange_rate_end = float(exchange_rates.loc[metric.samples_end_at])
        results.append(
            USDPeriodMetrics(
                **asdict(metric),
                exchange_rate_start=exchange_rate_start,
                exchange_rate_end=exchange_rate_end,
            )
        )
    return results


def _build_usd_rate_error_results(error_reason: str) -> list[USDPeriodMetrics]:
    """Create the full expected USD period list for unavailable rate input.

    :param error_reason:
        Stable operator-facing exchange-rate error message.
    :return:
        Errored metrics for every established period.
    """
    return [USDPeriodMetrics(period=period, error_reason=error_reason) for period in LOOKBACK_AND_TOLERANCES]


def apply_abnormal_value_checks(
    risk: VaultTechnicalRisk,
    notes: str,
    flags: set[VaultFlag],
    current_nav: USDollarAmount | None = None,
    current_share_price: float | None = None,
    three_months_volatility: Percent | None = None,
) -> tuple[VaultTechnicalRisk, str, set[VaultFlag]]:
    """Check for broken vaults by detecting abnormal metric values.

    Automatically blacklists vaults with unrealistic TVL, share price,
    or volatility. These thresholds catch broken smart contracts and
    low-TVL vaults that produce meaningless metrics.

    Called multiple times as more metrics become available
    (first with NAV/price, then again after 3M volatility is computed).

    :param risk:
        Current risk classification.

    :param notes:
        Current notes string.

    :param flags:
        Current vault flags set.

    :param current_nav:
        Current TVL in USD. Checked against :py:data:`MAX_VALID_NAV`.

    :param current_share_price:
        Current share price. Checked against :py:data:`MAX_VALID_SHARE_PRICE`.

    :param three_months_volatility:
        3-month annualised volatility. Checked against :py:data:`MAX_VALID_VOLATILITY`.
        Catches low-TVL Hyperliquid vaults with one or few trades that
        produce extreme volatility numbers.

    :return:
        Updated (risk, notes, flags) tuple.
    """

    def _has_numeric_value(value: float | None) -> bool:
        """Check if a value is present before numeric comparisons."""
        return value is not None and not pd.isna(value)

    def _ensure_mutable_flags(flags):
        # TODO: Hack to break somewhere reused empty set object
        # which gets shared across all vaults
        if not flags:
            return set()
        return flags

    if _has_numeric_value(current_nav) and current_nav > MAX_VALID_NAV:
        risk = VaultTechnicalRisk.blacklisted
        notes = ABNORMAL_TVL
        flags = _ensure_mutable_flags(flags)
        flags.add(VaultFlag.abnormal_tvl)

    if _has_numeric_value(current_share_price) and current_share_price > MAX_VALID_SHARE_PRICE:
        risk = VaultTechnicalRisk.blacklisted
        notes = ABNORMAL_SHARE_PRICE
        flags = _ensure_mutable_flags(flags)
        flags.add(VaultFlag.abnormal_share_price)

    if _has_numeric_value(three_months_volatility) and three_months_volatility > MAX_VALID_VOLATILITY:
        risk = VaultTechnicalRisk.blacklisted
        notes = ABNORMAL_VOLATILITY
        flags = _ensure_mutable_flags(flags)
        flags.add(VaultFlag.abnormal_volatility)

    return risk, notes, flags


def apply_morpho_not_in_api_check(
    risk: VaultTechnicalRisk | None,
    notes: str | None,
    flags: set[VaultFlag],
) -> tuple[VaultTechnicalRisk | None, str | None, set[VaultFlag]]:
    """Blacklist Morpho vaults missing from Morpho API.

    Dynamic scan flags are not visible to :py:func:`get_vault_risk`, because
    that helper only reads the static manual flag table. This helper handles the
    Morpho-specific dynamic blacklist flag before metrics export.

    :param risk:
        Current risk classification.
    :param notes:
        Current note, if any. Existing notes have priority.
    :param flags:
        Dynamic flags collected during vault scan.

    :return:
        Updated risk, notes, and flags.
    """
    if VaultFlag.not_in_morpho_api in flags:
        risk = VaultTechnicalRisk.blacklisted
        if not notes:
            notes = NOT_IN_MORPHO_API

    return risk, notes, flags


def apply_bad_flag_check(
    risk: VaultTechnicalRisk | None,
    notes: str | None,
    flags: set[VaultFlag],
) -> tuple[VaultTechnicalRisk | None, str | None, set[VaultFlag]]:
    """Blacklist vaults that carry scanned bad flags.

    Scan-time flags may come from protocol adapters and are not visible to
    :py:func:`get_vault_risk`, which only checks the static manual flag table.
    Any flag listed in :py:data:`eth_defi.vault.flag.BAD_FLAGS` means the vault
    must not be exported as a normal investable row.

    :param risk:
        Current risk classification.

    :param notes:
        Current note, if any. Existing notes are preserved.

    :param flags:
        Scan-time and manual flags collected for the vault.

    :return:
        Updated risk, notes, and flags.
    """
    bad_flags = flags & BAD_FLAGS
    if bad_flags:
        risk = VaultTechnicalRisk.blacklisted
        if not notes:
            notes = format_bad_flag_note(bad_flags)

    return risk, notes, flags


def resolve_lagoon_warnings(
    vault_address: HexAddress | str,
    chain_id: int,
    notes: str | None,
    flags: set[VaultFlag],
    display_flags: list[dict[str, str]],
) -> tuple[VaultTechnicalRisk | None, str | None, list[dict[str, str]]]:
    """Blacklist a Lagoon vault only through a manual entry.

    Lagoon curators hide, close and pause genuine vaults, so automatic checks
    warn instead of blacklisting. Several of those checks set the blacklist
    themselves, so correct the result once, after all of them, rather than
    exempting Lagoon from each. Any stored ``_risk`` is ignored, because it can
    predate this rule.

    The warnings also go to the display list, where a user interface can show
    them even when a manual note replaces the automatic one.

    Used for freshly calculated rows by :py:func:`calculate_vault_record` and
    for replayed rows by
    :py:func:`eth_defi.vault.top_vaults_json.refresh_lagoon_fallback_record`.

    :param vault_address: Vault address in any casing.
    :param chain_id: EVM chain ID.
    :param notes: Note after the automatic checks.
    :param flags: Flags after the automatic checks. Not changed.
    :param display_flags: Warnings already listed for display. Not changed.
    :return: Risk from the manual tables, the manual note or ``notes``, and the
        extended display list.
    """
    manual_flags = get_vault_special_flags(vault_address, LAGOON_PROTOCOL_NAME)
    notes = get_notes(vault_address, chain_id=chain_id, protocol_name=LAGOON_PROTOCOL_NAME, include_defaults=False) or notes
    listed_types = {entry["type"] for entry in display_flags}
    automatic = {flag for flag in flags if flag.value not in listed_types}
    data_quality = (automatic & BAD_FLAGS) - manual_flags - {VaultFlag.paused}
    display_flags = [
        *display_flags,
        *make_vault_display_flags(
            red_flags=[VaultFlag.paused.value] if VaultFlag.paused in automatic else [],
            yellow_flags=[flag.value for flag in (VaultFlag.unlisted, VaultFlag.deposits_closed) if flag in automatic],
            source="lagoon",
        ),
        *make_vault_display_flags(red_flags=sorted(flag.value for flag in data_quality), yellow_flags=[], source="data_quality"),
    ]
    return get_vault_risk(LAGOON_PROTOCOL_NAME, vault_address), notes, display_flags


def format_bad_flag_note(bad_flags: set[VaultFlag]) -> str:
    """Create a generic note for vaults that carry bad scan flags.

    This note is used before any protocol-specific metadata has been analysed.
    Later checks may replace it with a richer note if the generic bad flag and
    the protocol-specific warning describe the same underlying issue.

    :param bad_flags:
        Bad vault flags to report.

    :return:
        Human-readable note.
    """
    flag_names = ", ".join(sorted(flag.value for flag in bad_flags))
    return f"Vault has bad scan flags: {flag_names}"


def normalise_vault_poll_frequency(value: object) -> str | None:
    """Normalise a raw vault scan cycle value.

    The cleaned price parquet may carry missing values as ``None``, ``NaN`` or
    ``pd.NA`` depending on how the column was materialised. This helper converts
    valid scan cycle values to stripped strings and hides missing values from
    JSON-facing metric records.

    :param value:
        Raw ``vault_poll_frequency`` cell value from a price row.

    :return:
        Normalised scan cycle string, or ``None`` when missing.
    """
    if value is None or value is pd.NaT:
        return None

    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass

    value_str = str(value).strip()
    return value_str or None


def get_latest_vault_poll_frequency(prices_df: pd.DataFrame) -> str | None:
    """Get the latest known vault scan cycle from price rows.

    ``vault_poll_frequency`` is produced during the vault scan and persisted in
    cleaned price data. Some historical rows may be empty, so this helper walks
    the values backwards and returns the newest non-empty scan cycle.

    :param prices_df:
        Price DataFrame for one vault, conforming to
        :py:class:`~eth_defi.research.wrangle_vault_prices.CleanedVaultPriceRow`.

    :return:
        Latest scan cycle string, or ``None`` if the column is not available.
    """
    if "vault_poll_frequency" not in prices_df.columns:
        return None

    return _latest_vault_poll_frequency_from_values(prices_df["vault_poll_frequency"].to_numpy(dtype=object))


def extend_notes_with_vault_scan_cycle(notes: str | None, vault_poll_frequency: str | None) -> str | None:
    """Append lower scan-cycle context to a vault note.

    Frontends use the note field as the short human explanation for unusual
    vault state. When a vault is intentionally scanned less often, this helper
    adds that explanation without replacing existing risk or manual notes.

    :param notes:
        Existing vault note, if any.

    :param vault_poll_frequency:
        Latest adaptive scan cycle for the vault.

    :return:
        Existing note plus reduced scan-cycle context when applicable.
    """
    vault_poll_frequency = normalise_vault_poll_frequency(vault_poll_frequency)
    if vault_poll_frequency not in VAULT_SCAN_CYCLE_NOTES:
        return notes

    scan_cycle_note = VAULT_SCAN_CYCLE_NOTES[vault_poll_frequency]
    current_notes = notes.strip() if notes else None
    if current_notes:
        if scan_cycle_note in current_notes:
            return current_notes
        return f"{current_notes}; {scan_cycle_note}"

    return scan_cycle_note


#: Numeric price columns that the metric calculations read as arrays.
#:
#: Everything else a record needs from the price rows is a single exported
#: scalar, such as the latest block number. Those scalars are read directly
#: from the source frame so they keep their original Python or NumPy type.
METRIC_ARRAY_COLUMNS: tuple[str, ...] = (
    "share_price",
    "total_assets",
    "total_supply",
    "utilisation",
    *FLOW_AMOUNT_COLUMNS,
    *FLOW_COUNT_COLUMNS,
    FLOW_VALUE_COLUMN,
)

#: Placeholder integer that pandas uses for ``NaT`` in ``int64`` timestamps.
_NAT_NS = np.iinfo(np.int64).min


@dataclass(slots=True)
class _VaultPriceFrame:
    """Price rows of one or more vaults with metric columns as NumPy arrays.

    Converting a column from pandas to NumPy has a fixed cost per call.
    Paying it once for the whole multi-vault frame, instead of once per vault
    and column, is what makes the per-vault loop cheap. All arrays keep the
    source frame's row order, so a row position means the same row in the
    arrays and in :attr:`frame`.
    """

    #: The source frame. Exported scalars, such as block numbers and chain
    #: IDs, are read from its columns by position.
    frame: pd.DataFrame

    #: Row timestamps in nanoseconds. ``NaT`` rows hold :data:`_NAT_NS`.
    timestamp_ns: np.ndarray

    #: Row timestamps as ``datetime64`` in the source index unit.
    timestamps: np.ndarray

    #: :data:`METRIC_ARRAY_COLUMNS` present in the frame, as ``float64``.
    columns: dict[str, np.ndarray]

    #: :data:`VAULT_STATE_OBSERVED_COLUMN` as booleans, or ``None`` when absent.
    state_observed: np.ndarray | None

    #: Raw ``vault_poll_frequency`` values, or ``None`` when absent.
    poll_frequency: np.ndarray | None


@dataclass(slots=True)
class _VaultArrays:
    """One vault's rows of a :class:`_VaultPriceFrame`, ready for the metric code.

    Some published values come from the vault's last row in source order,
    or from all of its rows, such as the current and peak TVL. The metrics
    use the rows ordered by time, without ``NaT`` rows. Both views are kept,
    so each value comes from the rows its definition names. The scanner's
    frames are already time-ordered, so in practice the two views contain
    the same rows.
    """

    #: The shared multi-vault frame.
    price_frame: _VaultPriceFrame

    #: Source-frame positions of every row of this vault, in source order.
    #: The last entry is the vault's last row in source order.
    source_positions: np.ndarray

    #: Source-frame positions of the rows with a timestamp, sorted by time.
    sorted_positions: np.ndarray

    #: Timestamps of ``sorted_positions`` in nanoseconds.
    timestamp_ns: np.ndarray

    #: Timestamps of ``sorted_positions`` as ``datetime64``.
    timestamps: np.ndarray

    #: Metric columns for ``sorted_positions``, as ``float64``.
    columns: dict[str, np.ndarray]

    #: Observed-state marker for ``sorted_positions``, or ``None``.
    state_observed: np.ndarray | None

    def has_column(self, name: str) -> bool:
        """Check whether the source frame has a column.

        :param name:
            Column name.
        :return:
            ``True`` when the column exists, even if all values are missing.
        """
        return name in self.price_frame.frame.columns

    def last_value(self, name: str) -> object:
        """Read a column value from the vault's last row in source order.

        The value keeps the type pandas returns for a single cell, for
        example a Python ``int`` from an Arrow ``uint64`` column or
        ``numpy.float64`` from a NumPy column. These values are published as
        they are, so their type must not change.

        :param name:
            Column name.
        :return:
            The cell value, which may be a missing-value marker.
        """
        return self.price_frame.frame[name].iloc[self.source_positions[-1]]

    def sorted_value(self, name: str, index: int) -> object:
        """Read a column value from a row in time order.

        :param name:
            Column name.
        :param index:
            Position within ``sorted_positions``.
        :return:
            The cell value with its pandas scalar type.
        """
        return self.price_frame.frame[name].iloc[self.sorted_positions[index]]


def _prepare_vault_price_frame(frame: pd.DataFrame) -> _VaultPriceFrame:
    """Convert the metric columns of a price frame to NumPy once.

    :param frame:
        Price rows of one or more vaults, conforming to
        :py:class:`~eth_defi.research.wrangle_vault_prices.CleanedVaultPriceRow`,
        with a :class:`pandas.DatetimeIndex`.
    :return:
        The frame with its array columns.
    """
    assert isinstance(frame.index, pd.DatetimeIndex), f"Expected DatetimeIndex, got {type(frame.index)}"
    # Flow windows derive calendar days from UTC nanoseconds.
    assert frame.index.tz is None, "Price timestamps must be naive UTC"
    state_observed = None
    if VAULT_STATE_OBSERVED_COLUMN in frame.columns:
        # Missing markers mean "not observed". The daily preparation stores
        # the marker as float64 after concatenation, so reuse pandas'
        # truthiness rules instead of assuming a boolean dtype.
        state_observed = frame[VAULT_STATE_OBSERVED_COLUMN].fillna(False).astype(bool).to_numpy()
    return _VaultPriceFrame(
        frame=frame,
        timestamp_ns=_datetime_index_to_ns(frame.index),
        timestamps=frame.index.to_numpy(),
        columns={name: _series_to_float_array(frame[name]) for name in METRIC_ARRAY_COLUMNS if name in frame.columns},
        state_observed=state_observed,
        poll_frequency=frame["vault_poll_frequency"].to_numpy(dtype=object) if "vault_poll_frequency" in frame.columns else None,
    )


def _select_vault_arrays(price_frame: _VaultPriceFrame, source_positions: np.ndarray) -> _VaultArrays:
    """Take one vault's rows from a prepared price frame.

    Rows without a timestamp are dropped from the time-ordered view and the
    rest are stable-sorted by time, like
    ``loc[~index.isna()].sort_index(kind="stable")``. Already sorted input,
    the normal case, skips the sort.

    :param price_frame:
        Prepared multi-vault frame.
    :param source_positions:
        This vault's row positions, in source order.
    :return:
        The vault's arrays.
    """
    timestamp_ns = price_frame.timestamp_ns[source_positions]
    if (timestamp_ns != _NAT_NS).all() and (timestamp_ns[1:] >= timestamp_ns[:-1]).all():
        sorted_positions = source_positions
    else:
        kept = source_positions[timestamp_ns != _NAT_NS]
        sorted_positions = kept[np.argsort(price_frame.timestamp_ns[kept], kind="stable")]
        timestamp_ns = price_frame.timestamp_ns[sorted_positions]
    return _VaultArrays(
        price_frame=price_frame,
        source_positions=source_positions,
        sorted_positions=sorted_positions,
        timestamp_ns=timestamp_ns,
        timestamps=price_frame.timestamps[sorted_positions],
        columns={name: values[sorted_positions] for name, values in price_frame.columns.items()},
        state_observed=price_frame.state_observed[sorted_positions] if price_frame.state_observed is not None else None,
    )


def _iterate_vault_arrays(price_frame: _VaultPriceFrame) -> Iterator[tuple[str, _VaultArrays]]:
    """Split a prepared multi-vault frame into vaults, in sorted ID order.

    Yields the same vaults, in the same order and with the same rows, as
    ``frame.groupby("id", sort=True)``, but without copying every column of
    every group into a new DataFrame. Each vault is one slice of a single
    stable argsort of the factorised IDs, so the per-vault cost is a few
    small array takes.

    :param price_frame:
        Prepared multi-vault frame with an ``id`` column.
    :return:
        ``(vault_id, arrays)`` pairs, sorted by vault ID like the groupby was.
        Rows with a missing ID are skipped, as groupby skipped them.
    """
    codes, vault_ids = pd.factorize(price_frame.frame["id"], sort=True)
    # Stable sort keeps each vault's rows in source order.
    order = np.argsort(codes, kind="stable")
    sorted_codes = codes[order]
    # factorize() marks missing IDs with -1; they sort first and are skipped.
    first_valid = int(np.searchsorted(sorted_codes, 0, side="left"))
    boundaries = np.flatnonzero(np.diff(sorted_codes[first_valid:])) + 1 + first_valid
    starts = np.concatenate([[first_valid], boundaries])
    ends = np.concatenate([boundaries, [len(order)]])
    for start, end in zip(starts, ends, strict=True):
        if start == end:
            continue
        yield str(vault_ids[sorted_codes[start]]), _select_vault_arrays(price_frame, order[start:end])


def _latest_vault_poll_frequency_from_values(values: np.ndarray | None) -> str | None:
    """Return the newest non-empty scan cycle from values in source order.

    :param values:
        Raw ``vault_poll_frequency`` values, or ``None`` when the column is absent.
    :return:
        Latest scan cycle string, or ``None``.
    """
    if values is None:
        return None
    # Walk backwards: most vaults have a value on their last row, so this
    # normally stops after one element.
    for raw_value in values[::-1]:
        vault_poll_frequency = normalise_vault_poll_frequency(raw_value)
        if vault_poll_frequency is not None:
            return vault_poll_frequency
    return None


def _format_raw_minimum_deposit(amount: Decimal | int | None, decimals: int | None) -> str | None:
    """Encode the minimum deposit as an exact ERC-20 integer string.

    Scale the original observation before the JSON display field loses
    precision. Integer division checks that the amount is a whole number of
    raw units without applying the active Decimal context.

    :param amount: Scanned minimum in denomination-token units.
    :param decimals: ERC-20 denomination token decimals from scanner metadata.
    :return: Unsigned decimal integer string, or ``None`` if the exact amount
        is unavailable or cannot be represented as raw units.
    """
    if not (type(amount) is int or isinstance(amount, Decimal) and amount.is_finite()):
        return None
    if amount < 0:
        return None
    if amount == 0:
        return "0"
    if type(decimals) is not int or not 0 <= decimals <= 255:
        return None

    numerator, denominator = amount.as_integer_ratio()
    raw, remainder = divmod(numerator * 10**decimals, denominator)
    return str(raw) if remainder == 0 and raw.bit_length() <= 256 else None


def calculate_vault_record(
    prices_df: pd.DataFrame,
    vault_metadata_rows: dict[VaultSpec, VaultRow],
    vault_id: str | None = None,
    core3_protocols: dict[str, Core3ExportRecord] | None = None,
    stablecoin_rate_feeder: StablecoinRateFeeder | None = None,
    crypto_usd_conversion_context: CryptoUSDConversionContext | None = None,
    *,
    price_observations: pd.DataFrame | None = None,
) -> pd.Series:
    """Process a single vault metadata + prices to calculate its full data.

    Single-vault DataFrame entry point. It converts the frame with
    :func:`_prepare_vault_price_frame` and calls
    :func:`_calculate_vault_record_from_arrays`, the implementation that
    :func:`calculate_lifetime_metrics` uses for every vault. Batch callers
    should use :func:`calculate_lifetime_metrics`, which converts the whole
    multi-vault frame once instead of once per vault.

    :param prices_df:
        Price DataFrame for a single vault, conforming to
        :py:class:`~eth_defi.research.wrangle_vault_prices.CleanedVaultPriceRow`.
        ERC-4626 flow estimation requires the consecutive daily frame produced
        by :func:`calculate_hourly_returns_for_all_vaults`; other callers retain
        null flow fields and log the reason.

    :param vault_id:
        Vault ID string. If not provided, extracted from prices_df["id"].

    :param price_observations:
        Optional single-vault observations before daily aggregation, indexed
        by naive UTC time, with ``share_price``, ``total_assets`` and
        ``block_number`` columns. Used for return endpoints and sample counts.

    See :func:`_calculate_vault_record_from_arrays` for the other parameters.

    :return:
        Series with calculated metrics
    """
    price_frame = _prepare_vault_price_frame(prices_df)
    vault = _select_vault_arrays(price_frame, np.arange(len(prices_df)))
    return _calculate_vault_record_from_arrays(
        vault,
        vault_metadata_rows,
        vault_id=vault_id if vault_id is not None else prices_df["id"].iloc[0],
        core3_protocols=core3_protocols,
        stablecoin_rate_feeder=stablecoin_rate_feeder,
        crypto_usd_conversion_context=crypto_usd_conversion_context,
        price_observations=_select_vault_arrays(_prepare_vault_price_frame(price_observations), np.arange(len(price_observations))) if price_observations is not None else None,
    )


def _calculate_vault_record_from_arrays(
    vault: _VaultArrays,
    vault_metadata_rows: dict[VaultSpec, VaultRow],
    *,
    vault_id: str,
    core3_protocols: dict[str, Core3ExportRecord] | None = None,
    stablecoin_rate_feeder: StablecoinRateFeeder | None = None,
    crypto_usd_conversion_context: CryptoUSDConversionContext | None = None,
    price_observations: _VaultArrays | None = None,
) -> pd.Series:
    """Process a single vault metadata + prices to calculate its full data.

    - Exported to frontend, everything

    The numeric work runs on NumPy arrays prepared once for the whole
    multi-vault frame; see :class:`_VaultPriceFrame`. When this function
    worked on a pandas DataFrame per vault, about 88% of its time on a
    1,000-vault production sample went to slicing and copying those small
    frames rather than to the metric arithmetic.

    :param vault:
        The vault's price rows, from :func:`_iterate_vault_arrays` or
        :func:`_select_vault_arrays`. ERC-4626 flow estimation requires the
        consecutive daily rows produced by
        :func:`calculate_hourly_returns_for_all_vaults`; other callers retain
        null flow fields and log the reason.

    :param vault_metadata_rows:
        Dictionary of vault metadata keyed by VaultSpec

    :param vault_id:
        Vault ID string in ``chain-address`` form.

    :param core3_protocols:
        Optional Core3 risk records keyed by our protocol slug, as
        returned by
        :py:func:`eth_defi.core3.vault_protocol.build_core3_protocols_for_export`.
        When given, a compact per-vault ``core3`` summary
        (:py:class:`~eth_defi.core3.vault_protocol.Core3VaultSection`) is
        attached to the record for the vault's protocol, or ``None`` if
        the protocol has no Core3 data.

    :param stablecoin_rate_feeder:
        Stablecoin rate/depeg lookup helper. If omitted, a default feeder using
        package stablecoin metadata is constructed for this vault. Batch callers
        should pass one shared
        :py:class:`~eth_defi.feed.stablecoin_rate.StablecoinRateFeeder` so the
        stablecoin YAML lookups are cached consistently across the batch.

    :param crypto_usd_conversion_context:
        Optional effective USD-per-underlying exchange-rate context for the
        private crypto bundle. When supplied, ETH/BTC records gain
        ``periodic_metrics_usd`` while their established native
        ``period_results`` remain unchanged.

    :param price_observations:
        Optional real observations before daily aggregation. Return endpoints,
        sample counts and peak assets come from these rows; flows use ``vault``.

    :return:
        Series with calculated metrics
    """
    id_val = vault_id
    observation_vault = price_observations if price_observations is not None else vault

    # Extract vault metadata
    vault_spec = VaultSpec.parse_string(id_val, separator="-")
    vault_metadata: VaultRow = vault_metadata_rows.get(vault_spec)

    assert vault_metadata, f"Vault metadata not found for {id_val}. This vault is present in price data, but not in metadata entries. We have {len(vault_metadata_rows)} metadata entries."

    detection: ERC4262VaultDetection = vault_metadata["_detection_data"]

    name = _unnullify(vault_metadata.get("Name"), "<unnamed>")
    denomination = _unnullify(vault_metadata.get("Denomination"), "<broken>")
    source_denomination = _unnullify(vault_metadata.get("_source_denomination"), denomination)
    share_token = _unnullify(vault_metadata.get("Share token"), "<broken>")
    normalised_denomination = normalise_token_symbol(denomination)

    # The peak is taken over every row of the vault, and the "current" values
    # come from its last row in source order, not the rows ordered by time;
    # see _VaultArrays.
    all_total_assets = observation_vault.price_frame.columns["total_assets"][observation_vault.source_positions]
    if np.isnan(all_total_assets).all():
        # No usable value: keep pandas' own missing-value result.
        max_nav = observation_vault.price_frame.frame["total_assets"].iloc[observation_vault.source_positions].max()
    else:
        max_nav = float(np.nanmax(all_total_assets))
    current_nav = vault.last_value("total_assets")
    chain_id = vault.last_value("chain")

    # Native vault integrations may use a synthetic chain ID as their dataset
    # identity. For now Lighter uses this optional metadata to expose whether a
    # pool belongs to its Ethereum or Robinhood deployment without teaching
    # this generic metrics module about Lighter-specific constants.
    deployment = vault_metadata.get("_deployment")
    deployment_chain_id = vault_metadata.get("_deployment_chain_id")

    protocol = vault_metadata["Protocol"]
    vault_address = vault_metadata["Address"]
    is_lagoon = protocol in LAGOON_PROTOCOL_NAMES
    fee_data: FeeData | None = vault_metadata.get("_fees")

    if fee_data is None:
        # Older catalogues store scalar rates. Lagoon records can use either
        # withdrawal column name, with "Withdrawal fee" taking precedence.
        withdrawal_fallback = vault_metadata.get("Withdraw fee", 0) if is_lagoon else 0
        if protocol == "Pear":
            # A missing percentage cannot be inferred from the fixed withdrawal minimum.
            withdrawal_fallback = vault_metadata.get("Withdraw fee")
        fee_data = FeeData(
            # Reviewed Buoy fee shares are already reflected in published
            # prices, including when old metadata has only scalar fee columns.
            fee_mode=VaultFeeMode.internalised_minting if ERC4626Feature.buoy_like in detection.features else VaultFeeMode.externalised,
            management=_normalise_fee_for_fee_data(vault_metadata["Mgmt fee"], "management fee"),
            performance=_normalise_fee_for_fee_data(vault_metadata["Perf fee"], "performance fee"),
            deposit=_normalise_fee_for_fee_data(vault_metadata.get("Deposit fee", 0), "deposit fee"),  # Rare: assume 0 if not explicitly set
            withdraw=_normalise_fee_for_fee_data(vault_metadata.get("Withdrawal fee", withdrawal_fallback), "withdrawal fee"),
            protocol=_normalise_fee_for_fee_data(vault_metadata.get("Protocol fee"), "protocol fee"),
        )
    else:
        # Pickle deserialisation does not call FeeData.__post_init__(). Repair
        # historical fee values before calculations and JSON export, while new
        # FeeData construction continues to reject unsupported types.
        fee_data = FeeData(
            fee_mode=fee_data.fee_mode,
            management=_normalise_fee_for_fee_data(fee_data.management, "management fee"),
            performance=_normalise_fee_for_fee_data(fee_data.performance, "performance fee"),
            deposit=_normalise_fee_for_fee_data(fee_data.deposit, "deposit fee"),
            withdraw=_normalise_fee_for_fee_data(fee_data.withdraw, "withdrawal fee"),
            protocol=_normalise_fee_for_fee_data(getattr(fee_data, "protocol", None), "protocol fee"),
        )

    fee_mode = fee_data.fee_mode
    if fee_mode is None or (fee_mode is VaultFeeMode.externalised and is_lagoon):
        # Older rows can lack a fee mode. Saved Lagoon rows can also retain an
        # externalised mode for fees already reflected in settled share prices.
        fee_mode = get_vault_fee_mode(protocol, vault_address)
        fee_data.fee_mode = fee_mode

    gross_fee_data = fee_data
    net_fee_data = fee_data.get_net_fees(vault_protocol_name=protocol)

    mgmt_fee = fee_data.management
    perf_fee = fee_data.performance
    deposit_fee = fee_data.deposit
    withdrawal_fee = fee_data.withdraw

    link = vault_metadata.get("Link")
    event_count = vault.last_value("event_count")

    risk = vault_metadata.get("_risk") or get_vault_risk(protocol, vault_address)
    # A newer address-specific manual review must not be masked by a lower
    # cached scanner rating. Retain any stricter persisted manual judgement.
    reviewed_risk = VAULT_SPECIFIC_RISK.get(vault_address.lower())
    if reviewed_risk is not None and (not isinstance(risk, VaultTechnicalRisk) or reviewed_risk.value > risk.value):
        risk = reviewed_risk
    # A manual warning added after scanning must supersede cached strategy
    # notes, while generic chain/protocol defaults remain fallbacks.
    notes = get_notes(vault_address, chain_id=chain_id, protocol_name=protocol, include_defaults=False)
    notes = notes or vault_metadata.get("_notes") or get_notes(vault_address, chain_id=chain_id, protocol_name=protocol)
    poll_frequency_values = vault.price_frame.poll_frequency
    vault_poll_frequency = _latest_vault_poll_frequency_from_values(poll_frequency_values[vault.source_positions] if poll_frequency_values is not None else None)
    raw_share_price_source = vault_metadata.get("_share_price_source")
    if raw_share_price_source is None:
        share_price_source = None
    elif isinstance(raw_share_price_source, PriceSource):
        share_price_source = raw_share_price_source.value
    else:
        share_price_source = PriceSource(raw_share_price_source).value

    flags = set(vault_metadata.get("_flags") or set())
    raw_strategy_tags = vault_metadata.get("_strategy_tags")
    if isinstance(raw_strategy_tags, (set, frozenset, list, tuple)):
        strategy_tags = sorted(tag.value if isinstance(tag, StrategyTag) else str(tag) for tag in raw_strategy_tags)
    else:
        strategy_tags = None
    if ERC4626Feature.arcus_like in detection.features:
        # Old scanner pickles may predate automatic pToken tags. Re-derive
        # the defaults here so exporting them does not require an RPC rescan.
        strategy_tags = sorted(set(strategy_tags or ()) | {tag.value for tag in get_arcus_strategy_tags(vault_address)})
    risk, notes, flags = apply_bad_flag_check(
        risk=risk,
        notes=notes,
        flags=flags,
    )

    vault_slug = vault_metadata["vault_slug"]
    protocol_slug = vault_metadata["protocol_slug"]
    risk_numeric = risk.value if isinstance(risk, VaultTechnicalRisk) else None

    # Scanner and native observations use denomination-token units for deposits
    # and vault-share units for redemptions. Legacy rows may lack either field.
    minimum_deposit = vault_metadata.get("_minimum_deposit")
    minimum_redemption = vault_metadata.get("_minimum_redemption")
    denomination_token_data = vault_metadata.get("_denomination_token")
    if isinstance(denomination_token_data, dict):
        denomination_token_address = denomination_token_data.get("address")
        denomination_token_decimals = denomination_token_data.get("decimals")
    else:
        denomination_token_address = None
        denomination_token_decimals = None
    minimum_deposit_raw = _format_raw_minimum_deposit(minimum_deposit, denomination_token_decimals)

    stored_deposit_manager = vault_metadata.get("_deposit_manager")
    deposit_permission = vault_metadata.get("_deposit_permission", VaultDepositPermission.unknown.value)
    try:
        deposit_permission = VaultDepositPermission(deposit_permission).value
    except (TypeError, ValueError):
        deposit_permission = VaultDepositPermission.unknown.value
    whitelist_notes = vault_metadata.get("_whitelist_notes")
    if not isinstance(whitelist_notes, str):
        whitelist_notes = None
    whitelist: VaultWhitelist = {
        "status": deposit_permission,
        "notes": whitelist_notes,
    }

    if stored_deposit_manager is None:
        deposit_manager = None
    else:
        # Keep the persisted capability mapping immutable: it can be reused by
        # other report rows during this export.
        deposit_manager = dict(stored_deposit_manager)
        deposit_manager["deposit_permission"] = deposit_permission
        deposit_manager["min_deposit"] = minimum_deposit
        deposit_manager["min_deposit_raw"] = minimum_deposit_raw

    # Compact per-vault Core3 risk summary for the vault's protocol.
    # Core3 data is per-protocol, so all vaults of the same protocol share
    # the same summary. None when no Core3 records were supplied or the
    # protocol has no Core3 data.
    core3_section = build_core3_vault_section((core3_protocols or {}).get(protocol_slug))

    curator_slug = identify_curator(
        chain_id=chain_id,
        vault_token_symbol=share_token,
        vault_name=name,
        vault_address=vault_address,
        protocol_slug=protocol_slug,
        manager_name=vault_metadata.get("_manager_name") or "",
        declared_curator_slug=vault_metadata.get("_curator_slug"),
    )
    if ERC4626Feature.yearn_registry_excluded in detection.features and curator_slug == "yearn":
        curator_slug = None
    curator_name = get_curator_name(curator_slug) if curator_slug else None

    trading_strategy_link = _get_trading_strategy_vault_link(
        vault_slug=vault_slug,
    )

    lockup = vault_metadata.get("_lockup", None)
    if pd.isna(lockup):
        # Clean up some legacy data
        lockup = None

    withdrawal_period = vault_metadata.get("_withdrawal_period")
    if not isinstance(withdrawal_period, WithdrawalPeriod):
        min_withdrawal_period = None
        max_withdrawal_period = None
        withdrawal_delay_type = None
        estimated_settlement = None
    else:
        min_withdrawal_period = withdrawal_period.min_period
        max_withdrawal_period = withdrawal_period.max_period
        withdrawal_delay_type = withdrawal_period.delay_type
        estimated_settlement = withdrawal_period.estimated_settlement
        # Keep the long-standing public field as a backwards-compatible alias
        # for the maximum normal wait, rather than exposing a contradictory
        # generic adapter estimate beside the explicit range.
        lockup = max_withdrawal_period

    redemption_request_observation = vault_metadata.get("_redemption_request_observation")
    if isinstance(redemption_request_observation, dict) and "unlock_epochs_min" in redemption_request_observation:
        # The older range and its lockup alias used the sampling interval as
        # an epoch. Report the unlock distance and preserve any independent
        # settlement estimate used by historical consumers.
        lockup = min_withdrawal_period = max_withdrawal_period = withdrawal_delay_type = None

    # Deposit/redemption status from vault scan.
    # Note: deposit_closed_reason uses empty string "" instead of None
    # because PyArrow does not accept None for string columns in the
    # cleaned parquet DataFrame.
    deposit_closed_reason = vault_metadata.get("_deposit_closed_reason")
    deposits_open = vault_metadata.get("_deposits_open")
    redemption_closed_reason = vault_metadata.get("_redemption_closed_reason")
    deposit_next_open = vault_metadata.get("_deposit_next_open")
    redemption_next_open = vault_metadata.get("_redemption_next_open")

    # Lending statistics from vault scan metadata
    available_liquidity_metadata = vault_metadata.get("_available_liquidity")
    utilisation_metadata = vault_metadata.get("_utilisation")

    # Lending statistics from historical price data (latest values)
    available_liquidity = None
    utilisation = None
    if vault.has_column("available_liquidity"):
        last_liquidity = vault.last_value("available_liquidity")
        if pd.notna(last_liquidity):
            available_liquidity = float(last_liquidity)
    if vault.has_column("utilisation"):
        last_utilisation = vault.last_value("utilisation")
        if pd.notna(last_utilisation):
            utilisation = float(last_utilisation)

    # Fall back to metadata if historical data not available
    if available_liquidity is None and available_liquidity_metadata is not None:
        available_liquidity = float(available_liquidity_metadata)
    if utilisation is None and utilisation_metadata is not None:
        utilisation = float(utilisation_metadata)

    # Leader metrics from Hypercore daily prices (latest value)
    leader_fraction = None
    leader_commission = None
    account_pnl = None
    follower_count = None
    cumulative_volume = None
    if vault.has_column("leader_fraction"):
        last_val = vault.last_value("leader_fraction")
        if pd.notna(last_val):
            leader_fraction = float(last_val)
    if vault.has_column("leader_commission"):
        last_val = vault.last_value("leader_commission")
        if pd.notna(last_val):
            leader_commission = float(last_val)
    if vault.has_column("account_pnl"):
        last_val = vault.last_value("account_pnl")
        if pd.notna(last_val):
            account_pnl = float(last_val)
    if vault.has_column("follower_count"):
        last_val = vault.last_value("follower_count")
        if pd.notna(last_val):
            follower_count = int(last_val)
    if vault.has_column("cumulative_volume"):
        last_val = vault.last_value("cumulative_volume")
        if pd.notna(last_val):
            cumulative_volume = float(last_val)

    # Reference timestamp for period lookback — used by both netflow and
    # period metric calculations below. The rows are time-sorted, so the
    # last timestamp is the latest one. A vault without timestamps gets NaT,
    # as DatetimeIndex.max() returned.
    now_ = pd.Timestamp(observation_vault.timestamps[-1]) if len(observation_vault.timestamps) else pd.NaT

    # Vault descriptions from offchain metadata (Euler, Lagoon, etc.)
    description = vault_metadata.get("_description")
    short_description = vault_metadata.get("_short_description")

    # Morpho Blue API offchain warnings.
    # ``_morpho_offchain_data`` is a MorphoVaultData TypedDict set by scan.py for Morpho vaults;
    # None for all other protocols.
    morpho_offchain_data = vault_metadata.get("_morpho_offchain_data")
    morpho_vault_flags: list[str] = []
    morpho_market_flags: list[str] = []

    morpho_red_flags: list[str] = []
    morpho_yellow_flags: list[str] = []
    morpho_analytics: MorphoFlagAnalytics | None = None
    if morpho_offchain_data is not None:
        morpho_analytics = analyze_morpho_flags(morpho_offchain_data)
        morpho_vault_flags = morpho_analytics.vault_flag_types
        morpho_market_flags = morpho_analytics.market_flag_types
        morpho_red_flags = morpho_analytics.red_flags
        morpho_yellow_flags = morpho_analytics.yellow_flags

        if morpho_analytics.red_flags:
            # Add the flag unconditionally — any RED warning warrants the flag
            flags = set(flags)
            flags.add(VaultFlag.morpho_issues)
            # Blacklist the vault — RED Morpho warnings mean the vault has active issues
            # (bad debt, compromised oracle, governance attack window) and should not be used
            risk = VaultTechnicalRisk.blacklisted
            risk_numeric = VaultTechnicalRisk.blacklisted.value
            # Replace only the generic Morpho bad-flag note with richer source metadata.
            if not notes or notes == format_bad_flag_note({VaultFlag.morpho_issues}):
                notes = morpho_analytics.note

    vault_display_flags = make_vault_display_flags(
        red_flags=morpho_red_flags,
        yellow_flags=morpho_yellow_flags,
        source="morpho",
    )

    # ``other_data`` is a protocol-specific extension dict included in the metrics Series.
    # Currently populated for Morpho warnings; Core3 risk intelligence is attached
    # at JSON export time as a top-level ``core3_protocols`` dict (not per-vault).
    # Future protocols should add their own keys here rather than adding top-level Series fields.
    other_data: dict = {
        # Generic warning display hints for user interfaces. Protocol adapters
        # should append entries with ``severity`` and ``type`` instead of making
        # UI code understand protocol-specific warning keys.
        "vault_display_flags": vault_display_flags,
        # Vault-level governance warning types from the Morpho Blue API.
        # Sourced from MorphoVaultData["vault_warnings"] (via _morpho_offchain_data in VaultRow).
        # Example: ["not_whitelisted", "short_timelock"]
        "morpho_vault_flags": morpho_vault_flags,
        # Market-level risk warning types from the vault's underlying Morpho market allocations.
        # Sourced from MorphoVaultData["market_warnings"] (via _morpho_offchain_data in VaultRow).
        # RED entries trigger VaultFlag.morpho_issues. Example: ["bad_debt_unrealized"]
        "morpho_market_flags": morpho_market_flags,
        # Combined RED-level warning types across vault and market warnings.
        # Non-empty when VaultFlag.morpho_issues is set. Example: ["bad_debt_unrealized", "short_timelock"]
        "morpho_red_flags": morpho_red_flags,
        # Combined YELLOW-level warning types across vault and market warnings.
        # YELLOW flags do not trigger VaultFlag.morpho_issues. Example: ["bad_debt_realized", "not_whitelisted"]
        "morpho_yellow_flags": morpho_yellow_flags,
    }
    # Pass only the cells the builder reads. Extracting a whole row from a
    # frame with mixed column types makes pandas find a common type across
    # every column, which is slow for a single row.
    perp_dex_data = build_perp_dex_other_data({name: vault.last_value(name) for name in PERP_DEX_ROW_COLUMNS if vault.has_column(name)})
    if perp_dex_data is not None:
        other_data["perp_dex"] = perp_dex_data

    if protocol == "Lighter":
        # Ownership is an API snapshot captured alongside pool metadata. It is
        # deliberately not carried through historical price rows: doing so
        # would make a current operator stake look like historical ownership.
        other_data["lighter"] = {
            "operator_shares": vault_metadata.get("_lighter_operator_shares"),
            "total_shares": vault_metadata.get("_lighter_total_shares"),
            "operator_share_fraction": vault_metadata.get("_lighter_operator_share_fraction"),
            "ownership_updated_at": vault_metadata.get("_lighter_ownership_updated_at"),
        }

    if protocol == "Neutral Trade":
        other_data["neutral_trade"] = vault_metadata.get("_neutral_trade")

    if protocol == "Derive":
        # Native vault accounting is USD even when the accepted deposit
        # asset is ETH, BTC or another token. Keep the source asset separate
        # so USD share prices are never presented as token-denominated prices.
        other_data["derive"] = {
            "deposit_asset": vault_metadata.get("_derive_deposit_asset"),
            "curator": vault_metadata.get("_derive_curator"),
        }

    # Manual review decision from the Hyperliquid review Google Sheet.
    # Captured into the pickle by
    # :py:func:`eth_defi.hyperliquid.vault_data_export.merge_into_vault_database`
    # and surfaced in the exported Series so the JSON export downstream can
    # show it to the frontend. Stored as the enum's underlying string value
    # so it JSON-serialises cleanly (`"ok"` / `"avoid"` / ``None``) without
    # the export layer needing to know about the enum type.
    manual_review_status_raw = vault_metadata.get("_manual_review_status")
    if manual_review_status_raw is None:
        manual_review_status = None
    elif isinstance(manual_review_status_raw, Enum):
        manual_review_status = manual_review_status_raw.value
    else:
        manual_review_status = str(manual_review_status_raw)

    features = sorted([f.name for f in detection.features])

    # Share token address and decimals.
    #
    # The decimals come from on-chain ERC-20 metadata captured during the
    # scan (TokenDetails.export()). They MUST be carried through to the JSON
    # export: downstream consumers convert human amounts to raw uint256 with
    # these decimals, and a missing/wrong value (e.g. defaulting USDC to 18)
    # scales transfers by 10**12 and reverts on-chain.
    share_token_data = vault_metadata.get("_share_token")
    if isinstance(share_token_data, dict):
        share_token_address = share_token_data.get("address")
        share_token_decimals = share_token_data.get("decimals")
    else:
        share_token_address = None
        share_token_decimals = None

    # Most ERC-4626 vaults are also the share token (ERC-20) contract.
    if not share_token_address:
        share_token_address = vault_metadata.get("Address") or detection.address

    if stablecoin_rate_feeder is None:
        stablecoin_rate_feeder = StablecoinRateFeeder()

    denomination_slug = stablecoin_rate_feeder.get_denomination_token_slug(denomination_token_address)
    if denomination_slug is None:
        denomination_slug = normalised_denomination.lower()

    denomination_token_rate = stablecoin_rate_feeder.get_denomination_token_rate_section(
        chain_id=chain_id,
        address=denomination_token_address,
        symbol=normalised_denomination,
    )

    # From here on, work on the time-ordered rows with a timestamp, prepared
    # by _select_vault_arrays().
    timestamp_ns = vault.timestamp_ns
    columns = vault.columns
    flows = {name: columns[name] for name in (*FLOW_AMOUNT_COLUMNS, *FLOW_COUNT_COLUMNS, FLOW_VALUE_COLUMN) if name in columns}
    if ERC4626Feature.buoy_like in detection.features:
        flows = {}

    # The regular daily frame contains aligned ERC-4626 total assets, supply
    # and share prices. Use these states for a simple net-flow estimate when a
    # stablecoin vault has no direct protocol flow feed. Native feeds retain
    # their authoritative daily observations, while ETH/BTC conversion needs
    # separate historical-rate handling and remains unavailable for now.
    # Native protocol compatibility records use block zero because they have no
    # EVM deployment block. A positive block is therefore the persisted marker
    # for an EVM-scanned vault, including legacy records without source metadata.
    first_seen_block = detection.first_seen_at_block
    supports_erc4626_flow_estimate = first_seen_block is not None and first_seen_block > 0 and is_stablecoin_like(normalised_denomination) and ERC4626Feature.buoy_like not in detection.features
    # A direct flow feed always takes precedence. Only a vault without one
    # gets the state-based estimate, which then becomes its signed flow
    # column. The flow windows below check for usable flow data again, on
    # the columns after this step, so an estimated flow counts as flow data.
    if supports_erc4626_flow_estimate and not _has_flow_values(flows):
        estimated_flow = _estimate_erc4626_daily_flows(
            timestamp_ns,
            columns.get("total_assets"),
            columns.get("total_supply"),
            columns.get("share_price"),
            vault.state_observed,
            vault_id=id_val,
        )
        if estimated_flow is not None:
            flows[FLOW_VALUE_COLUMN] = estimated_flow

    # Build one regular daily price/return pair for all period calculations.
    # The rows are sparse change-only observations despite the historical
    # ``share_price_hourly`` naming. Forward filling is an accepted
    # approximation, including for operation-observed GMX curves: missing
    # days are flat and the next event day carries accumulated movement.
    #
    # A share price is a usable observation when it is finite and not
    # negative; zero is a valid complete-loss value. This matches
    # sanitise_share_price_observations().
    raw_share_price = observation_vault.columns["share_price"]
    with np.errstate(invalid="ignore"):
        valid_rows = np.flatnonzero(np.isfinite(raw_share_price) & (raw_share_price >= 0))
    observation_ns = observation_vault.timestamp_ns[valid_rows]
    observation_times = observation_vault.timestamps[valid_rows]
    observation_prices = raw_share_price[valid_rows]
    daily_ns, daily_prices, daily_returns = _prepare_daily_share_price_arrays(observation_ns, observation_prices)

    # Lending vaults: a regular daily utilisation series, so the period
    # average weights each calendar day equally regardless of scan cadence.
    utilisation_ns = utilisation_daily = None
    if "utilisation" in columns:
        utilisation_values = columns["utilisation"]
        utilisation_present = ~np.isnan(utilisation_values)
        if utilisation_present.any():
            utilisation_ns, utilisation_daily = _resample_daily_last_forward_filled(timestamp_ns[utilisation_present], utilisation_values[utilisation_present])

    net_values = None
    if protocol == "Pear" and (pear_data := vault_metadata.get("_pear")) is not None:
        other_data["pear"] = pear_data
        # Older catalogues may only have the denomination symbol.
        is_usdc = denomination_token_address.lower() == USDC_NATIVE_TOKEN[PEAR_CHAIN_ID].lower() if denomination_token_address else denomination == "USDC"
        if chain_id == PEAR_CHAIN_ID and is_usdc:
            net_values = _pear_net_values(observation_prices, gross_fee_data, pear_data.get("minimum_withdrawal_fee"))
            if net_values is not None:
                other_data["pear"] = pear_data | {"example_deposit": PEAR_EXAMPLE_DEPOSIT}

    period_inputs = _PeriodInputs(
        observation_ns=observation_ns,
        observation_times=observation_times,
        observation_prices=observation_prices,
        daily_ns=daily_ns,
        daily_prices=daily_prices,
        daily_return_ns=daily_ns,
        daily_returns=daily_returns,
        # TVL uses every time-ordered row, including rows whose share price
        # is unusable: the vault held assets on those days regardless.
        tvl_ns=observation_vault.timestamp_ns,
        tvl=observation_vault.columns["total_assets"],
        utilisation_ns=utilisation_ns,
        utilisation=utilisation_daily,
        net_values=net_values,
    )
    period_results = _calculate_period_results_from_arrays(
        gross_fee_data=gross_fee_data,
        net_fee_data=net_fee_data,
        inputs=period_inputs,
        now_=now_,
    )
    period_results = list(apply_period_gap_exclusions(vault_spec, period_results))
    nav_timestamp = None
    nav_age_seconds = None
    nav_stale = None
    if ERC4626Feature.buoy_like in detection.features:
        raw_nav_at = observation_vault.sorted_value("nav_timestamp", valid_rows[-1]) if observation_vault.has_column("nav_timestamp") else None
        if pd.notna(raw_nav_at):
            nav_timestamp = pd.Timestamp(raw_nav_at)
            publication_horizon = pd.Timestamp(native_datetime_utc_now())
            nav_age_seconds = (publication_horizon - nav_timestamp).total_seconds()
            read_age = publication_horizon - pd.Timestamp(observation_vault.timestamps[-1])
            nav_stale = nav_age_seconds < 0 or nav_age_seconds > MAX_VAULT_PRICE_ROW_AGE.total_seconds() or read_age < pd.Timedelta(0) or read_age > MAX_VAULT_PRICE_ROW_AGE
        else:
            nav_stale = True
        if nav_stale:
            for period_metric in period_results:
                period_metric.error_reason = "Published NAV is stale or its publication time is unknown"
    elif ERC4626Feature.shift_like in detection.features:
        raw_nav_at = observation_vault.sorted_value("nav_timestamp", valid_rows[-1]) if observation_vault.has_column("nav_timestamp") else None
        freshness = vault_metadata.get("_shift_nav_freshness_seconds")
        if pd.notna(raw_nav_at):
            nav_timestamp = pd.Timestamp(raw_nav_at)
            publication_horizon = pd.Timestamp(native_datetime_utc_now())
            nav_age_seconds = (publication_horizon - nav_timestamp).total_seconds()
            if freshness is not None:
                nav_stale = nav_age_seconds < 0 or nav_age_seconds > freshness

    flow_current_day_is_provisional = vault_metadata.get("_daily_flow_current_day_is_provisional", False)
    _attach_period_flow_metrics(
        period_results,
        timestamp_ns,
        flows,
        now_=now_,
        exclude_current_utc_day=flow_current_day_is_provisional,
    )
    # Compatibility-only field: the 7d and 30d rows are aliases of the
    # canonical 1W and 1M period results above.
    netflow = _calculate_netflow_metrics(
        timestamp_ns,
        flows,
        period_results,
        now_=now_,
        exclude_current_utc_day=flow_current_day_is_provisional,
    )

    periodic_metrics_usd = None
    if crypto_usd_conversion_context is not None:
        # The USD view is built for ETH/BTC vaults only, and aligns vault
        # observations with daily exchange rates by timestamp label. That
        # alignment stays in pandas; build the Series it expects only here.
        periodic_metrics_usd = calculate_crypto_usd_period_results(
            context=crypto_usd_conversion_context,
            vault_id=id_val,
            native_share_price_observations=pd.Series(observation_prices, index=pd.DatetimeIndex(observation_times)),
            native_daily_share_prices=pd.Series(daily_prices, index=pd.DatetimeIndex(daily_ns)),
            native_total_assets=pd.Series(observation_vault.columns["total_assets"], index=pd.DatetimeIndex(observation_vault.timestamps)),
            gross_fee_data=gross_fee_data,
            net_fee_data=net_fee_data,
        )

    if len(valid_rows) == 0:
        # A vault without a single usable share price cannot produce a
        # record. calculate_lifetime_metrics() logs and skips it, like other
        # invalid vault data, so one broken vault does not stop the export.
        raise ValueError(f"Vault {id_val} has no usable share-price observations")
    current_share_price = observation_prices[-1]
    risk, notes, flags = apply_abnormal_value_checks(
        risk=risk,
        notes=notes,
        flags=flags,
        current_nav=current_nav,
        current_share_price=current_share_price,
    )
    risk, notes, flags = apply_morpho_not_in_api_check(
        risk=risk,
        notes=notes,
        flags=flags,
    )

    # Extract period metrics for backward compatibility
    lifetime_pm = get_period_metrics(period_results, "lifetime")
    three_months_pm = get_period_metrics(period_results, "3M")
    one_month_pm = get_period_metrics(period_results, "1M")

    # Lifetime metrics
    lifetime_start_date = pd.Timestamp(observation_times[0])
    lifetime_end_date = pd.Timestamp(observation_times[-1])
    lifetime_samples = len(observation_ns)
    age = (lifetime_end_date - lifetime_start_date).total_seconds() / (365.25 * 86400)

    # Legacy: Lifetime metrics
    if lifetime_pm and lifetime_pm.error_reason is None:
        lifetime_return = lifetime_pm.returns_gross
        lifetime_return_net = lifetime_pm.returns_net
        cagr = lifetime_pm.cagr_gross
        cagr_net = lifetime_pm.cagr_net
    else:
        # Unavailable metrics must not become a claim of zero performance.
        lifetime_return = lifetime_return_net = cagr = cagr_net = None

    # Legacy: three months metrics
    if three_months_pm and three_months_pm.error_reason is None:
        three_month_returns = three_months_pm.returns_gross
        three_months_return_net = three_months_pm.returns_net
        three_months_cagr = three_months_pm.cagr_gross
        three_months_cagr_net = three_months_pm.cagr_net
        three_months_volatility = three_months_pm.volatility
        three_months_sharpe = three_months_pm.sharpe
        # Preserve the legacy Sharpe field only for the generic fee model.
        # Pear's endpoint valuations do not adjust the daily returns used for Sharpe.
        three_months_sharpe_net = three_months_pm.sharpe if net_fee_data.can_calculate_investor_net_performance() else None
        three_months_start = three_months_pm.samples_start_at
        three_months_end = three_months_pm.samples_end_at
        three_months_samples = three_months_pm.raw_samples
    else:
        three_month_returns = three_months_return_net = three_months_cagr = three_months_cagr_net = None
        three_months_volatility = three_months_sharpe = three_months_sharpe_net = None
        three_months_start = None
        three_months_end = None
        three_months_samples = 0

    # Check abnormal volatility now that 3M metrics are available
    risk, notes, flags = apply_abnormal_value_checks(
        risk=risk,
        notes=notes,
        flags=flags,
        three_months_volatility=three_months_volatility,
    )

    if stablecoin_rate_feeder.is_depegged_stablecoin_token(
        chain_id=chain_id,
        address=denomination_token_address,
        symbol=normalised_denomination,
    ):
        flags = set(flags)
        flags.add(VaultFlag.depegged_denomination_token)
        risk = VaultTechnicalRisk.blacklisted
        depeg_note = f"Denomination stablecoin {normalised_denomination or denomination} is marked as depegged"
        notes = f"{notes}; {depeg_note}" if notes else depeg_note
        other_data["vault_display_flags"] = list(other_data.get("vault_display_flags") or []) + make_vault_display_flags(
            red_flags=[VaultFlag.depegged_denomination_token.value],
            yellow_flags=[],
            source="stablecoin",
        )

    if is_lagoon:
        risk, notes, other_data["vault_display_flags"] = resolve_lagoon_warnings(vault_address, int(chain_id), notes, flags, other_data["vault_display_flags"])

    notes = extend_notes_with_vault_scan_cycle(notes, vault_poll_frequency)
    # Product disclosures supplement the final incident/scan warning. They
    # must not enter the manual-override resolver and mask Morpho warnings.
    notes = append_tori_disclosure(notes, vault_address, int(chain_id))

    # Legacy: One month metrics
    if one_month_pm and one_month_pm.error_reason is None:
        one_month_returns = one_month_pm.returns_gross
        one_month_returns_net = one_month_pm.returns_net
        one_month_cagr = one_month_pm.cagr_gross
        one_month_cagr_net = one_month_pm.cagr_net
        one_month_start = one_month_pm.samples_start_at
        one_month_end = one_month_pm.samples_end_at
        one_month_samples = one_month_pm.raw_samples
    else:
        one_month_returns = one_month_returns_net = one_month_cagr = one_month_cagr_net = None
        one_month_start = None
        one_month_end = None
        one_month_samples = None

    fee_label = create_fee_label(fee_data)

    # First and last rows with a usable share price. Block numbers are read
    # from the source column so they keep their exported integer type.
    if nav_stale and ERC4626Feature.buoy_like in detection.features:
        one_month_returns = one_month_returns_net = one_month_cagr = one_month_cagr_net = None
        one_month_start = one_month_end = one_month_samples = None

    if protocol == "Pear" and (net_values is None or (one_month_cagr is not None and one_month_cagr_net is None)):
        # The protocol page uses the net mode to label its monthly average.
        # Keep the actual mode in gross_fees if the average could use a gross fallback.
        net_fee_data.fee_mode = None

    last_updated_at = lifetime_end_date
    last_updated_block = observation_vault.sorted_value("block_number", valid_rows[-1])
    last_share_price = observation_prices[-1]
    first_updated_at = lifetime_start_date
    first_updated_block = observation_vault.sorted_value("block_number", valid_rows[0])
    risk_numeric = risk.value if isinstance(risk, VaultTechnicalRisk) else None

    return pd.Series(
        {
            "name": name,
            "vault_slug": vault_slug,
            "protocol_slug": protocol_slug,
            "curator_slug": curator_slug,
            "curator_name": curator_name,
            "protocol_curator": is_protocol_curator(curator_slug) if curator_slug else None,
            "share_token_address": share_token_address,
            "share_token_decimals": share_token_decimals,
            "denomination_token_address": denomination_token_address,
            "denomination_decimals": denomination_token_decimals,
            "minimum_deposit": minimum_deposit,
            "minimum_deposit_raw": minimum_deposit_raw,
            "minimum_redemption": minimum_redemption,
            "lifetime_return": lifetime_return,
            "lifetime_return_net": lifetime_return_net,
            "cagr": cagr,
            "cagr_net": cagr_net,
            "three_months_returns": three_month_returns,
            "three_months_returns_net": three_months_return_net,
            "three_months_cagr": three_months_cagr,
            "three_months_cagr_net": three_months_cagr_net,
            "three_months_sharpe": three_months_sharpe,
            "three_months_sharpe_net": three_months_sharpe_net,
            "three_months_volatility": three_months_volatility,
            "one_month_returns": one_month_returns,
            "one_month_returns_net": one_month_returns_net,
            "one_month_cagr": one_month_cagr,
            "one_month_cagr_net": one_month_cagr_net,
            "denomination": denomination,
            # ``denomination`` is the USD-normalised valuation currency used
            # by the common price pipeline. Preserve the issuer's native
            # currency separately so international-fund consumers can select
            # EUTBL as EUR-denominated without losing comparable USD TVL.
            "source_denomination": source_denomination,
            "normalised_denomination": normalised_denomination,
            "denomination_slug": denomination_slug,
            "share_token": share_token,
            "chain": get_chain_name(chain_id),
            # These optional fields are currently populated by Lighter. They
            # were introduced for Lighter on Robinhood so API consumers can see
            # the associated EVM chain while ``chain_id=9998`` continues to
            # carry their shared synthetic native-pool dataset identity.
            "deployment": deployment,
            "deployment_chain_id": deployment_chain_id,
            "peak_nav": max_nav,
            "current_nav": current_nav,
            "years": age,
            "mgmt_fee": mgmt_fee,
            "perf_fee": perf_fee,
            "deposit_fee": deposit_fee,
            "withdraw_fee": withdrawal_fee,
            "fee_mode": fee_mode,
            "high_water_mark": vault_metadata.get("_high_water_mark"),
            "fee_internalised": fee_mode.is_internalised() if fee_mode else None,
            "gross_fees": gross_fee_data,
            "net_fees": net_fee_data,
            "fee_label": fee_label,
            "lockup": lockup,
            # Timedeltas are serialised as seconds by export_lifetime_row().
            "min_withdrawal_period": min_withdrawal_period,
            "max_withdrawal_period": max_withdrawal_period,
            "withdrawal_delay_type": withdrawal_delay_type,
            "estimated_settlement": estimated_settlement,
            "event_count": event_count,
            "protocol": protocol,
            "risk": risk,
            "risk_numeric": risk_numeric,
            "vault_poll_frequency": vault_poll_frequency,
            "share_price_source": share_price_source,
            "nav_timestamp": nav_timestamp,
            "nav_age_seconds": nav_age_seconds,
            "nav_stale": nav_stale,
            "id": id_val,
            "start_date": lifetime_start_date,
            "end_date": lifetime_end_date,
            "address": vault_spec.vault_address,
            "chain_id": vault_spec.chain_id,
            "stablecoinish": is_stablecoin_like(denomination),
            "first_updated_at": first_updated_at,
            "first_updated_block": first_updated_block,
            "last_updated_at": last_updated_at,
            "last_updated_block": last_updated_block,
            "last_share_price": last_share_price,
            "features": features,
            "flags": flags,
            "strategy_tags": strategy_tags,
            "notes": notes,
            "link": link,
            "trading_strategy_link": trading_strategy_link,
            # Debug and diagnostics for sparse data
            "one_month_start": one_month_start,
            "one_month_end": one_month_end,
            "one_month_samples": one_month_samples,
            "three_months_start": three_months_start,
            "three_months_end": three_months_end,
            "three_months_samples": three_months_samples,
            "lifetime_start": lifetime_start_date,
            "lifetime_end": lifetime_end_date,
            "lifetime_samples": lifetime_samples,
            # New structured period metrics
            "period_results": period_results,
            # Deposit/redemption status
            "deposit_closed_reason": deposit_closed_reason,
            "deposits_open": deposits_open,
            "redemption_closed_reason": redemption_closed_reason,
            "redemption_request_observation": redemption_request_observation,
            "deposit_next_open": deposit_next_open,
            "redemption_next_open": redemption_next_open,
            # Adapter support and deposit metadata. Old metadata pickles
            # without a capability mapping export null.
            "deposit_manager": deposit_manager,
            # Vault-wide KYC policy, independently of whether eth-defi
            # implements a public transaction manager.
            "deposit_permission": deposit_permission,
            "whitelist": whitelist,
            # Lending protocol statistics
            "available_liquidity": available_liquidity,
            "utilisation": utilisation,
            # Hypercore leader metrics
            "leader_fraction": leader_fraction,
            "leader_commission": leader_commission,
            "follower_count": follower_count,
            "account_pnl": account_pnl,
            "cumulative_volume": cumulative_volume,
            # Deposit/withdrawal flow metrics (1d, 7d, 30d)
            "netflow": netflow,
            # Offchain vault descriptions (Euler, Lagoon, etc.)
            "description": description,
            "short_description": short_description,
            # Manual review decision from the Hyperliquid review Google Sheet
            "manual_review_status": manual_review_status,
            # Compact per-vault Core3 risk summary (risk_score, market_cap, rating, etc.).
            # None when no Core3 data is available for the vault's protocol.
            "core3": core3_section,
            "denomination_token_rate": denomination_token_rate,
            # Protocol-specific extension data; see other_data definition above for structure
            "other_data": other_data,
            **({"periodic_metrics_usd": periodic_metrics_usd} if periodic_metrics_usd is not None else {}),
        }
    )


def calculate_lifetime_metrics(
    df: pd.DataFrame,
    vault_db: VaultDatabase | dict[VaultSpec, VaultRow],
    returns_column: str = "returns_1h",
    core3_protocols: dict[str, Core3ExportRecord] | None = None,
    stablecoin_rate_feeder: StablecoinRateFeeder | None = None,
    crypto_usd_conversion_context: CryptoUSDConversionContext | None = None,
    *,
    price_observations: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Calculate lifetime metrics for each vault in the provided DataFrame.

    - All-time returns
    - 3M returns, latest
    - 1M returns, latest
    - Volatility (3M)

    Lookback based on the last entry.

    Every ``period_results`` entry includes ``k_ratio``, calculated with the
    2013 formula on forward-filled daily share prices at 365 observations per
    year. It follows the existing price basis rather than estimating a separate
    net wealth curve; undefined values are ``None``. The same calculation uses
    USD-converted daily prices in ``periodic_metrics_usd``, when available.

    Performance: the frame's metric columns are converted to NumPy once
    (:func:`_prepare_vault_price_frame`), and each vault is then a set of
    array slices instead of a pandas group. On the 2026-09-25 production
    snapshot of 12,795 stablecoin vaults, this took 22.8 s, compared with
    235 s for a pandas group per vault, with identical exported rows. Most of
    that time had gone into pandas overhead on small per-vault frames, not
    into the metric arithmetic.

    Each output row contains a ``share_price_source`` string describing how
    the adapter obtained its share-price observations, or ``None`` for legacy
    metadata and adapters without a price source.

    Each output row also contains a ``denomination_token_rate`` value produced by
    :py:meth:`eth_defi.feed.stablecoin_rate.StablecoinRateFeeder.get_denomination_token_rate_section`.
    The value is a :py:class:`eth_defi.feed.stablecoin_rate.DenominationTokenRate`
    carrying both USD rate fields and, for non-USD stablecoins, native source
    currency rate fields.

    Each output row exports ``minimum_deposit`` in denomination-token units and
    ``minimum_redemption`` in vault-share units. It also exposes the exact
    smallest-unit deposit amount as an integer string in
    ``minimum_deposit_raw`` when the denomination decimals and minimum are
    available. A verified absence of a minimum is represented by zero, which
    is exact at any decimal scale. ``None`` means the limit is unavailable.
    Native collectors may supply the amount for the protocol's investor app.

    :param df:
        Cleaned price DataFrame conforming to
        :py:class:`~eth_defi.research.wrangle_vault_prices.CleanedVaultPriceRow`.
        Must have a :py:class:`~pandas.DatetimeIndex`. ERC-4626 flow estimation
        additionally requires the consecutive daily frame produced by
        :func:`calculate_hourly_returns_for_all_vaults`; otherwise the flow
        fields remain null and the reason is logged.

    :param vault_db:
        Pass all vaults or subset of vaults as VaultRows, or full VaultDatabase

    :param core3_protocols:
        Optional Core3 risk records keyed by our protocol slug, as
        returned by
        :py:func:`eth_defi.core3.vault_protocol.build_core3_protocols_for_export`.
        Threaded through to :py:func:`calculate_vault_record` to attach a
        per-vault ``core3`` summary. ``None`` to skip Core3 enrichment.

    :param stablecoin_rate_feeder:
        Stablecoin rate/depeg lookup helper shared across all vault rows in
        this calculation. If omitted, one default feeder is constructed.

    :param crypto_usd_conversion_context:
        Optional USD conversion context for the crypto bundle. ETH/BTC output
        records contain an additional ``periodic_metrics_usd`` field when it
        is supplied; all existing native metrics preserve their semantics.

    :param price_observations:
        Optional source observations before daily aggregation, indexed by
        naive UTC timestamps with ``id``, ``share_price``, ``total_assets``
        and ``block_number`` columns. Returns retain their real first and
        last observations while ``df`` supplies daily states and flows.

    :return:
        DataFrame, one row per vault.
    """
    assert isinstance(vault_db, (VaultDatabase, dict)), f"Expected vault_db to be VaultDatabase, got {type(vault_db)}"
    assert isinstance(df.index, pd.DatetimeIndex)

    if isinstance(vault_db, VaultDatabase):
        vaults_by_id = vault_db.rows
    else:
        vaults_by_id = vault_db

    assert isinstance(vaults_by_id, dict), "vaults_by_id should be a dictionary of vault metadata"

    slugify_vaults(vaults=vaults_by_id)

    if stablecoin_rate_feeder is None:
        stablecoin_rate_feeder = StablecoinRateFeeder()

    # Convert the metric columns of the whole frame to NumPy once. The loop
    # below then takes each vault's rows as small array slices instead of
    # materialising one pandas DataFrame per vault; see _VaultPriceFrame.
    price_frame = _prepare_vault_price_frame(df)
    observation_price_frame = _prepare_vault_price_frame(price_observations) if price_observations is not None else None
    # Keep only source positions for all vaults. Materialise observation arrays
    # for the current vault instead of retaining a second full set of arrays.
    observation_positions = price_observations.groupby("id", sort=False).indices if price_observations is not None else None
    vault_count = df["id"].nunique()

    # Each vault is an independent export record. A corrupted historical row
    # must not prevent the remaining vaults from being published.
    records: list[pd.Series] = []
    for vault_id, vault in tqdm(_iterate_vault_arrays(price_frame), desc="Calculating vault performance metrics", total=vault_count):
        try:
            record = _calculate_vault_record_from_arrays(
                vault,
                vaults_by_id,
                vault_id=vault_id,
                core3_protocols=core3_protocols,
                stablecoin_rate_feeder=stablecoin_rate_feeder,
                crypto_usd_conversion_context=crypto_usd_conversion_context,
                price_observations=_select_vault_arrays(observation_price_frame, observation_positions[vault_id]) if observation_price_frame is not None else None,
            )
        except (ArithmeticError, AssertionError, KeyError, TypeError, ValueError):
            logger.exception("Skipping invalid vault metrics record for %s", vault_id)
            continue
        records.append(record)

    results_df = pd.DataFrame(records)
    if results_df.empty:
        return results_df

    flow_vault_count = int(results_df["period_results"].apply(lambda periods: any(period.flow_value is not None for period in periods)).sum())
    logger.info("Calculated signed period flow metrics for %d/%d vaults", flow_vault_count, len(results_df))

    # Add ranking columns
    results_df = calculate_vault_rankings(results_df)

    results_df["generated_at"] = pd.Timestamp(native_datetime_utc_now())

    return results_df


def get_period_metrics(period_results: list[PeriodMetrics], period: Period) -> PeriodMetrics | None:
    """Get PeriodMetrics for a specific period from the results list.

    :param period_results:
        List of PeriodMetrics objects from a vault record

    :param period:
        The period to find (e.g., "1W", "1M", "3M", "6M", "1Y", "lifetime")

    :return:
        The matching PeriodMetrics or None if not found
    """
    for pm in period_results:
        if pm.period == period:
            return pm
    return None


#: Protocol-specific minimum TVL for chain and protocol rankings.
#:
#: Overrides ``min_tvl_chain_protocol`` in :py:func:`calculate_vault_rankings`.
#: Hyperliquid native vaults are typically smaller than ERC-4626 vaults, so they
#: use a lower threshold. The overall ranking threshold is unchanged.
MIN_TVL_CHAIN_PROTOCOL_BY_PROTOCOL_SLUG: dict[str, USDollarAmount] = {
    "hyperliquid": 5_000,
}


def calculate_vault_rankings(
    results_df: pd.DataFrame,
    min_tvl_chain_protocol: float = 10_000,
    min_tvl_overall: float = 50_000,
    min_tvl_curator: float = 100,
    min_tvl_chain_protocol_by_protocol_slug: dict[str, USDollarAmount] | None = None,
) -> pd.DataFrame:
    """Calculate rankings for all periods inside PeriodMetrics objects.

    Updates PeriodMetrics objects in-place within the period_results lists.
    Rankings are calculated for all 6 periods (1W, 1M, 3M, 6M, 1Y, lifetime).

    Vaults are excluded from rankings if:
    - They have no CAGR data (zero or NaN)
    - They have an error_reason set
    - They are blacklisted (risk == VaultTechnicalRisk.blacklisted)
    - They are disabled GMX products retained only for historical continuity
    - Their period TVL is below the applicable ranking threshold

    Buoy uses its protocol-specific $500 minimum for every ranking cohort.

    :param results_df:
        DataFrame from calculate_lifetime_metrics()

    :param min_tvl_chain_protocol:
        Minimum TVL required for chain and protocol rankings (default: $10,000)

    :param min_tvl_chain_protocol_by_protocol_slug:
        Per-protocol overrides of ``min_tvl_chain_protocol``, keyed by protocol slug.
        Defaults to :py:data:`MIN_TVL_CHAIN_PROTOCOL_BY_PROTOCOL_SLUG`
        (Hyperliquid native vaults: $5,000).

    :param min_tvl_overall:
        Minimum TVL required for overall rankings (default: $50,000)

    :param min_tvl_curator:
        Minimum TVL required for curator rankings (default: $100)

    :return:
        DataFrame with rankings updated in PeriodMetrics objects
    """
    periods: list[Period] = list(LOOKBACK_AND_TOLERANCES.keys())

    if min_tvl_chain_protocol_by_protocol_slug is None:
        min_tvl_chain_protocol_by_protocol_slug = MIN_TVL_CHAIN_PROTOCOL_BY_PROTOCOL_SLUG

    # Extract row-wise inputs once into plain lists: the previous
    # implementation re-fetched every column through ``results_df.loc[idx]``
    # twice per period (12 x N DataFrame row accesses), which dominated this
    # function for large vault counts.
    period_results_col = results_df["period_results"].tolist()
    risk_col = results_df["risk"].tolist()
    # A bad flag keeps a vault out of the rankings even without a blacklist,
    # because Lagoon vaults that are paused or misreport stay visible.
    flags_col = results_df["flags"].tolist() if "flags" in results_df.columns else [None] * len(results_df)
    excluded_col = [risk == VaultTechnicalRisk.blacklisted or not is_vault_rankable(flags) for risk, flags in zip(risk_col, flags_col, strict=True)]
    protocol_col = results_df["protocol"].tolist() if "protocol" in results_df.columns else [None] * len(results_df)
    deposit_closed_col = results_df["deposit_closed_reason"].tolist() if "deposit_closed_reason" in results_df.columns else [None] * len(results_df)
    chain_col = results_df["chain"]
    protocol_slug_col = results_df["protocol_slug"]
    ranking_tvl_overrides = [float(BUOY_MIN_TVL_USD) if slug == "buoy" else None for slug in protocol_slug_col]
    curator_slug_col = results_df["curator_slug"]
    min_tvl_chain_protocol_col = [min_tvl_chain_protocol_by_protocol_slug.get(slug, min_tvl_chain_protocol) for slug in protocol_slug_col.tolist()]

    for period in periods:
        # Build Series of CAGR values for this period with different TVL thresholds
        row_count = len(results_df)
        cagr_values_chain_protocol = [pd.NA] * row_count
        cagr_values_overall = [pd.NA] * row_count
        cagr_values_curator = [pd.NA] * row_count

        for i, period_results in enumerate(period_results_col):
            pm = get_period_metrics(period_results, period)
            if pm is None or pm.error_reason is not None:
                continue

            # Use net CAGR, fall back to gross
            cagr = pm.cagr_net if pm.cagr_net is not None else pm.cagr_gross

            # Apply exclusion criteria (common checks)
            is_excluded = excluded_col[i]
            deposit_closed_reason = deposit_closed_col[i]
            is_disabled_gmx = protocol_col[i] == "GMX" and pd.notna(deposit_closed_reason) and bool(deposit_closed_reason)
            tvl = pm.tvl_end if pd.notna(pm.tvl_end) else 0
            has_no_cagr = cagr is None or cagr == 0 or pd.isna(cagr)

            override = ranking_tvl_overrides[i]
            chain_protocol_threshold = override if override is not None else min_tvl_chain_protocol_col[i]
            curator_threshold = override if override is not None else min_tvl_curator
            overall_threshold = override if override is not None else min_tvl_overall

            # Chain/protocol rankings use lower TVL threshold.
            if not (is_excluded or is_disabled_gmx or tvl < chain_protocol_threshold or has_no_cagr):
                cagr_values_chain_protocol[i] = cagr

            # Curator rankings include smaller vaults, but still omit unknown
            # curators because there is no meaningful comparison group.
            if not (is_excluded or is_disabled_gmx or tvl < curator_threshold or has_no_cagr):
                cagr_values_curator[i] = cagr

            # Overall rankings use higher TVL threshold
            if not (is_excluded or is_disabled_gmx or tvl < overall_threshold or has_no_cagr):
                cagr_values_overall[i] = cagr

        cagr_series_chain_protocol = pd.Series(cagr_values_chain_protocol, index=results_df.index)
        cagr_series_overall = pd.Series(cagr_values_overall, index=results_df.index)
        cagr_series_curator = pd.Series(cagr_values_curator, index=results_df.index)

        # Calculate rankings with different series
        overall_ranks = cagr_series_overall.rank(method="min", ascending=False, na_option="keep")
        chain_ranks = cagr_series_chain_protocol.groupby(chain_col).rank(method="min", ascending=False, na_option="keep")
        protocol_ranks = cagr_series_chain_protocol.groupby(protocol_slug_col).rank(method="min", ascending=False, na_option="keep")
        curator_ranks = cagr_series_curator.groupby(curator_slug_col).rank(method="min", ascending=False, na_option="keep")

        overall_ranks_list = overall_ranks.tolist()
        chain_ranks_list = chain_ranks.tolist()
        protocol_ranks_list = protocol_ranks.tolist()
        curator_ranks_list = curator_ranks.tolist()

        # Update PeriodMetrics objects in-place
        for i, period_results in enumerate(period_results_col):
            pm = get_period_metrics(period_results, period)
            if pm is not None:
                pm.ranking_overall = int(overall_ranks_list[i]) if pd.notna(overall_ranks_list[i]) else None
                pm.ranking_chain = int(chain_ranks_list[i]) if pd.notna(chain_ranks_list[i]) else None
                pm.ranking_protocol = int(protocol_ranks_list[i]) if pd.notna(protocol_ranks_list[i]) else None
                pm.ranking_curator = int(curator_ranks_list[i]) if pd.notna(curator_ranks_list[i]) else None

    return results_df


#: Protocol slugs for vaults where we do not necessarily have
#: on-chain deposit/redeem event data.
#:
#: These vaults get their data from off-chain APIs (e.g. GRVT, Hyperliquid, Lighter)
#: or are hardcoded protocol entries that may lack standard ERC-4626 events.
SPECIAL_VAULT_PROTOCOL_SLUGS = {"neutral-trade", "grvt", "hyperliquid", "lighter", "hibachi", "derive"}


def is_special_vault(
    protocol_slug: str,
    vault_address: str,
    chain_id: int | None = None,
) -> bool:
    """Check if a vault is a special vault that may not have deposit/redeem event data.

    - GRVT and Hyperliquid vaults get data from off-chain APIs
    - Hardcoded protocol vaults may lack standard ERC-4626 deposit/redeem events

    :param protocol_slug:
        Protocol slug (e.g. "grvt", "hyperliquid", "morpho")

    :param vault_address:
        Vault contract address

    :param chain_id:
        EVM chain ID when available for chain-scoped exemptions.

    :return:
        True if this vault should bypass the minimum event count filter
    """
    return protocol_slug in SPECIAL_VAULT_PROTOCOL_SLUGS or is_hardcoded_vault(vault_address, chain_id)


def clean_lifetime_metrics(
    lifetime_data_df: pd.DataFrame,
    broken_max_nav_value: USDollarAmount = 99_000_000_000,
    lifetime_min_nav_threshold: USDollarAmount = 100.00,
    max_annualised_return: Percent = 3.0,
    min_events: int = 25,
    logger: Callable[[str], None] = print,
) -> pd.DataFrame:
    """Filter lifetime metrics by NAV, activity and available annualised returns.

    Apply the shared analysis filters to records from
    :py:func:`calculate_lifetime_metrics`. Unavailable CAGR is expected for
    young vaults and does not remove otherwise eligible absolute returns.

    :param lifetime_data_df:
        Lifetime records indexed by name or row ID, with numeric or nullable
        ``cagr``, ``peak_nav`` and ``event_count`` plus protocol/address columns.
    :param broken_max_nav_value:
        Maximum accepted lifetime peak assets in denomination units.
    :param lifetime_min_nav_threshold:
        Minimum lifetime peak assets in denomination units.
    :param max_annualised_return:
        Exclusive upper bound for available CAGR; ``3.0`` means 300%.
    :param min_events:
        Minimum discovery events, except for supported special vault families.
    :param logger:
        Progress callback.

    :return:
        Cleaned lifetime dataframe
    """

    # Filter FRAX vault with broken interface
    lifetime_data_df = lifetime_data_df[~lifetime_data_df.index.isna()]

    # Filter out some vaults that report broken NAV
    broken_mask = lifetime_data_df["peak_nav"] > broken_max_nav_value
    logger(f"Vault entries with too high NAV values filtered out: {len(lifetime_data_df[broken_mask])}")
    lifetime_data_df = lifetime_data_df[~broken_mask]

    # Filter out some vaults that have too little NAV (ATH NAV)
    broken_mask = lifetime_data_df["peak_nav"] <= lifetime_min_nav_threshold
    logger(f"Vault entries with too small ATH NAV values filtered out: {len(lifetime_data_df[broken_mask])}")
    lifetime_data_df = lifetime_data_df[~broken_mask]

    # Missing CAGR must not discard a young vault with valid absolute returns.
    broken_mask = (lifetime_data_df["cagr"] >= max_annualised_return).fillna(False)
    logger(f"Vaults abnormally high returns: {len(lifetime_data_df[broken_mask])}")
    lifetime_data_df = lifetime_data_df[~broken_mask]

    # Filter out some vaults that have not seen many deposit and redemptions.
    # Special vaults (GRVT, Hyperliquid, hardcoded protocols) are exempt
    # because we do not necessarily have onchain deposit/redeem event data for them.
    special_mask = lifetime_data_df.apply(
        lambda row: is_special_vault(row["protocol_slug"], row["address"], row.get("chain_id")),
        axis=1,
    )
    broken_mask = (lifetime_data_df["event_count"] < min_events) & ~special_mask
    logger(f"Vault entries with too few deposit and redeem events (min {min_events}) filtered out: {len(lifetime_data_df[broken_mask])}")
    lifetime_data_df = lifetime_data_df[~broken_mask]
    return lifetime_data_df


def combine_return_columns(
    gross: pd.Series,
    net: pd.Series,
    new_line: str = " ",
    mode: Literal["percent", "usd"] = "percent",
    profit_presentation: Literal["split", "net_only"] = "split",
) -> pd.Series:
    """Create combined net / (gross) returns column for display.

    Display values such as ``8.3% (10.5%)`` while keeping missing values distinct
    from real zero returns or zero assets. The two input series must share an
    index; formatting preserves that index.

    :param gross:
        Numeric or nullable gross returns, or peak assets in USD mode.

    :param net:
        Numeric or nullable net returns, or current assets in USD mode.

    :param new_line:
        Separator between the net value and parenthesised gross value.
    :param mode:
        Percentage returns or denomination-unit asset values.
    :param profit_presentation:
        Show both values, or prefer net with gross as the fallback.

    :return:
        Combined string series
    """

    assert gross.index.equals(net.index), f"Gross and net series must have the same index {len(gross)} != {len(net)}"

    format_spec = ".1%" if mode == "percent" else ",.0f"
    gross_text = gross.map(lambda value: format(value, format_spec) if pd.notna(value) else "---").astype("str")
    net_text = net.map(lambda value: format(value, format_spec) if pd.notna(value) else "---").astype("str")
    if mode == "percent" and profit_presentation == "net_only":
        fallback = (gross_text + " (g)").where(gross.notna(), "---")
        return (net_text + " (n)").where(net.notna(), fallback)
    return net_text + new_line + "(" + gross_text + ")"


def format_lifetime_table(df: pd.DataFrame, add_index: bool = False, add_address: bool = False, add_share_token: bool = False, drop_blacklisted: bool = True, profit_presentation: Literal["split", "net_only"] = "split", html_links: bool = False) -> pd.DataFrame:  # noqa: FBT001, FBT002 - Preserve the existing positional display options.
    """Format table for human readable output.

    Format the numeric and nullable fields from
    :py:func:`calculate_lifetime_metrics` as display text. Missing returns and
    risk metrics render as ``---`` rather than suggesting zero performance.

    :param df:
        Lifetime metric records with numeric or nullable returns, risk metrics
        and vault metadata columns.

    :param add_index:
        Add 1, 2, 3... index column

    :param add_address:
        Add address as a separate column.

        For vault address list copy-pasted.

    :param add_share_token:
        Include the share-token symbol as a separate column.

    :param drop_blacklisted:
        Remove vaults we have manually flagged as troublesome.

    :param profit_presentation:
        Show net and gross returns together, or only the net return.

    :param html_links:
        Wrap Name, Chain, and Protocol values in ``<a>`` tags
        linking to `tradingstrategy.ai <https://tradingstrategy.ai>`__.
        Use :py:func:`display_lifetime_table` to render the result
        with compact styling in a Jupyter notebook.

        Example::

            from eth_defi.research.vault_metrics import (
                format_lifetime_table,
                display_lifetime_table,
            )

            formatted = format_lifetime_table(df, html_links=True)
            display_lifetime_table(formatted)

    :return:
        Human readable data frame
    """

    df = df.copy()

    if drop_blacklisted:
        df = df.loc[df["risk"] != VaultTechnicalRisk.blacklisted]

    del df["start_date"]  # We have Age

    df["cagr"] = combine_return_columns(
        gross=df["cagr"],
        net=df["cagr_net"],
        profit_presentation=profit_presentation,
    )

    df["lifetime_return"] = combine_return_columns(
        gross=df["lifetime_return"],
        net=df["lifetime_return_net"],
        profit_presentation=profit_presentation,
    )

    df["three_months_cagr"] = combine_return_columns(
        gross=df["three_months_cagr"],
        net=df["three_months_cagr_net"],
        profit_presentation=profit_presentation,
    )

    # df["three_months_returns"] = combine_return_columns(
    #    gross=df["three_months_returns"],
    #    net=df["three_months_returns_net"],
    # )

    df["one_month_cagr"] = combine_return_columns(
        gross=df["one_month_cagr"],
        net=df["one_month_cagr_net"],
        profit_presentation=profit_presentation,
    )

    # df["one_month_returns"] = combine_return_columns(
    #    gross=df["one_month_returns"],
    #    net=df["one_month_returns_net"],
    # )

    df["current_nav"] = combine_return_columns(
        gross=df["peak_nav"],
        net=df["current_nav"],
        mode="usd",
    )

    def _str_enum_set(v: set[VaultFlag] | list[VaultFlag] | None) -> str:
        if v is None or pd.isna(v):
            return ""
        return ", ".join(str(val) for val in v)

    df["three_months_volatility"] = df["three_months_volatility"].apply(lambda x: f"{x:.1%}" if pd.notna(x) else "---")
    df["three_months_sharpe"] = df["three_months_sharpe"].apply(lambda x: f"{x:.1f}" if pd.notna(x) else "---")
    df["event_count"] = df["event_count"].apply(lambda x: f"{x:,}")
    df["risk"] = df["risk"].apply(lambda x: x.get_risk_level_name() if x is not None else "Unknown")
    df["lockup"] = df["lockup"].apply(lambda x: f"{x.days}" if pd.notna(x) else "---")

    def _format_withdrawal_period(period: datetime.timedelta | None) -> str:
        """Format a withdrawal period as fractional days for the table.

        :param period:
            Withdrawal wait bound, or ``None`` when unavailable.

        :return:
            Fractional day string, or ``---`` when unavailable.
        """
        if pd.isna(period):
            return "---"
        return f"{period.total_seconds() / 86_400:g}"

    for column in ("min_withdrawal_period", "max_withdrawal_period", "estimated_settlement"):
        if column in df.columns:
            df[column] = df[column].apply(_format_withdrawal_period)
    if "redemption_request_observation" in df.columns:
        observations = df.pop("redemption_request_observation")
        if observations.map(lambda value: isinstance(value, dict)).any():
            df["Redemption request status"] = observations.map(lambda value: f"{value['status']} ({value['observed_at']})" if isinstance(value, dict) else "---")
            uses_epochs = observations.map(lambda value: isinstance(value, dict) and "unlock_epochs_min" in value)
            if uses_epochs.any():
                df["Withdrawal unlock epochs"] = observations.map(lambda value: f"{value['unlock_epochs_min']}–{value['unlock_epochs_max']}" if isinstance(value, dict) and "unlock_epochs_min" in value else "---")
    df["flags"] = df["flags"].apply(_str_enum_set)

    # Format lending protocol statistics
    df["utilisation"] = df["utilisation"].apply(lambda x: f"{x:.1%}" if pd.notna(x) else "---")
    df["available_liquidity"] = df["available_liquidity"].apply(lambda x: f"${x:,.0f}" if pd.notna(x) else "---")

    # Optionally wrap name, chain, and protocol in <a> links.
    # Must be done before the columns they depend on are deleted below.
    if html_links:
        if "trading_strategy_link" in df.columns:
            df["name"] = df.apply(
                lambda row: f'<a href="{row["trading_strategy_link"]}">{row["name"]}</a>',
                axis=1,
            )
        if "chain" in df.columns:
            df["chain"] = df["chain"].apply(
                lambda name: f'<a href="{_get_trading_strategy_chain_link(name)}">{name}</a>',
            )
        if "protocol" in df.columns and "protocol_slug" in df.columns:
            df["protocol"] = df.apply(
                lambda row: f'<a href="{_get_trading_strategy_protocol_link(row["protocol_slug"])}">{row["protocol"]}</a>',
                axis=1,
            )

    def _del(x):
        if x in df.columns:
            del df[x]
        return x

    # Combined to fee_label
    _del("mgmt_fee")
    _del("perf_fee")
    _del("deposit_fee")
    _del("withdraw_fee")
    _del("deposit_permission")
    _del("whitelist")

    # Combined
    _del("cagr_net")
    _del("lifetime_return_net")
    _del("three_months_cagr_net")
    _del("three_months_returns_net")
    _del("one_month_returns")
    _del("one_month_cagr_net")
    _del("one_month_returns_net")
    _del("three_months_sharpe_net")
    _del("three_months_returns")
    _del("peak_nav")
    _del("address")
    _del("chain_id")
    # Machine-readable deployment identity is exported through the JSON API,
    # not the human-readable metrics table. For now these fields specifically
    # support distinguishing Lighter on Robinhood from Lighter on Ethereum;
    # the table continues to display the synthetic Lighter chain name.
    _del("deployment")
    _del("deployment_chain_id")
    _del("end_date")
    _del("risk_numeric")
    _del("stablecoinish")
    _del("last_updated_at")
    _del("last_updated_block")
    _del("features")
    _del("strategy_tags")
    _del("fee_mode")
    _del("high_water_mark")
    _del("fee_internalised")
    _del("gross_fees")
    _del("net_fees")
    _del("index")

    # Time range diagnostics variables
    _del("one_month_start")
    _del("one_month_end")
    _del("one_month_samples")
    _del("three_months_start")
    _del("three_months_end")
    _del("three_months_samples")
    _del("lifetime_start")
    _del("lifetime_end")
    _del("lifetime_samples")
    _del("vault_slug")
    _del("protocol_slug")

    _del("normalised_denomination")
    _del("denomination_slug")

    _del("first_updated_at")
    _del("first_updated_block")
    _del("last_updated_block")
    _del("last_share_price")

    # Addresses
    _del("share_token_address")
    _del("denomination_token_address")

    # Token decimals are exported via JSON API (used for raw-amount math), not
    # for the human-readable table.
    _del("share_token_decimals")
    _del("denomination_decimals")
    _del("minimum_deposit_raw")

    _del("link")

    # New structured period metrics (not for human-readable table)
    _del("period_results")

    # Ranking columns (not for human-readable table)
    _del("ranking_overall_3m")
    _del("ranking_chain_3m")
    _del("ranking_protocol_3m")
    _del("ranking_curator_3m")

    # Lending protocol statistics are kept in the table (formatted above)

    # Curator metadata exported via JSON API, not human-readable table
    _del("curator_slug")
    _del("curator_name")
    _del("protocol_curator")

    # Offchain descriptions and protocol extension data are exported via JSON API, not human-readable table
    _del("description")
    _del("short_description")
    _del("deposit_manager")
    _del("other_data")
    _del("core3")
    _del("denomination_token_rate")

    # Metadata timestamp, not relevant for human-readable table
    _del("generated_at")

    if not add_share_token:
        _del("share_token")
    else:
        df = df.rename(columns={"share_token": "Share token"})

    df = df.rename(
        columns={
            "cagr": "Lifetime return ann. (net / gross)",
            "lifetime_return": "Lifetime return abs. (net / gross)",
            # "three_months_returns": "3M return abs. (net / gross)",
            "three_months_cagr": "3M return ann. (net / gross)",
            "three_months_volatility": "3M volatility",
            "three_months_sharpe": "3M sharpe",
            # "one_month_returns": "1M return abs. (net / gross)",
            "one_month_cagr": "1M return ann. (net / gross)",
            "event_count": "Deposit events",
            "current_nav": "TVL USD (current / peak)",
            "years": "Age (years)",
            "denomination": "Denomination",
            "source_denomination": "Source denomination",
            "chain": "Chain",
            "protocol": "Protocol",
            "risk": "Risk",
            "vault_poll_frequency": "Scan cycle",
            "share_price_source": "Share price source",
            "nav_timestamp": "NAV published at",
            "nav_age_seconds": "NAV age seconds",
            "nav_stale": "NAV stale",
            # "end_date": "Latest deposit",
            "name": "Name",
            "lockup": "Lock up est. days",
            "min_withdrawal_period": "Withdrawal min. days",
            "max_withdrawal_period": "Withdrawal max. days",
            "withdrawal_delay_type": "Withdrawal type",
            "estimated_settlement": "Settlement est. days",
            "fee_label": "Fees (mgmt / perf / dep / with)",
            "flags": "Flags",
            "notes": "Notes",
            "id": "id",
            "trading_strategy_link": "Link",
            "deposit_closed_reason": "Deposit closed reason",
            "deposits_open": "Deposits open",
            "redemption_closed_reason": "Redemption closed reason",
            "deposit_next_open": "Deposit next open",
            "redemption_next_open": "Redemption next open",
            "available_liquidity": "Available liquidity",
            "utilisation": "Utilisation",
            "account_pnl": "Account pnl",
            "follower_count": "Follower count",
            "cumulative_volume": "Cumulative volume",
            "leader_fraction": "Leader fraction",
            "leader_commission": "Leader commission",
            "netflow": "Netflow",
            "manual_review_status": "Manual review",
            "minimum_deposit": "Minimum deposit",
            "minimum_redemption": "Minimum redemption",
        }
    )

    # Check for manual humbling
    for c in df.columns:
        if c != "id":
            assert c[0].isupper() or c[0].isdigit(), f"Did not properly human label lifetime table column: {c}"

    if add_index:
        df.insert(0, "#", range(1, len(df) + 1))
        df = df.set_index("#")
    else:
        df = df.set_index("Name")

    if add_address:
        df["Address"] = df["id"].apply(lambda x: x.split("-")[1])

    return df


def display_lifetime_table(df: pd.DataFrame):
    """Render a formatted lifetime table as compact HTML in a Jupyter notebook.

    Produces an HTML table with minimal cell padding and renders
    ``<a>`` links created by :py:func:`format_lifetime_table` with
    ``html_links=True``.

    Example::

        formatted = format_lifetime_table(df, html_links=True)
        display_lifetime_table(formatted)

    :param df:
        DataFrame returned by :py:func:`format_lifetime_table`.
    """
    from IPython.display import HTML, display

    style = "<style>table.lifetime-table td, table.lifetime-table th { padding: 2px 6px; white-space: nowrap; }</style>"
    table_html = df.to_html(escape=False, classes="lifetime-table")
    display(HTML(style + table_html))


@dataclass(frozen=True, slots=True)
class VaultReport:
    """One vault data analysed"""

    vault_metadata: dict

    #: Rolling returns chart
    rolling_returns_chart: Figure

    #: Performance table
    #:
    #: Needs to have quantstats installed
    # performance_metrics_df: pd.DataFrame | None

    performance_stats: PerformanceStats

    daily_returns: pd.Series
    hourly_returns: pd.Series

    #: All hourly columns
    hourly_df: pd.DataFrame


def analyse_vault(
    vault_db: VaultDatabase,
    prices_df: pd.DataFrame,
    spec: VaultSpec,
    returns_col: str = "returns_1h",
    logger=print,
    chart_frequency: Literal["hourly", "daily"] = "daily",
) -> VaultReport | None:
    """Create charts and tables to analyse a vault performance.

    - We plot our annualised 1 month rolling returns on the chart, to see how vaults move in the direction of the markets, or what kind of outliers there are

    :param vault_db:
        Database of all vault metadata

    :param price_df:
        Cleaned price and returns data for all vaults.

        Can be be in any time frame.

    :param id:
        Vault chain + address to analyse, e.g. "1-0x1234567890abcdef1234567890abcdef12345678"

    :param chart_frequency:
        Do we plot based on daily or hourly datapoints.

        Hourly data has too many points, chocking Plotly.

    :return:
        Analysis report to display.

        None if the vault does not have price data.
    """
    returns_df = prices_df

    id = spec.as_string_id()

    vault_metadata = vault_db.get(spec)
    if vault_metadata is None:
        assert vault_metadata, f"Vault with id {spec} not found in vault database"

    chain_name = get_chain_name(spec.chain_id)
    name = vault_metadata["Name"]
    subtitle = f"{vault_metadata['Symbol']} / {vault_metadata['Denomination']} {vault_metadata['Address']} on {chain_name}, on {vault_metadata['Protocol']} protocol"

    # Use cleaned returns data and resample it to something useful
    vault_df = returns_df.loc[returns_df["id"] == id]

    vault_df = forward_fill_vault(vault_df)

    cleaned_price_series = vault_df["share_price"]
    cleaned_price_series = cleaned_price_series
    daily_prices, daily_returns = prepare_daily_share_price_series(cleaned_price_series)
    daily_returns = daily_returns.dropna()

    hourly_prices = cleaned_price_series.resample("h").last()  # Take last price of each day
    hourly_returns = hourly_prices.dropna().pct_change().dropna()

    # logger(f"Examining vault {name}: {id}, having {len(returns_series):,} raw returns, {len(hourly_returns):,} hourly and {len(daily_returns):,} daily returns")
    nav_series = vault_df["total_assets"]

    # Uncleaned share price that may contain abnormal return values
    price_series = vault_df["share_price"]

    # Calculate cumulative returns (what $1 would grow to)
    # cumulative_returns = (1 + hourly_returns).cumprod()

    if len(price_series) < 2:
        # f"Price data must have at least two rows: {vault_df}"
        return None

    start_share_price = vault_df["share_price"].iloc[0]
    end_share_price = vault_df["share_price"].iloc[-1]
    logger(f"Share price movement: {start_share_price:.4f} {vault_df.index[0]} -> {end_share_price:.4f} {vault_df.index[-1]}")

    # Create figure with secondary y-axis
    fig = make_subplots(specs=[[{"secondary_y": True}]])

    if chart_frequency == "daily":
        price_series = price_series.resample("D").last()  # Resample to daily prices
        nav_series = nav_series.resample("D").last()  # Resample NAV to daily
    else:
        # Assume default data is hourly
        pass

    # Add cumulative returns trace on a separate y-axis (share same axis as share price)
    # fig.add_trace(
    #    go.Scatter(x=cumulative_returns.index, y=cumulative_returns.values, name="Cumulative returns (cleaned)", line=dict(color="darkgreen", width=4), opacity=0.75),
    #     secondary_y=False,
    # )

    # Add share price trace on primary y-axis
    fig.add_trace(
        go.Scatter(x=price_series.index, y=price_series.values, name="Share Price", line=dict(color="green", width=4), opacity=0.75),
        secondary_y=False,
    )

    # Add NAV trace on secondary y-axis
    fig.add_trace(
        go.Scatter(x=nav_series.index, y=nav_series.values, name="TVL", line=dict(color="blue", width=4), opacity=0.75),
        secondary_y=True,
    )

    # Set titles and labels
    fig.update_layout(
        title=dict(text=f"{name}: Cumulative returns, TVL and share price<br><sub>{subtitle}</sub>", x=0.5, xanchor="center", y=0.95),
        hovermode="x unified",
        template=pio.templates.default,
        showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.05, xanchor="center", x=0.5),
        margin=dict(t=150),
    )

    # Set y-axes titles
    fig.update_yaxes(title_text=f"Share Price ({vault_metadata['Denomination']})", secondary_y=False)
    fig.update_yaxes(title_text=f"TVL ({vault_metadata['Denomination']})", secondary_y=True)

    performance_stats = calc_stats(daily_prices)
    performance_stats.name = name

    return VaultReport(
        vault_metadata=vault_metadata,
        rolling_returns_chart=fig,
        performance_stats=performance_stats,
        daily_returns=daily_returns,
        hourly_returns=hourly_returns,
        hourly_df=vault_df,
    )


def calculate_performance_metrics_for_all_vaults(
    vault_db: VaultDatabase,
    prices_df: pd.DataFrame,
    logger: Callable[[str], None] = print,
    lifetime_min_nav_threshold: USDollarAmount = 100.00,
    broken_max_nav_value: USDollarAmount = 99_000_000_000,
    cagr_too_high: Percent = 10_000,
    min_events: int = 25,
) -> pd.DataFrame:
    """Calculate performance metrics for each vault.

    Apply NAV, event-count and extreme-CAGR filters to stablecoin vault metrics.
    Young vaults with valid absolute returns remain eligible while their CAGR
    is unavailable. This helper expects cleaned price observations; callers
    requiring daily flow estimates must prepare daily states first.

    :param vault_db:
        Stablecoin vault metadata keyed by vault identity.
    :param prices_df:
        Timestamp-indexed cleaned observations with vault IDs, prices and assets.
    :param logger:
        Progress callback.
    :param lifetime_min_nav_threshold:
        Minimum lifetime peak assets in denomination units.
    :param broken_max_nav_value:
        Maximum accepted lifetime peak assets in denomination units.
    :param cagr_too_high:
        Exclusive upper bound for available lifetime CAGR.
    :param min_events:
        Minimum discovery events, except for supported special vault families.

    :return:
        DataFrame with lifetime metrics for each vault, indexed by vault name.
    """

    lifetime_data_df = calculate_lifetime_metrics(prices_df, vault_db).sort_values(by="cagr", ascending=False).set_index("name")
    assert not lifetime_data_df.index.duplicated().any(), f"There are duplicate vault names in the index: {lifetime_data_df.index}"
    logger(f"Calculated lifetime data for {len(lifetime_data_df):,} vaults")
    return clean_lifetime_metrics(
        lifetime_data_df,
        broken_max_nav_value=broken_max_nav_value,
        lifetime_min_nav_threshold=lifetime_min_nav_threshold,
        max_annualised_return=cagr_too_high,
        min_events=min_events,
        logger=logger,
    )


def format_vault_database(
    vault_db: VaultDatabase,
    index=True,
) -> pd.DataFrame:
    """Format vault database for human readable output.

    :param vault_db:
        Vault database to format

    :return:
        DataFrame with vault metadata, with human readable columns
    """

    rows = vault_db.rows
    data = list(rows.values())
    df = pd.DataFrame(data)

    # Build useful columns out of raw pickled Python data
    # _detection_data contains entries as ERC4262VaultDetection class
    entry: ERC4262VaultDetection
    df["Chain"] = df["_detection_data"].apply(lambda entry: get_chain_name(entry.chain))
    df["Protocol identified"] = df["_detection_data"].apply(lambda entry: entry.is_protocol_identifiable())
    df["Stablecoin denominated"] = df["_denomination_token"].apply(lambda token_data: is_stablecoin_like(token_data["symbol"]) if pd.notna(token_data) else False)
    df["ERC-7540"] = df["_detection_data"].apply(lambda entry: entry.is_erc_7540())
    df["ERC-7575"] = df["_detection_data"].apply(lambda entry: entry.is_erc_7575())
    df["Fee detected"] = df.apply(lambda row: (row["Mgmt fee"] is not None) or (row["Perf fee"] is not None), axis=1)
    # Event counts
    df["Deposit count"] = df["_detection_data"].apply(lambda entry: entry.deposit_count)
    df["Redeem count"] = df["_detection_data"].apply(lambda entry: entry.redeem_count)
    df["Total events"] = df["Deposit count"] + df["Redeem count"]
    df["Mgmt fee"] = df["Mgmt fee"].fillna("<unknown>")
    df["Perf fee"] = df["Mgmt fee"].fillna("<unknown>")
    df["Age"] = native_datetime_utc_now() - df["First seen"]
    df["NAV"] = df["NAV"].astype("float64")
    if index:
        df = df.sort_values(["Chain", "Address"])
        df = df.set_index(["Chain", "Address"])
    return df


def format_vault_header(vault_row: pd.Series) -> pd.Series:
    """Format vault header for human readable output.

    See :py:func:`format_vault_database`

    :return:
        DataFrame with formatted performance metrics
    """

    assert isinstance(vault_row, pd.Series), f"vault_row must be a pandas Series, got {type(vault_row)}"

    keys = [
        "Name",
        "Chain",
        "Address",
        "Denomination",
        "NAV",
        "First seen",
        "Total events",
        "Age",
    ]

    return vault_row[keys]


def format_ffn_performance_stats(
    report: PerformanceStats,
    prefix_series: pd.Series | None = None,
) -> pd.Series:
    """Format FFN report for human readable output.

    - Return a Series with formatted performance metrics
    - Multiple series can be combined to a comparison table

    :param prefix_data:
        Extra header data to insert.

    :param report:
        FFN performance report to format

    :return:
        DataFrame with formatted performance metrics
    """
    assert isinstance(report, PerformanceStats), f"report must be an instance of PerformanceStats, got {type(report)}"

    # Get the keys
    stat_definitions = report._stats()

    def _format(k, f, raw):
        # if rf is a series print nan
        if k == "rf" and not isinstance(raw, float):
            return np.nan
        elif f is None:
            return raw
        elif f == "p":
            return fmtp(raw)
        elif f == "n":
            return fmtn(raw)
        elif f == "dt":
            return raw.strftime("%Y-%m-%d")
        else:
            raise NotImplementedError("unsupported format %s" % f)

    keys = []
    values = []
    for key, name, typ in stat_definitions:
        if not name:
            continue
        keys.append(name)
        raw = getattr(report, key, "")
        values.append(_format(key, typ, raw))

    data_series = pd.Series(values, index=keys)

    if prefix_series is not None:
        return pd.concat([prefix_series, data_series])
    else:
        return data_series


#: Group headings for FFN performance stats, matching the None
#: separators in ``PerformanceStats._stats()``.
FFN_GROUP_HEADINGS = [
    "Overview",
    "Returns",
    "Period returns",
    "Daily statistics",
    "Monthly statistics",
    "Yearly statistics",
    "Drawdown statistics",
]


def format_ffn_performance_stats_grouped(
    report: PerformanceStats,
    prefix_series: pd.Series | None = None,
) -> list[tuple[str, pd.Series]]:
    """Format FFN report as logically grouped sections.

    Returns a list of ``(heading, series)`` tuples where each tuple
    represents a group of related metrics. The groups correspond to
    the ``None`` separators in FFN's ``PerformanceStats._stats()``.

    :param report:
        FFN performance report to format.

    :param prefix_series:
        Extra header data to prepend to the first group.

    :return:
        List of ``(heading, series)`` tuples for each logical group.
    """
    assert isinstance(report, PerformanceStats), f"report must be an instance of PerformanceStats, got {type(report)}"

    stat_definitions = report._stats()

    def _format(k, f, raw):
        if k == "rf" and not isinstance(raw, float):
            return np.nan
        elif f is None:
            return raw
        elif f == "p":
            return fmtp(raw)
        elif f == "n":
            return fmtn(raw)
        elif f == "dt":
            return raw.strftime("%Y-%m-%d")
        else:
            raise NotImplementedError("unsupported format %s" % f)

    # Split stats into groups at None boundaries
    groups = []
    current_keys = []
    current_values = []

    for key, name, typ in stat_definitions:
        if not name:
            # None separator = group boundary
            if current_keys:
                groups.append(pd.Series(current_values, index=current_keys))
                current_keys = []
                current_values = []
            continue
        current_keys.append(name)
        raw = getattr(report, key, "")
        current_values.append(_format(key, typ, raw))

    # Don't forget the last group (no trailing None)
    if current_keys:
        groups.append(pd.Series(current_values, index=current_keys))

    # Prepend prefix_series to first group
    if prefix_series is not None and len(groups) > 0:
        groups[0] = pd.concat([prefix_series, groups[0]])

    # Pair groups with headings
    result = []
    for i, group_series in enumerate(groups):
        heading = FFN_GROUP_HEADINGS[i] if i < len(FFN_GROUP_HEADINGS) else f"Group {i + 1}"
        result.append((heading, group_series))

    return result


def cross_check_data(
    vault_db: VaultDatabase,
    prices_df: pd.DataFrame,
    printer: Callable[[str], None] = print,
) -> int:
    """Check that each price identity has a vault metadata entry.

    Hourly price data repeats each chain and address many times. Deduplicate
    these columns before building string keys so the check scales with the
    number of vaults rather than the number of price rows. The ``id`` column
    is deliberately not used: the existing check validates chain and address.

    :param vault_db: Metadata keyed by chain and address.
    :param prices_df: Price rows containing ``chain`` and ``address`` columns.
    :param printer: Report one message per distinct missing vault identity.
    :return: Number of distinct missing vault identities; normally zero.
    """

    vault_db_entries = set(k.as_string_id() for k in vault_db.keys())

    identity_pairs = prices_df[["chain", "address"]].drop_duplicates()
    prices_df_ids = set(identity_pairs["chain"].astype(str) + "-" + identity_pairs["address"].astype(str))

    errors = 0
    for entry in prices_df_ids:
        if entry not in vault_db_entries:
            printer(f"Price data has entry {entry} that is not in vault database")
            errors += 1

    return errors


def _can_regularise_daily_with_arrays(df_work: pd.DataFrame) -> bool:
    """Check whether the whole-frame daily regularisation supports a frame.

    The array implementation reproduces pandas' per-vault
    ``resample("D").last()`` result, including the column dtypes pandas
    produces when the per-vault results are concatenated. That reproduction
    is written for the column types the cleaned price Parquet contains. Other
    frames, for example hand-built test frames with unusual dtypes, use the
    original per-vault pandas loop.

    :param df_work:
        Vault price rows indexed by timestamp.
    :return:
        ``True`` when :func:`_regularise_daily_with_arrays` can process the frame.
    """
    if "share_price" not in df_work.columns or df_work["share_price"].dtype != np.dtype("float64"):
        return False
    if df_work.index.hasnans or df_work.index.tz is not None:
        # Calendar days are computed from UTC nanoseconds; timezone-aware
        # input keeps pandas' local-day resampling.
        return False
    for dtype in df_work.dtypes:
        # Extension arrays (Arrow, nullable, string) and NumPy float and
        # datetime columns keep their dtype through resampling with missing
        # values. NumPy integer and bool columns change dtype; those two
        # cases are reproduced below. Anything else uses the pandas loop.
        if isinstance(dtype, pd.api.extensions.ExtensionDtype):
            continue
        if dtype.kind not in "fMiub":
            return False
    return True


def _regularise_daily_with_arrays(df_work: pd.DataFrame, returns_column: str) -> pd.DataFrame:
    """Regularise every vault to calendar days in one pass over the frame.

    Produces exactly the frame that the per-vault loop in
    :func:`_calculate_regular_daily_returns` builds from
    ``resample("D").last()``, forward filling, returns and ``pd.concat()``,
    but with a fixed number of whole-frame array operations per column
    instead of about 6 ms of pandas overhead per vault. On the 12,795-vault
    production snapshot the loop took about 77 s and this function 12 s.

    For each vault, output rows are the calendar days from its first to its
    last observation. Each output cell is the last non-missing value of that
    column on that day, by source row order, as ``resample().last()`` picks
    it. Non-sparse columns then take the most recent earlier value within the
    same vault, which is the forward fill.

    :param df_work:
        Vault price rows accepted by :func:`_can_regularise_daily_with_arrays`.
    :param returns_column:
        Name assigned to the calculated percentage-return column.
    :return:
        Daily vault rows, identical to the per-vault implementation.
    """
    frame = df_work.copy(deep=False)

    # Same freshness marker as the pandas loop: a day's state is observed
    # only when its source row had all three accounting values.
    has_complete_state_columns = all(column in frame.columns for column in ERC4626_FLOW_STATE_COLUMNS)
    state_fresh = frame[list(ERC4626_FLOW_STATE_COLUMNS)].notna().all(axis=1).to_numpy() if has_complete_state_columns else np.zeros(len(frame), dtype=bool)
    if VAULT_STATE_OBSERVED_COLUMN in frame.columns:
        frame[VAULT_STATE_OBSERVED_COLUMN] = frame[VAULT_STATE_OBSERVED_COLUMN].fillna(False).astype(bool).to_numpy() & state_fresh
    else:
        frame[VAULT_STATE_OBSERVED_COLUMN] = state_fresh

    # Vault groups in the same order as groupby(["chain", "address"]), which
    # sorts by the key and drops rows with a missing key.
    grouped = frame.groupby(["chain", "address"], sort=True)
    group_codes = grouped.ngroup().to_numpy()
    group_keys = grouped.size().index
    source_rows = np.flatnonzero(group_codes >= 0)
    group_codes = group_codes[source_rows]
    group_count = len(group_keys)

    # Calendar of each vault: its first to last UTC day with observations.
    days = frame.index.as_unit("ns").asi8[source_rows] // NANOSECONDS_PER_DAY
    first_day = np.full(group_count, np.iinfo(np.int64).max)
    last_day = np.full(group_count, np.iinfo(np.int64).min)
    np.minimum.at(first_day, group_codes, days)
    np.maximum.at(last_day, group_codes, days)
    calendar_length = last_day - first_day + 1
    group_start = np.concatenate([[0], np.cumsum(calendar_length)[:-1]])
    output_count = int(calendar_length.sum())
    output_group = np.repeat(np.arange(group_count), calendar_length)
    output_days = np.arange(output_count) - group_start[output_group] + first_day[output_group]

    # Output row of every source row. A stable sort by output row keeps
    # source order within each day, so "last" means the last source row.
    output_row = group_start[group_codes] + days - first_day[group_codes]
    by_output_row = np.argsort(output_row, kind="stable")
    sorted_source_rows = source_rows[by_output_row]
    sorted_output_row = output_row[by_output_row]

    # A day with no source rows at all is an empty resample bin. For NumPy
    # integer and bool columns, pandas then switches that vault's result to
    # float64, which changes the concatenated dtype below.
    rows_per_output = np.bincount(output_row, minlength=output_count)
    group_has_empty_bin = np.zeros(group_count, dtype=bool)
    group_has_empty_bin[output_group[rows_per_output == 0]] = True

    output_positions = np.arange(output_count)

    def last_valid_source_row(is_missing: np.ndarray) -> np.ndarray:
        """Source row of each day's last non-missing value, or -1."""
        valid = ~is_missing[sorted_source_rows]
        valid_at = np.flatnonzero(valid)
        rows = sorted_output_row[valid_at]
        # Last entry of each run of equal output rows.
        is_last = np.append(rows[1:] != rows[:-1], True) if len(rows) else np.empty(0, dtype=bool)
        result = np.full(output_count, -1, dtype=np.int64)
        result[rows[is_last]] = sorted_source_rows[valid_at[is_last]]
        return result

    def forward_fill(source_row: np.ndarray) -> np.ndarray:
        """Carry each vault's latest known source row over later empty days."""
        known_at = np.where(source_row >= 0, output_positions, -1)
        carried = np.maximum.accumulate(known_at)
        # Never carry a value from the previous vault's calendar.
        carried[carried < group_start[output_group]] = -1
        return np.where(carried >= 0, source_row[np.maximum(carried, 0)], -1)

    sparse_columns = {column for column in (*FLOW_COUNT_COLUMNS, *FLOW_AMOUNT_COLUMNS, FLOW_VALUE_COLUMN, VAULT_STATE_OBSERVED_COLUMN) if column in frame.columns}
    output_columns: dict[str, object] = {}
    for column in frame.columns:
        series = frame[column]
        dtype = series.dtype
        source_row = last_valid_source_row(series.isna().to_numpy())
        if isinstance(dtype, pd.ArrowDtype) and dtype.kind == "f":
            # An Arrow float column can hold IEEE NaN as a real value, which
            # isna() does not report. resample().last() skips only nulls, so
            # a NaN can be the day's last value, but it comes back as a null
            # that the forward fill then replaces. Reproduce both steps.
            float_values = series.to_numpy(dtype="float64", na_value=np.nan)
            source_row[(source_row >= 0) & np.isnan(float_values[np.maximum(source_row, 0)])] = -1
        if column not in sparse_columns:
            source_row = forward_fill(source_row)
        if isinstance(dtype, pd.api.extensions.ExtensionDtype) or dtype.kind in "fM":
            # Missing-value-capable types: -1 becomes the dtype's own NA.
            output_columns[column] = series.array.take(source_row, allow_fill=True)
        elif dtype.kind in "iu":
            numbers = series.to_numpy()
            if group_has_empty_bin.any():
                # Any vault with an empty day produced float64, and concat
                # widens the int64 results of the other vaults to match.
                taken = numbers[np.maximum(source_row, 0)].astype("float64")
                taken[source_row < 0] = np.nan
                output_columns[column] = taken
            else:
                output_columns[column] = numbers[source_row]
        else:
            # NumPy bool: vaults without empty days keep bool, vaults with
            # them become float64 1.0/0.0/NaN. When both occur, pandas'
            # concat takes its cue from the first vault: a float64 first
            # vault gives float64 for all, a bool first vault gives object
            # with the original bools and floats mixed. Verified on pandas
            # 3.0 with every two-to-four vault ordering.
            flags = series.to_numpy()
            if not group_has_empty_bin.any():
                output_columns[column] = flags[source_row]
            else:
                as_float = flags[np.maximum(source_row, 0)].astype("float64")
                as_float[source_row < 0] = np.nan
                if group_has_empty_bin.all() or group_has_empty_bin[0]:
                    output_columns[column] = as_float
                else:
                    mixed = as_float.astype(object)
                    bool_rows = ~group_has_empty_bin[output_group]
                    mixed[bool_rows] = flags[source_row[bool_rows]].astype(object)
                    output_columns[column] = mixed

    index_unit = np.datetime_data(frame.index.dtype)[0]
    index = pd.DatetimeIndex((output_days * NANOSECONDS_PER_DAY).astype("datetime64[ns]"), name=frame.index.name).as_unit(index_unit)
    result = pd.DataFrame(output_columns, index=index)

    # Same returns as pct_change(fill_method=None).fillna(0) per vault: the
    # first day of each vault has no previous price and gets 0.
    share_price = result["share_price"].to_numpy()
    returns = np.full(output_count, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        returns[1:] = share_price[1:] / share_price[:-1] - 1
    returns[group_start] = np.nan
    returns[np.isnan(returns)] = 0.0
    result[returns_column] = returns

    # The pandas loop overwrote these with the group key; build them the
    # same way, from the key values, so their dtypes match too.
    result["chain"] = pd.Series(np.repeat(np.array(group_keys.get_level_values(0).tolist()), calendar_length), index=index)
    result["address"] = pd.Series(np.repeat(np.array(group_keys.get_level_values(1).tolist(), dtype=object), calendar_length), index=index)
    return result


def _calculate_regular_daily_returns(df_work: pd.DataFrame, returns_column: str, *, sparse_daily_input: bool = False) -> pd.DataFrame:
    """Regularise sparse vault prices and calculate one return per calendar day.

    Share prices and descriptive metadata are forward filled independently for
    each vault. Flow columns are deliberately left sparse so a deposit or
    withdrawal is not repeated on every filled day. ``_vault_state_observed``
    records whether the final source row for the day contained all three vault
    accounting values; state-delta estimates use it to reject missing or filled
    state. Antarctic subscription rows retain actual source timestamps and
    sample counts; period analytics regularise their curve separately.

    Hourly input with the cleaned Parquet's column types goes through
    :func:`_regularise_daily_with_arrays`, which processes all vaults in one
    pass. Its output is identical, dtypes included, to the per-vault pandas
    loop in :func:`_regularise_daily_per_vault`: on the 2026-09-25
    production snapshot of 12,795 stablecoin vaults and 10.1 million rows,
    both produced the same frame, in 11.9 s instead of 76.7 s. Sparse daily
    input and other frames still use the per-vault loop.

    :param df_work:
        Vault price rows indexed by timestamp, with ``chain``, ``address`` and
        numeric ``share_price`` columns. Optional daily flow columns remain
        attached only to their original observation day.
    :param returns_column:
        Name assigned to the calculated percentage-return column.
    :param sparse_daily_input:
        Input has daily closes and optionally its first observation before
        the first day's close.
        Reindex that observation directly onto calendar days instead of
        repeating a daily aggregation.
    :return:
        Daily vault rows with the requested return column; Antarctic rows
        remain at their actual event timestamps.
    """

    assert isinstance(df_work, pd.DataFrame)
    assert isinstance(df_work.index, pd.DatetimeIndex), "DataFrame index must be a DatetimeIndex"
    # Pipeline addresses are normalised lowercase. Split the two event-only
    # products before the array fast path so neither path manufactures samples.
    antarctic_mask = (df_work["chain"] == ANTARCTIC_CHAIN_ID) & df_work["address"].str.lower().isin(ANTARCTIC_BY_ADDRESS)
    observed = df_work.loc[antarctic_mask].copy()
    if not observed.empty:
        observed[returns_column] = observed.groupby(["chain", "address"])["share_price"].pct_change(fill_method=None).fillna(0)
        df_work = df_work.loc[~antarctic_mask]
        if df_work.empty:
            return observed
    if not sparse_daily_input and _can_regularise_daily_with_arrays(df_work):
        regular = _regularise_daily_with_arrays(df_work, returns_column)
    else:
        regular = _regularise_daily_per_vault(df_work, returns_column, sparse_daily_input=sparse_daily_input)
    # Protocol-reviewed source exclusions must survive calendar regularisation
    # and the generic forward fill used for other vaults.
    mask_infinit_source_gaps(regular)
    mask_infinit_gap_returns(regular, returns_column=returns_column)
    return pd.concat([regular, observed]).sort_index(kind="stable") if not observed.empty else regular


def _regularise_daily_per_vault(df_work: pd.DataFrame, returns_column: str, *, sparse_daily_input: bool) -> pd.DataFrame:
    """Per-vault pandas implementation of :func:`_calculate_regular_daily_returns`.

    Used for sparse daily input and for frames that
    :func:`_can_regularise_daily_with_arrays` does not support. It is also
    the reference that the array implementation is tested against.

    :param df_work:
        Vault price rows indexed by timestamp.
    :param returns_column:
        Name assigned to the calculated percentage-return column.
    :param sparse_daily_input:
        Input has daily closes and optionally the initial observation before
        the first day's close. Other repeated days are rejected.
    :return:
        Daily vault rows with the requested return column.
    """
    result_dfs = []
    grouped_vaults = df_work.groupby(["chain", "address"])
    for (chain_val, addr_val), group in tqdm(grouped_vaults, desc="Preparing daily vault returns", total=grouped_vaults.ngroups):
        group = group.sort_index(kind="stable").copy()
        has_complete_state_columns = all(column in group.columns for column in ERC4626_FLOW_STATE_COLUMNS)
        state_fresh = group[list(ERC4626_FLOW_STATE_COLUMNS)].notna().all(axis=1) if has_complete_state_columns else pd.Series(False, index=group.index)
        if VAULT_STATE_OBSERVED_COLUMN not in group.columns:
            group[VAULT_STATE_OBSERVED_COLUMN] = state_fresh
        else:
            group[VAULT_STATE_OBSERVED_COLUMN] = group[VAULT_STATE_OBSERVED_COLUMN].fillna(False).astype(bool) & state_fresh
        if sparse_daily_input:
            observation_days = group.index.normalize()
            if observation_days.has_duplicates:
                duplicates = observation_days[observation_days.duplicated(keep=False)]
                # The daily bundle deliberately retains one extra launch
                # observation. Daily states use the close; return endpoints
                # receive the original rows separately.
                has_initial_observation = len(duplicates) == INITIAL_DAY_PRICE_OBSERVATIONS and duplicates[0] == observation_days[0] and group.index[0] < group.index[1]
                if not has_initial_observation:
                    raise ValueError(f"Duplicate sparse daily observations for {chain_val}-{addr_val} on {duplicates.min().date()} ({len(duplicates)} rows across {duplicates.nunique()} days)")
                group = group.iloc[1:]
                observation_days = observation_days[1:]
            group.index = observation_days
            calendar_days = pd.date_range(observation_days.min(), observation_days.max(), freq="D", name=df_work.index.name)
            resampled = group.reindex(calendar_days)
            # Arrow floating columns can contain IEEE NaN values which
            # ``ffill`` does not treat as null. The resample path turns them
            # into nulls; NumPy floats preserve the same fill behaviour.
            float_columns = [column for column in resampled.columns if pd.api.types.is_float_dtype(resampled[column].dtype)]
            resampled[float_columns] = resampled[float_columns].astype("float64")
        else:
            resampled = group.resample("D").last()
        # ``daily_flow_value`` is currently derived after regularisation, but
        # keep it sparse here so a future direct signed-flow source cannot be
        # repeated across forward-filled gap days.
        sparse_columns = [column for column in (*FLOW_COUNT_COLUMNS, *FLOW_AMOUNT_COLUMNS, FLOW_VALUE_COLUMN, VAULT_STATE_OBSERVED_COLUMN) if column in resampled.columns]
        sparse_values = resampled[sparse_columns].copy()
        resampled = resampled.ffill()
        resampled[sparse_columns] = sparse_values
        resampled[returns_column] = resampled["share_price"].pct_change(fill_method=None).fillna(0)
        resampled["chain"] = chain_val
        resampled["address"] = addr_val
        result_dfs.append(resampled)
    return pd.concat(result_dfs)


def calculate_daily_returns_for_all_vaults(df_work: pd.DataFrame) -> pd.DataFrame:
    """Calculate consecutive calendar-day returns for each vault.

    Sparse price observations are forward filled independently per vault.
    Antarctic retains event timestamps and returns between actual observations.

    :param df_work:
        Vault price rows with a ``timestamp`` column and ``chain``, ``address``
        and ``share_price`` columns.
    :return:
        Daily vault rows with a ``daily_returns`` percentage-return column.
    """

    return _calculate_regular_daily_returns(df_work.set_index("timestamp"), "daily_returns")


def calculate_hourly_returns_for_all_vaults(df_work: pd.DataFrame) -> pd.DataFrame:
    """Calculate consecutive daily returns under a historical API name.

    Despite the function and ``returns_1h`` column names, this compatibility
    helper resamples polled prices to daily frequency. Antarctic retains actual
    event timestamps and observation-to-observation returns; period analytics
    regularise its curve separately.

    :param df_work:
        Vault price rows indexed by timestamp, with ``chain``, ``address`` and
        ``share_price`` columns.
    :return:
        Daily vault rows with the compatibility column ``returns_1h``.
    """

    return _calculate_regular_daily_returns(df_work, "returns_1h")


def calculate_sparse_daily_returns_for_all_vaults(df_work: pd.DataFrame) -> pd.DataFrame:
    """Regularise daily closing observations for lifetime metric states.

    The private crypto price Parquet already contains the final real row for
    each vault and UTC day, plus an optional first observation before the
    first day's close. That initial observation is passed separately to the
    metrics endpoint calculation. Calendar gaps still need forward-filled prices,
    while flow columns and observed-state markers must remain sparse.

    :param df_work:
        Sparse daily vault prices with a timestamp index and at most one row
        per ``chain``, ``address`` and UTC day, except two distinct real
        observations on the first day.
    :return:
        Consecutive daily rows with the compatibility ``returns_1h`` column.
    """
    return _calculate_regular_daily_returns(df_work, "returns_1h", sparse_daily_input=True)


def display_vault_chart_and_tearsheet(
    vault_spec: VaultSpec,
    vault_db: VaultDatabase,
    prices_df: pd.DataFrame,
    render=True,
):
    """Render a chart and tearsheet for a single vault.

    - Use in notebooks

    :param render;
        Disable rendering in tests
    """

    from IPython.display import HTML, display

    vault_report = analyse_vault(
        vault_db=vault_db,
        prices_df=prices_df,
        spec=vault_spec,
        chart_frequency="daily",
        logger=lambda x: None,
    )

    chain_name = get_chain_name(vault_spec.chain_id)
    vault_name = vault_report.vault_metadata["Name"]

    title = HTML(f"<h2>Vault {vault_name} ({chain_name}): {vault_spec.vault_address})</h2><br>")

    if render:
        display(title)

    # Display returns figur
    returns_chart_fig = vault_report.rolling_returns_chart

    if render:
        returns_chart_fig.show()

    # Check raw montly share price numbers for each vault
    hourly_price_df = vault_report.hourly_df
    last_price_at = hourly_price_df.index[-1]
    last_price = hourly_price_df["share_price"].asof(last_price_at)
    last_block = hourly_price_df["block_number"].asof(last_price_at)
    month_ago = last_price_at - pd.DateOffset(months=1)
    month_ago_price = hourly_price_df["share_price"].asof(month_ago)
    month_ago_block = hourly_price_df["block_number"].asof(month_ago)

    # Price may be NA if vault is less than month old
    # assert not pd.isna(month_ago_price), f"Vault {vault_spec.chain_id}-{vault_spec.vault_address}: no price data for month ago {month_ago} found, last price at {last_price_at} is {last_price}"

    data = {
        "Vault": f"{vault_name} ({chain_name})",
        "Last price at": last_price_at,
        "Last price": last_price,
        "Block last price": f"{month_ago_block:,}",
        "Month ago": month_ago,
        "Block month ago": f"{month_ago_block:,}",
        "Month ago price": month_ago_price,
        "Monthly change %": (last_price - month_ago_price) / month_ago_price * 100,
    }

    df = pd.Series(data)
    # display(df)

    # Display FFN stats as grouped sections
    performance_stats = vault_report.performance_stats
    if performance_stats is not None:
        grouped = format_ffn_performance_stats_grouped(performance_stats)
        grouped_html = format_grouped_series_as_multi_column_grid(grouped)
        if render:
            display(HTML(grouped_html))
    else:
        if render:
            print(f"Vault {vault_spec.chain_id}-{vault_spec.vault_address}: performance metrics not available, is quantstats library installed?")


def export_lifetime_row(row: pd.Series) -> dict:
    """Export lifetime metrics row to a fully JSON-serialisable dict.

    - Recursively handles nested dicts, lists, tuples, sets, and dataclasses.
    - Normalises pandas, numpy, datetime, and custom types.
    - Converts finite :class:`~decimal.Decimal` values to JSON number floats.
    - Preserves legacy fee field names.

    The ``share_price_source`` column is retained as a stable
    :py:class:`eth_defi.vault.price_source.PriceSource` string value.
    The ``high_water_mark`` column is a
    :py:class:`eth_defi.vault.fee.HighWaterMark` string, or null when unspecified.

    The ``denomination_token_rate`` dataclass from
    :py:class:`eth_defi.feed.stablecoin_rate.DenominationTokenRate` is converted
    to JSON fields here. This includes ``usd_rate``/``usd_rate_fetched_at`` for
    all stablecoins and ``native_rate``/``native_rate_fetched_at`` only when the
    native source currency is not USD.
    """

    def _serialize(value):
        # Check for NaT first, before any isinstance checks
        # (pd.NaT can match isinstance checks for datetime/Timestamp)
        if value is pd.NaT:
            return None
        # Numpy scalar
        if isinstance(value, (np.floating, np.integer)):
            value = value.item()
        # Decimal values occur in scanned vault metadata, including fee fields.
        # JSON has one numeric representation, so retain the public export's
        # established float convention. JSON cannot represent Decimal NaN or
        # infinity, which follow the existing float sanitisation rule.
        if isinstance(value, Decimal):
            if not value.is_finite():
                return None
            return float(value)
        # Pandas timestamp
        if isinstance(value, pd.Timestamp):
            return value.isoformat()
        # Datetime (naive or aware)
        if isinstance(value, datetime.datetime):
            return value.isoformat()
        # Timedelta types
        if isinstance(value, (pd.Timedelta, datetime.timedelta)):
            return value.total_seconds()
        # Custom enum-like risk object
        if isinstance(value, VaultTechnicalRisk):
            return value.get_risk_level_name()
        # Dataclass -> dict then recurse
        if is_dataclass(value):
            return {k: _serialize(v) for k, v in asdict(value).items()}
        # Mapping types
        if isinstance(value, dict):
            return {str(k): _serialize(v) for k, v in value.items()}
        # Sequence / set types (exclude strings/bytes)
        if isinstance(value, (list, tuple, set)):
            return [_serialize(v) for v in value]
        # Pandas Series/DataFrame: convert to dict or list
        if isinstance(value, pd.Series):
            return _serialize(value.to_dict())
        if isinstance(value, pd.DataFrame):
            return [_serialize(rec) for rec in value.to_dict(orient="records")]
        if isinstance(value, Enum):
            return value.value

        # Na-like scalar (NaN, None, etc.)
        if pd.isna(value):
            return None

        if isinstance(value, float):
            if math.isinf(value) or math.isnan(value):
                # JSON cannot handle inf
                return None

        return value

    out = {k: _serialize(v) for k, v in row.to_dict().items()}

    # Scanner flags are a set; their iteration order must not change JSON
    # bytes or the sticky export record between otherwise identical runs.
    if isinstance(out.get("flags"), list):
        out["flags"].sort()

    # Legacy field mappings
    out["management_fee"] = out.get("mgmt_fee")
    out["performance_fee"] = out.get("perf_fee")

    return out
