"""Export ApeX vault data into the shared vault pipeline format.

This module bridges the ApeX-specific DuckDB data into the metadata pickle
and raw price dataframe consumed by the multi-chain vault pipeline. ApeX
timestamps are preserved exactly; the exporter does not resample or bucket
the source observations.
"""

import datetime
import logging
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

import pandas as pd

from eth_defi.apex.constants import APEX_CHAIN_ID, APEX_OFFICIAL_VAULT_URL_TEMPLATE, APEX_OFFICIAL_VAULTS, APEX_VAULT_URL_TEMPLATE
from eth_defi.apex.metrics import ApexMetricsDatabase
from eth_defi.apex.tags import get_strategy_tags
from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.perp_dex.vault import classify_perp_vault_deposit_access
from eth_defi.types import Percent
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.fee import FeeData, VaultFeeMode
from eth_defi.vault.flag import VaultFlag
from eth_defi.vault.vaultdb import VaultDatabase, VaultRow

logger = logging.getLogger(__name__)


OFFICIAL_VAULTS_BY_ID = {vault.vault_id: vault for vault in APEX_OFFICIAL_VAULTS}

#: ApeX statuses with source-proven public deposit availability.
_PUBLIC_DEPOSIT_STATUSES = {"VAULT_IN_PROCESS"}

#: ApeX statuses with source-proven unavailable public deposits.
_CLOSED_PUBLIC_DEPOSIT_STATUSES = {
    "VAULT_FINISHED",
    "VAULT_INITIAL_FAILED",
    "VAULT_PAUSE_PURCHASE",
}


def get_apex_vault_link(vault_id: str) -> str:
    """Return the native ApeX page for a user-created or official vault.

    The `ApeX Omni application <https://omni.apex.exchange/vault>`__ routes
    user-created vaults to ``/vaultInfo/{vaultId}``. Only the curated official
    vaults use the trailing ``/1``, which selects the official-vault API and
    view. Using that suffix for a user vault displays an empty Insurance Vault.

    :param vault_id:
        ApeX platform identity, with surrounding whitespace allowed.
    :return:
        Direct vault page URL with the appropriate view.
    :raises ValueError:
        If the platform vault ID is blank.
    """
    vault_id = vault_id.strip()
    if not vault_id:
        message = "ApeX vault ID is required"
        raise ValueError(message)
    template = APEX_OFFICIAL_VAULT_URL_TEMPLATE if vault_id in OFFICIAL_VAULTS_BY_ID else APEX_VAULT_URL_TEMPLATE
    return template.format(vault_id=quote(vault_id, safe=""))


def create_apex_fee_data(vault_id: str, performance_fee: Percent | None, deposit_fee: Percent | None) -> FeeData:
    """Build the shared investor fee schedule for one ApeX vault.

    User vaults charge their creator's profit share at redemption, like
    Hyperliquid's legacy vaults. The rate comes from the public vault profile,
    not a ranking placeholder or creation default. Unknown rates remain null.
    The curated official `Protocol Vaults
    <https://apex-pro.gitbook.io/apex-pro/apex-omni/protocol-vaults>`__ return
    full principal and accrued yield, so they have no investor-level fees.

    :param vault_id:
        Canonical ApeX platform identity.
    :param performance_fee:
        Current creator profit share as a fraction, or unknown.
    :param deposit_fee:
        Verified subscription fee as a fraction, or unknown.
    :return:
        Fee data suitable for metadata and investor net-return calculations.
    """
    if vault_id in OFFICIAL_VAULTS_BY_ID:
        return FeeData(fee_mode=VaultFeeMode.feeless, management=0.0, performance=0.0, deposit=0.0, withdraw=0.0)
    return FeeData(fee_mode=VaultFeeMode.externalised, management=0.0, performance=performance_fee, deposit=deposit_fee, withdraw=0.0)


def create_apex_vault_row(
    vault_id: str,
    *,
    name: str,
    description: str | None,
    short_description: str | None = None,
    tvl: float | None,
    share_count: float | None,
    created_at: datetime.datetime | None,
    first_seen: datetime.datetime,
    status: str,
    redemption_delay: datetime.timedelta | None = None,
    performance_fee: Percent | None = None,
    deposit_fee: Percent | None = None,
) -> tuple[VaultSpec, VaultRow]:
    """Create one synthetic shared-pipeline row for an ApeX native vault.

    The ApeX platform vault ID remains the identity through the
    ``apex-vault-{vault_id}`` address. Profile fee fractions are exported using
    :func:`create_apex_fee_data`; unknown source rates remain null.
    Recognised lifecycle statuses from the public `ApeX vault ranking endpoint
    <https://omni.apex.exchange/api/v3/vault/ranking>`__ determine public
    deposit access. Unknown statuses remain ``unknown``; they are not treated
    as closed merely because history collection handles them as non-terminal.

    :param vault_id:
        Stable ApeX platform vault ID.
    :param name:
        Vault display name.
    :param description:
        Vault strategy description.
    :param short_description:
        Optional concise curated strategy description.
    :param tvl:
        Current total value in ApeX USDT terms.
    :param share_count:
        Current source-reported share count.
    :param created_at:
        Source creation timestamp as naive UTC.
    :param first_seen:
        Reader first-observation timestamp as naive UTC.
    :param status:
        Raw ApeX lifecycle status.
    :param redemption_delay:
        Time after a subscription before its shares are redeemable.
    :param performance_fee:
        Verified profile profit share as a fraction, or unknown.
    :param deposit_fee:
        Verified subscription fee as a fraction, or unknown.
    :return:
        Synthetic vault specification and metadata row.
    :raises ValueError:
        If the platform vault ID is blank.
    """
    vault_id = vault_id.strip()
    if not vault_id:
        message = "ApeX vault ID is required"
        raise ValueError(message)
    address = f"apex-vault-{vault_id}"
    detection = ERC4262VaultDetection(
        chain=APEX_CHAIN_ID,
        address=address,
        first_seen_at_block=0,
        first_seen_at=created_at or first_seen,
        features={ERC4626Feature.apex_native},
        updated_at=native_datetime_utc_now(),
        deposit_count=0,
        redeem_count=0,
    )
    fees = create_apex_fee_data(vault_id, performance_fee, deposit_fee)
    if status in _PUBLIC_DEPOSIT_STATUSES:
        public_deposits_open = True
        deposit_closed_reason = None
    elif status in _CLOSED_PUBLIC_DEPOSIT_STATUSES:
        public_deposits_open = False
        deposit_closed_reason = f"Vault not open for public deposits ({status})"
    else:
        public_deposits_open = None
        deposit_closed_reason = None
    deposit_access = classify_perp_vault_deposit_access(public_deposits_open=public_deposits_open, closed_reason=deposit_closed_reason)

    row: VaultRow = {
        "Symbol": name[:10],
        "Name": name,
        "Address": address,
        "Denomination": "USDT",
        "Share token": name[:10],
        "NAV": Decimal(str(tvl or 0.0)),
        "Shares": Decimal(str(share_count or 0.0)),
        "Protocol": "ApeX",
        "Link": get_apex_vault_link(vault_id),
        "First seen": created_at or first_seen,
        "Mgmt fee": fees.management,
        "Perf fee": fees.performance,
        "Deposit fee": fees.deposit,
        "Withdraw fee": fees.withdraw,
        "Features": "",
        "_detection_data": detection,
        "_denomination_token": {
            "address": "0x0000000000000000000000000000000000000000",
            "symbol": "USDT",
            "decimals": 6,
        },
        "_share_token": None,
        "_fees": fees,
        "_flags": {VaultFlag.perp_dex_trading_vault},
        "_strategy_tags": get_strategy_tags(address),
        "_lockup": redemption_delay,
        "_description": description,
        "_short_description": short_description,
        "_manager_name": None,
        "_available_liquidity": None,
        "_utilisation": None,
        "_deposit_closed_reason": deposit_closed_reason,
        "_deposit_next_open": None,
        "_redemption_closed_reason": None,
        "_redemption_next_open": None,
        "_deposit_permission": deposit_access.permission.value,
        "_whitelist_notes": deposit_access.whitelist_notes,
    }
    return VaultSpec(chain_id=APEX_CHAIN_ID, vault_address=address), row


def build_raw_prices_dataframe(db: ApexMetricsDatabase) -> pd.DataFrame:
    """Build raw shared-pipeline price rows from the ApeX DuckDB.

    Keep the original observation time for point-in-time metric joins.
    The native merge derives a separate millisecond key for matching against
    stored prices. Columns match :class:`eth_defi.vault.base.RawVaultPriceRow`.
    ApeX has no native block number, so ``block_number`` is zero.

    :param db:
        Open owner-thread ApeX metrics database.
    :return:
        Raw price dataframe, or an empty dataframe when the database has no
        observations.
    """
    prices = db.get_vault_prices()
    if prices.empty:
        return pd.DataFrame()

    # Export the current verified schedule, as in the Hyperliquid exporter. ApeX
    # does not expose historical changes to the investor fee configuration.
    metadata = db.get_vault_metadata().set_index("synthetic_address")
    performance_fees = metadata["performance_fee"].where(~metadata["vault_id"].isin(OFFICIAL_VAULTS_BY_ID), 0.0)
    result = pd.DataFrame(
        {
            "chain": APEX_CHAIN_ID,
            "address": prices["synthetic_address"].values,
            "block_number": 0,
            "timestamp": pd.to_datetime(prices["timestamp"]).values,
            "share_price": prices["share_price"].values,
            "total_assets": prices["total_assets"].values,
            "total_supply": prices["total_supply"].values,
            "performance_fee": prices["synthetic_address"].map(performance_fees).values,
            "management_fee": 0.0,
            "errors": "",
            "written_at": pd.to_datetime(prices["written_at"]).values,
        }
    )
    result["chain"] = result["chain"].astype("uint32")
    result["block_number"] = result["block_number"].astype("uint64")
    return result


def merge_into_vault_database(
    db: ApexMetricsDatabase,
    vault_db_path: Path,
) -> VaultDatabase:
    """Merge ApeX metadata into the shared vault database pickle.

    Existing ApeX identities are replaced in place while unrelated protocol
    rows are preserved. Missing ApeX ranking entries remain present because
    the reader retains their metadata and lifecycle state.

    :param db:
        Open owner-thread ApeX metrics database.
    :param vault_db_path:
        Shared vault metadata pickle path.
    :return:
        Updated shared vault database.
    """
    if vault_db_path.exists():
        vault_db = VaultDatabase.read(vault_db_path)
    else:
        vault_db_path.parent.mkdir(parents=True, exist_ok=True)
        vault_db = VaultDatabase()

    metadata = db.get_vault_metadata()
    # Convert DuckDB/Pandas nulls once before creating Python metadata rows.
    metadata = metadata.astype(object).where(pd.notna(metadata), None)
    added = 0
    updated = 0
    for record in metadata.to_dict(orient="records"):
        raw_redemption_delay = record["redemption_delay"]
        redemption_delay = None if raw_redemption_delay is None else pd.Timedelta(raw_redemption_delay).to_pytimedelta()
        official_vault = OFFICIAL_VAULTS_BY_ID.get(str(record["vault_id"]))
        spec, vault_row = create_apex_vault_row(
            vault_id=str(record["vault_id"]),
            name=official_vault.name if official_vault is not None else str(record["name"] or ""),
            description=official_vault.long_description if official_vault is not None else record["description"],
            short_description=official_vault.short_description if official_vault is not None else None,
            tvl=record["current_tvl"],
            share_count=record["current_share_count"],
            created_at=record["created_at"],
            first_seen=record["first_seen"],
            status=str(record["status"]),
            redemption_delay=redemption_delay,
            performance_fee=record["performance_fee"],
            deposit_fee=record["deposit_fee"],
        )
        if spec in vault_db.rows:
            updated += 1
        else:
            added += 1
        vault_db.rows[spec] = vault_row

    vault_db.write(vault_db_path)
    logger.info(
        "Merged %d ApeX vaults into %s (%d new, %d updated)",
        added + updated,
        vault_db_path,
        added,
        updated,
    )
    return vault_db
