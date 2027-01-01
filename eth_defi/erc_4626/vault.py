"""Read ERC-4626 vaults and expose their investor capabilities to the scanner.

:class:`ERC4626Vault` resolves the denomination and share tokens and reads
assets, supply and share price. :class:`ERC4626HistoricalReader` builds
multicalls so the scanner can sample many vaults at the same block.
:class:`VaultReaderState` tracks which reads to schedule on later samples.

Implementing the read interface establishes that a vault can be priced.
Execution has an additional contract. Consumers inspect
:meth:`ERC4626Vault.get_deposit_manager_capability` and obtain the manager
from :meth:`ERC4626Vault.get_deposit_manager`. Protocol adapters override
these when admission, a non-standard share token or a settlement queue
changes the calls the investor needs.
"""

import datetime
import logging
import threading
from collections.abc import Iterable
from decimal import Decimal
from functools import cached_property
from typing import TYPE_CHECKING, Any, Literal, TypeAlias

import eth_abi
from eth_typing import HexAddress
from requests.exceptions import HTTPError, ReadTimeout
from web3 import Web3
from web3.contract import Contract
from web3.exceptions import BadFunctionCallOutput, BlockNumberOutOfRange, ContractLogicError, Web3Exception
from web3.types import BlockIdentifier

from eth_defi.abi import ZERO_ADDRESS_STR, fetch_eip1967_implementation, get_deployed_contract
from eth_defi.balances import fetch_erc20_balances_fallback, fetch_erc20_balances_multicall
from eth_defi.erc_4626.core import ERC4626Feature, get_deployed_erc_4626_contract
from eth_defi.erc_4626.tags import lookup_erc4626_strategy_tags
from eth_defi.erc_4626.vault_token import (
    get_cached_vault_denomination_token_address,
    get_cached_vault_share_token_address,
    set_cached_vault_denomination_token_address,
    set_cached_vault_share_token_address,
)
from eth_defi.event_reader.conversion import BadAddressError, convert_int256_bytes_to_int, convert_uint256_bytes_to_address
from eth_defi.event_reader.multicall_batcher import BatchCallState, EncodedCall, EncodedCallResult
from eth_defi.middleware import ProbablyNodeHasNoBlock
from eth_defi.provider.broken_provider import get_safe_cached_latest_block_number
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.token import TokenDetails, TokenDiskCache, fetch_erc20_details, is_native_vault_denomination, is_stablecoin_like
from eth_defi.types import Percent
from eth_defi.vault.base import DEPOSIT_CLOSED_CAP_REACHED, MIN_MEANINGFUL_TVL_EXIT_USD, MIN_MEANINGFUL_TVL_USD, REDEMPTION_CLOSED_INSUFFICIENT_LIQUIDITY, TradingUniverse, VaultBase, VaultFlowManager, VaultHistoricalRead, VaultHistoricalReader, VaultInfo, VaultPortfolio, VaultSpec, is_meaningful_usd_tvl
from eth_defi.vault.deposit_redeem import VaultDepositManagerCapability
from eth_defi.vault.flag import VaultFlag
from eth_defi.vault.price_source import PriceSource
from eth_defi.vault.strategy_tag import StrategyTag

logger = logging.getLogger(__name__)

#: ``(chain_id, vault address)`` pairs already warned about a missing
#: denomination token in this process. A vault whose ``asset()`` reverts
#: stays that way, so the long-running scanner warns once and logs repeats
#: at ``DEBUG``.
_denomination_unavailable_warned: set[tuple[int, str]] = set()
_denomination_unavailable_lock = threading.Lock()

if TYPE_CHECKING:
    from eth_defi.erc_4626.deposit_redeem import ERC4626DepositManager


#: The exchange rate we use for all unknown denomination tokens
UNKNOWN_EXCHANGE_RATE = Decimal(0.99)

#: Missing token metadata, distinct from a resolved but unsupported symbol.
DENOMINATION_UNAVAILABLE_EXCHANGE_RATE = Decimal(0)

#: Official Satoshi vault address shared by its reviewed chains.
SATOSHI_VAULT_ADDRESS = HexAddress("0x9d36f8f62347538440a212e9162f534f797542df")

#: Chains where the direct Satoshi deployment has an exact verified source match.
SATOSHI_VAULT_CHAIN_IDS = frozenset({1, 10, 137, 8453, 42161, 11155111})

#: Ethereum Vote-Locked Reserve Rights ERC-4626 proxy.
RESERVE_VLRSR_VAULT_ADDRESS = HexAddress("0xabbdd9ac016e43c7ca85e2258e669948f029bc0c")

#: Reviewed StakingVault versions observed behind the Ethereum vlRSR proxy.
_RESERVE_VLRSR_IMPLEMENTATIONS = frozenset(
    {
        HexAddress("0x0de3528e03041f0de929b4c2487e92b45faf09fb"),
        HexAddress("0xe5c008a545206df87f5323f12dbb96282f3aecc1"),
    }
)

#: Verified public Arbitrum MaatVaultV1 using the shared ERC-4626 reader.
ARBITRUM_MAAT_PUBLIC_VAULT = VaultSpec(42161, "0x6bccf39ddc5f71b559b5fada94330eec6945ee2b")

#: Verified direct Ethereum Peapods FraxlendPair for USDC.
ETHEREUM_PEAPODS_FRAXLEND_PAIR = VaultSpec(1, "0x06dfe4ee5f971521216ef3e075d4595cf8a8b57c")

#: Keccak-256 of the deployed Peapods implementation, including its immutables.
_PEAPODS_FRAXLEND_PAIR_CODE_HASH = bytes.fromhex("55d16abb8f41012dc01bcb8c628a7609f2a4bdfc574089d18982426bdbd08663")

#: Verified direct Arbitrum StaticATokenV3LM vault using the shared ERC-4626 reader.
ARBITRUM_STATIC_ATOKEN_VAULT = VaultSpec(42161, "0x030cdecbdca6a34e8de3f49d1798d5f70e3a3414")

#: The vault's immutable Aave Pool and its reviewed USDC reserve.
_ARBITRUM_AAVE_POOL = HexAddress("0x794a61358d6845594f94dc1db02a252b5b4814ad")
_ARBITRUM_AAVE_USDC = HexAddress("0xaf88d065e77c8cc2239327c5edb3a432268e5831")
_ARBITRUM_AAVE_USDC_ATOKEN = HexAddress("0x724dc807b04555b71ed48a6896b6f41593b8c637")

#: Pool and reserve-token implementations that use the reviewed liquidity-index rounding.
_ARBITRUM_AAVE_POOL_IMPLEMENTATIONS = frozenset(
    {
        HexAddress("0xf05fd3cc911b4c5e36e53c00354f645e22922c9a"),
        HexAddress("0xa6e7d235a5b2fc7811d10669bbe20fa14b658a1e"),
    }
)
_ARBITRUM_AAVE_USDC_ATOKEN_IMPLEMENTATION = HexAddress("0xadcb7e98a462aa2375d03145083ee68a2148f077")

#: Protocol reader classes whose guarded fork probes completed a deposit using
#: their implemented deposit manager.
#:
#: The exact-class rule is intentional: a specialised subclass must be
#: separately certified instead of inheriting public transaction support.
CERTIFIED_SYNCHRONOUS_DEPOSIT_MANAGER_CLASSES = frozenset(
    {
        "eth_defi.erc_4626.vault_protocol.alphaprimer.vault.AlphaPrimerVault",
        "eth_defi.erc_4626.vault_protocol.autopool.vault.AutoPoolVault",
        "eth_defi.erc_4626.vault_protocol.dolomite.vault.DolomiteVault",
        "eth_defi.erc_4626.vault_protocol.euler.vault.EulerVault",
        "eth_defi.erc_4626.vault_protocol.euler.vault.EulerEarnVault",
        "eth_defi.erc_4626.vault_protocol.fluid.vault.FluidVault",
        "eth_defi.erc_4626.vault_protocol.gearbox.vault.GearboxVault",
        "eth_defi.erc_4626.vault_protocol.goat.vault.GoatVault",
        "eth_defi.erc_4626.vault_protocol.ipor.vault.IPORVault",
        "eth_defi.erc_4626.vault_protocol.kiln.vault.KilnVault",
        "eth_defi.erc_4626.vault_protocol.morpho.vault_v1.MorphoV1Vault",
        "eth_defi.erc_4626.vault_protocol.morpho.vault_v2.MorphoV2Vault",
        # PlutusVault declares its capability explicitly (async redemption for
        # the ERC-7540-upgraded Hedge deployment, synchronous otherwise), so it
        # is intentionally not certified here.
        "eth_defi.erc_4626.vault_protocol.royco.vault.RoycoVault",
        "eth_defi.erc_4626.vault_protocol.silo.vault.SiloVault",
        "eth_defi.erc_4626.vault_protocol.summer.vault.SummerVault",
        "eth_defi.erc_4626.vault_protocol.superform.vault.SuperformVault",
        "eth_defi.erc_4626.vault_protocol.usdx_money.vault.USDXMoneyVault",
        "eth_defi.erc_4626.vault_protocol.yearn.compounder.YearnCompounderVault",
        "eth_defi.erc_4626.vault_protocol.yearn.vault.YearnV3Vault",
        "eth_defi.erc_4626.vault_protocol.yo.vault.YoVault",
    }
)

#: Known error messages that indicate that share() accessor function
#: is not accessible and contract is ERC-4626, not ERC-7540.
#: Because all EVM clones have different behavior on execution reverted,
#: this is a bit of a shitshow.
KNOWN_SHARE_TOKEN_ERROR_MESSAGES = frozenset(
    {
        "Execution reverted",
        "execution reverted",
        "out of gas",
        "Bad Request",
        "VM execution error",
        # HYperEVM spits out
        # fetch_share_token(): Not sure about exception {'code': -32603, 'message': 'Failed to call: InvalidTransaction(Revert(RevertError { output: None }))', 'data': None}
        "InvalidTransaction",
    }
)


class ERC4626VaultInfo(VaultInfo):
    """Capture information about ERC- vault deployment."""

    #: The ERC-20 token that nominates the vault assets
    address: HexAddress

    #: The address of the underlying token used for the vault for accounting, depositing, withdrawing.
    #:
    #: Some broken vaults do not expose this, and may be None.
    #: e.g. https://arbiscan.io/address/0x9d0fbc852deccb7dcdd6cb224fa7561efda74411#code
    #:
    #: E.g. USDC.
    #:
    asset: HexAddress | None


#: Persisted diagnostic label for the adaptive historical-reader cadence.
#: ``unverified_tvl`` records an hourly retry when no USD TVL is known yet.
VaultPollFrequency: TypeAlias = Literal["peaked", "faded", "large_tvl", "small_tvl", "tiny_tvl", "first_read", "not_started", "early", "unverified_tvl"]


class VaultReaderState(BatchCallState):
    """Persist adaptive historical reading state for one vault.

    The reader estimates TVL in USD using :attr:`exchange_rate`. Active vaults
    at or above $10,000 poll hourly; smaller vaults poll daily or weekly as
    described by :meth:`get_frequency`. Live row-freshness monitoring starts
    at $1,500 and ends below $1,000. Unknown denomination rates cannot
    certify USD eligibility.
    """

    #: All attributes we store when we serialise the read state between runs
    SERIALISABLE_ATTRIBUTES = (
        "last_tvl",
        "last_share_price",
        "max_tvl",
        "first_seen_at_block",
        "first_block",
        "first_read_at",
        "last_call_at",
        "last_block",
        "peaked_at",
        "peaked_tvl",
        "faded_at",
        "entry_count",
        "chain_id",
        "vault_address",
        "denomination_token_address",
        "share_token_address",
        "one_raw_share",
        "reading_restarted_count",
        "vault_poll_frequency",
        "token_symbol",
        "unsupported_token",
        "invoke_count_passed",
        "invoke_count_first_read",
        "invoke_count_missing_freq",
        "invoke_count_throttled",
        "write_filtered",
        "write_done",
        "rpc_error_count",
        "last_rpc_error",
        "call_status",
    )

    def __init__(
        self,
        vault: "ERC4626Vault",
        tvl_threshold_1d_read=Decimal(10_000),
        tiny_tvl_threshold_rare_read=MIN_MEANINGFUL_TVL_EXIT_USD,
        peaked_tvl_threshold=Decimal(200_000),
        min_tvl_threshold=MIN_MEANINGFUL_TVL_USD,
        down_hard=0.98,
        traction_period: datetime.timedelta = datetime.timedelta(days=2 * 30),
    ):
        """
        :param vault:
            The vault we are reading historical data for
        :param tvl_threshold_1d_read:
            If the TVL is below this threshold, we will not read it more than once per day,
            otherwise hourly.
        :param down_hard:
            Stop reading the vault if the TVL is down by this percentage from the peak.
        :parm peaked_tvl_threshold:
            The TVL value we first need to reach to trigger down hard condition.
        :param min_tvl_threshold:
            If the vault never reaches this TVL, we stop reading it after the traction period.
        :param traction_period:
            How long we wait for the vault to get traction before we stop reading it.
        """
        super().__init__()
        self.vault = vault

        self.tvl_threshold_1d_read = tvl_threshold_1d_read
        self.tiny_tvl_threshold_rare_read = tiny_tvl_threshold_rare_read
        self.peaked_tvl_threshold = peaked_tvl_threshold
        self.down_hard = down_hard

        #: Passed from the vault discovery reader,
        #: pass the block number as args when we know this vault popped in to the existing
        self.first_seen_at_block = vault.first_seen_at_block

        #: TVL from the last read
        self.last_tvl: Decimal | None = None
        self.last_price: Decimal = None

        #: Timestamp of the block of the first successful read of this vault.
        self.first_read_at: datetime.datetime = None
        self.first_block: int = None

        #: Start with zero TVL
        self.max_tvl: Decimal = Decimal(0)

        #: Start with zero share price
        self.last_share_price: Decimal = Decimal(0)

        #: When this vault received its last eth_call update
        self.last_call_at: datetime.datetime | None = None

        #: Run-local feedback request marker, deliberately excluded from saved progress.
        self._last_feedback_observation: tuple[datetime.datetime | None, Decimal | None] | None = None

        #: When this vault received its last eth_call update
        self.last_block: int | None = None

        #: Disable reading if the vault has peaked (TVL too much down) and is no longer active
        self.peaked_at: datetime.datetime = None

        #: What was TVL when we disabled reading due to peaking
        self.peaked_tvl: float = None

        #: Disable reading if the vault has never gotten any traction
        self.faded_at: datetime.datetime = None

        #: How much time after deployment we allow to get traction
        self.traction_period = traction_period

        #: Minimum TVL traction threshold to start reading the vault
        self.min_tvl_threshold = min_tvl_threshold

        #: Vaults we do no really care about
        self.tiny_tvl_threshold_rare_read = tiny_tvl_threshold_rare_read

        #: How many on_called() invocations have we had
        self.entry_count = 0

        #: How many should_invoke() invocations have we had
        self.invoke_count_passed = self.invoke_count_first_read = self.invoke_count_missing_freq = self.invoke_count_throttled = 0

        # Track Parquet writes
        self.write_filtered = self.write_done = 0

        #: Track RPCc errors
        self.rpc_error_count = 0

        #: Cache denomination token address when preparing readers
        self.denomination_token_address = None

        #: Cache share token address when preparing readers
        self.share_token_address = None

        #: One share in its raw units
        self.one_raw_share = None

        self.reading_restarted_count = 0

        #: Cache denomination token address when preparing readers
        self.one = None

        #: Copy for state debuggin
        self.chain_id = vault.spec.chain_id
        self.vault_address = vault.vault_address

        #: Cache for how often we are polling this vault,
        #: the mode name
        self.vault_poll_frequency = None

        #: Cache for debuggin
        self.token_symbol = None

        #: Cache for debuggin
        self.unsupported_token = None
        self.last_rpc_error: str | None = None

        #: Map of function names to their call status for warmup system
        #: Key is the function name from extra_data["function"]
        #: Value is tuple (check_block: int, reverts: bool)
        #: Example: {"maxDeposit": (12345678, True)} means maxDeposit reverts, detected at block 12345678
        self.call_status: dict[str, tuple[int, bool]] = {}

    def __repr__(self):
        return f"<{self.__class__.__name__} vault={self.vault} last_tvl={self.last_tvl} last_share_price={self.last_share_price} max_tvl={self.max_tvl} last_call_at={self.last_call_at} peaked_at={self.peaked_at} faded_at={self.faded_at} denomination_token={self.denomination_token_address}>"

    def save(self) -> dict:
        return {k: getattr(self, k) for k in self.SERIALISABLE_ATTRIBUTES}

    def load(self, data: dict):
        """Load the state from a dictionary."""
        for k, v in data.items():
            assert k in VaultReaderState.SERIALISABLE_ATTRIBUTES, f"Unknown key {k} in VaultReaderState.load()"
            setattr(self, k, v)

    def should_skip_call(self, function_name: str) -> bool:
        """Check if a specific function call should be skipped for this vault.

        Part of the warmup system to detect and skip broken contract calls.
        See README-reader-states.md for documentation.

        :param function_name:
            The function name as stored in extra_data["function"]

        :return:
            True if the call was marked as reverting
        """
        status = self.call_status.get(function_name)
        if status is None:
            return False
        _check_block, reverts = status
        return reverts

    def get_call_status(self, function_name: str) -> tuple[int, bool] | None:
        """Get the status of a function call.

        :param function_name:
            The function name to check

        :return:
            Tuple of (check_block, reverts) or None if not checked yet
        """
        return self.call_status.get(function_name)

    def set_call_status(self, function_name: str, check_block: int, reverts: bool) -> None:
        """Record the status of a function call.

        :param function_name:
            The function name to record

        :param check_block:
            The block number when we checked

        :param reverts:
            True if the call reverted
        """
        self.call_status[function_name] = (check_block, reverts)

    def get_broken_calls(self) -> dict[str, int]:
        """Get all calls marked as broken.

        :return:
            Dict of function_name -> check_block for broken calls
        """
        return {fn: block for fn, (block, reverts) in self.call_status.items() if reverts}

    @cached_property
    def exchange_rate(self) -> Decimal:
        """Estimate denomination units in USD using the scanner's token rules.

        Reader qualification and admission probes use this coarse estimate,
        not a live price oracle. Cache it for this reader instance so repeated
        historical rows do not repeat token preparation. Missing denomination
        metadata and an unrecognised symbol have separate sentinels: a
        temporary metadata outage must not erase prior verified qualification.

        :return: Estimated USD per token, or an explicit unavailable/unknown
            sentinel. BTC/ETH estimates are fixed heuristics, not market quotes.
        """
        # Contextual USD adapters have already applied their protocol oracle.
        # Requiring an ERC-20 here incorrectly labels valid observations as
        # metadata failures in admission, sparse retention and freshness audit.
        if getattr(self.vault, "synthetic_usd_denomination", False) is True:
            self.token_symbol = "USD"
            return Decimal(1)
        denomination = self.vault.denomination_token
        if denomination is None:
            key = (self.chain_id, self.vault_address.lower())
            with _denomination_unavailable_lock:
                first = key not in _denomination_unavailable_warned
                _denomination_unavailable_warned.add(key)
            logger.log(logging.WARNING if first else logging.DEBUG, "Denomination unavailable for vault %s on chain %d; USD TVL is unverified", self.vault_address, self.chain_id)
            return DENOMINATION_UNAVAILABLE_EXCHANGE_RATE
        # An ERC-20 may permanently omit symbol(), and the token cache records
        # that as an empty symbol. Preserve the existing unknown-token cadence
        # for these contracts rather than treating them as a temporary metadata
        # outage and sampling hourly forever. The unknown-rate sentinel cannot
        # qualify USD freshness, even when the scheduling estimate is large.
        token = denomination.symbol or ""
        self.token_symbol = token

        # Try to cover common case ~approx
        if "BTC" in token:
            return Decimal(100_000)
        elif "ETH" in token:
            return Decimal(3000)
        elif "AVA" in token:
            return Decimal(50)
        elif "POL" in token or "MATIC" in token:
            return Decimal(1)
        elif "BERA" in token:
            return Decimal(2)
        elif "BNB" in token:
            return Decimal(500)
        elif "ARB" in token:
            return Decimal(0.4)
        elif "S" == token or "WS" == token:
            return Decimal(0.2)
        elif "OP" == token or "WOP" == token:
            return Decimal(0.5)
        elif "MNT" in token:
            return Decimal(0.5)
        elif is_stablecoin_like(token):
            # Assume stablecoin / some non-supported token
            return Decimal(1)
        else:
            # Marker value
            return UNKNOWN_EXCHANGE_RATE

    @property
    def freshness_qualified(self) -> bool:
        """Determine live-row eligibility from persisted estimated USD TVL.

        The existing ``last_tvl`` and ``max_tvl`` values provide the $1,500
        entry and $1,000 exit limits without another stored reader-state flag.
        An unknown denomination conversion cannot certify USD TVL.

        :return:
            Whether this vault meets the live price-row TVL limits.
        """
        if self.exchange_rate == DENOMINATION_UNAVAILABLE_EXCHANGE_RATE:
            # Legacy reader fields provide prior conversion evidence without
            # adding keys that would break a rollback's serialisation loader.
            return bool(self.token_symbol and not self.unsupported_token) and is_meaningful_usd_tvl(self.last_tvl, self.max_tvl)
        return self.exchange_rate != UNKNOWN_EXCHANGE_RATE and is_meaningful_usd_tvl(self.last_tvl, self.max_tvl)

    def requires_result_feedback(self) -> bool:
        """Drain pending observations before choosing another low-frequency read.

        Request feedback once for each new first/low-frequency observation.
        Remember the request locally so an unchanged failed reader cannot force
        every block into a separate flush. Unknown TVL keeps its existing hourly
        buffering after the first attempt. This marker never advances saved state.

        :return: Whether the next sampled block needs this result first.
        """
        if self.last_call_at is not None:
            _, interval = self.get_frequency()
            if interval is None or interval <= datetime.timedelta(hours=1):
                return False
        observation = (self.last_call_at, self.last_tvl)
        if observation == self._last_feedback_observation:
            return False
        self._last_feedback_observation = observation
        return True

    def should_invoke(
        self,
        call: "EncodedCall",
        block_identifier: BlockIdentifier,
        timestamp: datetime.datetime,
    ) -> bool:
        if self.first_seen_at_block:
            if block_identifier < self.first_seen_at_block:
                # We do not read historical data before the first seen block
                self.vault_poll_frequency = "not_started"
                return False

        if self.last_call_at is None:
            # First read, we always read it
            self.vault_poll_frequency = "first_read"
            self.invoke_count_first_read += 1
            return True

        vault_poll_frequency, freq = self.get_frequency()
        self.vault_poll_frequency = vault_poll_frequency

        if freq is None:
            # Further reads disabled
            self.invoke_count_missing_freq += 1
            return False

        refresh_needed = (timestamp - self.last_call_at) >= freq
        if refresh_needed:
            self.invoke_count_passed += 1
            return True

        self.invoke_count_throttled += 1
        return False

    @property
    def _has_unpriced_native_mon(self) -> bool:
        """Identify native MON readers that need hourly sampling without USD TVL."""
        if self.chain_id != 143:
            return False
        # Restored states already identify the asset. A stand-alone reader
        # can use the adapter's resolved denomination instead.
        address = self.denomination_token_address
        if address is None:
            token = self.vault.denomination_token
            address = token.address if isinstance(token, TokenDetails) else None
        return address is not None and is_native_vault_denomination(self.chain_id, address)

    def get_frequency(self) -> tuple[VaultPollFrequency, datetime.timedelta | None]:
        """Return the adaptive poll cadence for the last estimated USD TVL.

        Peaked and faded vaults poll weekly regardless of TVL. Other vaults
        at or above $10,000 poll hourly; those from $1,000 to $10,000 poll
        daily. Tiny vaults poll daily for their first 14 days and weekly
        thereafter. Live row retention uses a separate seven-day interval.
        Readers with no verified TVL yet use the hourly cadence until a
        denomination read permits ordinary TVL-based scheduling. Native MON
        stays hourly because the scanner has no MON/USD conversion.

        :return:
            Poll-frequency label and minimum interval between calls.
        """

        if self._has_unpriced_native_mon:
            # Check this before the peaked and faded flags. A legacy state
            # from #1915 can contain a false USD peak and a weekly cadence.
            # Hourly MON samples keep the history moving while there is no
            # verified MON/USD conversion for the adaptive scheduler.
            return "unverified_tvl", datetime.timedelta(hours=1)
        if self.peaked_at:
            # Poll peaked vaults every seven days.
            return "peaked", datetime.timedelta(days=7)
        elif self.faded_at:
            # Poll faded vaults every seven days.
            return "faded", datetime.timedelta(days=7)

        # A new reader can record genuine source progress while denomination
        # metadata is unavailable, leaving last_tvl unknown. The stateful
        # Multicall scheduler calls this again after that observation and after
        # reload. Keep sampling potentially large vaults without inventing zero
        # TVL or certifying USD qualification from missing metadata.
        if self.last_tvl is None:
            return "unverified_tvl", datetime.timedelta(hours=1)

        if self.last_tvl < self.tiny_tvl_threshold_rare_read:
            if self.last_call_at - self.first_read_at < datetime.timedelta(days=14):
                # For start of each vault, sample daily for two weeks
                # despite tiny TVL to avoid early breakage
                return "early", datetime.timedelta(days=1)

            # Trash vaults
            return "tiny_tvl", datetime.timedelta(days=7)
        elif self.last_tvl < self.tvl_threshold_1d_read:
            # Small vaults daily
            return "small_tvl", datetime.timedelta(days=1)
        else:
            # Do large vaults hourly
            return "large_tvl", datetime.timedelta(hours=1)

    def on_called(
        self,
        result: "EncodedCallResult",
        total_assets: Decimal | None = None,
        share_price: Decimal | None = None,
    ) -> None:
        """Update adaptive polling and USD TVL qualification from a real read.

        The denomination-token total assets are converted using the existing
        :attr:`exchange_rate` estimate. An unknown-rate sentinel does not
        certify a vault as having meaningful USD TVL. Entry is $1,500 and
        exit is below $1,000; eligibility is derived from persisted latest
        and peak TVL across scan cycles.

        :param result:
            Result of convertToAssets() call
        :param total_assets:
            Vault assets in denomination-token units.
        :param share_price:
            Share price in denomination-token units.
        :return:
            ``None``.
        """
        assert result.timestamp, f"EncodedCallResult {result} has no timestamp, cannot update state"

        if share_price is None:
            assert result.revert_exception, f"EncodedCallResult {result} has no total assets, but no revert exception either"
            # Cannot read total assets from this vault for some reason as the call is failing.
            # We will mark these broken vaults with special -1 TVL value in the vault reader state.
            share_price = Decimal(-1)

        # Just in the case something breaks
        if total_assets is None:
            total_assets = Decimal(0)

        exchange_rate = self.exchange_rate
        if exchange_rate == DENOMINATION_UNAVAILABLE_EXCHANGE_RATE:
            # Real source progress can advance, but a metadata outage must
            # neither fabricate USD TVL nor erase previous valid qualification.
            self.last_call_at = result.timestamp
            self.last_block = result.block_identifier
            return
        if exchange_rate == UNKNOWN_EXCHANGE_RATE:
            self.unsupported_token = True
        else:
            self.unsupported_token = False

        # Both paths record the same observation and first-seen progress.
        # Only USD-based scheduling uses the denomination conversion below.
        timestamp = result.timestamp
        self.last_call_at = timestamp
        self.last_block = result.block_identifier
        if self.first_read_at is None:
            self.first_read_at = timestamp
        if self.first_block is None:
            self.first_block = result.block_identifier
        self.last_share_price = share_price

        if self._has_unpriced_native_mon:
            # The common code above records the MON price and source
            # checkpoint. The remaining fields describe USD scheduling.
            # Clear legacy USD state here so the next cycle cannot use
            # base-unit TVL for admission or restore a false peak.
            self.last_tvl = None
            self.max_tvl = Decimal(0)
            self.peaked_at = self.peaked_tvl = self.faded_at = None
            self.vault_poll_frequency = "unverified_tvl"
            self.entry_count += 1
            return

        total_assets = total_assets * exchange_rate

        self.last_tvl = total_assets
        existing_max_tvl = self.max_tvl or 0
        self.max_tvl = max(existing_max_tvl, total_assets) if total_assets != -1 else total_assets

        # The vault TVL has fell too much, disable
        if self.max_tvl > self.peaked_tvl_threshold:
            #  The vault TVL drops so low we should actively stopp tracking it
            threshold = self.max_tvl * Decimal(1 - self.down_hard)
            if self.last_tvl < threshold:
                if not self.peaked_at:
                    logger.debug(f"{self.last_call_at}: Vault {self.vault} peaked at {self.max_tvl}, now TVL is {self.last_tvl}, no longer reading it")
                    self.peaked_at = timestamp
                    self.peaked_tvl = self.last_tvl
            else:
                # Reset peaked condition,
                # see first_read comments in read historical
                if self.peaked_at:
                    logger.debug(f"{self.last_call_at}: Vault {self.vault} un-peaked. Max TVL is {self.max_tvl}, TVL now is {self.last_tvl}, threshold is {threshold}, starting to read again, peaked at was {self.peaked_at} at TVL {self.peaked_tvl}")
                    self.peaked_at = None
                    self.peaked_tvl = None
                    self.reading_restarted_count += 1

        # The vault never got any traction, disable
        if self.last_call_at - self.first_read_at > self.traction_period:
            if self.max_tvl < self.min_tvl_threshold:
                if not self.faded_at:
                    logger.debug(f"{self.last_call_at}:  Vault {self.vault} disabled at {self.max_tvl}, never reached min TVL {self.min_tvl_threshold}, no longer reading it, first read at {self.first_read_at}, last call at {self.last_call_at}, traction period was {self.traction_period}")
                    self.faded_at = timestamp

        # A vault can receive meaningful deposits after it was classified as
        # faded. Restore the normal polling cadence once it has demonstrated
        # the TVL traction that the faded state originally lacked.
        if self.faded_at and self.last_tvl >= self.min_tvl_threshold:
            logger.debug(
                "%s: Vault %s recovered from faded state at TVL %s, restarting normal polling",
                self.last_call_at,
                self.vault,
                self.last_tvl,
            )
            self.faded_at = None
            self.reading_restarted_count += 1

        # Cache for debugging
        # self.token_symbol = self.vault.denomination_token.symbol if self.vault.denomination_token else "-"

        # Diagnostics counter
        self.entry_count += 1

    def on_unpriced_call(self, result: "EncodedCallResult") -> None:
        """Update adaptive scan state for a successful supply-only read.

        Some tokenised funds expose their share supply but no reviewed scalar
        NAV or TVL. They still need persistent reader state so the stateful
        scanner can cache token metadata, advance its last-read block and
        throttle historical calls. Zero values are internal scheduling
        sentinels only; the exported historical row must continue to expose
        ``None`` for its share price and total assets.

        :param result:
            Successful supply call carrying a block number and timestamp.
        """

        assert result.success, f"Cannot update unpriced reader state from failed call: {result}"
        assert result.timestamp, f"EncodedCallResult {result} has no timestamp, cannot update state"

        timestamp = result.timestamp
        if self.first_read_at is None:
            self.first_read_at = timestamp
        if self.first_block is None:
            self.first_block = result.block_identifier

        # Scheduling sentinels only: unpriced rows still export NAV and TVL as None.
        self.last_tvl = Decimal(0)
        self.last_share_price = Decimal(0)
        self.last_call_at = timestamp
        self.last_block = result.block_identifier
        self.entry_count += 1

    def pformat(self) -> str:
        """Pretty print the current state."""
        lines = []
        for attr in self.SERIALISABLE_ATTRIBUTES:
            value = getattr(self, attr)
            lines.append(f"{attr}: {value}")
        return "\n".join(lines)


class ERC4626HistoricalReader(VaultHistoricalReader):
    """A reader that reads the historcal state of one specific vaults.

    - Generate a list of multicall instances that is needed to capture the vault state in a specific block height
    - All calls share the same state object which we use to track disabling reads for inactive vaults
    - Share price (returns), supply, NAV
    - For performance fees etc. there are no standards so you need to subclass this for
      each protocol
    - All calls for this reader share the same
    """

    def __init__(self, vault: "ERC4626Vault", stateful: bool):
        super().__init__(vault)
        if stateful:
            self.reader_state = VaultReaderState(vault)
        else:
            # Stateful reading cannot be used in unordered multiprocess reads
            self.reader_state = None

    def get_warmup_calls(self) -> Iterable[tuple[str, callable, Any]]:
        """Yield (function_name, callable, contract_call) tuples for warmup testing.

        Each callable should execute a single contract call. If it raises,
        the function is marked as broken.

        The optional contract_call is used for gas estimation to detect expensive
        calls before executing them. If provided, calls using excessive gas
        (>1M gas) will be marked as broken without execution.

        Override in subclasses to add protocol-specific calls.

        :return:
            Iterable of (function_name, test_callable, contract_call) tuples.
            contract_call may be None if gas estimation is not needed.
        """
        vault_contract = self.vault.vault_contract

        total_assets_call = vault_contract.functions.totalAssets()
        yield ("total_assets", lambda: total_assets_call.call(), total_assets_call)

        total_supply_call = vault_contract.functions.totalSupply()
        yield ("total_supply", lambda: total_supply_call.call(), total_supply_call)

        convert_call = vault_contract.functions.convertToAssets(self.one_raw_share)
        yield ("convertToAssets", lambda: convert_call.call(), convert_call)

        max_deposit_call = vault_contract.functions.maxDeposit(ZERO_ADDRESS_STR)
        yield ("maxDeposit", lambda: max_deposit_call.call(), max_deposit_call)

    def should_skip_call(self, function_name: str) -> bool:
        """Check if a specific function call should be skipped.

        Uses the reader state's call_status map if available.

        :param function_name:
            The function name to check

        :return:
            True if the call should be skipped
        """
        if self.reader_state is None:
            return False
        return self.reader_state.should_skip_call(function_name)

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        """Get the onchain calls that are needed to read the share price."""
        try:
            yield from self.construct_core_erc_4626_multicall()
        except Exception as e:
            raise RuntimeError(f"Could not construct multicalls for vault {self.vault}, share token is {self.vault.share_token}, share is {self.one_raw_share}") from e

    @cached_property
    def one_raw_share(self) -> int:
        # 99 marks a broken read on fetch_erc20_details()
        assert self.vault.share_token.decimals != 99, f"Vault {self.vault}, {self.vault.name} has busted share token {self.vault.share_token} with broken decimals. Clear token cache?"
        one_share = self.vault.share_token.convert_to_raw(Decimal(1))
        return one_share

    def construct_core_erc_4626_multicall(self) -> Iterable[EncodedCall]:
        """Polling endpoints defined in ERC-4626 spec.

        - Does not include fee calls which do not have standard
        """

        # TODO: use asset / supply as it is more reliable
        if self.vault.denomination_token is not None:
            # amount = self.vault.denomination_token.convert_to_raw(Decimal(1))
            # share_price_call = EncodedCall.from_contract_call(
            #     self.vault.vault_contract.functions.convertToShares(amount),
            #     extra_data = {
            #         "function": "share_price",
            #         "vault": self.vault.address,
            #         "amount": amount,
            #         "denomination_token": self.vault.denomination_token.symbol,
            #         "decimals": self.vault.denomination_token.decimals,
            #     },
            #     first_block_number=self.first_block,
            # )
            # yield share_price_call
            pass

        total_assets = EncodedCall.from_contract_call(
            self.vault.vault_contract.functions.totalAssets(),
            extra_data={
                "function": "total_assets",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield total_assets

        total_supply = EncodedCall.from_contract_call(
            self.vault.vault_contract.functions.totalSupply(),
            extra_data={
                "function": "total_supply",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield total_supply

        # A vault can have a non-standard formulas to calculate share price,
        # and these may include dynamic variables.
        # See
        # https://medium.com/gains-network/introducing-gtoken-vaults-ea98f10a49d5

        convert_to_assets = EncodedCall.from_contract_call(
            self.vault.vault_contract.functions.convertToAssets(self.one_raw_share),
            extra_data={
                "function": "convertToAssets",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield convert_to_assets

        # Only add maxDeposit if not flagged to skip
        # Some vaults have extremely expensive maxDeposit implementations
        if not self.should_skip_call("maxDeposit"):
            max_deposit = EncodedCall.from_contract_call(
                self.vault.vault_contract.functions.maxDeposit(ZERO_ADDRESS_STR),
                extra_data={
                    "function": "maxDeposit",
                    "vault": self.vault.address,
                },
                first_block_number=self.first_block,
            )
            yield max_deposit

    def process_core_erc_4626_result(
        self,
        call_by_name: dict[str, EncodedCallResult],
    ) -> tuple:
        """Decode common ERC-4626 calls."""

        errors = []

        share_token = self.vault.share_token
        total_supply_result = call_by_name.get("total_supply")
        if total_supply_result is None:
            logger.warning("total_supply call missing for %s, we got %s", self.vault, list(call_by_name.keys()))
            errors.append("total_supply call missing")
            total_supply = None
        elif total_supply_result.success and share_token is not None:
            raw_total_supply = convert_int256_bytes_to_int(total_supply_result.result)
            total_supply = self.vault.share_token.convert_to_decimals(raw_total_supply)
        else:
            errors.append("total_supply call failed")
            total_supply = None

        total_assets_call_result = call_by_name.get("total_assets")
        if total_assets_call_result is None:
            logger.warning("total_assets call missing for %s, we got %s", self.vault, list(call_by_name.keys()))
            errors.append("total_assets call missing")
            total_assets = None
        elif self.vault.denomination_token is not None and total_assets_call_result.success:
            # Guard against non-standard multi-word return types (e.g. Royco AssetClaims tuple).
            # Standard ERC-4626 totalAssets() returns a single uint256 (32 bytes).
            # If the return payload is longer, the generic reader cannot decode it correctly
            # and would produce astronomically wrong values.
            result_bytes = total_assets_call_result.result
            if isinstance(result_bytes, bytes) and len(result_bytes) > 32:
                errors.append(f"total_assets returned {len(result_bytes)} bytes, expected 32 (non-standard ABI)")
                total_assets = None
            else:
                raw_total_assets = convert_int256_bytes_to_int(result_bytes)
                total_assets = self.vault.denomination_token.convert_to_decimals(raw_total_assets)

        else:
            errors.append("total_assets call failed")
            total_assets = None

        if total_assets == 0:
            errors.append(f"total_assets zero: {total_assets_call_result}")

        if total_supply == 0:
            errors.append(f"total_supply zero: {total_supply_result}")

        convert_to_assets_call_result = call_by_name.get("convertToAssets")
        if self.vault.denomination_token is not None and convert_to_assets_call_result is not None and convert_to_assets_call_result.success:
            # Guard against non-standard multi-word return types (e.g. Royco AssetClaims tuple).
            # Standard ERC-4626 convertToAssets(uint256) returns a single uint256 (32 bytes).
            result_bytes = convert_to_assets_call_result.result
            if isinstance(result_bytes, bytes) and len(result_bytes) > 32:
                errors.append(f"convertToAssets returned {len(result_bytes)} bytes, expected 32 (non-standard ABI)")
                share_price = None
            else:
                raw_total_assets = convert_int256_bytes_to_int(result_bytes)
                share_price = self.vault.denomination_token.convert_to_decimals(raw_total_assets)

                # Handle dealing with the adaptive frequency.
                # Only call on_called() when share_price was successfully decoded;
                # on_called() asserts if share_price is None without a revert_exception.
                state = total_assets_call_result.state
                if state:
                    state.on_called(
                        convert_to_assets_call_result,
                        total_assets=total_assets,
                        share_price=share_price,
                    )
        else:
            share_price = None

        max_deposit_result = call_by_name.get("maxDeposit")
        if max_deposit_result and max_deposit_result.success and self.vault.denomination_token is not None:
            raw_max_deposit = convert_int256_bytes_to_int(max_deposit_result.result)
            max_deposit = self.vault.denomination_token.convert_to_decimals(raw_max_deposit)
        else:
            max_deposit = None

        return share_price, total_supply, total_assets, (errors or None), max_deposit

    def dictify_multicall_results(
        self,
        block_number: int,
        call_results: list[EncodedCallResult],
        allow_failure=True,
    ) -> dict[str, EncodedCallResult]:
        """Convert batch of multicalls made for this vault to more digestible dict.

        - Assert that all multicalls succeed

        :return:
            Dictionary where each multicall is keyed by its ``EncodedCall.extra_data["function"]``
        """
        call_by_name = {r.call.extra_data["function"]: r for r in call_results}

        # Check that all multicalls succeed for this vault
        if not allow_failure:
            for result in call_by_name.values():
                assert result.success, f"Multicall failed at block {block_number:,}: {result.call} for vault {self.vault}\nDebug info for Tenderly: {result.call.get_debug_info()}"

        return call_by_name

    def process_result(
        self,
        block_number: int,
        timestamp: datetime.datetime,
        call_results: list[EncodedCallResult],
    ) -> VaultHistoricalRead:
        call_by_name = self.dictify_multicall_results(block_number, call_results)

        # Sanity check that all calls are from the same block
        if not all(c.block_identifier == block_number for c in call_by_name.values()):
            msg = "Mismatch of block numbers in multicall results:\n"
            for c in call_by_name.values():
                msg += f"{c.call.func_name} has block number {c.block_identifier:,}, expected {block_number:,}\n"
            raise AssertionError(msg)

        # Decode common variables
        share_price, total_supply, total_assets, errors, max_deposit = self.process_core_erc_4626_result(call_by_name)

        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=share_price,
            total_assets=total_assets,
            total_supply=total_supply,
            performance_fee=None,
            management_fee=None,
            errors=errors or None,
            max_deposit=max_deposit,
        )


class ERC4626Vault(VaultBase):
    """ERC-4626 vault adapter

    Handle vault operations:

    - Metadata
    - Deposit and redeem from the vault
    - Vault historical price reader
    - Also partial support for ERC-7575 extensions

    More info:

    - `Find the interface here <https://github.com/OpenZeppelin/openzeppelin-contracts/blob/master/contracts/token/ERC20/extensions/ERC4626.sol>`__
    - `EIP-7575 <https://eips.ethereum.org/EIPS/eip-7575>`__
    """

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the maintained classifications for this reviewed deployment.

        Only source-backed address entries are classified; an unreviewed
        deployment retains the explicit missing-information result.

        :return:
            A fresh set of strategy tags, or ``None`` when information is missing.
        """
        return lookup_erc4626_strategy_tags(self.chain_id, self.vault_address)

    def __init__(
        self,
        web3: Web3,
        spec: VaultSpec,
        token_cache: dict | None = None,
        features: set[ERC4626Feature] | None = None,
        default_block_identifier: BlockIdentifier | None = None,
        require_denomination_token: bool = False,
    ):
        """
        :param web3:
            Connection we bind this instance to

        :param spec:
            Chain, address tuple

        :param token_cache:
            Cache used with :py:meth:`fetch_erc20_details` to avoid multiple calls to the same token.

            Reduces the number of RPC calls when scanning multiple vaults.

        :param features:
            Detected feature flags. An empty set represents generic ERC-4626.
            Use None when features have yet to be determined.

        :param default_block_identifier:
            Override block identifier for on-chain metadata reads.

            When ``None``, use :py:func:`get_safe_cached_latest_block_number` (the default, safe for broken RPCs).
            Set to ``"latest"`` for freshly deployed vaults whose contracts do not exist at the safe-cached block.

        :param require_denomination_token:
            If ``True``, accessing :py:attr:`denomination_token` will raise
            :py:exc:`RuntimeError` when the on-chain lookup returns ``None``.
        """

        super().__init__(token_cache=token_cache, require_denomination_token=require_denomination_token)
        self.web3 = web3
        self.spec = spec
        self.features = features
        self.default_block_identifier = default_block_identifier

    def __repr__(self):
        return f"<{self.__class__.__name__}: {self.spec}>"

    def get_share_price_source(self) -> PriceSource:  # noqa: PLR6301
        """Return the standard ERC-4626 share-price source.

        ERC-4626 prices are calculated from vault accounting values read at a
        specific block, including protocol-specific overrides that expose the
        same state through another contract view.

        :return:
            Smart-contract state source.
        """

        return PriceSource.smart_contract_state

    def _get_block_identifier(self) -> BlockIdentifier:
        """Resolve which block identifier to use for metadata reads.

        - If :py:attr:`default_block_identifier` was set at construction time, use that
        - Otherwise fall back to :py:func:`get_safe_cached_latest_block_number`
          to work around broken L2 RPC providers
        """
        if self.default_block_identifier is not None:
            return self.default_block_identifier
        return get_safe_cached_latest_block_number(
            self.web3,
            chain_id=self.chain_id,
        )

    def is_valid(self) -> bool:
        """Check if this vault is valid.

        - Call a known smart contract function to verify the function exists
        """
        denomination_token = self.fetch_denomination_token_address()
        return denomination_token is not None

    @property
    def chain_id(self) -> int:
        return self.spec.chain_id

    @property
    def address(self) -> HexAddress:
        """Get the vault smart contract address."""
        return self.vault_address

    @cached_property
    def vault_address(self) -> HexAddress:
        return Web3.to_checksum_address(self.spec.vault_address)

    @property
    def vault_address_checksumless(self) -> HexAddress:
        return self.spec.vault_address

    @property
    def name(self) -> str:
        return self.share_token.name

    @property
    def symbol(self) -> str:
        return self.share_token.symbol

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
        )

    @property
    def underlying_token(self) -> TokenDetails:
        """Alias for :py:meth:`denomination_token`"""
        return self.denomination_token

    @cached_property
    def erc_7540(self) -> bool:
        """Is this ERC-7540 vault with asynchronous deposits.

        - For example ``previewDeposit()`` function and other functions will revert
        """

        block_identifier = self._get_block_identifier()

        try:
            # isOperator() function is only part of 7545 ABI and will revert is missing
            double_address = eth_abi.encode(["address", "address"], [ZERO_ADDRESS_STR, ZERO_ADDRESS_STR])
            erc_7540_call = EncodedCall.from_keccak_signature(
                address=self.address,
                signature=Web3.keccak(text="isOperator(address,address)")[0:4],
                function="isOperator",
                data=double_address,
                extra_data=None,
            )
            erc_7540_call.call(self.web3, block_identifier=block_identifier)
            return True
        except (ContractLogicError, ValueError, BadFunctionCallOutput, ProbablyNodeHasNoBlock):
            return False

    def fetch_denomination_token_address(self) -> HexAddress | None:
        """Get the ``asset()`` denomination token address of this vault.

        Results are disk-cached per ``(chain_id, vault_address)`` via
        :py:mod:`eth_defi.erc_4626.vault_token` when the vault was constructed
        with a :py:class:`eth_defi.token.TokenDiskCache` and no pinned
        ``default_block_identifier``. Current mappings expire after seven days
        because proxy upgrades may change relationships. These entries are not
        evidence of a token relationship at an arbitrary historical block.

        Only a **definitive non-null answer** is persisted. The ``None`` path
        taken on revert / broken contract is never cached, matching the
        behaviour of :py:meth:`eth_defi.vault.base.VaultBase.denomination_token`
        which explicitly avoids memoising ``None`` so transient failures can
        be retried.

        To disable the cache, pass ``token_cache=None`` (or any non-
        :py:class:`TokenDiskCache` dict) when constructing the vault, or
        construct with a pinned ``default_block_identifier``.

        :return:
            Denomination token address, or ``None`` if the vault contract is
            broken and did not return a valid address.
        """
        snapshot = getattr(self, "_rpc_metadata_snapshot", {})
        if snapshot.get("block") == self.default_block_identifier and "asset" in snapshot:
            address = convert_uint256_bytes_to_address(snapshot["asset"])
            return address if address != ZERO_ADDRESS_STR else None
        cacheable = isinstance(self.token_cache, TokenDiskCache) and self.default_block_identifier is None

        if cacheable:
            cached_address = get_cached_vault_denomination_token_address(
                self.token_cache,
                self.chain_id,
                self.vault_address,
            )
            if cached_address is not None:
                return cached_address

        # Try to check if we are ERC-7575 first
        # https://eips.ethereum.org/EIPS/eip-7575

        block_identifier = self._get_block_identifier()

        call = EncodedCall.from_contract_call(
            self.vault_contract.functions.asset(),
        )
        try:
            result = call.call(
                self.web3,
                block_identifier=block_identifier,
                silent_error=True,
                ignore_error=True,
                attempts=2,
                retry_sleep=1.0,
                retry_exceptions={ReadTimeout},
            )
            denomination_token_address = convert_uint256_bytes_to_address(result)
        except (ValueError, BadFunctionCallOutput, BadAddressError, ProbablyNodeHasNoBlock):
            return None

        if cacheable and denomination_token_address is not None:
            set_cached_vault_denomination_token_address(
                self.token_cache,
                self.chain_id,
                self.vault_address,
                denomination_token_address,
            )

        return denomination_token_address

    def fetch_denomination_token(self) -> TokenDetails | None:
        block_identifier = self._get_block_identifier()
        token_address = self.fetch_denomination_token_address()
        # eth_defi.token.TokenDetailError: Token 0x4C36388bE6F416A29C8d8Eee81C771cE6bE14B18 missing symbol
        if token_address:
            result = fetch_erc20_details(
                self.web3,
                token_address,
                chain_id=self.spec.chain_id,
                raise_on_error=False,
                cause_diagnostics_message=f"Vault {self.__class__.__name__} {self.address} denominating token lookup",
                native_vault_asset=True,
                cache=self.token_cache,
            )
            if result is None:
                logger.warning(
                    "Vault %s denomination token at %s could not be fetched (block_identifier=%s)",
                    self.address,
                    token_address,
                    block_identifier,
                )
            return result
        else:
            logger.debug(
                "Vault %s asset() returned no address (block_identifier=%s)",
                self.address,
                block_identifier,
            )
            return None

    def fetch_share_token_address(self, block_identifier: BlockIdentifier = "latest") -> HexAddress:
        """Get share token of this vault.

        - Vault itself (ERC-4626)
        - ``share()`` accessor (ERC-7575)

        Results are disk-cached per ``(chain_id, vault_address)`` via
        :py:mod:`eth_defi.erc_4626.vault_token` when the vault was constructed
        with a :py:class:`eth_defi.token.TokenDiskCache`. Under normal
        circumstances live reads reuse the current relationship until its
        seven-day deadline. Explicit historical reads bypass this disk cache
        because ERC-7575 relationships may change through proxy upgrades.

        Only a **definitive answer from the chain** is ever persisted:
        a successful call, or a revert matching
        :py:data:`KNOWN_SHARE_TOKEN_ERROR_MESSAGES` (which positively classifies
        the contract as non-ERC-7575). Transient RPC failures
        (:py:class:`ProbablyNodeHasNoBlock`, HTTP 502) fall back to
        ``self.vault_address`` but are **not** written to the cache, so a flaky
        node cannot poison a real ERC-7575 vault's entry.

        To disable the cache, pass ``token_cache=None`` (or any non-
        :py:class:`TokenDiskCache` dict) when constructing the vault, or
        construct with a pinned ``default_block_identifier`` to force the
        uncached historical-read path on every call.

        :param block_identifier:
            Block to query. Cache is only consulted/written when the caller
            passes the default ``"latest"`` **and** the vault instance has no
            pinned ``default_block_identifier``.
        """
        initial_block_identifier = block_identifier
        snapshot = getattr(self, "_rpc_metadata_snapshot", {})
        # The adapter can also serve an explicit block different from its
        # metadata default. Reuse batched inputs only for the caller's actual
        # source block; an earlier share() revert is not proof of the mapping
        # after a proxy upgrade, nor is a later mapping valid for old history.
        snapshot_block = self.default_block_identifier if block_identifier == "latest" else block_identifier
        if snapshot.get("block") == snapshot_block:
            if "share" in snapshot:
                return convert_uint256_bytes_to_address(snapshot["share"])
            if snapshot.get("share_reverted"):
                return self.vault_address

        # Cache is only meaningful for live-latest reads on a non-historical-pinned
        # vault instance. _get_block_identifier() resolves "latest" to
        # self.default_block_identifier when set, so both conditions must hold.
        cacheable = isinstance(self.token_cache, TokenDiskCache) and initial_block_identifier == "latest" and self.default_block_identifier is None

        if cacheable:
            cached_address = get_cached_vault_share_token_address(
                self.token_cache,
                self.chain_id,
                self.vault_address,
            )
            if cached_address is not None:
                return cached_address

        if block_identifier == "latest":
            block_identifier = self._get_block_identifier()

        # True only when the chain gave a definitive answer (successful call or
        # positively-classified revert). False for transient node/provider failures.
        is_conclusive_classification = False

        try:
            # ERC-7575
            erc_7575_call = EncodedCall.from_keccak_signature(
                address=self.vault_address,
                signature=Web3.keccak(text="share()")[0:4],
                function="share",
                data=b"",
                extra_data=None,
            )

            # Solidity reverts classify a non-ERC-7575 vault, while the
            # explicit timeout allow-list remains eligible for RPC failover.
            # Function selector: 0xa8d5fd65
            result = erc_7575_call.call(
                self.web3,
                block_identifier=block_identifier,
                ignore_error=True,
                silent_error=True,
                attempts=2,  # Do not do extensive attempts here
                retry_sleep=1.0,
                retry_exceptions={ReadTimeout},
            )
            if len(result) == 32:
                share_token_address = convert_uint256_bytes_to_address(result)
            else:
                # Could not read ERC4626Vault 0x0271353E642708517A07985eA6276944A708dDd1 (set()):
                share_token_address = self.vault_address
            is_conclusive_classification = True

        except ContractLogicError:
            # A vault can revert on the optional share() selector. Use the
            # ERC-4626 vault address for this read and allow a later probe to retry.
            share_token_address = self.vault_address

        except ProbablyNodeHasNoBlock as e:
            # Transient node issue — fall back but do NOT cache.
            logger.warning(f"fetch_share_token(): Node lacks block data for vault {self.vault_address}: {e}")
            share_token_address = self.vault_address

        except HTTPError as e:
            # eRPC brokeness trap.
            # requests.exceptions.HTTPError: 502 Server Error: Bad Gateway for url: https://edge.goldsky.com/standard/base?secret=x
            if e.response is not None and e.response.status_code == 502:
                logger.warning(f"fetch_share_token(): Ignoring HTTPError from RPC for vault {self.vault_address}: {e}")
                share_token_address = self.vault_address
            else:
                raise

        except (ValueError, BadFunctionCallOutput, ExtraValueError) as e:
            # Try to figure out broken ERC-4626 contract and have all conditions
            # to gracefully handle failed erc_7575_call()
            # Mantle
            # Could not read ERC4626Vault 0x32F6D2c91FF3C3d2f1fC2cCAb4Afcf2b6ecF24Ef (set()): {'message': 'out of gas', 'code': -32000}
            # Hyperliquid:
            # ValueError: Call failed: 400 Client Error: Bad Request for url: https://lb.drpc.org/ogrpc?network=hyperliquid&dkey=AiWA4TvYpkijvapnvFlyx_WBfO5CICoR76hArr3WfgV4
            # Hyperliquid:
            #  {'code': -32603, 'message': 'Failed to call: InvalidTransaction(Revert(RevertError { output: None }))'}
            parsed_error = str(e)
            if not any(msg in parsed_error for msg in KNOWN_SHARE_TOKEN_ERROR_MESSAGES):
                logger.error("fetch_share_token(): Not sure about exception %s", e)
                raise
            # Positively classified: contract is not ERC-7575. Cacheable.
            share_token_address = self.vault_address
            is_conclusive_classification = True

        except Exception as e:
            raise RuntimeError(f"Failed to poke vault: {self.vault_address}") from e

        if cacheable and is_conclusive_classification and share_token_address is not None:
            set_cached_vault_share_token_address(
                self.token_cache,
                self.chain_id,
                self.vault_address,
                share_token_address,
            )

        return share_token_address

    def fetch_share_token(self) -> TokenDetails:
        # eth_defi.token.TokenDetailError: Token 0xDb7869Ffb1E46DD86746eA7403fa2Bb5Caf7FA46 missing symbol
        share_token_address = self.fetch_share_token_address()
        return fetch_erc20_details(
            self.web3,
            share_token_address,
            raise_on_error=False,
            chain_id=self.spec.chain_id,
            cache=self.token_cache,
            cause_diagnostics_message=f"Share token for vault {self.address}",
        )

    def fetch_vault_info(self) -> ERC4626VaultInfo:
        """Get all information we can extract from the vault smart contracts."""
        vault = self.vault_contract

        # roles_tuple = vault.functions.getRolesStorage().call()
        # whitelistManager, feeReceiver, safe, feeRegistry, valuationManager = roles_tuple

        return {
            "address": vault.address,
            # "asset": asset,
        }

    def fetch_total_assets(self, block_identifier: BlockIdentifier) -> Decimal | None:
        """What is the total NAV of the vault.

        Example:

        .. code-block:: python

            assert vault.denomination_token.symbol == "USDC"
            assert vault.share_token.symbol == "ipUSDCfusion"
            assert vault.fetch_total_assets(block_identifier=test_block_number) == Decimal("1437072.77357")
            assert vault.fetch_total_supply(block_identifier=test_block_number) == Decimal("1390401.22652875")

        :param block_identifier:
            Block number to read.

            Use `web3.eth.block_number` for the last block.

        :return:
            The vault value in underlyinh token
        """
        snapshot = getattr(self, "_rpc_metadata_snapshot", {})
        raw_amount = int.from_bytes(snapshot["totalAssets"], "big") if snapshot.get("block") == block_identifier and "totalAssets" in snapshot else self.vault_contract.functions.totalAssets().call(block_identifier=block_identifier)
        # (source_block_identifier, raw_total_assets): preserve the exact integer
        # and its observation block for fetch_idle_lending_snapshot(), avoiding
        # decimal round-tripping or reusing assets from a different source block.
        self._last_total_assets_raw = (block_identifier, raw_amount)
        if self.underlying_token is not None:
            return self.underlying_token.convert_to_decimals(raw_amount)
        return None

    def fetch_total_supply(self, block_identifier: BlockIdentifier) -> Decimal:
        """What is the current outstanding shares.

        Example:

        .. code-block: python

            assert vault.denomination_token.symbol == "USDC"
            assert vault.share_token.symbol == "ipUSDCfusion"
            assert vault.fetch_total_assets(block_identifier=test_block_number) == Decimal('1437072.77357')
            assert vault.fetch_total_supply(block_identifier=test_block_number) == Decimal('1390401.22652875')

        :param block_identifier:
            Block number to read.

            Use `web3.eth.block_number` for the last block.

        :return:
            The vault value in underlyinh token
        """
        assert isinstance(block_identifier, (int, str)), f"Block identifier should be int or str, got {type(block_identifier)}"
        try:
            snapshot = getattr(self, "_rpc_metadata_snapshot", {})
            raw_amount = int.from_bytes(snapshot["totalSupply"], "big") if snapshot.get("block") == block_identifier and "totalSupply" in snapshot and self.share_token.address.lower() == self.address.lower() else self.share_token.contract.functions.totalSupply().call(block_identifier=block_identifier)
        except BlockNumberOutOfRange as e:
            raise RuntimeError(f"Cannot fetch total supply for block number: {block_identifier} for vault {self}") from e
        return self.share_token.convert_to_decimals(raw_amount)

    def fetch_share_price(self, block_identifier: BlockIdentifier) -> Decimal:
        """Get the current share price.

        :return:
            The share price in underlying token.

            If supply is zero return zero.
        """

        #     function _convertToAssets(
        #         uint256 shares,
        #         uint40 requestId,
        #         Math.Rounding rounding
        #     ) internal view returns (uint256) {
        #         ERC7540Storage storage $ = _getERC7540Storage();
        #
        #         // cache
        #         uint40 settleId = $.epochs[requestId].settleId;
        #
        #         uint256 _totalAssets = $.settles[settleId].totalAssets + 1;
        #         uint256 _totalSupply = $.settles[settleId].totalSupply + 10 ** _decimalsOffset();
        #
        #         return shares.mulDiv(_totalAssets, _totalSupply, rounding);
        #     }
        total_assets = self.fetch_total_assets(block_identifier)
        total_supply = self.fetch_total_supply(block_identifier)
        if total_supply == 0:
            return Decimal(0)
        return total_assets / self.fetch_total_supply(block_identifier)

    def fetch_portfolio(
        self,
        universe: TradingUniverse,
        block_identifier: BlockIdentifier | None = None,
        allow_fallback: bool = True,
    ) -> VaultPortfolio:
        if allow_fallback:
            erc20_balances = fetch_erc20_balances_fallback(
                self.web3,
                self.safe_address,
                universe.spot_token_addresses,
                block_identifier=block_identifier,
                decimalise=True,
            )
        else:
            # Test path - f@#$@#$ Anvil issues
            erc20_balances = fetch_erc20_balances_multicall(
                self.web3,
                self.safe_address,
                universe.spot_token_addresses,
                block_identifier=block_identifier,
                decimalise=True,
            )
        return VaultPortfolio(
            spot_erc20=erc20_balances,
        )

    def fetch_info(self) -> ERC4626VaultInfo:
        """Use :py:meth:`info` property for cached access.

        :return:
            See :py:class:`LagoonVaultInfo`
        """
        vault_info = self.fetch_vault_info()
        return vault_info

    def _get_metadata_snapshot(self, block_identifier: BlockIdentifier) -> dict:
        """Return optional inputs only when all observation identities match.

        Enriched inputs must not replace an explicit latest read or inputs for
        a different adapter, chain, vault or block.

        :param block_identifier: Exact requested source block.
        :return: Validated input mapping, or an empty mapping for direct fallback.
        """
        snapshot = getattr(self, "_rpc_metadata_snapshot", {})
        if snapshot.get("block") == block_identifier and snapshot.get("chain") == self.chain_id and snapshot.get("vault") == self.address.lower() and snapshot.get("adapter") == type(self).__name__:
            return snapshot
        return {}

    def _get_metadata_input(self, function: str, block_identifier: BlockIdentifier) -> bytes | None:
        """Read one validated ABI word from optional prepared metadata.

        Absent or malformed fields fall back to the adapter's direct getter.
        Served reverts are handled separately for optional probes.

        :param function: Prepared raw field name.
        :param block_identifier: Exact requested source block.
        :return: One complete ABI word, or None for direct fallback.
        """
        value = self._get_metadata_snapshot(block_identifier).get(function)
        return value if isinstance(value, bytes) and len(value) == 32 else None

    def fetch_idle_lending_snapshot(self, total_assets: Decimal, block_identifier: BlockIdentifier) -> tuple[Decimal | None, Percent | None]:
        """Read the idle balance once for adapters with idle-based utilisation.

        This helper is opt-in: idle assets are not redeemable liquidity for
        every lending protocol. See the protocol's liquidity documentation.

        Morpho v1/v2 and IPOR metadata call this after reading total assets, avoiding
        duplicate idle-balance reads for liquidity and utilisation. Reuse the
        exact raw assets only when their source block and decimal value match;
        converting an externally supplied Decimal back to raw units is a fallback
        for callers that did not first fetch assets through this adapter.

        :param total_assets: Previously fetched TVL in denomination-token units.
        :param block_identifier: Numeric block used for both economic inputs.
        :return:
            ``(idle_liquidity, utilisation)``: a Decimal balance in denomination
            token units and the unclamped fraction of total assets allocated.
            Both members are None when the denomination token is unavailable;
            zero total assets produces zero utilisation.
        """
        token = self.denomination_token
        if token is None:
            return None, None
        observed = getattr(self, "_last_total_assets_raw", None)
        if observed is not None and observed[0] == block_identifier and token.convert_to_decimals(observed[1]) == total_assets:
            total_raw = observed[1]
        else:
            # Public callers may supply a TVL without a prior adapter read.
            # Scanner metadata always uses the observed raw integer above.
            total_raw = token.convert_to_raw(total_assets)
        snapshot = self._get_metadata_snapshot(block_identifier)
        idle = self._get_metadata_input("idle_balance", block_identifier)
        if isinstance(token, TokenDetails) and is_native_vault_denomination(self.chain_id, token.address):
            # The marker has no balanceOf() method. A native asset held by
            # the vault is the account balance at the same valuation block.
            idle_raw = self.web3.eth.get_balance(self.address, block_identifier=block_identifier)
        elif idle is not None and snapshot.get("idle_token") == token.address.lower():
            idle_raw = int.from_bytes(idle, "big")
        else:
            idle_raw = token.contract.functions.balanceOf(self.address).call(block_identifier=block_identifier)
        return token.convert_to_decimals(idle_raw), (total_raw - idle_raw) / total_raw if total_raw else 0.0

    def fetch_nav(self, block_identifier=None) -> Decimal:
        """Fetch the most recent onchain NAV value.

        - In the case of Lagoon, this is the last value written in the contract with
          `updateNewTotalAssets()` and ` settleDeposit()`

        - TODO: `updateNewTotalAssets()` there is no way to read pending asset update on chain

        :return:
            Vault NAV, denominated in :py:meth:`denomination_token`
        """
        token = self.denomination_token
        raw_amount = self.vault_contract.functions.totalAssets().call(block_identifier=block_identifier)
        return token.convert_to_decimals(raw_amount)

    def get_flow_manager(self) -> VaultFlowManager:
        return NotImplementedError()

    def _fetch_minimum_deposit_for_share_supply(self, minimum_supply: int, block_identifier: BlockIdentifier) -> Decimal | None:
        """Invert a reviewed post-deposit share supply floor.

        For adapters whose deposit hook rejects zero assets and shares and
        checks total supply after minting, read the missing share amount and
        its ceiling-rounded mint cost at the same block.

        :param minimum_supply: Required total supply after depositing, in raw shares.
        :param block_identifier: Block for both the supply and mint-rate reads.
        :return: Minimum in denomination-token units, or None without token metadata.
        """
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        functions = self.vault_contract.functions
        supply = functions.totalSupply().call(block_identifier=block)
        shares_needed = max(1, minimum_supply - supply)
        raw_minimum = functions.previewMint(shares_needed).call(block_identifier=block)
        denomination = self.denomination_token
        return denomination.convert_to_decimals(max(1, raw_minimum)) if denomination else None

    def _fetch_static_atoken_minimum_deposit(self, block_identifier: BlockIdentifier) -> Decimal | None:
        """Read the USDC floor for the reviewed Arbitrum static aToken.

        The `direct StaticATokenV3LM deployment
        <https://sourcify.dev/server/v2/contract/42161/0x030cdecbdca6a34e8de3f49d1798d5f70e3a3414?fields=sources>`__
        rejects deposits that round to zero shares, then supplies USDC to its
        immutable Aave Pool. The `earlier Pool implementation
        <https://sourcify.dev/server/v2/contract/42161/0xf05fd3cc911b4c5e36e53c00354f645e22922c9a?fields=sources>`__
        and `later implementation
        <https://sourcify.dev/server/v2/contract/42161/0xa6e7d235a5b2fc7811d10669bbe20fa14b658a1e?fields=sources>`__
        scale the `reserve aToken mint
        <https://sourcify.dev/server/v2/contract/42161/0xadcb7e98a462aa2375d03145083ee68a2148f077?fields=sources>`__
        down with the same liquidity index as the wrapper's share conversion.
        ``previewMint(1)`` rounds up to the raw asset cost of one share.

        :param block_identifier: Block for reserve association and price reads.
        :return: Decimal USDC, or ``None`` for an unresolved reserve or rate.
        """
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if not self.web3.eth.get_code(self.address, block_identifier=block):
            return None
        if fetch_eip1967_implementation(self.web3, _ARBITRUM_AAVE_POOL, block) not in _ARBITRUM_AAVE_POOL_IMPLEMENTATIONS:
            return None

        denomination = self.denomination_token
        if denomination is None or denomination.address_lower != _ARBITRUM_AAVE_USDC:
            return None
        pool = get_deployed_contract(self.web3, "aave_v3/AaveV3PoolInstance.json", _ARBITRUM_AAVE_POOL)
        reserve_token = pool.functions.getReserveAToken(denomination.address).call(block_identifier=block)
        if reserve_token.lower() != _ARBITRUM_AAVE_USDC_ATOKEN:
            return None
        if fetch_eip1967_implementation(self.web3, reserve_token, block) != _ARBITRUM_AAVE_USDC_ATOKEN_IMPLEMENTATION:
            return None

        raw_minimum = self.vault_contract.functions.previewMint(1).call(block_identifier=block)
        return denomination.convert_to_decimals(raw_minimum) if raw_minimum else None

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read amount floors for reviewed deployments using the shared reader.

        The directly deployed `Satoshi vault
        <https://sourcify.dev/server/v2/contract/1/0x9d36f8f62347538440a212e9162f534f797542df?fields=sources>`__
        maintains ``totalSupply == netFlow * 10**8`` across deposits, mints,
        withdrawals and redemptions. It measures assets through ``netFlow``.
        Each positive raw tBTC unit deposits for positive shares, meeting the
        inherited `Solmate deposit check
        <https://github.com/transmissions11/solmate/blob/3998897acb502fa7b480f505138a6ae1842e8d10/src/mixins/ERC4626.sol>`__.
        The verified implementations on the `official deployment chains
        <https://github.com/satsDAO/Satoshi/blob/main/README.md>`__ use this rule.

        Ethereum vlRSR's `earlier StakingVault implementation
        <https://etherscan.io/address/0x0de3528e03041f0de929b4c2487e92b45faf09fb#code>`__
        and `later implementation
        <https://etherscan.io/address/0xe5c008a545206df87f5323f12dbb96282f3aecc1#code>`__
        accrue rewards and update tracked balances before the inherited
        ERC-4626 asset transfer and mint. Both permit zero-share deposits.

        The Arbitrum static aToken amount depends on the share conversion
        and the reviewed Aave reserve at the observation block. The reviewed
        public MAAT vault reads its configurable asset floor through
        :func:`~eth_defi.erc_4626.vault_protocol.maat.vault.fetch_maat_public_vault_v1_minimum_deposit`.

        The `direct Ethereum Peapods FraxlendPair
        <https://etherscan.io/address/0x06dfe4ee5f971521216ef3e075d4595cf8a8b57c#code>`__
        accrues interest and checks a deposit cap. Its deposit path permits
        amounts that round to zero shares. The verified pair has no floor
        when the configurable external asset vault is unset. The separate
        `Peapods LendingAssetVault family
        <https://sourcify.dev/server/v2/contract/1/0x3717e340140d30f3a077dd21fac39a86ace873aa?fields=sources>`__
        updates its lending positions before deposit and rejects zero shares.
        Its stateful amount boundary remains unknown.

        :param block_identifier: Block for checking deployment existence or
            proxy implementation.
        :return: Decimal denomination-token amount or ``None`` for an
            unresolved route. Zero indicates no amount floor.
        """
        if self.vault_address_checksumless == SATOSHI_VAULT_ADDRESS and self.chain_id in SATOSHI_VAULT_CHAIN_IDS:
            code = self.web3.eth.get_code(self.address, block_identifier=block_identifier)
            return Decimal(0) if code else None
        if self.vault_address_checksumless == RESERVE_VLRSR_VAULT_ADDRESS and self.chain_id == 1:
            implementation = fetch_eip1967_implementation(self.web3, self.address, block_identifier)
            return Decimal(0) if implementation in _RESERVE_VLRSR_IMPLEMENTATIONS else None
        if self.spec == ARBITRUM_STATIC_ATOKEN_VAULT:
            return self._fetch_static_atoken_minimum_deposit(block_identifier)
        if self.spec == ARBITRUM_MAAT_PUBLIC_VAULT:
            from eth_defi.erc_4626.vault_protocol.maat.vault import fetch_maat_public_vault_v1_minimum_deposit

            return fetch_maat_public_vault_v1_minimum_deposit(self, block_identifier)
        if self.spec == ETHEREUM_PEAPODS_FRAXLEND_PAIR:
            block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
            code = self.web3.eth.get_code(self.address, block_identifier=block)
            if Web3.keccak(code) != _PEAPODS_FRAXLEND_PAIR_CODE_HASH:
                return None
            pair = get_deployed_contract(self.web3, "peapods/FraxlendPair.json", self.address)
            external_vault = pair.functions.externalAssetVault().call(block_identifier=block)
            return Decimal(0) if external_vault == ZERO_ADDRESS_STR else None
        return super().fetch_minimum_deposit(block_identifier)

    def get_deposit_manager(self) -> "ERC4626DepositManager":
        from eth_defi.erc_4626.deposit_redeem import ERC4626DepositManager

        return ERC4626DepositManager(self)

    def get_deposit_manager_capability(self) -> VaultDepositManagerCapability | None:
        """Declare the exact generic ERC-4626 implementation's two-way flow.

        Subclasses need exact-type inclusion in
        :data:`CERTIFIED_SYNCHRONOUS_DEPOSIT_MANAGER_CLASSES`. The guarded probe
        may separately use :meth:`supports_generic_deposit_manager` as a
        temporary fallback without advertising it as public metadata.

        :return:
            Synchronous two-way capability for the exact base class, otherwise
            ``None``.
        """
        if not type(self).has_certified_synchronous_deposit_manager():
            return None
        return self.get_synchronous_deposit_manager_capability()

    @classmethod
    def has_certified_synchronous_deposit_manager(cls) -> bool:
        """Check the certification used by the inherited ERC-4626 manager.

        :func:`~eth_defi.vault.cost_simulation.get_cost_simulation_adapters`
        can rule out uncertified subclasses before opening a fork. Protocol
        overrides can advertise a different lifecycle on the instance.

        :return: Whether this exact class can use the certified synchronous manager.
        """
        class_name = f"{cls.__module__}.{cls.__qualname__}"
        return cls is ERC4626Vault or class_name in CERTIFIED_SYNCHRONOUS_DEPOSIT_MANAGER_CLASSES

    def get_synchronous_deposit_manager_capability(self) -> VaultDepositManagerCapability:
        """Build static metadata for a verified synchronous manager.

        A caller must already have established the reader class' guarded fork
        evidence. This deliberately performs no RPC reads: the capability is
        static library metadata, not a live vault availability check.

        :return:
            Synchronous two-way capability.
        """
        return VaultDepositManagerCapability(
            can_deposit=True,
            can_redeem=True,
            deposit_flow="synchronous",
            redemption_flow="synchronous",
        )

    def supports_generic_deposit_manager(self) -> bool:
        """Check whether the live vault exposes the standard ERC-4626 surface.

        This is deliberately an interface check, not a public support claim.
        Callers must still execute a guarded fork probe before relying on the
        generic manager for a protocol-specific adapter.

        :return:
            ``True`` when ``asset`` succeeds with a non-zero asset address.
            Deposit and redemption availability is established only by a guarded
            fork transaction, not by ERC-4626 ``max*`` advisory values.
        """
        try:
            asset = self.vault_contract.functions.asset().call()
        except (BadFunctionCallOutput, ContractLogicError, ValueError, Web3Exception):
            return False

        if not Web3.is_address(asset) or asset == ZERO_ADDRESS_STR:
            return False
        return True

    def has_block_range_event_support(self):
        raise NotImplementedError()

    def has_deposit_distribution_to_all_positions(self):
        raise NotImplementedError()

    def get_historical_reader(self, stateful) -> VaultHistoricalReader:
        return ERC4626HistoricalReader(self, stateful=stateful)

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """ERC-4626 vaults do not have a lock up by fault.

        .. note ::

            Because of so many protocol specific lockups, this must be explicitly set to zero.
        """
        return None

    def can_check_deposit(self) -> bool:
        """Check if maxDeposit(address(0)) can be used to check global deposit availability.

        Most ERC-4626 vaults implement maxDeposit in a way that returns meaningful
        values when called with address(0):

        - Returns 0 when deposits are globally closed/capped
        - Returns a positive value indicating maximum deposit allowed

        Override to return False in subclasses where maxDeposit(address(0)) doesn't
        provide meaningful global availability information.

        :return:
            True if maxDeposit(address(0)) returns meaningful values for global
            deposit availability checking.
        """
        return True

    def can_check_redeem(self) -> bool:
        """Check if maxRedeem(address(0)) can be used to check global redemption availability.

        Most protocols return 0 for maxRedeem(address(0)) because that address has no
        balance/shares, not because redemptions are closed:

        - Gearbox: maxRedeem returns min(balanceOf(owner), convertToShares(availableLiquidity))
        - Most vaults: Return 0 because address(0) has no shares

        Some protocols do use maxRedeem(address(0)) meaningfully:

        - Morpho, IPOR, Plutus: Return 0 when redemptions are globally blocked

        Override to return True in subclasses that support address(0) redemption checks.

        :return:
            True if maxRedeem(address(0)) returns meaningful values for global
            redemption availability checking.
        """
        return False

    def fetch_deposit_closed_reason(self) -> str | None:
        """Check if deposits are closed using maxDeposit(address(0)).

        Uses the ERC-4626 standard maxDeposit function to determine if deposits
        are available. Returns a human-readable reason with the max deposit amount
        if deposits are restricted.

        :return:
            Human-readable string if deposits are closed/restricted,
            or ``None`` if deposits are open or this adapter cannot safely use
            zero-address ``maxDeposit`` as a global availability read.
        """
        if not self.can_check_deposit():
            return None

        try:
            max_deposit_raw = self.vault_contract.functions.maxDeposit(ZERO_ADDRESS_STR).call()
        except (BadFunctionCallOutput, ContractLogicError, HTTPError, OSError, ValueError, Web3Exception):
            return None

        if max_deposit_raw == 0:
            return f"{DEPOSIT_CLOSED_CAP_REACHED} (maxDeposit=0)"
        return None

    def fetch_redemption_closed_reason(self) -> str | None:
        """Check if redemptions are closed using maxRedeem(address(0)).

        Only works for protocols that implement maxRedeem in a way that returns
        meaningful values for address(0). Most protocols return 0 because
        address(0) has no shares, not because redemptions are closed.

        :return:
            Human-readable string if redemptions are closed,
            or None if redemptions are open or check is not supported.
        """
        if not self.can_check_redeem():
            return None

        try:
            max_redeem_raw = self.vault_contract.functions.maxRedeem(ZERO_ADDRESS_STR).call()
            if max_redeem_raw == 0:
                return f"{REDEMPTION_CLOSED_INSUFFICIENT_LIQUIDITY} (maxRedeem=0)"
            return None  # Redemptions are open
        except Exception:
            return None  # Cannot determine, assume open

    def _fetch_paused(self) -> bool | None:
        """Read OpenZeppelin's ``paused()``.

        Most vaults do not implement it, so a failed read is not evidence of a
        pause. Adapters whose contracts always implement it can use ``None`` to
        tell a provider failure from an unpaused vault.

        :return: Pause status, or ``None`` when the contract gave no answer.
        """
        block_identifier = self._get_block_identifier()

        # OpenZeppelin pausable
        # https://docs.openzeppelin.com/contracts/4.x/api/security#Pausable
        paused_call = EncodedCall.from_keccak_signature(
            address=self.vault_address,
            signature=Web3.keccak(text="paused()")[0:4],
            function="paused",
            data=b"",
            extra_data=None,
        )
        try:
            result = self._get_metadata_input("paused", block_identifier)
            if result is None and self._get_metadata_snapshot(block_identifier).get("paused_reverted"):
                return None
            if result is None:
                result = paused_call.call(
                    self.web3,
                    block_identifier=block_identifier,
                    silent_error=True,
                    ignore_error=True,
                    attempts=2,
                    retry_sleep=1.0,
                    retry_exceptions={ReadTimeout},
                )
            return convert_int256_bytes_to_int(result) != 0 if result else None
        except (ValueError, BadFunctionCallOutput, BadAddressError, ProbablyNodeHasNoBlock):
            return None

    def get_flags(self) -> set[VaultFlag]:
        flags = super().get_flags()
        if self._fetch_paused():
            flags = flags | {VaultFlag.paused}
        return flags
