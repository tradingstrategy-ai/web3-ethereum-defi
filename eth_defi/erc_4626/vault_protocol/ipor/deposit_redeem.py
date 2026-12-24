"""Caller-aware deposit and redemption flow for IPOR Fusion vaults."""

# ruff: noqa: FBT001, FBT002, PLR0917

import logging
from decimal import Decimal
from typing import TYPE_CHECKING, Literal

from eth_abi import decode
from eth_typing import HexAddress
from hexbytes import HexBytes
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

from eth_defi.erc_4626.deposit_redeem import ERC4626DepositManager, ERC4626DepositRequest, ERC4626RedemptionRequest
from eth_defi.vault.deposit_redeem import DepositAcceptance, DepositAcceptanceStatus, VaultFlowUnavailable, WhitelistingRequired, extract_revert_data

if TYPE_CHECKING:
    from eth_defi.erc_4626.vault_protocol.ipor.vault import IPORVault

logger = logging.getLogger(__name__)

#: ``FailedInnerCall()`` emitted by OpenZeppelin's ``Address`` utility when
#: PlasmaVault cannot withdraw enough underlying from one of its configured
#: markets. ``keccak("FailedInnerCall()")[:4]``.
IPOR_FAILED_INNER_CALL_SELECTOR = HexBytes("0x1425ea42")

#: ``WithdrawManagerInvalidSharesToRelease(uint256,uint256,uint256)`` emitted
#: when PlasmaVault's withdrawal manager cannot release the requested shares.
#: ``keccak("WithdrawManagerInvalidSharesToRelease(uint256,uint256,uint256)")[:4]``.
IPOR_WITHDRAW_MANAGER_INVALID_SHARES_TO_RELEASE_SELECTOR = HexBytes("0x3c71a1e7")

#: ``AccountIsLocked(uint256)`` emitted by PlasmaVault while the caller's
#: redemption lock remains active. ``keccak("AccountIsLocked(uint256)")[:4]``.
IPOR_ACCOUNT_IS_LOCKED_SELECTOR = HexBytes("0xa592703b")

#: External observations must be updated by the protocol's authorised operator;
#: a positive deposit or redemption maximum does not establish their freshness.
IPOR_EXTERNAL_STATE_PRE_HOOK_STALE_SELECTOR = HexBytes("0x1cb5be05")

IPOR_REDEMPTION_ERROR_NAMES = {
    IPOR_FAILED_INNER_CALL_SELECTOR: "FailedInnerCall",
    IPOR_WITHDRAW_MANAGER_INVALID_SHARES_TO_RELEASE_SELECTOR: "WithdrawManagerInvalidSharesToRelease",
    IPOR_ACCOUNT_IS_LOCKED_SELECTOR: "AccountIsLocked",
    IPOR_EXTERNAL_STATE_PRE_HOOK_STALE_SELECTOR: "ExternalStatePreHookStale",
}

ERROR_SELECTOR_LENGTH = 4


def _external_state_stale_reason(revert_data: bytes | None) -> str | None:
    """Explain the stale observation without mistaking it for missing liquidity.

    The contract checks observation age before allowing the operation. Its
    error supplies the last update, execution time and permitted age, so the
    explanation uses chain time rather than the local clock.
    :class:`~eth_defi.vault.deposit_redeem.VaultFlowUnavailable` carries this
    reason to callers without labelling it a lack of withdrawal funds.

    :param revert_data: Bytes returned by a failed contract call, if available.
    :return: Explanation with Unix timestamps and maximum age in seconds, or
        ``None`` for an unrelated or malformed error.
    """
    if revert_data is None or len(revert_data) != 100 or revert_data[:4] != IPOR_EXTERNAL_STATE_PRE_HOOK_STALE_SELECTOR:
        return None
    oldest_update, execution_time, maximum_age = decode(["uint256", "uint256", "uint256"], revert_data[4:])
    return f"IPOR external state is stale: oldest update {oldest_update}, execution time {execution_time}, maximum age {maximum_age} seconds; an authorised external-state update is required"


class IPORDepositManager(ERC4626DepositManager):
    """IPOR Fusion manager with OpenZeppelin AccessManager pre-flights.

    IPOR Fusion vaults are standard synchronous ERC-4626 vaults guarded by an
    OpenZeppelin :solidity:`AccessManager`. Once a caller is admitted, both
    deposit and redemption are ordinary ERC-4626 transactions; the only
    protocol-specific behaviour this manager adds is an admission preflight that
    converts a predictable access rejection or scheduling requirement into a
    typed :class:`VaultFlowUnavailable` before any approval or transaction is
    broadcast. Deployments without a readable AccessManager fall back to the
    generic ERC-4626 manager (see :meth:`IPORVault.get_deposit_manager`) and do
    not use this class.

    **Deposit process**

    Synchronous ERC-4626 after access admission. :meth:`create_deposit_request`
    first calls :meth:`_assert_immediate_access` for the deposit selector
    (``deposit(uint256,address)``), then delegates to the base manager for the
    shared ``approve`` + ``deposit`` calls, ``maxDeposit`` capacity check and
    balance check. IPOR is utilisation-based, so deposits close when
    ``maxDeposit`` reads zero; an optional atomist-configured deposit fee is
    already reflected in ``previewDeposit``.

    **Redemption process**

    Synchronous ERC-4626 after access admission. :meth:`create_redemption_request`
    calls :meth:`_assert_immediate_access` for the redemption selector
    (``redeem(uint256,address,address)``) — resolved independently, because the
    access policy can differ from the deposit selector — then delegates to the
    base manager. Every PlasmaVault deployment also simulates its exact
    ``redeem()`` path and refuses a full-fill request that its market fuses or
    withdrawal manager cannot satisfy immediately.

    **Queues and settlement**

    None (synchronous). There is no request queue, ticket or operator
    settlement; an admitted ``redeem`` completes in one transaction.

    **Lockups and cooldowns**

    Access-manager driven. IPOR's AccessManager exposes
    ``REDEMPTION_DELAY_IN_SECONDS`` (surfaced by
    :meth:`IPORVault.get_redemption_delay` and
    :meth:`IPORVault.get_estimated_lock_up`) and a per-account
    ``getAccountLockTime`` (:meth:`IPORVault.get_redemption_delay_over`). On many
    IPOR vaults this delay is zero, but when configured it manifests as a
    non-zero ``access_delay`` in the redemption preflight below.

    **Whitelisting / access control**

    OpenZeppelin AccessManager, checked per caller and selector.
    :meth:`_assert_immediate_access` reads ``canCall(caller, vault, selector)``
    to determine whether the caller can execute immediately or needs to
    schedule the call. When the call is denied without a delay, the manager
    checks for a closed target or a missing account role before assigning a
    closure or ``vault_permissioned`` status. These :class:`VaultFlowUnavailable`
    refusals carry the guarded ``function_selector`` and ``access_delay``.
    For a deposit, a missing account role is raised as
    :class:`~eth_defi.vault.deposit_redeem.WhitelistingRequired`, and a caller
    that must schedule a delayed operation is stated as
    :attr:`~eth_defi.vault.deposit_redeem.DepositAcceptanceStatus.admission_rejected`.
    A deployment without a readable AccessManager uses the generic manager.
    :meth:`IPORVault.is_whitelisted_deposit` reports whether the deposit selector
    is restricted away from ``PUBLIC_ROLE``.

    **Anvil settlement (force_settle)**

    No-op. Both directions are synchronous, so :meth:`force_settle` accepts
    ``None`` for the shared synchronous no-op; there is no ticket to settle.
    """

    def __init__(self, vault: "IPORVault") -> None:
        """Bind the manager to an IPOR vault.

        :param vault:
            IPOR Fusion vault exposing its AccessManager address.
        """
        super().__init__(vault)

    @property
    def vault(self) -> "IPORVault":
        """Return the manager's IPOR vault with a precise type."""
        return self._vault

    @vault.setter
    def vault(self, vault: "IPORVault") -> None:
        """Store the vault accepted by the common manager constructor."""
        self._vault = vault

    def _assert_immediate_access(
        self,
        owner: HexAddress,
        selector: HexBytes,
        direction: Literal["deposit", "redeem"],
    ) -> None:
        """Reject a caller that cannot immediately use an IPOR selector.

        :param owner:
            Account that will submit the transaction.
        :param selector:
            Four-byte ERC-4626 selector guarded by AccessManager.
        :param direction:
            Diagnostic flow direction.

        :raise VaultFlowUnavailable:
            If the selector is denied or requires scheduled execution.
        :raise WhitelistingRequired:
            If a deposit is denied because the account lacks the role that
            guards the selector.
        :raise NotImplementedError:
            If the deployment has no readable AccessManager.
        """
        immediate, delay = self.vault.fetch_selector_access(owner, selector)
        if immediate:
            return

        reason = "IPOR access requires delayed execution" if delay else "IPOR AccessManager does not allow immediate vault flow"
        preflight_result = None
        # A non-zero delay means the AccessManager admits this caller only
        # through a scheduled operation, which this manager never builds. That
        # is a rule about the account, not about the amount or the vault being
        # shut, so it is an admission rejection; access_delay carries the wait.
        deposit_status = DepositAcceptanceStatus.admission_rejected if delay else DepositAcceptanceStatus.unavailable
        error_class = VaultFlowUnavailable
        if not delay and (access_manager := self.vault.access_manager) is not None:
            functions = access_manager.functions
            target = Web3.to_checksum_address(self.vault.address)
            # A denied canCall result can reflect a closed target, a missing
            # account role or a temporary restriction. Check each available view
            # before assigning a closure or permission status.
            try:
                if functions.isTargetClosed(target).call():
                    reason = "The IPOR AccessManager has closed this vault."
                    preflight_result = "deposit_closed" if direction == "deposit" else "redemption_closed"
                    deposit_status = DepositAcceptanceStatus.closed
                else:
                    role = functions.getTargetFunctionRole(target, selector).call()
                    if role != functions.PUBLIC_ROLE().call() and not functions.hasRole(role, Web3.to_checksum_address(owner)).call()[0]:
                        # Self-describing text: chain id, vault and account are
                        # embedded as the WhitelistingRequired docstring requires.
                        reason = f"The IPOR AccessManager requires a role the simulated account {owner} does not hold for vault {self.vault.address} on chain {self.vault.chain_id}."
                        preflight_result = "vault_permissioned"
                        if direction == "deposit":
                            # A role granted per account is IPOR's depositor
                            # allow-list: the curator must grant it before
                            # any amount is accepted.
                            deposit_status = DepositAcceptanceStatus.whitelisting_required
                            error_class = WhitelistingRequired
            except (BadFunctionCallOutput, ContractLogicError) as error:
                # Some AccessManager implementations omit the diagnostic views.
                # Keep the denial reported by canCall for those implementations.
                logger.debug("IPOR AccessManager could not explain the denial for %s (%s)", target, type(error).__name__)

        raise error_class(
            reason,
            protocol="IPOR Fusion",
            vault_address=self.vault.address,
            caller=owner,
            direction=direction,
            phase="preflight",
            preflight_result=preflight_result,
            function_selector=selector,
            access_delay=delay,
            deposit_acceptance=DepositAcceptance(deposit_status, preflight_result),
        )

    def fetch_redeem_simulation(self, owner: HexAddress, raw_shares: int) -> tuple[bool, HexBytes | None]:
        """Simulate an exact PlasmaVault redemption without broadcasting it.

        A PlasmaVault only exposes the caller's share balance through
        ``maxRedeem()``, not the liquidity that its market fuses and withdrawal
        manager can release. The exact ``redeem()`` simulation is the
        authoritative immediate-execution check. Transport and ABI failures are
        deliberately propagated so callers can classify them as infrastructure
        failures rather than a vault availability result.

        :param owner:
            Share owner, receiver, and simulated transaction sender.
        :param raw_shares:
            Native share amount to redeem.
        :return:
            ``(True, None)`` when the call succeeds, otherwise ``(False,
            revert_data)`` when the node confirms an EVM revert.
        :raise ValueError:
            If the provider fails without EVM revert data.
        """
        try:
            self.vault.vault_contract.functions.redeem(raw_shares, owner, owner).call({"from": owner})
        except (ContractLogicError, ValueError) as error:
            revert_data = extract_revert_data(error)
            if isinstance(error, ValueError) and revert_data is None:
                raise
            return False, revert_data
        return True, None

    def fetch_redeemable_raw_shares(self, owner: HexAddress) -> int:
        """Find the largest immediate full-fill redemption for PlasmaVault shares.

        The verified PlasmaVault implementation repeatedly invokes
        ``_withdrawFromMarkets()`` before its ERC-4626 transfer. A redemption
        is monotonic in requested shares for this deployment, so binary search
        over the owner balance yields an immediate-execution cap without
        mutating onchain state. :meth:`create_redemption_request` repeats an
        exact simulation before refusing a requested amount, because these
        independent RPC calls do not form an atomic state snapshot. RPC and ABI
        failures propagate so the caller can classify infrastructure failures
        correctly.

        :param owner:
            Address whose PlasmaVault shares are being preflighted.
        :return:
            Maximum raw shares that can be redeemed in full immediately.
        """
        owner_raw_shares = int(self.vault.vault_contract.functions.balanceOf(owner).call())

        if owner_raw_shares == 0:
            return 0
        succeeds, full_revert_data = self.fetch_redeem_simulation(owner, owner_raw_shares)
        if succeeds:
            return owner_raw_shares

        full_error_selector = full_revert_data[:ERROR_SELECTOR_LENGTH] if full_revert_data and len(full_revert_data) >= ERROR_SELECTOR_LENGTH else None
        if full_error_selector in {IPOR_ACCOUNT_IS_LOCKED_SELECTOR, IPOR_EXTERNAL_STATE_PRE_HOOK_STALE_SELECTOR}:
            # Neither an account lock nor stale external observations can be
            # repaired by searching for a smaller withdrawal.
            return 0

        lower_bound = 0
        upper_bound = owner_raw_shares
        while upper_bound - lower_bound > 1:
            candidate = (lower_bound + upper_bound) // 2
            succeeds, _revert_data = self.fetch_redeem_simulation(owner, candidate)
            if succeeds:
                lower_bound = candidate
            else:
                upper_bound = candidate
        return lower_bound

    def create_deposit_request(
        self,
        owner: HexAddress,
        to: HexAddress | None = None,
        amount: Decimal | None = None,
        raw_amount: int | None = None,
        check_max_deposit: bool = True,
        check_enough_token: bool = True,
    ) -> ERC4626DepositRequest:
        """Reject known stale observations before the caller submits a deposit.

        After checking account permissions, simulate the exact call to detect
        ``ExternalStatePreHookStale``. Other contract failures may be due to a
        token approval that has not been submitted yet, so they are left to
        transaction execution. A node error without contract failure data is
        propagated; a returned request is not proof that execution will succeed.

        :param owner:
            Account submitting and signing the deposit.
        :param to:
            Optional receiver, limited by the shared ERC-4626 manager.
        :param amount:
            Human-readable denomination amount.
        :param raw_amount:
            Raw denomination amount.
        :param check_max_deposit:
            Whether to run the shared ERC-4626 capacity check.
        :param check_enough_token:
            Whether to run the shared balance check.
        :return:
            :class:`~eth_defi.erc_4626.deposit_redeem.ERC4626DepositRequest`
            with the known stale-observation check applied.
        :raises eth_defi.vault.deposit_redeem.VaultFlowUnavailable:
            If the contract reports an expired external observation.
        """
        self._assert_immediate_access(owner, self.vault.get_deposit_function_selector(), "deposit")
        request = super().create_deposit_request(
            owner=owner,
            to=to,
            amount=amount,
            raw_amount=raw_amount,
            check_max_deposit=check_max_deposit,
            check_enough_token=check_enough_token,
        )
        try:
            request.funcs[0].call({"from": owner})
        except (ContractLogicError, ValueError) as error:
            revert_data = extract_revert_data(error)
            if isinstance(error, ValueError) and revert_data is None:
                raise
            reason = _external_state_stale_reason(revert_data)
            if reason is not None:
                raise self.refuse_deposit(DepositAcceptanceStatus.unavailable, reason, owner, detail="deposit_unavailable", protocol="IPOR Fusion", decoded_error="ExternalStatePreHookStale", error_selector=IPOR_EXTERNAL_STATE_PRE_HOOK_STALE_SELECTOR, raw_revert_data=revert_data, requested_raw_amount=request.raw_amount) from error
            # Request construction can precede the approval transaction. Only
            # recognise the known observation-age failure here; normal funding and
            # allowance checks still apply when the request is executed.
        return request

    def create_redemption_request(
        self,
        owner: HexAddress,
        to: HexAddress | None = None,
        shares: Decimal | None = None,
        raw_shares: int | None = None,
        check_max_deposit: bool = True,
        check_enough_token: bool = True,
        check_max_redeem: bool = True,
    ) -> ERC4626RedemptionRequest:
        """Create a standard ERC-4626 redemption after access and liquidity preflight.

        :param owner:
            Account submitting and signing the redemption.
        :param to:
            Optional receiver, limited by the shared ERC-4626 manager.
        :param shares:
            Human-readable share amount.
        :param raw_shares:
            Raw share amount.
        :param check_max_deposit:
            Compatibility argument forwarded to the shared manager.
        :param check_enough_token:
            Whether to run the shared share-balance check.
        :param check_max_redeem:
            Whether to check immediately redeemable capacity.
        :return:
            Preflighted redemption request.
        """
        assert not to, f"Unsupported to={to}"
        self._assert_immediate_access(owner, self.vault.get_redeem_function_selector(), "redeem")
        if raw_shares is None:
            assert shares is not None, "Either raw_shares or shares must be supplied"
            raw_shares = self.vault.share_token.convert_to_raw(shares)

        if check_max_redeem:
            available_raw_shares = self.fetch_redeemable_raw_shares(owner)
            # Reported capacity can be positive while external observations
            # have expired. Always check the exact requested withdrawal.
            succeeds, revert_data = self.fetch_redeem_simulation(owner, raw_shares)
            if not succeeds:
                error_selector = revert_data[:ERROR_SELECTOR_LENGTH] if revert_data and len(revert_data) >= ERROR_SELECTOR_LENGTH else None
                decoded_error = IPOR_REDEMPTION_ERROR_NAMES.get(error_selector)
                stale_reason = _external_state_stale_reason(revert_data)
                if stale_reason is not None:
                    reason = stale_reason
                    preflight_result = "redemption_unavailable"
                elif decoded_error == "AccountIsLocked":
                    reason = "IPOR PlasmaVault redemption is temporarily locked for this account"
                    preflight_result = "redemption_window_closed"
                elif decoded_error in {"FailedInnerCall", "WithdrawManagerInvalidSharesToRelease"}:
                    reason = "IPOR PlasmaVault cannot source immediate redemption liquidity from configured markets"
                    preflight_result = "redemption_capacity_limited"
                else:
                    reason = "IPOR PlasmaVault redemption is not immediately available"
                    preflight_result = "redemption_unavailable"
                raise VaultFlowUnavailable(
                    reason,
                    protocol="IPOR Fusion",
                    vault_address=self.vault.address,
                    caller=owner,
                    direction="redeem",
                    phase="preflight",
                    decoded_error=decoded_error,
                    preflight_result=preflight_result,
                    raw_revert_data=revert_data,
                    error_selector=error_selector,
                    requested_raw_amount=raw_shares,
                    available_raw_amount=available_raw_shares,
                )

        return super().create_redemption_request(
            owner=owner,
            to=to,
            shares=shares,
            raw_shares=raw_shares,
            check_max_deposit=check_max_deposit,
            check_enough_token=check_enough_token,
            check_max_redeem=False,
        )

    def can_create_deposit_request(self, owner: HexAddress) -> bool:
        """Return whether an account can immediately call IPOR deposit.

        :param owner:
            Account to evaluate.
        :return:
            ``True`` only for immediate selector access.
        """
        try:
            self._assert_immediate_access(owner, self.vault.get_deposit_function_selector(), "deposit")
        except (VaultFlowUnavailable, NotImplementedError):
            return False
        return True

    def can_create_redemption_request(self, owner: HexAddress) -> bool:
        """Return whether an account can immediately call IPOR redemption.

        :param owner:
            Account to evaluate.
        :return:
            ``True`` only for immediate selector access.
        """
        try:
            self._assert_immediate_access(owner, self.vault.get_redeem_function_selector(), "redeem")
        except (VaultFlowUnavailable, NotImplementedError):
            return False
        return self.fetch_redeemable_raw_shares(owner) > 0
