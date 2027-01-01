"""Turn vault discoveries to human-readable and machine-readable tables."""

import datetime
import logging
import os
import threading
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import TypeVar

from eth_abi.exceptions import DecodingError
from requests.exceptions import HTTPError, RequestException
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput, ContractLogicError, MismatchedABI, Web3Exception, Web3RPCError, Web3ValueError
from web3.types import BlockIdentifier

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.classification import create_vault_instance, get_vault_class
from eth_defi.erc_4626.core import get_vault_protocol_name, is_lending_protocol, uses_hyperevm_latest_nav
from eth_defi.erc_4626.discovery_base import ERC4262VaultDetection
from eth_defi.erc_4626.vault_protocol.lagoon.offchain_metadata import LagoonMetadataSnapshot
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.event_reader.web3factory import Web3Factory
from eth_defi.middleware import ProbablyNodeHasNoBlock
from eth_defi.provider.broken_provider import get_safe_cached_latest_block_number
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.provider.rpcdb import RPCRequestStats
from eth_defi.token import TokenDiskCache
from eth_defi.vault.base import VaultBase, WithdrawalPeriod, flatten_vault_text, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.deposit_redeem import VaultDepositPermission
from eth_defi.vault.exception import UnsupportedVaultVersion, UnsupportedVaultProtocol
from eth_defi.vault.fee import BROKEN_FEE_DATA, FeeData
from eth_defi.vault.podcast_tags import add_podcast_available_tag
from eth_defi.vault.rpc_batch import is_metadata_snapshot_compatible
from eth_defi.vault.rpc_scan_state import classify_rpc_scan_failure, is_contract_read_failure
from eth_defi.vault.vaultdb import VaultRow

logger = logging.getLogger(__name__)

OptionalVaultRead = TypeVar("OptionalVaultRead")
ACTIVITY_STATUS_MIN_NAV = Decimal("5000")

#: Lifetime of successful observations in the 30-day metadata tier.
SLOW_METADATA_REFRESH_INTERVAL = datetime.timedelta(days=30)

OPTIONAL_READ_EXCEPTIONS = (AttributeError, NotImplementedError, ValueError)
BEST_EFFORT_READ_EXCEPTIONS = (
    *OPTIONAL_READ_EXCEPTIONS,
    ConnectionError,
    ProbablyNodeHasNoBlock,
    KeyError,
    RuntimeError,
    TimeoutError,
    TypeError,
    DecodingError,
    BadFunctionCallOutput,
    ContractLogicError,
    ExtraValueError,
    MismatchedABI,
    RequestException,
    Web3Exception,
    Web3RPCError,
    Web3ValueError,
)
ROW_READ_EXCEPTIONS = (
    *BEST_EFFORT_READ_EXCEPTIONS,
    AssertionError,
    ArithmeticError,
)

#: Permission reporting is optional, but must not hide adapter programming
#: errors.  Keep this deliberately narrower than BEST_EFFORT_READ_EXCEPTIONS.
DEPOSIT_PERMISSION_READ_EXCEPTIONS = (
    NotImplementedError,
    ConnectionError,
    TimeoutError,
    DecodingError,
    BadFunctionCallOutput,
    ContractLogicError,
    ExtraValueError,
    MismatchedABI,
    RequestException,
    Web3RPCError,
)


def _optional_vault_read(reader: Callable[[], OptionalVaultRead]) -> OptionalVaultRead | None:
    """Run a best-effort vault metadata read.

    Scan rows include optional fields that not every :py:class:`VaultBase`
    adapter supports. Treat only missing or explicitly unsupported adapter
    methods as empty values; unexpected exceptions still flow to
    :py:func:`create_vault_scan_record` and mark the vault as broken.

    :param reader:
        Zero-argument callable that reads one optional vault field.

    :return:
        Reader value, or ``None`` when the field is unavailable.
    """

    try:
        return reader()
    except OPTIONAL_READ_EXCEPTIONS:
        return None


def _best_effort_vault_read(reader: Callable[[], OptionalVaultRead]) -> OptionalVaultRead | None:
    """Run a non-critical vault metadata read.

    Activity status and lending-liquidity fields are scan-row adornments. Before
    the Mellow unification, these reads were fully best-effort and a failed RPC
    call only left the individual field empty. Preserve that behaviour so a
    transient or protocol-specific failure does not mark the whole vault row
    broken.

    :param reader:
        Zero-argument callable that reads one non-critical vault field.

    :return:
        Reader value, or ``None`` when the field cannot be read.
    """

    try:
        return reader()
    except BEST_EFFORT_READ_EXCEPTIONS as e:
        # Preserve the legacy field-level isolation for optional activity and
        # lending reads. These calls are not required to identify or price a
        # vault, and protocol adapters have historically raised heterogeneous
        # RPC/decode/runtime errors here.
        logger.debug(
            "Ignored failed non-critical vault read %s: %s",
            getattr(reader, "__qualname__", repr(reader)),
            e,
            exc_info=True,
        )
        return None


def fetch_deposit_permission(vault: VaultBase) -> VaultDepositPermission:
    """Read a vault-wide account-admission policy for a scan record.

    The report remains usable when a deployed adapter version lacks the
    protocol-specific view method or its node cannot answer a view call.  It
    intentionally catches only concrete transport, ABI and contract-call
    failures: implementation bugs such as ``AttributeError`` and ``TypeError``
    propagate to the row-level scanner guard instead of becoming ``unknown``.

    :param vault:
        Protocol adapter whose vault-wide account-admission policy is queried.

    :return:
        JSON-compatible enum representing account admission or an explicitly
        unknown status.
    """
    try:
        whitelisted = vault.is_whitelisted_deposit()
        assert type(whitelisted) is bool, f"Expected bool, got {type(whitelisted)}"
        if whitelisted:
            return VaultDepositPermission.whitelisted
        return VaultDepositPermission.permissionless
    except UnsupportedVaultProtocol:
        return VaultDepositPermission.unsupported_protocol
    except DEPOSIT_PERMISSION_READ_EXCEPTIONS as e:
        logger.debug(
            "Could not read deposit permission for vault %s: %s",
            vault.address,
            e,
            exc_info=True,
        )
        return VaultDepositPermission.unknown


def _fetch_total_assets(vault: VaultBase, block_identifier: BlockIdentifier) -> Decimal | None:
    """Fetch vault assets through the shared scan contract.

    ERC-4626 vaults expose ``totalAssets()`` through
    :py:meth:`eth_defi.erc_4626.vault.ERC4626Vault.fetch_total_assets`.
    Other :py:class:`eth_defi.vault.base.VaultBase` adapters, like Mellow, may
    not have that method. In those cases we fall back to ``fetch_nav()`` so all
    smart-contract vault protocols can use the same scan-record path.

    :param vault:
        Vault adapter instance.

    :param block_identifier:
        Block number or tag for the read.

    :return:
        Human-readable denomination-token TVL, or ``None`` if unavailable.
    """

    total_assets = _optional_vault_read(lambda: vault.fetch_total_assets(block_identifier))

    # For vaults without an ERC-4626 totalAssets() method, fall back to
    # fetch_nav(). Protocol adapters can still expose comparable TVL through
    # fetch_total_assets(); Mellow does this as share_price * total_supply, while
    # ForgeYields uses fetch_nav() because its canonical TVL is off-chain.
    if total_assets is None:
        total_assets = _optional_vault_read(lambda: vault.fetch_nav(block_identifier))

    return total_assets


def _fetch_total_supply(vault: VaultBase, block_identifier: BlockIdentifier) -> Decimal | None:
    """Fetch vault share supply if the adapter supports it.

    :param vault:
        Vault adapter instance.

    :param block_identifier:
        Block number or tag for the read.

    :return:
        Human-readable share supply, or ``None`` if unavailable.
    """

    return _optional_vault_read(lambda: vault.fetch_total_supply(block_identifier))


def _export_denomination_token(vault: VaultBase) -> dict | None:
    """Export denomination token metadata for scan rows.

    :param vault:
        Vault adapter instance.

    :return:
        Token metadata dictionary, or ``None`` if the vault does not expose a
        denomination token.
    """

    token = vault.denomination_token
    if token is None:
        return None

    exported_token = token.export()
    assert isinstance(exported_token, dict), f"Got {exported_token}"
    return exported_token


def _fetch_activity_status(vault: VaultBase, total_assets: Decimal | None, block_identifier: BlockIdentifier = "latest") -> dict[str, object]:
    """Fetch current deposit status and sizeable-vault activity fields.

    Deposit availability is always collected when an adapter has an
    authoritative state read. Closure reasons, redemption state and opening
    schedules remain limited to sizeable vaults to control scan cost.

    :param vault:
        Vault adapter instance.

    :param total_assets:
        Human-readable denomination-token TVL.

    :param block_identifier:
        Source block for adapters with block-tagged redemption request status.

    :return:
        Private scan-row status fields.
    """

    status = {
        "_deposits_open": None,
        "_deposit_closed_reason": None,
        "_redemption_closed_reason": None,
        "_redemption_request_observation": None,
        "_deposit_next_open": None,
        "_redemption_next_open": None,
    }

    # Deposit availability is compact current metadata, not a costly activity
    # diagnostic. In particular, T3tris needs this field even for a new or
    # empty vault whose native async flow makes ERC-4626 maxDeposit unusable.
    fetch_deposit_open = getattr(vault, "fetch_deposit_open", None)
    if fetch_deposit_open is not None:
        status["_deposits_open"] = _best_effort_vault_read(fetch_deposit_open)

    if total_assets is None or total_assets <= ACTIVITY_STATUS_MIN_NAV:
        return status

    status["_deposit_closed_reason"] = _best_effort_vault_read(vault.fetch_deposit_closed_reason)
    status["_deposit_next_open"] = _best_effort_vault_read(vault.fetch_deposit_next_open)
    observation = _best_effort_vault_read(lambda: vault.fetch_redemption_request_observation(block_identifier))
    if observation is not None:
        status["_redemption_request_observation"] = observation.export()
        status["_redemption_closed_reason"] = observation.closed_reason
        status["_redemption_next_open"] = observation.next_open
    else:
        status["_redemption_closed_reason"] = _best_effort_vault_read(vault.fetch_redemption_closed_reason)
        status["_redemption_next_open"] = _best_effort_vault_read(vault.fetch_redemption_next_open)

    return status


def _fetch_lending_stats(
    vault: VaultBase,
    detection: ERC4262VaultDetection,
    total_assets: Decimal | None,
    block_identifier: BlockIdentifier,
) -> dict[str, object]:
    """Fetch lending-specific row fields for lending protocols.

    Metadata discovery consumes these fields after NAV is read. Preserve the
    distinction between a legitimate missing metric (non-lending or below the
    activity threshold) and an attempted read that failed. The latter carries
    _lending_fields_unavailable so queue completion can retain prior verified
    economics with stale provenance instead of silently replacing them with
    fresh-looking nulls. Only adapters that opt into a common economic snapshot
    may combine liquidity and utilisation reads.

    :param vault:
        Vault adapter instance.

    :param detection:
        Vault detection metadata with protocol feature flags.

    :param total_assets:
        Human-readable denomination-token TVL.

    :param block_identifier:
        Block number or tag for the read.

    :return:
        Private scan-row lending fields.
    """

    stats = {
        "_available_liquidity": None,
        "_utilisation": None,
    }

    if not is_lending_protocol(detection.features):
        return stats
    if total_assets is None:
        stats["_lending_fields_unavailable"] = list(stats)
        return stats
    if total_assets <= ACTIVITY_STATUS_MIN_NAV:
        return stats

    snapshot_reader = getattr(vault, "fetch_lending_snapshot", None)
    fetch_metrics = getattr(vault, "fetch_lending_metrics", None)
    if snapshot_reader is not None:
        snapshot = _best_effort_vault_read(lambda: snapshot_reader(total_assets, block_identifier))
        if snapshot is not None:
            stats["_available_liquidity"], stats["_utilisation"] = snapshot
    elif fetch_metrics is not None:
        metrics = _best_effort_vault_read(lambda: fetch_metrics(block_identifier))
        if metrics is not None:
            stats["_available_liquidity"], stats["_utilisation"] = metrics
    else:
        stats["_available_liquidity"] = _best_effort_vault_read(lambda: vault.fetch_available_liquidity(block_identifier))
        stats["_utilisation"] = _best_effort_vault_read(lambda: vault.fetch_utilisation_percent(block_identifier))

    stats["_lending_fields_unavailable"] = [key for key, value in stats.items() if value is None]
    return stats


def _normalise_scan_note(notes: str | None, description: str | None, short_description: str | None) -> str | None:
    """Drop scan notes that only duplicate description fields.

    Some protocol adapters use :py:meth:`VaultBase.get_notes` as a generic
    "extra text" hook and fall back to the same off-chain description already
    exported as ``_description``. Keep distinct notes, warnings and source
    links, but avoid populating ``_notes`` with duplicate description text.
    Compare single-line versions so source paragraph breaks do not prevent
    deduplication. Distinct notes retain their original formatting.

    :param notes:
        Raw note from the vault adapter.
    :param description:
        Full vault description already exported separately.
    :param short_description:
        Short vault description already exported separately.
    :return:
        Distinct note, or ``None`` if it duplicates description text.
    """

    if not notes:
        return None

    if flatten_vault_text(notes) in {flatten_vault_text(description), flatten_vault_text(short_description)}:
        return None

    return notes


def _fetch_slow_metadata(
    readers: dict[str, Callable[[], object]],
    previous: VaultRow | None,
    *,
    force_refresh: bool,
) -> dict[str, object]:
    """Reuse the 30-day metadata tier until its successful observation expires.

    An RPC failure leaves previous values available. A failed forced read
    clears the cache date so the next rebuild retries. A successful read can
    deliberately report an unknown value.

    :param readers: Stored field keys and their reads at the scan block.
    :param previous: Compatible previous row. An empty row starts the tier.
        ``None`` requests an uncached read without recording an observation date.
    :param force_refresh: Read even while the previous observation is fresh.
    :return: Values and, when available, their last successful observation date.
    """
    if previous is None:
        return {key: _best_effort_vault_read(read) for key, read in readers.items()}

    now = native_datetime_utc_now()
    checked_at = previous.get("_slow_metadata_checked_at")
    values = {key: previous[key] for key in readers if key in previous}
    if not force_refresh and checked_at is not None and values.keys() == readers.keys() and checked_at <= now:
        values["_slow_metadata_checked_at"] = checked_at
        if now - checked_at < SLOW_METADATA_REFRESH_INTERVAL:
            return values

    refreshed = _best_effort_vault_read(lambda: {key: read() for key, read in readers.items()})
    if refreshed is not None:
        return {**refreshed, "_slow_metadata_checked_at": now}
    return {**dict.fromkeys(readers), **values}


def create_vault_scan_record(
    web3: Web3,
    detection: ERC4262VaultDetection,
    block_identifier: BlockIdentifier,
    token_cache: TokenDiskCache,
    metadata_snapshot: dict | None = None,
    slow_metadata_cache: VaultRow | None = None,
    force_slow_metadata_refresh: bool = False,
    lagoon_snapshot: LagoonMetadataSnapshot | None = None,
) -> dict:
    """Read adapter metadata and assemble one vault catalogue row.

    Discovery workers and queue recovery pass the source block or the latest
    tag for a current-state read.
    It returns a record for the caller to persist rather than writing the
    catalogue itself. Known unsupported contracts become explicit broken rows;
    transport failures and programming defects must remain visible to the
    phase boundary. Optional raw snapshots reduce standard input reads without
    replacing the adapter's protocol-specific validation or economic rules.

    :param web3: Worker-owned connection for the candidate's verified chain.
    :param detection: Classified candidate, including activity and deployment data.
    :param block_identifier: Source block for metadata and economic inputs.
    :param token_cache: Shared token metadata cache, or None to bypass caching.
    :param metadata_snapshot: Optional raw standard inputs from the same block.
    :param slow_metadata_cache: Previous catalogue row for the 30-day tier, or
        an empty dict for a first observation. ``None`` reads without updating the tier.
    :param force_slow_metadata_refresh: Bypass the 30-day deadline for a live repair.
    :param lagoon_snapshot: Lagoon answer to use instead of the shared cache.
        Ignored for other protocols.
    :return:
        Human-readable table fields and private fields prefixed with an underscore.
        _detection_data retains the typed candidate for catalogue persistence.
    """

    empty_record = {
        "Symbol": "",
        "Name": "",
        "Address": detection.address,
        "Protocol": "<unknown>",
        "Denomination": "",
        "Share token": "",
        "NAV": 0,
        "Peak NAV": 0,
        "Mgmt fee": None,
        "Perf fee": None,
        "Shares": 0,
        "Features": "",
        "features": set(detection.features),
        "First seen": detection.first_seen_at,
        "Link": None,
        "_detection_data": detection,
        "_fees": None,
        "_high_water_mark": None,
        "_flags": {},
        "_strategy_tags": None,
        "_notes": None,
        "_deposit_manager": None,
        "_deposit_permission": VaultDepositPermission.unknown.value,
        "_withdrawal_period": None,
        "_whitelist_notes": None,
        "_minimum_deposit": None,
        "_minimum_redemption": None,
        "_share_price_source": None,
    }

    try:
        vault = create_vault_instance(
            web3,
            detection.address,
            detection.features,
            token_cache=token_cache,
            default_block_identifier=block_identifier,
            current_deposit_permission=getattr(detection, "current_deposit_permission", None),
        )
    except (UnsupportedVaultVersion, Web3Exception, RequestException, ExtraValueError, ProbablyNodeHasNoBlock) as error:
        # Only recognised contract/version failures belong to this candidate.
        # Treating arbitrary constructor exceptions as broken metadata would
        # hide adapter defects or turn a provider outage into a weekly negative.
        if not isinstance(error, UnsupportedVaultVersion) and not is_contract_read_failure(error):
            raise
        logger.warning("Metadata deferred for %s: %s", detection.address, error)
        empty_record["Name"] = f"<broken: {type(error).__name__}>"
        empty_record["_rpc_failure_category"] = "unsupported"
        return empty_record

    if vault is None:
        # Probably not ERC-4626
        return empty_record

    unsupported_reason = getattr(vault, "unsupported_protocol_reason", None)
    if isinstance(unsupported_reason, str) and unsupported_reason:
        # A failed NAV/fee read must not erase an explicit integration exclusion.
        empty_record["_deposit_permission"] = VaultDepositPermission.unsupported_protocol.value

    if metadata_snapshot and is_metadata_snapshot_compatible(vault, metadata_snapshot, block_identifier):
        # Attach observations only at the source block used to construct the
        # adapter. Each consuming method still guards its own requested block;
        # specialised methods are free to bypass these ordinary raw inputs.
        vault._rpc_metadata_snapshot = metadata_snapshot

    try:
        if isinstance(vault, LagoonVault):
            vault.fetch_metadata_snapshot_for_scan(lagoon_snapshot)
        try:
            fees = vault.get_fee_data(block_identifier=block_identifier) if isinstance(vault, (MorphoV1Vault, MorphoV2Vault)) and type(vault).get_fee_data is VaultBase.get_fee_data else vault.get_fee_data()
        except (NotImplementedError, ValueError):
            fees = BROKEN_FEE_DATA

        assert isinstance(fees, FeeData), f"Got {type(fees)}: {fees}"

        total_assets = _fetch_total_assets(vault, block_identifier)
        total_supply = _fetch_total_supply(vault, block_identifier)
        denomination_token = _export_denomination_token(vault)

        withdrawal_period = _optional_vault_read(vault.get_withdrawal_period)
        if withdrawal_period is not None:
            assert isinstance(withdrawal_period, WithdrawalPeriod), f"Expected WithdrawalPeriod, got {type(withdrawal_period)}: {withdrawal_period}"
            lockup = withdrawal_period.max_period
        else:
            try:
                lockup = vault.get_estimated_lock_up()
            except ValueError as e:
                logger.error(f"Failed to read lockup for vault {vault} at {detection.address}: {e}", exc_info=e)
                lockup = None

            if lockup is not None:
                assert isinstance(lockup, datetime.timedelta), f"Expected timedelta, got {type(lockup)}: {lockup}"

        # Resolve vault flags from the smart contract state
        try:
            flags = vault.get_flags()
        except ValueError as e:
            logger.error(f"Failed to read flags for vault {vault} at {detection.address}: {e}", exc_info=e)
            flags = {}
        try:
            strategy_tags = vault.get_strategy_tags()
        except (AttributeError, ImportError, KeyError, NotImplementedError, RuntimeError, TypeError, ValueError) as error:
            logger.warning("Failed to read strategy tags for vault %s: %s", detection.address, error, exc_info=True)
            strategy_tags = None

        strategy_tags = add_podcast_available_tag(detection.chain, detection.address, strategy_tags)

        link = vault.get_link()
        protocol_name = get_vault_protocol_name(detection.features)
        activity_status = _fetch_activity_status(vault, total_assets, block_identifier)
        lending_stats = _fetch_lending_stats(vault, detection, total_assets, block_identifier)
        description = normalise_vault_description(vault.description)
        short_description = normalise_vault_short_description(vault.short_description)
        notes = _normalise_scan_note(vault.get_notes(), description, short_description)
        capability_resolver = getattr(vault, "get_deposit_manager_capability", None)
        deposit_manager_capability = capability_resolver() if capability_resolver is not None else None
        whitelist_notes_resolver = getattr(vault, "get_whitelist_notes", None)
        whitelist_notes = whitelist_notes_resolver() if whitelist_notes_resolver is not None else None
        share_price_source_resolver = getattr(vault, "get_share_price_source", None)
        share_price_source = share_price_source_resolver() if share_price_source_resolver is not None else None
        if slow_metadata_cache:
            previous_token = slow_metadata_cache.get("_denomination_token") or {}
            current_token = denomination_token or {}
            if slow_metadata_cache.get("features") != detection.features or any(previous_token.get(key) != current_token.get(key) for key in ("address", "decimals")):
                # The old amount belongs to a different adapter or token.
                slow_metadata_cache = {}
        slow_metadata = _fetch_slow_metadata(
            {"_minimum_deposit": lambda: vault.fetch_minimum_deposit(block_identifier)},
            slow_metadata_cache,
            force_refresh=force_slow_metadata_refresh,
        )
        minimum_redemption = _best_effort_vault_read(lambda: vault.fetch_minimum_redemption(block_identifier))

        data = {
            "Symbol": vault.symbol,
            "Name": vault.name,
            "Address": detection.address,
            "Denomination": vault.denomination_token.symbol if vault.denomination_token else None,
            "Share token": vault.share_token.symbol if vault.share_token else None,
            "NAV": total_assets,
            "Protocol": protocol_name,
            "Mgmt fee": fees.management,
            "Perf fee": fees.performance,
            "Deposit fee": fees.deposit,
            "Withdraw fee": fees.withdraw,
            "Protocol fee": fees.protocol,
            "Shares": total_supply,
            "First seen": detection.first_seen_at,
            "Features": ", ".join(sorted([f.name for f in detection.features])),
            "features": set(detection.features),
            "Link": link,
            "_detection_data": detection,
            "_denomination_token": denomination_token,
            "_share_token": vault.share_token.export() if vault.share_token else None,
            "_fees": fees,
            "_high_water_mark": vault.get_high_water_mark(),
            "_flags": flags,
            "_strategy_tags": strategy_tags,
            "_lockup": lockup,
            "_withdrawal_period": withdrawal_period,
            "_description": description,
            "_short_description": short_description,
            "_notes": notes,
            "_manager_name": vault.manager_name,
            "_share_price_source": share_price_source,
            "_morpho_offchain_data": vault.morpho_offchain_data if isinstance(vault, (MorphoV1Vault, MorphoV2Vault)) else None,
            "_morpho_api_status": vault.morpho_api_result.status.value if isinstance(vault, (MorphoV1Vault, MorphoV2Vault)) else None,
            "_deposit_manager": deposit_manager_capability.as_initial_public_schema() if deposit_manager_capability else None,
            "_deposit_permission": fetch_deposit_permission(vault).value,
            "_whitelist_notes": whitelist_notes,
            **slow_metadata,
            "_minimum_redemption": minimum_redemption,
        }
        data.update(activity_status)
        data.update(lending_stats)
        data.update(vault.fetch_scan_record_extra_data())
        return data
    except ExtraValueError:
        # No idea yet
        raise
    except ROW_READ_EXCEPTIONS as e:
        # Final row-level guard: record one broken vault row and continue the
        # wider scan when an adapter or RPC provider fails in an unexpected way.
        extra_message = ""
        if isinstance(e, HTTPError):
            # dRPC brokeness trap.
            # We should not try to process HTTP 400 entries
            if e.response is not None:
                extra_message = e.response.text

        # import ipdb ; ipdb.set_trace()

        # Probably caused by misdetecting a vault, then we try to call its functions and they return 0x (no data) instead of cleanly reverting
        # Not sure what is causing this
        #  When calling method: eth_call({'to': '0x463DE7D52bF7C6849ab3630Bb6F999eA0e03ED9F', 'from': '0x0000000000000000000000000000000000000000', 'data': '0x31ee80ca', 'gas': '0x1312d00'}, '0x15259fb')
        record = empty_record.copy()
        record["Name"] = f"<broken: {e.__class__.__name__}>"
        record["_rpc_failure_category"] = classify_rpc_scan_failure(e)
        logger.warning(
            "Could not read %s %s (%s): %s - %s",
            vault.__class__.__name__,
            detection.address,
            detection.features,
            str(e),
            extra_message,
            exc_info=False,
        )
        return record
    finally:
        if isinstance(vault, LagoonVault):
            vault.__dict__.pop("_lagoon_scan_snapshot", None)
            vault.__dict__.pop("_lagoon_scan_paused", None)


#: Connections and token caches are local to each worker thread (and therefore
#: also isolated across processes). Shared provider sessions would let concurrent
#: metadata candidates overwrite one another's attached request counters.
_metadata_worker_cache = threading.local()


def fetch_vault_scan_record_in_worker(
    web3factory: Web3Factory,
    detection: ERC4262VaultDetection,
    block_number: int,
    metadata_snapshot: dict | None = None,
    current_state: bool = False,
    slow_metadata_cache: VaultRow | None = None,
    force_slow_metadata_refresh: bool = False,
    lagoon_snapshot: LagoonMetadataSnapshot | None = None,
    token_cache_path: Path | None = None,
) -> dict:
    """Read one metadata candidate using a reusable worker connection.

    Worker-local connections and token caches serve threaded or process callers.
    Explicit historical blocks stay pinned. Live HyperCore-dependent valuations
    use the literal latest tag. Other current HyperEVM reads refresh the
    safe head to stay inside its short execution window.

    ``PROFILE_VAULT_METADATA_RPC=true`` attributes physical attempts to the
    selected adapter and method selector in the detached worker counters.
    The phase merges the profile even when an adapter raises.

    :param web3factory: Phase-owned factory with optional request accounting.
    :param detection: Classified vault candidate.
    :param block_number: Numeric source block, preserved for historical callers.
    :param metadata_snapshot: Optional raw inputs at the same source block.
    :param current_state: Permit a fresh HyperEVM head for live metadata only.
    :param slow_metadata_cache: Previous catalogue row for the live 30-day tier,
        or an empty dict for a first observation.
    :param force_slow_metadata_refresh: Bypass the 30-day deadline for this read.
    :param lagoon_snapshot: Lagoon answer from
        ``scripts/lagoon/rescan-lagoon-vaults.py``, used instead of the shared cache.
    :param token_cache_path: Token cache file. ``None`` uses the shared default;
        a preview passes a temporary file.
    :return: Metadata row from :py:func:`create_vault_scan_record`.
    """

    assert isinstance(detection, ERC4262VaultDetection), f"Expected ERC4262VaultDetection, got {type(detection)}"

    # Workers are reused across chains and later scheduler ticks. Cache by
    # factory endpoint configuration as well as worker identity so a provider
    # change does not accidentally keep reading through the previous connection.
    web3 = getattr(_metadata_worker_cache, "web3", None)
    factory_identity = getattr(web3factory, "rpc_url", web3factory)
    if web3 is None or getattr(_metadata_worker_cache, "factory_identity", None) != factory_identity:
        web3 = _metadata_worker_cache.web3 = web3factory()
        _metadata_worker_cache.factory_identity = factory_identity

    # Give each candidate a detached accumulator and merge it once in finally.
    # Reusing the connection is safe only if its old accounting attachment is
    # cleared after both success and failure; otherwise retries double count or
    # attribute the next candidate's reads to an already completed operation.
    rpc_request_stats = getattr(web3factory, "rpc_request_stats", None)
    metadata_stats = RPCRequestStats(operation="metadata") if rpc_request_stats is not None else None
    if metadata_stats is not None and os.environ.get("PROFILE_VAULT_METADATA_RPC", "false").lower() == "true":
        # Select the same class as the factory before the first read so a
        # failed constructor's requests also belong to the intended adapter.
        adapter = get_vault_class(detection.features)
        metadata_stats.metadata_adapter = adapter.__name__ if adapter is not None else "unknown"
    set_rpc_request_stats = getattr(web3, "set_rpc_request_stats", None)
    if callable(set_rpc_request_stats):
        set_rpc_request_stats(metadata_stats)

    try:
        token_cache = getattr(_metadata_worker_cache, "token_cache", None)
        if token_cache is None or getattr(_metadata_worker_cache, "token_cache_path", None) != token_cache_path:
            token_cache = _metadata_worker_cache.token_cache = TokenDiskCache(token_cache_path) if token_cache_path else TokenDiskCache()
            _metadata_worker_cache.token_cache_path = token_cache_path
        source_block: BlockIdentifier = block_number
        if current_state and uses_hyperevm_latest_nav(detection.chain, detection.address, detection.features):
            # Use the same HyperCore valuation rule as the point-in-time price pass.
            # Numbered historical reads retain their original source block.
            source_block = "latest"
        elif current_state and detection.chain == 999:
            source_block = get_safe_cached_latest_block_number(web3, chain_id=999)
        slow_metadata_options = {}
        if current_state and slow_metadata_cache is not None:
            slow_metadata_options = {"slow_metadata_cache": slow_metadata_cache, "force_slow_metadata_refresh": force_slow_metadata_refresh}
        return create_vault_scan_record(
            web3,
            detection,
            source_block,
            token_cache=token_cache,
            **({"metadata_snapshot": metadata_snapshot} if metadata_snapshot is not None else {}),
            **slow_metadata_options,
            **({"lagoon_snapshot": lagoon_snapshot} if lagoon_snapshot is not None else {}),
        )
    finally:
        if callable(set_rpc_request_stats):
            set_rpc_request_stats(None)
        if metadata_stats is not None:
            rpc_request_stats.merge(metadata_stats)


#: Compatibility alias for existing integrations. Execution uses worker-local
#: resources with either joblib backend; it does not require a subprocess.
create_vault_scan_record_subprocess = fetch_vault_scan_record_in_worker
