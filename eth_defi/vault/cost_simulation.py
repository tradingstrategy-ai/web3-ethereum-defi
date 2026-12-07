"""Measure the investor transactions needed to enter and exit an EVM vault.

:class:`VaultCostSimulator` gives the vault's deposit manager a funded
investor on a local Anvil fork. Mining the calls in order matters. Ember's
redemption request, for example, spends the share allowance created by the
preceding transaction. Estimating both against the starting block would
miss that dependency.

.. code-block:: text

    snapshot
      |
      +-- fund investor -> approve assets -> deposit -> shares received
      |                                                    |
      |                   redeem these shares <------------+
      |                      |                  |
      |                  immediate payout   queued request
      |                                         |
      |                                   operator settlement
      |                                         |
      |                               payout or investor claim
      |
    restore snapshot before the next vault

The manager supplies the actual calls, including any queued deposit or
share approval. Even an exit-only measurement needs a deposit to establish
the investor's share balance. Investor receipts populate :class:`VaultCostStep`.
Fork-only settlement actions are recorded separately so operator gas is
excluded from the investor's bill.

:class:`VaultCostObservation` carries the observation time, fork block,
input and output units, route and outcome for one direction. Gas units
remain useful when the chain's charging rule, reference gas price or
rollup data fee is unavailable. :func:`~eth_defi.vault.cost_worker.observation_json`
derives the native totals that the available evidence supports.
"""

import datetime
import logging
import signal
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from decimal import Decimal, DecimalException
from functools import cache
from types import FrameType
from typing import TypedDict
from urllib.parse import urlparse

from eth_typing import HexAddress
from hexbytes import HexBytes
from requests.exceptions import RequestException
from web3 import HTTPProvider, Web3
from web3.contract.contract import ContractFunction
from web3.exceptions import BadFunctionCallOutput, CannotHandleRequest, ContractLogicError, MultipleFailedRequests, ProviderConnectionError, RequestTimedOut, TimeExhausted, Web3Exception
from web3.types import TxData

from eth_defi.chain import CHAIN_GAS_TOKEN_TICKERS, install_chain_middleware
from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.classification import create_vault_instance, detect_vault_features, get_vault_class
from eth_defi.erc_4626.core import GENERIC_ERC4626_PROTOCOL_SLUG, YEARN_TECHNICAL_FEATURES, ERC4626Feature, get_vault_protocol_name
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.gas import estimate_gas_price
from eth_defi.hyperliquid.block import HYPEREVM_FAST_BLOCK_GAS_LIMIT, fetch_small_block_base_fee, is_hyperevm
from eth_defi.middleware import ProbablyNodeHasNoBlock
from eth_defi.provider.anvil import ERC20BalanceSlotNotFound, ERC20BalanceStorage, RPCRequestError, fork_network_anvil, is_anvil, mine, revert, set_erc20_balance_on_anvil, snapshot
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.research.vault_metrics import slugify_protocol
from eth_defi.rpc_url import redact_rpc_urls
from eth_defi.token import TokenDetailError
from eth_defi.trace import TransactionAssertionError, assert_transaction_success_with_explanation
from eth_defi.vault import cost_status
from eth_defi.vault.base import VaultBase, VaultSpec
from eth_defi.vault.cost_fee import SOURCE_GAS_CHAINS, VaultStepFee, fetch_vault_step_fee
from eth_defi.vault.deposit_redeem import AsyncVaultRequestStatus, CannotParseRedemptionTransaction, DepositTicket, RedemptionTicket, UnsupportedVaultSimulation, VaultDepositManager, VaultFlowError, VaultForcedSettlementResult, VaultRequestInvariantViolation, VaultTransactionFailed, WhitelistingRequired, extract_revert_data
from eth_defi.vault.withdrawal_capacity import TINY_TVL_THRESHOLD_USD

logger = logging.getLogger(__name__)

# Keep the simulator's public imports available after moving the shared types.
DIRECTIONS = cost_status.DIRECTIONS
VaultCostStatus = cost_status.VaultCostStatus

#: Bump when route changes make previously recorded gas measurements incompatible.
ROUTE_REVISION: int = 1

#: Representative deposit in whole denomination tokens, raised as needed to meet vault minimums.
DEFAULT_AMOUNT: Decimal = Decimal(100)


@cache
def _cost_simulation_adapters_by_slug() -> dict[str, set[type[VaultBase]]]:
    """Resolve canonical slugs from the same feature combinations as the factory.

    Yearn registry exclusions change the public attribution while retaining
    the technical features used to build the execution adapter.

    :return: Possible cost simulation adapters keyed by published protocol slug.
    """
    adapters = {}
    feature_sets = [set(), *({feature} for feature in ERC4626Feature)]
    feature_sets += [{feature, ERC4626Feature.yearn_registry_excluded} for feature in YEARN_TECHNICAL_FEATURES]
    for features in feature_sets:
        adapter = get_vault_class(features)
        if adapter is None or adapter.get_deposit_manager_capability is VaultBase.get_deposit_manager_capability:
            continue
        if adapter.get_deposit_manager_capability is ERC4626Vault.get_deposit_manager_capability and not adapter.has_certified_synchronous_deposit_manager():
            continue
        adapters.setdefault(slugify_protocol(get_vault_protocol_name(features)), set()).add(adapter)
    return adapters


@cache
def get_cost_simulation_adapters() -> dict[str, type[VaultBase]]:
    """Expose the single-class lookup for slugs with a canonical default.

    Feature-aware callers use :func:`get_cost_simulation_adapter` to resolve
    specialised classes that share the same published protocol.

    :return: Adapter class by unambiguous slug, including the generic default.
    """
    adapters = {slug: next(iter(classes)) for slug, classes in _cost_simulation_adapters_by_slug().items() if len(classes) == 1}
    adapters[GENERIC_ERC4626_PROTOCOL_SLUG] = ERC4626Vault
    return adapters


def get_cost_simulation_adapter(protocol: str, features: set[ERC4626Feature] | None = None) -> type[VaultBase] | None:
    """Check that the detected adapter can be attributed to the exported protocol.

    Mixed interface flags can make the factory and the protocol name disagree.
    Check both to avoid publishing the gas of one venue under another.

    :param protocol: Canonical protocol slug from the vault export.
    :param features: Detected features, including an empty set for generic ERC-4626.
        If omitted, use the public single-class lookup.
    :return: Matching adapter class, or None when detection and attribution disagree.
    """
    if features is None:
        return get_cost_simulation_adapters().get(protocol)
    adapter = get_vault_class(features)
    if adapter not in _cost_simulation_adapters_by_slug().get(protocol, ()) or slugify_protocol(get_vault_protocol_name(features)) != protocol:
        return None
    return adapter


def get_cost_simulation_routes(protocol: str, features: set[ERC4626Feature] | None = None) -> tuple[str, ...]:
    """Resolve routes from the same adapters as :func:`get_cost_simulation_adapter`.

    :param protocol: Canonical protocol slug from the vault export.
    :param features: Catalogue flags, or None for a saved export that needs live detection.
    :return: Advertised routes, with the default investor route before optional alternatives.
    """
    if features is not None:
        adapter = get_cost_simulation_adapter(protocol, features)
        return adapter.cost_simulation_routes if adapter else ()
    return tuple(sorted({route for adapter in _cost_simulation_adapters_by_slug().get(protocol, ()) for route in adapter.cost_simulation_routes}))


@dataclass(frozen=True, slots=True)
class VaultCostCandidate:
    """Catalogue identity and adapter features eligible for simulation."""

    #: Chain containing the vault deployment.
    chain_id: int
    #: Vault entrypoint address.
    address: HexAddress
    #: Canonical protocol slug from the stablecoin exporter.
    protocol: str
    #: Scanner feature values used by the adapter factory. An empty tuple requests live detection.
    features: tuple[str, ...] = ()
    #: Current stablecoin catalogue NAV used as a USD estimate. Older inventories may omit it.
    current_tvl_usd: float | None = None

    @property
    def low_tvl_reason(self) -> str | None:
        """Explain why current TVL excludes the vault from cost measurement."""
        if self.current_tvl_usd is not None and self.current_tvl_usd < TINY_TVL_THRESHOLD_USD:
            return f"The vault's current TVL is ${self.current_tvl_usd:,.2f}, below the ${TINY_TVL_THRESHOLD_USD:,.0f} minimum."
        return None

    @property
    def vault_id(self) -> str:
        """Join observations to the catalogue using :meth:`~eth_defi.vault.base.VaultSpec.as_string_id`."""
        return VaultSpec(self.chain_id, self.address).as_string_id()

    @property
    def routes(self) -> tuple[str, ...]:
        """Plan routes with the catalogue's adapter when its detection flags are known."""
        features = {ERC4626Feature(value) for value in self.features} if self.features else None
        return get_cost_simulation_routes(self.protocol, features)


@dataclass(frozen=True, slots=True)
class FixedTransactionFee:
    """Exact transaction charge in the named asset's smallest units."""

    #: Fee asset identifier.
    asset: str
    #: Exact integer amount in the fee asset’s smallest units, encoded as a string.
    raw_amount: str
    #: Number of decimal places in the fee asset.
    decimals: int
    #: Investor call or route leg that incurs the fee.
    step: str
    #: Protocol documentation or provider reference.
    source: str
    #: Applicability rule. None means a fee on every matching transaction.
    condition: str | None = None

    def applies(self, condition_met: bool | None) -> bool | None:
        """Resolve a conditional fee when the relevant account state is known.

        :param condition_met: Whether the fee condition holds, if known.
        :return: Fee applicability, or None when the condition is unknown.
        """
        return True if self.condition is None else condition_met


@dataclass(frozen=True, slots=True)
class VaultCostStep:
    """Gas and fee fields for one successful investor call on the fork."""

    #: Transaction action, normally the adapter’s contract function name.
    action: str
    #: Chain where the investor call executes.
    chain_id: int
    #: Hash of the local Anvil transaction.
    transaction_hash: str
    #: Gas units consumed according to the fork receipt.
    gas_used: int
    #: Gas limit on the local fork transaction.
    gas_limit: int
    #: Gas units chargeable under the chain’s fee rules, if established.
    chargeable_gas: int | None
    #: Reference price in smallest native units per gas, encoded as a string.
    gas_price_wei: str | None
    #: Reference execution cost in smallest native units, encoded as a string.
    gas_cost_raw: str | None
    #: Native asset paying for execution.
    fee_asset: str
    #: Additional rollup data fee in smallest native units, if available.
    rollup_data_fee_raw: str | None = None
    #: Provenance of the rollup data fee.
    rollup_data_fee_source: str | None = None
    #: Source-node fee evidence kept separately from legacy fork fields.
    reference_fee: VaultStepFee | None = None


class VaultCostSettlement(TypedDict):
    """Fork operations paid for by the settlement operator or a third-party caller.

    Their transaction hashes explain how the investor was paid. Investor gas
    totals include only the calls recorded in :attr:`VaultCostObservation.steps`.
    """

    #: Elapsed fork time during settlement, excluding any wait before the request.
    time_advanced_seconds: int
    #: Operator settlement calls and, where applicable, the third-party payout call.
    transaction_hashes: list[str]
    #: Fork-only liquidity supplied by the settlement helper, in raw asset units.
    synthetic_assets_injected_raw: str


#: Recognised protocol and legacy observation codes. A positive capacity below
#: the sample amount limits the requested route without establishing closure.
_COST_STATUS_BY_CODE = {
    "deposit_closed_when_underwater": VaultCostStatus.deposit_closed_when_underwater,
    **dict.fromkeys(("deposit_closed", "redemption_closed", "redemption_window_closed", "AllCapsReached", "ZeroAbsoluteCap"), VaultCostStatus.vault_closed),
    **dict.fromkeys(("deposit_paused", "redemption_paused", "OperationPaused", "token_transfers_paused"), VaultCostStatus.vault_paused),
    **dict.fromkeys(("WhitelistingRequired", "NotWhitelisted", "AddressNotAllowed", "AccessManagedUnauthorized", "CannotSendShares", "whitelisting-needed", "vault_permissioned"), VaultCostStatus.vault_permissioned),
    **dict.fromkeys(("ContractCustomError", "ContractLogicError", "TransactionAssertionError"), VaultCostStatus.unknown_smart_contract_error),
    **dict.fromkeys(("Web3RPCError", "RPCRequestError", "fork_timeout", "CannotParseRedemptionTransaction"), VaultCostStatus.unknown_infrastructure_error),
}

#: Selectors from the verified AccessManager and MetaMorpho interfaces.
_COST_REVERT_REASONS = {
    bytes.fromhex("068ca9d8"): ("AccessManagedUnauthorized", "The contract's access manager denied the requested operation."),
    bytes.fromhex("ded0652d"): ("AllCapsReached", "The vault's allocation caps are exhausted."),
}


def classify_vault_cost_error(error: BaseException) -> tuple[VaultCostStatus, str]:
    """Classify a simulation error while preserving a safe explanation.

    Prefer specific adapter evidence over generic availability codes. Publish
    curated infrastructure messages because raw provider errors can carry
    request details. The simulator logs redacted tracebacks separately.

    :param error: Exception raised while measuring a route.
    :return: Machine-readable status and a human-readable reason.
    """
    codes = (getattr(error, name, None) for name in ("unsupported_reason", "preflight_result", "decoded_error"))
    for code in codes:
        if status := _COST_STATUS_BY_CODE.get(code):
            return status, redact_rpc_urls(str(getattr(error, "reason", error)))
    if isinstance(error, WhitelistingRequired):
        return VaultCostStatus.vault_permissioned, redact_rpc_urls(error.reason)
    if isinstance(error, VaultTransactionFailed):
        return VaultCostStatus.unknown_smart_contract_error, redact_rpc_urls(str(error))
    if isinstance(error, (VaultFlowError, UnsupportedVaultSimulation, NotImplementedError)):
        return VaultCostStatus.not_supported, redact_rpc_urls(str(getattr(error, "reason", error))) or "The requested route is unsupported."
    if isinstance(error, (ContractLogicError, TransactionAssertionError)):
        data = extract_revert_data(error)
        if data and (known := _COST_REVERT_REASONS.get(bytes(data[:4]))):
            code, reason = known
            return _COST_STATUS_BY_CODE[code], reason
        if data:
            return VaultCostStatus.unknown_smart_contract_error, f"The vault transaction reverted with selector 0x{data[:4].hex()}."
        return VaultCostStatus.unknown_smart_contract_error, "The vault transaction reverted."
    if isinstance(error, VaultCostAttemptTimeout):
        return VaultCostStatus.unknown_infrastructure_error, "The fork simulation exceeded its time limit."
    if "tx.gas_limit > env.block.gas_limit" in str(error):
        return VaultCostStatus.unknown_infrastructure_error, "The transaction gas allowance exceeded the fork's block gas limit."
    return VaultCostStatus.unknown_infrastructure_error, f"The fork simulation could not complete ({type(error).__name__})."


def normalise_vault_cost_attempt(attempt: dict) -> dict:
    """Read an observation written before the result enum was introduced.

    :param attempt: Stored or exported directional attempt.
    :return: Attempt in the current schema. Existing receipts are preserved.
    """
    status = attempt["status"]
    if status not in {"failed", "unavailable", "blocked_by_entry"}:
        return attempt
    reason = attempt.get("reason")
    blocked = status == "blocked_by_entry"
    default = VaultCostStatus.unknown_infrastructure_error if status == "failed" else VaultCostStatus.not_supported
    summary = reason.replace("_", " ") if reason else None
    return {
        **attempt,
        "status": (VaultCostStatus.not_supported if blocked else _COST_STATUS_BY_CODE.get(reason, default)).value,
        "reason": f"The earlier simulation reported {summary}." if summary else "The earlier simulation did not record a reason.",
        "blocked_by_entry": blocked,
    }


@dataclass(slots=True)
class VaultCostObservation:
    """Result of one entry or exit attempt at a specific fork block.

    A failed attempt can still contain receipts for earlier steps, such as a
    successful approval followed by a reverted redemption. Consumers can use
    those steps for diagnostics. A complete route requires a successful payout
    or mint."""

    #: Investor direction, either entry or exit.
    direction: str
    #: Investor route, including who pays or claims when an exit is queued.
    route: str
    #: UTC attempt timestamp, or None for a catalogue eligibility decision.
    observed_at: str | None
    #: Source block number, or None if the vault was skipped before forking.
    fork_block: int | None
    #: Source block hash, or None if the vault was skipped before forking.
    fork_block_hash: str | None
    #: Machine-readable result of this measurement.
    status: VaultCostStatus = VaultCostStatus.unknown_infrastructure_error
    #: Human-readable failure reason safe to expose in the export.
    reason: str | None = None
    #: Exit setup could not acquire shares because its deposit failed.
    blocked_by_entry: bool = False
    #: Address of the denomination token or vault share consumed.
    input_asset: HexAddress | None = None
    #: Number of decimal places in the input token.
    input_decimals: int | None = None
    #: Representative input in smallest token units, encoded as a string.
    input_raw: str | None = None
    #: Observed balance increase in smallest output token units, encoded as a string.
    output_raw: str | None = None
    #: Address of the denomination token or vault share received.
    output_asset: HexAddress | None = None
    #: Number of decimal places in the output token.
    output_decimals: int | None = None
    #: Source and method used for the reference gas price.
    gas_price_basis: str = "fork_block_base_fee"
    #: Concrete deposit manager used by the simulation.
    adapter: str | None = None
    #: Fork-only preparation of the account’s token balance.
    funding: str | None = None
    #: Operator calls, elapsed fork time and simulated liquidity for :meth:`VaultCostSimulator._settle` on entry or exit.
    settlement: VaultCostSettlement | None = None
    #: Seconds fast-forwarded on the fork before the redemption request.
    unlock_time_advanced_seconds: int = 0
    #: Successful investor transactions in execution order.
    steps: list[VaultCostStep] = field(default_factory=list)
    #: Applicable protocol-sourced fixed charges.
    fixed_fees: list[FixedTransactionFee] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class VaultCostForkPoint:
    """Source block and fee quote shared by all simulations in one chain batch."""

    #: Source block number used by Anvil.
    number: int
    #: Source block hash checked after each launch.
    block_hash: HexBytes
    #: Reference native fee per gas in smallest units, when available.
    gas_price_wei: int | None
    #: Source and method of the fee quote.
    gas_price_basis: str


class VaultCostAttemptTimeout(BaseException):
    """Interrupt adapter calls that catch ordinary exceptions."""


#: A retry on a new fork may recover these failures without changing the route.
VAULT_COST_FORK_ERRORS: tuple[type[BaseException], ...] = (
    VaultCostAttemptTimeout,
    CannotHandleRequest,
    ConnectionError,
    MultipleFailedRequests,
    ProbablyNodeHasNoBlock,
    ProviderConnectionError,
    RequestException,
    RequestTimedOut,
    RPCRequestError,
    TimeExhausted,
    TimeoutError,
)


class VaultCostSimulator:
    """Measure investor costs at a common block for a batch of vaults.

    :meth:`fork` reads the source chain and starts a local Anvil process.
    :meth:`simulate` takes a snapshot before each attempt and restores it
    afterwards so token balances, approvals and time advances from one route
    cannot affect the next. Fork tests can supply an existing Anvil connection.
    """

    def __init__(
        self,
        web3: Web3,
        gas_price_wei: int | None = None,
        gas_price_basis: str = "fork_block_base_fee",
        *,
        upstream: Web3 | None = None,
    ) -> None:
        """Bind the simulator to a local fork and its reference fee quote.

        :param web3: HTTP connection to a loopback Anvil fork. The caller owns
            the connection and process when constructing the simulator directly.
        :param gas_price_wei: Reference price in smallest native units per gas.
        :param gas_price_basis: Source and method for the quoted price.
        :param upstream: Read-only source connection for pinned estimates.
        :raises ValueError: If the endpoint is not a local Anvil fork.
        """
        provider = web3.provider
        if not isinstance(provider, HTTPProvider) or urlparse(provider.endpoint_uri).hostname not in ("127.0.0.1", "localhost", "::1") or not is_anvil(web3):
            raise ValueError("Vault cost simulation requires a local Anvil HTTP provider")
        self.web3 = web3
        self.upstream = upstream
        self.fee_transactions: dict[str, TxData] = {}
        self.chain_id = web3.eth.chain_id
        self.block = web3.eth.get_block("latest")
        self.owner = web3.eth.accounts[0]
        self.gas_price_wei = gas_price_wei
        self.gas_price_basis = gas_price_basis
        self.usable = True
        #: Balance storage found for each denomination token on this fork.
        #: The fork worker keeps one simulator per fork, so this cache is
        #: dropped together with a replaced fork.
        self.balance_storage: dict[str, ERC20BalanceStorage] = {}

    @staticmethod
    def fetch_fork_point(rpc_url: str, chain_id: int) -> VaultCostForkPoint:
        """Read one source block and fee quote for a batch of fork workers.

        Retries reuse this point so their receipts describe the same upstream
        state as the rest of the batch.

        :param rpc_url: Space-separated source-chain RPC endpoints.
        :param chain_id: Expected source chain ID.
        :return: Source block number, hash and reference fee quote.
        :raises ValueError: If the upstream endpoint serves the wrong chain.
        """
        upstream = create_multi_provider_web3(rpc_url)
        if upstream.eth.chain_id != chain_id:
            raise ValueError("Simulation RPC chain does not match the candidate chain")
        block = upstream.eth.get_block(upstream.eth.block_number)
        # Price receipts against the source chain. Anvil mines a new local
        # block for each call and its base fee can drift during the route.
        price = block.get("baseFeePerGas")
        price_basis = "fork_block_base_fee"
        if is_hyperevm(chain_id):
            price = None
            price_basis = "hyperevm_small_block_reference"
            try:
                price = fetch_small_block_base_fee(upstream, block) + upstream.eth.max_priority_fee
            except (Web3Exception, RequestException, RuntimeError, ValueError):
                logger.warning("HyperEVM small-block gas quote unavailable on chain %d", chain_id)
        elif price is None and chain_id in SOURCE_GAS_CHAINS:
            try:
                price = estimate_gas_price(upstream, chain_id=chain_id).legacy_gas_price
                if price is not None:
                    # Legacy RPCs quote the current rate when the fork is
                    # pinned. The rate is a reference quote, not a receipt.
                    price_basis = "source_legacy_gas_quote"
            except (Web3Exception, RequestException, RuntimeError, ValueError):
                logger.warning("Legacy gas quote unavailable on chain %d", chain_id)
        elif price is not None:
            try:
                price += upstream.eth.max_priority_fee
                price_basis = "fork_block_base_fee_plus_source_priority_quote"
            except (Web3Exception, RequestException, ValueError):
                logger.info("Using base fee reference on chain %d", chain_id)
        return VaultCostForkPoint(block["number"], block["hash"], price, price_basis)

    @classmethod
    @contextmanager
    def fork(cls, rpc_url: str, chain_id: int, *, point: VaultCostForkPoint | None = None) -> Iterator["VaultCostSimulator"]:
        """Open an independent fork and release its Anvil process on exit.

        :param rpc_url: Space-separated source-chain RPC endpoints.
        :param chain_id: Expected source chain ID.
        :param point: Shared source block, or None to capture the current head.
        :return: Context-managed simulator on a verified fork.
        :raises RuntimeError: If Anvil starts on an unexpected block.
        """
        point = point or cls.fetch_fork_point(rpc_url, chain_id)
        launch = fork_network_anvil(rpc_url, fork_block_number=point.number, hardfork=None)
        try:
            # Let the worker replay the whole route after a transport error.
            # Retrying one RPC could reuse state from an interrupted attempt.
            web3 = Web3(HTTPProvider(launch.json_rpc_url, request_kwargs={"timeout": 30}, exception_retry_configuration=None))
            # Anvil keeps the source block header, including the longer
            # extraData used by BNB Chain and Polygon.
            install_chain_middleware(web3)
            # Pricing is optional. The parent already verified this chain's
            # RPC configuration when capturing the fork point.
            upstream = create_multi_provider_web3(
                rpc_url,
                request_kwargs={"timeout": 5},
                retries=0,
                skip_verification=True,
                expected_chain_id=chain_id,
            )
            simulator = cls(web3, point.gas_price_wei, point.gas_price_basis, upstream=upstream)
            if simulator.chain_id != chain_id or simulator.block["hash"] != point.block_hash:
                message = "Anvil did not fork the requested source block"
                raise RuntimeError(message)
            yield simulator
        finally:
            launch.close()

    def _send(self, function: ContractFunction, observation: VaultCostObservation) -> HexBytes:
        """Execute one investor call and capture its successful receipt.

        :param function: ABI-backed contract call bound to the local fork.
        :param observation: Mutable record receiving the measured step.
        :return: Local transaction hash.
        :raises TransactionAssertionError: If the mined transaction reverted.
        """
        tx_hash = function.transact({"from": self.owner})
        receipt = assert_transaction_success_with_explanation(self.web3, tx_hash, func=function, timeout=30)
        transaction = self.web3.eth.get_transaction(tx_hash)
        # Monad charges the gas limit. Standard Anvil does not reproduce
        # Monad opcode pricing, so an Anvil limit is not a MON fee quote.
        chargeable = receipt["gasUsed"] if self.chain_id in (1, 8453, 10) else None
        fee_asset = CHAIN_GAS_TOKEN_TICKERS.get(self.chain_id, f"native:{self.chain_id}")
        price = self.gas_price_wei
        if is_hyperevm(self.chain_id) and transaction["gas"] > HYPEREVM_FAST_BLOCK_GAS_LIMIT:
            price = None
        # OP Stack receipts expose the data charge as its own field. The
        # default Anvil EVM often omits it, leaving the full cost unknown.
        data_fee = receipt.get("l1Fee") if self.chain_id in (10, 8453) else None
        if isinstance(data_fee, str):
            data_fee = int(data_fee, 0)
        if self.upstream is not None:
            self.fee_transactions[tx_hash.hex()] = transaction
        observation.steps.append(
            VaultCostStep(
                function.fn_name,
                self.chain_id,
                tx_hash.hex(),
                receipt["gasUsed"],
                transaction["gas"],
                chargeable,
                str(price) if price is not None else None,
                str(chargeable * price) if chargeable is not None and price is not None else None,
                fee_asset,
                str(data_fee) if data_fee is not None else None,
                "fork_receipt_l1Fee" if data_fee is not None else None,
            )
        )
        return tx_hash

    def _price_steps(self, observation: VaultCostObservation) -> None:
        """Price captured calls after the fork's execution deadline has cleared.

        A slow archive or fee oracle cannot turn a mined fork receipt into
        a failed simulation. Use only captured calls because the fork has
        already reverted its snapshot.
        """
        for index, step in enumerate(observation.steps):
            transaction = self.fee_transactions.get(step.transaction_hash)
            if transaction is not None:
                fee = fetch_vault_step_fee(
                    self.upstream,
                    self.chain_id,
                    self.block["number"],
                    transaction,
                    step.gas_used,
                    raw_per_gas=int(step.gas_price_wei) if step.gas_price_wei is not None else None,
                )
                observation.steps[index] = replace(step, reference_fee=fee)

    def _settle(self, manager: VaultDepositManager, ticket: DepositTicket | RedemptionTicket, observation: VaultCostObservation) -> VaultForcedSettlementResult:
        """Advance a queued request and record operator activity outside investor gas.

        :param manager: Active deposit manager on the fork.
        :param ticket: Investor request issued by the measured calls.
        :param observation: Direction receiving the fork settlement evidence.
        :return: Settlement result used to determine whether the investor can claim.
        """
        timestamp_before = self.web3.eth.get_block("latest")["timestamp"]
        settled = manager.force_settle(ticket)
        observation.settlement = {
            "time_advanced_seconds": self.web3.eth.get_block("latest")["timestamp"] - timestamp_before,
            "transaction_hashes": [value.hex() for value in settled.transaction_hashes],
            "synthetic_assets_injected_raw": str(settled.synthetic_assets_injected_raw),
        }
        return settled

    def _deposit(self, manager: VaultDepositManager, observation: VaultCostObservation, amount: Decimal) -> int:
        """Mint shares that the same investor can subsequently redeem.

        Some vaults have a minimum redemption in shares. Use the deposit preview
        to size the round trip, then pass the actual share balance increase to
        the exit path. An adapter may already include the token approval in its
        deposit request, in which case that call supplies the allowance.

        The investor is funded by writing the token's balance storage with
        :func:`~eth_defi.provider.anvil.set_erc20_balance_on_anvil`, reusing
        the storage found for an earlier vault in the same token.

        :param manager: Active vault adapter on the fork.
        :param observation: Entry record receiving fee and transaction evidence.
        :param amount: Representative deposit in decimal denomination tokens.
        :return: Increase in the investor’s share balance in raw units.
        :raise UnsupportedVaultSimulation: If the token cannot be funded
            (``funding_balance_slot_unavailable``) or the funded investor
            cannot transfer it (``denomination_transfer_reverted``).
        """
        vault = manager.vault
        token = vault.denomination_token
        share = vault.share_token
        if share is None:
            raise UnsupportedVaultSimulation("Vault share token is unavailable", unsupported_reason="unsupported_share_token")
        minimum_shares = vault.fetch_minimum_redemption()
        amount = max(amount, vault.fetch_minimum_deposit() or Decimal(0))
        owner = self.owner
        if minimum_shares:
            preview = manager.estimate_deposit(owner, amount)
            if preview and preview < minimum_shares:
                enlarged_amount = amount * minimum_shares / preview
                capacity = manager.get_max_deposit(owner)
                if capacity is None or enlarged_amount <= capacity:
                    amount = enlarged_amount
        raw_amount = token.convert_to_raw(amount)
        if token.convert_to_decimals(raw_amount) < amount:
            raw_amount += 1
        # A minimum set to uint256 max can never be met by a representative
        # funded account. Avoid mutating ERC-20 balances for this closed route.
        if raw_amount >= 2**256 - 1:
            raise UnsupportedVaultSimulation("Deposit minimum is unreachable", unsupported_reason="deposit_minimum_unreachable")
        observation.input_asset = token.address
        observation.input_decimals = token.decimals
        observation.input_raw = str(raw_amount)
        funding_amount = raw_amount + manager.fetch_denomination_balance_reserve(owner)
        if token.fetch_raw_balance_of(owner) < funding_amount:
            try:
                self.balance_storage[token.address_lower] = set_erc20_balance_on_anvil(self.web3, token.address, owner, funding_amount, storage=self.balance_storage.get(token.address_lower))
            except ERC20BalanceSlotNotFound as error:
                raise UnsupportedVaultSimulation("Cannot fund this denomination token on Anvil", unsupported_reason="funding_balance_slot_unavailable") from error
            observation.funding = "anvil_balance_slot"
        if token.fetch_raw_balance_of(owner) < funding_amount:
            raise ValueError("Could not fund the denomination token on Anvil")
        spender = manager.get_deposit_approval_target()
        # A paused or restricted token would fail later inside the deposit
        # with a generic revert. Check the transfer itself so the reason says so.
        # A raw call accepts tokens that return no value, such as USDT.
        try:
            transferred = self.web3.eth.call({"from": owner, "to": token.address, "data": token.contract.encode_abi("transfer", args=[spender, raw_amount])})
        except ContractLogicError as error:
            raise UnsupportedVaultSimulation("The denomination token rejects transfers on the fork", unsupported_reason="denomination_transfer_reverted") from error
        if transferred and not int.from_bytes(transferred, "big"):
            raise UnsupportedVaultSimulation("The denomination token returned false for a transfer on the fork", unsupported_reason="denomination_transfer_reverted")
        shares_before = share.fetch_raw_balance_of(owner)
        request = manager.create_deposit_request(owner, raw_amount=raw_amount)
        has_approval = any(call.fn_name == "approve" and call.address.lower() == token.address_lower and call.args[0].lower() == spender.lower() and call.args[1] >= raw_amount for call in request.funcs)
        if not has_approval:
            self._send(token.contract.functions.approve(spender, raw_amount), observation)
        hashes = [self._send(call, observation) for call in request.funcs]
        if not manager.has_synchronous_deposit():
            ticket = request.parse_deposit_transaction(hashes)
            settled = self._settle(manager, ticket, observation)
            if settled.status_after is AsyncVaultRequestStatus.claimable:
                claim = manager.finish_deposit(ticket)
                if claim is not None:
                    self._send(claim, observation)
            elif not settled.is_terminal_success():
                raise UnsupportedVaultSimulation("Deposit did not reach a claimable or paid state", unsupported_reason="settlement_not_claimable")
        minted = share.fetch_raw_balance_of(owner) - shares_before
        if minted <= 0:
            raise ValueError("Deposit did not mint investor shares")
        observation.output_asset = share.address
        observation.output_decimals = share.decimals
        observation.output_raw = str(minted)
        return minted

    def _advance_exit_clock(self, manager: VaultDepositManager, owner: HexAddress) -> int:
        """Advance the local fork past the manager delay and any share lock.

        :param manager: Active deposit manager on the fork.
        :param owner: Investor whose shares may have a redemption lock.
        :return: Number of seconds advanced on the fork.
        """
        delay = manager.get_simulation_exit_delay_seconds()
        assert delay >= 0
        unlock = manager.vault.fetch_redemption_request_unlock(owner)
        has_unlock = isinstance(unlock, datetime.datetime)
        if not delay and not has_unlock:
            return 0
        current = self.web3.eth.get_block("latest")["timestamp"]
        target = current + delay
        if has_unlock:
            target = max(target, int(unlock.replace(tzinfo=datetime.UTC).timestamp()) + 1)
        if target > current:
            mine(self.web3, timestamp=target)
        return target - current

    def _redeem(self, manager: VaultDepositManager, observation: VaultCostObservation, shares: int, *, batch_payout: bool) -> None:
        """Measure the investor's exit through receipt of the denomination token.

        Settlement may pay the investor directly or make a queued request
        claimable. A claim can then be submitted by the investor or a third party. Only calls submitted by the
        investor contribute to the gas total. Check the investor's final
        balance even when the adapter reports that settlement has finished.

        :param manager: Active vault adapter on the fork.
        :param observation: Exit record receiving fee and transaction evidence.
        :param shares: Raw investor shares to redeem.
        :param batch_payout: Use another fork account to process an Upshift batch.
        """
        vault = manager.vault
        token = vault.denomination_token
        owner = self.owner
        observation.input_asset = vault.share_token.address
        observation.input_decimals = vault.share_token.decimals
        observation.input_raw = str(shares)
        balance_before = token.fetch_raw_balance_of(owner)
        observation.unlock_time_advanced_seconds = self._advance_exit_clock(manager, owner)
        request = manager.create_redemption_request(owner, raw_shares=shares)
        hashes = [self._send(call, observation) for call in request.funcs]
        if not manager.has_synchronous_redemption():
            ticket = request.parse_redeem_transaction(hashes)
            settled = self._settle(manager, ticket, observation)
            if settled.status_after is not AsyncVaultRequestStatus.claimable and not settled.is_terminal_success():
                raise UnsupportedVaultSimulation("Redemption did not reach a claimable or paid state", unsupported_reason="settlement_not_claimable")
            if settled.direct_payout_evidence is not None:
                observation.route = "direct_investor_operator_payout"
            elif batch_payout:
                call = manager.create_batch_redemption_claim(ticket)
                tx_hash = call.transact({"from": self.web3.eth.accounts[1]})
                assert_transaction_success_with_explanation(self.web3, tx_hash, func=call, timeout=30)
                observation.settlement["transaction_hashes"].append(tx_hash.hex())
            else:
                observation.route = "direct_investor_claim"
                claim = manager.finish_redemption(ticket)
                if claim is None:
                    raise ValueError("Missing investor claim for a claimable ticket")
                self._send(claim, observation)
        payout = token.fetch_raw_balance_of(owner) - balance_before
        if payout <= 0:
            raise ValueError("Redemption did not pay the investor")
        observation.output_asset = token.address
        observation.output_decimals = token.decimals
        observation.output_raw = str(payout)

    def simulate(self, candidate: VaultCostCandidate, directions: tuple[str, ...] = DIRECTIONS, amount: Decimal = DEFAULT_AMOUNT, *, batch_payout: bool = False) -> dict[str, VaultCostObservation]:
        """Run deposit setup and measure only the requested directions.

        An exit-only refresh still needs a deposit to acquire shares. Return
        just the requested directions so the scanner keeps the original entry
        measurement. If the exit fails during a round trip, the successful
        entry can still be published. Each worker calls this on its process's
        main thread because the attempt timeout uses a signal. A transport
        failure or failed snapshot restore requires a fresh fork.

        :param candidate: Catalogue identity and adapter features.
        :param directions: Investor directions to include in the result. Exit
            can still need a setup deposit.
        :param amount: Representative deposit in decimal denomination tokens.
        :param batch_payout: Measure an Upshift exit settled by a third party.
        :return: Attempt records indexed by the requested direction.
        :raises ValueError: If the candidate cannot use the current fork.
        """
        if not self.usable or candidate.chain_id != self.chain_id:
            raise ValueError("Simulation requires a healthy fork on the candidate chain")
        observations = {
            direction: VaultCostObservation(
                direction,
                "third_party_batch" if batch_payout and direction == "exit" else "direct_investor",
                native_datetime_utc_now().isoformat() + "Z",
                self.block["number"],
                self.block["hash"].hex(),
                gas_price_basis=self.gas_price_basis,
            )
            for direction in DIRECTIONS
        }
        if reason := candidate.low_tvl_reason:
            for observation in observations.values():
                observation.status = VaultCostStatus.too_small_tvl
                observation.reason = reason
            return {direction: observations[direction] for direction in directions}
        self.fee_transactions = {}
        previous_alarm = signal.signal(signal.SIGALRM, _attempt_timeout)
        snapshot_id = None
        stage = "entry"
        previous_timer = signal.alarm(120)
        try:
            snapshot_id = snapshot(self.web3)
            features = {ERC4626Feature(value) for value in candidate.features} if candidate.features else detect_vault_features(self.web3, candidate.address, verbose=False)
            if get_cost_simulation_adapter(candidate.protocol, features) is None:
                detected_slug = slugify_protocol(get_vault_protocol_name(features))
                adapter = get_vault_class(features)
                logger.info("Vault %s published as %s, detected as %s with adapter %s", candidate.vault_id, candidate.protocol, detected_slug, adapter.__name__ if adapter else None)
                raise UnsupportedVaultSimulation("Published protocol and detected adapter disagree", unsupported_reason="protocol_attribution_mismatch")
            vault = create_vault_instance(self.web3, candidate.address, features=features, default_block_identifier="latest")
            assert vault is not None
            capability = vault.get_deposit_manager_capability()
            if capability is None or not capability.can_deposit:
                reason = capability.deposit_unsupported_reason if capability else None
                raise UnsupportedVaultSimulation("Vault adapter does not support deposits", unsupported_reason=reason or "deposit_unsupported")
            if capability.deposit_flow == "asynchronous" and capability.supports_anvil_settlement is False:
                raise UnsupportedVaultSimulation("Deposit cannot settle on Anvil", unsupported_reason=capability.anvil_settlement_unsupported_reason)
            denomination = vault.denomination_token
            if denomination is None or not denomination.is_stablecoin_like():
                raise UnsupportedVaultSimulation("Current denomination is outside the stablecoin simulation scope", unsupported_reason="unsupported_denomination")
            manager = vault.get_simulation_deposit_manager()
            for observation in observations.values():
                observation.adapter = type(manager).__name__
            if batch_payout and ("third_party_batch" not in vault.cost_simulation_routes or manager.has_synchronous_redemption()):
                raise ValueError("Third-party batch requires a supported queued exit")
            shares = self._deposit(manager, observations["entry"], amount)
            observations["entry"].status = VaultCostStatus.success
            stage = "exit"
            if "exit" in directions:
                if not capability.can_redeem:
                    raise UnsupportedVaultSimulation("Vault adapter does not support redemption", unsupported_reason=capability.redemption_unsupported_reason or "redemption_unsupported")
                if capability.redemption_flow == "asynchronous" and capability.supports_anvil_settlement is False:
                    raise UnsupportedVaultSimulation("Redemption cannot settle on Anvil", unsupported_reason=capability.anvil_settlement_unsupported_reason)
                self._redeem(manager, observations["exit"], shares, batch_payout=batch_payout)
                observations["exit"].status = VaultCostStatus.success
        except (
            *VAULT_COST_FORK_ERRORS,
            CannotParseRedemptionTransaction,
            TransactionAssertionError,
            VaultFlowError,
            TokenDetailError,
            Web3Exception,
            OSError,
            RuntimeError,
            ValueError,
            DecimalException,
        ) as error:
            if isinstance(error, VaultRequestInvariantViolation):
                # The chain scheduler must stop when a request cannot be
                # attributed to the investor's ticket.
                raise
            # Web3 can wrap a failed Anvil read as an ABI decode error.
            self.usable = not (isinstance(error, VAULT_COST_FORK_ERRORS) or isinstance(error.__cause__, VAULT_COST_FORK_ERRORS) or (isinstance(error, BadFunctionCallOutput) and isinstance(error.__context__, ProbablyNodeHasNoBlock)))
            failed = observations[stage]
            failed.status, failed.reason = classify_vault_cost_error(error)
            logger.debug("Vault %s %s simulation ended with %s\n%s", candidate.vault_id, stage, failed.status, redact_rpc_urls(traceback.format_exc()))
            if stage == "entry":
                # Exit-only retries discard the setup entry observation. Keep a
                # valuation refusal on the returned row so the catalogue can
                # still detect DeTrade's deposit closure during such a retry.
                observations["exit"].status = failed.status if failed.status is VaultCostStatus.deposit_closed_when_underwater else VaultCostStatus.not_supported
                observations["exit"].reason = f"The exit setup deposit failed. {failed.reason}"
                observations["exit"].blocked_by_entry = True
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous_alarm)
            if previous_timer:
                signal.alarm(previous_timer)
            try:
                # A wedged provider may also stall a revert. Its worker
                # discards the whole fork before retrying this vault.
                self.usable = self.usable and snapshot_id is not None and revert(self.web3, snapshot_id) is True
            except (*VAULT_COST_FORK_ERRORS, Web3Exception, OSError, RuntimeError, ValueError):
                self.usable = False
                logger.warning("Vault cost fork could not restore its snapshot")
        for direction in directions:
            if observations[direction].status == VaultCostStatus.success:
                self._price_steps(observations[direction])
        self.fee_transactions.clear()
        return {direction: observations[direction] for direction in directions}


def _attempt_timeout(_signum: int, _frame: FrameType | None) -> None:
    """Interrupt a blocked call so the worker can discard its Anvil fork."""
    message = "Vault cost simulation exceeded its attempt budget"
    raise VaultCostAttemptTimeout(message)
