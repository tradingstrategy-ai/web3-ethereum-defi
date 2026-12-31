"""Scan ERC-4626 vaults across all supported chains.

Multi-chain vault scanning pipeline with retry logic, native protocol
support (Hypercore, GRVT, Lighter, Hibachi, ApeX, Derive v3), looped scheduling, and
post-processing.  Extracted from the
``scripts/erc-4626/scan-vaults-all-chains.py`` CLI wrapper.

Hypersync rate limiting is controlled by the ``HYPERSYNC_RPM``
environment variable (default: 80 requests per minute, leaving headroom
below the 100 RPM quota observed for basic API keys). All scan phases within a chain share
one SQLite-backed rate limiter so that vault lead discovery and
price scanning coordinate their API quota.

Hypersync stream concurrency defaults to 1 (sequential) in this
pipeline to avoid overwhelming the API when scanning many chains.
Override with ``HYPERSYNC_CONCURRENCY`` for higher throughput.

In :func:`run_scan_tick`, the stablecoin upload is the point at which the
cost worker can use a refreshed chain inventory. The price manifest may
already be visible while that inventory is still being published.

.. code-block:: text

    chain discovery -> catalogue refresh -> stablecoin metadata upload
                                                       |
                                               upload succeeds
                                                       |
                                        measure due vaults on forks
                                                       |
                                    SQLite observations -> next export

:func:`~eth_defi.vault.cost_worker.simulate_published_vault_costs` runs in
the final phase of the tick. Its fork jobs use the published candidates
and can resume from saved attempts across scanner restarts.
"""

import datetime
import hashlib
import json
import logging
import logging.handlers
import os
import pickle
import re
import sqlite3
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from atomicwrites import atomic_write
from eth_typing import HexAddress
from filelock import Timeout as FileLockTimeout
from requests.exceptions import RequestException
from tqdm_loggable.auto import tqdm
from web3.exceptions import BadFunctionCallOutput, ContractLogicError, Web3Exception

from eth_defi.apex.constants import APEX_METRICS_DATABASE
from eth_defi.apex.metrics import ApexMetricsDatabase
from eth_defi.apex.metrics import run_scan as apex_run_scan
from eth_defi.apex.session import create_apex_session_pool
from eth_defi.apex.vault_data_export import merge_into_vault_database as apex_merge_vault_db
from eth_defi.chain import EVM_BLOCK_TIMES, get_chain_id_by_name, get_chain_name
from eth_defi.compat import native_datetime_utc_now
from eth_defi.core3.constants import resolve_core3_database_path
from eth_defi.core3.mappings import CORE3_MAPPINGS
from eth_defi.core3.scanner import scan_projects as core3_scan_projects
from eth_defi.core3.session import create_core3_session
from eth_defi.currency_api.constants import (
    CURRENCY_API_DATABASE,
    DEFAULT_BASE_CURRENCY,
    DEFAULT_QUOTE_CURRENCIES,
    SOURCE_NAME,
)
from eth_defi.currency_api.scanner import run_incremental_scan as currency_run_incremental_scan
from eth_defi.derive.v3_constants import DERIVE_V3_MAINNET_DATABASE
from eth_defi.derive.v3_vault_data_export import merge_into_vault_database as derive_merge_vault_db
from eth_defi.derive.v3_vault_metrics import DeriveV3VaultDatabase, scan_derive_v3_vaults
from eth_defi.derive.v3_vaults import DeriveV3VaultClient
from eth_defi.erc_4626.classification import create_vault_instance, is_hardcoded_vault
from eth_defi.erc_4626.core import MIN_PRICE_SCAN_DEPOSIT_COUNT, ERC4262VaultDetection, ERC4626Feature, passes_price_scan_activity_filter
from eth_defi.erc_4626.lead_discovery_state import (
    DEFAULT_LEAD_DISCOVERY_STATE_TIMEOUT,
    LeadDiscoveryState,
    create_lead_discovery_signature,
    get_lead_discovery_state_path,
    load_lead_discovery_state,
    save_lead_discovery_state,
    validate_lead_discovery_state,
)
from eth_defi.erc_4626.lead_scan_core import resume_pending_vault_metadata, scan_leads
from eth_defi.erc_4626.settlement_scan import (
    fetch_and_store_vault_settlements_for_chain,
)
from eth_defi.erc_4626.vault_protocol.antarctic.constants import ANTARCTIC_BY_ADDRESS
from eth_defi.erc_4626.vault_protocol.antarctic.historical_context import AntarcticHistoricalContextStore, fetch_and_store_antarctic_history, get_antarctic_historical_context_path
from eth_defi.erc_4626.vault_protocol.antarctic.vault import AntarcticVault
from eth_defi.erc_4626.vault_protocol.flying_tulip.constants import FLYING_TULIP_CURVE_CANONICAL_START_BLOCK
from eth_defi.erc_4626.vault_protocol.flying_tulip.historical_context import FlyingTulipHistoricalContextStore, fetch_and_store_flying_tulip_source_history, fetch_flying_tulip_proxy_deployment_block
from eth_defi.erc_4626.vault_protocol.flying_tulip.reward_price import fetch_and_store_flying_tulip_reward_prices
from eth_defi.erc_4626.vault_protocol.flying_tulip.vault import get_flying_tulip_historical_context_path
from eth_defi.erc_4626.vault_protocol.infinit.historical_context import InfinitHistoryCoverageError, fetch_and_store_infinit_history, fetch_infinit_timestamp_tail, get_infinit_historical_context_path, validate_infinit_price_coverage
from eth_defi.erc_4626.vault_protocol.infinit.vault import InfinitVault
from eth_defi.erc_4626.vault_protocol.rysk.historical_context import fetch_and_store_rysk_premium_history, get_rysk_historical_context_path
from eth_defi.erc_4626.vault_protocol.shift_defi.historical import fetch_shift_defi_settlements, read_shift_defi_history_start
from eth_defi.erc_4626.vault_protocol.shift_defi.vault import ShiftDeFiVault
from eth_defi.event_reader.multicall_batcher import HYPEREVM_CHAIN_ID, get_multicall_batch_size_from_env
from eth_defi.event_reader.webshare import refresh_stale_proxy_state
from eth_defi.feed.database import resolve_feed_database_path
from eth_defi.gmx.contracts import GMX_VENDORED_ABI_RELEASE, PINNED_CONTRACTS
from eth_defi.gmx.historical_context import fetch_and_store_gmx_historical_share_prices, get_gmx_historical_context_path
from eth_defi.gmx.vault_catalog import GMX_CHAIN_NAMES_BY_ID
from eth_defi.gmx.vault_sync import GMXVaultCatalogueSyncResult, fetch_and_sync_gmx_vault_catalogue
from eth_defi.grvt.daily_metrics import run_daily_scan as grvt_run_daily_scan
from eth_defi.grvt.vault_data_export import merge_into_vault_database as grvt_merge_vault_db
from eth_defi.hibachi.constants import HIBACHI_DAILY_METRICS_DATABASE
from eth_defi.hibachi.daily_metrics import run_daily_scan as hibachi_run_daily_scan
from eth_defi.hibachi.vault_data_export import merge_into_vault_database as hibachi_merge_vault_db
from eth_defi.hyperliquid.constants import HYPEREVM_MULTICALL_GREYLIST
from eth_defi.hyperliquid.daily_metrics import run_daily_scan as hyperliquid_run_daily_scan
from eth_defi.hyperliquid.session import create_hyperliquid_session
from eth_defi.hypersync.hypersync_timestamp import HypersyncFlaky, get_hypersync_block_height_with_retries
from eth_defi.hypersync.utils import configure_hypersync_from_env
from eth_defi.lighter.constants import LIGHTER_DAILY_METRICS_DATABASE, LIGHTER_DEPLOYMENTS, LIGHTER_ETHEREUM, LighterAPIConfig
from eth_defi.lighter.daily_metrics import run_daily_scan as lighter_run_daily_scan
from eth_defi.lighter.session import create_lighter_session
from eth_defi.lighter.vault_data_export import merge_into_vault_database as lighter_merge_vault_db
from eth_defi.middleware import ProbablyNodeHasNoBlock
from eth_defi.neutral_trade.constants import NEUTRAL_TRADE_DATABASE
from eth_defi.neutral_trade.metrics import NeutralTradeDatabase
from eth_defi.neutral_trade.metrics import run_scan as run_neutral_trade_scan
from eth_defi.neutral_trade.vault_data_export import merge_into_vault_database as neutral_trade_merge_metadata
from eth_defi.provider.broken_provider import get_almost_latest_block_number, verify_rpc_provider_capabilities
from eth_defi.provider.env import read_json_rpc_url
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.provider.multi_provider import MultiProviderWeb3Factory, create_multi_provider_web3
from eth_defi.provider.rpcdb import RPCRequestStats, RPCUsageDatabase, format_rpc_usage_report, resolve_rpc_tracking_database_path
from eth_defi.rate_limit import clear_sqlite_rate_limit_databases
from eth_defi.token import TokenDiskCache
from eth_defi.tokenised_fund.scan import (
    TOKENISED_FUND_PRICE_DEFAULT_CYCLE,
    TOKENISED_FUND_PRICE_SCANNERS,
    TOKENISED_FUND_SCAN_EXCEPTIONS,
    TokenisedFundPriceScanContext,
    TokenisedFundPriceScanSpec,
    load_tokenised_fund_last_timestamps,
    load_tokenised_fund_target_specs,
    run_tokenised_fund_price_scan,
    select_tokenised_fund_price_scanners,
)
from eth_defi.types import Percent
from eth_defi.utils import setup_console_logging, wait_other_writers
from eth_defi.vault.base import VaultBase, VaultSpec, is_meaningful_usd_tvl
from eth_defi.vault.cost_worker import record_refresh, simulate_published_vault_costs, summarise_cost_coverage
from eth_defi.vault.crypto_vaults import CRYPTO_VAULTS_BUNDLE_NAME, resolve_crypto_vault_paths
from eth_defi.vault.exception import UnsupportedVaultVersion
from eth_defi.vault.historical import fetch_monad_historical_state_start_block, scan_historical_prices_to_parquet
from eth_defi.vault.monad_native import monad_native_price_holds
from eth_defi.vault.post_processing import run_post_processing, validate_top_vaults_config
from eth_defi.vault.publication_state import read_publication_state, write_publication_state
from eth_defi.vault.risk import BROKEN_VAULT_CONTRACTS
from eth_defi.vault.rpc_batch import fetch_batched_tvl_probes
from eth_defi.vault.rpc_batch import fetch_current_vault_tvl_usd as fetch_current_vault_tvl_usd
from eth_defi.vault.rpc_scan_state import calculate_remaining_state_budget, classify_rpc_scan_failure, fetch_reader_publication_progress, is_contract_read_failure, is_pending_metadata_current, is_probe_due, load_rpc_scan_state, record_chain_backoff, record_probe_result, save_rpc_scan_state
from eth_defi.vault.scan_timing import ScanTimings
from eth_defi.vault.scanner_lock import ScannerDaemonRunning, acquire_scanner_lifecycle_guard
from eth_defi.vault.settlement_data import (
    VAULT_SETTLEMENT_DATABASE_FILENAME,
    checkpoint_vault_settlement_database_if_exists,
    get_default_vault_settlement_database_path,
)
from eth_defi.vault.vaultdb import DEFAULT_READER_STATE_DATABASE, DEFAULT_UNCLEANED_PRICE_DATABASE, DEFAULT_VAULT_DATABASE, VaultDatabase, get_pipeline_data_dir
from eth_defi.vault.withdrawal_capacity_refresh import refresh_withdrawal_capacity, select_due_capacity_vaults
from eth_defi.version_info import VersionInfo
from eth_defi.yield_basis.historical_context import fetch_and_store_yield_basis_historical_context, get_yield_basis_historical_context_path
from eth_defi.yield_basis.vault_catalog import YieldBasisScanPreparation, fetch_yield_basis_scan_preparation
from eth_defi.yield_basis.vault_sync import YieldBasisCatalogueSyncResult, fetch_and_sync_yield_basis_vault_catalogue

#: How many days of backups to keep
BACKUP_RETENTION_DAYS = int(os.environ.get("BACKUP_RETENTION_DAYS", "7"))

CORE3_PROTOCOL_NAME = "Core3"
CURRENCY_RATES_PROTOCOL_NAME = "CurrencyRates"
CURRENCY_RATES_DEFAULT_CYCLE = datetime.timedelta(hours=24)

#: Bound the first scheduled GMX observation fetch. Older history is introduced by
#: the explicit backfill script rather than delaying an ordinary chain cycle.
GMX_INITIAL_CONTEXT_LOOKBACK_BLOCKS = 100_000

#: Bound the first scheduled YieldBasis observation fetch. The dedicated
#: backfill script supplies older history without delaying normal chain scans.
YIELD_BASIS_INITIAL_CONTEXT_LOOKBACK_BLOCKS = 100_000

logger = logging.getLogger(__name__)


def resolve_core3_scan_scope(scan_scope: str) -> set[str] | None:
    """Resolve a Core3 project scan scope to an optional slug filter.

    The production export only consumes projects referenced by
    :data:`eth_defi.core3.mappings.CORE3_MAPPINGS`. ``mapped`` therefore
    avoids detail and history calls for the rest of the Core3 catalogue,
    while ``all`` remains available for deliberate catalogue refreshes.

    :param scan_scope:
        Either ``"mapped"`` or ``"all"``. Whitespace and case are ignored.
    :return:
        Mapped Core3 slugs for ``"mapped"``, or ``None`` for ``"all"``.
    :raises ValueError:
        If the scope is not supported.
    """
    scope = scan_scope.strip().lower()
    if scope == "all":
        return None
    if scope != "mapped":
        raise ValueError(f"Unsupported CORE3_SCAN_SCOPE {scan_scope!r}; expected 'all' or 'mapped'")
    return {slug for slug in CORE3_MAPPINGS.values() if slug is not None}


def parse_duration(s: str) -> datetime.timedelta:
    """Parse a human-friendly duration string into a timedelta.

    Supported formats: ``0h``, ``4h``, ``24h``, ``1d``, ``7d``.
    A value of ``0h`` or ``0d`` produces a zero timedelta (always due).

    :param s:
        Duration string, e.g. ``"4h"`` or ``"1d"``.
    :return:
        Corresponding timedelta.
    :raises ValueError:
        If the string cannot be parsed.
    """
    m = re.fullmatch(r"(\d+)\s*(h|d)", s.strip())
    if not m:
        raise ValueError(f"Cannot parse duration: {s!r}  (expected e.g. '4h' or '1d')")
    value = int(m.group(1))
    unit = m.group(2)
    if unit == "h":
        return datetime.timedelta(hours=value)
    return datetime.timedelta(days=value)


def parse_scan_cycles(cycles_str: str) -> dict[str, datetime.timedelta]:
    """Parse the ``SCAN_CYCLES`` environment variable.

    :param cycles_str:
        Comma-separated ``name=interval`` pairs, e.g.
        ``"Hypercore=4h,GRVT=4h,Lighter=4h"``.
    :return:
        Mapping of item name to cycle interval.
    """
    result = {}
    if not cycles_str or not cycles_str.strip():
        return result
    for pair in cycles_str.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if "=" not in pair:
            raise ValueError(f"Invalid SCAN_CYCLES entry (expected name=interval): {pair!r}")
        name, interval_str = pair.split("=", 1)
        result[name.strip()] = parse_duration(interval_str.strip())
    return result


def ensure_default_scan_cycles(cycle_overrides: dict[str, datetime.timedelta]) -> dict[str, datetime.timedelta]:
    """Apply built-in per-item scan cycle defaults.

    Currency rates are a daily reference data feed. Keep them on a 24h
    cycle even if the operator sets a shorter ``DEFAULT_CYCLE`` for vault
    sources, unless ``SCAN_CYCLES`` explicitly overrides
    ``CurrencyRates``.

    :param cycle_overrides:
        Parsed operator cycle overrides.
    :return:
        Copy of the overrides with built-in defaults applied.
    """
    result = dict(cycle_overrides)
    legacy_lighter_cycle = result.pop("Lighter", None)
    if legacy_lighter_cycle is not None:
        for deployment in LIGHTER_DEPLOYMENTS:
            result.setdefault(deployment.name, legacy_lighter_cycle)
    result.setdefault("Neutral Trade", datetime.timedelta(hours=4))
    result.setdefault(CURRENCY_RATES_PROTOCOL_NAME, CURRENCY_RATES_DEFAULT_CYCLE)
    for scanner in TOKENISED_FUND_PRICE_SCANNERS:
        result.setdefault(scanner.dashboard_name, TOKENISED_FUND_PRICE_DEFAULT_CYCLE)
    return result


def format_duration(td: datetime.timedelta) -> str:
    """Format a timedelta as a human-friendly duration string.

    Inverse of :py:func:`parse_duration`.

    :param td:
        Timedelta to format.
    :return:
        E.g. ``"4h"``, ``"24h"``, ``"1d"``, ``"7d"``.
    """
    total_hours = td.total_seconds() / 3600
    if total_hours >= 24 and total_hours % 24 == 0:
        return f"{int(total_hours // 24)}d"
    return f"{int(total_hours)}h"


def should_scan_core3(skip_core3: bool, core3_api_key: str | None) -> bool:
    """Determine whether Core3 enrichment scanning should run.

    Core3 is default-on enrichment data for the top-vaults JSON export,
    so it uses ``SKIP_CORE3`` instead of the opt-in ``SCAN_*`` flags used
    by optional native vault sources. Missing credentials degrade to a
    warning and disable Core3 for the current run, letting operators who
    have not configured Core3 keep the rest of the pipeline running.

    :param skip_core3:
        Whether the operator explicitly disabled Core3 for this run.
    :param core3_api_key:
        Core3 API key from ``CORE3_API_KEY``.
    :return:
        ``True`` if Core3 should be added to the scheduled item list.
    """
    if skip_core3:
        logger.info("SKIP_CORE3=true - Core3 enrichment scan disabled")
        return False
    if not core3_api_key:
        logger.warning("CORE3_API_KEY is not set - Core3 enrichment scan disabled for this run")
        return False
    return True


def should_scan_currency_rates(skip_currency_rates: bool) -> bool:
    """Determine whether currency rate scanning should run.

    Currency rates use a public, no-auth data source, so they are
    default-on in the all-chain vault pipeline. Operators can disable
    the fetcher with ``SKIP_CURRENCY_RATES=true``.

    :param skip_currency_rates:
        Whether the operator explicitly disabled currency rate scans.
    :return:
        ``True`` if currency rates should be added to the scheduled item list.
    """
    if skip_currency_rates:
        logger.info("SKIP_CURRENCY_RATES=true - currency rate scan disabled")
        return False
    return True


def build_active_protocols(
    scan_hypercore: bool,
    scan_grvt: bool,
    scan_lighter: bool,
    scan_hibachi: bool,
    scan_apex: bool,
    scan_core3: bool,
    scan_currency_rates: bool,
    tokenised_fund_scanners: tuple[TokenisedFundPriceScanSpec, ...] = (),
    scan_derive_v3: bool = False,
    scan_neutral_trade: bool = False,
) -> list[str]:
    """Build scheduled non-EVM scan item names.

    The existing cycle scheduler calls these items protocols. Core3 reuses
    that path as a cross-chain enrichment scan, not a vault source, and
    therefore has no price merge step.

    :param scan_hypercore:
        Include Hypercore native vaults.
    :param scan_grvt:
        Include GRVT native vaults.
    :param scan_lighter:
        Include Lighter native pools.
    :param scan_hibachi:
        Include Hibachi native vaults.
    :param scan_apex:
        Include ApeX native vaults.
    :param scan_neutral_trade: Include Neutral Trade native REST collection/merge.
    :param scan_derive_v3:
        Include Derive v3 mainnet native vaults.
    :param scan_core3:
        Include Core3 enrichment data.
    :param scan_currency_rates:
        Include daily currency exchange rates.
    :param tokenised_fund_scanners:
        Include ready recurring tokenised-fund price feeds.
    :return:
        Scheduled non-EVM scan item names.
    """
    all_protocols: list[str] = []
    if scan_hypercore:
        all_protocols.append("Hypercore")
    if scan_grvt:
        all_protocols.append("GRVT")
    if scan_lighter:
        all_protocols.extend(deployment.name for deployment in LIGHTER_DEPLOYMENTS)
    if scan_hibachi:
        all_protocols.append("Hibachi")
    if scan_apex:
        all_protocols.append("ApeX")
    if scan_neutral_trade:
        all_protocols.append("Neutral Trade")
    if scan_derive_v3:
        all_protocols.append("Derive V3")
    if scan_core3:
        all_protocols.append(CORE3_PROTOCOL_NAME)
    if scan_currency_rates:
        all_protocols.append(CURRENCY_RATES_PROTOCOL_NAME)
    all_protocols.extend(scanner.dashboard_name for scanner in tokenised_fund_scanners)
    return all_protocols


def load_cycle_state(path: Path) -> dict[str, str]:
    """Load the cycle state JSON from disc.

    :param path:
        Path to the JSON file.
    :return:
        Mapping of item name to ISO-formatted last-completed timestamp.
        Supports both the legacy bare mapping and the provenance-stamped
        envelope written by :py:func:`save_cycle_state`. Empty dict if the
        file does not exist.
    """
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text())
        if "items" in state:
            items = state["items"]
            if not isinstance(items, dict):
                message = "Cycle state items must be a JSON object"
                raise ValueError(message)
            return items
        return state
    except (json.JSONDecodeError, OSError, ValueError) as e:
        logger.warning("Could not read cycle state from %s: %s", path, e)
        return {}


def save_cycle_state(state: dict[str, str], path: Path) -> None:
    """Atomically write the cycle state JSON.

    Uses :py:func:`atomicwrites.atomic_write` for flush, fsync,
    atomic rename, and directory sync.

    :param state:
        Mapping of item name to ISO-formatted last-completed timestamp. The
        serialised document wraps this mapping with generation timestamp and
        Docker image commit provenance.
    :param path:
        Destination JSON file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "generated_at": native_datetime_utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "metadata": {
            "version": VersionInfo.read_docker_version().as_dict(),
        },
        "items": state,
    }
    with atomic_write(str(path), mode="w", overwrite=True) as f:
        json.dump(document, f, indent=2, sort_keys=True)


def get_due_items(
    chain_configs: list,
    native_protocols: list[str],
    cycle_overrides: dict[str, datetime.timedelta],
    default_cycle: datetime.timedelta,
    state: dict[str, str],
    tolerance: datetime.timedelta = datetime.timedelta(0),
) -> tuple[list, list[str]]:
    """Determine which chains and protocols are due for scanning.

    An item is due when either:
    - It has never been scanned (not in *state*)
    - ``now - last_completed >= cycle_interval - tolerance``

    The *tolerance* argument prevents scheduler drift on fixed-interval
    loops: because state save time lags tick start time by the scan
    duration, a rigid ``>= cycle`` check always falls a few seconds short
    of the 4h mark and slips by one whole tick (e.g. a "4h" cycle turns
    into 5h when ``LOOP_INTERVAL_SECONDS=3600``). Passing ``tolerance =
    loop_interval / 2`` fires the scan at whichever tick is closest to
    the target time, eliminating drift.

    On a fresh state file every item is due on the first tick.
    EVM chains without a configured RPC URL will be skipped at scan time.

    :param chain_configs:
        List of :py:class:`ChainConfig` objects.
    :param native_protocols:
        List of native protocol names (e.g. ``["Hypercore", "GRVT", "Lighter"]``).
    :param cycle_overrides:
        Per-item cycle intervals from ``SCAN_CYCLES``.
    :param default_cycle:
        Default cycle for items not in *cycle_overrides*.
    :param state:
        Last-completed timestamps from :py:func:`load_cycle_state`.
    :param tolerance:
        Allowed slack when checking if the cycle has elapsed. Defaults
        to zero (strict comparison). The loop sets this to half the
        tick interval so scans fire at the nearest tick rather than
        drifting by one tick each cycle.
    :return:
        Tuple of ``(due_chains, due_protocols)``.
    """
    now = native_datetime_utc_now()
    due_chains = []
    due_protocols = []
    threshold = lambda cycle: cycle - tolerance  # noqa: E731

    for chain in chain_configs:
        cycle = cycle_overrides.get(chain.name, default_cycle)
        last_str = state.get(chain.name)
        if last_str is None or (now - datetime.datetime.fromisoformat(last_str)) >= threshold(cycle):
            due_chains.append(chain)

    for proto in native_protocols:
        cycle = cycle_overrides.get(proto, default_cycle)
        last_str = state.get(proto)
        if last_str is None or (now - datetime.datetime.fromisoformat(last_str)) >= threshold(cycle):
            due_protocols.append(proto)

    return due_chains, due_protocols


@dataclass(slots=True)
class ChainConfig:
    """Configuration for scanning a single EVM chain."""

    #: Chain name (e.g., "Ethereum")
    name: str

    #: Environment variable name for RPC URL (e.g., "JSON_RPC_ETHEREUM")
    env_var: str

    #: Whether to discover vaults and refresh their metadata
    scan_vaults: bool = True

    #: Whether the global price-scan switch applies to this chain
    scan_prices: bool = True

    #: Caller-selected request isolation policy, populated by main per chain.
    #: Empty by default so generic scan configurations do not enable exceptions.
    greylist: frozenset[HexAddress] = frozenset()


@dataclass(slots=True)
class ChainResult:
    """Result of scanning a single chain"""

    #: Chain name
    name: str

    #: Status: "pending", "running", "success", "failed", "skipped"
    status: str

    #: Whether vault scan succeeded
    vault_scan_ok: bool | None = None

    #: Whether price scan succeeded
    price_scan_ok: bool | None = None

    #: First block scanned
    start_block: int | None = None

    #: Last block scanned
    end_block: int | None = None

    #: EVM chain id
    chain_id: int | None = None

    #: Verified JSON-RPC configuration string used by this scan
    rpc_url: str | None = None

    #: Total vault count
    vault_count: int | None = None

    #: Number of new vaults discovered
    new_vaults: int | None = None

    #: Number of price rows written
    price_rows: int | None = None

    #: Canonical vault keys touched by the historical EVM price writer.
    changed_price_vaults: frozenset[str] = frozenset()

    #: Latest non-null data sample timestamp for protocol dashboard rows
    latest_data_timestamp: str | None = None

    #: Error message if failed
    error: str | None = None

    #: Visible partial-source warning that does not trigger whole-chain backoff.
    warning: str | None = None

    #: Full traceback string if failed
    traceback_str: str | None = None

    #: Only transient transport/provider failures get immediate whole-chain retries.
    error_category: str | None = None

    #: Scan duration in seconds
    duration: float | None = None

    #: Retry attempt number (0 for first attempt)
    retry_attempt: int = 0

    #: Cycle interval for this item (e.g. "4h", "24h")
    cycle_interval: str | None = None

    #: Hours remaining until this item is next due (for "not due" items)
    next_due_in_hours: float | None = None

    #: Whether the lead-discovery cache skipped an incremental discovery and metadata refresh.
    lead_discovery_cache_hit: bool | None = None


def build_chain_configs() -> list[ChainConfig]:
    """Build the EVM chain configurations used by the vault pipeline.

    The all-chain entrypoint uses this list before RPC verification and
    scheduling discovery, prices and settlements. Unsupported chains are
    omitted entirely so existing RPC environment variables cannot enable them.

    :return:
        Chain discovery and price-scan configuration in execution order.
    """
    return [
        ChainConfig("Megaeth", "JSON_RPC_MEGAETH"),
        ChainConfig("Sonic", "JSON_RPC_SONIC"),
        ChainConfig("Monad", "JSON_RPC_MONAD"),
        ChainConfig("Hyperliquid", "JSON_RPC_HYPERLIQUID"),
        ChainConfig("Base", "JSON_RPC_BASE"),
        ChainConfig("Arbitrum", "JSON_RPC_ARBITRUM"),
        ChainConfig("Tempo", "JSON_RPC_TEMPO"),
        ChainConfig("Arc", "JSON_RPC_ARC"),
        ChainConfig("Worldchain", "JSON_RPC_WORLDCHAIN"),
        ChainConfig("Plume", "JSON_RPC_PLUME"),
        ChainConfig("Robinhood", "JSON_RPC_ROBINHOOD"),
        ChainConfig("Ethereum", "JSON_RPC_ETHEREUM"),
        ChainConfig("Linea", "JSON_RPC_LINEA"),
        ChainConfig("Gnosis", "JSON_RPC_GNOSIS"),
        ChainConfig("Zora", "JSON_RPC_ZORA"),
        ChainConfig("Polygon", "JSON_RPC_POLYGON"),
        ChainConfig("Avalanche", "JSON_RPC_AVALANCHE"),
        ChainConfig("Berachain", "JSON_RPC_BERACHAIN"),
        ChainConfig("Unichain", "JSON_RPC_UNICHAIN", scan_vaults=False),
        # Hemi is no longer supported: omit every scan phase, including RPC
        # verification and settlements, rather than disabling discovery alone.
        # ChainConfig("Hemi", "JSON_RPC_HEMI"),
        ChainConfig("Plasma", "JSON_RPC_PLASMA"),
        ChainConfig("Binance", "JSON_RPC_BINANCE"),
        ChainConfig("Mantle", "JSON_RPC_MANTLE"),
        # Mode is no longer supported; keep it outside the scheduler even when
        # an operator retains JSON_RPC_MODE or includes Mode in CHAIN_ORDER.
        # ChainConfig("Mode", "JSON_RPC_MODE"),
        # No configured Hypersync endpoint: retain prices for known vaults.
        ChainConfig("Katana", "JSON_RPC_KATANA", scan_vaults=False),
        ChainConfig("Ink", "JSON_RPC_INK"),
        # Blast is no longer supported: removing its scheduler entry prevents
        # discovery, prices, settlements and provider checks from issuing reads.
        # ChainConfig("Blast", "JSON_RPC_BLAST"),
        ChainConfig("Soneium", "JSON_RPC_SONEIUM"),
        ChainConfig("Optimism", "JSON_RPC_OPTIMISM"),
    ]


def scan_vaults_for_chain(
    rpc_url: str,
    max_workers: int,
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
    hypersync_concurrency: int | None = None,
    rpc_request_stats: RPCRequestStats | None = None,
    *,
    lead_discovery_state_timeout: datetime.timedelta = DEFAULT_LEAD_DISCOVERY_STATE_TIMEOUT,
    force_lead_discovery: bool = False,
    greylist: frozenset[HexAddress] = frozenset(),
) -> tuple[bool, dict]:
    """Scan vaults for a single chain by calling scan_leads() directly.

    :param greylist:
        Caller-selected targets isolated during strict feature classification.
        Empty by default; adapter metadata reads retain their existing paths.
    :param rpc_url: RPC URL for the chain
    :param max_workers: Number of parallel workers
    :param vault_db_path: Path to the vault database pickle
    :param hypersync_concurrency: Hypersync stream concurrency limit
    :param lead_discovery_state_timeout: Maximum cache age before an incremental lead and metadata refresh.
    :param force_lead_discovery: Bypass a valid cache for this invocation.
    :return: Tuple of (success, metrics_dict)
    """
    stats = rpc_request_stats or RPCRequestStats()
    if lead_discovery_state_timeout <= datetime.timedelta(0):
        raise ValueError(f"lead_discovery_state_timeout must be positive, got {lead_discovery_state_timeout}")
    stats.operation = "discovery_preparation"
    chain_id = None
    items_scanned = 0
    try:
        web3 = create_multi_provider_web3(rpc_url, rpc_request_stats=stats)
        chain_id = web3.eth.chain_id

        def fetch_and_sync_current_gmx_catalogue(block_number: int) -> GMXVaultCatalogueSyncResult | None:
            """Refresh GMX products independently of generic lead discovery."""

            # The live Reader must match the vendored ABI. Historical event readers cover more chains.
            chain_name = GMX_CHAIN_NAMES_BY_ID.get(chain_id)
            if chain_name not in PINNED_CONTRACTS[GMX_VENDORED_ABI_RELEASE]:
                return None
            current_db = VaultDatabase.read(vault_db_path)
            gmx_token_cache = TokenDiskCache()
            sync_result = fetch_and_sync_gmx_vault_catalogue(
                web3=web3,
                vault_db=current_db,
                token_cache=gmx_token_cache,
                block_number=block_number,
                max_workers=max_workers,
            )
            gmx_token_cache.commit()
            current_db.write(vault_db_path)
            return sync_result

        def fetch_and_sync_current_yield_basis_catalogue(preparation: YieldBasisScanPreparation) -> YieldBasisCatalogueSyncResult | None:
            """Merge one validated YieldBasis pre-scan into current metadata.

            YieldBasis LTs do not emit the generic ERC-4626 lead events used by
            ``scan_leads``. Reusing the preparation lets the pre- and
            post-discovery merges share one fixed set of Factory reads.

            :param preparation:
                Validated products from the current Ethereum chain cycle.
            :return:
                Reconciliation counts, or ``None`` after an isolated metadata
                read failure.
            """

            assert chain_id == 1 and preparation.factory_valid
            current_db = VaultDatabase.read(vault_db_path) if vault_db_path.exists() else VaultDatabase()
            yb_token_cache = TokenDiskCache()
            try:
                sync_result = fetch_and_sync_yield_basis_vault_catalogue(
                    web3=web3,
                    vault_db=current_db,
                    token_cache=yb_token_cache,
                    preparation=preparation,
                )
                yb_token_cache.commit()
                current_db.write(vault_db_path)
                return sync_result
            except (BadFunctionCallOutput, ContractLogicError, Web3Exception, RuntimeError, ValueError, TypeError, ArithmeticError) as error:
                logger.warning("YieldBasis metadata reconciliation deferred to the next chain cycle: %s", error)
                return None
            finally:
                yb_token_cache.close()

        enabled_chains = [(config.name, config.env_var) for config in build_chain_configs() if config.scan_vaults]
        matching_chains = [entry for entry in enabled_chains if get_chain_id_by_name(entry[0]) == chain_id]
        if matching_chains:
            enabled_chains = matching_chains
        signature, signature_configuration = create_lead_discovery_signature(enabled_chains, chain_id=chain_id)
        state_path = get_lead_discovery_state_path(vault_db_path.parent, chain_id)

        # Factory-backed YieldBasis products need a narrow validation pass
        # before the generic lead-cache decision: LT contracts do not provide
        # the ERC-4626 event surface used by ordinary lead discovery.
        yield_basis_preparation = None
        yield_basis_sync = None
        if chain_id == 1:
            try:
                safe_head = get_almost_latest_block_number(web3)
                preparation = fetch_yield_basis_scan_preparation(web3, safe_head)
            except (BadFunctionCallOutput, ContractLogicError, Web3Exception, RuntimeError, ValueError, TypeError, ArithmeticError) as error:
                logger.warning("YieldBasis pre-scan deferred to the next chain cycle: %s", error)
            else:
                if not preparation.factory_valid:
                    logger.warning("YieldBasis pre-scan rejected Ethereum Factory; keeping existing metadata: %s", "; ".join(preparation.review_required))
                elif not preparation.products:
                    logger.warning("YieldBasis pre-scan found no reviewed products; keeping existing metadata: %s", "; ".join(preparation.review_required))
                else:
                    yield_basis_preparation = preparation
                    if preparation.review_required:
                        logger.warning("YieldBasis pre-scan withheld some markets for review: %s", "; ".join(preparation.review_required))

        existing_db = VaultDatabase.read(vault_db_path) if vault_db_path.exists() else None
        existing_lead_addresses = set(existing_db.get_existing_leads_by_chain(chain_id)) if existing_db is not None else set()
        state: LeadDiscoveryState | None = None
        cache_miss_reason = None
        cache_now = native_datetime_utc_now()
        if force_lead_discovery:
            cache_miss_reason = "FORCE_LEAD_DISCOVERY=true"
        else:
            state, cache_miss_reason = load_lead_discovery_state(state_path)
            if state is not None:
                has_metadata_cursor = existing_db is not None and chain_id in existing_db.last_scanned_block
                cache_miss_reason = validate_lead_discovery_state(
                    state,
                    chain_id=chain_id,
                    signature=signature,
                    now=cache_now,
                    timeout=lead_discovery_state_timeout,
                    has_metadata_cursor=has_metadata_cursor,
                    signature_configuration=signature_configuration,
                )
                if cache_miss_reason is None and existing_db.last_scanned_block[chain_id] != state.completed_block:
                    cache_miss_reason = "metadata cursor differs from discovery receipt (restored or interrupted state)"

        if cache_miss_reason is None:
            pending_path = vault_db_path.parent / f"rpc-pending-metadata-{chain_id}.json"
            pending = load_rpc_scan_state(pending_path)
            # Re-enter incremental discovery before retrying a candidate whose
            # queued features were produced by a different scanner version.
            if any(not is_pending_metadata_current(entry, signature_configuration["vault_classifier_signature"], signature_configuration["vault_metadata_refresh_version"]) for entry in pending.values()):
                cache_miss_reason = "pending metadata needs current classification provenance"

        if cache_miss_reason is None:
            assert existing_db is not None
            assert state is not None
            last_block = existing_db.last_scanned_block[chain_id]
            pending_candidates = resume_pending_vault_metadata(web3, rpc_url, vault_db_path, max_workers, stats, batch_size=get_multicall_batch_size_from_env())
            gmx_sync = fetch_and_sync_current_gmx_catalogue(getattr(web3.eth, "block_number", last_block))
            if yield_basis_preparation is not None:
                yield_basis_sync = fetch_and_sync_current_yield_basis_catalogue(yield_basis_preparation)
            existing_db = VaultDatabase.read(vault_db_path)
            chain_rows = [row for row in existing_db.rows.values() if row["_detection_data"].chain == chain_id]
            logger.debug(
                "Lead discovery cache hit for chain %d: state=%s, age=%s, last refresh block=%d, timeout=%s, signature=%s",
                chain_id,
                state_path,
                cache_now - state.completed_at,
                last_block,
                lead_discovery_state_timeout,
                signature,
            )
            return True, {
                "chain_id": chain_id,
                "start_block": last_block,
                "end_block": last_block,
                "vault_count": len(chain_rows),
                "new_vaults": (gmx_sync.inserted if gmx_sync else 0) + (yield_basis_sync.inserted if yield_basis_sync else 0),
                "gmx_products": gmx_sync.products if gmx_sync else 0,
                "yield_basis_products": yield_basis_sync.products if yield_basis_sync else 0,
                "yield_basis_review_required": len(yield_basis_sync.review_required) if yield_basis_sync else 0,
                "items_scanned": 0,
                "lead_discovery_cache_hit": True,
                "pending_candidates": pending_candidates,
            }

        logger.info(
            "Lead discovery cache miss for chain %d: %s; refreshing persisted vault classifications and metadata from the discovery cursor with signature %s",
            chain_id,
            cache_miss_reason,
            signature,
        )
        report = scan_leads(
            batch_size=get_multicall_batch_size_from_env(),
            json_rpc_urls=rpc_url,
            vault_db_file=vault_db_path,
            max_workers=max_workers,
            backend="auto",
            hypersync_api_key=os.environ.get("HYPERSYNC_API_KEY"),
            printer=lambda msg: None,  # Suppress output to keep logs clean
            hypersync_concurrency=hypersync_concurrency,
            max_display_entries=100,
            rpc_request_stats=stats,
            web3=web3,
            force_metadata_refresh=force_lead_discovery,
            force_classification_refresh=force_lead_discovery,
            greylist=greylist,
        )
        items_scanned = report.items_scanned
        pending_candidates = len(load_rpc_scan_state(vault_db_path.parent / f"rpc-pending-metadata-{chain_id}.json"))

        gmx_sync = fetch_and_sync_current_gmx_catalogue(report.end_block)
        # Reconcile after generic discovery so a broken ERC-4626 candidate
        # cannot replace a reviewed Factory product in the same cycle.
        if yield_basis_preparation is not None:
            yield_basis_sync = fetch_and_sync_current_yield_basis_catalogue(yield_basis_preparation)
        refreshed_db = VaultDatabase.read(vault_db_path)
        refreshed_chain_rows = [row for row in refreshed_db.rows.values() if row["_detection_data"].chain == chain_id]

        save_lead_discovery_state(
            LeadDiscoveryState(
                chain_id=chain_id,
                signature=signature,
                signature_configuration=signature_configuration,
                completed_at=native_datetime_utc_now(),
                completed_block=report.end_block,
                next_metadata_refresh_at=report.next_metadata_refresh_at,
            ),
            state_path,
        )

        return True, {
            "chain_id": chain_id,
            "start_block": report.start_block,
            "end_block": report.end_block,
            "vault_count": len(refreshed_chain_rows),
            "new_vaults": len(set(report.leads) - existing_lead_addresses) + (gmx_sync.inserted if gmx_sync else 0) + (yield_basis_sync.inserted if yield_basis_sync else 0),
            "gmx_products": gmx_sync.products if gmx_sync else 0,
            "yield_basis_products": yield_basis_sync.products if yield_basis_sync else 0,
            "yield_basis_review_required": len(yield_basis_sync.review_required) if yield_basis_sync else 0,
            "items_scanned": items_scanned,
            "lead_discovery_cache_hit": False,
            "pending_candidates": pending_candidates,
            "classification_cache_hits": report.classification_cache_hits,
        }

    except Exception as e:
        category = classify_rpc_scan_failure(e)
        logger.log(logging.WARNING if category == "transient" else logging.ERROR, "Vault scan failed: %s", e, exc_info=category != "transient")
        return False, {
            "chain_id": chain_id,
            "items_scanned": items_scanned,
            "error": str(e),
            "traceback": traceback.format_exc(),
            "error_category": category,
        }
    finally:
        if stats.metadata_calls:
            # Both discovery and pending recovery merge worker counters into
            # this phase. Emit the breakdown even if the phase later fails.
            # Preparation and shared Multicalls keep their separate operation
            # totals and are excluded from this direct-read profile.
            attempts = sum(count for (operation, _, _), count in stats.operation_calls.items() if operation == "metadata")
            profile = " ".join(f"{adapter}/{method}/{selector}={count}" for (adapter, method, selector), count in stats.metadata_calls.most_common())
            logger.info("Vault metadata RPC profile chain=%s attempts=%d attributed=%d %s", chain_id, attempts, stats.metadata_calls.total(), profile)


def scan_prices_for_chain(
    rpc_url: str,
    max_workers: int,
    frequency: str,
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
    uncleaned_price_path: Path = DEFAULT_UNCLEANED_PRICE_DATABASE,
    reader_state_path: Path = DEFAULT_READER_STATE_DATABASE,
    hypersync_concurrency: int | None = None,
    rpc_request_stats: RPCRequestStats | None = None,
    excluded_specs: frozenset[VaultSpec] = frozenset(),
    historical_context_path: Path | None = None,
    start_block: int | None = None,
    end_block: int | None = None,
    vault_addresses: set[str] | None = None,
    persist_reader_state: bool = True,
    greylist: frozenset[HexAddress] = frozenset(),
) -> tuple[bool, dict]:
    """Scan historical prices for a single chain.

    Routine live scans include low-activity vaults with at least $1,500
    estimated USD TVL, retaining qualification down to $1,000. A successful
    scan reports any qualified vault whose latest real source row is older
    than 14 days. Each scheduled HyperEVM price scan also runs a point-in-time
    pass for admitted vaults that value assets through live HyperCore reads.
    Their observed head is independent of the archive range's continuation
    point. Both passes share the price file, publication journal and writer.

    :param rpc_url: RPC URL for the chain
    :param max_workers: Number of parallel workers
    :param frequency: Scan frequency ("1h" or "1d")
    :param vault_db_path: Path to the vault database pickle
    :param uncleaned_price_path: Path to the uncleaned price parquet
    :param reader_state_path: Path to the reader state pickle
    :param hypersync_concurrency: Hypersync stream concurrency limit
    :param excluded_specs:
        Exact products owned by ready dedicated tokenised-fund feeds. Disabled,
        unselected and product-filtered vaults remain under generic ownership.
    :param historical_context_path: Optional shared contextual-reader DuckDB path.
    :param start_block: Optional inclusive manual scan boundary.
    :param end_block: Optional exclusive manual scan boundary. Defaults to the
        chain head less the tip delay from :py:func:`~eth_defi.provider.broken_provider.get_almost_latest_block_number`.
    :param vault_addresses: Optional lower-case address subset for a bounded repair.
    :param greylist:
        Caller-selected targets for this chain; passed unchanged to the atomic
        price writer and its Multicall workers. Defaults to empty.
    :param persist_reader_state: Persist scheduled reader state; disable for manual backfills.
    :return: Tuple of (success, metrics_dict)
    """
    stats = rpc_request_stats or RPCRequestStats()
    stats.operation = "reader_preparation"
    metrics = {
        "chain_id": None,
        "items_scanned": 0,
    }
    try:
        # Setup Web3 connection
        web3 = create_multi_provider_web3(rpc_url, rpc_request_stats=stats)
        token_cache = TokenDiskCache()
        chain_id = web3.eth.chain_id
        metrics["chain_id"] = chain_id
        # Subprocess price-reading workers rebuild Web3 from this factory; the
        # parent already verified the chain ID, so skip per-worker re-verification
        # to avoid storming the primary provider with eth_chainId probes (HTTP 429).
        # Seed the verified chain ID so worker switchover still rejects wrong-chain endpoints.
        web3factory = MultiProviderWeb3Factory(rpc_url, retries=5, skip_verification=True, expected_chain_id=chain_id, rpc_request_stats=stats)

        # Load vault database
        if not vault_db_path.exists():
            logger.warning("Vault database does not exist, skipping price scan")
            return True, {**metrics, "rows_written": 0}

        vault_db = pickle.load(vault_db_path.open("rb"))

        # Load reader states
        reader_states = {}
        if persist_reader_state and reader_state_path.exists():
            reader_states = pickle.load(reader_state_path.open("rb"))

        publication_journal = reader_state_path.with_suffix(".publication.pickle")
        if persist_reader_state:
            # The previous writer may have published prices before its caller
            # saved the reader pickle. Recover only the journal tied to that
            # exact output, and never regress a cursor already advanced by a
            # later successful run. Persist recovery before consuming the proof.
            recovered = fetch_reader_publication_progress(publication_journal, uncleaned_price_path)
            for spec, state in recovered.items():
                if (state.get("last_block") or 0) > (reader_states.get(spec, {}).get("last_block") or 0):
                    reader_states[spec] = state
            if recovered:
                with atomic_write(str(reader_state_path), mode="wb", overwrite=True) as output:
                    pickle.dump(reader_states, output)
                publication_journal.unlink(missing_ok=True)
        elif fetch_reader_publication_progress(publication_journal, uncleaned_price_path):
            # A manual backfill must not replace the file identity required to
            # recover committed progress. Run normal recovery first; otherwise
            # the next live tick could replay and delete already published rows.
            raise ValueError("Recover pending committed reader progress with a normal scan before a manual backfill")

        # Filter vaults for this chain
        chain_vaults = [v for v in vault_db.rows.values() if v["_detection_data"].chain == chain_id]
        if vault_addresses is not None:
            if not vault_addresses:
                raise ValueError("vault_addresses cannot be empty")
            vault_addresses = {address.lower() for address in vault_addresses}
            blacklisted_addresses = vault_addresses & BROKEN_VAULT_CONTRACTS
            if blacklisted_addresses:
                raise ValueError(f"Selected vaults are blacklisted; refusing bounded deletion: {sorted(blacklisted_addresses)}")
            chain_vaults = [row for row in chain_vaults if row["_detection_data"].address.lower() in vault_addresses]
        # Keep only this chain's rows during network reads and price scanning;
        # the all-chain metadata database otherwise needlessly raises peak RSS.
        del vault_db

        if len(chain_vaults) == 0:
            logger.info("No vaults on chain %d, skipping price scan", chain_id)
            return True, {**metrics, "rows_written": 0}

        gmx_features = {ERC4626Feature.gmx_gm, ERC4626Feature.gmx_glv}
        # GMX context prefill uses catalogue rows independently of the selected
        # historical adapters below. Exclude reviewed blacklisted markets here
        # as well, so skipping their reader also stops their indexed source
        # requests without deleting already stored context observations.
        gmx_rows = [row for row in chain_vaults if row["_detection_data"].features & gmx_features and row["_detection_data"].address.lower() not in BROKEN_VAULT_CONTRACTS]
        yield_basis_features = {ERC4626Feature.yield_basis_lt}
        yield_basis_rows = [row for row in chain_vaults if row["_detection_data"].features & yield_basis_features]
        flying_tulip_features = {ERC4626Feature.flying_tulip_like}
        flying_tulip_rows = [row for row in chain_vaults if row["_detection_data"].features & flying_tulip_features]
        rysk_rows = [row for row in chain_vaults if ERC4626Feature.rysk_premium_like in row["_detection_data"].features]

        # Stay a chain-specific number of blocks behind the reported head, so a
        # sample landing near the tip does not reach a provider that has not
        # caught up yet. See DEFAULT_BLOCK_TIP_LATENCY_BY_CHAIN_ID.
        current_end_block = end_block if end_block is not None else get_almost_latest_block_number(web3)
        live_freshness = persist_reader_state and start_block is None
        if chain_id == 143 and live_freshness:
            # Measure a bounded recent window once per day/provider, independently
            # of the incremental reader cursor. No genesis state scan is attempted.
            boundary_path = vault_db_path.parent / "rpc-state-boundaries.json"
            boundaries = load_rpc_scan_state(boundary_path)
            previous_boundary = boundaries.get("143")
            provider_identity = hashlib.sha256(rpc_url.encode()).hexdigest()
            if not previous_boundary or previous_boundary.get("provider_identity") != provider_identity or native_datetime_utc_now() - datetime.datetime.fromisoformat(previous_boundary["checked_at"]) >= datetime.timedelta(days=1):
                probe_start = max(1, current_end_block - int(datetime.timedelta(days=2).total_seconds() / EVM_BLOCK_TIMES[143]))
                readable_start = fetch_monad_historical_state_start_block(web3, probe_start, current_end_block, report_irrecoverable_gap=False)
                window = {"checked_at": native_datetime_utc_now().isoformat(), "readable_start_block": readable_start, "head_block": current_end_block, "retention_seconds": (current_end_block - readable_start) * EVM_BLOCK_TIMES[143], "provider_identity": provider_identity, "bounded_measurement": True}
                web3._vault_historical_state_window = window
                boundaries["143"] = window
                save_rpc_scan_state(boundary_path, boundaries)
                logger.info("Monad executable recent-state window: start=%d, head=%d, observed seconds=%s", readable_start, current_end_block, window["retention_seconds"])

        # Create vault instances with filtering
        vaults = []
        low_activity_qualified = 0
        low_activity_unverified = 0
        low_activity_qualified_addresses: set[str] = set()
        # Each entry is (persisted_detection, instantiated_vault_adapter).
        # Keep the catalogue evidence beside its adapter so admission results
        # can select historical readers without losing discovery provenance.
        low_activity_candidates: list[tuple[ERC4262VaultDetection, VaultBase]] = []
        probe_state_path = vault_db_path.parent / f"rpc-tvl-probes-{chain_id}.json"
        probe_entries = load_rpc_scan_state(probe_state_path) if live_freshness else {}
        probe_now = native_datetime_utc_now()
        cached_probes = 0
        blacklisted_vaults = 0
        # Explicit address-scoped repairs must visit every selected vault,
        # even when routine admission would defer it. This protects the manual
        # writer's bounded replacement window; batching remains enabled there.
        use_admission_probe_cache = live_freshness and vault_addresses is None

        # Recover the healthy Monad batch before touching the three histories
        # from #1915. Exclude them before adapter construction and admission
        # so they cannot issue RPCs, affect this batch's cursor, or enter the
        # writer's address-scoped replacement set.
        if chain_id == 143:
            native_holds = monad_native_price_holds(vault_db_path.parent)
            # A bounded repair expects every requested reader to participate.
            # Surface the hold to the operator rather than report an empty
            # pass. Migration 146 owns the staged read of the held vaults.
            if vault_addresses is not None and (requested_holds := vault_addresses & {spec.vault_address for spec in native_holds}):
                raise ValueError(f"Selected vaults are on hold for the Monad native price repair: {sorted(requested_holds)}")
            excluded_specs = excluded_specs | native_holds
            metrics["native_price_holds"] = sorted(spec.vault_address for spec in native_holds)
            logger.info("Monad native price holds %s", ", ".join(metrics["native_price_holds"]))

        for row in tqdm(chain_vaults, desc=f"Selecting vaults on chain {chain_id}"):
            detection = row["_detection_data"]

            # The historical writer excludes these contracts unconditionally.
            # Apply the same policy before adapter construction and admission:
            # legacy reader TVL must not turn an intentionally excluded test or
            # broken vault into an overdue live reader and a degraded cycle.
            # Its metadata, old price rows and reader state remain preserved.
            if detection.address.lower() in BROKEN_VAULT_CONTRACTS:
                blacklisted_vaults += 1
                continue

            if VaultSpec(chain_id, detection.address.lower()) in excluded_specs:
                continue

            spec = VaultSpec(chain_id, detection.address.lower())
            previous = reader_states.get(spec, {})
            stored_symbol = (row.get("_denomination_token") or {}).get("symbol")
            if stored_symbol and not previous.get("token_symbol"):
                # Existing field only: previous-release readers remain able to
                # load this state after rollback. Unknown-rate history is excluded.
                previous["token_symbol"] = stored_symbol
            # Qualification belongs to verified reader history, not the probe
            # sidecar. Retain formerly meaningful vaults when activity falls or
            # a token read fails, so admission savings cannot hide stale prices.
            previously_qualified = bool(previous.get("token_symbol") and not previous.get("unsupported_token")) and is_meaningful_usd_tvl(previous.get("last_tvl"), previous.get("max_tvl"))

            if previously_qualified:
                low_activity_qualified_addresses.add(detection.address.lower())

            active = is_hardcoded_vault(detection.address, detection.chain) or passes_price_scan_activity_filter(detection, MIN_PRICE_SCAN_DEPOSIT_COUNT)
            if not active and not live_freshness:
                continue

            if not active and previously_qualified:
                active = True
                low_activity_qualified_addresses.add(detection.address.lower())
            elif not active and use_admission_probe_cache and not is_probe_due(probe_entries.get(detection.address.lower()), probe_now, previously_qualified):
                # Decide before constructing the adapter: constructors themselves
                # can make protocol/token RPC reads. Caching only totalAssets
                # after construction would leave much of the admission cost.
                cached_probes += 1
                continue

            try:
                vault = create_vault_instance(web3, detection.address, detection.features, token_cache=token_cache)
            except (UnsupportedVaultVersion, Web3Exception, RequestException, ExtraValueError, ProbablyNodeHasNoBlock) as error:
                # Isolate known unsupported contracts and provisional-candidate
                # outages. An active reader's transport failure must still fail
                # the phase so retry/backoff and missing coverage remain visible;
                # arbitrary adapter defects must not become quiet omissions.
                candidate_transport_failure = not active and classify_rpc_scan_failure(error) == "transient"
                if not isinstance(error, UnsupportedVaultVersion) and not is_contract_read_failure(error) and not candidate_transport_failure:
                    raise
                low_activity_unverified += 1
                previous = reader_states.get(VaultSpec(chain_id, detection.address.lower()), {})
                if previous.get("token_symbol") and not previous.get("unsupported_token") and is_meaningful_usd_tvl(previous.get("last_tvl"), previous.get("max_tvl")):
                    low_activity_qualified_addresses.add(detection.address.lower())
                logger.warning("Cannot instantiate vault %s on chain %d; deferred: %s", detection.address, chain_id, error)
                if use_admission_probe_cache and not active:
                    record_probe_result(probe_entries, detection.address.lower(), probe_now, detection.first_seen_at or probe_now, None, "constructor_unavailable")
                continue
            if vault:
                vault.first_seen_at_block = detection.first_seen_at_block
                if detection.features & gmx_features:
                    vault.historical_context_path = historical_context_path or get_gmx_historical_context_path()
                elif detection.features & yield_basis_features:
                    vault.historical_context_path = historical_context_path or get_yield_basis_historical_context_path()
                elif detection.features & flying_tulip_features:
                    vault.historical_context_path = historical_context_path or get_flying_tulip_historical_context_path()
                elif ERC4626Feature.antarctic_like in detection.features:
                    vault.historical_context_path = historical_context_path or get_antarctic_historical_context_path()
                elif ERC4626Feature.infinit_like in detection.features:
                    vault.historical_context_path = historical_context_path or get_infinit_historical_context_path()
                elif ERC4626Feature.rysk_premium_like in detection.features:
                    vault.historical_context_path = historical_context_path or get_rysk_historical_context_path()
                if active:
                    vaults.append(vault)
                else:
                    low_activity_candidates.append((detection, vault))

        if low_activity_candidates:
            # These observations select provisional readers, not historical
            # checkpoints. Shared batches retain each adapter's denomination
            # rules and specialised NAV paths, so reducing requests cannot
            # change the meaning of reader eligibility.
            stats.operation = "tvl_admission"
            candidates_by_address = {vault.address.lower(): detection for detection, vault in low_activity_candidates}
            probes = fetch_batched_tvl_probes([vault for _, vault in low_activity_candidates], web3factory, current_end_block, max_workers, batch_size=get_multicall_batch_size_from_env())
            for vault, tvl_usd, unknown_conversion in tqdm(probes, total=len(low_activity_candidates), desc=f"Checking low-activity TVL on chain {chain_id}"):
                detection = candidates_by_address[vault.address.lower()]
                spec = VaultSpec(chain_id, detection.address.lower())
                if use_admission_probe_cache:
                    record_probe_result(probe_entries, detection.address.lower(), probe_now, detection.first_seen_at or probe_now, str(tvl_usd) if tvl_usd is not None else None, "conversion_unverified" if unknown_conversion else "read_failed" if tvl_usd is None else None)
                    probe_entries[detection.address.lower()]["source_block"] = current_end_block if chain_id != 999 else None
                if unknown_conversion:
                    low_activity_unverified += 1
                    logger.info("Sampling low-activity vault %s on chain %d with unknown USD conversion", detection.address, chain_id)
                elif tvl_usd is None:
                    low_activity_unverified += 1
                    continue
                elif not is_meaningful_usd_tvl(tvl_usd, reader_states.get(spec, {}).get("max_tvl")):
                    continue
                else:
                    low_activity_qualified += 1
                    low_activity_qualified_addresses.add(detection.address.lower())
                # A live TVL probe does not justify deployment-to-head reads.
                # Bound newly admitted candidates to the freshness horizon;
                # existing qualified readers above keep their durable cursors.
                lookback_blocks = int(datetime.timedelta(days=14) / datetime.timedelta(seconds=EVM_BLOCK_TIMES[chain_id]))
                vault.first_seen_at_block = max(vault.first_seen_at_block, current_end_block - lookback_blocks)
                vaults.append(vault)

        if use_admission_probe_cache:
            save_rpc_scan_state(probe_state_path, probe_entries)
        metrics["tvl_probe_candidates"] = len(low_activity_candidates) + cached_probes
        metrics["tvl_probes_due"] = len(low_activity_candidates)
        metrics["tvl_probes_cached"] = cached_probes
        metrics["blacklisted_vaults"] = blacklisted_vaults
        logger.info("Admission probes on chain %d: due=%d, cached=%d, qualified=%d, unverified=%d, blacklisted=%d", chain_id, len(low_activity_candidates), cached_probes, low_activity_qualified, low_activity_unverified, blacklisted_vaults)

        if vault_addresses is not None:
            instantiated_addresses = {vault.address.lower() for vault in vaults}
            if instantiated_addresses != vault_addresses:
                missing = sorted(vault_addresses - instantiated_addresses)
                message = f"Could not instantiate every selected vault; refusing bounded deletion: {missing}"
                raise ValueError(message)

        metrics["low_activity_unverified"] = low_activity_unverified
        instantiated_addresses = {vault.address.lower() for vault in vaults}
        metrics["reader_unavailable"] = sorted(low_activity_qualified_addresses - instantiated_addresses)
        if len(vaults) == 0:
            logger.info("No vaults to scan on chain %d after filtering", chain_id)
            metrics["reader_unavailable"] = sorted(low_activity_qualified_addresses)
            return True, {**metrics, "rows_written": 0}

        # Configure HyperSync (shares throttle with vault lead discovery)
        hypersync_config = configure_hypersync_from_env(web3, concurrency=hypersync_concurrency)
        metrics["low_activity_qualified"] = low_activity_qualified
        metrics["low_activity_unverified"] = low_activity_unverified

        if yield_basis_rows:
            # The metadata phase may have been skipped, failed, or run against
            # a different head from this price phase. Revalidate the small
            # Factory catalogue before touching the YieldBasis context or
            # selecting its adapters. If it is unavailable, withhold those
            # adapters while unrelated vaults continue through the shared
            # writer. Rows before the writer's current replacement window are
            # preserved.
            try:
                yield_basis_preparation = fetch_yield_basis_scan_preparation(web3, current_end_block)
            except (BadFunctionCallOutput, ContractLogicError, Web3Exception, RuntimeError, ValueError, TypeError, ArithmeticError) as error:
                logger.warning("YieldBasis price pre-scan deferred; withholding YieldBasis adapters from this writer cycle: %s", error)
                yield_basis_preparation = None
            valid_yield_basis_addresses = {product.lt_address.lower() for product in yield_basis_preparation.products} if yield_basis_preparation and yield_basis_preparation.factory_valid else set()
            invalid_yield_basis_addresses = {row["_detection_data"].address.lower() for row in yield_basis_rows} - valid_yield_basis_addresses
            if invalid_yield_basis_addresses:
                logger.warning("YieldBasis price scan withheld unvalidated products: %s", ", ".join(sorted(invalid_yield_basis_addresses)))
                yield_basis_rows = [row for row in yield_basis_rows if row["_detection_data"].address.lower() in valid_yield_basis_addresses]
                vaults = [vault for vault in vaults if vault.address.lower() not in invalid_yield_basis_addresses]
                if not vaults:
                    logger.info("No validated vaults remain on chain %d after YieldBasis price pre-scan", chain_id)
                    return True, {**metrics, "rows_written": 0, "yield_basis_observations_inserted": 0}

        gmx_prefill = None
        if gmx_rows:
            context_path = historical_context_path or get_gmx_historical_context_path()
            context_path.parent.mkdir(parents=True, exist_ok=True)
            initial_lookback = int(os.environ.get("GMX_INITIAL_CONTEXT_LOOKBACK_BLOCKS", GMX_INITIAL_CONTEXT_LOOKBACK_BLOCKS))
            chain_reader_start = max(((state["last_block"] or 0) for spec, state in (reader_states or {}).items() if spec.chain_id == chain_id), default=0)
            if start_block is not None:
                gmx_start_block = start_block
            elif chain_reader_start:
                gmx_start_block = chain_reader_start
            else:
                gmx_start_block = max(0, current_end_block - initial_lookback)
            if gmx_start_block < current_end_block:
                gmx_prefill = fetch_and_store_gmx_historical_share_prices(
                    web3=web3,
                    hypersync_client=hypersync_config.hypersync_client,
                    start_block=gmx_start_block,
                    end_block=current_end_block,
                    context_path=context_path,
                    product_addresses=(row["_detection_data"].address for row in gmx_rows),
                )

        yield_basis_prefill = None
        if yield_basis_rows:
            context_path = historical_context_path or get_yield_basis_historical_context_path()
            context_path.parent.mkdir(parents=True, exist_ok=True)
            block_time = EVM_BLOCK_TIMES.get(chain_id)
            if block_time is None:
                raise ValueError(f"No configured block time for YieldBasis chain {chain_id}")
            context_step = int((datetime.timedelta(days=1) if frequency == "1d" else datetime.timedelta(hours=1)) / datetime.timedelta(seconds=block_time))
            if context_step <= 0:
                context_step = 1
            # Contextual readers do not own reader-state entries. Follow the
            # common per-chain writer position, as GMX does, so routine cycles
            # fetch only the range that the shared writer is about to consume.
            chain_reader_start = max(((state["last_block"] or 0) for spec, state in (reader_states or {}).items() if spec.chain_id == chain_id), default=0)
            first_seen_block = min(row["_detection_data"].first_seen_at_block for row in yield_basis_rows)
            if start_block is not None:
                yield_basis_start_block = max(start_block, first_seen_block)
            elif chain_reader_start:
                yield_basis_start_block = max(chain_reader_start, first_seen_block)
            else:
                yield_basis_start_block = max(
                    first_seen_block,
                    current_end_block - int(os.environ.get("YIELD_BASIS_INITIAL_CONTEXT_LOOKBACK_BLOCKS", YIELD_BASIS_INITIAL_CONTEXT_LOOKBACK_BLOCKS)),
                )
            if yield_basis_start_block < current_end_block:
                yield_basis_addresses = {row["_detection_data"].address.lower() for row in yield_basis_rows}
                yield_basis_vaults = [vault for vault in vaults if vault.address.lower() in yield_basis_addresses]
                try:
                    yield_basis_prefill = fetch_and_store_yield_basis_historical_context(
                        web3=web3,
                        vaults=yield_basis_vaults,
                        start_block=yield_basis_start_block,
                        end_block=current_end_block,
                        step=context_step,
                        max_workers=max_workers,
                        context_path=context_path,
                        hypersync_client=hypersync_config.hypersync_client,
                    )
                except (BadFunctionCallOutput, ContractLogicError, Web3Exception, RuntimeError, ValueError, TypeError, ArithmeticError) as error:
                    logger.warning("YieldBasis context prefill deferred; withholding YieldBasis adapters while unrelated vaults continue: %s", error)
                    vaults = [vault for vault in vaults if vault.address.lower() not in yield_basis_addresses]
                    if not vaults:
                        logger.info("No vaults remain on chain %d after YieldBasis context prefill was deferred", chain_id)
                        return True, {**metrics, "rows_written": 0, "yield_basis_observations_inserted": 0}

        flying_tulip_source_rows_inserted = 0
        if flying_tulip_rows:
            if hypersync_config.hypersync_client is None:
                raise RuntimeError(f"Flying Tulip history on chain {chain_id} requires a configured Hypersync client")
            context_path = historical_context_path or get_flying_tulip_historical_context_path()
            context_path.parent.mkdir(parents=True, exist_ok=True)
            # Keep the contextual event cache clear of the reorg-prone head.
            # The dedicated Flying Tulip backfill uses the same safe boundary.
            flying_tulip_source_end_block = min(current_end_block, get_almost_latest_block_number(web3))
            for row in flying_tulip_rows:
                detection = row["_detection_data"]
                with FlyingTulipHistoricalContextStore(context_path) as store:
                    source_start = store.fetch_next_source_block(chain_id, detection.address)
                if source_start is None:
                    source_start = fetch_flying_tulip_proxy_deployment_block(web3, detection.address, flying_tulip_source_end_block)
                if source_start < flying_tulip_source_end_block:
                    prefill = fetch_and_store_flying_tulip_source_history(
                        web3=web3,
                        hypersync_client=hypersync_config.hypersync_client,
                        start_block=source_start,
                        end_block=flying_tulip_source_end_block,
                        context_path=context_path,
                    )
                    flying_tulip_source_rows_inserted += prefill.rows_inserted
            if chain_id == 1:
                ethereum_web3 = web3
                ethereum_hypersync = hypersync_config.hypersync_client
            else:
                ethereum_web3 = create_multi_provider_web3(read_json_rpc_url(1))
                ethereum_hypersync = configure_hypersync_from_env(ethereum_web3, concurrency=hypersync_concurrency).hypersync_client
            if ethereum_hypersync is None:
                raise RuntimeError("Flying Tulip reward-price mapping requires a configured Ethereum Hypersync client")
            else:
                ethereum_end_block = flying_tulip_source_end_block if chain_id == 1 else get_almost_latest_block_number(ethereum_web3)
                fetch_and_store_flying_tulip_reward_prices(
                    ethereum_web3=ethereum_web3,
                    ethereum_hypersync_client=ethereum_hypersync,
                    chain_id=chain_id,
                    ethereum_start_block=FLYING_TULIP_CURVE_CANONICAL_START_BLOCK,
                    ethereum_end_block=ethereum_end_block,
                    context_path=context_path,
                )

        rysk_prefill = None
        if rysk_rows:
            if hypersync_config.hypersync_client is None:
                raise RuntimeError(f"Rysk Premium history on chain {chain_id} requires a configured Hypersync client")
            context_path = historical_context_path or get_rysk_historical_context_path()
            rysk_source_end_block = min(current_end_block, get_almost_latest_block_number(web3))
            rysk_prefill = fetch_and_store_rysk_premium_history(
                web3=web3,
                hypersync_client=hypersync_config.hypersync_client,
                pool_start_blocks={row["_detection_data"].address: row["_detection_data"].first_seen_at_block for row in rysk_rows},
                end_block=rysk_source_end_block,
                context_path=context_path,
            )

        # Antarctic owns independent event cursors, including quiet ranges.
        # Only instantiated/selected LP tokens may trigger source reads or repair.
        antarctic_vaults = [vault for vault in vaults if isinstance(vault, AntarcticVault)]
        antarctic_prefill = None
        antarctic_repair_rows = 0
        if antarctic_vaults:
            if hypersync_config.hypersync_client is None:
                raise RuntimeError("Antarctic history requires a configured Hypersync client")
            current_end_block = min(current_end_block, get_almost_latest_block_number(web3))
            context_path = historical_context_path or get_antarctic_historical_context_path()
            antarctic_prefill = fetch_and_store_antarctic_history(
                web3=web3,
                hypersync_client=hypersync_config.hypersync_client,
                pool_start_blocks={vault.address: max(ANTARCTIC_BY_ADDRESS[vault.address.lower()].manager_deployment_block, start_block or 0) for vault in antarctic_vaults},
                end_block=current_end_block,
                context_path=context_path,
            )
            if antarctic_prefill.repair_from_blocks:
                # Commit pending late/reorg repairs before the mixed-chain scan.
                # Keep them pending if the atomic writer fails, including deletions
                # where an orphaned subscription has no replacement event.
                repair_vaults = [vault for vault in antarctic_vaults if vault.address in antarctic_prefill.repair_from_blocks]
                repair = scan_historical_prices_to_parquet(
                    batch_size=get_multicall_batch_size_from_env(),
                    output_fname=uncleaned_price_path,
                    web3=web3,
                    web3factory=web3factory,
                    vaults=repair_vaults,
                    greylist=greylist,
                    token_cache=token_cache,
                    start_block=min(antarctic_prefill.repair_from_blocks.values()),
                    end_block=current_end_block,
                    max_workers=max_workers,
                    frequency=frequency,
                    hypersync_client=hypersync_config.hypersync_client,
                    vault_addresses={vault.address.lower() for vault in repair_vaults},
                )
                antarctic_repair_rows = repair["rows_written"]
                with AntarcticHistoricalContextStore(context_path) as context:
                    for vault in repair_vaults:
                        context.acknowledge_repair(vault.address, current_end_block)
            if len(antarctic_vaults) == len(vaults) and start_block is None:
                # Context cursors and address-scoped repairs fully own this batch.
                # An empty cycle must neither restart at deployment nor rewrite it.
                return True, {**metrics, "items_scanned": len(vaults), "rows_written": antarctic_repair_rows, "end_block": current_end_block, "antarctic_observations_inserted": antarctic_prefill.observations_inserted}

        shift_defi = next((vault for vault in vaults if isinstance(vault, ShiftDeFiVault)), None)
        shift_defi_scoped = start_block is None and end_block is None
        shift_defi_rows = 0
        if shift_defi is not None:
            shift_defi.historical_hypersync_client = hypersync_config.hypersync_client
            if shift_defi_scoped:
                # The sparse settlement series owns its resume point. Index
                # lag must neither slow other Ethereum vaults nor skip events.
                vaults.remove(shift_defi)
                source_start = read_shift_defi_history_start(uncleaned_price_path)
                try:
                    client = shift_defi.historical_hypersync_client
                    if client is None:
                        message = "Shift DeFi settlement history requires Hypersync"
                        raise RuntimeError(message)
                    indexed_end = get_hypersync_block_height_with_retries(client) + 1
                    source_end = min(current_end_block, indexed_end, get_almost_latest_block_number(web3))
                    shift_defi.historical_settlements = fetch_shift_defi_settlements(client, source_start, source_end) if source_start < source_end else ()
                    if shift_defi.historical_settlements:
                        shift_result = scan_historical_prices_to_parquet(
                            output_fname=uncleaned_price_path,
                            web3=web3,
                            web3factory=web3factory,
                            vaults=[shift_defi],
                            token_cache=token_cache,
                            start_block=source_start,
                            end_block=source_end,
                            max_workers=max_workers,
                            frequency=frequency,
                            hypersync_client=client,
                            vault_addresses={shift_defi.address.lower()},
                        )
                        shift_defi_rows = shift_result["rows_written"]
                except (HypersyncFlaky, OSError, RequestException, RuntimeError, ValueError, Web3Exception, duckdb.Error) as error:
                    metrics["shift_defi_deferred"] = True
                    metrics["warning"] = "Shift DeFi settlement scan deferred"
                    logger.log(logging.ERROR if isinstance(error, ValueError) else logging.WARNING, "Shift DeFi settlement scan deferred", exc_info=True)

        # The application can publish observations behind the EVM reader cursor.
        # Replay this small retained history by address, independently of the
        # mixed-chain continuation point, including on recovery after failure.
        infinit_rows_written = 0
        infinit_scanned = 0
        infinit_overdue = {}
        metrics["infinit_deferred"] = []
        for vault in tuple(vaults):
            if not isinstance(vault, InfinitVault):
                continue
            vaults.remove(vault)
            try:
                if hypersync_config.hypersync_client is None:
                    message = "Infinit indexed supply requires Hypersync"
                    raise ValueError(message)
                source_end = min(current_end_block, get_almost_latest_block_number(web3))
                fetch_infinit_timestamp_tail(hypersync_config.hypersync_client, vault.product, source_end)
                fetch_and_store_infinit_history(web3=web3, hypersync_client=hypersync_config.hypersync_client, product=vault.product, end_block=source_end, context_path=vault.historical_context_path)
                source_start = max(vault.product.deployment_block, start_block or 0)
                validate_infinit_price_coverage(uncleaned_price_path, vault.historical_context_path, vault.product, source_start, source_end)
                infinit_result = scan_historical_prices_to_parquet(
                    batch_size=get_multicall_batch_size_from_env(),
                    output_fname=uncleaned_price_path,
                    web3=web3,
                    web3factory=web3factory,
                    vaults=[vault],
                    greylist=greylist,
                    token_cache=token_cache,
                    start_block=source_start,
                    end_block=source_end,
                    max_workers=max_workers,
                    frequency=frequency,
                    hypersync_client=hypersync_config.hypersync_client,
                    vault_addresses={vault.address.lower()},
                    enforce_live_freshness=live_freshness,
                )
            except InfinitHistoryCoverageError as error:
                logger.exception("Infinit history requires context restoration for %s: %s", vault.address, error)
                metrics["infinit_deferred"].append(vault.address.lower())
                continue
            except (OSError, ValueError, RuntimeError, Web3Exception, HypersyncFlaky, duckdb.Error) as error:
                logger.warning("Infinit history deferred for %s: %s", vault.address, error)
                metrics["infinit_deferred"].append(vault.address.lower())
                continue
            infinit_rows_written += infinit_result["rows_written"]
            infinit_overdue.update(infinit_result.get("overdue_vaults", {}))
            if infinit_result.get("audit_error"):
                metrics["infinit_deferred"].append(vault.address.lower())
            infinit_scanned += 1
            try:
                validation = vault.fetch_valuation_validation()
                logger.info("Infinit current valuation check for %s: %s", vault.address, validation)
            except (OSError, ValueError, KeyError, ArithmeticError, Web3Exception) as error:
                logger.warning("Infinit current account validation deferred for %s: %s", vault.address, error)
        if metrics["infinit_deferred"]:
            metrics["warning"] = f"Infinit history deferred for {', '.join(metrics['infinit_deferred'])}; inspect source/context diagnostics"
        elif infinit_overdue:
            metrics["warning"] = "Infinit source prices are overdue; replayed rows retain their original dates"

        shift_defi_changes = {shift_defi.address.lower()} if shift_defi is not None and shift_defi_rows else set()
        scoped_rows_written = antarctic_repair_rows + shift_defi_rows + infinit_rows_written
        metrics["items_scanned"] = len(vaults) + int(shift_defi is not None and shift_defi_scoped) + infinit_scanned
        if not vaults:
            return not metrics.get("shift_defi_deferred"), {
                **metrics,
                "rows_written": scoped_rows_written,
                "changed_price_vaults": frozenset(VaultSpec(chain_id, address).as_string_id() for address in shift_defi_changes),
                "end_block": current_end_block,
                "overdue_vaults": infinit_overdue,
            }

        # Dedicated, activity-filtered or context-withheld vault states must
        # not move this batch's continuation point. Merge the updated subset
        # back into the complete shared mapping after the scan.
        scanned_specs = {vault.get_spec() for vault in vaults}
        scanned_reader_states = {vault_spec: state for vault_spec, state in reader_states.items() if vault_spec in scanned_specs} if persist_reader_state else None

        # Scan historical prices
        stats.operation = "historical_multicall"
        result = scan_historical_prices_to_parquet(
            batch_size=get_multicall_batch_size_from_env(),
            output_fname=uncleaned_price_path,
            web3=web3,
            web3factory=web3factory,
            vaults=vaults,
            greylist=greylist,
            start_block=start_block,
            end_block=current_end_block,
            max_workers=max_workers,
            chunk_size=32,
            token_cache=token_cache,
            frequency=frequency,
            reader_states=scanned_reader_states,
            enforce_live_freshness=live_freshness,
            # Manual address selection and bounded repairs require complete
            # coverage even when they happen to request freshness checks.
            allow_unavailable_price_tokens=live_freshness and vault_addresses is None and end_block is None,
            # Explicit range repairs must never stamp a current HyperCore NAV
            # onto a past block. Only a routine live price cycle requests both passes.
            include_latest=chain_id == HYPEREVM_CHAIN_ID and live_freshness and end_block is None,
            expected_live_vaults=low_activity_qualified_addresses,
            hypersync_client=hypersync_config.hypersync_client,
            rpc_request_stats=stats,
            vault_addresses={vault.address.lower() for vault in vaults},
            reader_state_journal_path=publication_journal if persist_reader_state else None,
        )

        if chain_id == 143 and result.get("historical_state_window"):
            boundary_path = vault_db_path.parent / "rpc-state-boundaries.json"
            boundaries = load_rpc_scan_state(boundary_path)
            boundaries["143"] = {**boundaries.get("143", {}), **result["historical_state_window"]}
            save_rpc_scan_state(boundary_path, boundaries)

        # Prices are already published. Persist the complete legacy state map
        # (including readers excluded from this batch) before consuming the
        # publication journal. A failure here leaves the journal recoverable on
        # the next normal scan instead of forcing historical RPC replay.
        if persist_reader_state and result["reader_states"]:
            reader_states.update(result["reader_states"])
            with atomic_write(str(reader_state_path), mode="wb", overwrite=True) as f:
                pickle.dump(reader_states, f)
        if persist_reader_state:
            publication_journal.unlink(missing_ok=True)

        changed_addresses = result.get("rows_written_by_vault", {}).keys() | result.get("replaced_vault_addresses", set()) | shift_defi_changes
        # Include both construction failures and later scale failures in
        # degraded coverage. Keep the token and role with this attempt's
        # block range so a recovered contract can be repaired by address.
        unavailable_tokens = result.get("unavailable_price_tokens", {})
        if reasons := result.get("unavailable_price_token_reasons"):
            metrics["unavailable_price_token_reasons"] = reasons
        if unavailable_tokens:
            warning = f"Deferred {len(unavailable_tokens)} vaults with unusable token scales in blocks [{result['start_block']}, {result['end_block']})"
            metrics["warning"] = f"{metrics['warning']}. {warning}" if metrics.get("warning") else warning
        return not result.get("audit_error"), {
            **metrics,
            "reader_unavailable": sorted(set(metrics["reader_unavailable"]) | unavailable_tokens.keys()),
            "unavailable_price_tokens": unavailable_tokens,
            "error": result.get("audit_error"),
            "error_category": "internal" if result.get("audit_error") else None,
            "rows_written": result["rows_written"] + scoped_rows_written,
            "changed_price_vaults": frozenset(VaultSpec(chain_id, address).as_string_id() for address in changed_addresses),
            "freshness_rows_written": result["freshness_rows_written"],
            "freshness_eligible_vaults": result["freshness_eligible_vaults"],
            "overdue_vaults": result["overdue_vaults"] | infinit_overdue,
            "unknown_conversion_vaults": result["unknown_conversion_vaults"],
            "denomination_unavailable_vaults": result.get("denomination_unavailable_vaults", []),
            "start_block": result["start_block"],
            "end_block": result["end_block"],
            "gmx_observations_inserted": gmx_prefill.observations_inserted if gmx_prefill else 0,
            "yield_basis_observations_inserted": yield_basis_prefill.observations_inserted if yield_basis_prefill else 0,
            "flying_tulip_source_rows_inserted": flying_tulip_source_rows_inserted,
            "rysk_observations_inserted": rysk_prefill.observations_inserted if rysk_prefill else 0,
            "antarctic_observations_inserted": antarctic_prefill.observations_inserted if antarctic_prefill else 0,
        }

    except Exception as e:
        category = classify_rpc_scan_failure(e)
        logger.log(logging.WARNING if category == "transient" else logging.ERROR, "Price scan failed: %s", e, exc_info=category != "transient")
        return False, {**metrics, "error": str(e), "traceback": traceback.format_exc(), "error_category": category}


def scan_chain(
    config: ChainConfig,
    scan_prices: bool,
    max_workers: int,
    frequency: str,
    retry_attempt: int,
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
    uncleaned_price_path: Path = DEFAULT_UNCLEANED_PRICE_DATABASE,
    reader_state_path: Path = DEFAULT_READER_STATE_DATABASE,
    hypersync_concurrency: int | None = None,
    rpc_usage_database: RPCUsageDatabase | None = None,
    rpc_cycle_started: datetime.date | None = None,
    rpc_cycle_number: int | None = None,
    excluded_price_specs: frozenset[VaultSpec] = frozenset(),
    historical_context_path: Path | None = None,
    *,
    lead_discovery_state_timeout: datetime.timedelta = DEFAULT_LEAD_DISCOVERY_STATE_TIMEOUT,
    force_lead_discovery: bool = False,
) -> ChainResult:
    """Scan a single chain (vaults and optionally prices).

    :param config:
        Chain configuration, including the caller-selected generic greylist.
        This is the sole policy source for both discovery and price reads.
    :param scan_prices: Whether price scanning is globally enabled. The chain
        configuration may still disable it during a staged rollout.
    :param max_workers: Number of parallel workers
    :param frequency: Scan frequency
    :param retry_attempt: Retry attempt number (0 for first)
    :param vault_db_path: Path to the vault database pickle
    :param uncleaned_price_path: Path to the uncleaned price parquet
    :param reader_state_path: Path to the reader state pickle
    :param hypersync_concurrency: Hypersync stream concurrency limit
    :param excluded_price_specs: Vaults owned by a dedicated price scanner.
    :param lead_discovery_state_timeout: Maximum age of a successful incremental lead and metadata refresh.
    :param force_lead_discovery: Bypass a valid discovery cache on this scan.
    :param historical_context_path: Shared contextual-reader DuckDB path
    :return: Scan result
    """
    result = ChainResult(name=config.name, status="running", retry_attempt=retry_attempt)
    backoff_path = vault_db_path.parent / "rpc-chain-backoff.json"
    backoff = load_rpc_scan_state(backoff_path).get(config.name)
    # Backoff is independent of successful scheduler timestamps. An early
    # deferral is a skipped tick, not another failed attempt; increasing its
    # failure count here would postpone recovery without making any RPC request.
    if retry_attempt == 0 and not force_lead_discovery and os.environ.get("FORCE_RPC_RETRY", "false").lower() != "true" and backoff and native_datetime_utc_now() < datetime.datetime.fromisoformat(backoff["next_retry_at"]):
        result.status = "skipped"
        result.error = "RPC failure backoff until " + backoff["next_retry_at"]
        logger.warning("%s: %s", config.name, result.error)
        return result
    price_scan_enabled = scan_prices and config.scan_prices
    if scan_prices and not config.scan_prices:
        logger.info("%s: historical price readers are disabled by the per-chain rollout gate", config.name)

    def record_rpc_usage(phase: str, stats: RPCRequestStats, metrics: dict) -> None:
        """Persist one phase attempt without turning observability into a retry.

        Called after lead/price phase boundaries, including failed attempts.
        Accounting failures are reported but cannot rerun an otherwise completed
        scan: that would incur more provider cost and risk replaying writes.

        :param phase: Stable phase label for the legacy accounting table.
        :param stats: Physical attempts collected by this invocation only.
        :param metrics: Phase outcome, coverage and diagnostic counts.
        :return: None; unavailable accounting is logged for the operator.
        """

        if rpc_usage_database is None or rpc_cycle_started is None or rpc_cycle_number is None:
            return
        chain_id = metrics.get("chain_id")
        if chain_id is None:
            logger.warning("Cannot attribute %s RPC usage for %s because chain id is unavailable", phase, config.name)
            return
        try:
            rpc_usage_database.record_scan(
                chain=chain_id,
                phase=phase,
                cycle_started=rpc_cycle_started,
                cycle_number=rpc_cycle_number,
                stats=stats,
                items_scanned=int(metrics.get("items_scanned", 0)),
                metrics=metrics,
            )
        except (duckdb.Error, RuntimeError, AssertionError, TypeError, ValueError):
            logger.exception("Could not persist %s RPC usage for %s", phase, config.name)

    # Check if RPC URL is configured
    rpc_url = os.environ.get(config.env_var)
    if not rpc_url:
        logger.warning("%s: SKIPPED - %s not configured", config.name, config.env_var)
        result.status = "skipped"
        result.error = f"{config.env_var} not set"
        return result

    logger.info("%s: Starting scan (retry %d)", config.name, retry_attempt)
    start_time = time.monotonic()
    timings = ScanTimings()

    # No explicit limiter — configure_hypersync_from_env() creates one
    # lazily only when a Hypersync client is actually needed.  Multiple
    # callers coordinate via the same SQLite database file.

    # Verify RPC providers and filter out broken ones
    try:
        rpc_url, latest_block = verify_rpc_provider_capabilities(rpc_url, config.name)
        logger.info("%s: RPC capability verification passed, latest block %s", config.name, f"{latest_block:,}")
        result.rpc_url = rpc_url
    except RuntimeError as e:
        result.duration = time.monotonic() - start_time
        logger.error("%s: All RPC providers failed capability verification after %.2fs: %s", config.name, result.duration, e)
        result.status = "failed"
        result.error = str(e)
        result.error_category = "transient"
        if retry_attempt == 0:
            record_chain_backoff(backoff_path, config.name, result.error_category)
        return result

    timings.finish("rpc_check")
    # Scan vaults
    if not config.scan_vaults:
        logger.info("%s: lead discovery disabled; price scanning uses known vaults", config.name)
    if config.scan_vaults:
        vault_stats = RPCRequestStats()
        vault_success, vault_metrics = scan_vaults_for_chain(
            rpc_url,
            max_workers,
            vault_db_path=vault_db_path,
            hypersync_concurrency=hypersync_concurrency,
            rpc_request_stats=vault_stats,
            lead_discovery_state_timeout=lead_discovery_state_timeout,
            force_lead_discovery=force_lead_discovery,
            greylist=config.greylist,
        )
        record_rpc_usage("lead_discovery", vault_stats, vault_metrics)
        result.vault_scan_ok = vault_success
        result.chain_id = vault_metrics.get("chain_id")

        if vault_success:
            result.start_block = vault_metrics.get("start_block")
            result.end_block = vault_metrics.get("end_block")
            result.vault_count = vault_metrics.get("vault_count")
            result.new_vaults = vault_metrics.get("new_vaults")
            result.lead_discovery_cache_hit = vault_metrics.get("lead_discovery_cache_hit")
        else:
            result.error = vault_metrics.get("error", "Unknown error")
            result.traceback_str = vault_metrics.get("traceback")
            result.error_category = vault_metrics.get("error_category", "internal")

    timings.finish("discovery")
    # Scan prices
    if price_scan_enabled:
        price_stats = RPCRequestStats()
        price_success, price_metrics = scan_prices_for_chain(
            rpc_url,
            max_workers,
            frequency,
            vault_db_path=vault_db_path,
            uncleaned_price_path=uncleaned_price_path,
            reader_state_path=reader_state_path,
            historical_context_path=historical_context_path,
            hypersync_concurrency=hypersync_concurrency,
            rpc_request_stats=price_stats,
            excluded_specs=excluded_price_specs,
            greylist=config.greylist,
        )
        record_rpc_usage("price_scan", price_stats, price_metrics)
        result.price_scan_ok = price_success
        result.chain_id = price_metrics.get("chain_id") or result.chain_id
        result.warning = price_metrics.get("warning")
        result.changed_price_vaults = price_metrics.get("changed_price_vaults", frozenset())

        if price_success:
            result.price_rows = price_metrics.get("rows_written")
            # Update block range if not set by vault scan
            if result.start_block is None:
                result.start_block = price_metrics.get("start_block")
            if result.end_block is None:
                result.end_block = price_metrics.get("end_block")
        else:
            price_error = price_metrics.get("error", "Unknown error")
            category = price_metrics.get("error_category", "internal")
            result.error_category = "internal" if "internal" in (result.error_category, category) else category
            price_tb = price_metrics.get("traceback")
            if result.error:
                result.error += "; " + price_error
                if price_tb:
                    result.traceback_str = (result.traceback_str or "") + "\n" + price_tb
            else:
                result.error = price_error
                result.traceback_str = price_tb

    timings.finish("prices")
    result.duration = time.monotonic() - start_time

    # Determine overall status
    vault_ok = result.vault_scan_ok if config.scan_vaults else True
    price_ok = result.price_scan_ok if price_scan_enabled else True

    if vault_ok and price_ok:
        result.status = "success"
    else:
        result.status = "failed"

    retention_seconds = None
    if config.name == "Monad":
        boundary = load_rpc_scan_state(vault_db_path.parent / "rpc-state-boundaries.json").get("143")
        if boundary:
            persisted_states = {}
            if reader_state_path.exists():
                with reader_state_path.open("rb") as source:
                    persisted_states = pickle.load(source)
            committed_block = max((state.get("last_block") or 0 for spec, state in persisted_states.items() if spec.chain_id == 143), default=0)
            # Anchor the margin to durable progress, not this tick's new head.
            # Refreshing provider capability cannot renew already unread state.
            # The head fallback is only for a chain with no committed history.
            remaining = calculate_remaining_state_budget(boundary, committed_block or boundary["head_block"], EVM_BLOCK_TIMES[143], native_datetime_utc_now())
            retention_seconds = max(60, remaining)
            if remaining <= 0:
                logger.warning("Monad unread history has exhausted its observed state window; checking for irrecoverable gaps is urgent")
    if result.status != "failed" or retry_attempt == 0:
        # Immediate retries belong to one scheduler attempt. Count its failure
        # once, while any successful retry clears the persistent delay.
        record_chain_backoff(backoff_path, config.name, result.error_category if result.status == "failed" else None, retention_seconds=retention_seconds)

    logger.info("EVM scan timing chain=%s attempt=%d status=%s price_rows=%s writer_vaults=%d %s", config.name, retry_attempt + 1, result.status, result.price_rows, len(result.changed_price_vaults), timings)
    return result


def scan_chain_vault_settlements(
    *,
    chain: ChainConfig,
    vault_db: VaultDatabase,
    chain_id: int,
    rpc_url: str,
    end_block: int,
    settlement_db_path: Path | None,
    settlement_start_block: int | None,
    settlement_end_block: int | None,
) -> ChainResult:
    """Scan supported vault settlement events for one EVM chain.

    Settlement event data is best fetched once per chain because the event
    backend can filter multiple vault addresses as one batch. Failures
    are reported as a ``ChainResult`` so the caller can show and log them
    without aborting the rest of the scanner cycle.

    :param chain:
        EVM chain configuration.
    :param vault_db:
        Already-loaded vault metadata database.
    :param chain_id:
        EVM chain id from the just-completed price scan.
    :param rpc_url:
        Verified JSON-RPC configuration string from the just-completed chain
        scan.
    :param end_block:
        Latest block reached by the just-completed chain scan.
    :param settlement_db_path:
        Generic vault settlement DuckDB path.
    :param settlement_start_block:
        Optional inclusive forced start block for backfills.
    :param settlement_end_block:
        Optional inclusive forced end block for backfills.
    :return:
        Settlement scan result wrapped for dashboard/logging use.
    """
    start_time = time.monotonic()
    result_name = f"{chain.name} settlements"
    try:
        settlement_result = fetch_and_store_vault_settlements_for_chain(
            vault_db=vault_db,
            chain_id=chain_id,
            rpc_url=rpc_url,
            end_block=end_block,
            settlement_db_path=settlement_db_path,
            forced_start_block=settlement_start_block,
            forced_end_block=settlement_end_block,
            fail_gracefully=True,
        )
        status = "success" if settlement_result.failed_chains == 0 else "failed"
        error = None
        if settlement_result.failed_chains:
            error = f"{settlement_result.failed_chains} settlement chain batch failed"

        logger.info(
            "%s: settlement scan %s - %d candidate supported vaults, %d scanned, %d skipped, %d rows written in %.2fs",
            chain.name,
            status.upper(),
            settlement_result.candidate_vaults,
            settlement_result.scanned_vaults,
            settlement_result.skipped_vaults,
            settlement_result.rows_written,
            time.monotonic() - start_time,
        )
        return ChainResult(
            name=result_name,
            status=status,
            vault_scan_ok=None,
            price_scan_ok=status == "success",
            vault_count=settlement_result.candidate_vaults,
            price_rows=settlement_result.rows_written,
            error=error,
            duration=time.monotonic() - start_time,
        )
    except Exception as e:
        logger.exception("%s: settlement scan failed after %.2fs", chain.name, time.monotonic() - start_time)
        return ChainResult(
            name=result_name,
            status="failed",
            error=str(e),
            traceback_str=traceback.format_exc(),
            duration=time.monotonic() - start_time,
        )


#: Smallest share of HyperCore vaults a successful scan must have read.
#:
#: Trade executors accept HyperCore data when the newest candle on the chain and
#: the last successful scan are both recent enough. One fresh vault satisfies the
#: candle check, so a mostly failed scan must not advance the scan time. Healthy
#: scans read every vault.
HYPERCORE_MIN_SCAN_COVERAGE: Percent = 0.90

#: Time for reading HyperCore vault details.
#:
#: A direct connection needs about 18 minutes for 550 vaults: two requests each,
#: at one request per second. The limit keeps an API outage from holding up all
#: other chains in the tick.
HYPERCORE_DETAILS_TIME_BUDGET = datetime.timedelta(minutes=40)

#: Time for reading HyperCore perp positions after the vault details.
HYPERCORE_POSITIONS_TIME_BUDGET = datetime.timedelta(minutes=10)

#: Retries for one HyperCore scan request, after 2, 4, 8 and 16 seconds.
#:
#: The session defaults let a live executor wait out an API outage of more than
#: ten minutes. Repeated for every vault, that would use up the time budget.
HYPERCORE_SCAN_RETRIES = 4

#: First wait of :py:data:`HYPERCORE_SCAN_RETRIES`, in seconds.
HYPERCORE_SCAN_RETRY_BACKOFF = 2.0


def _run_hypercore_scan(
    name: str,
    scan_fn,
    scan_kwargs: dict,
    vault_db_path: Path,
) -> ChainResult:
    """Shared orchestration for Hypercore scan functions.

    Steps:

    1. Run the scan (``run_daily_scan`` or ``run_high_freq_scan``).
    2. Optionally pull the latest manual review decisions from the
       Hyperliquid review Google Sheet via
       :py:func:`~eth_defi.hyperliquid.vault_review_sync.fetch_vault_review_statuses`.
       Failure is logged as a warning and downgraded to ``None`` so the
       merge step carries forward whatever ``_manual_review_status`` is
       already stored in the pickle — an outage never wipes reviews.
    3. Merge the Hyperliquid metadata + (possibly ``None``) review
       statuses into the ``VaultDatabase`` pickle.
    4. Optionally push the refreshed vault metadata back into the same
       Google Sheet via
       :py:func:`~eth_defi.hyperliquid.vault_review_sync.sync_vault_review_sheet`.
       Skipped when Step 2 failed (same sheet is presumed unreachable)
       and wrapped in its own ``try/except`` so push-side failures
       (rate limit, sheet locked, quota) do not abort the scan.

    The review sync only runs when both ``GS_SHEET_URL`` and
    ``GS_SERVICE_ACCOUNT_FILE`` are set (``GS_WORKSHEET_NAME`` is
    optional — it defaults to ``"Hyperliquid vault review"``). When
    either required variable is unset, steps 2 and 4 are no-ops and
    the scan behaves exactly like before. This mirrors the behaviour
    of ``scripts/hyperliquid/daily-vault-metrics.py`` so both the
    standalone script and the docker pipeline share the same contract.

    :param name:
        Label for logging (e.g. ``"Hypercore"`` or ``"Hypercore HF"``).
    :param scan_fn:
        The scan function to call (``run_daily_scan`` or ``run_high_freq_scan``).
    :param scan_kwargs:
        Keyword arguments passed to *scan_fn*.
    :param vault_db_path:
        Path to the VaultDatabase pickle.
    :return:
        Scan result with vault count and duration. The status is ``failed``
        when the scan reports coverage below
        :py:data:`HYPERCORE_MIN_SCAN_COVERAGE`. What it did read is still
        merged, and the caller scans again on the next tick.
    """
    from eth_defi.hyperliquid.vault_data_export import merge_into_vault_database

    result = ChainResult(name="Hypercore", status="running")
    start_time = time.time()

    # Review-sheet configuration is opt-in: all three env vars must be
    # set, otherwise we behave exactly like before the review feature
    # existed. ``GS_WORKSHEET_NAME`` defaults to the human-review tab
    # name used by ``scripts/hyperliquid/daily-vault-metrics.py``.
    gs_sheet_url = os.environ.get("GS_SHEET_URL", "").strip()
    gs_service_account_file = os.environ.get("GS_SERVICE_ACCOUNT_FILE", "").strip()
    gs_worksheet_name = os.environ.get("GS_WORKSHEET_NAME", "Hyperliquid vault review").strip()
    review_sync_enabled = bool(gs_sheet_url and gs_service_account_file)

    try:
        db = scan_fn(**scan_kwargs)
        try:
            result.vault_count = db.get_vault_count()
            result.vault_scan_ok = True

            # Step 2: fetch current manual review decisions from the sheet
            # before the merge so they can be persisted to the pickle.
            review_statuses = None
            sheet_fetch_failed = False
            if review_sync_enabled:
                from eth_defi.hyperliquid.vault_review_sync import fetch_vault_review_statuses  # noqa: PLC0415

                try:
                    review_statuses = fetch_vault_review_statuses(
                        sheet_url=gs_sheet_url,
                        worksheet_name=gs_worksheet_name,
                        service_account_file=Path(gs_service_account_file).expanduser(),
                    )
                    reviewed_count = sum(1 for status in review_statuses.values() if status is not None)
                    logger.info(
                        "%s: fetched %d manual review decisions from Google Sheet (%d rows total)",
                        name,
                        reviewed_count,
                        len(review_statuses),
                    )
                except Exception as exc:
                    logger.warning(
                        "%s: failed to fetch manual review statuses from Google Sheet: %s — merge will carry forward existing pickle values and the post-merge push will be skipped",
                        name,
                        exc,
                    )
                    sheet_fetch_failed = True

            # Step 3: merge metadata + reviews into the pickle.
            merge_into_vault_database(db, vault_db_path, review_statuses=review_statuses)
            # Price merge happens in post-processing
            coverage = db.scan_coverage
            result.price_scan_ok = coverage is None or coverage.share >= HYPERCORE_MIN_SCAN_COVERAGE

            # Step 4: push the refreshed metadata back to the sheet so
            # the reviewer sees fresh TVL/APR/follower numbers.
            if review_sync_enabled:
                if sheet_fetch_failed:
                    logger.info(
                        "%s: skipping Google Sheet push (Step 2 fetch already failed; sheet is presumed unreachable)",
                        name,
                    )
                else:
                    _push_hypercore_review_sheet(
                        name=name,
                        db=db,
                        sheet_url=gs_sheet_url,
                        worksheet_name=gs_worksheet_name,
                        service_account_file=Path(gs_service_account_file).expanduser(),
                    )
        finally:
            db.close()
        if result.price_scan_ok:
            result.status = "success"
        else:
            result.status = "failed"
            result.error = f"Read {coverage.successful} of {coverage.attempted} vaults, need {HYPERCORE_MIN_SCAN_COVERAGE:.0%}"
    except Exception as e:
        logger.exception("%s scan failed", name)
        result.status = "failed"
        result.error = str(e)
        result.traceback_str = traceback.format_exc()

    result.duration = time.time() - start_time
    return result


def _push_hypercore_review_sheet(
    name: str,
    db,
    sheet_url: str,
    worksheet_name: str,
    service_account_file: Path,
) -> None:
    """Push fresh Hyperliquid vault metadata to the review Google Sheet.

    Wrapped in its own ``try/except`` so a push-side failure (write-side
    rate limit, sheet temporarily locked for editing, quota exhaustion,
    etc.) is logged as a warning instead of aborting the whole scan.
    The pickle is already durable at this point and the next run will
    retry the push.

    :param name:
        Logging label (e.g. ``"Hypercore"`` or ``"Hypercore HF"``).
    :param db:
        The Hyperliquid metrics database that already holds fresh
        metadata from the just-completed scan. Must expose
        ``get_all_vault_metadata()`` returning a DataFrame with
        ``name``, ``vault_address``, ``apr``, ``tvl``, and
        ``follower_count`` columns (both daily and HF databases do).
    :param sheet_url:
        Google Sheets URL.
    :param worksheet_name:
        Worksheet tab name.
    :param service_account_file:
        Path to the service account JSON key.
    """
    import math  # noqa: PLC0415

    from eth_defi.hyperliquid.vault_review_sync import VaultReviewRow, sync_vault_review_sheet  # noqa: PLC0415

    def _optional_float(value: object) -> float | None:
        if value is None:
            return None
        if isinstance(value, float) and math.isnan(value):
            return None
        return float(value)

    def _optional_int(value: object) -> int | None:
        if value is None:
            return None
        if isinstance(value, float) and math.isnan(value):
            return None
        return int(value)

    try:
        metadata_df = db.get_all_vault_metadata()
        review_rows = [
            VaultReviewRow(
                name=str(row["name"]),
                address=str(row["vault_address"]).lower(),
                apy_1m=_optional_float(row["apr"]),
                tvl=_optional_float(row["tvl"]),
                followers=_optional_int(row["follower_count"]),
                review_status=None,
            )
            for _, row in metadata_df.iterrows()
        ]
        sync_vault_review_sheet(
            rows=review_rows,
            sheet_url=sheet_url,
            worksheet_name=worksheet_name,
            service_account_file=service_account_file,
        )
        logger.info("%s: pushed %d vault rows to Google Sheet", name, len(review_rows))
    except Exception as exc:
        logger.warning(
            "%s: failed to push fresh metrics to Google Sheet: %s — the pickle is still up to date and the next run will retry",
            name,
            exc,
        )


def scan_hypercore_fn(
    max_workers: int,
    db_path: Path | None = None,
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
) -> ChainResult:
    """Scan Hyperliquid native (Hypercore) vaults via REST API.

    :param max_workers:
        Number of parallel workers for fetching vault details.
    :param db_path:
        Path to the Hyperliquid DuckDB file.  ``None`` uses the default.
    :param vault_db_path:
        Path to the vault database pickle.
    """
    from eth_defi.hyperliquid.constants import HYPERLIQUID_DAILY_METRICS_DATABASE

    session = create_hyperliquid_session(requests_per_second=1.0)
    return _run_hypercore_scan(
        name="Hypercore",
        scan_fn=hyperliquid_run_daily_scan,
        scan_kwargs=dict(
            session=session,
            db_path=db_path or HYPERLIQUID_DAILY_METRICS_DATABASE,
            max_workers=max_workers,
        ),
        vault_db_path=vault_db_path,
    )


def scan_hypercore_hf_fn(
    max_workers: int,
    db_path: Path | None = None,
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
    scan_interval: datetime.timedelta | None = None,
) -> ChainResult:
    """Scan Hyperliquid native vaults at high frequency with proxy support.

    Proxies only make the scan faster. It continues on a direct connection when
    they stop working, and within a time limit.

    :param max_workers:
        Number of parallel workers.
    :param db_path:
        Override for the HF DuckDB path.
    :param vault_db_path:
        Path to the VaultDatabase pickle.
    :param scan_interval:
        Override scan interval (default from constants).
    """
    from eth_defi.event_reader.webshare import load_proxy_rotator
    from eth_defi.hyperliquid.constants import HYPERLIQUID_HIGH_FREQ_METRICS_DATABASE
    from eth_defi.hyperliquid.high_freq_metrics import run_high_freq_scan

    rotator = None
    try:
        rotator = load_proxy_rotator()
    except Exception as e:
        logger.warning("Could not load Webshare proxies, scanning HyperCore directly: %s", e)

    session = create_hyperliquid_session(
        requests_per_second=1.0,
        rotator=rotator,
        # Retries inside the HTTP adapter bypass its rate limiter and obey any
        # Retry-After header, however long. post_info() retries instead.
        retries=0,
        post_info_retry_attempts=HYPERCORE_SCAN_RETRIES,
        post_info_retry_backoff_factor=HYPERCORE_SCAN_RETRY_BACKOFF,
        direct_fallback=True,
    )

    kwargs = dict(
        session=session,
        db_path=db_path or HYPERLIQUID_HIGH_FREQ_METRICS_DATABASE,
        max_workers=max_workers,
        details_time_budget=HYPERCORE_DETAILS_TIME_BUDGET,
        positions_time_budget=HYPERCORE_POSITIONS_TIME_BUDGET,
    )
    if scan_interval is not None:
        kwargs["scan_interval"] = scan_interval

    return _run_hypercore_scan(
        name="Hypercore HF",
        scan_fn=run_high_freq_scan,
        scan_kwargs=kwargs,
        vault_db_path=vault_db_path,
    )


def scan_grvt_fn(
    db_path: Path | None = None,
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
) -> ChainResult:
    """Scan GRVT native vaults via public endpoints.

    Runs the GRVT daily metrics pipeline: discovers vaults from the
    strategies page, fetches share price history from the public market
    data API, stores in DuckDB, and merges into the shared ERC-4626
    pipeline files (VaultDatabase pickle + cleaned Parquet).

    No authentication required.

    :param db_path:
        Path to the GRVT DuckDB file.  ``None`` uses the default.
    :param vault_db_path:
        Path to the vault database pickle.
    :return:
        Scan result with vault count and duration.
    """
    from eth_defi.grvt.constants import GRVT_DAILY_METRICS_DATABASE

    if db_path is None:
        db_path = GRVT_DAILY_METRICS_DATABASE

    result = ChainResult(name="GRVT", status="running")
    start_time = time.time()

    try:
        db = grvt_run_daily_scan(
            db_path=db_path,
        )

        try:
            vault_count = db.get_vault_count()
            result.vault_count = vault_count
            result.vault_scan_ok = True

            grvt_merge_vault_db(db, vault_db_path)
            # Price merge happens in post-processing after generate_cleaned_vault_datasets()
            # to avoid being overwritten by the EVM price cleaning step
            result.price_scan_ok = True
        finally:
            db.close()

        result.status = "success"

    except Exception as e:
        logger.exception("GRVT scan failed")
        result.status = "failed"
        result.error = str(e)
        result.traceback_str = traceback.format_exc()

    result.duration = time.time() - start_time
    return result


def scan_lighter_fn(
    max_workers: int,
    db_path: Path | None = None,
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
    deployment: LighterAPIConfig = LIGHTER_ETHEREUM,
) -> ChainResult:
    """Scan Lighter native pools via public endpoints.

    Runs the Lighter daily metrics pipeline: discovers pools from the
    public API, fetches share price history, stores in DuckDB, and
    merges pool metadata into the shared VaultDatabase pickle. Price rows are
    merged into the shared uncleaned Parquet later by post-processing, after
    all independently scheduled Lighter deployments have had a chance to run.

    No authentication required.

    :param max_workers:
        Number of parallel workers for fetching pool details.
    :param db_path:
        Path to the Lighter DuckDB file.  ``None`` uses the default.
    :param vault_db_path:
        Path to the vault database pickle.
    :param deployment:
        Lighter deployment to scan. Defaults to Ethereum for compatibility.
    :return:
        Scan result with vault count and duration.
    """
    if db_path is None:
        db_path = LIGHTER_DAILY_METRICS_DATABASE

    result = ChainResult(name=deployment.name, status="running")
    start_time = time.time()

    try:
        session = create_lighter_session(deployment=deployment)

        db = lighter_run_daily_scan(
            session=session,
            db_path=db_path,
            max_workers=max_workers,
        )

        try:
            vault_count = db.get_vault_count(deployment=deployment.slug)
            result.vault_count = vault_count
            result.vault_scan_ok = True

            lighter_merge_vault_db(db, vault_db_path)
            result.price_scan_ok = True
        finally:
            db.close()

        result.status = "success"

    except Exception as e:
        logger.exception("%s scan failed", deployment.name)
        result.status = "failed"
        result.error = str(e)
        result.traceback_str = traceback.format_exc()

    result.duration = time.time() - start_time
    return result


def scan_hibachi_fn(
    db_path: Path | None = None,
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
) -> ChainResult:
    """Scan Hibachi native vaults via public endpoints.

    Runs the Hibachi daily metrics pipeline: fetches vault metadata
    and share price history from the public data API, stores in DuckDB,
    and merges into the shared VaultDatabase pickle.

    No authentication required.

    :param db_path:
        Path to the Hibachi DuckDB file.  ``None`` uses the default.
    :param vault_db_path:
        Path to the vault database pickle.
    :return:
        Scan result with vault count and duration.
    """
    from eth_defi.hibachi.constants import HIBACHI_DAILY_METRICS_DATABASE

    if db_path is None:
        db_path = HIBACHI_DAILY_METRICS_DATABASE

    result = ChainResult(name="Hibachi", status="running")
    start_time = time.time()

    try:
        db = hibachi_run_daily_scan(
            db_path=db_path,
        )

        try:
            vault_count = db.get_vault_count()
            result.vault_count = vault_count
            result.vault_scan_ok = True

            hibachi_merge_vault_db(db, vault_db_path)
            result.price_scan_ok = True
        finally:
            db.close()

        result.status = "success"

    except Exception as e:
        logger.exception("Hibachi scan failed")
        result.status = "failed"
        result.error = str(e)
        result.traceback_str = traceback.format_exc()

    result.duration = time.time() - start_time
    return result


def scan_apex_fn(
    max_workers: int,
    db_path: Path | None = None,
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
) -> ChainResult:
    """Scan ApeX native vaults through the public web API.

    One invocation records a complete ranking observation, performs any
    independently due history maintenance, checkpoints DuckDB, and merges
    current metadata into the shared vault database. The ApeX database keeps
    exact source timestamps and decides history eligibility internally.

    :param max_workers:
        Number of threaded history readers.
    :param db_path:
        ApeX DuckDB path. ``None`` uses the standalone reader default.
    :param vault_db_path:
        Shared vault metadata pickle path.
    :return:
        Scan result with discovered vault and history-row counts.
    """
    result = ChainResult(name="ApeX", status="running")
    start_time = time.time()
    database: ApexMetricsDatabase | None = None
    try:
        with create_apex_session_pool(pool_maxsize=max_workers) as session_pool:
            database = ApexMetricsDatabase(db_path or APEX_METRICS_DATABASE)
            scan_result = apex_run_scan(
                session_pool,
                database,
                max_workers=max_workers,
            )
            apex_merge_vault_db(database, vault_db_path)
            result.vault_count = scan_result.selected_vaults
            result.price_rows = database.get_price_count()
            result.vault_scan_ok = True
            result.price_scan_ok = scan_result.failed_histories == 0
            if scan_result.failed_histories:
                result.error = f"{scan_result.failed_histories} ApeX vault histories failed and remain due"
        result.status = "success"
    except Exception as exc:
        logger.exception("ApeX scan failed")
        result.status = "failed"
        result.error = str(exc)
        result.traceback_str = traceback.format_exc()
    finally:
        if database is not None and database.con is not None:
            database.close()

    result.duration = time.time() - start_time
    return result


def scan_neutral_trade_fn(db_path: Path, vault_db_path: Path, max_workers: int = 2) -> ChainResult:
    """Run one bounded native source tick under the scanner's writer lock.

    Page exhaustion is pending work, while actual provider failures keep the
    scheduled item due. The source database owns its additional writer lock.

    :param db_path: Private source archive.
    :param vault_db_path: Shared metadata pickle.
    :param max_workers: Concurrent HTTP page readers.
    :return: Existing scanner dashboard result.
    """
    started = time.monotonic()
    key = os.environ.get("NEUTRAL_TRADE_API_KEY")
    if not key:
        raise ValueError("SCAN_NEUTRAL_TRADE requires NEUTRAL_TRADE_API_KEY")
    with NeutralTradeDatabase(db_path) as database:
        collected = run_neutral_trade_scan(database, key, max_workers=max_workers)
        neutral_trade_merge_metadata(database, vault_db_path)
    return ChainResult(name="Neutral Trade", status="failed" if collected.failures else "success", vault_count=collected.leads, price_rows=collected.pages, vault_scan_ok=True, price_scan_ok=not collected.failures, duration=time.monotonic() - started, error=f"{collected.failures} deferred operations" if collected.failures else None)


def scan_derive_v3_fn(db_path: Path = DERIVE_V3_MAINNET_DATABASE, vault_db_path: Path = DEFAULT_VAULT_DATABASE) -> ChainResult:
    """Scan public Derive v3 mainnet vaults and merge shared metadata.

    Always queries mainnet, regardless of the standalone scanner's network
    setting. An empty listing succeeds with zero counts and retains stored
    data. API and storage errors are reported as a failed scan result.

    :param db_path: Mainnet Derive DuckDB destination.
    :param vault_db_path: Shared vault metadata pickle.
    :return: Native scan result.
    """
    result = ChainResult(name="Derive V3", status="running")
    start_time = time.time()
    client = DeriveV3VaultClient(network="mainnet")
    try:
        result.vault_count, result.price_rows = scan_derive_v3_vaults(client, db_path)
        db = DeriveV3VaultDatabase(db_path)
        try:
            derive_merge_vault_db(db, vault_db_path)
        finally:
            db.close()
        result.vault_scan_ok = True
        result.price_scan_ok = True
        result.status = "success"
    except Exception as exc:
        logger.exception("Derive v3 mainnet scan failed")
        result.status = "failed"
        result.error = str(exc)
        result.traceback_str = traceback.format_exc()
    finally:
        client.close()
    result.duration = time.time() - start_time
    return result


def scan_core3_fn(
    core3_db_path: Path,
    max_workers: int = 8,
    fetch_sections: bool = False,
    scan_scope: str = "mapped",
) -> ChainResult:
    """Scan Core3 risk intelligence enrichment data.

    Core3 is not a vault source and does not merge into the vault
    metadata pickle or price parquet. It refreshes the DuckDB database
    consumed by ``vault-analysis-json.py`` during post-processing.

    :param core3_db_path:
        Path to the Core3 DuckDB file.
    :param max_workers:
        Number of parallel workers for Core3 project API reads.
    :param fetch_sections:
        Whether to fetch detailed Core3 section endpoints.
    :param scan_scope:
        ``"mapped"`` scans only Core3 projects used by the vault export.
        ``"all"`` scans the complete Core3 catalogue.
    :return:
        Scan result with project count and duration.
    """
    result = ChainResult(name=CORE3_PROTOCOL_NAME, status="running")
    start_time = time.time()
    db = None

    try:
        session = create_core3_session(pool_maxsize=max(32, max_workers))
        project_slugs = resolve_core3_scan_scope(scan_scope)
        db = core3_scan_projects(
            session=session,
            db_path=core3_db_path,
            max_workers=max_workers,
            fetch_sections=fetch_sections,
            project_slugs=project_slugs,
        )
        result.vault_count = db.get_project_count()
        result.vault_scan_ok = True
        result.price_scan_ok = None
        result.status = "success"
    except Exception as e:
        logger.exception("Core3 scan failed")
        result.status = "failed"
        result.error = str(e)
        result.traceback_str = traceback.format_exc()
    finally:
        if db is not None:
            db.close()

    result.duration = time.time() - start_time
    return result


def _parse_optional_date_env(name: str) -> datetime.date | None:
    """Parse an optional ``YYYY-MM-DD`` environment variable.

    :param name:
        Environment variable name.
    :return:
        Parsed date, or ``None`` when the variable is unset or empty.
    """
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return datetime.date.fromisoformat(value)


def _read_currency_quote_currencies() -> tuple[str, ...]:
    """Read currency rate quote configuration from environment variables.

    The all-chain scanner accepts prefixed ``CURRENCY_API_*`` variables so
    operators can configure this embedded fetcher without colliding with
    other pipeline scripts. It also falls back to the standalone
    ``scan-currencies`` ``QUOTE_CURRENCIES`` variable for compatibility.

    :return:
        Lower-cased quote currency tuple.
    """
    quotes_str = os.environ.get("CURRENCY_API_QUOTE_CURRENCIES") or os.environ.get("QUOTE_CURRENCIES", "")
    quotes_str = quotes_str.strip()
    if not quotes_str:
        return DEFAULT_QUOTE_CURRENCIES
    return tuple(q.strip().lower() for q in quotes_str.split(",") if q.strip())


def resolve_currency_api_database_path(data_dir: Path | None = None) -> Path:
    """Resolve the embedded currency-rate DuckDB database path.

    The all-chain scanner uses a prefixed path variable to avoid
    collisions with other scripts that already consume ``DB_PATH``.
    Without an override the database is colocated with the vault pipeline
    files, making backups and deployment volumes predictable.

    :param data_dir:
        Pipeline data directory. ``None`` falls back to the standalone
        currency API default path.
    :return:
        Path from ``CURRENCY_API_DB_PATH`` or ``CURRENCY_API_DATABASE_PATH``,
        then ``data_dir / "exchange-rates.duckdb"``, then the standalone
        default.
    """
    path = os.environ.get("CURRENCY_API_DB_PATH") or os.environ.get("CURRENCY_API_DATABASE_PATH")
    if path:
        return Path(path).expanduser()
    if data_dir is not None:
        return data_dir / "exchange-rates.duckdb"
    return CURRENCY_API_DATABASE


def scan_currency_rates_fn(
    db_path: Path,
    max_workers: int = 8,
) -> ChainResult:
    """Scan daily currency exchange rates.

    This is a best-effort auxiliary data fetch for the vault pipeline.
    Failures are logged and intentionally downgraded to a successful
    :class:`ChainResult` so an exchange-rate source outage does not stop
    vault discovery, price scanning, or post-processing.

    Environment variables mirror
    :py:mod:`eth_defi.currency_api.cli`, with ``CURRENCY_API_*`` aliases
    preferred by this embedded scanner:

    - ``CURRENCY_API_BASE_CURRENCY`` / ``BASE_CURRENCY``
    - ``CURRENCY_API_QUOTE_CURRENCIES`` / ``QUOTE_CURRENCIES``
    - ``CURRENCY_API_START_DATE`` / ``START_DATE``
    - ``CURRENCY_API_END_DATE`` / ``END_DATE``
    - ``CURRENCY_API_REFETCH_TAIL_DAYS`` / ``REFETCH_TAIL_DAYS``
    - ``CURRENCY_API_UNAVAILABLE_GRACE_DAYS`` / ``UNAVAILABLE_GRACE_DAYS``
    - ``CURRENCY_API_MAX_TRANSIENT_ATTEMPTS`` / ``MAX_TRANSIENT_ATTEMPTS``
    - ``CURRENCY_API_SOURCE`` / ``SOURCE``

    :param db_path:
        DuckDB path for exchange rates.
    :param max_workers:
        Number of threaded date fetchers.
    :return:
        Successful result even when the underlying fetcher fails.
    """
    result = ChainResult(name=CURRENCY_RATES_PROTOCOL_NAME, status="running")
    start_time = time.time()

    def _get_env(name: str, fallback_name: str, default: str) -> str:
        return os.environ.get(name) or os.environ.get(fallback_name, default)

    db = None

    try:
        scan_result = currency_run_incremental_scan(
            db_path=db_path,
            base_currency=_get_env("CURRENCY_API_BASE_CURRENCY", "BASE_CURRENCY", DEFAULT_BASE_CURRENCY).strip().lower(),
            quote_currencies=_read_currency_quote_currencies(),
            start_date=_parse_optional_date_env("CURRENCY_API_START_DATE") or _parse_optional_date_env("START_DATE"),
            end_date=_parse_optional_date_env("CURRENCY_API_END_DATE") or _parse_optional_date_env("END_DATE"),
            source=_get_env("CURRENCY_API_SOURCE", "SOURCE", SOURCE_NAME).strip(),
            max_workers=max_workers,
            refetch_tail_days=int(_get_env("CURRENCY_API_REFETCH_TAIL_DAYS", "REFETCH_TAIL_DAYS", "3")),
            unavailable_grace_days=int(_get_env("CURRENCY_API_UNAVAILABLE_GRACE_DAYS", "UNAVAILABLE_GRACE_DAYS", "2")),
            max_transient_attempts=int(_get_env("CURRENCY_API_MAX_TRANSIENT_ATTEMPTS", "MAX_TRANSIENT_ATTEMPTS", "5")),
        )
        db = scan_result.db
        result.vault_scan_ok = True
        result.price_scan_ok = None
        result.price_rows = scan_result.rows_upserted

        logger.info(
            "CurrencyRates: fetched %d dates, upserted %d rows, unavailable dates=%d, transient failures=%d",
            scan_result.dates_requested,
            scan_result.rows_upserted,
            scan_result.dates_unavailable,
            scan_result.transient_failures,
        )
        if scan_result.transient_failures:
            logger.warning(
                "CurrencyRates: %d dates failed transiently; ignoring in the vault pipeline and retrying on the next 24h cycle",
                scan_result.transient_failures,
            )
            result.error = f"{scan_result.transient_failures} transient currency rate failures ignored"
        result.status = "success"
    except Exception as e:
        logger.warning(
            "CurrencyRates: scan failed and will be ignored by the vault pipeline: %s",
            e,
            exc_info=True,
        )
        result.status = "success"
        result.vault_scan_ok = True
        result.price_scan_ok = None
        result.error = f"ignored failure: {e}"
        result.traceback_str = traceback.format_exc()
    finally:
        if db is not None:
            db.close()

    result.duration = time.time() - start_time
    return result


def _load_last_timestamps(
    uncleaned_price_path: Path | None = None,
) -> dict[str, str]:
    """Load the last data timestamp per chain from the uncleaned parquet.

    Reads only the ``chain`` and ``timestamp`` columns for efficiency, plus
    ``address`` for the shared Lighter chain.

    :param uncleaned_price_path:
        Path to the uncleaned parquet.  ``None`` uses the default.
    :return:
        Mapping of chain name to formatted date string (YYYY-MM-DD HH:MM).
        Lighter deployments are additionally keyed by their dashboard names.
    """
    path = uncleaned_price_path or DEFAULT_UNCLEANED_PRICE_DATABASE
    if not path.exists():
        return {}

    try:
        table = pq.read_table(path, columns=["chain", "timestamp"])
        if table.num_rows == 0:
            return {}

        grouped = table.select(["chain", "timestamp"]).group_by("chain").aggregate([("timestamp", "max")])
        result = {}
        for row in grouped.to_pylist():
            chain_id = row["chain"]
            timestamp = row["timestamp_max"]
            try:
                name = get_chain_name(int(chain_id))
            except (KeyError, ValueError):
                name = str(chain_id)
            # Use lowercase keys so dashboard lookup is case-insensitive
            result[name.lower()] = timestamp.strftime("%Y-%m-%d %H:%M")

    except (OSError, ValueError, pa.ArrowException) as e:
        logger.warning("Could not read last timestamps from parquet: %s", e)
        return {}

    # Lighter deployments share one synthetic chain but have one dashboard
    # row each, so split that chain's rows by synthetic address prefix.
    # A failure here must not blank the other chains' timestamps.
    try:
        lighter_chain_ids = sorted({deployment.chain_id for deployment in LIGHTER_DEPLOYMENTS})
        lighter_table = pq.read_table(path, columns=["address", "timestamp"], filters=[("chain", "in", lighter_chain_ids)])
        for deployment in LIGHTER_DEPLOYMENTS:
            mask = pc.match_substring_regex(lighter_table["address"], deployment.pool_address_pattern)
            timestamp = pc.max(pc.filter(lighter_table["timestamp"], mask)).as_py()
            if timestamp is not None:
                result[deployment.name.lower()] = timestamp.strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, pa.ArrowException) as e:
        logger.warning("Could not read Lighter last timestamps from parquet: %s", e)
    return result


def _append_result_error(result: ChainResult, error: str, traceback_str: str | None = None) -> None:
    """Append an error message to a dashboard result.

    Settlement scanning is a secondary per-chain scan. It should not get
    its own dashboard row, so failures are attached to the nearest normal
    scan result and shown in the existing error column.

    :param result:
        Existing dashboard result to update.
    :param error:
        Error message to append.
    :param traceback_str:
        Optional traceback to append to the result traceback.
    """
    if result.error:
        result.error = f"{result.error}; {error}"
    else:
        result.error = error

    if traceback_str:
        if result.traceback_str:
            result.traceback_str = f"{result.traceback_str}\n\n{traceback_str}"
        else:
            result.traceback_str = traceback_str


def print_dashboard(
    results: dict[str, ChainResult],
    display_order: list[str] | None = None,
    uncleaned_price_path: Path | None = None,
) -> None:
    """Print console dashboard showing scan progress.

    :param results: Dictionary mapping chain name to result
    :param display_order: Optional list of chain names specifying display order
    :param uncleaned_price_path: Path to the uncleaned parquet for timestamps
    """
    # Chain timestamps need only two Arrow columns, plus addresses for the
    # shared Lighter chain. Protocol freshness is resolved once per tick and
    # stored on ``ChainResult`` to avoid materialising every address on each
    # dashboard redraw.
    last_timestamps = _load_last_timestamps(uncleaned_price_path)

    # Clear screen (simple approach)
    print("\n" * 3)

    lines = []
    lines.append("=" * 123)
    lines.append(" " * 40 + "Chain Scan Progress")
    lines.append("=" * 123)
    lines.append(f"{'Chain':<15} {'Status':<10} {'Cycle':<8} {'Vaults':<8} {'New':<6} {'Blocks':<22} {'Duration':<10} {'Retry':<5} {'Last data':<18}")
    lines.append("-" * 123)

    # Use display_order if provided, otherwise use dict order
    if display_order:
        ordered_results = [results[name] for name in display_order if name in results]
    else:
        ordered_results = list(results.values())

    for result in ordered_results:
        # Format fields
        status = result.status
        cycle = result.cycle_interval or "-"
        vaults = f"{result.vault_count:,}" if result.vault_count is not None else "-"
        new = f"{result.new_vaults}" if result.new_vaults is not None else "-"

        if result.start_block is not None and result.end_block is not None:
            blocks = f"{result.start_block:,} -> {result.end_block:,}"
        else:
            blocks = "-"

        duration = f"{result.duration:.1f}s" if result.duration is not None else "-"
        retry = str(result.retry_attempt)
        last_data = result.latest_data_timestamp[:16].replace("T", " ") if result.latest_data_timestamp else last_timestamps.get(result.name.lower(), "-")

        line = f"{result.name:<15} {status:<10} {cycle:<8} {vaults:<8} {new:<6} {blocks:<22} {duration:<10} {retry:<5} {last_data:<18}"
        if result.status == "not due" and result.next_due_in_hours is not None:
            line += f"  due in {result.next_due_in_hours:.1f}h"
        if result.error:
            # Truncate long error messages to fit the dashboard
            error_msg = result.error[:40]
            line += f"  {error_msg}"
        elif result.warning:
            line += f"  WARNING: {result.warning}"
        lines.append(line)

    # Summary
    lines.append("-" * 123)
    success_count = sum(1 for r in results.values() if r.status == "success")
    failed_count = sum(1 for r in results.values() if r.status == "failed")
    pending_count = sum(1 for r in results.values() if r.status == "pending")
    running_count = sum(1 for r in results.values() if r.status == "running")
    skipped_count = sum(1 for r in results.values() if r.status == "skipped")
    disabled_count = sum(1 for r in results.values() if r.status == "disabled")
    not_due_count = sum(1 for r in results.values() if r.status == "not due")

    summary = f"Summary: {success_count} success, {failed_count} failed, {pending_count} pending, {running_count} running, {skipped_count} skipped"
    if not_due_count:
        summary += f", {not_due_count} not due"
    if disabled_count:
        summary += f", {disabled_count} disabled"
    lines.append(summary)
    lines.append("=" * 123)

    # Print to console and log at info level
    dashboard = "\n".join(lines)
    print(dashboard)
    logger.info(dashboard)

    # Print full error messages below the dashboard. The table is printed
    # after every chain, so reasons for disabled or skipped chains stay at
    # INFO; a skip is warned about once where it is decided.
    error_results = [r for r in ordered_results if r.error]
    for r in error_results:
        if r.status == "failed":
            logger.error("%s: %s", r.name, r.error)
        else:
            logger.info("%s: %s", r.name, r.error)


def backup_pipeline_files(backup_files: list[Path] | None = None, backup_dir: Path | None = None):
    """Back up critical pipeline files before scanning.

    Creates daily backups of the uncleaned parquet, reader state, and vault
    database in ``~/.tradingstrategy/backups/YYYY-MM-DD/``. Only one backup
    per calendar day is kept (the first run of the day wins). Backups older
    than :py:data:`BACKUP_RETENTION_DAYS` are purged.

    :param backup_files:
        List of files to back up.  ``None`` uses default production paths.
    :param backup_dir:
        Directory for daily backup subdirectories.  ``None`` uses
        ``~/.tradingstrategy/backups``.
    """
    import shutil

    from eth_defi.grvt.constants import GRVT_DAILY_METRICS_DATABASE
    from eth_defi.hyperliquid.constants import HYPERLIQUID_DAILY_METRICS_DATABASE
    from eth_defi.lighter.constants import LIGHTER_DAILY_METRICS_DATABASE

    if backup_files is None:
        backup_files = [
            DEFAULT_UNCLEANED_PRICE_DATABASE,
            DEFAULT_READER_STATE_DATABASE,
            DEFAULT_VAULT_DATABASE,
            get_gmx_historical_context_path(),
            HYPERLIQUID_DAILY_METRICS_DATABASE,
            GRVT_DAILY_METRICS_DATABASE,
            LIGHTER_DAILY_METRICS_DATABASE,
            HIBACHI_DAILY_METRICS_DATABASE,
            DERIVE_V3_MAINNET_DATABASE,
        ]

    if backup_dir is None:
        backup_dir = Path("~/.tradingstrategy/backups").expanduser()

    today = datetime.date.today().isoformat()
    daily_dir = backup_dir / today

    if daily_dir.exists():
        logger.info("Backup already exists for today: %s", daily_dir)
    else:
        daily_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        for src in backup_files:
            if src.exists():
                if src.name == VAULT_SETTLEMENT_DATABASE_FILENAME:
                    checkpoint_vault_settlement_database_if_exists(src)
                dst = daily_dir / src.name
                shutil.copy2(src, dst)
                size_mb = dst.stat().st_size / (1024 * 1024)
                logger.info("Backed up %s (%.1f MB)", dst, size_mb)
                copied += 1
        if copied == 0:
            logger.warning("No pipeline files found to back up")
        else:
            logger.info("Backed up %d files to %s", copied, daily_dir)

    # Purge old backups
    if backup_dir.exists():
        cutoff = datetime.date.today() - datetime.timedelta(days=BACKUP_RETENTION_DAYS)
        for entry in sorted(backup_dir.iterdir()):
            if not entry.is_dir():
                continue
            try:
                entry_date = datetime.date.fromisoformat(entry.name)
            except ValueError:
                continue
            if entry_date < cutoff:
                shutil.rmtree(entry)
                logger.info("Purged old backup: %s", entry)


def refresh_withdrawal_capacity_for_chains(chains: list[ChainConfig], vault_db_path: Path, *, max_workers: int, database: VaultDatabase | None = None) -> int:
    """Refresh local observations without triggering the publication pipeline.

    Both completed scan ticks and idle loop ticks call this under the pipeline
    writer lock. Only normal scan ticks proceed to post-processing and uploads.
    A supplied catalogue is reused and updated in place, without reading disk.
    It must reflect completed metadata writers: persisting a stale snapshot
    would overwrite their updates when the whole catalogue is replaced.

    :param chains: All configured chains, independent of discovery due times.
    :param vault_db_path: Catalogue persistence path; no price or export files are touched.
    :param max_workers: Scanner concurrency, capped at four capacity RPC workers.
    :param database: Optional fresh, complete catalogue loaded under the writer lock after
        metadata workers join. If omitted, load the current catalogue once.
    :return: Number of observations refreshed across successful chains.
    """
    try:
        if database is None:
            if not vault_db_path.exists():
                return 0
            database = VaultDatabase.read(vault_db_path)
        now = native_datetime_utc_now()
        limit = int(os.environ.get("WITHDRAWAL_CAPACITY_MAX_VAULTS_PER_CHAIN") or "100")
        due = select_due_capacity_vaults(database, now=now, max_vaults_per_chain=limit)
    except Exception as error:
        # Optional scheduling and catalogue reads must not stop publication.
        logger.error("Withdrawal capacity selection failed (%s)", type(error).__name__)
        return 0
    refreshed = 0
    for config in chains:
        chain_id = get_chain_id_by_name(config.name)
        targets = due.get(chain_id, [])
        if not targets:
            continue
        rpc = os.environ.get(config.env_var)
        if rpc:
            try:
                refreshed += refresh_withdrawal_capacity(create_multi_provider_web3(rpc), vault_db_path, max_workers=min(max_workers, 4), now=now, database=database, targets=targets)
            except Exception as error:
                # Optional observations must not suppress other chains or exports.
                logger.error("Withdrawal capacity refresh failed for %s (%s)", config.name, type(error).__name__)
    return refreshed


def run_scan_tick(
    chains: list[ChainConfig],
    active_protocols: list[str],
    scan_prices: bool,
    scan_hypercore: bool,
    scan_grvt: bool,
    scan_lighter: bool,
    scan_hibachi: bool,
    scan_apex: bool,
    scan_core3: bool,
    scan_currency_rates: bool,
    max_workers: int,
    core3_max_workers: int,
    currency_api_max_workers: int,
    frequency: str,
    retry_count: int,
    skip_post_processing: bool,
    skip_cleaning: bool,
    skip_top_vaults: bool,
    skip_sparklines: bool,
    skip_metadata: bool,
    skip_data: bool,
    skip_samples: bool,
    vault_db_path: Path,
    uncleaned_price_path: Path,
    reader_state_path: Path,
    hyperliquid_db_path: Path,
    hyperliquid_hf_db_path: Path,
    grvt_db_path: Path,
    lighter_db_path: Path,
    hibachi_db_path: Path,
    apex_db_path: Path,
    bkp_files: list[Path],
    bkp_dir: Path,
    scan_derive_v3: bool = False,
    scan_neutral_trade: bool = False,
    derive_v3_db_path: Path | None = None,
    neutral_trade_db_path: Path | None = None,
    cleaned_price_path: Path | None = None,
    excluded_chains: list[str] | None = None,
    hypercore_mode: str = "daily",
    not_due_items: dict[str, float] | None = None,
    capacity_chains: list[ChainConfig] | None = None,
    cycle_intervals: dict[str, str] | None = None,
    on_item_success: Callable[[str], None] | None = None,
    core3_db_path: Path | None = None,
    core3_fetch_sections: bool = False,
    core3_scan_scope: str = "mapped",
    hypersync_concurrency: int | None = None,
    feed_db_path: Path | None = None,
    currency_api_db_path: Path | None = None,
    settlement_db_path: Path | None = None,
    scan_vault_settlements: bool = True,
    settlement_start_block: int | None = None,
    settlement_end_block: int | None = None,
    rpc_tracking_database_path: Path | None = None,
    tokenised_fund_scanners: tuple[TokenisedFundPriceScanSpec, ...] = (),
    tokenised_fund_max_workers: int = 8,
    tokenised_fund_scheduling_enabled: bool = False,
    tokenised_fund_enabled_chain_ids: frozenset[int] = frozenset(),
    disabled_items: dict[str, str] | None = None,
    historical_context_path: Path | None = None,
    *,
    incremental_post_processing: bool = True,
    incremental_cleaning: bool = True,
    publication_retry: bool = False,
    lead_discovery_state_timeout: datetime.timedelta = DEFAULT_LEAD_DISCOVERY_STATE_TIMEOUT,
    force_lead_discovery: bool = False,
    price_scan_state_path: Path | None = None,
    on_price_scan_success: Callable[[str], None] | None = None,
) -> dict[str, ChainResult]:
    """Scan the scheduled chains and native protocols, then publish their data.

    After the top-vaults upload succeeds,
    :func:`~eth_defi.vault.cost_worker.simulate_published_vault_costs` measures
    due vaults for the next export. The result dictionary covers collectors
    that ran during this tick.

    :param on_item_success:
        Optional callback invoked after each successful chain or protocol
        data fetch.  Used to persist cycle state incrementally so that
        an interrupted scan does not re-fetch already-completed items on
        restart.  Not related to post-processing — post-processing always
        runs after all data fetches complete.
    :param on_price_scan_success:
        Optional callback invoked only after a successful price scan. This is
        separate from generic cycle state so metadata-only scans cannot advance
        price freshness in the published manifest.
    :param price_scan_state_path:
        Optional price-only provenance path passed to post-processing.

    :param core3_db_path:
        Path to the Core3 risk intelligence DuckDB. Forwarded to
        :py:func:`~eth_defi.vault.post_processing.run_post_processing`.

    :param core3_fetch_sections:
        Whether Core3 should fetch section detail endpoints.

    :param core3_scan_scope:
        ``"mapped"`` limits Core3 API detail and history calls to projects
        used by the vault export. ``"all"`` refreshes the complete catalogue.
    :param historical_context_path:
        Shared contextual-reader DuckDB used by GMX price scans.

    :param feed_db_path:
        Path to the vault post feed DuckDB used to enrich the top-vaults
        JSON with curator metadata and recent feed entries. Forwarded to
        :py:func:`~eth_defi.vault.post_processing.run_post_processing`.

    :param currency_api_db_path:
        Path to the currency API exchange-rate DuckDB.

    :param settlement_db_path:
        Path to the generic vault settlement DuckDB.

    :param scan_vault_settlements:
        Whether to populate the generic settlement DuckDB before price
        cleaning. The cleaner later annotates the cleaned price frame from
        this DuckDB, leaving the raw price parquet settlement-free.

    :param settlement_start_block:
        Optional inclusive forced start block for settlement backfills.

    :param settlement_end_block:
        Optional inclusive forced end block for settlement backfills.

    :param rpc_tracking_database_path:
        Shared JSON-RPC accounting DuckDB path. Defaults to
        :func:`eth_defi.provider.rpcdb.resolve_rpc_tracking_database_path`.

    :param lead_discovery_state_timeout:
        Maximum age of a successful incremental lead and metadata refresh
        before cache expiry.

    :param force_lead_discovery:
        Bypass a valid lead-discovery cache in this tick.
    :param incremental_post_processing:
        Reuse verified native publication state and retain work across restarts.
    :param incremental_cleaning:
        Reuse cleaned histories when incremental post-processing is enabled.
    :param publication_retry: Resume an interrupted tick with no collectors due.
    """
    timings = ScanTimings()
    pending_publication = vault_db_path.parent / "post-processing-pending.json"
    if incremental_post_processing:
        # Mark before collection so a crash after any producer commits can
        # resume publication even when every collector is already up to date.
        previous = read_publication_state(pending_publication)
        pending = {"since": previous.get("since", time.time()), "attempts": previous.get("attempts", 0) + 1}
        write_publication_state(pending_publication, pending)
    # Back up critical pipeline files before any scanning
    rpc_tracking_database_path = rpc_tracking_database_path or resolve_rpc_tracking_database_path()
    backup_pipeline_files(backup_files=[*bkp_files, rpc_tracking_database_path], backup_dir=bkp_dir)

    rpc_usage_database: RPCUsageDatabase | None = None
    rpc_cycle_started = native_datetime_utc_now().date()
    rpc_cycle_number: int | None = None
    if chains:
        try:
            rpc_usage_database = RPCUsageDatabase(rpc_tracking_database_path)
            rpc_cycle_number = rpc_usage_database.allocate_cycle()
            logger.info("Tracking JSON-RPC usage in %s, cycle %d", rpc_tracking_database_path, rpc_cycle_number)
        except (duckdb.Error, OSError):
            logger.exception("Could not open JSON-RPC usage database %s; continuing without accounting", rpc_tracking_database_path)
            rpc_usage_database = None

    def display_rpc_report(result: ChainResult) -> None:
        """Display accounting without failing an otherwise completed scan."""

        if rpc_usage_database is None or rpc_cycle_number is None or result.chain_id is None:
            return
        try:
            rpc_report = format_rpc_usage_report(rpc_usage_database, result.chain_id, rpc_cycle_started, rpc_cycle_number)
            print(rpc_report)
            logger.info("%s", rpc_report)
        except (duckdb.Error, RuntimeError):
            logger.exception("Could not display JSON-RPC usage for chain %s", result.chain_id)

    results: dict[str, ChainResult] = {}
    _ci = cycle_intervals or {}
    excluded_price_specs = frozenset(load_tokenised_fund_target_specs(vault_db_path, tokenised_fund_scanners)) if tokenised_fund_scheduling_enabled else frozenset()
    settlement_vault_db: VaultDatabase | None = None

    def record_chain_success(chain: ChainConfig, result: ChainResult) -> None:
        """Record the completed discovery pass before advancing the chain schedule so a restart can publish it."""
        chain_id = result.chain_id or get_chain_id_by_name(chain.name)
        if chain_id is not None and chain.scan_vaults and result.vault_scan_ok:
            # Inventories follow catalogue refreshes. A cache hit only seeds a
            # missing first inventory so a new deployment or chain is measured
            # without waiting for its lead discovery cache to expire.
            cache_hit = result.lead_discovery_cache_hit is True
            try:
                recorded = record_refresh(vault_db_path.parent, chain_id, only_if_missing=cache_hit)
            except (OSError, sqlite3.Error):
                # Cost estimation must not interrupt scanner bookkeeping.
                logger.exception("Cost inventory not recorded for %s: store error", chain.name)
            else:
                if not cache_hit:
                    logger.info("Cost inventory recorded for %s: catalogue refreshed", chain.name)
                elif recorded:
                    logger.info("Cost inventory recorded for %s: first inventory seeded on lead discovery cache hit", chain.name)
                else:
                    logger.info("Cost inventory not refreshed for %s: lead discovery cache hit", chain.name)
        if on_item_success:
            on_item_success(chain.name)
        if scan_prices and result.price_scan_ok and on_price_scan_success and chain_id is not None:
            on_price_scan_success(str(chain_id))
        update_chain_settlement_result(chain, chain_result=result)

    def update_chain_settlement_result(
        chain: ChainConfig,
        chain_result: ChainResult | None = None,
        skip_reason: str | None = None,
    ) -> None:
        """Attach one chain's settlement scan outcome to its dashboard row."""
        nonlocal settlement_vault_db

        if not scan_vault_settlements or skip_post_processing:
            return

        dashboard_result = results[chain.name]
        if skip_reason is not None:
            logger.info("%s: settlement scan skipped: %s", chain.name, skip_reason)
            return

        assert chain_result is not None, "Settlement scan needs a successful chain result"
        if chain_result.chain_id is None or chain_result.rpc_url is None or chain_result.end_block is None:
            _append_result_error(
                dashboard_result,
                f"Settlement scan skipped because {chain.name} scan did not report chain id, RPC URL or end block",
            )
            return

        if chain_result.new_vaults:
            settlement_vault_db = None
        if settlement_vault_db is None:
            settlement_vault_db = VaultDatabase.read(vault_db_path)

        settlement_result = scan_chain_vault_settlements(
            chain=chain,
            vault_db=settlement_vault_db,
            chain_id=chain_result.chain_id,
            rpc_url=chain_result.rpc_url,
            end_block=chain_result.end_block,
            settlement_db_path=settlement_db_path,
            settlement_start_block=settlement_start_block,
            settlement_end_block=settlement_end_block,
        )
        if settlement_result.error:
            _append_result_error(
                dashboard_result,
                f"Settlement scan failed: {settlement_result.error}",
                settlement_result.traceback_str,
            )

    # Initialise results for all items in this tick
    for c in chains:
        results[c.name] = ChainResult(name=c.name, status="pending", retry_attempt=0, cycle_interval=_ci.get(c.name))
    for proto in active_protocols:
        results[proto] = ChainResult(name=proto, status="pending", cycle_interval=_ci.get(proto))

    # Show items not due in this cycle (dict maps name -> hours remaining)
    for name, hours_left in (not_due_items or {}).items():
        results[name] = ChainResult(name=name, status="not due", cycle_interval=_ci.get(name), next_due_in_hours=hours_left)

    # Show excluded chains as "disabled" on the dashboard
    for name in excluded_chains or []:
        results[name] = ChainResult(name=name, status="disabled", cycle_interval=_ci.get(name))
    for name, reason in (disabled_items or {}).items():
        results[name] = ChainResult(name=name, status="disabled", cycle_interval=_ci.get(name), error=reason)

    if tokenised_fund_scheduling_enabled:
        try:
            protocol_timestamps = load_tokenised_fund_last_timestamps(uncleaned_price_path, vault_db_path)
        except (OSError, ValueError, EOFError, pickle.UnpicklingError, pa.ArrowException) as exc:
            logger.warning("Could not read initial tokenised-fund dashboard timestamps: %s", exc)
        else:
            for name, timestamp in protocol_timestamps.items():
                if name in results:
                    results[name].latest_data_timestamp = timestamp

    display_order = [c.name for c in chains] + active_protocols + list((not_due_items or {}).keys()) + (excluded_chains or []) + list((disabled_items or {}).keys())
    print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    # First pass - scan EVM chains
    timings.finish("setup_and_backup")
    if chains:
        logger.info("Scanning %d EVM chains", len(chains))
    for chain in chains:
        try:
            results[chain.name] = scan_chain(
                chain,
                scan_prices,
                max_workers,
                frequency,
                0,
                vault_db_path=vault_db_path,
                uncleaned_price_path=uncleaned_price_path,
                reader_state_path=reader_state_path,
                historical_context_path=historical_context_path,
                hypersync_concurrency=hypersync_concurrency,
                rpc_usage_database=rpc_usage_database,
                rpc_cycle_started=rpc_cycle_started,
                rpc_cycle_number=rpc_cycle_number,
                excluded_price_specs=excluded_price_specs,
                lead_discovery_state_timeout=lead_discovery_state_timeout,
                force_lead_discovery=force_lead_discovery,
            )
        except Exception as e:
            logger.exception("Chain %s crashed with unhandled exception", chain.name)
            results[chain.name] = ChainResult(
                name=chain.name,
                status="failed",
                error=str(e),
                traceback_str=traceback.format_exc(),
                retry_attempt=0,
                error_category=classify_rpc_scan_failure(e),
            )
            try:
                record_chain_backoff(vault_db_path.parent / "rpc-chain-backoff.json", chain.name, results[chain.name].error_category)
            except (ValueError, OSError):
                logger.exception("Cannot persist chain backoff for %s; existing sidecar is preserved", chain.name)

        r = results[chain.name]
        if r.status == "success":
            logger.info(
                "%s: SUCCESS - blocks %s-%s, %d vaults (%d new), %d price rows",
                chain.name,
                r.start_block or "?",
                r.end_block or "?",
                r.vault_count or 0,
                r.new_vaults or 0,
                r.price_rows or 0,
            )
            record_chain_success(chain, r)
        elif r.status == "failed":
            logger.error("%s: FAILED - %s", chain.name, r.error)
            update_chain_settlement_result(chain, skip_reason=f"Skipped because {chain.name} scan failed")
        elif r.status == "skipped":
            logger.warning("%s: SKIPPED - %s", chain.name, r.error)
            update_chain_settlement_result(chain, skip_reason=f"Skipped because {chain.name} scan was skipped")
        display_rpc_report(r)
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    # Native protocol scans
    timings.finish("evm_and_settlements")
    if scan_hypercore and "Hypercore" in active_protocols:
        if hypercore_mode == "high_freq":
            logger.info("Scanning Hypercore (Hyperliquid HF mode)")
            try:
                results["Hypercore"] = scan_hypercore_hf_fn(max_workers, db_path=hyperliquid_hf_db_path, vault_db_path=vault_db_path)
            except Exception as e:
                logger.exception("Hypercore HF scan crashed with unhandled exception")
                results["Hypercore"] = ChainResult(name="Hypercore", status="failed", error=str(e), traceback_str=traceback.format_exc())
        else:
            logger.info("Scanning Hypercore (Hyperliquid native vaults)")
            try:
                results["Hypercore"] = scan_hypercore_fn(max_workers, db_path=hyperliquid_db_path, vault_db_path=vault_db_path)
            except Exception as e:
                logger.exception("Hypercore scan crashed with unhandled exception")
                results["Hypercore"] = ChainResult(name="Hypercore", status="failed", error=str(e), traceback_str=traceback.format_exc())
        r = results["Hypercore"]
        if r.status == "success":
            logger.info("Hypercore: SUCCESS - %d vaults", r.vault_count or 0)
            # Save cycle state for data fetching progress — not related to post-processing
            if on_item_success:
                on_item_success("Hypercore")
            if r.price_scan_ok and on_price_scan_success:
                on_price_scan_success(str(get_chain_id_by_name("Hypercore")))
        elif r.status == "failed":
            logger.error("Hypercore: FAILED - %s", r.error)
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    if scan_grvt and "GRVT" in active_protocols:
        logger.info("Scanning GRVT (native vaults)")
        try:
            results["GRVT"] = scan_grvt_fn(db_path=grvt_db_path, vault_db_path=vault_db_path)
        except Exception as e:
            logger.exception("GRVT scan crashed with unhandled exception")
            results["GRVT"] = ChainResult(name="GRVT", status="failed", error=str(e), traceback_str=traceback.format_exc())
        r = results["GRVT"]
        if r.status == "success":
            logger.info("GRVT: SUCCESS - %d vaults", r.vault_count or 0)
            # Save cycle state for data fetching progress — not related to post-processing
            if on_item_success:
                on_item_success("GRVT")
        elif r.status == "failed":
            logger.error("GRVT: FAILED - %s", r.error)
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    if scan_lighter:
        for deployment in LIGHTER_DEPLOYMENTS:
            if deployment.name not in active_protocols:
                continue
            logger.info("Scanning %s (native pools)", deployment.name)
            try:
                results[deployment.name] = scan_lighter_fn(
                    max_workers,
                    db_path=lighter_db_path,
                    vault_db_path=vault_db_path,
                    deployment=deployment,
                )
            except Exception as e:
                logger.exception("%s scan crashed with unhandled exception", deployment.name)
                results[deployment.name] = ChainResult(
                    name=deployment.name,
                    status="failed",
                    error=str(e),
                    traceback_str=traceback.format_exc(),
                )
            result = results[deployment.name]
            if result.status == "success":
                logger.info("%s: SUCCESS - %d pools", deployment.name, result.vault_count or 0)
                if on_item_success:
                    on_item_success(deployment.name)
            elif result.status == "failed":
                logger.error("%s: FAILED - %s", deployment.name, result.error)
            print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    if scan_hibachi and "Hibachi" in active_protocols:
        logger.info("Scanning Hibachi (native vaults)")
        try:
            results["Hibachi"] = scan_hibachi_fn(db_path=hibachi_db_path, vault_db_path=vault_db_path)
        except Exception as e:
            logger.exception("Hibachi scan crashed with unhandled exception")
            results["Hibachi"] = ChainResult(name="Hibachi", status="failed", error=str(e), traceback_str=traceback.format_exc())
        r = results["Hibachi"]
        if r.status == "success":
            logger.info("Hibachi: SUCCESS - %d vaults", r.vault_count or 0)
            if on_item_success:
                on_item_success("Hibachi")
        elif r.status == "failed":
            logger.error("Hibachi: FAILED - %s", r.error)
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    if scan_apex and "ApeX" in active_protocols:
        logger.info("Scanning ApeX (native vaults)")
        try:
            results["ApeX"] = scan_apex_fn(
                max_workers,
                db_path=apex_db_path,
                vault_db_path=vault_db_path,
            )
        except Exception as exc:
            logger.exception("ApeX scan crashed with unhandled exception")
            results["ApeX"] = ChainResult(
                name="ApeX",
                status="failed",
                error=str(exc),
                traceback_str=traceback.format_exc(),
            )
        apex_result = results["ApeX"]
        if apex_result.status == "success":
            logger.info("ApeX: SUCCESS - %d vaults", apex_result.vault_count or 0)
            if on_item_success:
                on_item_success("ApeX")
        elif apex_result.status == "failed":
            logger.error("ApeX: FAILED - %s", apex_result.error)
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    if scan_neutral_trade and "Neutral Trade" in active_protocols:
        try:
            results["Neutral Trade"] = scan_neutral_trade_fn(neutral_trade_db_path or NEUTRAL_TRADE_DATABASE, vault_db_path, min(max_workers, 2))
        except Exception as exc:
            logger.exception("Neutral Trade source failed")
            results["Neutral Trade"] = ChainResult(name="Neutral Trade", status="failed", error=str(exc), traceback_str=traceback.format_exc())
        if results["Neutral Trade"].status == "success" and on_item_success:
            on_item_success("Neutral Trade")
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    if scan_derive_v3 and "Derive V3" in active_protocols:
        logger.info("Scanning Derive v3 mainnet native vaults")
        results["Derive V3"] = scan_derive_v3_fn(
            db_path=derive_v3_db_path or DERIVE_V3_MAINNET_DATABASE,
            vault_db_path=vault_db_path,
        )
        derive_result = results["Derive V3"]
        if derive_result.status == "success" and on_item_success:
            on_item_success("Derive V3")
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    if scan_core3 and CORE3_PROTOCOL_NAME in active_protocols:
        logger.info("Scanning Core3 (risk intelligence enrichment)")
        results[CORE3_PROTOCOL_NAME] = scan_core3_fn(
            core3_db_path=core3_db_path or resolve_core3_database_path(),
            max_workers=core3_max_workers,
            fetch_sections=core3_fetch_sections,
            scan_scope=core3_scan_scope,
        )
        r = results[CORE3_PROTOCOL_NAME]
        if r.status == "success":
            logger.info("Core3: SUCCESS - %d stored projects", r.vault_count or 0)
            if on_item_success:
                on_item_success(CORE3_PROTOCOL_NAME)
        elif r.status == "failed":
            logger.error("Core3: FAILED - %s", r.error)
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    if scan_currency_rates and CURRENCY_RATES_PROTOCOL_NAME in active_protocols:
        logger.info("Scanning CurrencyRates (daily exchange rates)")
        try:
            results[CURRENCY_RATES_PROTOCOL_NAME] = scan_currency_rates_fn(
                db_path=currency_api_db_path or resolve_currency_api_database_path(),
                max_workers=currency_api_max_workers,
            )
        except Exception as e:
            logger.warning(
                "CurrencyRates scan crashed with unhandled exception and will be ignored: %s",
                e,
                exc_info=True,
            )
            results[CURRENCY_RATES_PROTOCOL_NAME] = ChainResult(
                name=CURRENCY_RATES_PROTOCOL_NAME,
                status="success",
                vault_scan_ok=True,
                price_scan_ok=None,
                error=f"ignored failure: {e}",
                traceback_str=traceback.format_exc(),
            )
        r = results[CURRENCY_RATES_PROTOCOL_NAME]
        logger.info("CurrencyRates: SUCCESS - %d rows", r.price_rows or 0)
        if on_item_success:
            on_item_success(CURRENCY_RATES_PROTOCOL_NAME)
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    for scanner in tokenised_fund_scanners:
        if scanner.dashboard_name not in active_protocols:
            continue
        logger.info("Scanning %s tokenised-fund prices", scanner.dashboard_name)
        started_at = time.monotonic()
        try:
            scan_result = run_tokenised_fund_price_scan(
                scanner,
                TokenisedFundPriceScanContext(
                    vault_db_path=vault_db_path,
                    raw_price_path=uncleaned_price_path,
                    max_workers=tokenised_fund_max_workers,
                    enabled_chain_ids=tokenised_fund_enabled_chain_ids,
                    hypersync_concurrency=hypersync_concurrency,
                ),
            )
            scan_status = "success" if scan_result.vault_count else "disabled"
            if scan_result.diagnostics:
                logger.info("%s scan diagnostics: %s", scanner.dashboard_name, scan_result.diagnostics)
            results[scanner.dashboard_name] = ChainResult(
                name=scanner.dashboard_name,
                status=scan_status,
                vault_scan_ok=True,
                price_scan_ok=True if scan_result.vault_count else None,
                vault_count=scan_result.vault_count,
                price_rows=scan_result.price_rows,
                latest_data_timestamp=scan_result.latest_data_timestamp,
                start_block=scan_result.start_block,
                end_block=scan_result.end_block,
                duration=time.monotonic() - started_at,
            )
        except TOKENISED_FUND_SCAN_EXCEPTIONS as exc:
            logger.exception("%s tokenised-fund price scan failed", scanner.dashboard_name)
            results[scanner.dashboard_name] = ChainResult(
                name=scanner.dashboard_name,
                status="failed",
                vault_scan_ok=True,
                price_scan_ok=False,
                error=str(exc),
                traceback_str=traceback.format_exc(),
                duration=time.monotonic() - started_at,
            )
        result = results[scanner.dashboard_name]
        if result.status in {"success", "disabled"}:
            logger.info("%s: %s - %d vaults, %d rows", scanner.dashboard_name, result.status.upper(), result.vault_count or 0, result.price_rows or 0)
            if on_item_success:
                on_item_success(scanner.dashboard_name)
        else:
            logger.error("%s: FAILED - %s", scanner.dashboard_name, result.error)
        print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    # Retry passes - retry failed EVM chains (native protocols are not retried)
    timings.finish("protocol_collectors")
    evm_chain_names = {c.name for c in chains}
    for attempt in range(1, retry_count + 1):
        failed_chain_names = [name for name, r in results.items() if r.status == "failed" and r.error_category == "transient" and name in evm_chain_names]
        if not failed_chain_names:
            logger.info("No failed chains to retry")
            break

        logger.info("Retry attempt %d: retrying %d failed chains", attempt, len(failed_chain_names))
        for chain_name in failed_chain_names:
            chain = next(c for c in chains if c.name == chain_name)
            try:
                result = scan_chain(
                    chain,
                    scan_prices,
                    max_workers,
                    frequency,
                    attempt,
                    vault_db_path=vault_db_path,
                    uncleaned_price_path=uncleaned_price_path,
                    reader_state_path=reader_state_path,
                    historical_context_path=historical_context_path,
                    hypersync_concurrency=hypersync_concurrency,
                    rpc_usage_database=rpc_usage_database,
                    rpc_cycle_started=rpc_cycle_started,
                    rpc_cycle_number=rpc_cycle_number,
                    excluded_price_specs=excluded_price_specs,
                    lead_discovery_state_timeout=lead_discovery_state_timeout,
                    force_lead_discovery=force_lead_discovery,
                )
            except Exception as e:
                logger.exception("Chain %s crashed with unhandled exception (retry %d)", chain.name, attempt)
                result = ChainResult(name=chain.name, status="failed", error=str(e), traceback_str=traceback.format_exc(), retry_attempt=attempt)
            result.changed_price_vaults |= results[chain.name].changed_price_vaults
            results[chain.name] = result
            if result.status == "success":
                logger.info("%s (retry %d): SUCCESS - blocks %s-%s, %d vaults (%d new)", chain.name, attempt, result.start_block or "?", result.end_block or "?", result.vault_count or 0, result.new_vaults or 0)
                record_chain_success(chain, result)
            else:
                logger.error("%s (retry %d): FAILED - %s", chain.name, attempt, result.error)
                update_chain_settlement_result(chain, skip_reason=f"Skipped because {chain.name} retry failed")
            display_rpc_report(result)
            print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)

    if rpc_usage_database is not None:
        try:
            rpc_usage_database.close()
        except duckdb.Error:
            logger.exception("Could not close JSON-RPC usage database %s", rpc_tracking_database_path)

    # All chain writers have joined: optional capacity refresh must not race
    # catalogue replacement in parallel metadata workers.
    timings.finish("retries_and_accounting")
    configured_chains = capacity_chains if capacity_chains is not None else chains
    refreshed = refresh_withdrawal_capacity_for_chains(configured_chains, vault_db_path, max_workers=max_workers)
    timings.finish("capacity")

    # Post-processing
    if skip_post_processing:
        logger.info("Skipping post-processing (SKIP_POST_PROCESSING=true)")
    else:
        if scan_vault_settlements:
            logger.info("Vault settlement events were scanned as part of successful EVM chain cycles")

        # Core3 DuckDB is safe to export in the normal sequential pipeline:
        # scan_projects() checkpoints with db.save(), scan_core3_fn() closes
        # the DuckDB handle, and only then can post-processing upload files.
        touched_vaults = set().union(*(result.changed_price_vaults for result in results.values()))
        logger.info("All scans complete, starting post-processing after the EVM price writer touched %d vaults", len(touched_vaults))
        post_results = run_post_processing(
            scan_hypercore=scan_hypercore,
            scan_grvt=scan_grvt,
            scan_lighter=scan_lighter,
            scan_hibachi=scan_hibachi,
            scan_apex=scan_apex,
            scan_derive_v3=scan_derive_v3,
            scan_neutral_trade=scan_neutral_trade,
            derive_v3_db_path=derive_v3_db_path,
            neutral_trade_db_path=neutral_trade_db_path,
            skip_cleaning=skip_cleaning,
            skip_top_vaults=skip_top_vaults,
            skip_sparklines=skip_sparklines,
            skip_metadata=skip_metadata,
            skip_data=skip_data,
            skip_samples=skip_samples,
            uncleaned_parquet_path=uncleaned_price_path,
            hyperliquid_db_path=hyperliquid_db_path,
            hyperliquid_hf_db_path=hyperliquid_hf_db_path,
            grvt_db_path=grvt_db_path,
            lighter_db_path=lighter_db_path,
            hibachi_db_path=hibachi_db_path,
            apex_db_path=apex_db_path,
            vault_db_path=vault_db_path,
            cleaned_path=cleaned_price_path,
            settlement_db_path=settlement_db_path,
            core3_db_path=core3_db_path,
            feed_db_path=feed_db_path,
            crypto_vaults_dir=vault_db_path.parent / CRYPTO_VAULTS_BUNDLE_NAME,
            price_scan_state_path=price_scan_state_path or ((cleaned_price_path or uncleaned_price_path).parent / "vault-price-scan-state.json"),
            incremental=incremental_post_processing,
            incremental_cleaning=incremental_cleaning,
            publication_retry=publication_retry,
            publish_cost_inventory=True,
        )
        required_publications = {
            "clean-prices",
            "clean-crypto-vault-prices",
            "export-top-vaults-json",
            "export-data-files",
            "publish-vault-scan-manifest",
            "publish-hypercore-permission-manifest",
        }
        if os.environ.get("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME"):
            required_publications.add("export-crypto-vault-bundle")
        if incremental_post_processing and not skip_cleaning:
            failures = sorted(step for step, success in post_results.items() if not success and (step.endswith("-price-merge") or step in required_publications))
            if failures:
                write_publication_state(pending_publication, pending | {"failed": failures})
                logger.warning("Publication pending for %.0f minutes after %d attempts: %s", (time.time() - pending["since"]) / 60, pending["attempts"], ", ".join(failures))
            else:
                pending_publication.unlink(missing_ok=True)
        timings.finish("post_processing")
        if post_results.get("export-top-vaults-json"):
            # A restart during simulation should resume the saved measurements
            # without forcing another upload of an already published inventory.
            cost_chains = {chain_id: chain.name for chain in configured_chains if chain.scan_vaults and (chain_id := get_chain_id_by_name(chain.name)) is not None}
            try:
                simulate_published_vault_costs(vault_db_path.parent, set(cost_chains))
            except (OSError, sqlite3.Error, ValueError):
                logger.exception("Could not start vault cost simulation after publication")
            timings.finish("vault_costs")
            # One line per chain, including chains without an inventory, so a
            # chain without gas estimates shows up in the log.
            try:
                coverage = summarise_cost_coverage(vault_db_path.parent, sorted(cost_chains))
            except (OSError, sqlite3.Error, ValueError, KeyError):
                logger.exception("Could not summarise vault cost coverage")
            else:
                for chain_id, summary in coverage.items():
                    logger.info("Vault cost coverage chain=%s %s", cost_chains[chain_id], " ".join(f"{key}={value}" for key, value in summary.items()))
        else:
            logger.info("Vault cost coverage not updated: the top-vaults JSON was not uploaded in this tick")

    # Final summary
    success_count = sum(1 for r in results.values() if r.status == "success")
    failed_count = sum(1 for r in results.values() if r.status == "failed")
    skipped_count = sum(1 for r in results.values() if r.status == "skipped")

    logger.debug("=" * 80)
    if failed_count > 0:
        logger.warning("Failed chains:")
        for name, r in results.items():
            if r.status == "failed":
                logger.warning("  - %s: %s", name, r.error)
    logger.info("Scan complete at %s", native_datetime_utc_now().isoformat())

    # Print full tracebacks for failed scans and attached settlement errors
    traceback_results = [r for r in results.values() if r.traceback_str and (r.status == "failed" or (r.error is not None and "Settlement scan failed" in r.error))]
    if traceback_results:
        print("\n" + "=" * 100)
        print(" " * 25 + "Full tracebacks for failed scans")
        print("=" * 100)
        for r in traceback_results:
            print(f"\n--- {r.name} (retry {r.retry_attempt}) ---")
            print(r.traceback_str)
        print("=" * 100)

    print_dashboard(results, display_order, uncleaned_price_path=uncleaned_price_path)
    timings.finish("reporting")
    logger.info("Scan tick timing chains=%s protocols=%d success=%d failed=%d skipped=%d capacity_observations=%d %s", ",".join(chain.name for chain in chains) or "none", len(active_protocols), success_count, failed_count, skipped_count, refreshed, timings)
    return results


def main() -> None:
    """Hold daemon exclusion across initialisation, scans and sleeping ticks.

    A Compose service marker also guards a looped service accidentally set to
    a zero interval. One-shot scans retain their existing pipeline writer lock.

    :return: ``None`` when scanning finishes; exits non-zero if maintenance owns the guard.
    """
    daemon = os.environ.get("VAULT_SCANNER_DAEMON", "false").lower() == "true" or int(os.environ.get("LOOP_INTERVAL_SECONDS", "0")) > 0
    if not daemon:
        _main()
        return
    directory = get_pipeline_data_dir().expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        with acquire_scanner_lifecycle_guard(directory):
            _main()
    except ScannerDaemonRunning as exc:
        logger.error("%s", exc)
        raise SystemExit(1) from None


def _main() -> None:
    """Main execution function.

    Supports two modes:

    - **Single-run** (default, ``LOOP_INTERVAL_SECONDS=0``): scans everything
      once and exits, identical to historical behaviour.
    - **Looped** (``LOOP_INTERVAL_SECONDS > 0``): ticks every *N* seconds,
      checking per-item cycle intervals to decide what is due.
    """
    # Setup logging with daily log rotation
    # - stdout: defaults to WARNING to keep container logs clean
    # - log file: always INFO for full diagnostics
    log_dir = Path("logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    setup_console_logging(
        default_log_level=os.environ.get("LOG_LEVEL", "warning"),
    )

    log_file = log_dir / "scan-all-chains.log"
    rotating_handler = logging.handlers.TimedRotatingFileHandler(
        log_file,
        when="midnight",
        backupCount=30,
        encoding="utf-8",
    )
    rotating_handler.setLevel(logging.INFO)
    rotating_handler.setFormatter(logging.Formatter("%(asctime)s %(name)-44s %(levelname)-8s [%(threadName)s] %(message)s", "%Y-%m-%d %H:%M:%S"))

    root = logging.getLogger()
    root.addHandler(rotating_handler)
    # Root logger level must be low enough for INFO messages to reach
    # the file handler; console handler level gates stdout independently.
    root.setLevel(min(root.level, logging.INFO))

    # Read configuration from environment
    retry_count = int(os.environ.get("RETRY_COUNT", "1"))
    scan_prices = os.environ.get("SCAN_PRICES", "false").lower() == "true"
    scan_hypercore = os.environ.get("SCAN_HYPERCORE", "false").lower() == "true"
    scan_grvt = os.environ.get("SCAN_GRVT", "false").lower() == "true"
    scan_lighter = os.environ.get("SCAN_LIGHTER", "false").lower() == "true"
    scan_hibachi = os.environ.get("SCAN_HIBACHI", "false").lower() == "true"
    scan_apex = os.environ.get("SCAN_APEX", "false").lower() == "true"
    scan_neutral_trade = os.environ.get("SCAN_NEUTRAL_TRADE", "false").lower() == "true"
    if scan_neutral_trade and not os.environ.get("NEUTRAL_TRADE_API_KEY"):
        raise ValueError("SCAN_NEUTRAL_TRADE requires NEUTRAL_TRADE_API_KEY")
    scan_derive_v3 = os.environ.get("SCAN_DERIVE_V3", "true").lower() == "true"
    skip_core3 = os.environ.get("SKIP_CORE3", "false").lower() == "true"
    scan_core3 = should_scan_core3(skip_core3=skip_core3, core3_api_key=os.environ.get("CORE3_API_KEY"))
    skip_currency_rates = os.environ.get("SKIP_CURRENCY_RATES", "false").lower() == "true"
    scan_currency_rates = should_scan_currency_rates(skip_currency_rates=skip_currency_rates)
    skip_tokenised_funds = os.environ.get("SKIP_TOKENISED_FUNDS", "false").lower() == "true"
    tokenised_fund_scheduling_enabled = scan_prices and not skip_tokenised_funds
    selected_tokenised_fund_scanners = select_tokenised_fund_price_scanners(os.environ.get("TOKENISED_FUND_PROTOCOLS")) if tokenised_fund_scheduling_enabled else ()
    tokenised_fund_disabled_items: dict[str, str] = {}
    if tokenised_fund_scheduling_enabled:
        selected_selectors = {scanner.selector for scanner in selected_tokenised_fund_scanners}
        for scanner in TOKENISED_FUND_PRICE_SCANNERS:
            if scanner.selector not in selected_selectors:
                tokenised_fund_disabled_items[scanner.dashboard_name] = "disabled (not selected)"
        for scanner in selected_tokenised_fund_scanners:
            if prerequisite_error := scanner.prerequisite_error():
                tokenised_fund_disabled_items[scanner.dashboard_name] = prerequisite_error
    ready_tokenised_fund_scanners = tuple(scanner for scanner in selected_tokenised_fund_scanners if scanner.dashboard_name not in tokenised_fund_disabled_items)
    tokenised_fund_max_workers = int(os.environ.get("TOKENISED_FUND_MAX_WORKERS", "8"))
    force_rescan = os.environ.get("FORCE_RESCAN", "false").lower() == "true"
    force_lead_discovery = os.environ.get("FORCE_LEAD_DISCOVERY", "false").lower() == "true"
    lead_discovery_state_timeout = parse_duration(os.environ.get("LEAD_DISCOVERY_STATE_TIMEOUT", "7d"))
    max_workers = int(os.environ.get("MAX_WORKERS", "50"))
    # Pipeline default is 1 (sequential) to avoid API pressure when scanning
    # many chains.  This is intentionally stricter than the library-level
    # default in configure_hypersync_from_env() which uses the server default
    # of 10 when no value is provided.
    hypersync_concurrency = int(os.environ.get("HYPERSYNC_CONCURRENCY", "1"))
    core3_max_workers = int(os.environ.get("CORE3_MAX_WORKERS", "8"))
    core3_fetch_sections = os.environ.get("CORE3_FETCH_SECTIONS", "false").lower() == "true"
    core3_scan_scope = os.environ.get("CORE3_SCAN_SCOPE", "mapped").strip().lower()
    resolve_core3_scan_scope(core3_scan_scope)
    currency_api_max_workers = int(os.environ.get("CURRENCY_API_MAX_WORKERS", "8"))
    frequency = os.environ.get("FREQUENCY", "1h")
    skip_post_processing = os.environ.get("SKIP_POST_PROCESSING", "false").lower() == "true"
    incremental_post_processing = os.environ.get("INCREMENTAL_POST_PROCESSING", "true").lower() == "true"
    incremental_cleaning = os.environ.get("INCREMENTAL_CLEANING", "true").lower() == "true"
    # Keep cleaning enabled for scheduled scans. Incremental cleaning already
    # reuses unchanged vault histories and recalculates the ones that changed.
    # Enable this only for a manual export retry from an already-cleaned snapshot.
    # The crypto cleaner still runs using the existing cleaned stablecoin prices,
    # so downstream exports, including sparklines, can use older observations.
    skip_cleaning = os.environ.get("SKIP_CLEANING", "false").lower() == "true"
    skip_top_vaults = os.environ.get("SKIP_TOP_VAULTS", "false").lower() == "true"
    skip_sparklines = os.environ.get("SKIP_SPARKLINES", "false").lower() == "true"
    skip_metadata = os.environ.get("SKIP_METADATA", "false").lower() == "true"
    skip_data = os.environ.get("SKIP_DATA", "false").lower() == "true"
    skip_samples = os.environ.get("SKIP_SAMPLES", "false").lower() == "true"
    scan_vault_settlements = os.environ.get("SCAN_VAULT_SETTLEMENTS", "true").lower() == "true"
    settlement_start_block = int(os.environ["VAULT_SETTLEMENT_START_BLOCK"]) if os.environ.get("VAULT_SETTLEMENT_START_BLOCK") else None
    settlement_end_block = int(os.environ["VAULT_SETTLEMENT_END_BLOCK"]) if os.environ.get("VAULT_SETTLEMENT_END_BLOCK") else None

    # Fail-fast: refuse to start the scan loop if the top-vaults R2 upload
    # is not configured. Discovering at the end of a multi-hour scan that
    # the final upload step cannot run is unacceptable ops risk — crash
    # immediately with a clear error so the operator fixes the env file.
    # The SKIP_TOP_VAULTS=true escape hatch covers the "I know what I'm
    # doing" case (e.g. SKIP_POST_PROCESSING=true debug runs).
    if not skip_post_processing:
        validate_top_vaults_config(skip_top_vaults=skip_top_vaults)

    loop_interval = int(os.environ.get("LOOP_INTERVAL_SECONDS", "0"))
    max_cycles = int(os.environ.get("MAX_CYCLES", "0"))
    looped_mode = loop_interval > 0

    if looped_mode:
        cycle_overrides = ensure_default_scan_cycles(parse_scan_cycles(os.environ.get("SCAN_CYCLES", "")))
        default_cycle = parse_duration(os.environ.get("DEFAULT_CYCLE", "24h"))
        logger.info("Looped mode: tick every %ds, cycles=%s, default=%s", loop_interval, cycle_overrides, default_cycle)
        if max_cycles > 0:
            logger.info("MAX_CYCLES=%d — will exit after %d cycles", max_cycles, max_cycles)

    # Compute all paths from the pipeline data directory
    data_dir = get_pipeline_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    vault_db_path = data_dir / "vault-metadata-db.pickle"
    uncleaned_price_path = data_dir / "vault-prices-1h.parquet"
    cleaned_price_path = data_dir / "cleaned-vault-prices-1h.parquet"
    reader_state_path = data_dir / "vault-reader-state-1h.pickle"
    cycle_state_path = data_dir / "scan-cycle-state.json"
    price_scan_state_path = data_dir / "vault-price-scan-state.json"
    pipeline_lock_path = data_dir / "scan-pipeline"
    backup_dir = data_dir / "backups"
    lighter_db_path = data_dir / "lighter-pools.duckdb"
    hibachi_db_path = data_dir / "hibachi-vaults.duckdb"
    apex_db_path = data_dir / "apex-vaults.duckdb"
    neutral_trade_db_path = Path(os.environ.get("NEUTRAL_TRADE_DB_PATH", str(data_dir / "neutral-trade-vaults.duckdb")))
    derive_v3_db_path = data_dir / "derive-v3-mainnet-vaults.duckdb"
    historical_context_db_path = data_dir / "vault-historical-context.duckdb"
    hypercore_mode = os.environ.get("HYPERCORE_MODE", "daily").strip().lower()
    hyperliquid_db_path = data_dir / "hyperliquid-vaults.duckdb"
    hyperliquid_hf_db_path = data_dir / "hyperliquid-vaults-hf.duckdb"
    grvt_db_path = data_dir / "grvt-vaults.duckdb"
    settlement_db_path = get_default_vault_settlement_database_path()
    currency_api_db_path = resolve_currency_api_database_path(data_dir=data_dir)

    # Core3 risk intelligence database path — resolved from env var or default constant.
    core3_db_path = resolve_core3_database_path()

    # Vault post feed database path — resolved the same way as the post scanner
    # (FEED_DB_PATH/DB_PATH env var or default constant) so the top-vaults JSON
    # export reads the same database the feed collector writes.
    feed_db_path = resolve_feed_database_path()

    crypto_paths = resolve_crypto_vault_paths(data_dir)
    bkp_files = [
        uncleaned_price_path,
        reader_state_path,
        vault_db_path,
        hyperliquid_db_path,
        hyperliquid_hf_db_path,
        grvt_db_path,
        lighter_db_path,
        hibachi_db_path,
        apex_db_path,
        derive_v3_db_path,
        neutral_trade_db_path,
        historical_context_db_path,
        settlement_db_path,
        core3_db_path,
        currency_api_db_path,
        crypto_paths.cleaned_price_path,
        crypto_paths.metadata_path,
        crypto_paths.compressed_metadata_path,
        crypto_paths.manifest_path,
        crypto_paths.sticky_state_path,
        data_dir / "sparkline-export-state.json",
    ]

    # Test mode - filter chains if TEST_CHAINS is set
    disable_chains_str = os.environ.get("DISABLE_CHAINS")
    test_chains_str = os.environ.get("TEST_CHAINS")
    if test_chains_str:
        test_chain_names = {name.strip() for name in test_chains_str.split(",")}
        logger.info("TEST MODE: Will only scan chains: %s", ", ".join(sorted(test_chain_names)))
    else:
        test_chain_names = None

    logger.debug("=" * 80)
    logger.info("Starting multi-chain vault scan")
    version_info = VersionInfo.read_docker_version()
    logger.info("Docker image version: tag=%s, commit=%s", version_info.tag, version_info.commit_hash)
    logger.info(
        "SCAN_PRICES: %s, SCAN_HYPERCORE: %s, SCAN_GRVT: %s, SCAN_LIGHTER: %s, SCAN_HIBACHI: %s, SCAN_APEX: %s, SCAN_DERIVE_V3: %s, SKIP_CORE3: %s, CORE3: %s, SKIP_CURRENCY_RATES: %s, CURRENCY_RATES: %s, RETRY_COUNT: %d, MAX_WORKERS: %d, CORE3_MAX_WORKERS: %d, CURRENCY_API_MAX_WORKERS: %d, FREQUENCY: %s",
        scan_prices,
        scan_hypercore,
        scan_grvt,
        scan_lighter,
        scan_hibachi,
        scan_apex,
        scan_derive_v3,
        skip_core3,
        scan_core3,
        skip_currency_rates,
        scan_currency_rates,
        retry_count,
        max_workers,
        core3_max_workers,
        currency_api_max_workers,
        frequency,
    )
    logger.info("PIPELINE_DATA_DIR: %s", data_dir)
    logger.info("Feed post database: %s (exists=%s)", feed_db_path, feed_db_path.exists())
    logger.info("Currency rate database: %s (exists=%s)", currency_api_db_path, currency_api_db_path.exists())
    logger.info("Vault settlement database: %s (exists=%s)", settlement_db_path, settlement_db_path.exists())
    if skip_post_processing:
        logger.info("SKIP_POST_PROCESSING: true")
    if scan_vault_settlements:
        logger.info(
            "SCAN_VAULT_SETTLEMENTS: true, VAULT_SETTLEMENT_START_BLOCK=%s, VAULT_SETTLEMENT_END_BLOCK=%s",
            settlement_start_block,
            settlement_end_block,
        )
    if test_chain_names:
        logger.info("TEST_CHAINS: %s", ", ".join(sorted(test_chain_names)))
    if disable_chains_str:
        logger.info("DISABLE_CHAINS: %s", disable_chains_str)
    if force_rescan:
        logger.info("FORCE_RESCAN: true")
    if force_lead_discovery:
        logger.info("FORCE_LEAD_DISCOVERY: true")
    logger.info("LEAD_DISCOVERY_STATE_TIMEOUT: %s", lead_discovery_state_timeout)
    if core3_fetch_sections:
        logger.info("CORE3_FETCH_SECTIONS: true")
    if core3_scan_scope != "mapped":
        logger.info("CORE3_SCAN_SCOPE: %s", core3_scan_scope)
    logger.debug("=" * 80)

    # Build chain configurations
    all_chains = build_chain_configs()
    chain_by_name = {c.name: c for c in all_chains}
    # Chain policy is selected only at the application boundary. The generic
    # coordinator, price writer and workers receive addresses as parameters,
    # so library users and other chains never inherit HyperEVM exceptions.
    chain_by_name["Hyperliquid"].greylist = HYPEREVM_MULTICALL_GREYLIST

    # Reorder and filter chains if CHAIN_ORDER is set
    chain_order_str = os.environ.get("CHAIN_ORDER")
    skipped_by_order = []
    if chain_order_str:
        chain_order = [name.strip() for name in chain_order_str.split(",")]
        reordered_chains = []
        for name in chain_order:
            if name in chain_by_name:
                reordered_chains.append(chain_by_name[name])
            else:
                logger.warning("Unknown chain in CHAIN_ORDER: %s", name)
        specified_names = set(chain_order)
        for chain in all_chains:
            if chain.name not in specified_names:
                skipped_by_order.append(chain)
        all_chains = reordered_chains

    # Disable specific chains
    disabled_chains = []
    if disable_chains_str:
        disable_chain_names = {name.strip() for name in disable_chains_str.split(",")}
        disabled_chains = [c for c in all_chains if c.name in disable_chain_names]
        all_chains = [c for c in all_chains if c.name not in disable_chain_names]

    # Filter chains if in test mode
    if test_chain_names:
        if test_chain_names == {"none"}:
            # TEST_CHAINS=none means "no EVM chains at all"
            chains = []
        else:
            chains = [c for c in all_chains if c.name in test_chain_names]
            if not chains:
                logger.error("No matching chains found for TEST_CHAINS=%s", test_chains_str)
                sys.exit(1)
    else:
        chains = all_chains

    # Log chains excluded by CHAIN_ORDER or DISABLE_CHAINS
    if skipped_by_order:
        logger.info("Skipped by CHAIN_ORDER: %s", ", ".join(c.name for c in skipped_by_order))
    if disabled_chains:
        logger.info("Disabled by DISABLE_CHAINS: %s", ", ".join(c.name for c in disabled_chains))

    # Build list of active non-EVM scan items. Core3 reuses the protocol
    # scheduler path because it has the same cycle-state behaviour, even
    # though it is enrichment data rather than a native vault source.
    all_protocols = build_active_protocols(
        scan_hypercore=scan_hypercore,
        scan_grvt=scan_grvt,
        scan_lighter=scan_lighter,
        scan_hibachi=scan_hibachi,
        scan_apex=scan_apex,
        scan_derive_v3=scan_derive_v3,
        scan_neutral_trade=scan_neutral_trade,
        scan_core3=scan_core3,
        scan_currency_rates=scan_currency_rates,
        tokenised_fund_scanners=ready_tokenised_fund_scanners,
    )

    # Pre-compute human-readable cycle intervals for all items
    if looped_mode:
        cycle_intervals = {}
        for c in chains:
            cycle_intervals[c.name] = format_duration(cycle_overrides.get(c.name, default_cycle))
        for proto in all_protocols:
            label = format_duration(cycle_overrides.get(proto, default_cycle))
            if proto == "Hypercore":
                label += " HF" if hypercore_mode == "high_freq" else " Daily"
            cycle_intervals[proto] = label
    else:
        cycle_intervals = None

    # Shared kwargs for run_scan_tick
    tick_kwargs = dict(
        scan_prices=scan_prices,
        scan_hypercore=scan_hypercore,
        scan_grvt=scan_grvt,
        scan_lighter=scan_lighter,
        scan_hibachi=scan_hibachi,
        scan_apex=scan_apex,
        scan_derive_v3=scan_derive_v3,
        scan_neutral_trade=scan_neutral_trade,
        scan_core3=scan_core3,
        scan_currency_rates=scan_currency_rates,
        tokenised_fund_scanners=ready_tokenised_fund_scanners,
        tokenised_fund_max_workers=tokenised_fund_max_workers,
        tokenised_fund_scheduling_enabled=tokenised_fund_scheduling_enabled,
        tokenised_fund_enabled_chain_ids=frozenset(chain_id for chain in chains if (chain_id := get_chain_id_by_name(chain.name)) is not None),
        disabled_items=tokenised_fund_disabled_items,
        max_workers=max_workers,
        hypersync_concurrency=hypersync_concurrency,
        core3_max_workers=core3_max_workers,
        currency_api_max_workers=currency_api_max_workers,
        frequency=frequency,
        retry_count=retry_count,
        skip_post_processing=skip_post_processing,
        incremental_post_processing=incremental_post_processing,
        incremental_cleaning=incremental_cleaning,
        skip_cleaning=skip_cleaning,
        skip_top_vaults=skip_top_vaults,
        skip_sparklines=skip_sparklines,
        skip_metadata=skip_metadata,
        skip_data=skip_data,
        skip_samples=skip_samples,
        vault_db_path=vault_db_path,
        uncleaned_price_path=uncleaned_price_path,
        reader_state_path=reader_state_path,
        historical_context_path=historical_context_db_path,
        hyperliquid_db_path=hyperliquid_db_path,
        hyperliquid_hf_db_path=hyperliquid_hf_db_path,
        grvt_db_path=grvt_db_path,
        lighter_db_path=lighter_db_path,
        hibachi_db_path=hibachi_db_path,
        apex_db_path=apex_db_path,
        derive_v3_db_path=derive_v3_db_path,
        neutral_trade_db_path=neutral_trade_db_path,
        bkp_files=bkp_files,
        bkp_dir=backup_dir,
        cleaned_price_path=cleaned_price_path,
        price_scan_state_path=price_scan_state_path,
        excluded_chains=[c.name for c in skipped_by_order + disabled_chains],
        hypercore_mode=hypercore_mode,
        core3_db_path=core3_db_path,
        core3_fetch_sections=core3_fetch_sections,
        core3_scan_scope=core3_scan_scope,
        feed_db_path=feed_db_path,
        currency_api_db_path=currency_api_db_path,
        settlement_db_path=settlement_db_path,
        scan_vault_settlements=scan_vault_settlements,
        settlement_start_block=settlement_start_block,
        settlement_end_block=settlement_end_block,
        lead_discovery_state_timeout=lead_discovery_state_timeout,
        force_lead_discovery=force_lead_discovery,
    )

    # Price provenance is intentionally separate from generic scan-cycle state:
    # metadata-only scans must never make the readiness manifest look fresher.
    price_scan_state = load_cycle_state(price_scan_state_path)

    def _save_price_scan(name: str) -> None:
        """Persist price provenance when ``run_scan_tick`` reports success.

        This callback deliberately does not share generic cycle state: a
        metadata refresh must not make the published price receipt fresher.

        :param name: Decimal chain-ID key supplied by the successful scan.
        :return: None; the price-only JSON state is updated on disc.
        """
        price_scan_state[name] = native_datetime_utc_now().isoformat()
        save_cycle_state(price_scan_state, price_scan_state_path)

    tick_kwargs["on_price_scan_success"] = _save_price_scan

    # Clear cycle state on disc so the first tick rescans everything.
    # Subsequent cycles use normal cycle logic because incremental saves
    # repopulate the state as each item succeeds.
    if force_rescan:
        logger.info("FORCE_RESCAN: true — clearing cycle state for first cycle")
        save_cycle_state({}, cycle_state_path)

    # Half-tick tolerance eliminates scheduler drift on fixed-interval loops.
    # Without tolerance, a rigid ``>= cycle`` check always falls a few seconds
    # short of the nominal cycle mark (state save time lags tick start time by
    # the scan duration) and every check slips by one whole tick, turning a
    # "4h" cycle into 5h when the loop interval is 1h.
    schedule_tolerance = datetime.timedelta(seconds=loop_interval) / 2 if looped_mode else datetime.timedelta(0)

    cycle = 0
    rate_limit_databases_cleared = False
    while True:
        cycle += 1

        tick_start = time.monotonic()

        try:
            with wait_other_writers(pipeline_lock_path, timeout=60):
                if looped_mode:
                    refresh_stale_proxy_state()
                if not rate_limit_databases_cleared:
                    cleared_databases = clear_sqlite_rate_limit_databases()
                    logger.info("Cleared %d SQLite rate-limit databases before scanning", len(cleared_databases))
                    rate_limit_databases_cleared = True

                if looped_mode:
                    state = load_cycle_state(cycle_state_path)
                    # Always resume from persisted cycle state, including cycle 1.
                    # Cycle state is written incrementally after every successful
                    # item (see ``_save_item`` below), so items completed before a
                    # crash keep their fresh timestamps and are skipped, while
                    # items that had not been scanned yet are missing from state
                    # and become due. This gives automatic crash recovery without
                    # re-scanning everything. If everything in state is fresh
                    # (e.g. the container restarted shortly after completing a
                    # full cycle) the loop will correctly sleep until the next
                    # item is due.
                    due_chains, due_protocols = get_due_items(
                        chains,
                        all_protocols,
                        cycle_overrides,
                        default_cycle,
                        state,
                        tolerance=schedule_tolerance,
                    )
                    if tick_kwargs["force_lead_discovery"]:
                        logger.info("FORCE_LEAD_DISCOVERY is making all configured EVM chains due in this cycle")
                        due_chains = chains

                    if due_chains or due_protocols:
                        # Compute items not due in this cycle with hours remaining
                        now = native_datetime_utc_now()
                        due_chain_names = {c.name for c in due_chains}
                        due_protocol_set = set(due_protocols)
                        not_due_names = [c.name for c in chains if c.name not in due_chain_names] + [p for p in all_protocols if p not in due_protocol_set]
                        not_due_items = {}
                        for name in not_due_names:
                            cycle_td = cycle_overrides.get(name, default_cycle)
                            last_str = state.get(name)
                            if last_str is not None:
                                elapsed = now - datetime.datetime.fromisoformat(last_str)
                                # Mirror the tolerance used in get_due_items so
                                # the displayed "due in" matches when the scan
                                # will actually fire.
                                remaining = (cycle_td - schedule_tolerance - elapsed).total_seconds() / 3600
                                not_due_items[name] = max(0.0, remaining)
                            else:
                                not_due_items[name] = 0.0

                        logger.info("Cycle %d: %d chains, %d protocols due", cycle, len(due_chains), len(due_protocols))

                        # Persist cycle state after each successful data fetch so that
                        # an interrupted scan skips already-completed items on restart.
                        # This only tracks data fetching progress, not post-processing.
                        def _save_item(name: str) -> None:
                            state[name] = native_datetime_utc_now().isoformat()
                            save_cycle_state(state, cycle_state_path)

                        tick_results = run_scan_tick(
                            chains=due_chains,
                            capacity_chains=chains,
                            active_protocols=due_protocols,
                            not_due_items=not_due_items,
                            cycle_intervals=cycle_intervals,
                            on_item_success=_save_item,
                            **tick_kwargs,
                        )
                        if tick_kwargs["force_lead_discovery"]:
                            logger.info("FORCE_LEAD_DISCOVERY was applied; restoring normal cache behaviour for later loop cycles")
                            tick_kwargs["force_lead_discovery"] = False
                    elif incremental_post_processing and not skip_post_processing and not skip_cleaning and (vault_db_path.parent / "post-processing-pending.json").is_file():
                        pending = read_publication_state(vault_db_path.parent / "post-processing-pending.json")
                        failures = pending.get("failed", [])
                        if not failures or any(step.endswith("-price-merge") or step in {"clean-prices", "clean-crypto-vault-prices"} for step in failures):
                            logger.info("Cycle %d: no scans due; retrying pending post-processing", cycle)
                            tick_results = run_scan_tick(chains=[], capacity_chains=chains, active_protocols=[], publication_retry=True, **tick_kwargs)
                        else:
                            logger.warning("Cycle %d: export retry pending since %s for %s; resuming on the next scheduled publication", cycle, pending.get("since"), ", ".join(failures))
                            refresh_withdrawal_capacity_for_chains(chains, vault_db_path, max_workers=max_workers)
                    else:
                        refreshed = refresh_withdrawal_capacity_for_chains(chains, vault_db_path, max_workers=max_workers)
                        logger.info("Cycle %d: no scans due; refreshed %d local capacity observations, sleeping without publication", cycle, refreshed)
                else:
                    # Single-run: scan everything once, ignore cycle state
                    tick_results = run_scan_tick(
                        chains=chains,
                        active_protocols=all_protocols,
                        **tick_kwargs,
                    )

        except FileLockTimeout:
            if looped_mode:
                logger.warning("Cycle %d: pipeline locked by another process, skipping", cycle)
            else:
                logger.error("Pipeline locked by another process, exiting")
                sys.exit(1)

        logger.info("Vault scanner cycle %d completed in %.2fs", cycle, time.monotonic() - tick_start)
        if loop_interval <= 0:
            break
        if max_cycles > 0 and cycle >= max_cycles:
            logger.info("Reached MAX_CYCLES=%d, exiting", max_cycles)
            break

        tick_duration = time.monotonic() - tick_start
        sleep_seconds = max(0, loop_interval - tick_duration)
        logger.info(
            "Cycle %d finished in %.1f min, next cycle in %.1f min",
            cycle,
            tick_duration / 60,
            sleep_seconds / 60,
        )
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    # In single-run mode, exit with appropriate code
    if not looped_mode:
        success_count = sum(1 for r in tick_results.values() if r.status == "success")
        failed_count = sum(1 for r in tick_results.values() if r.status == "failed")
        if success_count == 0 and failed_count > 0:
            sys.exit(1)
