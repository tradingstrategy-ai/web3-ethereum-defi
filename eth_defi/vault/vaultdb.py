"""Describe vault database pickle format."""

import datetime
import logging
import os
import pickle
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from io import BufferedIOBase
from pathlib import Path
from typing import Literal, NotRequired, TypeAlias, TypedDict

import pandas as pd
from atomicwrites import atomic_write
from eth_typing import HexAddress

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature, get_vault_protocol_name
from eth_defi.erc_4626.discovery_base import PotentialVaultMatch
from eth_defi.erc_4626.vault_protocol.lagoon.status import retain_lagoon_observations
from eth_defi.erc_4626.vault_protocol.morpho.flag_analytics import analyze_morpho_flags
from eth_defi.vault.base import VaultSpec, WithdrawalPeriod
from eth_defi.vault.fee import HighWaterMark
from eth_defi.vault.flag import NOT_IN_MORPHO_API, VaultFlag
from eth_defi.vault.price_source import PriceSource
from eth_defi.vault.risk import VaultTechnicalRisk
from eth_defi.vault.strategy_tag import StrategyTag

logger = logging.getLogger(__name__)


def get_pipeline_data_dir() -> Path:
    """Return the pipeline data directory, configurable via ``PIPELINE_DATA_DIR``.

    When the environment variable ``PIPELINE_DATA_DIR`` is set, all pipeline
    files (vault DB pickle, parquet, reader state, DuckDB, cycle state, lock)
    are stored under that directory.  Otherwise falls back to the standard
    ``~/.tradingstrategy/vaults`` location.

    :return:
        Absolute path to the pipeline data directory.
    """
    custom = os.environ.get("PIPELINE_DATA_DIR")
    if custom:
        return Path(custom).expanduser()
    return Path.home() / ".tradingstrategy" / "vaults"


#: Where we store the vault metadata database by default
DEFAULT_VAULT_DATABASE = Path.home() / ".tradingstrategy" / "vaults" / "vault-metadata-db.pickle"

#: Where we store cleaned prices - with columns share_price and raw_share_prcie
DEFAULT_RAW_PRICE_DATABASE = Path.home() / ".tradingstrategy" / "vaults" / "cleaned-vault-prices-1h.parquet"

#: Where we store the raw scan data prior to cleaning
DEFAULT_UNCLEANED_PRICE_DATABASE = Path.home() / ".tradingstrategy" / "vaults" / "vault-prices-1h.parquet"

#: The state per vault for reading vault prices, and disabled vaults
#:
#: See
DEFAULT_READER_STATE_DATABASE = Path.home() / ".tradingstrategy" / "vaults" / "vault-reader-state-1h.pickle"

#: See :py:attr:`eth_defi.erc_4626.vault.VaultReaderState`
VaultReaderData: TypeAlias = dict[VaultSpec, dict]


class VaultRow(TypedDict):
    """Vault info gathered during the vault discovery from the chain.

    - Avaulable as VaultDb pickle
    - Human readable entry
    - Machine readable data in :py:attr:`_detection_data`
    """

    Symbol: str

    Name: str

    Address: str

    Denomination: str

    NAV: Decimal

    Shares: Decimal

    Protocol: str

    #: URL-safe protocol label added during metric export and metadata repairs.
    protocol_slug: NotRequired[str]

    Link: str

    _detection_data: ERC4262VaultDetection

    #: Last published onchain NAV time, independent of metadata scan time.
    _nav_timestamp: NotRequired[datetime.datetime | None]

    #: Maximum age in seconds accepted by the Shift vault contract.
    _shift_nav_freshness_seconds: NotRequired[int | None]

    #: Block-tagged evidence of whether the vault accepts new redemption requests.
    _redemption_request_observation: NotRequired[dict[str, object] | None]

    #: Optional Buoy descriptive source availability; does not affect identity.
    _buoy_metadata_available: NotRequired[bool]

    #: Whether a successful Chamber description response is available.
    _infinite_trading_metadata_available: NotRequired[bool]

    _denomination_token: dict

    _lockup: datetime.timedelta | None

    #: Normal withdrawal wait bounds and mechanism.
    _withdrawal_period: NotRequired[WithdrawalPeriod | None]

    #: Block-pinned withdrawal capacity observation refreshed on its own TVL cadence.
    _withdrawal_capacity_observation: NotRequired[dict]

    features: set[ERC4626Feature]

    _flags: set[VaultFlag]

    #: Reviewed performance-fee accounting scope for public export.
    _high_water_mark: NotRequired[HighWaterMark | None]

    #: Maintained investment strategy classifications, or ``None`` where the
    #: vault's strategy information is missing.
    _strategy_tags: NotRequired[set[StrategyTag] | None]

    #: Override the risk level for this vault.
    #:
    #: If set, takes priority over :py:func:`~eth_defi.vault.risk.get_vault_risk`.
    _risk: VaultTechnicalRisk | None

    #: Manual review decision captured from the Hyperliquid review Google Sheet.
    #:
    #: Populated by ``scripts/hyperliquid/daily-vault-metrics.py`` when the
    #: Google Sheets credentials are configured. Kept in the pickle so that
    #: downstream consumers (``calculate_vault_record`` → JSON export) still
    #: see the latest human decision even if the sheet is unreachable on
    #: a given day.
    #:
    #: Stored as :py:class:`eth_defi.hyperliquid.vault_review_sync.ReviewStatus`
    #: (or ``None`` if the vault has no manual decision yet). We deliberately
    #: avoid importing the enum at module load time because the
    #: :py:mod:`eth_defi.hyperliquid.vault_review_sync` module lazy-imports
    #: ``gspread``, which is an optional dependency.
    _manual_review_status: object | None

    #: Cached Morpho Blue GraphQL API warning data (vault + market warnings).
    #:
    #: Set by :py:func:`eth_defi.erc_4626.scan.create_vault_scan_record` for Morpho vaults.
    #: ``None`` for non-Morpho vaults or if the API fetch failed/timed out.
    #: The value is a :py:class:`eth_defi.erc_4626.vault_protocol.morpho.offchain_metadata.MorphoVaultData`
    #: TypedDict when populated.
    _morpho_offchain_data: dict | None

    #: Last Morpho lookup outcome; old pickle rows may lack this private key.
    _morpho_api_status: NotRequired[Literal["found", "not_found", "transient_error"] | None]

    #: First-party Nest contract catalogue and CMS snapshot for a Nest vault.
    _nest_offchain_data: NotRequired[dict | None]

    #: Static two-way public vault transaction adapter support, or ``None``.
    #:
    #: This private scanner value is copied to ``deposit_manager`` in the JSON
    #: export.  It is deliberately cleared when a rescan is broken.
    _deposit_manager: dict | None

    #: Vault-wide deposit policy as ``whitelisted``, ``permissionless``, or
    #: ``unknown``. Native perp DEX compatibility mappings are qualified by
    #: ``_whitelist_notes``.
    #:
    #: Stored independently from ``_deposit_manager`` in scanner metadata and
    #: exported at top level. Missing values in legacy pickles mean ``unknown``.
    _deposit_permission: NotRequired[str]

    #: Permission derived from the latest Hyperliquid vault-details flags.
    #: The metadata normaliser uses this marker to distinguish an open vault
    #: from an older row whose missing closure reason is ambiguous.
    _hyperliquid_deposits_open: NotRequired[bool | None]

    #: Optional caveat for the exported vault-wide whitelist classification.
    _whitelist_notes: NotRequired[str | None]

    #: Source-proven minimum deposit in decimal denomination-token units.
    #:
    #: Native collectors can supply the investor app's deposit floor.
    #: ``0`` means a verified absence of a minimum. An unresolved amount or
    #: a missing field in a legacy pickle is represented as ``None``.
    _minimum_deposit: NotRequired[Decimal | None]

    #: Naive UTC time of the last successful read of the 30-day metadata tier.
    #: The scanner keeps this date when it reuses a saved minimum deposit.
    _slow_metadata_checked_at: NotRequired[datetime.datetime]

    #: Source-proven minimum redemption in decimal vault-share units.
    #:
    #: ``0`` means the scanner verified that this vault has no minimum.
    #: ``None`` means the adapter could not establish the value. Missing in a
    #: legacy pickle also means ``None``.
    _minimum_redemption: NotRequired[Decimal | None]

    #: Protocol-supplied vault manager or curator display name.
    #:
    #: Used by :py:func:`eth_defi.vault.curator.identify_curator` when the
    #: vault name itself does not contain the curator brand.
    _manager_name: str | None

    #: Last Lagoon detail request outcome, independent of retained text.
    _lagoon_metadata_outcome: NotRequired[str]

    #: Last successful Lagoon detail timestamp, as naive UTC ISO text.
    _lagoon_metadata_fetched_at: NotRequired[str | None]

    #: Reviewed curator identity declared by a vault adapter. A display
    #: partner name alone is not sufficient evidence for this field.
    _curator_slug: NotRequired[str | None]

    #: Human-readable vault note captured by the vault scanner.
    _notes: str | None

    #: Protocol deployment slug for native vault integrations.
    #:
    #: For now this is populated by Lighter so the metrics export can state
    #: whether a native Lighter pool belongs to the ``ethereum`` or
    #: ``robinhood`` deployment. It is optional for existing EVM vault rows.
    _deployment: NotRequired[str | None]

    #: Real EVM chain associated with a native protocol deployment.
    #:
    #: For now this is populated for Lighter on Ethereum (1) and Lighter on
    #: Robinhood Chain (4663). It must not replace the synthetic chain ID in
    #: ``_detection_data`` because that ID is the Lighter price-partition and
    #: :class:`~eth_defi.vault.base.VaultSpec` identity.
    _deployment_chain_id: NotRequired[int | None]

    #: Derive v3 deposit asset, separate from its USD accounting denomination.
    _derive_deposit_asset: NotRequired[dict | None]

    #: Derive v3 curator wallet address, retained for later identity verification.
    _derive_curator: NotRequired[str | None]

    #: Native source identity, provenance and public eligibility decisions.
    _neutral_trade: NotRequired[dict | None]

    #: Source used to produce the vault share-price series.
    #:
    #: Missing in legacy pickles and adapters without a known price source.
    _share_price_source: NotRequired[PriceSource | None]

    #: Whether the current UTC daily-flow observation is provisional.
    _daily_flow_current_day_is_provisional: NotRequired[bool]

    __annotations__ = {
        "First seen at": datetime.datetime,
        "Mgmt fee": float,
        "Perf fee": float,
        "Deposit fee": float,
        "Withdrawal fee": float,
        "Protocol fee": float,
        "Share token": str,
        "Peak NAV": Decimal,
    }


#: Legacy pickle format
VaultDatabaseOld: TypeAlias = dict[VaultSpec, VaultRow]


def _is_broken_row(row: VaultRow) -> bool:
    """Check if a vault row represents a broken/failed scan result.

    When the vault scanner encounters an RPC transient error (e.g. HTTP 400/500),
    it creates a placeholder record with ``<broken: ...>`` as the name and empty
    denomination.  Such records should not overwrite previously good metadata.
    """
    name = row.get("Name") or ""
    return name.startswith("<broken") or (not name and not row.get("Denomination"))


def has_good_fee_data(vault_row: VaultRow) -> bool:
    """Check if the vault row has good fee data."""
    mgmt_fee = vault_row.get("Mgmt fee")
    perf_fee = vault_row.get("Perf fee")

    # "-" is legacy dat string, should not be used anymore

    if mgmt_fee in (None, "-") or perf_fee in ("-", None):
        return False
    return True


@dataclass(slots=True)
class VaultDatabase:
    """Metadata for all vaults across all chains we know about.

    - The pickle format dump for vault-db.pickle
    - Does not include share price/TVL data, only metadata

    Manually checking the contents:

    .. code-block:: python

        from eth_defi.vault.vaultdb import VaultDatabase
        from eth_defi.vault.base import VaultSpec

        vault_db = VaultDatabase.read()
        # Choose D2 HYPE++ on Arbitrum
        spec = VaultSpec(chain_id=42161, vault_address="0x75288264FDFEA8ce68e6D852696aB1cE2f3E5004")
        vault_metadata = vault_db.rows[spec]
        print(vault_metadata)

    """

    #: Correctly detected vaults.
    #:
    #: (chain id, address)  -> vault info mapping for detected vaults
    rows: dict[VaultSpec, VaultRow] = field(default_factory=dict)

    #: (chain id, address)  -> vault info mapping for ongoing scans on which we are still unsure
    #:
    #: Persistent to continue scan
    leads: dict[VaultSpec, PotentialVaultMatch] = field(default_factory=dict)

    #: Keep the track of the last scanned block for each chain so we do not start from the beginning,
    #
    #: Chain id -> block number.
    last_scanned_block: dict[int, int] = field(default_factory=dict)

    @staticmethod
    def read(path: Path | BufferedIOBase = DEFAULT_VAULT_DATABASE) -> "VaultDatabase":
        """Load the picked file.

        Example:

        .. code-block:: python

            from eth_defi.vault.vaultdb import VaultDatabase

            # Load from the default location on local filesystem
            vault_db = VaultDatabase.read()

            print(f"We have data for {vault_db.get_lead_count()} potential vaults")

        """
        try:
            if isinstance(path, BufferedIOBase):
                existing_db = pickle.load(path)
            else:
                existing_db = pickle.load(path.open("rb"))
        except Exception as e:
            raise RuntimeError(f"Could not read vault database from {path}: {e}") from e
        return existing_db

    def write(self, path: Path = DEFAULT_VAULT_DATABASE):
        """Do an atomic write to avoid corrupted data."""

        with atomic_write(path, mode="wb", overwrite=True) as f:
            pickle.dump(self, f, protocol=4)

    def get_lead_count(self) -> int:
        return len(self.leads)

    def get_chain_start_block(self, chain_id: int, default_start_block=1) -> int:
        """Get the block to start scanning from for a given chain id.

        - Used to for iterative scanning
        """
        last_block = self.last_scanned_block.get(chain_id)
        if last_block is not None:
            return last_block + 1
        return default_start_block

    def get_existing_leads_by_chain(self, chain_id: int) -> dict[HexAddress, PotentialVaultMatch]:
        """Get existing leads for a given chain id.

        - Used to for iterative scanning
        """
        return {spec.vault_address: lead for spec, lead in self.leads.items() if spec.chain_id == chain_id}

    def update_leads_and_rows(
        self,
        chain_id: int,
        last_scanned_block: int,
        leads: dict[HexAddress, PotentialVaultMatch],
        rows: dict[VaultSpec, VaultRow],
    ):
        assert type(chain_id) == int
        assert type(last_scanned_block) == int
        assert type(rows) == dict
        assert type(leads) == dict
        self.last_scanned_block[chain_id] = last_scanned_block
        self.leads.update({VaultSpec(chain_id, addr): lead for addr, lead in leads.items()})
        self._merge_rows(rows)

    def _merge_rows(self, new_rows: dict[VaultSpec, VaultRow]):
        """Merge new vault rows, preserving good data over broken rescans.

        If a vault already has good metadata (name, denomination, NAV)
        and the new scan produced a broken record (e.g. due to an RPC
        transient failure), the existing good entry is kept instead of
        being overwritten.
        """
        for spec, new_row in new_rows.items():
            existing = self.rows.get(spec)
            if existing is not None and _is_broken_row(new_row) and not _is_broken_row(existing):
                logger.info(
                    "Skipping broken rescan for %s-%s (name=%s), keeping existing good data (name=%s)",
                    spec.chain_id,
                    spec.vault_address,
                    new_row.get("Name"),
                    existing.get("Name"),
                )
                retained = existing.copy()
                retained["_deposit_manager"] = None
                self.rows[spec] = retained
                continue

            # Capacity has its own refresh schedule. A metadata-only replacement
            # must retain it while the protocol identity remains the same.
            if existing is not None and "_withdrawal_capacity_observation" not in new_row and existing.get("features") == new_row.get("features") and "_withdrawal_capacity_observation" in existing:
                new_row = new_row.copy()
                new_row["_withdrawal_capacity_observation"] = existing["_withdrawal_capacity_observation"]

            # Keep saved classifications when the adapter supplies no strategy.
            # Podcast coverage can still be present in that case because the
            # scanner adds it independently of the adapter.
            scanned_tags = new_row.get("_strategy_tags")
            saved_tags = existing.get("_strategy_tags") if existing is not None else None
            if saved_tags is not None and (scanned_tags is None or scanned_tags == {StrategyTag.podcast_available}):
                new_row = new_row.copy()
                new_row["_strategy_tags"] = saved_tags if scanned_tags is None else scanned_tags.union(saved_tags)

            # Missing provider text is not an instruction to delete previously
            # published Lagoon descriptions, including migration-filled rows.
            if existing is not None and ERC4626Feature.lagoon_like in new_row.get("features", set()):
                new_row = new_row.copy()
                for field in ("_description", "_short_description"):
                    if not (new_row.get(field) or "").strip() and (existing.get(field) or "").strip():
                        new_row[field] = existing[field]
                        observed_at = existing.get("_lagoon_metadata_fetched_at")
                        age = str(native_datetime_utc_now() - datetime.datetime.fromisoformat(observed_at)) if observed_at else "age unknown"
                        log = logger.info if new_row.get("_lagoon_metadata_outcome") == "success" else logger.warning
                        log(
                            "Retaining Lagoon text for %s field %s after %s/empty response; retained text age unknown; previous detail observation age: %s",
                            spec,
                            field,
                            new_row.get("_lagoon_metadata_outcome", "unavailable"),
                            age,
                        )
                retain_lagoon_observations(spec, new_row, existing)

            if existing is not None and new_row.get("_infinite_trading_metadata_available") is False and existing.get("features") == new_row.get("features"):
                # The API cache may be empty just after an isolated backfill.
                # Preserve published text during the outage and accept newer onchain data.
                new_row = new_row.copy()
                for field in ("_description", "_short_description"):
                    if new_row.get(field) is None and existing.get(field) is not None:
                        new_row[field] = existing[field]

            if existing is not None and new_row.get("_morpho_api_status") == "transient_error":
                # A provider cooldown is not evidence that a previously flagged
                # vault is clean. Keep API-derived warnings while onchain data
                # and maintained descriptions continue to update.
                new_row = new_row.copy()
                for name in ("_morpho_offchain_data", "_manager_name"):
                    if existing.get(name) is not None:
                        new_row[name] = existing[name]
                morpho_flags = {VaultFlag.morpho_issues, VaultFlag.not_in_morpho_api}
                retained_flags = set(existing.get("_flags") or ()) & morpho_flags
                new_row["_flags"] = set(new_row.get("_flags") or ()) | retained_flags
                # Match adapter note priority: new maintained notes win. Rebuild
                # API warnings from retained data rather than reviving old copy.
                if not new_row.get("_notes"):
                    if VaultFlag.not_in_morpho_api in retained_flags:
                        new_row["_notes"] = NOT_IN_MORPHO_API
                    elif new_row.get("_morpho_offchain_data"):
                        new_row["_notes"] = analyze_morpho_flags(new_row["_morpho_offchain_data"]).note

            self.rows[spec] = new_row

    def limit_to_single_vault(self, vault_spec: VaultSpec) -> "VaultDatabase":
        """Limit results to a single vault.

        Used for diagnostics.
        """
        rows = {spec: value for spec, value in self.rows.items() if spec == vault_spec}
        return VaultDatabase(
            rows=rows,
            leads={},
            last_scanned_block={},
        )

    @staticmethod
    def to_dataframe(rows: Iterable[VaultRow]) -> pd.DataFrame:
        """Convert selected vault rows to a Pandas DataFrame for diagnostics."""
        data = []
        for row in rows:
            detection_data: ERC4262VaultDetection = row.get("_detection_data")
            chain_id = detection_data.chain
            address = detection_data.address
            features = row.get("features") or detection_data.features
            protocol = get_vault_protocol_name(features)
            entry = {
                "chain_id": chain_id,
                "vault_address": address,
                "name": row.get("Name"),
                "denomination": row.get("Denomination"),
                "protocol": protocol,
                "tvl": row.get("NAV"),
                "last_block": getattr(detection_data, "last_scanned_block", None),
            }
            data.append(entry)
        return pd.DataFrame(data)

    #
    # Backwards compatibility methods, do not use in the future
    #

    def __len__(self):
        return len(self.rows)

    def keys(self) -> Iterable[VaultSpec]:
        """Iterable human readable vault (chain, address) tuples."""
        return self.rows.keys()

    def values(self) -> Iterable[VaultRow]:
        """Iterable human readable rows."""
        return self.rows.values()

    def items(self) -> Iterable[tuple[HexAddress, VaultRow]]:
        """Iterable human readable rows."""
        return self.rows.items()

    def get(self, key: VaultSpec, default=None) -> VaultRow | None:
        """Get vault row by spec."""
        return self.rows.get(key, default)


def read_default_vault_prices() -> pd.DataFrame:
    """Read the default raw vault prices database.

    - Use the default cleaned price data file
    """
    return pd.read_parquet(DEFAULT_RAW_PRICE_DATABASE)
