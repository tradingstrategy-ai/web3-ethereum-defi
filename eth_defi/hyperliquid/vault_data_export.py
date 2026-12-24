"""Export Hyperliquid vault data into the ERC-4626 pipeline format.

This module bridges the Hyperliquid-specific DuckDB data into the formats
consumed by the existing ERC-4626 vault metrics pipeline:

- Synthetic :py:class:`~eth_defi.vault.vaultdb.VaultRow` entries for the
  :py:class:`~eth_defi.vault.vaultdb.VaultDatabase` pickle
- Raw price DataFrames matching the uncleaned Parquet schema, so that
  Hypercore data goes through the same cleaning pipeline as EVM vaults
- Merge functions to append Hyperliquid data into existing files

Example::

    from pathlib import Path
    from eth_defi.hyperliquid.daily_metrics import HyperliquidDailyMetricsDatabase
    from eth_defi.hyperliquid.vault_data_export import merge_into_vault_database, merge_into_uncleaned_parquet

    db = HyperliquidDailyMetricsDatabase(Path("daily-metrics.duckdb"))

    merge_into_vault_database(db, vault_db_path)
    merge_into_uncleaned_parquet(db, uncleaned_parquet_path)

    db.close()

"""

import datetime
import logging
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
from eth_typing import HexAddress

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID, HYPERLIQUID_DAILY_METRICS_DATABASE, HYPERLIQUID_HIGH_FREQ_METRICS_DATABASE, HYPERLIQUID_PROTOCOL_VAULT_LOCKUP, HYPERLIQUID_USER_VAULT_LOCKUP, HYPERLIQUID_VAULT_FEE_MODE, HYPERLIQUID_VAULT_PERFORMANCE_FEE
from eth_defi.hyperliquid.core_writer import MINIMUM_VAULT_DEPOSIT
from eth_defi.hyperliquid.daily_metrics import HyperliquidDailyMetricsDatabase
from eth_defi.hyperliquid.high_freq_metrics import HyperliquidHighFreqMetricsDatabase
from eth_defi.hyperliquid.permission import PERMISSION_FILENAME, export_permission_history, project_permission_prices
from eth_defi.hyperliquid.tags import get_strategy_tags
from eth_defi.hyperliquid.vault import (
    LEADER_FRACTION_DEPOSIT_WARNING,
    LEADER_FRACTION_NO_BUY_THRESHOLD,
    classify_hyperliquid_vault_deposit,
)
from eth_defi.hyperliquid.vault_review_sync import ReviewStatus
from eth_defi.perp_dex.vault import PerpVaultDepositAccess, classify_perp_vault_deposit_access
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.fee import FeeData
from eth_defi.vault.flag import VaultFlag, get_notes
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.price_source import PriceSource
from eth_defi.vault.risk import VaultTechnicalRisk
from eth_defi.vault.vaultdb import VaultDatabase, VaultRow

logger = logging.getLogger(__name__)


#: Existing import name for the shared conservative no-buy boundary.
LEADER_FRACTION_WARNING_THRESHOLD = LEADER_FRACTION_NO_BUY_THRESHOLD

#: The official investor form raises its minimum above this vault TVL in USD.
_LARGE_VAULT_TVL_THRESHOLD = 100_000_000

#: Last-known deposit reasons that mean public deposits were explicitly closed.
_PUBLIC_DEPOSIT_CLOSED_REASONS = {
    "Vault is permanently closed",
    "Vault deposits disabled by leader",
}


def _classify_public_deposits_from_reason(deposit_closed_reason: str | None) -> bool | None:
    """Recover permission from the reason stored by an older exporter.

    Retained metadata may have a reason but no original API flags. The old
    exporter emitted the leader-share warning only after checking that
    deposits were open. An absent reason is ambiguous: it can also come from
    incomplete source data.

    :param deposit_closed_reason:
        Stored closure reason, legacy leader-share warning, or ``None``.
    :return:
        ``True`` for open, ``False`` for explicitly closed, or ``None`` for an
        unrecognised or incomplete source state.
    """
    if deposit_closed_reason in _PUBLIC_DEPOSIT_CLOSED_REASONS:
        return False
    if deposit_closed_reason == LEADER_FRACTION_DEPOSIT_WARNING:
        return True
    return None


def classify_hyperliquid_vault_deposit_access(deposit_closed_reason: str | None) -> PerpVaultDepositAccess:
    """Convert a legacy Hyperliquid reason into the shared deposit-access format.

    The metadata normaliser and migration script use this when a retained row
    lacks ``_hyperliquid_deposits_open``. New rows should be classified from
    their API flags with :func:`classify_hyperliquid_vault_deposit`. A missing
    or unrecognised legacy reason returns unknown permission.

    :param deposit_closed_reason:
        Stored closure reason, leader-share warning, or unavailable marker.
    :return:
        Shared native-perp deposit-access classification.
    """
    public_deposits_open = _classify_public_deposits_from_reason(deposit_closed_reason)
    if deposit_closed_reason == LEADER_FRACTION_DEPOSIT_WARNING:
        deposit_closed_reason = None
    return classify_perp_vault_deposit_access(public_deposits_open=public_deposits_open, closed_reason=deposit_closed_reason)


def _normalise_optional_bool(value: object) -> bool | None:
    """Normalise a nullable Pandas scalar without treating NaN as true.

    :param value:
        Scalar value from a metadata DataFrame.
    :return:
        Boolean source value, or ``None`` when missing.
    """
    if value is None or pd.isna(value):
        return None
    return bool(value)


def _attach_relationship_type_from_metadata(
    prices_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
) -> pd.DataFrame:
    """Attach vault relationship type to price rows.

    Hyperliquid stores ``relationship_type`` as vault metadata, while
    deposit-open markers are computed from price rows.  HLP protocol vaults
    must carry this metadata into the per-row calculation so their small
    ``leader_fraction`` is not treated as the legacy leader 5% constraint.

    :param prices_df:
        Price rows from daily or high-frequency DuckDB tables.
    :param metadata_df:
        Vault metadata rows from ``vault_metadata``.
    :return:
        Copy of ``prices_df`` with a ``relationship_type`` column when metadata
        is available.
    """
    if prices_df.empty or metadata_df.empty or "relationship_type" not in metadata_df.columns:
        return prices_df

    relationship_df = metadata_df[["vault_address", "relationship_type"]].copy()
    relationship_df["vault_address"] = relationship_df["vault_address"].str.lower()

    prices_df = prices_df.copy()
    prices_df["vault_address"] = prices_df["vault_address"].str.lower()

    if "relationship_type" in prices_df.columns:
        prices_df = prices_df.drop(columns=["relationship_type"])

    return prices_df.merge(relationship_df, on="vault_address", how="left")


def get_hyperliquid_vault_minimum_deposit(tvl: Decimal | None, *, is_subvault: bool) -> Decimal | None:
    """Return the minimum for the Hyperliquid native vault deposit form.

    The `official vault deposit form
    <https://app.hyperliquid.xyz/assets/VaultWithdrawModal-BSZuC2yf.js>`__
    uses 5 USDC and raises the minimum to 10 USDC once the vault's account
    value exceeds 100 million USD. The saved TVL is a snapshot of that value
    and can differ from the live account value near the threshold.

    :param tvl: Last observed total vault value in USD.
    :param is_subvault: Whether this is an internal HLP child vault.
    :return: USDC amount, or ``None`` for child vaults and unavailable TVL.
    """
    if is_subvault or tvl is None or not tvl.is_finite():
        return None
    if tvl > _LARGE_VAULT_TVL_THRESHOLD:
        return Decimal(10)
    return Decimal(MINIMUM_VAULT_DEPOSIT).scaleb(-6)


def create_hyperliquid_vault_row(
    vault_address: HexAddress,
    name: str,
    description: str | None,
    tvl: float | None,
    create_time: datetime.datetime | None,
    follower_count: int | None = None,
    is_closed: bool | None = None,
    allow_deposits: bool | None = None,
    relationship_type: str = "normal",
    leader_fraction: float | None = None,
    manual_review_status: ReviewStatus | None = None,
) -> tuple[VaultSpec, VaultRow]:
    """Create a synthetic VaultRow for a Hyperliquid native vault.

    Builds a :py:class:`~eth_defi.vault.vaultdb.VaultRow` that matches what
    :py:func:`~eth_defi.research.vault_metrics.calculate_vault_record` expects,
    using the Hypercore synthetic chain ID.

    User-created vaults (``relationship_type="normal"``) use the fixed platform
    performance fee
    :py:data:`~eth_defi.hyperliquid.constants.HYPERLIQUID_VAULT_PERFORMANCE_FEE`.
    Protocol vaults (HLP and its children with ``relationship_type="parent"``
    or ``"child"``) have zero fees.

    Public deposit access comes from the `Hyperliquid vault-details response
    <https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint>`__
    fields ``isClosed`` and ``allowDeposits``.
    Closed access uses the native-perp ``whitelisted`` compatibility value and
    a qualification note; it does not assert that selected accounts can still
    deposit. For HLP parent vaults, the integration treats ``allow_deposits`` as
    non-authoritative and preserves its existing public classification.
    The amount floor comes from
    :py:func:`~eth_defi.hyperliquid.vault_data_export.get_hyperliquid_vault_minimum_deposit`.

    :param vault_address:
        Vault hex address (will be lowercased).
    :param name:
        Vault display name.
    :param description:
        Vault description text.
    :param tvl:
        Current TVL in USD, if available.
    :param create_time:
        Vault creation timestamp.
    :param follower_count:
        Number of vault depositors.
    :param is_closed:
        Whether the vault is closed for new deposits.
    :param allow_deposits:
        Whether the vault allows deposits.
        A vault can have ``is_closed=False`` but ``allow_deposits=False``.
    :param relationship_type:
        Vault relationship type from the API: ``"normal"`` for user-created
        vaults, ``"parent"`` for HLP, ``"child"`` for HLP sub-vaults.
    :param leader_fraction:
        Leader's fraction of total vault capital (e.g. 0.10 = 10%).
        Ignored; retained for existing metadata callers.
        The raw price exporter applies the no-buy policy to timestamped
        observations; shared metadata must not label it as closure.
    :param manual_review_status:
        Manual review decision for this vault captured from the Hyperliquid
        review Google Sheet. Stored on the row so downstream exports
        (``calculate_vault_record`` → JSON) can surface the decision without
        re-reading the sheet on every invocation.
    :return:
        Tuple of (VaultSpec, VaultRow).
    """
    address = vault_address.lower()
    chain_id = HYPERCORE_CHAIN_ID

    # Protocol vaults (HLP parent + children) have zero gross fees and 4-day lockup.
    # User-created vaults have the standard 10% leader profit share and 1-day lockup.
    if relationship_type in ("parent", "child"):
        perf_fee = 0.0
        lockup = HYPERLIQUID_PROTOCOL_VAULT_LOCKUP
    else:
        perf_fee = HYPERLIQUID_VAULT_PERFORMANCE_FEE
        lockup = HYPERLIQUID_USER_VAULT_LOCKUP

    flags = {VaultFlag.perp_dex_trading_vault}

    # HLP child sub-vaults are internal system vaults not directly investable by users
    risk = None
    if relationship_type == "child":
        flags.add(VaultFlag.subvault)
        risk = VaultTechnicalRisk.blacklisted

    detection = ERC4262VaultDetection(
        chain=chain_id,
        address=address,
        first_seen_at_block=0,
        first_seen_at=create_time or datetime.datetime(2024, 1, 1),
        features={ERC4626Feature.hypercore_native},
        updated_at=native_datetime_utc_now(),
        deposit_count=max(follower_count or 0, 1),
        redeem_count=0,
    )

    fee_data = FeeData(
        fee_mode=HYPERLIQUID_VAULT_FEE_MODE,
        management=0.0,
        performance=perf_fee,
        deposit=0.0,
        withdraw=0.0,
    )

    status = classify_hyperliquid_vault_deposit(is_closed, allow_deposits, relationship_type)
    deposit_closed_reason = status.closed_reason
    deposit_access = classify_perp_vault_deposit_access(public_deposits_open=status.deposits_open, closed_reason=deposit_closed_reason)
    # Reviewed address/chain overrides supersede immutable provider launch copy.
    handwritten_metadata = get_handwritten_vault_metadata(chain_id, address)

    nav = Decimal(str(tvl)) if tvl is not None else None
    row: VaultRow = {
        "Symbol": (name or "")[:10],
        "Name": name or "",
        "Address": address,
        "Denomination": "USDC",
        "Share token": (name or "")[:10],
        "NAV": nav if nav is not None else Decimal(0),
        "Shares": Decimal("0"),
        "Protocol": "Hyperliquid",
        "Link": f"https://app.hyperliquid.xyz/vaults/{address}",
        "First seen": create_time,
        "Mgmt fee": 0.0,
        "Perf fee": perf_fee,
        "Deposit fee": 0.0,
        "Withdraw fee": 0.0,
        "Features": "",
        "_detection_data": detection,
        "_denomination_token": {"address": "0x2000000000000000000000000000000000000000", "symbol": "USDC", "decimals": 6},
        "_minimum_deposit": get_hyperliquid_vault_minimum_deposit(nav, is_subvault=relationship_type == "child"),
        "_share_token": None,
        "_fees": fee_data,
        "_flags": flags,
        "_strategy_tags": get_strategy_tags(address),
        "_lockup": lockup,
        "_description": handwritten_metadata.description if handwritten_metadata else None,
        "_short_description": handwritten_metadata.short_description if handwritten_metadata else description,
        "_available_liquidity": None,
        "_utilisation": None,
        "_deposit_closed_reason": deposit_closed_reason,
        "_deposit_next_open": None,
        "_redemption_closed_reason": None,
        "_redemption_next_open": None,
        "_risk": risk,
        "_manual_review_status": manual_review_status,
        "_deposit_permission": deposit_access.permission.value,
        "_hyperliquid_deposits_open": status.deposits_open,
        "_whitelist_notes": deposit_access.whitelist_notes,
        "_share_price_source": PriceSource.approximation,
    }

    if manual_notes := get_notes(address, chain_id=chain_id, protocol_name="Hyperliquid", include_defaults=False):
        row["_notes"] = manual_notes

    spec = VaultSpec(chain_id=chain_id, vault_address=address)
    return spec, row


def normalise_hyperliquid_deposit_permissions(vault_db: VaultDatabase) -> int:
    """Refresh exported permissions after merging scanner metadata.

    Read ``_hyperliquid_deposits_open`` on current rows. For retained rows
    without that marker, recognise the older closure and leader-share reason
    strings; leave missing or unrecognised reasons as unknown. Repeated calls
    leave already-correct rows unchanged.

    The shared native-perp schema represents disabled public deposits as
    ``whitelisted`` with an explanatory note. That value does not imply that
    Hyperliquid exposes an address whitelist.

    :param vault_db:
        Shared vault metadata database being migrated in place.
    :return:
        Number of rows whose permission metadata changed.
    """
    changed = 0
    for row in vault_db.rows.values():
        if row.get("Protocol") != "Hyperliquid":
            continue
        deposit_closed_reason = row.get("_deposit_closed_reason")
        if deposit_closed_reason == LEADER_FRACTION_DEPOSIT_WARNING:
            # The old exporter wrote this warning only after checking flags.
            # Retain that evidence before removing the misleading reason.
            row.setdefault("_hyperliquid_deposits_open", True)
            deposit_closed_reason = None
        if "_hyperliquid_deposits_open" in row:
            deposit_access = classify_perp_vault_deposit_access(
                public_deposits_open=row["_hyperliquid_deposits_open"],
                closed_reason=deposit_closed_reason,
            )
        else:
            deposit_access = classify_hyperliquid_vault_deposit_access(deposit_closed_reason)
        if row.get("_deposit_permission") != deposit_access.permission.value or row.get("_whitelist_notes") != deposit_access.whitelist_notes or row.get("_deposit_closed_reason") != deposit_access.deposit_closed_reason:
            row["_deposit_permission"] = deposit_access.permission.value
            row["_whitelist_notes"] = deposit_access.whitelist_notes
            row["_deposit_closed_reason"] = deposit_access.deposit_closed_reason
            changed += 1
    return changed


def _compute_deposit_state_columns(
    prices_df: pd.DataFrame,
    observed_leader_fraction: pd.Series,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Build the three deposit-state columns used by the raw price export.

    Daily and high-frequency exports classify the already selected coherent
    permission snapshot, including explicit unknowns. Recorded leader shares
    remain usable across price-only updates. An explicit archived policy cap
    is preserved even when its leader-share input is unavailable.

    :param prices_df:
        Price rows with nullable ``is_closed`` and ``allow_deposits`` flags,
        optional ``relationship_type``, and independently selected snapshot inputs.
    :param observed_leader_fraction:
        Original leader-fraction values, indexed like ``prices_df``. Each
        value is a recorded fraction or missing; a separate capacity clock
        is not required to retain a historical value.
    :return:
        Series with the input index: permission as ``"true"``, ``"false"``
        or ``None``; closure reason as text or ``None``; and the policy deposit
        limit in USDC as ``0.0`` or ``NaN``. A missing limit does not establish
        permission to deposit.
    """
    open_values = []
    reasons = []
    caps = []
    for index, row in prices_df.iterrows():
        is_closed = row.get("is_closed")
        allow_deposits = row.get("allow_deposits")
        relationship_type = row.get("relationship_type", "normal")
        observed_fraction = observed_leader_fraction.loc[index]
        status = classify_hyperliquid_vault_deposit(
            is_closed=_normalise_optional_bool(is_closed),
            allow_deposits=_normalise_optional_bool(allow_deposits),
            relationship_type=str(relationship_type) if pd.notna(relationship_type) else "normal",
            leader_fraction=float(observed_fraction) if pd.notna(observed_fraction) else None,
        )
        open_values.append(None if status.deposits_open is None else str(status.deposits_open).lower())
        reasons.append(status.closed_reason)
        recorded_cap = row.get("max_deposit")
        cap = recorded_cap if pd.notna(recorded_cap) else status.max_deposit
        caps.append(float(cap) if cap is not None else np.nan)
    return (
        pd.Series(open_values, index=prices_df.index, dtype=object),
        pd.Series(reasons, index=prices_df.index, dtype=object),
        pd.Series(caps, index=prices_df.index, dtype=float),
    )


def _prepare_hypercore_export(
    prices_df: pd.DataFrame,
    timestamp_column: str,
    flow_col_map: dict[str, str],
    hypercore_source: str,
) -> pd.DataFrame:
    """Shared helper for building Hypercore export DataFrames.

    Carries sparse economic metrics forwards, classifies independently selected
    permission state and constructs the EVM-compatible output schema.

    :param prices_df:
        Raw price data from DuckDB (daily or HF).
    :param timestamp_column:
        Source datetime column, ``date`` or ``timestamp``. Sort it with the
        vault address before deriving output arrays so timestamps stay aligned.
    :param flow_col_map:
        Mapping from output column name to source column name in
        ``prices_df`` (e.g. ``{"daily_deposit_count": "daily_deposit_count"}``
        for daily, ``{"daily_deposit_count": "deposit_count"}`` for HF).
    :param hypercore_source:
        Provenance label for the exported observations: ``"daily"`` or
        ``"hf"``. This remains in the raw parquet so the wrangle step can
        reconcile overlapping synthetic share-price histories.
    :return:
        DataFrame matching the uncleaned Parquet schema.
    """
    # Permission flags and their clocks are selected before this helper. Only
    # sparse economic metrics are carried forwards; unknown state stays null.
    prices_df = prices_df.sort_values(["vault_address", timestamp_column]).reset_index(drop=True)
    observed_leader_fraction = prices_df.get("leader_fraction", pd.Series(np.nan, index=prices_df.index)).copy()
    snapshot_cols = [
        "leader_commission",
        "follower_count",
        "cumulative_volume",
    ]
    existing_snapshot_cols = [c for c in snapshot_cols if c in prices_df.columns]
    if existing_snapshot_cols:
        prices_df[existing_snapshot_cols] = prices_df.groupby("vault_address")[existing_snapshot_cols].ffill()

    deposits_open, deposit_reasons, max_deposit = _compute_deposit_state_columns(prices_df, observed_leader_fraction)

    chain_id = HYPERCORE_CHAIN_ID

    def _col(name: str, default: object = np.nan) -> object:
        """Return an optional column's array, or a scalar to broadcast on export.

        :param name: Source column in the sorted price frame.
        :param default: Missing-field value for all output rows.
        :return: Source values or the supplied scalar default.
        """
        return prices_df[name].values if name in prices_df.columns else default

    # Normal Hyperliquid vaults charge the fixed 10% leader profit share.
    # HLP and its child vaults are protocol-operated and do not charge it.
    relationship_type = prices_df.get(
        "_fee_relationship_type",
        prices_df.get(
            "relationship_type",
            pd.Series(index=prices_df.index, dtype=object),
        ),
    )
    is_protocol_vault = relationship_type.isin(("parent", "child"))
    performance_fee = np.where(
        is_protocol_vault,
        0.0,
        HYPERLIQUID_VAULT_PERFORMANCE_FEE,
    )

    result = pd.DataFrame(
        {
            "chain": chain_id,
            "address": prices_df["vault_address"].values,
            "block_number": 0,
            "timestamp": pd.to_datetime(prices_df[timestamp_column]).values,
            "share_price": prices_df["share_price"].values,
            "total_assets": prices_df["tvl"].values,
            "account_pnl": _col("cumulative_pnl"),
            "follower_count": _col("follower_count"),
            "cumulative_volume": _col("cumulative_volume"),
            "total_supply": 0.0,
            "performance_fee": performance_fee,
            "management_fee": 0.0,
            "errors": "",
            "deposits_open": deposits_open.values,
            "deposit_closed_reason": deposit_reasons.values,
            "max_deposit": max_deposit.values,
            "leader_fraction": _col("leader_fraction"),
            "leader_commission": _col("leader_commission"),
            "daily_deposit_count": _col(flow_col_map.get("daily_deposit_count", "daily_deposit_count")),
            "daily_withdrawal_count": _col(flow_col_map.get("daily_withdrawal_count", "daily_withdrawal_count")),
            "daily_deposit_usd": _col(flow_col_map.get("daily_deposit_usd", "daily_deposit_usd")),
            "daily_withdrawal_usd": _col(flow_col_map.get("daily_withdrawal_usd", "daily_withdrawal_usd")),
            "permission_provenance": _col("provenance", default="legacy_unverified"),
            "permission_observed_at": _col("permission_observed_at", default=pd.NaT),
            "permission_observation_id": _col("observation_id", default=None),
            "capacity_observed_at": _col("capacity_observed_at", default=pd.NaT),
            "hypercore_source": hypercore_source,
            "epoch_reset": _col("epoch_reset", default=False),
            "written_at": _col("written_at", default=pd.NaT),
        },
    )

    result["chain"] = result["chain"].astype("int32")
    result["block_number"] = result["block_number"].astype("int64")

    return result


def build_raw_prices_dataframe(db: HyperliquidDailyMetricsDatabase) -> pd.DataFrame:
    """Build a raw prices DataFrame from the Hyperliquid DuckDB.

    Produces rows matching the schema of the EVM vault scanner
    (:py:meth:`~eth_defi.vault.base.VaultHistoricalRead.export`),
    so Hypercore data can go through the same cleaning pipeline
    (:py:func:`~eth_defi.research.wrangle_vault_prices.process_raw_vault_scan_data`)
    as ERC-4626 vaults.

    The output has ``timestamp`` as a column (not index), matching
    the raw uncleaned Parquet format.

    Permission comes from the last observed ``is_closed`` and
    ``allow_deposits`` flags. ``deposit_closed_reason`` contains only explicit
    closure; an observed low leader share instead sets ``max_deposit`` to zero.
    See :func:`_compute_deposit_state_columns` for column types and the rule
    for carrying sparse observations forward.

    Also exposes Hyperliquid's raw cumulative account PnL as
    ``account_pnl`` so downstream consumers can compare the website-style
    account PnL against the cleaned share-price based return series.
    ``follower_count`` and ``cumulative_volume`` are exported as scalar
    historical fields when available.

    :param db:
        The Hyperliquid daily metrics database.
    :return:
        DataFrame with columns matching the uncleaned Parquet schema.
    """
    prices_df = db.get_all_daily_prices()
    if prices_df.empty:
        return pd.DataFrame()

    prices_df = _attach_relationship_type_from_metadata(prices_df, db.get_all_vault_metadata()).rename(columns={"relationship_type": "_fee_relationship_type"})
    prices_df = project_permission_prices(prices_df, db.get_permission_observations(), "date")

    result = _prepare_hypercore_export(
        prices_df,
        timestamp_column="date",
        flow_col_map={},  # Daily columns already named daily_*
        hypercore_source="daily",
    )
    return result


def merge_into_vault_database(
    db: HyperliquidDailyMetricsDatabase | HyperliquidHighFreqMetricsDatabase,
    vault_db_path: Path,
    review_statuses: Mapping[HexAddress, ReviewStatus | None] | None = None,
    *,
    only_missing: bool = False,
) -> VaultDatabase:
    """Merge Hyperliquid vault metadata into an existing VaultDatabase pickle.

    Reads the existing pickle, upserts Hyperliquid VaultRow entries
    (keyed by VaultSpec), and writes back. Idempotent: running twice
    produces the same result.

    If the pickle file does not exist, creates a new VaultDatabase.

    Manual review statuses
    ----------------------

    The ``review_statuses`` argument is how the Hyperliquid review Google
    Sheet feeds human-entered ``OK`` / ``Avoid`` decisions into the pickle
    so downstream consumers (``calculate_vault_record`` → JSON export)
    can surface them without re-reading the sheet on every invocation.

    Behaviour:

    - ``review_statuses`` is ``None`` (sheet unreachable, credentials
      missing, or the caller explicitly opted out): the existing
      ``_manual_review_status`` value is carried forward from the
      previous pickle entry for each vault. This is the "persist if
      Google Sheets is down" contract — the last known manual review
      survives an outage.
    - ``review_statuses`` is a mapping: the mapped value
      (including an explicit ``None`` for "no review") is written for
      every address present in the mapping. Addresses absent from the
      mapping fall back to the carry-forward path above.

    :param db:
        The Hyperliquid daily or HF metrics database.
    :param vault_db_path:
        Path to the VaultDatabase pickle file.
    :param review_statuses:
        Optional mapping from lowercased vault address to the latest
        manual review decision read from the Google Sheet.
    :param only_missing:
        Restore catalogue entries needed by retained prices without changing
        existing metadata or manual reviews. Used before price cleaning.
    :return:
        The updated VaultDatabase.
    """
    # Load or create vault database
    if vault_db_path.exists():
        vault_db = VaultDatabase.read(vault_db_path)
    else:
        vault_db_path.parent.mkdir(parents=True, exist_ok=True)
        vault_db = VaultDatabase()

    metadata_df = db.get_all_vault_metadata()
    # DuckDB's nullable integers and timestamps become pd.NA and NaT.
    # The row builder expects optional Python scalars, not truth-tested NA.
    metadata_df = metadata_df.astype(object).where(metadata_df.notna(), None)

    added = 0
    updated = 0
    for _, row in metadata_df.iterrows():
        address = row["vault_address"].lower()
        spec = VaultSpec(chain_id=HYPERCORE_CHAIN_ID, vault_address=address)
        if only_missing and spec in vault_db.rows:
            continue

        # Resolve the manual review status for this vault. Mapping wins,
        # pickle carry-forward is the fallback, and "no data" is ``None``.
        if review_statuses is not None and address in review_statuses:
            manual_review_status = review_statuses[address]
        else:
            existing_row = vault_db.rows.get(spec)
            manual_review_status = existing_row.get("_manual_review_status") if existing_row else None

        _, vault_row = create_hyperliquid_vault_row(
            vault_address=row["vault_address"],
            name=row["name"],
            description=row.get("description"),
            tvl=row.get("tvl"),
            create_time=row.get("create_time"),
            follower_count=row.get("follower_count"),
            is_closed=_normalise_optional_bool(row.get("is_closed")),
            allow_deposits=_normalise_optional_bool(row.get("allow_deposits")),
            relationship_type=row.get("relationship_type", "normal") or "normal",
            manual_review_status=manual_review_status,
        )

        if spec in vault_db.rows:
            updated += 1
        else:
            added += 1

        vault_db.rows[spec] = vault_row

    if only_missing and added == 0:
        return vault_db

    permission_rows_normalised = 0 if only_missing else normalise_hyperliquid_deposit_permissions(vault_db)
    vault_db.write(vault_db_path)

    logger.info(
        "Merged %d Hyperliquid vaults into %s (%d new, %d updated, %d permission rows normalised)",
        added + updated,
        vault_db_path,
        added,
        updated,
        permission_rows_normalised,
    )

    return vault_db


def _merge_hypercore_frame_to_parquet(parquet_path: Path, prices: pd.DataFrame) -> pd.DataFrame:
    """Replace the Hypercore partition without rewriting retained values through Pandas.

    The shared Arrow merger preserves historical EVM NaNs, nulls and extra
    column types. The deferred import resolves the coordinator's reverse import
    of this module; the returned DataFrame retains the existing public API.

    :param parquet_path: Raw price Parquet to atomically replace.
    :param prices: Non-empty raw Hypercore rows with canonical price columns.
    :return: Combined EVM and Hypercore rows read after verified publication.
    """
    from eth_defi.vault.post_processing import _write_native_partitions_to_uncleaned_parquet  # noqa: PLC0415 - resolves coordinator/exporter import cycle

    _write_native_partitions_to_uncleaned_parquet(parquet_path, {HYPERCORE_CHAIN_ID: prices})
    return pd.read_parquet(parquet_path)


def merge_into_uncleaned_parquet(
    db: HyperliquidDailyMetricsDatabase,
    parquet_path: Path,
) -> pd.DataFrame:
    """Merge Hyperliquid daily prices into the uncleaned Parquet file.

    Writes Hypercore raw data in the same format as the EVM vault scanner,
    so the standard cleaning pipeline
    (:py:func:`~eth_defi.research.wrangle_vault_prices.process_raw_vault_scan_data`)
    can process all vaults together.

    Reads the existing Parquet, removes any prior Hypercore rows
    (chain == 9999), appends fresh Hyperliquid daily price rows,
    and writes back.  Idempotent: running twice produces the same result.

    If the Parquet file does not exist, creates a new one.

    :param db:
        The Hyperliquid daily metrics database.
    :param parquet_path:
        Path to the uncleaned Parquet file
        (typically ``vault-prices-1h.parquet``).
    :return:
        The combined DataFrame.
    """
    hl_df = build_raw_prices_dataframe(db)

    if hl_df.empty:
        logger.warning("No Hyperliquid data to merge")
        if parquet_path.exists():
            return pd.read_parquet(parquet_path)
        return pd.DataFrame()

    combined = _merge_hypercore_frame_to_parquet(parquet_path, hl_df)

    hl_vault_count = hl_df["address"].nunique()
    logger.info(
        "Merged %d Hyperliquid vaults (%d rows) into uncleaned %s",
        hl_vault_count,
        len(hl_df),
        parquet_path,
    )

    return combined


# ──────────────────────────────────────────────
# High-frequency export functions
# ──────────────────────────────────────────────


def build_raw_prices_dataframe_hf(db: HyperliquidHighFreqMetricsDatabase) -> pd.DataFrame:
    """Build a raw prices DataFrame from the HF DuckDB.

    Exports raw API timestamps without resampling, so the spacing is
    irregular and reflects the ``vaultDetails`` API's per-period resolution
    (~20 min for the last 24h, coarsening to ~3h / ~10.5h / ~weekly for older
    data — ~20 min is the finest the API ever serves). The downstream
    cleaning pipeline computes ``returns_1h`` via ``pct_change()`` on
    consecutive rows — this already works for irregular timestamps
    (the daily pipeline has always produced ~24h returns labelled
    ``returns_1h`` for Hypercore).  The downstream
    ``forward_fill_vault()`` resamples to 1h when needed.

    :param db:
        The HF metrics database.
    :return:
        DataFrame matching the uncleaned Parquet schema with raw
        timestamps.
    """
    prices_df = db.get_all_high_freq_prices()
    if prices_df.empty:
        return pd.DataFrame()

    prices_df = _attach_relationship_type_from_metadata(prices_df, db.get_all_vault_metadata()).rename(columns={"relationship_type": "_fee_relationship_type"})
    prices_df = project_permission_prices(prices_df, db.get_permission_observations(), "timestamp")

    # Map HF column names (deposit_count etc.) back to daily_* names
    # for downstream compatibility.
    result = _prepare_hypercore_export(
        prices_df,
        timestamp_column="timestamp",
        flow_col_map={
            "daily_deposit_count": "deposit_count",
            "daily_withdrawal_count": "withdrawal_count",
            "daily_deposit_usd": "deposit_usd",
            "daily_withdrawal_usd": "withdrawal_usd",
        },
        hypercore_source="hf",
    )
    return result


def build_hypercore_prices_dataframe(
    daily_db: HyperliquidDailyMetricsDatabase | None = None,
    hf_db: HyperliquidHighFreqMetricsDatabase | None = None,
) -> pd.DataFrame:
    """Build a deduplicated Hypercore price DataFrame from available databases.

    Daily and high-frequency data are combined without writing a Parquet file.
    This lets the full post-processing pipeline batch Hypercore with other
    native-protocol sources in one Parquet rewrite, while standalone callers
    can still use :py:func:`merge_hypercore_prices_to_parquet`.

    When both databases contain a row for the same ``(address, timestamp)``,
    the high-frequency row wins because it is the more granular source.

    :param daily_db:
        Open daily metrics database, if available.
    :param hf_db:
        Open high-frequency metrics database, if available.
    :return:
        Deduplicated Hypercore raw prices, or an empty DataFrame when neither
        database has price data.
    """
    parts: list[pd.DataFrame] = []

    if daily_db is not None:
        daily_df = build_raw_prices_dataframe(daily_db)
        if not daily_df.empty:
            parts.append(daily_df)
            logger.info("Daily DB contributed %d Hypercore rows", len(daily_df))

    if hf_db is not None:
        hf_df = build_raw_prices_dataframe_hf(hf_db)
        if not hf_df.empty:
            parts.append(hf_df)
            logger.info("HF DB contributed %d Hypercore rows", len(hf_df))

    if not parts:
        return pd.DataFrame()

    hl_df = pd.concat(parts, ignore_index=True)

    # Sort so "hf" comes after "daily", then drop_duplicates keeps last.
    hl_df = hl_df.sort_values(["address", "timestamp", "hypercore_source"])
    hl_df = hl_df.drop_duplicates(subset=["address", "timestamp"], keep="last")
    return hl_df


def merge_hypercore_prices_to_parquet(
    parquet_path: Path,
    daily_db: HyperliquidDailyMetricsDatabase | None = None,
    hf_db: HyperliquidHighFreqMetricsDatabase | None = None,
) -> pd.DataFrame:
    """Merge Hypercore price data from one or both DuckDB databases into the Parquet.

    Reads data from whichever databases are provided, combines them
    (deduplicating on ``(address, timestamp)``), removes old chain-9999
    rows from the Parquet, and writes the combined result.

    This is safe for mode switches: if only the HF database is provided
    but the daily database also exists, pass both to preserve all
    historical data.  When both databases contain a row for the same
    vault at the same timestamp, the HF row wins (more recent data).

    Daily rows have midnight timestamps (from ``pd.to_datetime(date)``),
    HF rows have raw API timestamps — they rarely collide.

    :param parquet_path:
        Path to the uncleaned Parquet file.
    :param daily_db:
        Daily metrics database (optional).
    :param hf_db:
        High-frequency metrics database (optional).
    :return:
        The combined DataFrame (EVM + Hypercore rows).
    """
    hl_df = build_hypercore_prices_dataframe(daily_db=daily_db, hf_db=hf_db)
    if hl_df.empty:
        logger.warning("No Hyperliquid data to merge from either database")
        if parquet_path.exists():
            return pd.read_parquet(parquet_path)
        return pd.DataFrame()

    combined = _merge_hypercore_frame_to_parquet(parquet_path, hl_df)

    hl_vault_count = hl_df["address"].nunique()
    logger.info(
        "Merged %d Hyperliquid vaults (%d rows) into uncleaned %s",
        hl_vault_count,
        len(hl_df),
        parquet_path,
    )

    return combined


def export_hypercore_permission_history(
    destination: Path,
    *,
    daily_db: HyperliquidDailyMetricsDatabase | None = None,
    hf_db: HyperliquidHighFreqMetricsDatabase | None = None,
) -> pd.DataFrame:
    """Export independent permission history from the open scanner owners.

    Daily and HF observations retain their original receipt or inferred price
    clocks, including changes between price samples. Reading through the
    existing owners avoids incompatible DuckDB connection configurations.

    :param destination: Atomically replaced permission-history Parquet file.
    :param daily_db: Open daily scanner, when available.
    :param hf_db: Open HF scanner, when available.
    :return: Deduplicated frame using :class:`~eth_defi.hyperliquid.permission.PermissionObservation` columns.
    """
    frames = [owner.get_permission_observations() for owner in (daily_db, hf_db) if owner is not None]
    observations = pd.concat(frames, ignore_index=True) if frames else None
    result = export_permission_history([], destination, observations=observations)
    logger.info("Exported %d independent Hypercore permission records to %s", len(result), destination)
    return result


def open_and_merge_hypercore_prices(
    parquet_path: Path,
    daily_db_path: Path | None = None,
    hf_db_path: Path | None = None,
) -> pd.DataFrame:
    """Open whichever Hyperliquid databases exist and merge into the parquet.

    Convenience wrapper around :py:func:`merge_hypercore_prices_to_parquet`
    that handles opening and closing both databases.  Used by standalone
    scripts. The batched post-processing pipeline uses the same permission
    exporter while collecting all native price sources for one Parquet write.

    :param parquet_path:
        Path to the uncleaned Parquet file.
    :param daily_db_path:
        Path to the daily DuckDB (``None`` uses default, skipped if not on disc).
    :param hf_db_path:
        Path to the HF DuckDB (``None`` uses default, skipped if not on disc).
    :return:
        The combined DataFrame (EVM + Hypercore rows).
    """
    daily_path = daily_db_path or HYPERLIQUID_DAILY_METRICS_DATABASE
    hf_path = hf_db_path or HYPERLIQUID_HIGH_FREQ_METRICS_DATABASE

    daily_db = None
    hf_db = None

    if daily_path.exists():
        daily_db = HyperliquidDailyMetricsDatabase(daily_path)
        logger.info("Opened daily Hyperliquid DB: %s", daily_path)

    if hf_path.exists():
        hf_db = HyperliquidHighFreqMetricsDatabase(hf_path)
        logger.info("Opened HF Hyperliquid DB: %s", hf_path)

    if daily_db is None and hf_db is None:
        logger.warning("No Hyperliquid DuckDB databases found")
        if parquet_path.exists():
            return pd.read_parquet(parquet_path)
        return pd.DataFrame()

    try:
        export_hypercore_permission_history(parquet_path.parent / PERMISSION_FILENAME, daily_db=daily_db, hf_db=hf_db)
        result = merge_hypercore_prices_to_parquet(
            parquet_path,
            daily_db=daily_db,
            hf_db=hf_db,
        )
    finally:
        if daily_db is not None:
            daily_db.close()
        if hf_db is not None:
            hf_db.close()
    return result
