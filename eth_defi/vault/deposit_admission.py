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
  execution runs and returns the deposit manager's typed
  :py:class:`~eth_defi.vault.deposit_redeem.DepositAcceptance`, with the built
  request and the adapter's reported amounts.
- :py:func:`fetch_guard_deposit_admission` static-calls the guard's
  ``validateCall()`` view for every call execution would send, in order.
  ``validateCall()`` runs the same pre-call policy the module runs before it
  executes through the Safe, including the specialised Atoma, Upshift and
  T3tris payload rules, so the answer comes from the deployed Solidity rather
  than from a re-implementation of its whitelist.
- :py:func:`create_deposit_input_approval` is the single rule for the approval a
  deposit sends first. The executor's vault router uses it to build transactions, so
  the calls validated here are the calls it signs.

Limits: a passing check does not prove that the module is enabled on the Safe,
that balances or gas suffice, that state stays the same until execution, or
that the module's post-call checks pass. All reads use the provider's latest
state, so the venue and guard answers may come from adjacent blocks.
"""

import enum
import logging
import re
from dataclasses import dataclass
from decimal import Decimal

from eth_abi import decode as abi_decode
from eth_typing import HexAddress
from hexbytes import HexBytes
from requests.exceptions import RequestException
from web3.contract import Contract
from web3.contract.contract import ContractFunction
from web3.exceptions import Web3Exception

from eth_defi.middleware import ProbablyNodeHasNoBlock
from eth_defi.simple_vault.transact import encode_simple_vault_transaction
from eth_defi.vault.base import VaultBase
from eth_defi.vault.deposit_redeem import (
    DepositAcceptance,
    DepositAcceptanceStatus,
    DepositRequest,
    GuardV0ValidationCall,
    VaultDepositManager,
    VaultFlowUnavailable,
    classify_deposit_refusal,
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


#: Guard revert reasons that mean the module's policy refuses a deposit call.
#:
#: Reasons come from ``contracts/guard/src/GuardV0Base.sol`` and its linked
#: ``lib/ERC4626Lib.sol``; a test checks that each string still exists there.
#: A revert whose reason is not listed is reported as unknown rather than
#: denied, because it may come from the target contract or the node.
#:
#: Known limitation: guards built before the revert strings were renamed in
#: #719 (February 2026) use other texts, e.g. ``validateCall: target not
#: allowed``, and ``Invalid Shift payload`` is not listed. Such a denial is
#: reported as unknown: still refused, but not as a confirmed denial.
#: To be tackled in the future if necessary.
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


def create_deposit_input_approval(
    vault: VaultBase,
    manager: VaultDepositManager,
    request: DepositRequest,
    amount: Decimal,
) -> ContractFunction | None:
    """Build the denomination-token approval a deposit needs before its request calls.

    Most deposit managers expect the custody account to have approved the
    denomination token beforehand, so execution prepends that approval. A few
    managers include their own approval in ``request.funcs``; adding another
    would change the call sequence. This function holds that rule once so
    execution and guard validation cannot drift.

    Callers:

    - :py:meth:`tradeexecutor.ethereum.vault.vault_routing.VaultRouting.prepare_vault_flow`
      signs the returned approval, when there is one, before ``request.funcs``.
    - :py:func:`fetch_guard_deposit_admission` validates the same sequence.

    :param vault:
        Vault receiving the deposit.
    :param manager:
        The vault's deposit manager, which supplies the approval spender.
    :param request:
        Request the manager built for this deposit.
    :param amount:
        Deposit in human-readable denomination-token units.
    :return:
        The approval to send first, or ``None`` when the request already
        approves at least the deposit amount for the same token and spender.
    """
    approval_target = manager.get_deposit_approval_target()
    deposit_token = vault.denomination_token
    has_input_approval = any(function.fn_name == "approve" and function.address.lower() == deposit_token.address_lower and function.args[0].lower() == approval_target.lower() and int(function.args[1]) >= request.raw_amount for function in request.funcs)
    return None if has_input_approval else deposit_token.approve(approval_target, amount)


@dataclass(frozen=True, slots=True)
class VenueDepositPreflight:
    """Outcome of running the vault's own deposit preflight.

    Adds the evidence a consumer needs beside the typed answer: the built
    request for guard validation and the capacity the adapter reported.
    """

    #: The deposit manager's typed answer.
    acceptance: DepositAcceptance

    #: Adapter or reader message explaining a refusal.
    message: str | None

    #: Capacity reported by the adapter, in raw denomination-token units.
    available_raw_amount: int | None

    #: The built request; ``None`` after a refusal.
    request: DepositRequest | None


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

    The deposit manager's answer comes back as a value, with the built request
    and the adapter's reported capacity. A failed read is reported as
    :py:attr:`~eth_defi.vault.deposit_redeem.DepositAcceptanceStatus.unknown`
    instead of raising.

    :param vault:
        Vault receiving the deposit.
    :param owner:
        Custody account that will own the shares, e.g. the Lagoon Safe.
    :param amount:
        Deposit in human-readable denomination-token units.
    :return:
        The built request, or the deposit manager's typed refusal.
    """
    try:
        request = vault.get_deposit_manager().create_deposit_request(owner=owner, amount=amount, check_enough_token=False)
    except (VaultFlowUnavailable, UnsupportedVaultProtocol, NotImplementedError, *READ_FAILURE_EXCEPTIONS) as error:
        acceptance = classify_deposit_refusal(error)
        if acceptance.status is DepositAcceptanceStatus.unknown:
            logger.warning("Deposit preflight read failed for vault %s on chain %s: %s", vault.address, vault.chain_id, error)
        return VenueDepositPreflight(
            acceptance=acceptance,
            # Known limitation: a read failure's text can include the provider URL.
            # Consumers persist this message; pass it through redact_rpc_urls().
            # To be tackled in the future if necessary.
            message=str(error),
            available_raw_amount=getattr(error, "available_raw_amount", None),
            request=None,
        )
    return VenueDepositPreflight(
        acceptance=DepositAcceptance(DepositAcceptanceStatus.accepted),
        message=None,
        available_raw_amount=None,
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
    """Guard policy verdict for a deposit's calls, read at the latest block."""

    #: Overall verdict.
    outcome: GuardAdmissionOutcome

    #: Whether the full call sequence or only the approval was validated.
    scope: GuardEvidenceScope

    #: Guard contract asked, e.g. the ``TradingStrategyModuleV0`` address.
    guard_address: HexAddress

    #: Calls the guard accepted, in execution order.
    validated_calls: tuple[GuardV0ValidationCall, ...]

    #: The first call the guard refused, if any.
    denied_call: GuardV0ValidationCall | None

    #: Revert reason or read failure, e.g. ``Approve address not allowed``.
    reason: str | None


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
    amount: Decimal,
    request: DepositRequest | None,
) -> GuardDepositAdmission:
    """Ask the guard whether it would accept a deposit's calls.

    The guard's ``validateCall()`` returns nothing on success, and a call to
    an address without code also returns nothing, so the guard's code is
    checked first. The calls use the provider's latest block: the fallback
    provider treats an empty ``eth_call`` result at an explicit block as a
    node missing state and fails over, which would turn every successful
    validation into a retry loop.

    With a built request, the approval from :py:func:`create_deposit_input_approval`
    and every request call are validated in order and the result is
    :py:attr:`GuardEvidenceScope.complete`. Without one, only the
    denomination-token approval is validated and the result is
    :py:attr:`GuardEvidenceScope.partial`. That still identifies a vault the
    guard has never registered.

    Called by :py:func:`fetch_deposit_admission`.

    :param vault:
        Vault receiving the deposit.
    :param guard:
        Contract exposing ``GuardV0Base.validateCall()``, e.g. a Lagoon
        ``TradingStrategyModuleV0``.
    :param sender:
        Account the guard validates as caller: the module's asset manager.
    :param amount:
        Deposit in human-readable denomination-token units.
    :param request:
        Request built by :py:func:`fetch_venue_deposit_preflight`, or ``None``.
    :return:
        Guard verdict. Read failures and unrecognised reverts return
        :py:attr:`GuardAdmissionOutcome.unknown` rather than raising.
    """
    # Known limitation: a vault whose get_deposit_manager() raises (an
    # unsupported deployment) raises here too, although the venue preflight
    # already reported it. To be tackled in the future if necessary.
    manager = vault.get_deposit_manager()
    if request is not None:
        approval = create_deposit_input_approval(vault, manager, request, amount)
        functions = ([approval] if approval is not None else []) + list(request.funcs)
        scope = GuardEvidenceScope.complete
    else:
        functions = [vault.denomination_token.approve(manager.get_deposit_approval_target(), amount)]
        scope = GuardEvidenceScope.partial

    validated: list[GuardV0ValidationCall] = []

    def result(outcome: GuardAdmissionOutcome, denied: GuardV0ValidationCall | None = None, reason: str | None = None) -> GuardDepositAdmission:
        return GuardDepositAdmission(outcome=outcome, scope=scope, guard_address=guard.address, validated_calls=tuple(validated), denied_call=denied, reason=reason)

    # Known limitation: the code check reads through the vault's provider and
    # validateCall() through the guard's own; both are assumed to be the same
    # chain. The failure reasons below also carry raw provider text.
    # To be tackled in the future if necessary.
    try:
        code = vault.web3.eth.get_code(guard.address)
    except READ_FAILURE_EXCEPTIONS as error:
        logger.warning("Could not read guard %s on chain %s: %s", guard.address, vault.chain_id, error)
        return result(GuardAdmissionOutcome.unknown, reason=f"Guard read failed: {error}")

    if not code:
        return result(GuardAdmissionOutcome.unknown, reason=f"Guard {guard.address} has no code on chain {vault.chain_id}")

    for function in functions:
        call = _encode_validation_call(function)
        try:
            guard.functions.validateCall(sender, call.target, call.calldata).call()
        except READ_FAILURE_EXCEPTIONS as error:
            reason = extract_guard_revert_reason(error)
            if reason is not None:
                return result(GuardAdmissionOutcome.denied, call, reason)
            logger.warning("Guard %s validateCall() failed without a recognised reason for vault %s: %s", guard.address, vault.address, error)
            return result(GuardAdmissionOutcome.unknown, call, f"Unrecognised guard failure: {error}")
        validated.append(call)

    return result(GuardAdmissionOutcome.allowed)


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

    The executor's ``VaultPricing.check_deposit_admission()`` calls this for a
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
        guard_admission = fetch_guard_deposit_admission(vault, guard, sender=sender, amount=amount, request=venue.request)
    return DepositAdmission(venue=venue, guard=guard_admission)
