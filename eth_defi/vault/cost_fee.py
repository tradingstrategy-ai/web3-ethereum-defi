"""Price investor calls using the source chain's network fee rules."""

from dataclasses import dataclass

import rlp
from eth_typing import BlockIdentifier
from hexbytes import HexBytes
from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import Web3Exception
from web3.types import TxData, TxParams

from eth_defi.abi import get_deployed_contract
from eth_defi.chain import CHAIN_GAS_TOKEN_TICKERS

#: Chains with explicit receipt or posting rules below.
ARBITRUM_ONE = 42161
AVALANCHE_C_CHAIN = 43114
EIP_1559_TRANSACTION = 2

#: Chain-native quotes accepted when every leg executes on the source node.
#: Some chains, including Monad, have no verified Anvil receipt fallback.
#: Arbitrum's native estimate includes posting.
SOURCE_GAS_CHAINS = frozenset((1, 56, 100, 137, 143, 146, 999, 42161, 43114, 80094))

#: Standard OP Stack fee oracles. Keep custom fee markets out of this set.
OP_STACK_FEE_CHAINS = frozenset((10, 130, 480, 957, 1868, 8453, 34443, 43111, 57073, 7777777))

#: OP Stack Gas Price Oracle predeploy.
OP_STACK_GAS_PRICE_ORACLE = "0x420000000000000000000000000000000000000F"

#: Virtual off-chain interface used for Arbitrum parent-chain posting quotes.
ARBITRUM_NODE_INTERFACE = "0x00000000000000000000000000000000000000C8"

#: Avalanche mainnet activation of ACP-194, which added a gas limit charge.
#: https://build.avax.network/docs/primary-network/helicon-upgrade
AVALANCHE_HELICON_BLOCK = 95_921_105


@dataclass(frozen=True, slots=True)
class VaultGasEstimate:
    """Gas units and signing limit for one wrapped investor transaction."""

    #: Source node estimate, in gas units.
    estimated_gas: int
    #: Signing limit after adding the requested buffer, in gas units.
    gas_limit: int


def fetch_vault_gas_estimate(
    web3: Web3,
    transaction: TxParams,
    *,
    transaction_gas_cap: int,
    block_identifier: BlockIdentifier = "latest",
    headroom_bps: int = 2_000,
) -> VaultGasEstimate:
    """Estimate the actual wrapped investor transaction before signing.

    Call after prerequisites such as permits, approvals or batch settlement
    have reached the estimating node. Supply the actual sender, target,
    calldata and value so the simulation includes custody and GuardV0.
    The signing cap comes from the caller's chain and sender fee market.

    :param web3: Node holding the transaction's prerequisite state.
    :param transaction: Unsigned outer transaction, including sender and value.
        An existing gas limit is ignored during estimation.
    :param transaction_gas_cap: Maximum admissible limit for this sender and chain.
    :param block_identifier: Block containing the prerequisite state.
    :param headroom_bps: Add this many basis points to the estimate, rounded up.
    :return: Raw estimate and buffered signing limit, in gas units.
    :raise ValueError: If the cap or buffer is invalid or the buffered limit does not fit.
    :raise Web3Exception: If the node cannot estimate the call.
    """
    if transaction_gas_cap <= 0 or headroom_bps < 0:
        message = "Invalid vault transaction gas cap or headroom"
        raise ValueError(message)
    request = transaction.copy()
    request.pop("gas", None)
    estimated = web3.eth.estimate_gas(request, block_identifier=block_identifier)
    limit = (estimated * (10_000 + headroom_bps) + 9_999) // 10_000
    if limit > transaction_gas_cap:
        raise ValueError(f"Buffered vault gas {limit:,} exceeds the transaction cap {transaction_gas_cap:,}")
    return VaultGasEstimate(estimated, limit)


@dataclass(frozen=True, slots=True)
class VaultStepFee:
    """Reference fee for one call in the fee asset's smallest units."""

    #: Source-node estimate in gas units, when the call can execute there.
    source_gas: int | None = None
    #: Complete native total, with extra components included once.
    total_raw: int | None = None
    #: Whether the execution input came from a source estimate or fork receipt.
    basis: str | None = None
    #: Missing evidence or upstream error type, without provider credentials.
    reason: str | None = None


def _unsigned_op_transaction(transaction: TxData, chain_id: int, gas: int) -> bytes:
    """Encode the unsigned transaction consumed by the OP Stack fee oracle.

    The fork submitter uses legacy and EIP-1559 envelopes without access
    lists. The oracle accounts for signature overhead itself.

    :param transaction: Transaction fields preserved in the fork receipt path.
    :param chain_id: Fee chain included in replay-protected envelopes.
    :param gas: Proposed gas limit in the envelope.
    :return: Unsigned RLP envelope including the type byte where applicable.
    """
    fields = [gas, HexBytes(transaction["to"]), transaction["value"], HexBytes(transaction["input"])]
    if transaction["type"] == EIP_1559_TRANSACTION and not transaction.get("accessList"):
        return b"\x02" + rlp.encode(
            [
                chain_id,
                transaction["nonce"],
                transaction["maxPriorityFeePerGas"],
                transaction["maxFeePerGas"],
                *fields,
                [],
            ]
        )
    if transaction["type"] == 0:
        return rlp.encode([transaction["nonce"], transaction["gasPrice"], *fields, chain_id, 0, 0])
    message = "Unsupported OP Stack fee transaction envelope"
    raise ValueError(message)


def receipt_gas_units(chain_id: int, block: int, gas_used: int, gas_limit: int) -> int:
    """Apply the chain's receipt billing rule to known execution gas.

    :param chain_id: Fee chain.
    :param block: Source block number that determines the active fork rules.
    :param gas_used: Measured execution gas.
    :param gas_limit: Submitted gas limit.
    :return: Chargeable execution units, excluding separate rollup fees.
    """
    if chain_id == AVALANCHE_C_CHAIN and block >= AVALANCHE_HELICON_BLOCK:
        return max(gas_used, (gas_limit + 1) // 2)
    return gas_used


def _source_estimate_failure(error: Exception) -> str:
    """Keep useful RPC failure categories without publishing provider details."""
    payload = error.args[0] if error.args else ""
    message = str(payload.get("message", "") if isinstance(payload, dict) else payload).lower()
    for markers, reason in (
        (("insufficient funds", "insufficient balance"), "source_sender_balance_insufficient"),
        (("execution reverted", "transaction reverted"), "source_call_reverted"),
        (("missing trie", "missing state", "historical state", "header not found"), "source_block_state_unavailable"),
        (("method not found", "unsupported block", "too many arguments"), "source_estimate_rpc_unsupported"),
    ):
        if any(marker in message for marker in markers):
            return reason
    return f"source_estimate_{type(error).__name__}"


def fetch_vault_step_fee(
    upstream: Web3,
    chain_id: int,
    block: int,
    transaction: TxData,
    gas_used: int,
    *,
    raw_per_gas: int | None,
) -> VaultStepFee:
    """Estimate a forked investor call with real source-chain state.

    :py:meth:`eth_defi.vault.cost_simulation.VaultCostSimulator._send` supplies
    the exact call from the fork. The upstream node may lack the share balance
    or approval created by preceding fork steps. Receipt-based references use
    the chain's billing rule and the source posting quote where applicable.
    A Monad RPC supplies the native opcode pricing. Standard Anvil receipts
    cannot establish a Monad fee.

    :param upstream: Read-only connection to the source chain.
    :param chain_id: Chain on which the investor pays.
    :param block: Source block number used by the fork.
    :param transaction: Actual fork transaction with sender, input and value.
    :param gas_used: Gas consumed according to the fork receipt.
    :param raw_per_gas: Reference network price in raw units per unit of gas.
    :return: Complete fee when supported, along with source estimation evidence.
    """
    request: TxParams = {
        "from": transaction["from"],
        "to": transaction["to"],
        "data": transaction["input"],
        "value": transaction["value"],
    }
    source_gas = reason = None
    try:
        source_gas = upstream.eth.estimate_gas(request, block_identifier=block)
    except (Web3Exception, RequestException, OSError, ValueError) as exc:
        reason = _source_estimate_failure(exc)

    if chain_id not in CHAIN_GAS_TOKEN_TICKERS or chain_id not in SOURCE_GAS_CHAINS | OP_STACK_FEE_CHAINS:
        return VaultStepFee(source_gas, reason="fee_model_unverified")
    if raw_per_gas is None:
        return VaultStepFee(source_gas, reason="reference_gas_price_unavailable")

    if source_gas is None:
        if chain_id not in {1, 999, ARBITRUM_ONE, AVALANCHE_C_CHAIN} and chain_id not in OP_STACK_FEE_CHAINS:
            return VaultStepFee(reason=reason)
        units = receipt_gas_units(chain_id, block, gas_used, transaction["gas"])
        basis = "fork_receipt"
    else:
        # A proposed allowance uses its full native estimate as a ceiling.
        # This covers limit billing on Monad and the minimum billed gas on
        # Avalanche. The value is not a prediction of the receipt's gasUsed.
        units = source_gas
        if chain_id == AVALANCHE_C_CHAIN:
            units = receipt_gas_units(chain_id, block, units, transaction["gas"])
        basis = "source_estimate"
    total = units * raw_per_gas

    if chain_id == ARBITRUM_ONE and source_gas is None:
        # The posting-only call does not execute the deposit or require
        # fork-created shares. Its gas units are expressed in the base fee
        # returned by the oracle. Execution gas is still a fork reference.
        try:
            oracle = get_deployed_contract(upstream, "arbitrum/NodeInterface.json", ARBITRUM_NODE_INTERFACE, register_for_tracing=False)
            posting_units, base_fee, _ = oracle.functions.gasEstimateL1Component(
                transaction["to"],
                False,
                transaction["input"],
            ).call({"from": transaction["from"]}, block_identifier=block)
        except (Web3Exception, RequestException, OSError, ValueError) as exc:
            return VaultStepFee(reason=f"arbitrum_posting_fee_{type(exc).__name__}")
        total += posting_units * base_fee
        basis = "fork_receipt_with_source_posting"

    if chain_id in OP_STACK_FEE_CHAINS:
        try:
            oracle = get_deployed_contract(upstream, "optimism/GasPriceOracle.json", OP_STACK_GAS_PRICE_ORACLE, register_for_tracing=False)
            unsigned_tx = _unsigned_op_transaction(transaction, chain_id, source_gas or transaction["gas"])
            total += oracle.functions.getL1Fee(unsigned_tx).call(block_identifier=block)
            total += oracle.functions.getOperatorFee(units).call(block_identifier=block)
        except (Web3Exception, RequestException, OSError, ValueError) as exc:
            return VaultStepFee(source_gas, reason=f"op_stack_fee_{type(exc).__name__}")
    return VaultStepFee(source_gas, total, basis, reason)


def has_reference_fee_evidence(observation: dict) -> bool:
    """Identify observations produced by the reference estimator.

    The first additive exports only included the field on complete routes.
    A saved per-step pricing result identifies incomplete exports from that
    revision as well.
    """
    return "fee_estimate" in observation or any(step.get("reference_fee") is not None for step in observation.get("steps", ()))


def complete_reference_totals(observation: dict) -> list[dict]:
    """Return all native components of a complete directional estimate.

    Legacy receipts retain their original meaning. Once the source estimator
    explicitly reports a missing component, its legacy total must not count
    as complete.
    """
    if observation["status"] != "success":
        return []
    if has_reference_fee_evidence(observation):
        estimate = observation.get("fee_estimate")
        totals = estimate["totals"] if estimate else []
    else:
        totals = observation.get("totals", [])
    if all(isinstance(raw := total.get("total_cost_raw"), str) and raw.isascii() and raw.isdecimal() for total in totals):
        return totals
    return []


def retain_complete_reference_fee(previous: dict | None, latest: dict) -> bool:
    """Keep the previous fee when the same route executes but cannot be priced."""
    return bool(previous and previous.get("route") == latest.get("route") and complete_reference_totals(previous) and not complete_reference_totals(latest))
