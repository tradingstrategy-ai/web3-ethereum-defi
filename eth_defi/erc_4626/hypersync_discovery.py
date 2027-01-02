"""Find vaults onchain using Hypersync.

Identify potential vaults by ERC-4626 events and protocol-specific registry
or factory evidence. Probe ambiguous contracts before catalogue publication.
"""

import asyncio
import logging
from copy import copy

import requests
from eth_abi.exceptions import DecodingError
from eth_typing import HexAddress, HexStr
from tqdm_loggable.auto import tqdm
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

from eth_defi.abi import get_topic_signature_from_event
from eth_defi.chain import get_chain_name
from eth_defi.compat import native_datetime_utc_fromtimestamp
from eth_defi.enzyme.blue_discovery import create_enzyme_blue_factory_candidate, fetch_enzyme_blue_dispatchers_for_chain, fetch_enzyme_blue_vault_deployed_event_topic, is_enzyme_blue_factory_log
from eth_defi.enzyme.onyx_discovery import ENZYME_BASE_CHAIN_ID, create_enzyme_factory_candidate, decode_enzyme_deposit_handler_event, fetch_enzyme_deposit_handler_event_topics, fetch_enzyme_shares_deployed_event_topic, fetch_enzyme_shares_factories_for_chain, is_enzyme_factory_log
from eth_defi.erc_4626.discovery_base import HardcodedVaultLeadSources, LeadScanReport, PotentialVaultMatch, VaultDiscoveryBase, add_enzyme_blue_factory_candidate_lead, add_enzyme_factory_candidate_lead, add_mellow_factory_candidate_lead, add_wildcat_market_candidate_lead, get_vault_discovery_events, get_vault_event_topic_map, is_configuration_event, is_deposit_event
from eth_defi.erc_4626.vault_protocol.buoy.constants import BUOY_CHAIN_ID, BUOY_CREATED_TOPICS
from eth_defi.erc_4626.vault_protocol.buoy.discovery import fetch_buoy_factories, fetch_buoy_vaults
from eth_defi.erc_4626.vault_protocol.infinite_trading.constants import FACTORIES as CHAMBER_FACTORIES
from eth_defi.erc_4626.vault_protocol.infinite_trading.discovery import decode_created_pool, fetch_managed_pools, get_creation_topics, get_flow_topics
from eth_defi.erc_4626.vault_protocol.wildcat.discovery import create_wildcat_market_candidate, fetch_wildcat_deployment, fetch_wildcat_market_added_event_topic, is_wildcat_registry_log
from eth_defi.event_reader.web3factory import Web3Factory
from eth_defi.hypersync.hypersync_timestamp import HypersyncFlaky, get_hypersync_block_height_with_retries, is_hypersync_next_block_range_error, is_hypersync_rate_limit_error, is_hypersync_retryable_runtime_error
from eth_defi.mellow.discovery import create_mellow_factory_candidate, fetch_mellow_created_event_topic, fetch_mellow_factories_for_chain, is_mellow_factory_log
from eth_defi.middleware import ProbablyNodeHasNoBlock, SomeCrappyRPCProviderException
from eth_defi.provider.fallback import ExtraValueError

try:
    import hypersync
    from hypersync import BlockField, LogField
except ImportError as e:
    raise ImportError("Install the library with optional HyperSync dependency to use this module") from e

from eth_defi.hypersync.session import open_hypersync_stream

logger = logging.getLogger(__name__)

ENZYME_DEPOSIT_HANDLER_EVENT_TOPICS = frozenset(fetch_enzyme_deposit_handler_event_topics())

VAULT_LEAD_HEIGHT_CHECK_ATTEMPTS = 3
VAULT_LEAD_HEIGHT_CHECK_RETRY_SLEEP = 30


class HypersyncCrappedOut(Exception):
    pass


def _raise_recoverable_hypersync_error(e: RuntimeError, reason: str) -> None:
    """Convert known recoverable Hypersync runtime errors to discovery errors."""
    if not is_hypersync_retryable_runtime_error(e):
        return
    if is_hypersync_rate_limit_error(e):
        raise HypersyncCrappedOut(f"Hypersync rate limited [{reason}]: {e}") from e
    if is_hypersync_next_block_range_error(e):
        raise HypersyncCrappedOut(f"Hypersync stream pagination failed [{reason}]: {e}") from e


class HypersyncVaultDiscover(VaultDiscoveryBase):
    """Autoscan the chain for 4626 vaults.

    - First build map of potential contracts using :py:meth:`scan_potential_vaults`
    - Then probe given contracts and determine their ERC-4626 vault properties

    See :ref:`scan-erc_4626_vaults` for usage.
    """

    def __init__(
        self,
        web3: Web3,
        web3factory: Web3Factory,
        client: hypersync.HypersyncClient,
        max_workers: int = 8,
        recv_timeout: float = 90.0,
    ):
        """Create vault discover.

        :param web3:
            Current process web3 connection

        :param web3factory:
            Used to initialise connection in created worker threads/processes

        :param client:
            HyperSync client used to scan lead event data

        :param recv_timeout:
            Hypersync core reading loop timeout.

        :param max_workers:
            How many worker processes use in multicall probing
        """
        super().__init__(max_workers=max_workers)
        self.web3 = web3
        self.web3factory = web3factory
        self.client = client
        self.recv_timeout = recv_timeout
        self.infinite_trading_pools: set[HexAddress] | None = None
        self.chamber_creation_topics = get_creation_topics(web3) if web3.eth.chain_id in CHAMBER_FACTORIES else ()
        self.chamber_flow_topics = get_flow_topics(web3) if self.chamber_creation_topics else ()

    def get_topic_signatures(self) -> list[HexStr]:
        """Get topic signatures that can seed vault leads.

        - Find contracts emitting these events
        - Later prod these contracts to see which of them are proper vaults
        - A deposit event is enough to create a lead. Some large vaults have
          not emitted withdrawal events yet because funds are still locked or
          the vault is in a pre-deposit phase.
        - Also includes protocol-specific vault flow events
        """
        return [get_topic_signature_from_event(e) for e in get_vault_discovery_events(self.web3)]

    def _chamber_logs(self, chain_id: int, pools: set[HexAddress]) -> list[hypersync.LogSelection]:
        """Restrict manager discovery to the shared factory and registered pools."""
        return [
            hypersync.LogSelection(address=[CHAMBER_FACTORIES[chain_id].lower()], topics=[list(self.chamber_creation_topics)]),
            hypersync.LogSelection(address=sorted(pools), topics=[list(self.chamber_flow_topics)]),
        ]

    def build_query(self, start_block: int, end_block: int) -> hypersync.Query:
        """Create HyperSync query that extracts all potential lead events from the chain.

        See example here: https://github.com/enviodev/hypersync-client-python/blob/main/examples/all-erc20-transfers.py
        """

        log_selections = [hypersync.LogSelection(topics=[[sig]]) for sig in self.get_topic_signatures()]
        chain_id = self.web3.eth.chain_id
        if chain_id in CHAMBER_FACTORIES:
            # The catalogue tracks the earlier history of pools managed now.
            # A DAO can take over a pool long after its factory creation.
            try:
                self.infinite_trading_pools = fetch_managed_pools(self.web3, chain_id, self.web3.eth.block_number)
            except (BadFunctionCallOutput, ContractLogicError, ExtraValueError, ProbablyNodeHasNoBlock, SomeCrappyRPCProviderException, requests.RequestException):
                # An unavailable registry cannot establish a transfer. Keep the
                # pool cursors unchanged so the next successful scan repairs the gap.
                logger.error("Chamber registry unavailable on chain %d, deferring Infinite Trading discovery", chain_id, exc_info=True)
                self.infinite_trading_pools = None
        if self.infinite_trading_pools:
            log_selections.extend(self._chamber_logs(chain_id, self.infinite_trading_pools))
        if chain_id == BUOY_CHAIN_ID:
            block = self.web3.eth.block_number
            self.buoy_factories = fetch_buoy_factories(self.web3, block)
            self.buoy_vaults = set(fetch_buoy_vaults(self.web3, block))
            log_selections.append(hypersync.LogSelection(address=list(self.buoy_factories), topics=[list(BUOY_CREATED_TOPICS)]))
        mellow_factories = fetch_mellow_factories_for_chain(self.web3.eth.chain_id)
        if mellow_factories:
            log_selections.append(
                hypersync.LogSelection(
                    address=mellow_factories,
                    topics=[[fetch_mellow_created_event_topic()]],
                )
            )
        enzyme_factories = fetch_enzyme_shares_factories_for_chain(self.web3.eth.chain_id)
        if enzyme_factories:
            log_selections.append(
                hypersync.LogSelection(
                    address=enzyme_factories,
                    topics=[[fetch_enzyme_shares_deployed_event_topic()]],
                )
            )
        if self.web3.eth.chain_id == ENZYME_BASE_CHAIN_ID:
            log_selections.append(
                hypersync.LogSelection(
                    topics=[list(ENZYME_DEPOSIT_HANDLER_EVENT_TOPICS)],
                )
            )
        enzyme_blue_dispatchers = fetch_enzyme_blue_dispatchers_for_chain(self.web3.eth.chain_id)
        if enzyme_blue_dispatchers:
            log_selections.append(
                hypersync.LogSelection(
                    address=enzyme_blue_dispatchers,
                    topics=[[fetch_enzyme_blue_vault_deployed_event_topic()]],
                )
            )

        wildcat_deployment = fetch_wildcat_deployment(self.web3.eth.chain_id)
        if wildcat_deployment is not None:
            log_selections.append(
                hypersync.LogSelection(
                    address=[wildcat_deployment.arch_controller],
                    topics=[[fetch_wildcat_market_added_event_topic()]],
                )
            )

        # The query to run
        query = hypersync.Query(
            # The stored cursor is inclusive. Hypersync excludes to_block.
            from_block=start_block,
            to_block=end_block + 1,
            # The logs we want. We will also automatically get transactions and blocks relating to these logs (the query implicitly joins them).
            logs=log_selections,
            # Select the fields we are interested in, notice topics are selected as topic0,1,2,3
            field_selection=hypersync.FieldSelection(
                block=[
                    BlockField.NUMBER,
                    BlockField.TIMESTAMP,
                ],
                log=[
                    LogField.BLOCK_NUMBER,
                    LogField.LOG_INDEX,
                    LogField.ADDRESS,
                    LogField.TRANSACTION_HASH,
                    LogField.TOPIC0,
                    LogField.TOPIC1,
                    LogField.TOPIC2,
                    LogField.TOPIC3,
                    LogField.DATA,
                ],
            ),
        )
        return query

    def clip_end_block_to_available_height(self, start_block: int, end_block: int) -> int:
        """Clip scan end block to heights available from RPC and Hypersync.

        Hypersync may lag the chain head by a few blocks. Asking it to stream
        over that head gap can fail with an ``inner receiver`` pagination error.
        We also cap by RPC height so follow-up vault probing does not request a
        future block from the JSON-RPC provider.

        :param start_block:
            Inclusive scan start block.

        :param end_block:
            Requested inclusive scan end block.

        :return:
            End block that both Hypersync and RPC should be able to serve.
        """
        try:
            rpc_height = self.web3.eth.block_number
            hypersync_height = get_hypersync_block_height_with_retries(
                self.client,
                attempts=VAULT_LEAD_HEIGHT_CHECK_ATTEMPTS,
                retry_sleep=VAULT_LEAD_HEIGHT_CHECK_RETRY_SLEEP,
                reason="vault-lead-discovery",
            )
        except HypersyncFlaky as e:
            raise HypersyncCrappedOut(f"Hypersync failed during vault lead height check: {e}") from e

        clipped_end_block = min(end_block, rpc_height, hypersync_height)
        if clipped_end_block < end_block:
            logger.warning(
                "Clipping vault lead discovery end block from %s to %s (RPC height %s, Hypersync height %s)",
                f"{end_block:,}",
                f"{clipped_end_block:,}",
                f"{rpc_height:,}",
                f"{hypersync_height:,}",
            )

        return clipped_end_block

    def process_log(
        self,
        report: LeadScanReport,
        leads: dict[HexAddress, PotentialVaultMatch],
        topic_map: dict[str, object],
        chain: int,
        log: hypersync.Log,
        block_timestamp,
        seen: set[HexAddress],
    ) -> None:
        """Process one Hypersync log into the shared lead map.

        ERC-4626-like event leads plus Mellow and Enzyme factory leads are
        written to ``leads`` as ``PotentialVaultMatch`` objects. Factory leads
        retain their decoded metadata for the later detection construction
        step.

        :param report:
            Mutable scan report.

        :param leads:
            Mutable lead map keyed by lower-case vault address.

        :param topic_map:
            ERC-4626-style event topic classification map.

        :param chain:
            EVM chain id.

        :param log:
            Hypersync log.

        :param block_timestamp:
            Naive UTC timestamp for the log block.

        :param seen:
            Addresses already counted as matched candidates.

        :return:
            None.
        """

        if chain == BUOY_CHAIN_ID and log.address.lower() in getattr(self, "buoy_factories", ()) and log.topics[0] in BUOY_CREATED_TOPICS:
            topics = log.topics
            # Hypersync can include a null fourth slot for this three-topic event.
            if len(topics) == 4 and topics[3] is None:
                topics = topics[:3]
            if len(topics) != 3 or not all(topics):
                raise ValueError("Malformed Buoy creation topics")
            address_key = HexAddress("0x" + topics[1][-40:])
            if address_key not in self.buoy_vaults:
                raise ValueError(f"Buoy creation not registered: {address_key}")
            if address_key not in leads:
                leads[address_key] = PotentialVaultMatch(chain=chain, address=address_key, first_seen_at_block=log.block_number, first_seen_at=block_timestamp, buoy_factory=HexAddress(log.address.lower()))
                report.new_leads += 1
            else:
                leads[address_key].buoy_factory = HexAddress(log.address.lower())
            seen.add(address_key)
            return

        if is_mellow_factory_log(chain, log.address, log.topics[0]):
            try:
                candidate = create_mellow_factory_candidate(
                    self.web3,
                    chain,
                    log,
                    block_timestamp,
                )
            except (DecodingError, ValueError) as e:
                logger.warning(
                    "Could not decode Mellow factory Created log at %s:%s tx %s: %s",
                    log.block_number,
                    getattr(log, "log_index", None),
                    log.transaction_hash,
                    e,
                )
                return

            add_mellow_factory_candidate_lead(report, leads, candidate)
            return

        if is_enzyme_factory_log(chain, log.address, log.topics[0]):
            try:
                candidate = create_enzyme_factory_candidate(self.web3, chain, log, block_timestamp)
            except (DecodingError, ValueError) as e:
                logger.warning(
                    "Could not decode Enzyme ProxyDeployed log at %s:%s tx %s: %s",
                    log.block_number,
                    getattr(log, "log_index", None),
                    log.transaction_hash,
                    e,
                )
                return

            add_enzyme_factory_candidate_lead(report, leads, candidate)
            return

        if chain == ENZYME_BASE_CHAIN_ID and log.topics[0] in ENZYME_DEPOSIT_HANDLER_EVENT_TOPICS:
            address_key = HexAddress(log.address.lower())
            lead = leads.get(address_key)
            if lead is None or getattr(lead, "enzyme_factory_candidate", None) is None:
                return
            active_handlers = getattr(lead, "enzyme_active_deposit_handlers", None)
            if active_handlers is None:
                # An incremental scan cannot reconstruct events that predate an
                # old lead. The Enzyme migration supplies the missing baseline.
                return
            update = decode_enzyme_deposit_handler_event(log)
            updated_handlers = set(active_handlers)
            if update.action == "added":
                updated_handlers.add(update.handler_address)
            else:
                updated_handlers.discard(update.handler_address)
            lead.enzyme_active_deposit_handlers = tuple(sorted(updated_handlers))
            return

        if is_enzyme_blue_factory_log(chain, log.address, log.topics[0]):
            try:
                candidate = create_enzyme_blue_factory_candidate(self.web3, chain, log, block_timestamp)
            except (DecodingError, ValueError) as e:
                logger.warning(
                    "Could not decode Enzyme Blue VaultProxyDeployed log at %s:%s tx %s: %s",
                    log.block_number,
                    getattr(log, "log_index", None),
                    log.transaction_hash,
                    e,
                )
                return

            add_enzyme_blue_factory_candidate_lead(report, leads, candidate)
            return

        if is_wildcat_registry_log(chain, log.address, log.topics[0]):
            try:
                candidate = create_wildcat_market_candidate(chain, log, block_timestamp)
            except (DecodingError, ValueError) as e:
                logger.warning(
                    "Could not decode Wildcat MarketAdded log at %s:%s tx %s: %s",
                    log.block_number,
                    getattr(log, "log_index", None),
                    log.transaction_hash,
                    e,
                )
                return

            # Version 1 markets are registered by per-borrower controllers and are not supported
            if candidate is not None:
                add_wildcat_market_candidate_lead(report, leads, candidate)
            return

        address_key = HexAddress(log.address.lower())
        topic = log.topics[0]
        if self.infinite_trading_pools:
            factory = CHAMBER_FACTORIES[chain].lower()
            is_creation = address_key == factory and topic in self.chamber_creation_topics
            is_pool_flow = address_key in self.infinite_trading_pools and topic in self.chamber_flow_topics
            if is_creation or is_pool_flow:
                if is_creation:
                    try:
                        address_key = decode_created_pool(log.data)
                    except (DecodingError, ValueError):
                        logger.warning("Invalid Chamber pool creation in transaction %s", log.transaction_hash, exc_info=True)
                        return
                    if address_key not in self.infinite_trading_pools:
                        return
                lead = leads.get(address_key)
                if lead is None:
                    lead = PotentialVaultMatch(chain=chain, address=address_key, first_seen_at_block=log.block_number, first_seen_at=block_timestamp)
                    leads[address_key] = lead
                    report.new_leads += 1
                lead.infinite_trading_last_block = log.block_number
                if topic == self.chamber_flow_topics[0]:
                    lead.deposit_count += 1
                    report.deposits += 1
                elif topic == self.chamber_flow_topics[1]:
                    lead.withdrawal_count += 1
                    report.withdrawals += 1
                seen.add(address_key)
                return

        lead = leads.get(address_key)
        first_seen_timestamp = None

        if not lead:
            first_seen_timestamp = block_timestamp
            lead = PotentialVaultMatch(
                chain=chain,
                address=address_key,
                first_seen_at_block=log.block_number,
                first_seen_at=first_seen_timestamp,
            )
            leads[address_key] = lead
            report.new_leads += 1

        event_kind = topic_map.get(log.topics[0])
        if event_kind is not None and is_deposit_event(event_kind):
            lead.deposit_count += 1
            report.deposits += 1
        elif event_kind is not None and is_configuration_event(event_kind):
            lead.configuration_count = getattr(lead, "configuration_count", 0) + 1
        else:
            lead.withdrawal_count += 1
            report.withdrawals += 1

        if address_key not in seen and lead.is_candidate():
            seen.add(address_key)

    def fetch_log_timestamp(self, block_lookup: dict, log: hypersync.Log):
        """Resolve a Hypersync log timestamp from the batch block lookup."""

        block = block_lookup[log.block_number]
        return native_datetime_utc_fromtimestamp(int(block.timestamp, 16) if isinstance(block.timestamp, str) else block.timestamp)

    def scan_vaults(
        self,
        start_block: int,
        end_block: int,
        display_progress=True,
        hardcoded_lead_sources: HardcodedVaultLeadSources | None = None,
        greylist: frozenset[HexAddress] = frozenset(),
    ) -> LeadScanReport:
        """Scan vaults using a Hypersync-safe head block.

        Clip indexed event coverage before the shared discovery workflow. The
        caller's target policy must survive this wrapper: feature classification
        uses Multicall after events are fetched, independently of head clipping.

        :param start_block: Inclusive indexed-event boundary.
        :param end_block: Requested end, clipped to available Hypersync height.
        :param display_progress: Display event and feature-probe progress.
        :param hardcoded_lead_sources: Optional protocol-labelled deployments.
        :param greylist: Caller-selected isolated targets on this chain; empty by default.
        :return: Complete lead report at the clipped end block, or an unchanged report.
        """
        end_block = self.clip_end_block_to_available_height(start_block, end_block)

        if end_block <= start_block:
            logger.info(
                "No new Hypersync vault lead blocks to scan: start block %s, available end block %s",
                f"{start_block:,}",
                f"{end_block:,}",
            )
            return LeadScanReport(
                backend=self,
                leads=self.existing_leads.copy(),
                old_leads=len(self.existing_leads),
                start_block=start_block,
                end_block=end_block,
            )

        return super().scan_vaults(
            start_block,
            end_block,
            display_progress=display_progress,
            hardcoded_lead_sources=hardcoded_lead_sources,
            greylist=greylist,
        )

    def fetch_leads(self, start_block: int, end_block: int, display_progress=True, attempts=3, retry_sleep=30) -> LeadScanReport:
        """
        Synchronous wrapper around async lead scanning.

        :param display_progress:
            Show progress bar.

        :param attempts:
            Deal with HyperSync flakiness by retrying the scan this many times.

        :param retry_sleep:
            How long to sleep between retries.
        """

        assert attempts > 0, "attempts must be at least 1"

        # Don't leak async colored interface, as it is an implementation detail
        async def _hypersync_asyncio_wrapper() -> LeadScanReport:
            last_exception = None
            for attempt in range(attempts):
                try:
                    report = await self.scan_potential_vaults(start_block, end_block, display_progress)
                    return report
                except HypersyncCrappedOut as e:
                    last_exception = e
                    logger.error(f"HyperSync scan attempt {attempt + 1} of {attempts} failed: {e}")
                    if attempt + 1 >= attempts:
                        logger.error("All HyperSync scan attempts failed, giving up")
                        raise
                    else:
                        logger.info(f"Retrying HyperSync scan after {retry_sleep} seconds backoff")
                        await asyncio.sleep(retry_sleep)

            # Should never reach here, but raise if we somehow do
            raise last_exception or RuntimeError("HyperSync scan failed with no exception recorded")

        return asyncio.run(_hypersync_asyncio_wrapper())

    async def scan_potential_vaults(
        self,
        start_block: int,
        end_block: int,
        display_progress=True,
    ) -> LeadScanReport:
        """Identify smart contracts emitting 4626 like events.

        - Scan all event matches using HyperSync

        - See stream() example here: https://github.com/enviodev/hypersync-client-python/blob/main/examples/all-erc20-transfers.py
        """
        assert end_block > start_block

        chain = self.web3.eth.chain_id

        # Build topic map for classifying events (ERC-4626 and BrinkVault)
        topic_map = get_vault_event_topic_map(self.web3)

        logger.info("Building HyperSync query")
        query = self.build_query(start_block, end_block)

        report = LeadScanReport(backend=self, old_leads=len(self.existing_leads), leads=self.existing_leads.copy())
        if self.infinite_trading_pools is not None:
            # The migration snapshot and event cursor may differ. Recount
            # discontinuous histories, including pools newly acquired without
            # a single deposit or withdrawal in this scan's range.
            registered = self.infinite_trading_pools
            known = {address for address, lead in report.leads.items() if getattr(lead, "infinite_trading_last_block", None) is not None}
            report.former_infinite_trading_pools = known - registered
            for address in report.former_infinite_trading_pools:
                del report.leads[address]
                self.cached_features.pop(address, None)

            missing = set()
            for address in registered:
                lead = report.leads.get(address)
                if getattr(lead, "infinite_trading_last_block", None) == start_block - 1:
                    # Do not mutate the persisted counters if a stream fails and retries.
                    report.leads[address] = copy(lead)
                else:
                    missing.add(address)
                    report.leads.pop(address, None)
            if missing and start_block > 1:
                history = hypersync.Query(from_block=0, to_block=start_block, logs=self._chamber_logs(chain, missing), field_selection=query.field_selection)
                await self._fetch_lead_events(history, report, topic_map, chain, display_progress)

        await self._fetch_lead_events(query, report, topic_map, chain, display_progress)
        if self.infinite_trading_pools is not None:
            for address in self.infinite_trading_pools.intersection(report.leads):
                report.leads[address].infinite_trading_last_block = end_block
        return report

    async def _fetch_lead_events(
        self,
        query: hypersync.Query,
        report: LeadScanReport,
        topic_map: dict[str, object],
        chain: int,
        display_progress: bool,  # noqa: FBT001 - Matches scan_potential_vaults.
    ) -> None:
        """Stream a single half-open range into the caller's cumulative lead report.

        Reuse the same event decoding and retry boundary for both the
        address-filtered Chamber history and the ordinary incremental range.

        :param query: Hypersync selection with an exclusive upper bound.
        :param report: Leads and activity counts accumulated in this attempt.
        :param topic_map: ERC-4626 deposit and configuration event types.
        :param chain: EVM chain identifier.
        :param display_progress: Show a progress bar for the requested range.
        """
        start_block, end_block = query.from_block, query.to_block
        logger.info(
            "Hypersync stream open: chain %d, blocks %d-%d (%d blocks) [vault-lead-discovery]",
            chain,
            start_block,
            end_block,
            end_block - start_block,
        )
        # start the stream
        try:
            receiver = await open_hypersync_stream(self.client, query)
        except RuntimeError as e:
            _raise_recoverable_hypersync_error(e, "vault-lead-discovery")
            raise

        if display_progress:
            chain_name = get_chain_name(self.web3.eth.chain_id)
            progress_bar = tqdm(
                total=end_block - start_block,
                desc=f"HypersyncVaultDiscover: scanning vault leads on {chain_name}",
            )
        else:
            progress_bar = None

        last_block = start_block

        logger.info("Streaming HyperSync")

        last_synced = None

        seen = set()

        while True:
            try:
                res = await asyncio.wait_for(receiver.recv(), timeout=self.recv_timeout)
            except asyncio.TimeoutError as e:
                logger.error("HyperSync receiver timed out [vault-lead-discovery]")
                raise HypersyncCrappedOut(f"Cannot recover from HyperSync stream timeout after {self.recv_timeout} seconds [vault-lead-discovery]") from e
            except RuntimeError as e:
                _raise_recoverable_hypersync_error(e, "vault-lead-discovery")
                raise

            # exit if the stream finished
            if res is None:
                break

            current_block = res.next_block

            if res.data.logs:
                block_lookup = {b.number: b for b in res.data.blocks}
                log: hypersync.Log
                for log in res.data.logs:
                    self.process_log(
                        report,
                        report.leads,
                        topic_map,
                        chain,
                        log,
                        self.fetch_log_timestamp(block_lookup, log),
                        seen,
                    )

            last_synced = res.archive_height

            if progress_bar is not None:
                progress_bar.update(current_block - last_block)
                last_block = current_block

                # Add extra data to the progress bar
                progress_bar.set_postfix(
                    {
                        "Matches": f"{len(seen):,}",
                    }
                )

        logger.info(f"HyperSync sees {last_synced} as the last block")

        if progress_bar is not None:
            progress_bar.close()
