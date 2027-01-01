#!/usr/bin/env python3

"""Calculate and publish stablecoin vault metrics as strict JSON.

The exporter reads cleaned hourly prices, calculates due vault metrics, and
reuses sticky records for eligible vaults that were not recalculated. It
rejects non-finite or otherwise unsupported JSON values before replacing the
public file and persisted state.

To run a standalone export:

.. code-block:: shell

    OUTPUT_JSON=/tmp/top-vaults.json VAULT_EXPORT_STATE_PATH=/tmp/vault-export-state.json VAULT_METRICS_STATE_PATH=/tmp/vault-metrics-state.json poetry run python -m eth_defi.vault.top_vaults_json

The legacy wrapper also works:

.. code-block:: shell

    OUTPUT_JSON=/tmp/top-vaults.json VAULT_EXPORT_STATE_PATH=/tmp/vault-export-state.json VAULT_METRICS_STATE_PATH=/tmp/vault-metrics-state.json poetry run python scripts/erc-4626/vault-analysis-json.py

To test out Pandas warning issues in calculate_lifetime_metrics(), enable strict warnings:

.. code-block:: shell

    PYTHONWARNINGS="error::RuntimeWarning" poetry run python -m eth_defi.vault.top_vaults_json
"""

import datetime
import json
import logging
import math
import os
import resource
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import fastsimdjson
import pandas as pd
import psutil
import pyarrow.parquet as pq
from atomicwrites import atomic_write

from eth_defi.chain import CHAIN_NAMES
from eth_defi.compat import native_datetime_utc_now
from eth_defi.core3.constants import CORE3_DATABASE_PATH
from eth_defi.core3.database import Core3Database
from eth_defi.core3.vault_protocol import build_core3_protocols_for_export
from eth_defi.erc_4626.vault_protocol.buoy.constants import BUOY_MIN_TVL_USD
from eth_defi.erc_4626.vault_protocol.d2.vault import refresh_d2_export_metadata
from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_PROTOCOL_NAME, LAGOON_PROTOCOL_NAMES
from eth_defi.erc_4626.vault_protocol.lagoon.status import LAGOON_AUTOMATIC_FLAGS
from eth_defi.feed.database import DEFAULT_VAULT_POST_DATABASE, VaultPostDatabase
from eth_defi.neutral_trade.constants import SOLANA_DATASET_CHAIN_ID
from eth_defi.neutral_trade.constants import is_public_metadata as is_neutral_trade_public_metadata
from eth_defi.research.metrics_freshness import (
    clear_period_rankings,
    compute_vault_tvl_observations,
    free_memory,
    load_metrics_state,
    partition_due_vault_ids,
    refresh_metrics_state,
    resolve_metrics_state_path,
    save_metrics_state,
)
from eth_defi.research.vault_metrics import (
    MAX_VALID_NAV,
    UNUSED_METRIC_PRICE_COLUMNS,
    StrategyCategoryExportRecord,
    VaultMetricsExport,
    calculate_hourly_returns_for_all_vaults,
    calculate_lifetime_metrics,
    cross_check_data,
    export_lifetime_row,
    extend_notes_with_vault_scan_cycle,
    resolve_lagoon_warnings,
    slugify_protocol,
)
from eth_defi.token import is_stablecoin_like, normalise_token_symbol
from eth_defi.utils import setup_console_logging
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.cost_simulation import VaultCostCandidate, get_cost_simulation_adapter
from eth_defi.vault.cost_worker import make_candidates, read_observations
from eth_defi.vault.curator import get_curator_name, identify_curator, is_protocol_curator
from eth_defi.vault.curator_export import build_curators_for_export
from eth_defi.vault.denomination import DenominationFamily
from eth_defi.vault.export_post_processing import run_vault_export_post_processors
from eth_defi.vault.flag import ABNORMAL_SHARE_PRICE, ABNORMAL_TVL, ABNORMAL_VOLATILITY, VaultFlag, is_vault_rankable
from eth_defi.vault.monad_native import monad_native_price_holds
from eth_defi.vault.risk import VaultTechnicalRisk
from eth_defi.vault.strategy_tag import BASIS_TRADE_ALIAS, STRATEGY_TAG_METADATA, StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase, VaultRow, get_pipeline_data_dir
from eth_defi.vault.withdrawal_capacity import configured_capacity_threshold, enrich_withdrawal_capacity
from eth_defi.version_info import VersionInfo

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------
# Configuration via environment variables (scalar tunables)
# --------------------------------------------------------------------
MONTHS = int(os.getenv("MONTHS", "3"))  # Time window in months
EVENT_THRESHOLD = int(os.getenv("EVENT_THRESHOLD", "5"))  # Min event count
#: Reject one-month return outliers above this absolute annualised value from
#: category-return weighting. This is deliberately not configurable: category
#: aggregates must not change because a sibling reporting script sets an env var.
MAX_CATEGORY_ANNUALISED_RETURN = 4.0

#: Minimum endpoint coverage accepted as a complete one-month category metric.
#: The underlying period is a 30-day lookback; two days of endpoint tolerance
#: accommodates sparse scans without treating young vault histories as 1M data.
MIN_CATEGORY_ONE_MONTH_COVERAGE = datetime.timedelta(days=28)
THRESHOLD_TVL = float(os.getenv("MIN_TVL", "5000"))  # Minimum TVL filter
TOP_PER_CHAIN = int(os.getenv("TOP_PER_CHAIN", "99999"))  # Top N vaults per chain

#: Per-protocol peak-NAV export threshold overrides, keyed by protocol slug.
#:
#: A vault normally has to reach :py:data:`THRESHOLD_TVL` peak NAV to enter the
#: exported dataset. Some protocols warrant a different bar. The value here
#: replaces :py:data:`THRESHOLD_TVL` for matching rows.
#:
#: ApeX Omni native vaults are small retail copy-trading leader accounts and, at
#: launch, none have yet gathered meaningful TVL (the largest currently holds
#: roughly USDT 14k, and only about two dozen clear the default USDT 5k export bar).
#: With the default USDT 5k bar the ApeX protocol page is almost empty, so during
#: the rollout period we deliberately lower the ApeX threshold to USDT 499 to give
#: the page a usable set of vaults. Revisit and raise this back towards the
#: default once ApeX vaults gain real traction.
PROTOCOL_MIN_TVL_OVERRIDES: dict[str, float] = {
    "apex": float(os.getenv("APEX_MIN_TVL", "499")),
    "buoy": float(BUOY_MIN_TVL_USD),
}


def resolve_export_threshold_tvl(record: dict, default_threshold: float) -> float:
    """Resolve the peak-NAV export threshold for one vault row.

    Most vaults use the global :py:data:`THRESHOLD_TVL`, but protocols listed
    in :py:data:`PROTOCOL_MIN_TVL_OVERRIDES` use their own bar. The lookup is by
    exported ``protocol_slug`` rather than a deployment address.

    :param record:
        Exported vault row, expected to carry ``protocol_slug``.
    :param default_threshold:
        Fallback threshold applied when no protocol override matches.
    :return:
        Peak-NAV threshold in denomination units for this row.
    """
    return PROTOCOL_MIN_TVL_OVERRIDES.get(record.get("protocol_slug"), default_threshold)


#: Warnings that only the export adds, in the order it applies them. A later
#: broken-metric note replaces an earlier one, and the depeg note is appended.
DATA_QUALITY_FLAG_NOTES: dict[VaultFlag, str] = {
    VaultFlag.abnormal_tvl: ABNORMAL_TVL,
    VaultFlag.abnormal_share_price: ABNORMAL_SHARE_PRICE,
    VaultFlag.abnormal_volatility: ABNORMAL_VOLATILITY,
    VaultFlag.depegged_denomination_token: "Denomination stablecoin {denomination} is marked as depegged",
}

#: Default output filename when no ``output_path`` is passed to :py:func:`main`.
#: Standalone calls may override it with ``OUTPUT_JSON``.
DEFAULT_OUTPUT_FILENAME = "stablecoin-vault-metrics.json"

STICKY_EXPORT_STATE_SCHEMA_VERSION = 1
STICKY_STALE_WARNING_AGE_DAYS_DEFAULT = 14
BLACKLISTED_RISK_LABEL = VaultTechnicalRisk.blacklisted.get_risk_level_name()
LEGACY_BLACKLIST_SUPPRESSION_REASONS = {"current_blacklisted_record", "stale_blacklisted_record"}


@dataclass(slots=True)
class StickyExportStats:
    """Counters emitted by sticky vault export state processing.

    The counters are intentionally small and line-oriented, because this
    script is often run from cron and pipeline logs are the first place
    operators diagnose data gaps.
    """

    #: State entries read before this run.
    loaded_state_entries: int = 0

    #: Rows passing the current peak TVL export filter.
    current_filter_passed: int = 0

    #: Current-filter rows that created a new sticky state entry.
    sticky_additions: int = 0

    #: Rows replayed from ``last_exported_record``.
    sticky_fallback_exports: int = 0

    #: Current rows that could not replace the stored fallback record.
    current_row_structural_fallbacks: int = 0

    #: Rows skipped because of structural suppression.
    structurally_suppressed_vaults: int = 0

    #: Rows carrying stale warning annotations.
    stale_warning_vaults: int = 0

    #: Exported sticky rows whose protocol slug no longer resolves in Core3.
    missing_protocol_slugs: int = 0

    #: Exported sticky rows whose curator slug no longer resolves in curator export.
    missing_curator_slugs: int = 0

    #: Previous successful run's current-filter row count.
    previous_current_filter_count: int | None = None


@dataclass(slots=True)
class StickyExportResult:
    """Result of applying sticky vault export state."""

    #: Admitted current/sticky records, before public Nest route selection.
    vaults: list[dict]

    #: Mutated state ready to be written after output JSON succeeds.
    state: dict

    #: Operator-facing counters.
    stats: StickyExportStats


@dataclass(slots=True)
class CurrentVaultRow:
    """Normalised current dataframe row for sticky export processing."""

    #: Canonical state key, ``chain_id-lowercase_address``.
    key: str

    #: JSON export row produced by :py:func:`export_lifetime_row`.
    record: dict

    #: Whether this current row can safely replace ``last_exported_record``.
    export_safe: bool

    #: Whether the row timestamp is inside the freshness warning window.
    fresh: bool


def _resolve_default_paths(data_dir: Path | None = None) -> dict[str, Path]:
    """Resolve input and output defaults under one pipeline directory.

    Standalone calls use ``DATA_DIR`` and ``OUTPUT_JSON``. An explicit
    ``data_dir`` anchors the metadata, Parquet and public-output defaults
    there without inheriting a process-wide output override.

    :param data_dir: Explicit pipeline directory, or ``None`` for environment defaults.
    :return: Data directory and default metadata, Parquet and output paths.
    """
    if data_dir is None:
        data_dir = Path(os.getenv("DATA_DIR", str(get_pipeline_data_dir()))).expanduser()
        env_output_json = os.getenv("OUTPUT_JSON")
    else:
        data_dir = Path(data_dir)
        env_output_json = None
    output_path = Path(env_output_json).expanduser() if env_output_json else data_dir / DEFAULT_OUTPUT_FILENAME
    return {
        "data_dir": data_dir,
        "vault_db_path": data_dir / "vault-metadata-db.pickle",
        "parquet_path": data_dir / "cleaned-vault-prices-1h.parquet",
        "output_path": output_path,
    }


def format_state_timestamp(ts: datetime.datetime) -> str:
    """Format a naive UTC timestamp for sticky export state.

    State files use ``Z`` suffixes for readability, while comparisons use
    naive UTC datetimes internally.

    :param ts:
        Naive UTC datetime.
    :return:
        ISO 8601 string with ``Z`` suffix.
    """
    assert ts.tzinfo is None, f"Expected naive UTC datetime, got {ts!r}"
    return ts.replace(microsecond=0).isoformat() + "Z"


def normalise_datetime_to_naive_utc(value) -> datetime.datetime | None:
    """Normalise timestamp-like values to naive UTC datetimes.

    Tz-aware Pandas and Python timestamps are converted to UTC first and
    only then stripped of tzinfo. This avoids both ``TypeError`` when
    comparing aware and naive values, and silent wall-clock shifts from
    dropping tzinfo before conversion.

    :param value:
        ``datetime``, ``pd.Timestamp``, ISO string, or null-like value.
    :return:
        Naive UTC datetime, or ``None`` for null-like values.
    """
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if pd.isna(value):
        return None

    if isinstance(value, pd.Timestamp):
        timestamp = value
    elif isinstance(value, datetime.datetime):
        timestamp = pd.Timestamp(value)
    elif isinstance(value, str):
        timestamp = pd.Timestamp(value.replace("Z", "+00:00"))
    else:
        raise TypeError(f"Unsupported timestamp value: {value!r}")

    if timestamp.tzinfo is not None:
        timestamp = timestamp.tz_convert("UTC").tz_localize(None)

    return timestamp.to_pydatetime().replace(tzinfo=None)


def make_vault_export_state_key(chain_id: int | str, address: str) -> str:
    """Create a canonical sticky export state key.

    State, dataframe rows, exported rows, and deduplication all use the
    same ``chain_id-lowercase_address`` shape.

    :param chain_id:
        Numeric chain id.
    :param address:
        EVM address, possibly checksummed.
    :return:
        Canonical state key.
    """
    if chain_id is None or address is None:
        raise ValueError("Both chain_id and address are required")
    address_text = str(address).strip()
    if not address_text:
        raise ValueError("Address cannot be empty")
    return f"{int(chain_id)}-{address_text.lower()}"


def make_vault_export_state_key_from_record(record: dict) -> str:
    """Create a sticky export state key from an exported vault record.

    :param record:
        Exported vault JSON row.
    :return:
        Canonical state key.
    """
    chain_id = record.get("chain_id")
    address = record.get("address")
    if chain_id is None or address is None:
        vault_id = record.get("id")
        if isinstance(vault_id, str) and "-" in vault_id:
            chain_id_text, address = vault_id.split("-", 1)
            chain_id = int(chain_id_text)
    return make_vault_export_state_key(chain_id, address)


def _find_stale_post_processed_vault_ids(
    vault_db: VaultDatabase,
    changed_vault_ids: set[str],
    sticky_state: dict,
) -> set[str]:
    """Find repaired attribution or native copy still stale in export records.

    Cleanup hooks can repair attribution in memory, while native editorial
    fields also change through collectors or numbered migrations. Compare their
    persisted export records so low-TVL freshness gates cannot replay old
    curator names or descriptions. Already-corrected rows keep their cadence.

    Every Lagoon row is checked, because its visibility and lifecycle change
    outside our control. Only descriptions and the flags the scanner stores are
    compared. Flags that only the export adds, such as a broken share price,
    would otherwise force the same row on every export.

    :param vault_db:
        Cleaned in-memory vault metadata database.
    :param changed_vault_ids:
        IDs reported by export post-processors.
    :param sticky_state:
        Loaded sticky export state.
    :return:
        IDs that need a fresh metrics row in this export.
    """

    stale_ids: set[str] = set()
    state_vaults = sticky_state.get("vaults", {})
    native_ids = {spec.as_string_id() for spec, row in vault_db.rows.items() if spec.chain_id == SOLANA_DATASET_CHAIN_ID and row.get("Protocol") == "Neutral Trade"}
    lagoon_ids = {spec.as_string_id() for spec, row in vault_db.rows.items() if row.get("Protocol") in LAGOON_PROTOCOL_NAMES}
    for vault_id in changed_vault_ids | native_ids | lagoon_ids:
        state_entry = state_vaults.get(vault_id)
        if not isinstance(state_entry, dict):
            continue
        last_record = state_entry.get("last_exported_record")
        if not isinstance(last_record, dict):
            stale_ids.add(vault_id)
            continue
        try:
            spec = VaultSpec.parse_string(vault_id, separator="-")
        except (TypeError, ValueError) as error:
            logger.warning("Ignoring malformed post-processor vault ID %r: %s", vault_id, error)
            continue
        row = vault_db.get(spec)
        if row is None:
            continue
        if vault_id in native_ids:
            native_copy = (row.get("_curator_slug"), normalise_vault_description(row.get("_description")), normalise_vault_short_description(row.get("_short_description")))
            previous_copy = (last_record.get("curator_slug"), last_record.get("description"), last_record.get("short_description"))
            if native_copy != previous_copy:
                stale_ids.add(vault_id)
            continue
        if vault_id in lagoon_ids:
            stored = (row.get("_description") or None, row.get("_short_description") or None, {flag.value for flag in LAGOON_AUTOMATIC_FLAGS if flag in (row.get("_flags") or ())})
            exported = (last_record.get("description") or None, last_record.get("short_description") or None, {flag.value for flag in LAGOON_AUTOMATIC_FLAGS if flag in (last_record.get("flags") or ())})
            if stored != exported:
                stale_ids.add(vault_id)
            if stored != exported or vault_id not in changed_vault_ids:
                continue
        detection = row.get("_detection_data")
        expected_features = sorted(feature.name for feature in getattr(detection, "features", set()))
        current_attribution = (
            row.get("Protocol"),
            row.get("protocol_slug"),
            row.get("Link"),
            row.get("_curator_slug") if row.get("_curator_slug") == "yearn" else None,
            expected_features,
        )
        previous_attribution = (
            last_record.get("protocol"),
            last_record.get("protocol_slug"),
            last_record.get("link"),
            last_record.get("curator_slug") if last_record.get("curator_slug") == "yearn" else None,
            sorted(last_record.get("features") or []),
        )
        if current_attribution != previous_attribution:
            stale_ids.add(vault_id)
    return stale_ids


def resolve_forced_protocol_vault_ids(vault_db: VaultDatabase) -> set[str]:
    """Select the vaults of the protocols named in ``FORCE_EXPORT_PROTOCOLS``.

    An operator sets this for the first export after a numbered migration. The
    stale-record comparison cannot see a changed curator mapping, manual note or
    manual blacklist, so low-TVL rows would keep the old values for days.

    :param vault_db: Loaded metadata database.
    :return: Vault IDs to recalculate, empty when the setting is unset.
    :raises ValueError: If a named protocol has no vaults, which means a typo.
    """
    slugs = {slug.strip().lower() for slug in os.getenv("FORCE_EXPORT_PROTOCOLS", "").split(",") if slug.strip()}
    forced: set[str] = set()
    for slug in sorted(slugs):
        # Older Lagoon rows carry the short label, which has another slug.
        vault_ids = {spec.as_string_id() for spec, row in vault_db.rows.items() if slugify_protocol(LAGOON_PROTOCOL_NAME if row.get("Protocol") in LAGOON_PROTOCOL_NAMES else row.get("Protocol") or "") == slug}
        if not vault_ids:
            raise ValueError(f"FORCE_EXPORT_PROTOCOLS names a protocol without vaults: {slug}")
        logger.info("FORCE_EXPORT_PROTOCOLS: recalculating up to %d vaults of %s", len(vault_ids), slug)
        forced |= vault_ids
    return forced


def refresh_lagoon_fallback_record(record: dict, row: VaultRow) -> None:
    """Refresh the warnings of a Lagoon record replayed from an earlier export.

    A vault without current price rows, or one whose low TVL defers its
    metrics, is republished from its last exported record. That record can
    still carry a blacklist, flags or copy that the database has since
    corrected. Refresh those from the database, and keep the historical metrics,
    the stale markers and the data-quality warnings found by that export.

    :param record: Replayed JSON record, updated in place.
    :param row: Current metadata row of the same vault.
    """
    stored_flags = {VaultFlag(flag) for flag in row.get("_flags") or ()}
    kept_flags = {flag for flag in DATA_QUALITY_FLAG_NOTES if flag in (record.get("flags") or ())}
    notes = row.get("_notes")
    for flag, warning in DATA_QUALITY_FLAG_NOTES.items():
        if flag not in kept_flags:
            continue
        if flag is VaultFlag.depegged_denomination_token:
            warning = warning.format(denomination=record.get("normalised_denomination") or record.get("denomination"))
            notes = f"{notes}; {warning}" if notes else warning
        else:
            notes = warning

    flags = stored_flags | kept_flags
    other_data = dict(record.get("other_data") or {})
    other_warnings = [entry for entry in other_data.get("vault_display_flags") or [] if entry.get("source") not in {"lagoon", "data_quality"}]
    chain_id, address = int(record["chain_id"]), record["address"]
    risk, notes, other_data["vault_display_flags"] = resolve_lagoon_warnings(address, chain_id, notes, flags, other_warnings)
    curator_slug = identify_curator(
        chain_id=chain_id,
        vault_token_symbol=row.get("Share token") or "",
        vault_name=row.get("Name") or "",
        vault_address=address,
        protocol_slug=record.get("protocol_slug"),
        manager_name=row.get("_manager_name") or "",
        declared_curator_slug=row.get("_curator_slug"),
    )
    # Rows can hold a tag that no longer exists, so do not convert to the enum.
    stored_tags = row.get("_strategy_tags")
    strategy_tags = record.get("strategy_tags") if stored_tags is None else sorted(tag.value if isinstance(tag, StrategyTag) else str(tag) for tag in stored_tags)
    record.update(
        risk=risk.get_risk_level_name() if risk else None,
        risk_numeric=risk.value if risk else None,
        flags=sorted(flag.value for flag in flags),
        notes=extend_notes_with_vault_scan_cycle(notes, record.get("vault_poll_frequency")),
        other_data=other_data,
        description=row.get("_description"),
        short_description=row.get("_short_description"),
        strategy_tags=strategy_tags,
        deposits_open=row.get("_deposits_open"),
        deposit_closed_reason=row.get("_deposit_closed_reason"),
        redemption_closed_reason=row.get("_redemption_closed_reason"),
        curator_slug=curator_slug,
        curator_name=get_curator_name(curator_slug) if curator_slug else None,
        protocol_curator=is_protocol_curator(curator_slug) if curator_slug else None,
    )


def resolve_sticky_export_state_path(data_dir: Path) -> Path:
    """Resolve the sticky export state path.

    ``VAULT_EXPORT_STATE_PATH`` is an explicit override. Otherwise all
    vault metric JSON outputs share one state file under the pipeline data
    directory.

    :param data_dir:
        Pipeline data directory.
    :return:
        State file path.
    """
    env_path = os.getenv("VAULT_EXPORT_STATE_PATH")
    if env_path:
        return Path(env_path).expanduser()
    return data_dir / "vault-export-state.json"


def make_empty_sticky_export_state(now: datetime.datetime) -> dict:
    """Create an empty sticky export state document.

    :param now:
        Current naive UTC datetime.
    :return:
        Empty state mapping.
    """
    return {
        "schema_version": STICKY_EXPORT_STATE_SCHEMA_VERSION,
        "updated_at": format_state_timestamp(now),
        "last_current_filter_count": 0,
        "vaults": {},
    }


def validate_sticky_export_state(state: dict) -> None:
    """Validate sticky export state structure.

    :param state:
        Decoded state JSON.
    """
    if not isinstance(state, dict):
        raise ValueError("Sticky export state must be a JSON object")
    if state.get("schema_version") != STICKY_EXPORT_STATE_SCHEMA_VERSION:
        raise ValueError(f"Unsupported sticky export state schema version: {state.get('schema_version')!r}")
    if not isinstance(state.get("vaults"), dict):
        raise ValueError("Sticky export state must contain a vaults object")
    if "last_current_filter_count" in state and not isinstance(state["last_current_filter_count"], int):
        raise ValueError("Sticky export state last_current_filter_count must be an integer")
    for key, entry in state["vaults"].items():
        if not isinstance(key, str) or "-" not in key:
            raise ValueError(f"Invalid sticky export state vault key: {key!r}")
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid sticky export state entry for {key}: expected object")
        status = entry.get("status")
        if status not in {"active", "suppressed"}:
            raise ValueError(f"Invalid sticky export state status for {key}: {status!r}")


def load_sticky_export_state(path: Path, now: datetime.datetime) -> dict:
    """Load sticky export state or create a new empty state.

    Corrupt existing state raises instead of being reset, because the
    sticky qualification history is production state.

    :param path:
        State file path.
    :param now:
        Current naive UTC datetime.
    :return:
        Loaded state mapping.
    """
    if not path.exists():
        return make_empty_sticky_export_state(now)
    with path.open("r", encoding="utf-8") as f:
        state = json.load(f)
    validate_sticky_export_state(state)
    return state


def save_sticky_export_state(state: dict, path: Path, *, validated: bool = False) -> None:
    """Atomically write sticky export state.

    :param state:
        State mapping.
    :param path:
        Destination path.
    :param validated:
        The exporter already checked this state before writing its public JSON.
        Standalone callers leave this false to retain strict validation.
    """
    write_strict_json(path, state, validated=validated)


def build_export_metadata(version_info: VersionInfo | None = None) -> dict:
    """Build provenance metadata shared by all vault metrics JSON outputs.

    :param version_info:
        Optional Docker image version stamp. When omitted, read the stamp from
        the running image.

    :return:
        JSON-serialisable metadata containing the exporter version information.
    """
    if version_info is None:
        version_info = VersionInfo.read_docker_version()
    return {
        "version": version_info.as_dict(),
    }


def find_non_serializable_paths(obj, path=None, results=None):
    """
    Recursively traverses a Python object (dict or list) and collects paths to non-serializable values or invalid keys.

    Args:
        obj: The object to check (dict, list, or nested combination).
        path: Current path (list of keys/indices; internal use).
        results: List to collect issues (internal use).

    Returns:
        List of tuples: (path_list, issue_description) for each problem found.
        Empty list if everything is serializable.
    """
    if path is None:
        path = []
    if results is None:
        results = []

    # Valid primitive types
    if isinstance(obj, (str, int, float, bool, type(None))):
        # Strict JSON cannot represent NaN or infinity, so reject them
        # here; this replaces the old json.dumps(allow_nan=False) backstop
        # without building a throwaway JSON string.
        if isinstance(obj, float) and not math.isfinite(obj):
            results.append((path, f"Non-finite float: {obj}"))
        return results

    # Handle lists: recurse on each element
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            new_path = path + [i]
            find_non_serializable_paths(item, new_path, results)

    # Handle dicts: check keys are strings, then recurse on values
    elif isinstance(obj, dict):
        for key, value in obj.items():
            if not isinstance(key, str):
                results.append((path + [key], f"Non-string key: {type(key).__name__}"))
            new_path = path + [key]
            find_non_serializable_paths(value, new_path, results)

    # Anything else is non-serializable
    else:
        results.append((path, f"Non-serializable type: {type(obj).__name__}"))

    return results


def is_blacklisted_risk_value(value) -> bool:
    """Check if a row or exported record risk means hard blacklist.

    Exported records serialise :py:attr:`VaultTechnicalRisk.blacklisted` as
    ``"Blacklisted"`` through ``get_risk_level_name()``. Current dataframe
    rows may still carry the enum before export.

    :param value:
        Risk enum or serialised risk value.
    :return:
        ``True`` if the value is the exact blacklist marker.
    """
    if value is VaultTechnicalRisk.blacklisted:
        return True
    if value == VaultTechnicalRisk.blacklisted.value:
        return True
    return value == BLACKLISTED_RISK_LABEL


def is_blacklisted_record(record: dict) -> bool:
    """Check if an exported vault row is blacklisted.

    :param record:
        Exported vault row.
    :return:
        ``True`` when the row carries the hard blacklist risk.
    """
    return is_blacklisted_risk_value(record.get("risk"))


def is_export_record_key_safe(record: dict) -> tuple[bool, str | None]:
    """Check if a stored exported row has the key fields needed for replay.

    :param record:
        Exported vault row.
    :return:
        ``(safe, reason)``.
    """
    try:
        make_vault_export_state_key_from_record(record)
    except (TypeError, ValueError) as e:
        return False, f"invalid_key_fields:{e}"
    return True, None


def is_current_record_export_safe(record: dict) -> tuple[bool, str | None]:
    """Check if a current row can replace the stored export record.

    Missing non-key fields are treated as a transient metadata gap for
    sticky vaults. The caller can still replay a previous
    ``last_exported_record``.

    :param record:
        Exported vault row.
    :return:
        ``(safe, reason)``.
    """
    safe, reason = is_export_record_key_safe(record)
    if not safe:
        return safe, reason
    for key in ("name", "protocol_slug"):
        if not record.get(key):
            return False, f"missing_{key}"
    return True, None


def is_row_fresh(record: dict, now: datetime.datetime, stale_warning_age_days: int) -> bool:
    """Check if an exported current row is inside the freshness warning window.

    :param record:
        Exported current row.
    :param now:
        Current naive UTC datetime.
    :param stale_warning_age_days:
        Warning age in days.
    :return:
        ``True`` when the row is fresh.
    """
    last_updated_at = normalise_datetime_to_naive_utc(record.get("last_updated_at"))
    if last_updated_at is None:
        return False
    return last_updated_at >= now - datetime.timedelta(days=stale_warning_age_days)


def copy_export_record(record: dict) -> dict:
    """Create a detached copy of an exported row.

    :param record:
        Exported row.
    :return:
        JSON-round-tripped copy.
    """
    return json.loads(json.dumps(record, allow_nan=False))


def make_current_vault_row(row: pd.Series, now: datetime.datetime, stale_warning_age_days: int) -> CurrentVaultRow:
    """Normalise one metrics dataframe row for sticky processing.

    :param row:
        Lifetime metrics dataframe row.
    :param now:
        Current naive UTC datetime.
    :param stale_warning_age_days:
        Warning age in days.
    :return:
        Normalised current row wrapper.
    """
    record = export_lifetime_row(row)
    key = make_vault_export_state_key_from_record(record)
    export_safe, _reason = is_current_record_export_safe(record)
    fresh = is_row_fresh(record, now, stale_warning_age_days)
    return CurrentVaultRow(
        key=key,
        record=record,
        export_safe=export_safe,
        fresh=fresh,
    )


def annotate_current_record(record: dict, state_entry: dict | None, fresh: bool) -> dict:
    """Annotate an exported current row.

    :param record:
        Exported row.
    :param state_entry:
        Previous or current state entry.
    :param fresh:
        Whether the row is fresh.
    :return:
        Annotated copy.
    """
    annotated = copy_export_record(record)
    if state_entry:
        annotated["first_qualified_at"] = state_entry.get("first_qualified_at")
        annotated["last_qualified_at"] = state_entry.get("last_qualified_at")
    if not fresh:
        annotated["sticky_export"] = False
        annotated["stale_export"] = False
        annotated["stale_current_row"] = True
        annotated["risk_possibly_stale"] = True
    return annotated


def annotate_sticky_record(record: dict, state_entry: dict, fresh: bool) -> dict:
    """Annotate a sticky current-row export.

    :param record:
        Exported current row.
    :param state_entry:
        Sticky state entry.
    :param fresh:
        Whether the row is fresh.
    :return:
        Annotated copy.
    """
    annotated = copy_export_record(record)
    annotated["sticky_export"] = True
    annotated["sticky_reason"] = "previously_passed_filter"
    annotated["stale_export"] = False
    annotated["first_qualified_at"] = state_entry.get("first_qualified_at")
    annotated["last_qualified_at"] = state_entry.get("last_qualified_at")
    if not fresh:
        annotated["stale_current_row"] = True
        annotated["risk_possibly_stale"] = True
    return annotated


def annotate_fallback_record(record: dict, state_entry: dict, fallback_reason: str | None = None) -> dict:
    """Annotate a stale fallback export.

    :param record:
        Stored ``last_exported_record``.
    :param state_entry:
        Sticky state entry.
    :param fallback_reason:
        Optional reason for fallback.
    :return:
        Annotated copy.
    """
    annotated = copy_export_record(record)
    # A sticky row is not current adapter certification.  Never replay a
    # previous positive manager capability when the live scan is unavailable.
    annotated["deposit_manager"] = None
    # Policy information has the same freshness requirement as capability
    # information. The fallback record may be several scanner deployments old,
    # so do not present a positive caller-admission claim as current.
    annotated["deposit_permission"] = "unknown"
    annotated["whitelist"] = {"status": "unknown", "notes": None}
    annotated["sticky_export"] = True
    annotated["sticky_reason"] = "previously_passed_filter"
    annotated["stale_export"] = True
    annotated["stale_since"] = state_entry.get("stale_since")
    annotated["risk_possibly_stale"] = True
    annotated["first_qualified_at"] = state_entry.get("first_qualified_at")
    annotated["last_qualified_at"] = state_entry.get("last_qualified_at")
    # Rankings are computed over the vaults recalculated in the same run, so
    # a replayed record carries ranks from a different vault universe that
    # would duplicate and devalue current curator ranks.
    clear_period_rankings(annotated)
    if fallback_reason:
        annotated["fallback_reason"] = fallback_reason
    return annotated


def make_state_entry_from_current_row(
    current_row: CurrentVaultRow,
    now_text: str,
    threshold_tvl: float,
    existing_entry: dict | None = None,
) -> dict:
    """Create or update sticky state for an exported current row.

    :param current_row:
        Current row wrapper.
    :param now_text:
        Current timestamp formatted for state.
    :param threshold_tvl:
        Active ``MIN_TVL`` threshold.
    :param existing_entry:
        Previous state entry.
    :return:
        Updated state entry.
    """
    entry = dict(existing_entry or {})
    entry["chain_id"] = int(current_row.record["chain_id"])
    entry["address"] = str(current_row.record["address"]).lower()
    entry["status"] = "active"
    entry.pop("suppression_reason", None)
    entry.pop("suppressed_at", None)
    entry.setdefault("first_qualified_at", now_text)
    entry["last_exported_at"] = now_text
    if current_row.record.get("peak_nav") is not None and current_row.record["peak_nav"] >= threshold_tvl:
        entry["qualification"] = {
            "min_tvl": threshold_tvl,
            "peak_nav": current_row.record.get("peak_nav"),
        }
    if current_row.fresh:
        entry["last_fresh_row_at"] = now_text
        entry["stale_since"] = None
    entry["last_exported_record"] = copy_export_record(current_row.record)
    return entry


def mark_state_entry_suppressed(
    state: dict,
    key: str,
    reason: str,
    now_text: str,
    current_row: CurrentVaultRow | None = None,
    threshold_tvl: float | None = None,
) -> None:
    """Persist structural suppression for a vault.

    :param state:
        Sticky export state.
    :param key:
        Canonical vault key.
    :param reason:
        Suppression reason.
    :param now_text:
        Current timestamp formatted for state.
    :param current_row:
        Current row, if available.
    :param threshold_tvl:
        Active ``MIN_TVL`` threshold, if the current row qualified.
    """
    entry = dict(state["vaults"].get(key, {}))
    if current_row is not None:
        entry.setdefault("chain_id", int(current_row.record["chain_id"]))
        entry.setdefault("address", str(current_row.record["address"]).lower())
        entry.setdefault("first_qualified_at", now_text)
        entry.setdefault("last_qualified_at", now_text)
        entry.setdefault(
            "qualification",
            {
                "min_tvl": threshold_tvl,
                "peak_nav": current_row.record.get("peak_nav"),
            },
        )
    entry["status"] = "suppressed"
    entry["suppression_reason"] = reason
    entry["suppressed_at"] = now_text
    state["vaults"][key] = entry


def add_exported_vault(vaults_by_key: dict[str, tuple[int, dict]], key: str, priority: int, record: dict) -> None:
    """Add a vault export row with deterministic deduplication.

    Higher priority wins. The priority rule is a safety net for malformed
    duplicate inputs, because normal current/sticky paths are intended to
    be mutually exclusive. Normalise descriptions before publication, including
    reused sticky records and native vaults that bypass the ERC-4626 scanner.
    Short descriptions retain only their first sentence.

    :param vaults_by_key:
        Accumulator keyed by canonical vault key.
    :param key:
        Canonical vault key.
    :param priority:
        Priority number, higher wins.
    :param record:
        Export row.
    """
    existing = vaults_by_key.get(key)
    if existing is None or priority > existing[0]:
        if "description" in record:
            record["description"] = normalise_vault_description(record["description"])
        if "short_description" in record:
            record["short_description"] = normalise_vault_short_description(record["short_description"])
        vaults_by_key[key] = (priority, record)


def select_preferred_nest_routes(vaults: list[dict]) -> Iterator[dict]:
    """Publish one eligible chain and deposit route per Nest share token.

    Nest's `ERC-7575 entrypoints <https://docs.nest.credit/developers/smart-contracts>`_
    share a token across deposit assets and chains. Prefer Plume, then Ethereum,
    then other chains alphabetically by their canonical display name. Within
    the chosen chain, prefer USDC, then USDT, then pUSD, normalising bridged
    symbols and using the entrypoint address to break ties deterministically.
    Other assets rank last. Select only among admitted export records, including
    sticky records whose dates and stale flags remain intact. Preserve the
    selected chain's own TVL and returns rather than aggregating other chains.
    Keep the product's first position without changing scanner state. Records
    without a share token or chain identity remain separate.

    Apply this after sticky replay and before public aggregates, so cached
    alternative chain and deposit routes cannot restore repeated listings.

    :param vaults:
        Current and sticky JSON records with ``protocol_slug``, ``chain_id``,
        ``share_token_address``, ``denomination`` and ``address`` fields.
    :return:
        Selected records, including every non-Nest record unchanged.
    """
    preference = {"USDC": 0, "USDT": 1, "PUSD": 2}
    chain_preference = {98866: 0, 1: 1}

    def route_rank(record: dict) -> tuple[int, str, int, int, str]:
        """Rank a route by chain, deposit asset and entrypoint address.

        Canonical chain names make alphabetical fallback stable even when a
        cached row omits its display name or uses a different casing.

        :param record: Nest export record with a known chain identity.
        :return: Deterministic comparison key, with preferred chains first.
        """
        chain_id = int(record["chain_id"])
        chain_name = CHAIN_NAMES.get(chain_id, record.get("chain") or str(chain_id))
        return (
            chain_preference.get(chain_id, 2),
            chain_name.casefold(),
            chain_id,
            preference.get(normalise_token_symbol(record.get("denomination")), 3),
            record["address"].lower(),
        )

    selected: list[dict] = []
    pool_positions: dict[str, int] = {}
    for record in vaults:
        share_token = record.get("share_token_address")
        chain_id = record.get("chain_id")
        if record.get("protocol_slug") != "nest" or not share_token or chain_id is None:
            selected.append(record)
            continue

        pool = share_token.lower()
        position = pool_positions.get(pool)
        if position is None:
            pool_positions[pool] = len(selected)
            selected.append(record)
            continue

        previous = selected[position]
        if route_rank(record) < route_rank(previous):
            selected[position] = record

    yield from selected


def apply_sticky_export_state(
    lifetime_data_df: pd.DataFrame,
    state: dict,
    *,
    now: datetime.datetime,
    threshold_tvl: float,
    stale_warning_age_days: int,
) -> StickyExportResult:
    """Apply append-biased sticky export state to lifetime metrics.

    Current rows passing the peak TVL filter qualify a vault forever.
    Later missing, stale, below-threshold, or structurally incomplete rows
    do not make a previously qualified vault disappear unless exact
    invalid-fallback suppression applies.

    :param lifetime_data_df:
        Calculated lifetime metrics.
    :param state:
        Mutable sticky export state.
    :param now:
        Current naive UTC datetime.
    :param threshold_tvl:
        Active default peak TVL export threshold. Per-protocol overrides may
        apply per row via :py:func:`resolve_export_threshold_tvl`.
    :param stale_warning_age_days:
        Warning age in days.
    :return:
        Admitted vault records before public route selection, mutated state,
        and counters. State timestamps describe candidate-record preparation;
        a retained Nest entrypoint need not appear in the public vault list.
    """
    validate_sticky_export_state(state)
    now_text = format_state_timestamp(now)
    state_vaults = state["vaults"]
    stats = StickyExportStats(
        loaded_state_entries=len(state_vaults),
        previous_current_filter_count=state.get("last_current_filter_count"),
    )
    current_rows: dict[str, CurrentVaultRow] = {}

    for _, row in lifetime_data_df.iterrows():
        try:
            current_row = make_current_vault_row(row, now, stale_warning_age_days)
        except (TypeError, ValueError) as e:
            logger.warning("Skipping metrics row with invalid vault identity: %s", e)
            continue
        current_rows[current_row.key] = current_row

    current_filter_rows = [current_row for current_row in current_rows.values() if current_row.record.get("peak_nav") is not None and current_row.record["peak_nav"] >= resolve_export_threshold_tvl(current_row.record, threshold_tvl)]
    stats.current_filter_passed = len(current_filter_rows)

    vaults_by_key: dict[str, tuple[int, dict]] = {}

    for current_row in current_filter_rows:
        key = current_row.key
        existing_entry = state_vaults.get(key)

        if existing_entry and existing_entry.get("status") == "suppressed" and not current_row.export_safe:
            stats.structurally_suppressed_vaults += 1
            continue

        if not current_row.export_safe:
            continue
        else:
            is_new_entry = existing_entry is None
            entry = make_state_entry_from_current_row(current_row, now_text, resolve_export_threshold_tvl(current_row.record, threshold_tvl), existing_entry)
            entry["last_qualified_at"] = now_text
            state_vaults[key] = entry
            annotated = annotate_current_record(current_row.record, entry, current_row.fresh)
            if not current_row.fresh:
                stats.stale_warning_vaults += 1
            if is_new_entry:
                stats.sticky_additions += 1
            add_exported_vault(vaults_by_key, key, 30, annotated)

    for key, entry in list(state_vaults.items()):
        if entry.get("status") != "active":
            if entry.get("suppression_reason") in LEGACY_BLACKLIST_SUPPRESSION_REASONS:
                current_row = current_rows.get(key)
                if current_row and current_row.export_safe and is_blacklisted_record(current_row.record):
                    entry = make_state_entry_from_current_row(current_row, now_text, resolve_export_threshold_tvl(current_row.record, threshold_tvl), entry)
                    state_vaults[key] = entry
                    annotated = annotate_sticky_record(current_row.record, entry, current_row.fresh)
                    if not current_row.fresh:
                        stats.stale_warning_vaults += 1
                    add_exported_vault(vaults_by_key, key, 20 if current_row.fresh else 10, annotated)
                    continue

                fallback_record = entry.get("last_exported_record")
                fallback_safe = isinstance(fallback_record, dict) and bool(fallback_record)
                if fallback_safe:
                    fallback_safe, _reason = is_export_record_key_safe(fallback_record)
                if fallback_safe and is_blacklisted_record(fallback_record):
                    entry["status"] = "active"
                    entry.pop("suppression_reason", None)
                    entry.pop("suppressed_at", None)
                    if entry.get("stale_since") is None:
                        entry["stale_since"] = now_text
                    entry["last_exported_at"] = now_text
                    state_vaults[key] = entry
                    annotated = annotate_fallback_record(fallback_record, entry, "legacy_blacklist_suppression_recovered")
                    stats.sticky_fallback_exports += 1
                    stats.stale_warning_vaults += 1
                    add_exported_vault(vaults_by_key, key, 5, annotated)
                    continue
            continue
        if key in vaults_by_key:
            continue
        current_row = current_rows.get(key)
        fallback_reason = None
        if current_row and current_row.export_safe:
            entry = make_state_entry_from_current_row(current_row, now_text, resolve_export_threshold_tvl(current_row.record, threshold_tvl), entry)
            state_vaults[key] = entry
            annotated = annotate_sticky_record(current_row.record, entry, current_row.fresh)
            if not current_row.fresh:
                stats.stale_warning_vaults += 1
            add_exported_vault(vaults_by_key, key, 20 if current_row.fresh else 10, annotated)
            continue

        if current_row and not current_row.export_safe:
            fallback_reason = "current_row_structurally_unsafe"
            stats.current_row_structural_fallbacks += 1

        fallback_record = entry.get("last_exported_record")
        fallback_safe = isinstance(fallback_record, dict) and bool(fallback_record)
        if fallback_safe:
            fallback_safe, _reason = is_export_record_key_safe(fallback_record)

        if not fallback_safe:
            mark_state_entry_suppressed(state, key, "invalid_last_exported_record", now_text)
            stats.structurally_suppressed_vaults += 1
            vaults_by_key.pop(key, None)
            continue

        if entry.get("stale_since") is None:
            entry["stale_since"] = now_text
        entry["last_exported_at"] = now_text
        annotated = annotate_fallback_record(fallback_record, entry, fallback_reason)
        stats.sticky_fallback_exports += 1
        stats.stale_warning_vaults += 1
        add_exported_vault(vaults_by_key, key, 5, annotated)

    state["last_current_filter_count"] = stats.current_filter_passed
    state["updated_at"] = now_text
    vaults = [record for _, record in vaults_by_key.values()]
    for record in vaults:
        if record.get("protocol_slug") == "pear" and isinstance(name := record.get("name"), str):
            # The receipt token adds a redundant brand prefix. Edit the public
            # name after replay so both fresh and cached rows keep their URLs.
            record["name"] = name.removeprefix("Pear Vault ")
        elif record.get("protocol_slug") == "d2-finance":
            refresh_d2_export_metadata(record, VaultSpec.parse_string(make_vault_export_state_key_from_record(record), separator="-"))
    return StickyExportResult(
        vaults=vaults,
        state=state,
        stats=stats,
    )


def validate_strict_json_serialisable(obj: dict) -> None:
    """Validate JSON serialisability with strict NaN handling.

    :param obj:
        Object to validate.
    """
    results = find_non_serializable_paths(obj)
    if results:
        logger.error("Found non-serializable values in output data:")
        for path, issue in results:
            path_str = " -> ".join(str(p) for p in path)
            logger.error(" - Path: %s: %s", path_str, issue)
        raise ValueError("Non-serializable values found; aborting JSON export.")


def write_strict_json(path: Path, payload: dict, *, validated: bool = False) -> None:
    """Atomically write validated JSON, preferring the fast byte encoder.

    Use the standard library for valid payloads that the fast encoder cannot
    write, such as objects containing integers wider than 64 bits.

    :param path: Destination JSON path.
    :param payload: JSON object to write.
    :param validated: Caller has already run strict path-aware validation.
    :return: ``None`` after replacing the file atomically.
    """
    if not validated:
        validate_strict_json_serialisable(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        encoded = fastsimdjson.dumpb(payload, option=fastsimdjson.OPT_INDENT_2)
    except TypeError as error:
        logger.warning("Using standard JSON encoder for %s: %s", path, error)
        with atomic_write(str(path), mode="w", overwrite=True, encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False, allow_nan=False)
    else:
        with atomic_write(str(path), mode="wb", overwrite=True) as handle:
            handle.write(encoded)


def add_strategy_tag_aliases(vaults: list[dict]) -> None:
    """Publish the Basis trade alias on current and cached Carry trade records.

    Apply aliases after loading cached export records so carry vaults pick up
    the public tag on the next export without requiring a scanner refresh.

    :param vaults: Public vault records to update in place.
    """
    for vault in vaults:
        tags = vault.get("strategy_tags")
        if isinstance(tags, list) and StrategyTag.carry_trade.value in tags and BASIS_TRADE_ALIAS not in tags:
            vault["strategy_tags"] = [*tags, BASIS_TRADE_ALIAS]


def build_strategy_categories_for_export(vaults: list[dict]) -> dict[str, StrategyCategoryExportRecord]:
    """Build public strategy-category labels and aggregates for exported vaults.

    Every :class:`~eth_defi.vault.strategy_tag.StrategyTag` is included, even
    if no current exported vault uses it, so consumers have a stable category
    catalogue. A vault contributes its full current USD TVL to each of its
    additive tags. Category aggregates exclude blacklisted and stale vaults as
    well as broken TVL values. A vault whose flags keep it out of the rankings,
    such as a paused Lagoon vault, counts towards TVL but not the average return;
    the annualised one-month return is weighted only
    by eligible vaults with at least 28 days of bounded one-month observations.
    Net annualised return is used when known, with gross return as the
    documented fallback.

    :param vaults:
        JSON-safe exported vault records, each optionally carrying strategy
        tags and one-month metrics.
    :return:
        Category records keyed by stable strategy-tag values.
    """
    categories: dict[str, StrategyCategoryExportRecord] = {
        tag.value: {
            "label": metadata["label"],
            "description": metadata["description"],
            "vault_count": 0,
            "tvl_usd": 0.0,
            "one_month_apy": None,
        }
        for tag, metadata in STRATEGY_TAG_METADATA.items()
    }
    apy_weighted_totals = {tag.value: 0.0 for tag in StrategyTag}
    apy_weights = {tag.value: 0.0 for tag in StrategyTag}

    for vault in vaults:
        is_stale = vault.get("stale_export") is True or vault.get("stale_current_row") is True
        if is_blacklisted_record(vault) or is_stale:
            continue

        raw_tags = vault.get("strategy_tags")
        if not isinstance(raw_tags, list):
            continue

        tags = set()
        for raw_tag in raw_tags:
            try:
                tags.add(StrategyTag(raw_tag))
            except (TypeError, ValueError):
                # A historical sticky row can contain an obsolete tag. It has
                # no description in this version of the public catalogue.
                continue

        current_nav = vault.get("current_nav")
        valid_current_nav = isinstance(current_nav, (int, float)) and not isinstance(current_nav, bool)
        current_nav_float = float(current_nav) if valid_current_nav else None
        if current_nav_float is not None and (not math.isfinite(current_nav_float) or current_nav_float < 0):
            current_nav_float = None
        if current_nav_float is None or current_nav_float > MAX_VALID_NAV:
            continue

        one_month_cagr_net = vault.get("one_month_cagr_net")
        one_month_cagr = one_month_cagr_net if one_month_cagr_net is not None else vault.get("one_month_cagr")
        valid_one_month_cagr = isinstance(one_month_cagr, (int, float)) and not isinstance(one_month_cagr, bool)
        one_month_apy = float(one_month_cagr) if valid_one_month_cagr else None
        has_complete_one_month_metric = is_vault_rankable(vault.get("flags")) and _has_complete_bounded_one_month_metric(vault, one_month_apy)

        for tag in tags:
            category = categories.get(tag.value)
            if category is None:
                # Keep historic sticky rows exportable if a newer enum value
                # reaches this code before its maintained public description.
                # The catalogue-coverage test still requires the description
                # to be added before this version can be released.
                continue
            category["vault_count"] += 1
            category["tvl_usd"] += current_nav_float
            if has_complete_one_month_metric:
                apy_weighted_totals[tag.value] += current_nav_float * one_month_apy
                apy_weights[tag.value] += current_nav_float

    for tag_value, category in categories.items():
        if apy_weights[tag_value] > 0:
            category["one_month_apy"] = apy_weighted_totals[tag_value] / apy_weights[tag_value]

    categories[BASIS_TRADE_ALIAS] = categories[StrategyTag.carry_trade.value] | {
        "label": "Basis trade",
        "description": "Basis trade is an alias for [Carry trade](https://tradingstrategy.ai/vaults/strategies/carry-trade).",
    }
    return categories


def _has_complete_bounded_one_month_metric(vault: dict, annualised_return: float | None) -> bool:
    """Check whether a vault has a usable one-month return for category weighting.

    The public row uses zero as a backwards-compatible sentinel when a
    one-month calculation was unavailable. Require the accompanying period
    diagnostics so that sentinel does not become a genuine zero-return sample.
    A successful metric for a young vault may cover only three days, so require
    month-scale endpoint coverage as well.

    :param vault:
        JSON-safe exported vault record.
    :param annualised_return:
        Net-or-gross annualised one-month return selected for the record.
    :return:
        ``True`` for a complete finite return within the export bound.
    """
    one_month_samples = vault.get("one_month_samples")
    has_samples = isinstance(one_month_samples, (int, float)) and not isinstance(one_month_samples, bool) and one_month_samples > 0
    try:
        one_month_start = normalise_datetime_to_naive_utc(vault.get("one_month_start"))
        one_month_end = normalise_datetime_to_naive_utc(vault.get("one_month_end"))
    except (TypeError, ValueError):
        return False
    has_full_coverage = one_month_start is not None and one_month_end is not None and one_month_end - one_month_start >= MIN_CATEGORY_ONE_MONTH_COVERAGE
    return annualised_return is not None and math.isfinite(annualised_return) and abs(annualised_return) <= MAX_CATEGORY_ANNUALISED_RETURN and has_samples and has_full_coverage


def append_strategy_categories_to_export(output_data: dict, vaults: list[dict]) -> bool:
    """Attach best-effort strategy categories without blocking the vault export.

    The all-chains scanner publishes its top-vaults JSON through this module.
    Category aggregation is useful supplementary data, but must never prevent
    the established vault, curator, and risk exports from being written and
    uploaded when a malformed historical row or a future category change is
    encountered.

    :param output_data:
        JSON export mapping to enrich in place.
    :param vaults:
        JSON-safe exported vault records used to calculate category aggregates.
    :return:
        ``True`` when the ``categories`` key was attached, otherwise ``False``.
    """
    output_data.pop("categories", None)
    try:
        output_data["categories"] = build_strategy_categories_for_export(vaults)
    except Exception:
        # This is intentionally a fail-open boundary: category data is
        # supplementary and must never stop established vault exports.
        logger.exception("Strategy category export failed; publishing vault JSON without categories")
        return False
    return True


@dataclass(slots=True)
class _PhaseDiagnostics:
    """Track elapsed time and process memory between export phases."""

    #: Start of the current phase on the monotonic clock.
    started_at: float
    #: Process major page-fault counter at phase start.
    major_faults: int

    @classmethod
    def start(cls) -> "_PhaseDiagnostics":
        """Capture the initial process counters for this export.

        :return: Diagnostics state ready for the first phase boundary.
        """
        return cls(time.perf_counter(), resource.getrusage(resource.RUSAGE_SELF).ru_majflt)

    def log(self, phase: str) -> None:
        """Log one completed phase and reset counters for the next phase.

        :param phase: Human-readable name of the phase just completed.
        :return: ``None`` after emitting the diagnostic record.
        """
        now = time.perf_counter()
        major_faults = resource.getrusage(resource.RUSAGE_SELF).ru_majflt
        rss_gib = psutil.Process().memory_info().rss / (1024**3)
        logger.info("Phase %s complete: %.2fs, RSS %.1f GiB, process major faults +%d", phase, now - self.started_at, rss_gib, major_faults - self.major_faults)
        self.started_at = now
        self.major_faults = major_faults


def main(
    data_dir: Path | None = None,
    vault_db_path: Path | None = None,
    parquet_path: Path | None = None,
    output_path: Path | None = None,
    core3_db_path: Path | None = None,
    feed_db_path: Path | None = None,
    force_vault_ids: set[str] | None = None,
    *,
    simulation_candidates: list[VaultCostCandidate] | None = None,
) -> VaultMetricsExport:
    """Main execution function for vault analysis and JSON export.

    All path arguments are independently overridable. Passing only
    ``data_dir`` anchors the metadata, Parquet and public-output defaults
    there. The sticky and metrics state paths have separate environment
    overrides for intentional alternate pipelines.

    Before metrics are calculated, the in-memory metadata passes through the
    registered best-effort export cleanup hooks. Hook failures are logged and
    contained so this function can still publish the existing vault data.

    Stablecoin eligibility and TVL thresholds use the catalogue's canonical
    vault IDs to match the cleaned Parquet. Pear's checksummed detection
    addresses previously excluded its vaults from this selection.

    :param data_dir:
        Pipeline data directory. When ``None``, falls back to the
        ``DATA_DIR`` env var (default ``~/.tradingstrategy/vaults``).
        Anchors metadata, Parquet and public-output defaults when those
        paths are also ``None``. An explicit directory ignores ``OUTPUT_JSON``;
        callers can override the public path with ``output_path``.

    :param vault_db_path:
        Path to the vault metadata pickle. When ``None``, defaults to
        ``data_dir / "vault-metadata-db.pickle"``.

    :param parquet_path:
        Path to the cleaned vault prices parquet. When ``None``,
        defaults to ``data_dir / "cleaned-vault-prices-1h.parquet"``.

    :param output_path:
        Destination JSON path. When ``None``, defaults to
        ``data_dir / DEFAULT_OUTPUT_FILENAME``. A call with no explicit
        ``data_dir`` honours ``OUTPUT_JSON`` for standalone exports.

    :param core3_db_path:
        Path to the Core3 risk intelligence DuckDB database.
        When ``None``, resolved from ``CORE3_DATABASE_PATH`` env var,
        then the default constant. The database is only opened if the
        resolved file exists on disk.

    :param feed_db_path:
        Path to the vault post feed DuckDB database.
        When ``None``, resolved from ``FEED_DB_PATH`` env var,
        falling back to ``DB_PATH`` (used by the feed collector),
        then :py:data:`~eth_defi.feed.database.DEFAULT_VAULT_POST_DATABASE`.
        The database is only opened if the resolved file exists on disk.

    :param force_vault_ids:
        Vault identities whose metadata was repaired, formatted as
        ``chain_id-address``. Recalculate their existing price observations
        even when the metrics freshness cache would otherwise replay an old
        classification. Normal TVL qualification still applies.
    :param simulation_candidates:
        Optional caller-owned list to extend with the vaults eligible for
        cost simulation. :func:`~eth_defi.vault.post_processing.export_top_vaults_json`
        uses these rows after upload so its inventory follows the same TVL
        and sticky publication rules as this export.
    """
    defaults = _resolve_default_paths(data_dir)
    data_dir = defaults["data_dir"]
    vault_db_path = Path(vault_db_path) if vault_db_path is not None else defaults["vault_db_path"]
    parquet_path = Path(parquet_path) if parquet_path is not None else defaults["parquet_path"]
    output_path = Path(output_path) if output_path is not None else defaults["output_path"]

    now = native_datetime_utc_now()
    phase_diagnostics = _PhaseDiagnostics.start()
    sticky_state_path = resolve_sticky_export_state_path(data_dir)
    stale_warning_age_days = int(os.getenv("STICKY_STALE_WARNING_AGE_DAYS", str(STICKY_STALE_WARNING_AGE_DAYS_DEFAULT)))
    sticky_state = load_sticky_export_state(sticky_state_path, now)

    # --------------------------------------------------------------------
    # Step 2: Load database and parquet price data
    # --------------------------------------------------------------------
    vault_db = VaultDatabase.read(vault_db_path)
    changed_vault_ids = run_vault_export_post_processors(vault_db)

    # The freshness gate needs only identity and TVL columns, so read those
    # first instead of materialising the full wide frame. The parquet
    # stores the timestamp index as a column, hence the -1.
    gate_df = pd.read_parquet(parquet_path, columns=["timestamp", "id", "chain", "address", "total_assets"])
    chains = gate_df["chain"].unique()
    price_columns = pq.read_metadata(parquet_path).num_columns - 1

    logger.info("Loaded %d vault metadata entries and %d price rows across %d chains from %s to %s; price columns: %d", len(vault_db), len(gate_df), len(chains), gate_df.index.min(), gate_df.index.max(), price_columns)

    # Fail closed for revoked native approvals, including stale cleaned rows
    # and sticky records from an earlier successful catalogue observation.
    native_prefix = f"{SOLANA_DATASET_CHAIN_ID}-solana-vault-"
    approved_native_ids = {spec.as_string_id() for spec, row in vault_db.rows.items() if spec.chain_id == SOLANA_DATASET_CHAIN_ID and is_neutral_trade_public_metadata(row)}
    gate_df = gate_df[~gate_df["id"].str.startswith(native_prefix) | gate_df["id"].isin(approved_native_ids)]
    for native_id in list(sticky_state.get("vaults", {})):
        if native_id.startswith(native_prefix) and native_id not in approved_native_ids:
            del sticky_state["vaults"][native_id]

    # Issue #1915 also applies to the sticky export cache, which can retain
    # previous headline metrics when current history is missing. Remove held
    # IDs from both inputs so stale figures cannot republish the vaults.
    held_monad_ids = {spec.as_string_id() for spec in monad_native_price_holds(vault_db_path.parent)}
    gate_df = gate_df.loc[~gate_df["id"].isin(held_monad_ids)]
    for vault_id in held_monad_ids:
        sticky_state["vaults"].pop(vault_id, None)

    errors = cross_check_data(
        vault_db,
        gate_df,
    )
    assert errors == 0, f"Data Cross-check found: {errors} errors"
    phase_diagnostics.log("parquet-read")

    usd_vaults_by_id = {spec.as_string_id(): row for spec, row in vault_db.rows.items() if is_stablecoin_like(row["Denomination"])}
    logger.info("The report covers %d stablecoin-denominated vaults out of %d total vaults", len(usd_vaults_by_id), len(vault_db))

    allowed_vault_id_set = set(usd_vaults_by_id)
    stablecoin_mask = gate_df["id"].isin(allowed_vault_id_set)
    logger.info("Filtered stablecoin-denominated price data has %d rows", int(stablecoin_mask.sum()))

    # Freshness gate: recalculate low-TVL vaults only every
    # LOW_TVL_METRICS_MAX_AGE. Skipped vaults that were previously exported
    # are replayed by the sticky export state below, preserving their
    # original per-vault generated_at; never-exported skipped vaults
    # contribute nothing to the export, exactly as when they are computed.
    metrics_state_path = resolve_metrics_state_path(data_dir)
    metrics_state = load_metrics_state(metrics_state_path, now)
    seen_vault_ids = set(gate_df["id"].astype(str).unique()) & allowed_vault_id_set
    current_tvl_by_id, peak_tvl_by_id = compute_vault_tvl_observations(gate_df)
    # Release the gate frame before the due-filtered read allocates.
    del gate_df
    free_memory()
    family_by_id = {vault_id: DenominationFamily.stablecoin.value for vault_id in seen_vault_ids}
    export_threshold_by_id = {vault_id: resolve_export_threshold_tvl({"protocol_slug": slugify_protocol(row["Protocol"])}, THRESHOLD_TVL) for vault_id, row in usd_vaults_by_id.items()}
    due_vault_ids, skipped_vault_ids = partition_due_vault_ids(
        seen_vault_ids,
        metrics_state,
        current_tvl_by_id,
        peak_tvl_by_id,
        family_by_id,
        export_threshold_by_id,
        now,
    )
    forced_vault_ids = (_find_stale_post_processed_vault_ids(vault_db, changed_vault_ids, sticky_state) | (force_vault_ids or set()) | resolve_forced_protocol_vault_ids(vault_db)) & seen_vault_ids
    due_vault_ids.update(forced_vault_ids)
    skipped_vault_ids.difference_update(forced_vault_ids)
    if forced_vault_ids:
        logger.info("Vault metadata repairs forced %d rows through metrics", len(forced_vault_ids))
    logger.info("Metrics freshness: %d vaults due, %d low-TVL vaults still fresh", len(due_vault_ids), len(skipped_vault_ids))

    # Read the full frame only for the due vaults: steady-state runs
    # materialise roughly half the rows. The empty-string sentinel covers
    # an all-fresh run without a special empty-frame path.
    metric_price_columns = [name for name in pq.read_schema(parquet_path).names if name not in UNUSED_METRIC_PRICE_COLUMNS]
    prices_df = pd.read_parquet(parquet_path, columns=metric_price_columns, filters=[("id", "in", due_vault_ids or [""])])
    free_memory()
    logger.info("Due-filtered hourly price rows: %d", len(prices_df))
    phase_diagnostics.log("due-filtered-read")

    if prices_df.empty:
        returns_df = prices_df
    else:
        returns_df = calculate_hourly_returns_for_all_vaults(prices_df)

    # Daily closing prices are appropriate for state-delta flows, but using
    # them as the return endpoints loses the first observation day's PnL.
    price_observations = prices_df[["id", "share_price", "total_assets", "block_number"]]

    # Free the due-filtered price frame before the memory-peak metrics
    # phase; nothing below needs it.
    del prices_df
    free_memory()
    phase_diagnostics.log("daily-prep")

    # Build Core3 protocol-level risk data up front, so it can be attached
    # both per-vault (compact ``core3`` summary inside each vault record) and
    # at the top level of the export (full ``core3_protocols`` dict).
    # Core3 records are keyed by our internal protocol slug.
    core3_protocols = {}
    if core3_db_path is None:
        db_path_env = os.getenv("CORE3_DATABASE_PATH")
        if db_path_env:
            core3_db_path = Path(db_path_env).expanduser()
        else:
            core3_db_path = CORE3_DATABASE_PATH
    all_protocol_slugs = {slugify_protocol(v["Protocol"]) for v in vault_db.values()}

    if core3_db_path.exists():
        core3_db = Core3Database(core3_db_path)
        try:
            logger.info("Opened Core3 risk database at %s with %d projects", core3_db_path, core3_db.get_project_count())
            # Derive protocol slugs directly from vault metadata (slugify_vaults
            # has not run yet at this point, so compute the slug from "Protocol").
            core3_protocols = build_core3_protocols_for_export(core3_db, all_protocol_slugs)
        finally:
            core3_db.close()

    lifetime_data_df = calculate_lifetime_metrics(
        returns_df,
        vault_db,
        core3_protocols=core3_protocols,
        price_observations=price_observations,
    )

    logger.info("Calculated lifetime metrics for %d vaults with %d columns", len(lifetime_data_df), len(lifetime_data_df.columns))
    computed_vault_ids = set(lifetime_data_df["id"].astype(str)) if len(lifetime_data_df) else set()

    # Free the daily-returns frame before sticky processing and export.
    del returns_df, price_observations
    free_memory()
    phase_diagnostics.log("metrics")

    sticky_result = apply_sticky_export_state(
        lifetime_data_df,
        sticky_state,
        now=now,
        threshold_tvl=THRESHOLD_TVL,
        stale_warning_age_days=stale_warning_age_days,
    )
    for record in sticky_result.vaults:
        if record.get("stale_export") and record.get("protocol") in LAGOON_PROTOCOL_NAMES:
            row = vault_db.rows.get(VaultSpec.parse_string(make_vault_export_state_key_from_record(record), separator="-"))
            if row is not None:
                refresh_lagoon_fallback_record(record, row)
    cost_candidates = make_candidates(sticky_result.vaults, usd_vaults_by_id)
    if simulation_candidates is not None:
        simulation_candidates.extend(cost_candidates)
    vaults = list(select_preferred_nest_routes(sticky_result.vaults))
    try:
        costs = read_observations(vault_db_path.parent, cost_candidates)
    except (ValueError, sqlite3.Error, OSError):
        logger.exception("Could not read the vault cost observation store")
        costs = {}
    for record in vaults:
        vault_id = make_vault_export_state_key_from_record(record)
        cost = costs.get(vault_id, {})
        if cost:
            record["transaction_costs"] = cost
        protocol = record.get("protocol_slug")
        if isinstance(protocol, str):
            # Resolve from catalogue metadata even on a sticky fallback, which
            # can carry adapter policy state without a current cost candidate.
            metadata = usd_vaults_by_id.get(vault_id, {})
            features = metadata.get("features") or getattr(metadata.get("_detection_data"), "features", None)
            if adapter := get_cost_simulation_adapter(protocol, features):
                adapter.apply_cost_observations_to_export(vault_id, record, sticky_result.state["vaults"][vault_id], cost.get("default", {}))

    add_strategy_tag_aliases(vaults)
    enrich_withdrawal_capacity(vaults, vault_db, threshold=configured_capacity_threshold(), now=now)
    omitted_routes = len(sticky_result.vaults) - len(vaults)
    if omitted_routes:
        logger.info("Nest route selection omitted %d alternative chain and deposit routes from the public export", omitted_routes)

    # Free the metrics frame before curator building, validation and the
    # JSON write; the sticky result holds new dicts, not references into it.
    del lifetime_data_df
    free_memory()
    phase_diagnostics.log("sticky")

    # 6️⃣ Restrict the top-level Core3 protocol risk data to protocols that
    # actually survived the export filter. Core3 data is per-protocol (not
    # per-vault), so it lives at the top level keyed by our protocol slugs;
    # the full dict was built up front (above) and also fed per-vault.
    exported_slugs = {v.get("protocol_slug") for v in vaults if v.get("protocol_slug")}
    exported_slugs.discard(None)
    core3_protocols = {slug: record for slug, record in core3_protocols.items() if slug in exported_slugs}

    # 6b. Build curator metadata and recent feed entries for the export.
    # Curator data is per-curator (not per-vault), keyed by curator slug.
    curators_export = {}
    unique_curator_slugs = {v.get("curator_slug") for v in vaults if v.get("curator_slug")}
    unique_curator_slugs.discard(None)
    public_url = os.getenv("R2_VAULT_METADATA_PUBLIC_URL", "")

    if feed_db_path is None:
        feed_db_path_env = os.getenv("FEED_DB_PATH") or os.getenv("DB_PATH")
        if feed_db_path_env:
            feed_db_path = Path(feed_db_path_env).expanduser()
        else:
            feed_db_path = DEFAULT_VAULT_POST_DATABASE

    if feed_db_path.exists():
        feed_db = VaultPostDatabase(feed_db_path)
        try:
            logger.info("Opened feed database at %s", feed_db_path)
            curators_export = build_curators_for_export(
                unique_curator_slugs,
                feed_db=feed_db,
                public_url=public_url,
            )
        finally:
            feed_db.close()
    else:
        curators_export = build_curators_for_export(
            unique_curator_slugs,
            feed_db=None,
            public_url=public_url,
        )

    sticky_protocol_slugs = {v.get("protocol_slug") for v in vaults if v.get("sticky_export") and v.get("protocol_slug")}
    sticky_curator_slugs = {v.get("curator_slug") for v in vaults if v.get("sticky_export") and v.get("curator_slug")}
    sticky_result.stats.missing_protocol_slugs = len(sticky_protocol_slugs - set(core3_protocols.keys()))
    sticky_result.stats.missing_curator_slugs = len(sticky_curator_slugs - set(curators_export.keys()))

    logger.info("Built curator export for %d curators", len(curators_export))

    # 7️⃣ Add metadata and deep sanitize.
    # The git version stamp identifies which exporter build produced the file,
    # so stale-deployment issues are diagnosable from the JSON alone.
    export_metadata = build_export_metadata()
    output_data: VaultMetricsExport = {
        "generated_at": format_state_timestamp(now),
        "metadata": export_metadata,
        "core3_protocols": dict(sorted(core3_protocols.items())),
        "curators": dict(sorted(curators_export.items())),
        "vaults": vaults,
    }
    categories_attached = append_strategy_categories_to_export(output_data, vaults)
    if categories_attached:
        logger.info("Built strategy category export for %d tags", len(output_data["categories"]))
    else:
        logger.info("Skipped strategy category export; publishing vault JSON without categories")

    # The state file is published with the other scanner data files. Keep its
    # timestamp and build provenance available for incident investigation.
    sticky_result.state["metadata"] = export_metadata

    validate_strict_json_serialisable(output_data)
    validate_strict_json_serialisable(sticky_result.state)

    # 7️⃣ Write to JSON file (strict mode)
    write_strict_json(output_path, output_data, validated=True)

    save_sticky_export_state(sticky_result.state, sticky_state_path, validated=True)
    logger.info("Sticky export state: loaded %d vault entries from %s", sticky_result.stats.loaded_state_entries, sticky_state_path)

    # The freshness state is committed after the output JSON: a crash between
    # the two leaves state stale so vaults recompute next run, never the
    # reverse (state fresh but no published record).
    refresh_metrics_state(
        metrics_state,
        seen_vault_ids,
        computed_vault_ids,
        current_tvl_by_id,
        peak_tvl_by_id,
        family_by_id,
        now,
    )
    save_metrics_state(metrics_state, metrics_state_path)
    phase_diagnostics.log("export-write")
    logger.info("Metrics freshness state: %d vaults recomputed, %d low-TVL vaults kept", len(computed_vault_ids), len(skipped_vault_ids))
    logger.info("Current filter passed: %d", sticky_result.stats.current_filter_passed)
    if sticky_result.stats.previous_current_filter_count is not None and sticky_result.stats.previous_current_filter_count > 0:
        previous_count = sticky_result.stats.previous_current_filter_count
        current_count = sticky_result.stats.current_filter_passed
        if current_count < previous_count * 0.8:
            logger.warning("Current filter rows dropped from %d to %d", previous_count, current_count)
    logger.info("Sticky additions: %d", sticky_result.stats.sticky_additions)
    logger.info("Sticky fallback exports: %d", sticky_result.stats.sticky_fallback_exports)
    logger.info("Current-row structural fallbacks: %d", sticky_result.stats.current_row_structural_fallbacks)
    logger.info("Structurally suppressed vaults: %d", sticky_result.stats.structurally_suppressed_vaults)
    logger.info("Stale warning vaults: %d", sticky_result.stats.stale_warning_vaults)
    logger.info("Missing protocol slugs for sticky rows: %d", sticky_result.stats.missing_protocol_slugs)
    logger.info("Missing curator slugs for sticky rows: %d", sticky_result.stats.missing_curator_slugs)

    logger.info("Exported %d vault rows to %s", len(vaults), output_path)
    return output_data


def run_cli() -> None:
    """Run the top-vault export with visible phase logging.

    Both the module entry point and the compatibility script use this helper
    so standalone runs report progress even without scanner logging setup.

    :return: ``None`` after the JSON export completes.
    """
    setup_console_logging(default_log_level="info")
    main()


if __name__ == "__main__":
    run_cli()
