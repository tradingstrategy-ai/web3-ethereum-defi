"""Reconstruct Liquid USDC issuance prices from onchain settlements."""

import datetime
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from pathlib import Path

import hypersync
import pyarrow.parquet as pq
from eth_abi import decode
from eth_utils import event_abi_to_log_topic

from eth_defi.abi import get_abi_by_filename
from eth_defi.erc_4626.vault_protocol.shift_defi.constants import SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK, SHIFT_DEFI_VAULT_ADDRESS
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.event_reader.timestamp_cache import DEFAULT_TIMESTAMP_CACHE_FOLDER
from eth_defi.hypersync.hypersync_timestamp import fetch_exact_block_timestamps_using_hypersync_cached
from eth_defi.hypersync.session import ThrottledHypersyncClient
from eth_defi.hypersync.utils import configure_hypersync_from_env
from eth_defi.vault.base import VaultBase, VaultHistoricalRead, VaultHistoricalReader
from eth_defi.vault.flow_events import IndexedVaultFlowLog, decode_hypersync_int, event_data_to_bytes, fetch_vault_flow_logs_hypersync

logger = logging.getLogger(__name__)

_EVENT_ABI = next(item for item in get_abi_by_filename("shift_defi/Vault.json") if item.get("type") == "event" and item["name"] == "DepositBatchProcessingFinished")
_EVENT_TOPIC = "0x" + event_abi_to_log_topic(_EVENT_ABI).hex()
_EVENT_TYPES = [arg["type"] for arg in _EVENT_ABI["inputs"]]

#: Container reports normalise NAV to 18 decimals, independent of USDC decimals.
_NAV_DECIMALS = 18


@dataclass(frozen=True, slots=True)
class ShiftDeFiSettlement:
    """One deposit batch settlement with positive NAV and issued shares."""

    #: Canonical Ethereum source block.
    block_number: int
    #: Log position within the block.
    log_index: int
    #: USDC attributable to the new shares, scaled to 18 decimal places.
    delta_nav: int
    #: ERC-20 share amount minted for the batch, in raw units.
    minted_shares: int
    #: Post-allocation NAV reported by the containers, with 18 decimals.
    total_nav: int

    @property
    def total_assets(self) -> Decimal:
        """Return the post-allocation strategy NAV in USDC."""
        return Decimal(self.total_nav).scaleb(-_NAV_DECIMALS)

    def share_price(self, share_decimals: int) -> Decimal:
        """Return the realised NAV per newly issued share in USDC.

        This ratio reproduces the batch's issuance economics including
        rounding. It is an observation at settlement, rather than a live
        portfolio mark between batches.

        :param share_decimals: ERC-20 decimals of the vault shares.
        :return: USDC per whole share.
        """
        return Decimal(self.delta_nav).scaleb(-_NAV_DECIMALS) / Decimal(self.minted_shares).scaleb(-share_decimals)

    def as_historical_read(self, vault: VaultBase, timestamp: datetime.datetime) -> VaultHistoricalRead:
        """Construct a scanner observation at the settlement block.

        The event gives the shares issued by this batch. The row leaves
        aggregate share supply and fees unknown.

        :param vault: Liquid USDC adapter with the share token's decimals.
        :param timestamp: Naive UTC timestamp of the settlement block.
        :return: USDC-denominated scanner observation.
        """
        return VaultHistoricalRead(
            vault=vault,
            block_number=self.block_number,
            timestamp=timestamp,
            nav_timestamp=timestamp,
            share_price=self.share_price(vault.share_token.decimals),
            total_assets=self.total_assets,
            total_supply=None,
            performance_fee=None,
            management_fee=None,
            errors=None,
            vault_poll_frequency="contextual",
        )


def decode_shift_defi_settlement(log: hypersync.Log | IndexedVaultFlowLog) -> ShiftDeFiSettlement | None:
    """Decode a funded settlement from the verified Vault implementation ABI.

    Zero-share batches establish no issuance price and are omitted.

    :param log: Address- and topic-filtered Hypersync log.
    :return: Decoded settlement when it establishes a price.
    """
    data = event_data_to_bytes(log.data)
    if len(data) != 32 * len(_EVENT_TYPES):
        msg = "Invalid Shift DeFi settlement event length"
        raise ValueError(msg)
    _batch_id, minted, delta, nav = decode(_EVENT_TYPES, data)
    if minted == 0:
        return None
    if not 0 < delta <= nav:
        msg = "Invalid NAV or share mint in Shift DeFi settlement"
        raise ValueError(msg)
    return ShiftDeFiSettlement(decode_hypersync_int(log.block_number), decode_hypersync_int(log.log_index), delta, minted, nav)


def fetch_shift_defi_settlements(client: ThrottledHypersyncClient, start_block: int, end_block: int) -> tuple[ShiftDeFiSettlement, ...]:
    """Scan a bounded Ethereum range for Liquid USDC settlements.

    :param client: Configured Ethereum Hypersync connection.
    :param start_block: Inclusive start block.
    :param end_block: Exclusive end block.
    :return: Final priced settlement per block in ascending order.
    :raises RuntimeError: If Hypersync does not cover the full input range.
    """
    if start_block == end_block:
        return ()
    logs = fetch_vault_flow_logs_hypersync(
        hypersync_client=client,
        vault_address=SHIFT_DEFI_VAULT_ADDRESS,
        topic0_list=[_EVENT_TOPIC],
        start_block=start_block,
        end_block=end_block - 1,
        require_complete=True,
    )
    # Logs arrive in block and log order. Each funded batch supersedes any
    # earlier priced batch in the same block.
    by_block: dict[int, ShiftDeFiSettlement] = {}
    for log in logs:
        if settlement := decode_shift_defi_settlement(log):
            by_block[settlement.block_number] = settlement
    logger.info("Shift DeFi settlements scanned in [%d, %d), %d priced blocks", start_block, end_block, len(by_block))
    return tuple(by_block.values())


def read_shift_defi_history_start(path: Path) -> int:
    """Resume after the latest saved settlement.

    The vault has a separate cursor from Ethereum's Multicall readers.
    During an indexing outage, the next run can resume from saved onchain
    prices even if the other Ethereum vaults have moved ahead.

    :param path: Shared uncleaned price Parquet.
    :return: First block to look for new settlements.
    """
    if not path.is_file() or "vault_poll_frequency" not in pq.read_schema(path).names:
        return SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK
    table = pq.read_table(
        path,
        columns=["block_number"],
        filters=[("chain", "=", SHIFT_DEFI_CHAIN_ID), ("address", "=", SHIFT_DEFI_VAULT_ADDRESS), ("vault_poll_frequency", "=", "contextual")],
    )
    return max(table["block_number"].to_pylist(), default=SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK - 1) + 1


class ShiftDeFiHistoricalReader(VaultHistoricalReader):
    """Emit the settlement series through the shared historical scanner."""

    write_all_samples = True

    def __init__(self, vault: VaultBase, client: ThrottledHypersyncClient | None = None, cache_path: Path = DEFAULT_TIMESTAMP_CACHE_FOLDER, *, settlements: tuple[ShiftDeFiSettlement, ...] | None = None) -> None:
        """Use an injected Hypersync client or resolve the Ethereum default.

        :param vault: Liquid USDC adapter for the price rows.
        :param client: Caller-owned client, if already configured.
        :param cache_path: Directory for the dense Ethereum timestamp cache.
        :param settlements: Optional indexed observations collected for this scan.
        """
        super().__init__(vault)
        self.client = client
        self.cache_path = cache_path
        self.settlements = settlements

    @cached_property
    def hypersync_client(self) -> ThrottledHypersyncClient:
        client = self.client or configure_hypersync_from_env(SHIFT_DEFI_CHAIN_ID).hypersync_client
        if client is None:
            msg = "Shift DeFi historical prices require an Ethereum Hypersync client"
            raise ValueError(msg)
        return client

    @property
    def uses_contextual_history(self) -> bool:
        return True

    def construct_multicalls(self) -> tuple[EncodedCall, ...]:  # noqa: PLR6301
        return ()

    def process_result(self, block_number: int, timestamp: datetime.datetime, call_results: list[EncodedCallResult]) -> VaultHistoricalRead:  # noqa: ARG002, PLR6301
        msg = "Shift DeFi prices require onchain settlement events"
        raise RuntimeError(msg)

    def fetch_contextual_historical_reads(self, start_block: int, end_block: int, step: int) -> Iterator[VaultHistoricalRead]:  # noqa: ARG002
        """Yield sparse settlement prices dated with exact cached block timestamps.

        :param start_block: Inclusive Ethereum block.
        :param end_block: Exclusive Ethereum block.
        :param step: Compatibility argument. Batch events set the sampling cadence.
        :return: Rows for priced settlements within the requested range.
        """
        if self.settlements is None:
            settlements = fetch_shift_defi_settlements(self.hypersync_client, start_block, end_block)
        else:
            settlements = tuple(settlement for settlement in self.settlements if start_block <= settlement.block_number < end_block)
        if not settlements:
            return
        stamps = fetch_exact_block_timestamps_using_hypersync_cached(
            client=self.hypersync_client,
            chain_id=SHIFT_DEFI_CHAIN_ID,
            block_numbers=[settlement.block_number for settlement in settlements],
            cache_path=self.cache_path,
        )
        try:
            for settlement in settlements:
                yield settlement.as_historical_read(self.vault, stamps[settlement.block_number].to_pydatetime())
        finally:
            stamps.close()
