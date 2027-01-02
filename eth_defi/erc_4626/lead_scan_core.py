"""Core logic for scanning the vault leads.

- Does not scan historical prices, but only discovers vaults
"""

import datetime
import decimal
import hashlib
import logging
import os
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Literal

import pandas as pd
from eth_typing import HexAddress
from joblib import Parallel, delayed
from tqdm_loggable.auto import tqdm
from web3 import Web3

from eth_defi.chain import get_chain_name
from eth_defi.compat import native_datetime_utc_now
from eth_defi.enzyme.onyx_vault import EnzymeVault
from eth_defi.erc_4626 import lead_discovery_state
from eth_defi.erc_4626.classification import get_vault_class
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.discovery_base import LeadScanReport
from eth_defi.erc_4626.hypersync_discovery import HypersyncVaultDiscover
from eth_defi.erc_4626.lead_discovery_state import create_chain_classifier_signature
from eth_defi.erc_4626.scan import ACTIVITY_STATUS_MIN_NAV, fetch_vault_scan_record_in_worker
from eth_defi.event_reader.multicall_batcher import DEFAULT_MULTICALL_BATCH_SIZE
from eth_defi.hypersync.hypersync_timestamp import get_hypersync_block_height
from eth_defi.hypersync.utils import configure_hypersync_from_env
from eth_defi.provider.multi_provider import MultiProviderWeb3Factory, create_multi_provider_web3
from eth_defi.provider.named import get_provider_name
from eth_defi.provider.rpcdb import RPCRequestStats
from eth_defi.token import TokenDiskCache
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositPermission
from eth_defi.vault.rpc_batch import prepare_metadata_batch
from eth_defi.vault.rpc_scan_state import is_metadata_due, is_pending_metadata_current, load_rpc_scan_state, record_metadata_failure, save_rpc_scan_state
from eth_defi.vault.vaultdb import VaultDatabase

logger = logging.getLogger(__name__)

#: Minimum number of previously working vaults that must turn ``broken`` in one
#: classification pass before :py:func:`check_mass_broken_reclassification` aborts.
MASS_BROKEN_RECLASSIFICATION_MIN_VAULTS = 10

#: Share of previously working, freshly reclassified vaults that must turn
#: ``broken`` before :py:func:`check_mass_broken_reclassification` aborts.
MASS_BROKEN_RECLASSIFICATION_FRACTION = 0.2


def get_metadata_adapter_identity(features: set[ERC4626Feature]) -> str | None:
    """Identify the adapter that interprets the metadata inputs.

    An unchanged feature set can still dispatch to a replacement class. Store
    the fully qualified identity alongside the metadata behaviour version so a
    fresh observation can survive reclassification only when both still match.

    :param features: The complete feature set from a valid classification.
    :return: Qualified Python class name, or None for an unsupported candidate.
    """
    adapter = get_vault_class(features)
    if adapter is None:
        return None
    return f"{adapter.__module__}.{adapter.__qualname__}"


def check_mass_broken_reclassification(chain_id: int, previous_entries: dict[str, dict], fresh_entries: dict[str, dict]) -> None:
    """Refuse to persist a classification pass that breaks many working vaults.

    Real contracts rarely stop answering ERC-4626 probes, and transport failures
    raise rather than becoming features. A large share of working vaults turning
    ``broken`` at once therefore indicates a classifier bug. On 2026-11-14 a
    probe-grouping bug reclassified 8,080 of 8,589 Arbitrum vaults as ``broken``;
    persisting that cache would have stopped pricing them for up to a week.

    The check compares only addresses classified in this pass with their
    previous cached features, regardless of classifier version.

    :param chain_id: Chain being scanned, for the error message.
    :param previous_entries: Classification cache entries before this pass, keyed by lower-case address.
    :param fresh_entries: Entries produced by this pass, keyed by lower-case address.
    :return: None.
    :raise RuntimeError: If at least :py:data:`MASS_BROKEN_RECLASSIFICATION_MIN_VAULTS`
        previously working vaults, and at least :py:data:`MASS_BROKEN_RECLASSIFICATION_FRACTION`
        of the previously working vaults reclassified here, became ``broken``.
    """
    broken = [ERC4626Feature.broken.name]
    previously_working = [address for address in fresh_entries if (previous := previous_entries.get(address)) is not None and ERC4626Feature.broken.name not in previous.get("features", ())]
    newly_broken = [address for address in previously_working if fresh_entries[address]["features"] == broken]
    if len(newly_broken) >= MASS_BROKEN_RECLASSIFICATION_MIN_VAULTS and len(newly_broken) >= MASS_BROKEN_RECLASSIFICATION_FRACTION * len(previously_working):
        raise RuntimeError(f"Vault classification on chain {chain_id} would mark {len(newly_broken)} of {len(previously_working)} previously working vaults as broken, e.g. {newly_broken[:3]}; refusing to persist a likely classifier bug")


def display_vaults_table(
    df: pd.DataFrame,
    nav_threshold: Decimal = Decimal(1.1),
    max_entries: int | None = None,
) -> None:
    """Diplay scanned vault leads in the terminal

    - Only used for local diagnostics
    - See :py:func:`eth_defi.erc_4626.scan.create_vault_scan_record` for rows
    """

    # Format DataFrame output for terminal
    # df["First seen"] = df["First seen"].dt.strftime("%Y-%b-%d")

    if len(df) == 0:
        logger.info("No data")
        return

    df = df.copy()

    # Skip trash entries,
    # or pass env var for debug
    if not os.environ.get("PRINT_ALL_VAULTS"):
        df = df[df["NAV"] > 1_000]

    # Remove zero entries
    df = df.loc[df["NAV"] >= nav_threshold]

    # Keep operational logs compact and focused on vault identity and size.
    df = df[["Name", "Protocol", "Share token", "NAV"]]

    if max_entries is not None:
        df = df.head(max_entries)

    # Round dust to zero, drop to 4 decimals
    def round_below_epsilon(x, epsilon=Decimal("0.1"), round_factor=Decimal("0.001")):
        if isinstance(x, Decimal):
            # Eliminate dust
            x = Decimal("0") if abs(x) < epsilon else x

            float_x = float(x)

            # Get rid of numbers with too many digits
            if float_x >= 1e12:  # Trillions
                return f"{float_x / 1e12:.1f}T"
            elif float_x >= 1e9:  # Billions
                return f"{float_x / 1e9:.1f}G"
            elif float_x >= 1e6:  # Millions
                return f"{float_x / 1e6:.1f}M"
            elif float_x >= 1e3:  # Millions
                return f"{float_x / 1e6:.1f}K"
            else:
                try:
                    x = x.quantize(round_factor)
                except decimal.InvalidOperation:
                    logger.warning("Cannot quantise: %s", x)

        return x  # Not decimal

    # Apply the function to all elements in the DataFrame
    df = df.apply(lambda col: col.map(round_below_epsilon))

    with pd.option_context("display.max_rows", None, "display.max_columns", None, "display.width", 200):
        logger.info("Vault scan results:\n%s", df.to_string(index=False))


def scan_leads(
    json_rpc_urls: str,
    vault_db_file: Path,
    max_workers: int = 16,
    start_block: int | None = None,
    end_block: int | None = None,
    printer: Callable[[str], None] = print,
    backend: Literal["auto", "hypersync", "rpc"] = "auto",
    max_getlogs_range: int | None = None,
    hypersync_api_key: str | None = None,
    hypersync_concurrency: int | None = None,
    max_display_entries: int | None = None,
    rpc_request_stats: RPCRequestStats | None = None,
    web3: Web3 | None = None,
    force_metadata_refresh: bool = False,
    force_classification_refresh: bool = False,
    greylist: frozenset[HexAddress] = frozenset(),
    batch_size: int = DEFAULT_MULTICALL_BATCH_SIZE,
) -> LeadScanReport:
    """Core loop to discover new vaults on a chain.

    Resume indexed Hypersync events from the durable chain cursor, then refresh
    due classification and metadata independently. JSON-RPC is used for contract
    state, never event discovery. See :mod:`eth_defi.erc_4626.hypersync_discovery`.

    :param json_rpc_urls: Environment-supplied, space-separated fallback URLs.
    :param vault_db_file: Shared metadata pickle under the pipeline writer lock.
    :param max_workers: Maximum threaded metadata/feature-probe concurrency.
    :param start_block: Optional discovery start; defaults to the chain cursor.
    :param end_block: Optional inclusive discovery end; defaults to the RPC head.
    :param printer: Callback for human-readable scan progress.
    :param backend: ``auto`` or ``hypersync``; legacy ``rpc`` is rejected.
    :param max_getlogs_range: Deprecated compatibility argument, ignored.
    :param hypersync_api_key: Supplied Hypersync API key, or environment default.
    :param batch_size: Regular metadata and token-warmup payload limit.
    :param greylist:
        Caller-selected targets for isolated feature-probe requests on this chain.
        Defaults to empty. Classification remains strict on transport failures;
        metadata reads use their existing specialised adapter paths.

    :param force_classification_refresh:
        Bypass cached feature observations for an explicit discovery refresh.
        Also refresh metadata so an operator repair observes consistent inputs.

    :param force_metadata_refresh:
        Bypass metadata deadlines for an explicit operator refresh.

    :param hypersync_concurrency:
        Number of concurrent Hypersync stream requests.
        ``None`` falls back to the ``HYPERSYNC_CONCURRENCY`` env var,
        then to the Hypersync server default.
    :param max_display_entries:
        Maximum number of vaults included in the diagnostic results table.
        ``None`` displays all matching vaults.
    :param rpc_request_stats:
        Optional phase accumulator for physical JSON-RPC request accounting.
    :param web3:
        Optional phase-owned Web3 connection. Supplying it lets an outer
        scanner establish the chain id before entering exception-handled work.
    :return: Discovery report containing cumulative leads and classifications.
    """

    if backend not in {"auto", "hypersync"}:
        raise ValueError("Vault discovery requires Hypersync; SCAN_BACKEND must be auto or hypersync")
    if max_getlogs_range is not None:
        logger.warning("max_getlogs_range is ignored: event discovery uses Hypersync")

    # Refresh policy belongs to the caller, not the process environment. The
    # all-chain scheduler and standalone script pass their explicit repair flag;
    # library callers can independently refresh metadata through the arguments.
    force_metadata_refresh = force_metadata_refresh or force_classification_refresh
    assert isinstance(vault_db_file, Path)

    web3 = web3 or create_multi_provider_web3(json_rpc_urls, rpc_request_stats=rpc_request_stats)
    chain_id = web3.eth.chain_id

    # The parent process verified provider chain IDs above. Subprocess workers
    # rebuild Web3 from this factory; skip per-worker re-verification so we do not
    # storm the primary provider with eth_chainId probes and trip HTTP 429. Seed
    # the verified chain ID so worker-side provider switchover still rejects an
    # endpoint that mis-routes to the wrong chain.
    web3factory = MultiProviderWeb3Factory(json_rpc_urls, retries=5, skip_verification=True, expected_chain_id=chain_id, rpc_request_stats=rpc_request_stats, multicall_batch_size=batch_size)

    name = get_chain_name(chain_id)
    rpcs = get_provider_name(web3.provider)

    hypersync_config = configure_hypersync_from_env(web3, hypersync_api_key=hypersync_api_key, concurrency=hypersync_concurrency)
    printer(f"Scanning EVM vaults on chain {web3.eth.chain_id}: {name}, using rpcs: {rpcs}, using event backend hypersync, HyperSync: {hypersync_config.hypersync_url or '<not avail>'}, and {max_workers} workers")

    if not vault_db_file.exists():
        logger.info("Starting vault lead scan, created new database at %s", vault_db_file)
        existing_db = VaultDatabase()
    else:
        logger.info("Starting vault lead scan, using database at %s", vault_db_file)
        existing_db = VaultDatabase.read(vault_db_file)
        assert type(existing_db) == VaultDatabase, f"Got: {type(existing_db)}: {existing_db}"

    last_scanned_block = existing_db.last_scanned_block.get(chain_id)

    if start_block is None:
        start_block = existing_db.get_chain_start_block(web3.eth.chain_id)

    current_state = end_block is None
    if end_block is None:
        end_block = web3.eth.block_number
    else:
        assert type(end_block) == int

    if hypersync_config.hypersync_client:
        # Hypersync supplies indexed events; Web3 workers read only contract
        # classification/metadata. Event discovery has no eth_getLogs fallback.
        vault_discover = HypersyncVaultDiscover(
            web3,
            web3factory,
            hypersync_config.hypersync_client,
            max_workers=max_workers,
        )

        if not end_block:
            end_block = get_hypersync_block_height(hypersync_config.hypersync_client)

    else:
        raise RuntimeError("Vault lead discovery requires HyperSync; JSON-RPC event fallback is disabled")

    vault_discover.current_state = current_state
    existing_leads = existing_db.get_existing_leads_by_chain(chain_id)
    vault_discover.seed_existing_leads(existing_leads)

    classification_path = vault_db_file.parent / f"rpc-classification-{chain_id}.json"
    classification_entries = load_rpc_scan_state(classification_path)
    now = native_datetime_utc_now()
    classifier_version = create_chain_classifier_signature(chain_id)
    changed_classifiers = sum(entry.get("classifier_version") != classifier_version for entry in classification_entries.values())
    if changed_classifiers or force_classification_refresh:
        logger.info("Classification invalidation on chain %d: version-changed=%d, forced=%s, current signature=%s", chain_id, changed_classifiers, force_classification_refresh, classifier_version)
    if not force_classification_refresh:
        # Classification provenance is independent of metadata freshness.
        # Restore valid feature observations into the discoverer's cheap cache
        # so weekly event scans still update activity without probing every ABI.
        # A changed implementation signature forces new reads rather than
        # trusting feature names produced by an older classifier.
        for spec, row in existing_db.rows.items():
            if spec.chain_id != chain_id:
                continue
            detection = row["_detection_data"]
            address = detection.address.lower()
            entry = classification_entries.get(address)
            if entry is not None:
                if entry["classifier_version"] != classifier_version or now >= datetime.datetime.fromisoformat(entry["expires_at"]):
                    continue
                features = {ERC4626Feature[name] for name in entry["features"]}
                checked_at = datetime.datetime.fromisoformat(entry["checked_at"])
            else:
                # Legacy classification expires at its original weekly boundary.
                # Do not extend an unversioned old observation during migration.
                if classifier_version != lead_discovery_state.LEGACY_VAULT_CLASSIFIER_SIGNATURE or detection.updated_at is None or now - detection.updated_at >= datetime.timedelta(days=7):
                    continue
                features, checked_at = detection.features, detection.updated_at
            vault_discover.cached_features[address] = (features, checked_at)
        for address, entry in classification_entries.items():
            if entry["classifier_version"] == classifier_version and now < datetime.datetime.fromisoformat(entry["expires_at"]):
                vault_discover.cached_features[address] = ({ERC4626Feature[name] for name in entry["features"]}, datetime.datetime.fromisoformat(entry["checked_at"]))

    def persist_discovered_leads(report: LeadScanReport) -> None:
        """Commit complete event coverage before classification/metadata reads.

        Every unresolved candidate remains in the cumulative lead catalogue.
        Existing metadata and its independent completion state remain intact.

        Hypersync discovery invokes this callback only after fully fetching its
        event range, before protocol classification can fail. Persisting leads
        with the cursor prevents a bad adapter from forcing the next scan to
        replay millions of events. Metadata recovery relies on that cumulative
        catalogue; an incomplete event range must never advance its cursor.

        :param report: Fully fetched event range with cumulative leads.
        :return: None.
        """
        minimum = max(start_block, last_scanned_block or 0)
        if report.end_block <= minimum:
            raise RuntimeError(f"Incomplete discovery range on chain {chain_id}: {report.end_block} <= {minimum}")
        # A Chamber management transfer invalidates the old catalogue identity
        # and its risk rating. Historical prices remain in the price store.
        for address in report.former_infinite_trading_pools:
            spec = VaultSpec(chain_id, address)
            existing_db.leads.pop(spec, None)
            classification_entries.pop(address, None)
            if ERC4626Feature.infinite_trading_like in existing_db.rows.get(spec, {}).get("features", set()):
                existing_db.rows.pop(spec)
        existing_db.update_leads_and_rows(chain_id, report.end_block, report.leads, {})
        existing_db.write(vault_db_file)

    vault_discover.on_leads_discovered = persist_discovered_leads

    printer(f"Chain: {name}: scan range {start_block:,} - {end_block:,}")

    # Event coverage and classification have separate failure boundaries. The
    # callback above commits event coverage first; this result then supplies
    # protocol identities for metadata scheduling and price-reader selection.
    report = vault_discover.scan_vaults(start_block, end_block, greylist=greylist)
    end_block = report.end_block
    minimum_end_block = max(start_block, last_scanned_block or 0)
    if end_block <= minimum_end_block:
        message = f"Vault lead discovery did not advance past its scan range for chain {chain_id}: minimum={minimum_end_block}, received={end_block}"
        raise RuntimeError(message)
    existing_db.update_leads_and_rows(chain_id, end_block, report.leads, {})
    vault_detections = list(report.detections.values())
    fresh_classification_entries = {}
    for detection in vault_detections:
        address = detection.address.lower()
        if address in vault_discover.cached_features:
            continue
        days = 7 if ERC4626Feature.broken in detection.features else 28
        # Stable per-address jitter spreads refreshes over a day after the first
        # rollout without moving the observation time on every scheduler tick.
        # Negative classifications expire sooner so repaired contracts recover.
        jitter = int(hashlib.sha256(address.encode()).hexdigest()[:4], 16) % 24
        fresh_classification_entries[address] = {"features": sorted(feature.name for feature in detection.features), "checked_at": detection.updated_at.isoformat(), "expires_at": (detection.updated_at + datetime.timedelta(days=days, hours=jitter)).isoformat(), "classifier_version": classifier_version}
    check_mass_broken_reclassification(chain_id, classification_entries, fresh_classification_entries)
    classification_entries.update(fresh_classification_entries)
    save_rpc_scan_state(classification_path, classification_entries)

    # Keep metadata requests on threads so phase accounting is shared.
    worker_processor = Parallel(n_jobs=max_workers, backend="threading", return_as="generator")
    logger.info("Extracting remaining vault metadata for %d vaults", len(vault_detections))

    desc = f"Extracting vault metadata using {max_workers} workers"
    pending_path = vault_db_file.parent / f"rpc-pending-metadata-{chain_id}.json"
    pending = load_rpc_scan_state(pending_path)
    metadata_path = vault_db_file.parent / f"rpc-metadata-{chain_id}.json"
    metadata_entries = load_rpc_scan_state(metadata_path)
    metadata_version = lead_discovery_state.VAULT_METADATA_REFRESH_VERSION
    # Sidecars are scheduling hints, not proof that metadata still exists.
    # Restoring an older catalogue can leave newer successful observations
    # behind; rebuild missing rows immediately so a stale hint cannot withhold
    # their price readers until the next weekly metadata deadline.
    due_detections = []
    current_addresses = set()
    for detection in vault_detections:
        address = detection.address.lower()
        current_addresses.add(address)
        features = sorted(feature.name for feature in detection.features)
        queued = pending.get(address)
        if queued is not None:
            # Discovery has now confirmed the feature list. Keep the existing
            # retry count, deadline and repair request when only the scanner
            # version changed. A different protocol warrants a fresh attempt.
            if queued["features"] != features:
                queued = pending[address] = {
                    "features": features,
                    "next_attempt_at": now.isoformat(),
                    "force_slow_metadata_refresh": current_state and queued.get("force_slow_metadata_refresh", False),
                }
            queued.update(classifier_version=classifier_version, metadata_version=metadata_version)
            if ERC4626Feature.enzyme_onyx_like in detection.features:
                # Even a deferred retry needs the most recent handler policy.
                queued["current_deposit_permission"] = detection.current_deposit_permission
        if detection.get_spec() not in existing_db.rows or force_metadata_refresh:
            due_detections.append(detection)
        elif queued is not None:
            if now >= datetime.datetime.fromisoformat(queued["next_attempt_at"]):
                due_detections.append(detection)
        elif is_metadata_due(metadata_entries.get(address), features, classifier_version, now, metadata_version=metadata_version, adapter=get_metadata_adapter_identity(detection.features)):
            due_detections.append(detection)

    # An obsolete hint may refer to a removed lead or an excluded contract.
    # The complete discovery report establishes its absence.
    for address in pending.keys() - current_addresses:
        if not is_pending_metadata_current(pending[address], classifier_version, metadata_version):
            pending.pop(address)
    vault_detections = due_detections
    # Refresh cheap cumulative activity/classification on every discovered row,
    # independently of the expensive metadata deadline.
    for detection in report.detections.values():
        previous = existing_db.rows.get(detection.get_spec())
        if previous is not None:
            previous["_detection_data"] = detection
            # Onyx discovery checks the active deposit handlers on every pass.
            # Refresh both dependent fields even when the NAV and fee inputs
            # are still fresh. An inconclusive read must clear the old note.
            if ERC4626Feature.enzyme_onyx_like in detection.features and get_vault_class(detection.features) is EnzymeVault:
                permission = VaultDepositPermission(detection.current_deposit_permission or VaultDepositPermission.unknown)
                previous["_deposit_permission"] = permission.value
                previous["_whitelist_notes"] = EnzymeVault.get_permission_notes(permission)

    for detection in vault_detections:
        address = detection.address.lower()
        entry = pending.get(address, {})
        pending[address] = {**entry, "next_attempt_at": now.isoformat(), "features": sorted(feature.name for feature in detection.features), "classifier_version": classifier_version, "metadata_version": metadata_version}
        if current_state and force_metadata_refresh:
            pending[address]["force_slow_metadata_refresh"] = True
        # A first attempt can fail before the catalogue has a row. Persist
        # its policy before dispatch so a retry has the same adapter inputs.
        if ERC4626Feature.enzyme_onyx_like in detection.features:
            pending[address]["current_deposit_permission"] = detection.current_deposit_permission
    # Publish the retry queue before any raw-input or adapter RPC. If a batch
    # fails, the cache-hit path can resume these exact candidates without asking
    # Hypersync to rediscover the already committed event range.
    save_rpc_scan_state(pending_path, pending)
    if rpc_request_stats is not None:
        rpc_request_stats.operation = "metadata_inputs"
    token_cache = TokenDiskCache()
    try:
        snapshots = prepare_metadata_batch(vault_detections, web3factory, end_block, max_workers, token_cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV, batch_size=batch_size)
    finally:
        token_cache.close()
    rows = []
    work = (
        delayed(fetch_vault_scan_record_in_worker)(
            web3factory,
            detection,
            end_block,
            metadata_snapshot=snapshots.get(detection.address.lower()),
            current_state=current_state,
            slow_metadata_cache=existing_db.rows.get(detection.get_spec(), {}),
            force_slow_metadata_refresh=pending[detection.address.lower()].get("force_slow_metadata_refresh", False),
        )
        for detection in vault_detections
    )
    for row in tqdm(worker_processor(work), total=len(vault_detections), desc=desc):
        detection = row["_detection_data"]
        address = detection.address.lower()
        broken = str(row.get("Name", "")).startswith("<broken")
        if broken:
            record_metadata_failure(pending, metadata_entries, address, sorted(feature.name for feature in detection.features), classifier_version, now, row.get("_rpc_failure_category", "internal"), metadata_version=metadata_version, adapter=get_metadata_adapter_identity(detection.features))
            previous = existing_db.rows.get(detection.get_spec())
            if previous is not None:
                row = {**previous, "_detection_data": detection}
        else:
            _record_metadata_success(row, existing_db.rows.get(detection.get_spec(), {}), pending, metadata_entries, end_block, classifier_version, now)
        rows.append(row)
        existing_db.update_leads_and_rows(chain_id, end_block, {}, {detection.get_spec(): row})
        if len(rows) % 100 == 0:
            # Catalogue before queue removal: interruption can repeat metadata
            # for a committed row, but cannot drop a candidate whose row was
            # never persisted. Separate files provide bounded replay, not a
            # cross-file transaction. Leads were merged once above, not per row.
            existing_db.write(vault_db_file)
            save_rpc_scan_state(pending_path, pending)
            save_rpc_scan_state(metadata_path, metadata_entries)
    existing_db.write(vault_db_file)
    save_rpc_scan_state(pending_path, pending)
    save_rpc_scan_state(metadata_path, metadata_entries)

    printer(f"Total {len(rows)} vaults detected")

    if rows:
        df = pd.DataFrame(rows)
        # Parquet cannot export the raw Python objects,
        # so we remove columns that are marked Python-internal only
        df = df.drop(columns=[col for col in df.columns if col.startswith("_")])
        df = df.sort_values("First seen")
    else:
        df = pd.DataFrame()

    #
    # Save raw data rows
    #

    # output_fname = Path(f"{output_folder}/chain-{chain}-vaults.parquet")
    # parquet_df = df.copy()
    # parquet_df = parquet_df.fillna(pd.NA)  # fillna replaces None and NaN with pd.NA
    # # Avoid funny number issues
    # # pyarrow.lib.ArrowInvalid: ('Decimal precision out of range [1, 76]: 90', 'Conversion failed for column NAV with type object')
    # parquet_df["Mgmt fee"] = pd.to_numeric(parquet_df["Mgmt fee"], errors="coerce").astype("float64")
    # parquet_df["Perf fee"] = pd.to_numeric(parquet_df["Perf fee"], errors="coerce").astype("float64")
    # parquet_df["Shares"] = pd.to_numeric(parquet_df["Shares"], errors="coerce").astype("float64")
    # parquet_df["NAV"] = pd.to_numeric(parquet_df["NAV"], errors="coerce").astype("float64")
    # print(f"Saving raw data to {output_fname}")
    # parquet_df.to_parquet(output_fname)

    #
    # Save machine-readable output
    #

    # Save dict -> data mapping with raw data to be read in notebooks and such.
    # This will preserve raw vault detection objects.
    # Keyed by (chain id, address)
    data_dict = {r["_detection_data"].get_spec(): r for r in rows}
    report.rows = data_dict

    # A classification update can run just before the weekly metadata refresh.
    # Starting a fresh seven-day discovery timeout here would hide that deadline.
    # Include retained and newly written observations, but ignore removed leads
    # and queued retries, which the scheduler services even on a cache hit.
    report.next_metadata_refresh_at = min(
        (datetime.datetime.fromisoformat(metadata_entries[address]["next_attempt_at"]) for address in current_addresses - pending.keys() if address in metadata_entries),
        default=None,
    )

    if rows:
        display_vaults_table(df, max_entries=max_display_entries)

    printer(f"Saving vault pickled database to {vault_db_file}")
    # Merge new results
    existing_db.update_leads_and_rows(
        chain_id=chain_id,
        last_scanned_block=end_block,
        leads=report.leads,
        rows=data_dict,
    )
    existing_db.write(vault_db_file)
    printer(f"Chain: {name}: {len(report.leads)} leads, {len(report.detections)} detections, {len(report.rows)} metadata rows")
    printer(f"Vault database has {existing_db.get_lead_count()} entries")
    printer(f"Total: {len(rows)} vaults detected, last block is now {report.end_block:,}")

    return report


def _record_metadata_success(row: dict[str, Any], previous: dict[str, Any], pending: dict, observations: dict, block: int, classifier_version: str, now: datetime.datetime) -> None:
    """Complete a metadata candidate and retain unavailable economic fields.

    Both initial discovery and queue recovery use the same provenance rules.
    Retained liquidity/utilisation values are explicitly marked stale in the
    observation sidecar rather than presented as newly read values.

    :param row: Successful metadata record, mutated to retain missing economics.
    :param previous: Last stored metadata record, or an empty mapping.
    :param pending: Mutable pending candidate queue.
    :param observations: Mutable metadata observation catalogue.
    :param block: Numeric source block for the new metadata read.
    :param classifier_version: Signature used for this classification batch.
    :param now: Naive UTC observation time.
    :return: None.
    """
    detection = row["_detection_data"]
    address = detection.address.lower()
    pending.pop(address, None)
    features = sorted(feature.name for feature in detection.features)
    prior = observations.get(address, {})
    # Values from an earlier protocol identity or negative observation cannot
    # be promoted into fresh economics. Conversely, an explicitly failed lending
    # read may preserve a prior verified field with a stale marker. Ordinary
    # None values (non-lending/low-TVL vaults) intentionally clear old economics.
    adapter = get_metadata_adapter_identity(detection.features)
    same_protocol = prior.get("features") == features and prior.get("adapter", adapter) == adapter and prior.get("status") != "unavailable"
    entry = {
        "checked_at": now.isoformat(),
        "next_attempt_at": (now + datetime.timedelta(days=7)).isoformat(),
        "source_block": block,
        "status": "ok",
        "features": features,
        "classifier_version": classifier_version,
        "metadata_version": lead_discovery_state.VAULT_METADATA_REFRESH_VERSION,
        "adapter": adapter,
    }
    if same_protocol and row.get("_buoy_metadata_available") is False:
        for key in ("_description", "_short_description", "_manager_name"):
            if previous.get(key) is not None:
                row[key] = previous[key]
    for key in ("_available_liquidity", "_utilisation"):
        if same_protocol and key in row.get("_lending_fields_unavailable", []) and row.get(key) is None and previous.get(key) is not None:
            row[key] = previous[key]
            entry.setdefault("economics_stale", []).append(key)
    observations[address] = entry


def resume_pending_vault_metadata(web3: Web3, json_rpc_urls: str, vault_db_file: Path, max_workers: int, rpc_request_stats: RPCRequestStats, batch_size: int = DEFAULT_MULTICALL_BATCH_SIZE) -> int:
    """Resume due candidate metadata without repeating event discovery.

    Pending leads already exist durably in the legacy catalogue before its
    event cursor advances. Successful rows are committed in bounded batches;
    unsupported candidates retain previous metadata and a finite retry time.

    Called by the all-chain scanner when its event-discovery receipt is still
    valid. This operation performs network reads and persists catalogue/sidecar
    updates; it is not a read-only metadata accessor. It uses the current head
    for due candidates while leaving the event cursor exactly where it was.

    :param web3: Phase-owned, verified chain connection.
    :param json_rpc_urls: Environment-supplied fallback configuration.
    :param vault_db_file: Shared metadata pickle under the writer lock.
    :param max_workers: Maximum metadata thread concurrency.
    :param rpc_request_stats: Parent physical-attempt accumulator.
    :param batch_size: Regular metadata and token-warmup payload limit.
    :return: Remaining pending candidate count, including not-yet-due entries.
    """
    chain_id = web3.eth.chain_id
    path = vault_db_file.parent / f"rpc-pending-metadata-{chain_id}.json"
    pending = load_rpc_scan_state(path)
    now = native_datetime_utc_now()
    classifier_version = create_chain_classifier_signature(chain_id)
    metadata_version = lead_discovery_state.VAULT_METADATA_REFRESH_VERSION
    due = {address: entry for address, entry in pending.items() if now >= datetime.datetime.fromisoformat(entry["next_attempt_at"])}
    if not due:
        return len(pending)
    database = VaultDatabase.read(vault_db_file)
    leads = {address.lower(): lead for address, lead in database.get_existing_leads_by_chain(chain_id).items()}
    detections = []
    for address, entry in due.items():
        lead = leads.get(address)
        if lead is None:
            # Restoring an older catalogue can leave newer scheduling hints
            # behind. A sidecar cannot invent authoritative discovery data;
            # discard only the orphan hint and let normal discovery rebuild it.
            logger.warning("Discarding orphaned metadata sidecar after state restore: %s-%s", chain_id, address)
            pending.pop(address, None)
            continue
        if not is_pending_metadata_current(entry, classifier_version, metadata_version):
            # The scheduler will ask discovery to reclassify this candidate.
            # Standalone callers also leave it queued and avoid stale reads.
            continue
        detections.append(ERC4262VaultDetection(chain=chain_id, address=lead.address, first_seen_at_block=lead.first_seen_at_block, first_seen_at=lead.first_seen_at, features={ERC4626Feature[name] for name in entry["features"]}, updated_at=now, deposit_count=lead.deposit_count, redeem_count=lead.withdrawal_count, current_deposit_permission=entry.get("current_deposit_permission")))
    save_rpc_scan_state(path, pending)
    if not detections:
        return len(pending)
    factory = MultiProviderWeb3Factory(json_rpc_urls, retries=5, skip_verification=True, expected_chain_id=chain_id, rpc_request_stats=rpc_request_stats, multicall_batch_size=batch_size)
    rpc_request_stats.operation = "metadata_inputs"
    block = web3.eth.block_number
    token_cache = TokenDiskCache()
    try:
        snapshots = prepare_metadata_batch(detections, factory, block, max_workers, token_cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV, batch_size=batch_size)
    finally:
        token_cache.close()
    metadata_path = vault_db_file.parent / f"rpc-metadata-{chain_id}.json"
    metadata_entries = load_rpc_scan_state(metadata_path)
    rows = Parallel(n_jobs=max_workers, backend="threading", return_as="generator")(
        delayed(fetch_vault_scan_record_in_worker)(
            factory,
            detection,
            block,
            metadata_snapshot=snapshots.get(detection.address.lower()),
            current_state=True,
            slow_metadata_cache=database.rows.get(detection.get_spec(), {}),
            force_slow_metadata_refresh=due[detection.address.lower()].get("force_slow_metadata_refresh", False),
        )
        for detection in detections
    )
    for index, row in enumerate(tqdm(rows, total=len(detections), desc="Resuming candidate metadata"), 1):
        address = row["_detection_data"].address.lower()
        if str(row.get("Name", "")).startswith("<broken"):
            detection = row["_detection_data"]
            record_metadata_failure(pending, metadata_entries, address, sorted(feature.name for feature in detection.features), classifier_version, now, row.get("_rpc_failure_category", "internal"), metadata_version=metadata_version, adapter=get_metadata_adapter_identity(detection.features))
        else:
            detection = row["_detection_data"]
            _record_metadata_success(row, database.rows.get(detection.get_spec(), {}), pending, metadata_entries, block, classifier_version, now)
            database.update_leads_and_rows(chain_id, database.last_scanned_block[chain_id], {}, {detection.get_spec(): row})
        if index % 100 == 0:
            # Match initial discovery's catalogue-first publication order.
            # Retrying a committed row is safe; losing an uncommitted success
            # by removing its queue entry first would strand its metadata.
            database.write(vault_db_file)
            save_rpc_scan_state(path, pending)
            save_rpc_scan_state(metadata_path, metadata_entries)
    database.write(vault_db_file)
    save_rpc_scan_state(path, pending)
    save_rpc_scan_state(metadata_path, metadata_entries)
    logger.info("Chain %d metadata candidates remaining: %d", chain_id, len(pending))
    return len(pending)


#: Compatibility alias; the canonical name makes persistence and queue draining
#: explicit rather than suggesting a read-only network accessor.
fetch_pending_vault_metadata = resume_pending_vault_metadata
