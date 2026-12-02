"""Export GRVT vault data into the ERC-4626 pipeline format.

This module bridges the GRVT-specific DuckDB data into the formats
consumed by the existing ERC-4626 vault metrics pipeline:

- Synthetic :py:class:`~eth_defi.vault.vaultdb.VaultRow` entries for the
  :py:class:`~eth_defi.vault.vaultdb.VaultDatabase` pickle
- Raw price DataFrames matching the uncleaned Parquet schema, so that
  GRVT data goes through the same cleaning pipeline as EVM vaults
- Merge functions to append GRVT data into existing files

Example::

    from pathlib import Path
    from eth_defi.grvt.daily_metrics import GRVTDailyMetricsDatabase
    from eth_defi.grvt.vault_data_export import merge_into_vault_database, merge_into_uncleaned_parquet

    db = GRVTDailyMetricsDatabase(Path("daily-metrics.duckdb"))

    merge_into_vault_database(db, vault_db_path)
    merge_into_uncleaned_parquet(db, uncleaned_parquet_path)

    db.close()

"""

import datetime
import logging
from decimal import Decimal
from pathlib import Path

import pandas as pd

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.grvt.constants import GRVT_CHAIN_ID, GRVT_VAULT_FEE_MODE, GRVT_VAULT_LOCKUP
from eth_defi.grvt.daily_metrics import GRVTDailyMetricsDatabase
from eth_defi.grvt.tags import get_strategy_tags
from eth_defi.perp_dex.vault import classify_perp_vault_deposit_access
from eth_defi.vault.base import VaultHistoricalRead, VaultSpec
from eth_defi.vault.fee import FeeData
from eth_defi.vault.flag import VaultFlag
from eth_defi.vault.price_source import PriceSource
from eth_defi.vault.vaultdb import VaultDatabase, VaultRow

logger = logging.getLogger(__name__)


def create_grvt_vault_row(
    vault_id: str,
    chain_vault_id: int,
    name: str,
    description: str | None,
    tvl: float,
    *,
    management_fee: float | None = None,
    performance_fee: float | None = None,
    manager_name: str | None = None,
    discoverable: bool | None = None,
    status: str | None = None,
) -> tuple[VaultSpec, VaultRow]:
    """Create a synthetic VaultRow for a GRVT native vault.

    Builds a :py:class:`~eth_defi.vault.vaultdb.VaultRow` that matches what
    :py:func:`~eth_defi.research.vault_metrics.calculate_vault_record` expects,
    using the GRVT chain ID.

    GRVT management fees (0-4%) are internalised via daily share minting
    (already reflected in share price). Performance fees (0-40%) are
    charged at redemption (externalised, NOT in share price). Fee mode
    is ``externalised`` so the pipeline treats the share price as gross
    of performance fees.

    Per-vault fee percentages are fetched from the GRVT public GraphQL API
    (``managementFee`` and ``performanceFee`` fields). When fees are known,
    the downstream pipeline can calculate net returns by deducting the
    externalised performance fee.

    The public `GRVT strategies GraphQL API <https://edge.grvt.io/query>`__
    supplies ``discoverable`` and ``status``. A discoverable ``active`` vault
    exports ``permissionless``. A source-proven non-discoverable vault exports
    the qualified native-perp ``whitelisted`` compatibility value. Missing or
    unrecognised field combinations export ``unknown``.

    The `GRVT vault facet
    <https://github.com/gravity-technologies/exchange-contract/blob/ba2bdc22b0b5e32cc10a170a8ee0a41b72ceef8b/contracts/exchange/facets/VaultFacet.sol#L197-L261>`__
    requires a positive LP-token mint. The amount depends on strategy equity
    and share supply. The public listing does not expose a per-strategy floor
    in USDT, so the minimum is unknown.

    :param vault_id:
        Vault string ID on the GRVT platform (e.g. ``VLT:xxx``).
    :param chain_vault_id:
        Numeric on-chain vault ID used by the market data API
        and the strategies page URL.
    :param name:
        Vault display name.
    :param description:
        Vault description text.
    :param tvl:
        Current TVL in USDT.
    :param management_fee:
        Annual management fee as a decimal fraction (e.g. 0.01 = 1%).
        ``None`` if not available.
    :param performance_fee:
        Performance fee as a decimal fraction (e.g. 0.20 = 20%).
        ``None`` if not available.
    :param manager_name:
        Name of the vault manager/operator (the strategy leader).
        GRVT brands the curator in this field rather than the vault
        display name, so it is stored as ``_manager_name`` and used by
        :py:func:`eth_defi.vault.curator.identify_curator` for curator
        detection.  ``None`` if not available.
    :param discoverable:
        Whether GRVT lists the vault publicly on its strategies page.
    :param status:
        Current GRVT vault lifecycle status, such as ``active``.
    :return:
        Tuple of (VaultSpec, VaultRow).
    """
    address = vault_id.lower()
    chain_id = GRVT_CHAIN_ID

    flags = {VaultFlag.perp_dex_trading_vault}

    detection = ERC4262VaultDetection(
        chain=chain_id,
        address=address,
        first_seen_at_block=0,
        first_seen_at=datetime.datetime(2025, 1, 1),
        features={ERC4626Feature.grvt_native},
        updated_at=native_datetime_utc_now(),
        deposit_count=0,
        redeem_count=0,
    )

    fee_data = FeeData(
        fee_mode=GRVT_VAULT_FEE_MODE,
        management=management_fee,
        performance=performance_fee,
        deposit=0.0,
        withdraw=0.0,
    )

    normalised_status = status.strip().casefold() if status else None
    if discoverable is False:
        public_deposits_open = False
        deposit_closed_reason = f"GRVT vault is not publicly discoverable (status={status or 'unknown'})"
    elif discoverable is True and normalised_status == "active":
        public_deposits_open = True
        deposit_closed_reason = None
    else:
        public_deposits_open = None
        deposit_closed_reason = None
    deposit_access = classify_perp_vault_deposit_access(public_deposits_open=public_deposits_open, closed_reason=deposit_closed_reason)

    row: VaultRow = {
        "Symbol": (name or "")[:10],
        "Name": name or "",
        "Address": address,
        "Denomination": "USDT",
        "Share token": (name or "")[:10],
        "NAV": Decimal(str(tvl)),
        "Shares": Decimal("0"),
        "Protocol": "GRVT",
        "Link": f"https://grvt.io/exchange/strategies/{chain_vault_id}",
        "First seen": datetime.datetime(2025, 1, 1),
        "Mgmt fee": management_fee,
        "Perf fee": performance_fee,
        "Deposit fee": 0.0,
        "Withdraw fee": 0.0,
        "Features": "",
        "_detection_data": detection,
        "_denomination_token": {"address": "0x0000000000000000000000000000000000000000", "symbol": "USDT", "decimals": 6},
        "_minimum_deposit": None,
        "_share_token": None,
        "_fees": fee_data,
        "_flags": flags,
        "_strategy_tags": get_strategy_tags(address),
        "_lockup": GRVT_VAULT_LOCKUP,
        "_description": description,
        "_short_description": None,
        "_manager_name": manager_name,
        "_available_liquidity": None,
        "_utilisation": None,
        "_deposit_closed_reason": deposit_closed_reason,
        "_deposit_next_open": None,
        "_redemption_closed_reason": None,
        "_redemption_next_open": None,
        "_deposit_permission": deposit_access.permission.value,
        "_whitelist_notes": deposit_access.whitelist_notes,
        "_share_price_source": PriceSource.api,
    }

    spec = VaultSpec(chain_id=chain_id, vault_address=address)
    return spec, row


def build_raw_prices_dataframe(db: GRVTDailyMetricsDatabase) -> pd.DataFrame:
    """Build a raw prices DataFrame from the GRVT DuckDB.

    Produces rows matching the schema of the EVM vault scanner
    (:py:meth:`~eth_defi.vault.base.VaultHistoricalRead.export`),
    so GRVT data can go through the same cleaning pipeline
    (:py:func:`~eth_defi.research.wrangle_vault_prices.process_raw_vault_scan_data`)
    as ERC-4626 vaults.

    The output has ``timestamp`` as a column (not index), matching
    the raw uncleaned Parquet format.

    :param db:
        The GRVT daily metrics database.
    :return:
        DataFrame with columns matching the uncleaned Parquet schema.
    """
    prices_df = db.get_all_daily_prices()

    if prices_df.empty:
        return pd.DataFrame()

    chain_id = GRVT_CHAIN_ID

    # Use .values to strip the DuckDB RangeIndex — otherwise pandas
    # tries to align it with the new index and fills everything with NaN.
    # Lowercase addresses to match create_grvt_vault_row() which lowercases
    # the vault ID before storing it in VaultSpec / ERC4262VaultDetection.
    result = pd.DataFrame(
        {
            "chain": chain_id,
            "address": prices_df["vault_id"].str.lower().values,
            "block_number": 0,
            "timestamp": pd.to_datetime(prices_df["date"]).values,
            "share_price": prices_df["share_price"].values,
            "total_assets": prices_df["tvl"].values if "tvl" in prices_df.columns else 0.0,
            "total_supply": 0.0,
            "performance_fee": 0.0,
            "management_fee": 0.0,
            "errors": "",
            "written_at": prices_df["written_at"].values if "written_at" in prices_df.columns else pd.NaT,
        },
    )

    # Ensure correct dtypes
    result["chain"] = result["chain"].astype("int32")
    result["block_number"] = result["block_number"].astype("int64")

    return result


def merge_into_vault_database(
    db: GRVTDailyMetricsDatabase,
    vault_db_path: Path,
) -> VaultDatabase:
    """Merge GRVT vault metadata into an existing VaultDatabase pickle.

    Reads the existing pickle, upserts GRVT VaultRow entries
    (keyed by VaultSpec), and writes back. Idempotent: running twice
    produces the same result.

    If the pickle file does not exist, creates a new VaultDatabase.

    :param db:
        The GRVT daily metrics database.
    :param vault_db_path:
        Path to the VaultDatabase pickle file.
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

    added = 0
    updated = 0
    for _, row in metadata_df.iterrows():
        # Extract fee values; convert NaN to None
        mgmt_fee = row.get("management_fee")
        perf_fee = row.get("performance_fee")
        if pd.isna(mgmt_fee):
            mgmt_fee = None
        if pd.isna(perf_fee):
            perf_fee = None
        discoverable = row.get("discoverable")
        discoverable = None if pd.isna(discoverable) else bool(discoverable)
        status = row.get("status")
        status = None if pd.isna(status) else str(status)

        spec, vault_row = create_grvt_vault_row(
            vault_id=row["vault_id"],
            chain_vault_id=int(row["chain_vault_id"]),
            name=row["name"],
            description=row.get("description"),
            tvl=row.get("tvl", 0.0) or 0.0,
            management_fee=mgmt_fee,
            performance_fee=perf_fee,
            manager_name=row.get("manager_name"),
            discoverable=discoverable,
            status=status,
        )

        if spec in vault_db.rows:
            updated += 1
        else:
            added += 1

        vault_db.rows[spec] = vault_row

    vault_db.write(vault_db_path)

    logger.info(
        "Merged %d GRVT vaults into %s (%d new, %d updated)",
        added + updated,
        vault_db_path,
        added,
        updated,
    )

    return vault_db


def merge_into_uncleaned_parquet(
    db: GRVTDailyMetricsDatabase,
    parquet_path: Path,
) -> pd.DataFrame:
    """Merge GRVT daily prices into the uncleaned Parquet file.

    Writes GRVT raw data in the same format as the EVM vault scanner,
    so the standard cleaning pipeline
    (:py:func:`~eth_defi.research.wrangle_vault_prices.process_raw_vault_scan_data`)
    can process all vaults together.

    Reads the existing Parquet, removes any prior GRVT rows
    (chain == 325), appends fresh GRVT daily price rows,
    and writes back. Idempotent: running twice produces the same result.

    If the Parquet file does not exist, creates a new one.

    :param db:
        The GRVT daily metrics database.
    :param parquet_path:
        Path to the uncleaned Parquet file
        (typically ``vault-prices-1h.parquet``).
    :return:
        The combined DataFrame.
    """
    grvt_df = build_raw_prices_dataframe(db)

    if grvt_df.empty:
        logger.warning("No GRVT data to merge")
        if parquet_path.exists():
            return pd.read_parquet(parquet_path)
        return pd.DataFrame()

    if parquet_path.exists():
        existing_df = pd.read_parquet(parquet_path)

        # Remove any existing GRVT rows
        existing_df = existing_df[existing_df["chain"] != GRVT_CHAIN_ID]

        combined = pd.concat([existing_df, grvt_df], ignore_index=True)
    else:
        parquet_path.parent.mkdir(parents=True, exist_ok=True)
        combined = grvt_df

    # Sort for compression efficiency
    combined = combined.sort_values(["chain", "address", "timestamp"])

    # Use PyArrow writer to preserve canonical schema types.
    # pandas.to_parquet() promotes types (e.g. timestamp[ms] -> timestamp[us])
    # which breaks migrate_parquet_schema() on the next EVM scan run.
    VaultHistoricalRead.write_uncleaned_parquet(combined, parquet_path)

    grvt_vault_count = grvt_df["address"].nunique()
    logger.info(
        "Merged %d GRVT vaults (%d rows) into uncleaned %s",
        grvt_vault_count,
        len(grvt_df),
        parquet_path,
    )

    return combined
