"""Read-only deposit admission for a guarded vault, checked before any transaction exists.

A strategy decides which vaults receive new capital long before a transaction
is built. Two kinds of refusal can still stop that deposit later:

- The vault's own deposit manager refuses the request: the vault is paused or
  closed, the depositor allow-list excludes the custody account, capacity is
  exhausted, the account already has a request in flight, or the deployment is
  not supported. Execution discovers these when
  :py:meth:`~eth_defi.vault.deposit_redeem.VaultDepositManager.create_deposit_request`
  raises a typed :py:class:`~eth_defi.vault.deposit_redeem.VaultFlowUnavailable`.
- The custody account's guard refuses the calls. A Lagoon Safe trades through
  ``TradingStrategyModuleV0``, which inherits ``GuardV0Base``. The module only
  permits calls to targets, spenders and selectors its owner has whitelisted.
  A vault that entered the strategy's universe after the module was deployed
  reverts with ``Approve address not allowed`` or ``Target not allowed``.

This module answers both questions without signing or sending anything:

- :py:func:`fetch_venue_deposit_preflight` runs the same manager preflight that
  execution runs and classifies the outcome by exception type and the
  adapter's stable ``preflight_result`` code, never by protocol name.
- :py:func:`fetch_guard_deposit_admission` static-calls the guard's
  ``validateCall()`` view for every call execution would send, in order.
  ``validateCall()`` runs the same pre-call policy the module runs before it
  executes through the Safe, including the specialised Atoma, Upshift and
  T3tris payload rules, so the answer comes from the deployed Solidity rather
  than from a re-implementation of its whitelist.
- :py:func:`assemble_deposit_calls` is the single rule for which calls a
  deposit sends. The executor's vault router uses it to build transactions, so
  the calls validated here are the calls it signs.

Limits: a passing check does not prove that the module is enabled on the Safe,
that balances or gas suffice, that state stays the same until execution, or
that the module's post-call checks pass. All reads use the provider's latest
state, so the venue and guard answers may come from adjacent blocks.
"""

import datetime
import enum
import logging
import re
from dataclasses import dataclass
from decimal import Decimal

from eth_abi import decode as abi_decode
from eth_typing import BlockNumber, HexAddress
from hexbytes import HexBytes
from requests.exceptions import RequestException
from web3.contract import Contract
from web3.contract.contract import ContractFunction
from web3.exceptions import Web3Exception

from eth_defi.middleware import ProbablyNodeHasNoBlock
from eth_defi.simple_vault.transact import encode_simple_vault_transaction
from eth_defi.vault.base import VaultBase
from eth_defi.vault.deposit_redeem import (
    DepositRequest,
    GuardV0ValidationCall,
    VaultDepositManager,
    VaultFlowUnavailable,
    WhitelistingRequired,
    extract_revert_data,
)
from eth_defi.vault.exception import UnsupportedVaultProtocol

logger = logging.getLogger(__name__)


#: Solidity ``Error(string)`` selector used by ``require`` and ``revert`` with a reason.
SOLIDITY_ERROR_SELECTOR = HexBytes("0x08c379a0")


#: Exceptions a read can raise without indicating a programming error.
#:
#: ``ValueError`` covers :py:class:`eth_defi.provider.fallback.ExtraValueError`,
#: which the fallback provider raises with the node's revert message.
#: :py:class:`eth_defi.middleware.ProbablyNodeHasNoBlock` is the fallback
#: provider's give-up after repeated empty responses.
READ_FAILURE_EXCEPTIONS = (Web3Exception, ValueError, RequestException, TimeoutError, ProbablyNodeHasNoBlock)


class DepositRefusalKind(str, enum.Enum):
    """Why a vault's deposit manager would refuse a deposit request.

    Values are persisted by consumers in decision evidence, so they are stable
    snake_case strings.
    """

    #: The vault applies a depositor allow-list that provably excludes the owner.
    whitelisting_required = "whitelisting_required"

    #: The protocol has paused deposits.
    paused = "paused"

    #: Deposits are closed, for a window or permanently.
    closed = "closed"

    #: The requested amount exceeds the vault's current deposit capacity.
    capacity_limited = "capacity_limited"

    #: The requested amount is below the vault's minimum.
    below_minimum = "below_minimum"

    #: The protocol rejected this owner for a reason other than an allow-list.
    admission_rejected = "admission_rejected"

    #: The owner already has a request that must settle or be reconciled first.
    request_pending = "request_pending"

    #: The adapter does not support this deployment or flow.
    unsupported = "unsupported"

    #: The adapter refused without a narrower stable reason.
    unavailable = "unavailable"

    #: The vault state could not be read.
    unknown = "unknown"


#: Map each adapter ``preflight_result`` code raised for deposits to its refusal kind.
#:
#: The tuple's second item says whether the verdict depends on the submitted
#: amount. A caller probing with a placeholder amount must not treat an
#: amount-dependent refusal as final. Codes missing here are classified as
#: :py:attr:`DepositRefusalKind.unavailable`; ``tests/vault/test_deposit_admission.py``
#: checks that every deposit-direction code raised under ``eth_defi`` is listed.
DEPOSIT_PREFLIGHT_REFUSALS: dict[str, tuple[DepositRefusalKind, bool]] = {
    "deposit_paused": (DepositRefusalKind.paused, False),
    "deposit_closed": (DepositRefusalKind.closed, False),
    "deposit_capacity_limited": (DepositRefusalKind.capacity_limited, True),
    # Atoma's code for an amount above ``maxDeposit(owner)``.
    "deposit_capacity": (DepositRefusalKind.capacity_limited, True),
    "below_minimum": (DepositRefusalKind.below_minimum, True),
    "deposit_admission_rejected": (DepositRefusalKind.admission_rejected, False),
    "request_reconciliation_required": (DepositRefusalKind.request_pending, False),
    # T3tris refuses a second deposit request while one is open.
    "request_in_progress": (DepositRefusalKind.request_pending, False),
    "unsupported_implementation": (DepositRefusalKind.unsupported, False),
    # T3tris open-mode vaults use a synchronous flow the adapter does not support.
    "synchronous_mode_unsupported": (DepositRefusalKind.unsupported, False),
    "deposit_unavailable": (DepositRefusalKind.unavailable, False),
    # Raised only when the caller asks for a balance check.
    "insufficient_assets": (DepositRefusalKind.unavailable, True),
}


#: Guard revert reasons that mean the module's policy refuses a deposit call.
#:
#: Reasons come from ``contracts/guard/src/GuardV0Base.sol`` and its linked
#: ``lib/ERC4626Lib.sol``; a test checks that each string still exists there.
#: A revert whose reason is not listed is reported as unknown rather than
#: denied, because it may come from the target contract or the node.
GUARD_DEPOSIT_DENIAL_REASONS: frozenset[str] = frozenset(
    {
        "Sender not allowed",
        "Target not allowed",
        "Selector not allowed",
        "Approve address not allowed",
        "Token not allowed",
        "Receiver not whitelisted",
        "Owner not whitelisted",
        "ERC4626Lib not linked",
        "Invalid Atoma payload",
        "T3tris unsafe",
        "Unknown function selector",
    }
)


@dataclass(frozen=True, slots=True)
class DepositCall:
    """One call a deposit sends, in execution order.

    :py:meth:`tradeexecutor.ethereum.vault.vault_routing.VaultRouting.prepare_vault_flow`
    wraps these in its planned-call records; :py:func:`fetch_guard_deposit_admission`
    validates the same list.
    """

    #: Bound call the custody account makes.
    function: ContractFunction

    #: ``True`` for the denomination-token approval this module inserted.
    is_input_approval: bool

    #: Index into the manager request's ``funcs``; ``None`` for the inserted approval.
    request_ordinal: int | None


def assemble_deposit_calls(
    vault: VaultBase,
    manager: VaultDepositManager,
    request: DepositRequest,
    amount: Decimal,
) -> list[DepositCall]:
    """Build the ordered calls a deposit sends.

    Most deposit managers expect the custody account to have approved the
    denomination token beforehand, so execution inserts that approval. A few
    managers include their own approval in ``request.funcs``; adding another
    would change the call sequence and its persisted ordinals. This function
    holds that rule once so execution and guard validation cannot drift.

    Callers:

    - :py:meth:`tradeexecutor.ethereum.vault.vault_routing.VaultRouting.prepare_vault_flow`
      signs exactly these calls.
    - :py:func:`fetch_guard_deposit_admission` validates exactly these calls.

    :param vault:
        Vault receiving the deposit.
    :param manager:
        The vault's deposit manager, which supplies the approval spender.
    :param request:
        Request the manager built for this deposit.
    :param amount:
        Deposit in human-readable denomination-token units, used for the
        inserted approval.
    :return:
        The approval, when needed, followed by every manager call in its
        original order.
    """
    approval_target = manager.get_deposit_approval_target()
    deposit_token = vault.denomination_token
    has_input_approval = any(function.fn_name == "approve" and function.address.lower() == deposit_token.address_lower and function.args[0].lower() == approval_target.lower() and int(function.args[1]) >= request.raw_amount for function in request.funcs)
    calls = []
    if not has_input_approval:
        calls.append(
            DepositCall(
                function=deposit_token.approve(approval_target, amount),
                is_input_approval=True,
                request_ordinal=None,
            )
        )
    calls.extend(DepositCall(function=function, is_input_approval=False, request_ordinal=ordinal) for ordinal, function in enumerate(request.funcs))
    return calls


@dataclass(frozen=True, slots=True)
class VenueDepositPreflight:
    """Outcome of running the vault's own deposit preflight.

    ``refusal`` is ``None`` when the manager built a request. Amounts are raw
    denomination-token units as reported by the adapter.
    """

    #: Why the manager refused, or ``None`` when it built a request.
    refusal: DepositRefusalKind | None

    #: Whether the refusal depends on the submitted amount.
    amount_dependent: bool

    #: The adapter's stable code, e.g. ``deposit_paused``, kept verbatim.
    preflight_result: str | None

    #: Adapter or reader message explaining the outcome.
    message: str | None

    #: Amount the preflight was run with, in raw denomination-token units.
    requested_raw_amount: int | None

    #: Capacity reported by the adapter, in raw denomination-token units.
    available_raw_amount: int | None

    #: Minimum reported by the adapter, in raw denomination-token units.
    minimum_raw_amount: int | None

    #: Naive UTC time a closed window next opens, when the adapter knows it.
    next_open: datetime.datetime | None

    #: The built request; ``None`` after a refusal.
    request: DepositRequest | None


def classify_deposit_preflight_failure(error: BaseException) -> tuple[DepositRefusalKind, bool]:
    """Classify a deposit preflight exception without inspecting protocol names.

    Called by :py:func:`fetch_venue_deposit_preflight`. Kept separate so the
    classification can be tested against the exception types adapters raise.

    :param error:
        Exception raised by ``create_deposit_request()``.
    :return:
        Refusal kind and whether it depends on the submitted amount.
    """
    if isinstance(error, WhitelistingRequired):
        return DepositRefusalKind.whitelisting_required, False
    if isinstance(error, (UnsupportedVaultProtocol, NotImplementedError)):
        return DepositRefusalKind.unsupported, False
    if isinstance(error, VaultFlowUnavailable):
        mapped = DEPOSIT_PREFLIGHT_REFUSALS.get(error.preflight_result or "")
        return mapped if mapped is not None else (DepositRefusalKind.unavailable, False)
    return DepositRefusalKind.unknown, False


def fetch_venue_deposit_preflight(
    vault: VaultBase,
    owner: HexAddress,
    amount: Decimal,
) -> VenueDepositPreflight:
    """Run the vault's deposit preflight for an owner and amount.

    Calls ``create_deposit_request()`` with the arguments execution uses, so
    closure and capacity checks stay enabled and only the owner's current
    token balance is skipped: the deposit may be funded later in the same
    cycle. Nothing is signed or sent.

    :param vault:
        Vault receiving the deposit.
    :param owner:
        Custody account that will own the shares, e.g. the Lagoon Safe.
    :param amount:
        Deposit in human-readable denomination-token units.
    :return:
        The built request, or the classified refusal. A read failure returns
        :py:attr:`DepositRefusalKind.unknown` rather than raising.
    """
    manager = vault.get_deposit_manager()
    raw_amount = vault.denomination_token.convert_to_raw(amount)
    try:
        request = manager.create_deposit_request(owner=owner, amount=amount, check_enough_token=False)
    except (VaultFlowUnavailable, UnsupportedVaultProtocol, NotImplementedError, *READ_FAILURE_EXCEPTIONS) as error:
        kind, amount_dependent = classify_deposit_preflight_failure(error)
        if kind is DepositRefusalKind.unknown:
            logger.warning("Deposit preflight read failed for vault %s on chain %s: %s", vault.address, vault.chain_id, error)
        return VenueDepositPreflight(
            refusal=kind,
            amount_dependent=amount_dependent,
            preflight_result=getattr(error, "preflight_result", None),
            message=str(error),
            requested_raw_amount=getattr(error, "requested_raw_amount", None) or raw_amount,
            available_raw_amount=getattr(error, "available_raw_amount", None),
            minimum_raw_amount=getattr(error, "minimum_raw_amount", None),
            next_open=getattr(error, "next_open", None),
            request=None,
        )
    return VenueDepositPreflight(
        refusal=None,
        amount_dependent=False,
        preflight_result=None,
        message=None,
        requested_raw_amount=request.raw_amount,
        available_raw_amount=None,
        minimum_raw_amount=None,
        next_open=None,
        request=request,
    )


class GuardAdmissionOutcome(str, enum.Enum):
    """Whether the guard's pre-call policy accepts the deposit calls."""

    #: Every validated call passed.
    allowed = "allowed"

    #: The guard reverted with a recognised permission reason.
    denied = "denied"

    #: The guard could not be read, or reverted with an unrecognised reason.
    unknown = "unknown"


class GuardEvidenceScope(str, enum.Enum):
    """How much of the deposit's call sequence was validated."""

    #: The full planned call sequence was validated.
    complete = "complete"

    #: Only the denomination-token approval could be validated, because the
    #: deposit manager did not build a request.
    partial = "partial"


@dataclass(frozen=True, slots=True)
class GuardDepositAdmission:
    """Guard policy verdict for a deposit's calls, read at the chain head."""

    #: Overall verdict.
    outcome: GuardAdmissionOutcome

    #: Whether the full call sequence or only the approval was validated.
    scope: GuardEvidenceScope

    #: Guard contract asked, e.g. the ``TradingStrategyModuleV0`` address.
    guard_address: HexAddress

    #: Account the guard validates as the caller, e.g. the asset-manager hot wallet.
    sender: HexAddress

    #: Custody account that would own the shares.
    owner: HexAddress

    #: Vault receiving the deposit.
    vault_address: HexAddress

    #: Calls the guard accepted, in execution order.
    validated_calls: tuple[GuardV0ValidationCall, ...]

    #: The first call the guard refused, if any.
    denied_call: GuardV0ValidationCall | None

    #: Revert reason or read failure, e.g. ``Approve address not allowed``.
    reason: str | None

    #: Chain head observed before the guard reads. The reads themselves use
    #: ``latest`` and may span later blocks; see :py:func:`fetch_guard_deposit_admission`.
    block_number: BlockNumber


def extract_guard_revert_reason(error: BaseException) -> str | None:
    """Return a recognised guard permission reason from a failed ``validateCall()``.

    Decodes Solidity ``Error(string)`` revert data when the provider exposes it
    and otherwise matches the node's ``execution reverted: <reason>`` message
    exactly. Called by :py:func:`fetch_guard_deposit_admission`.

    :param error:
        Exception raised by the static call.
    :return:
        A member of :py:data:`GUARD_DEPOSIT_DENIAL_REASONS`, or ``None`` when
        the failure is not a recognised permission denial.
    """
    revert_data = extract_revert_data(error)
    if revert_data is not None and revert_data[:4] == SOLIDITY_ERROR_SELECTOR:
        try:
            (reason,) = abi_decode(["string"], bytes(revert_data[4:]))
        except (ValueError, TypeError):
            reason = None
        if reason in GUARD_DEPOSIT_DENIAL_REASONS:
            return reason
    # The reason must end where the node's message or its quoting ends, so a
    # longer reason that merely starts with a known one does not match.
    message = str(error)
    for reason in GUARD_DEPOSIT_DENIAL_REASONS:
        if message.strip() == reason or re.search(rf"execution reverted: {re.escape(reason)}(?![\w ])", message):
            return reason
    return None


def _encode_validation_call(function: ContractFunction) -> GuardV0ValidationCall:
    """Encode one bound call in the form ``validateCall()`` expects."""
    target, calldata = encode_simple_vault_transaction(function)
    return GuardV0ValidationCall(target=target, calldata=calldata, selector=HexBytes(calldata)[:4])


def fetch_guard_deposit_admission(
    vault: VaultBase,
    guard: Contract,
    *,
    sender: HexAddress,
    owner: HexAddress,
    amount: Decimal,
    request: DepositRequest | None,
) -> GuardDepositAdmission:
    """Ask the guard whether it would accept a deposit's calls.

    The guard's ``validateCall()`` returns nothing on success, and a call to
    an address without code also returns nothing, so the guard's code is
    checked first. The calls use the provider's latest block rather than the
    recorded one: the fallback provider treats an empty ``eth_call`` result at
    an explicit block as a node missing state and fails over, which would turn
    every successful validation into a retry loop. ``block_number`` is the
    head read before the calls.

    With a built request, every call from :py:func:`assemble_deposit_calls` is
    validated in order and the result is :py:attr:`GuardEvidenceScope.complete`.
    Without one, only the denomination-token approval is validated and the
    result is :py:attr:`GuardEvidenceScope.partial`. That still identifies a
    vault the guard has never registered.

    Called by :py:func:`fetch_deposit_admission`.

    :param vault:
        Vault receiving the deposit.
    :param guard:
        Contract exposing ``GuardV0Base.validateCall()``, e.g. a Lagoon
        ``TradingStrategyModuleV0``.
    :param sender:
        Account the guard validates as caller: the module's asset manager.
    :param owner:
        Custody account that would own the shares.
    :param amount:
        Deposit in human-readable denomination-token units.
    :param request:
        Request built by :py:func:`fetch_venue_deposit_preflight`, or ``None``.
    :return:
        Guard verdict. Read failures and unrecognised reverts return
        :py:attr:`GuardAdmissionOutcome.unknown` rather than raising.
    """
    web3 = vault.web3
    manager = vault.get_deposit_manager()
    if request is not None:
        functions = [call.function for call in assemble_deposit_calls(vault, manager, request, amount)]
        scope = GuardEvidenceScope.complete
    else:
        functions = [vault.denomination_token.approve(manager.get_deposit_approval_target(), amount)]
        scope = GuardEvidenceScope.partial

    def result(outcome: GuardAdmissionOutcome, validated: list[GuardV0ValidationCall], denied: GuardV0ValidationCall | None, reason: str | None, block_number: BlockNumber) -> GuardDepositAdmission:
        return GuardDepositAdmission(
            outcome=outcome,
            scope=scope,
            guard_address=guard.address,
            sender=sender,
            owner=owner,
            vault_address=vault.address,
            validated_calls=tuple(validated),
            denied_call=denied,
            reason=reason,
            block_number=block_number,
        )

    try:
        block_number = web3.eth.block_number
        code = web3.eth.get_code(guard.address)
    except READ_FAILURE_EXCEPTIONS as error:
        logger.warning("Could not read guard %s on chain %s: %s", guard.address, vault.chain_id, error)
        return result(GuardAdmissionOutcome.unknown, [], None, f"Guard read failed: {error}", BlockNumber(0))

    if not code:
        return result(GuardAdmissionOutcome.unknown, [], None, f"Guard {guard.address} has no code on chain {vault.chain_id}", block_number)

    validated: list[GuardV0ValidationCall] = []
    for function in functions:
        call = _encode_validation_call(function)
        try:
            guard.functions.validateCall(sender, call.target, call.calldata).call()
        except READ_FAILURE_EXCEPTIONS as error:
            reason = extract_guard_revert_reason(error)
            if reason is not None:
                return result(GuardAdmissionOutcome.denied, validated, call, reason, block_number)
            logger.warning("Guard %s validateCall() failed without a recognised reason for vault %s: %s", guard.address, vault.address, error)
            return result(GuardAdmissionOutcome.unknown, validated, call, f"Unrecognised guard failure: {error}", block_number)
        validated.append(call)

    return result(GuardAdmissionOutcome.allowed, validated, None, None, block_number)


@dataclass(frozen=True, slots=True)
class DepositAdmission:
    """Venue preflight and, for a guarded account, the guard's verdict."""

    #: The vault's own deposit preflight.
    venue: VenueDepositPreflight

    #: Guard verdict; ``None`` when no guard was supplied.
    guard: GuardDepositAdmission | None


def fetch_deposit_admission(
    vault: VaultBase,
    owner: HexAddress,
    amount: Decimal,
    guard: Contract | None = None,
    sender: HexAddress | None = None,
) -> DepositAdmission:
    """Check whether a deposit would pass the vault's preflight and the account's guard.

    Runs :py:func:`fetch_venue_deposit_preflight` and then, when a guard is
    given, :py:func:`fetch_guard_deposit_admission` with the request it built.
    A guard check still runs after a venue refusal, so a window-closed vault
    that the guard has never registered is identified before cash is parked
    for it.

    The executor's ``VaultPricing.fetch_deposit_admission()`` calls this for a
    strategy's decision-time deposit check.

    :param vault:
        Vault receiving the deposit.
    :param owner:
        Custody account that will own the shares.
    :param amount:
        Deposit in human-readable denomination-token units. Pass the planned
        amount when known; capacity and minimum refusals depend on it.
    :param guard:
        Guard contract of a guarded custody account, or ``None`` for an
        unguarded account such as a hot wallet.
    :param sender:
        Asset-manager account the guard validates; required with ``guard``.
    :return:
        Both verdicts. Nothing is signed or sent.
    """
    assert (guard is None) == (sender is None), "Give guard and sender together"
    venue = fetch_venue_deposit_preflight(vault, owner, amount)
    guard_admission = None
    if guard is not None:
        guard_admission = fetch_guard_deposit_admission(vault, guard, sender=sender, owner=owner, amount=amount, request=venue.request)
    return DepositAdmission(venue=venue, guard=guard_admission)
