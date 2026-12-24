"""Yearn V3 deposit preflight extensions."""

from decimal import Decimal

from eth_typing import HexAddress
from web3.exceptions import ABIFunctionNotFound, BadFunctionCallOutput, ContractLogicError

from eth_defi.abi import ZERO_ADDRESS_STR
from eth_defi.erc_4626.deposit_redeem import ERC4626DepositManager, ERC4626DepositRequest
from eth_defi.vault.deposit_redeem import DepositAcceptanceStatus, UnsupportedVaultSimulation, VaultFlowUnavailable, extract_revert_data

ERROR_SELECTOR_LENGTH = 4


class YearnV3DepositManager(ERC4626DepositManager):
    """Recognise Yearn V3 closures and rejected approved deposits.

    Yearn deliberately returns zero for ``maxDeposit(address(0))``, so the
    generic ERC-4626 global-closure reader cannot be used. A vault without a
    deposit-limit module has a vault-wide ``deposit_limit``; an owner-specific
    zero ``maxDeposit`` then means shutdown or a full global limit. A module
    can impose account-specific policy. Once an owner has already approved the
    requested amount, the manager simulates its exact ``deposit()`` call to
    expose a vault-specific admission rejection before broadcast.
    """

    def _is_redemption_capacity_rounding(self, raw_shares: int, maximum: int) -> bool:
        """Allow a one-raw-share maxRedeem underestimate after exact simulation."""
        return maximum > 0 and raw_shares - maximum == 1

    def fetch_global_deposit_closure_reason(self, owner: HexAddress) -> str | None:
        """Identify a Yearn closure that is independent of account policy.

        :param owner:
            Account for the real deposit attempt and simulated receiver.
        :return:
            A stable closure reason, or ``None`` when the state is open or a
            per-account deposit-limit module prevents a safe determination.
        """
        try:
            contract = self.vault.vault_contract
            if contract.functions.isShutdown().call():
                return "Yearn vault is shut down"

            deposit_limit_module = contract.functions.deposit_limit_module().call()
            if deposit_limit_module.lower() != ZERO_ADDRESS_STR.lower():
                return None

            if contract.functions.maxDeposit(owner).call() == 0:
                return "Yearn deposit limit reached (maxDeposit=0)"
        except (ABIFunctionNotFound, BadFunctionCallOutput, ContractLogicError, ValueError):
            return None
        return None

    def has_account_deposit_control(self) -> bool:
        """Tell whether a module or hook can limit deposits per account.

        A plain Yearn V3 vault has only a vault-wide ``deposit_limit``. A
        ``deposit_limit_module()`` or, on Birch Hill, a ``deposit_hook()``
        answers ``available_deposit_limit(receiver)`` itself and may return
        zero for one receiver while admitting another.

        :return:
            ``True`` when a reviewed allow-list hook or an unreviewed module
            or hook is configured, ``False`` for a vault-wide limit only.
        """
        try:
            return self.vault.is_whitelisted_deposit()
        except NotImplementedError:
            # An unreviewed module or hook: its rule is unknown, so it may be
            # account-specific.
            return True

    def fetch_depositable_raw_assets(self, owner: HexAddress) -> int:
        """Read Yearn's owner-specific capacity without normalising zero.

        :param owner:
            Account that would receive the Yearn shares.
        :return:
            Current raw capacity, including a zero result from an unknown
            deposit-limit module, which must remain a normal preflight refusal.
        """
        return int(self.vault.vault_contract.functions.maxDeposit(owner).call())

        # Known limitation: with a leftover allowance and funds not yet bridged, the
        # simulation below reverts on balance and is stated as an admission
        # rejection, although the deposit may be funded later. To be tackled in the future if necessary.

    def fetch_deposit_rejection(self, owner: HexAddress, raw_amount: int) -> VaultFlowUnavailable | None:
        """Simulate an approved Yearn deposit using the actual sender and amount.

        A new request normally includes an ERC-20 approval, so simulating before
        that approval would only produce a false allowance failure. When the
        owner already has sufficient allowance, ``eth_call`` is the strongest
        admission check available for vault-specific Yearn limits. Transport
        failures are propagated instead of being reported as an admission
        rejection.

        :param owner:
            Account that has approved the vault and would submit the deposit.
        :param raw_amount:
            Native denomination-token amount to deposit.
        :return:
            A structured preflight rejection, or ``None`` if the caller has no
            sufficient allowance yet or the exact call succeeds.
        :raise ValueError:
            If the provider fails without EVM revert data.
        """
        token = self.vault.denomination_token
        assert token is not None, "Vault denomination token data missing"
        allowance = token.contract.functions.allowance(owner, self.vault.address).call()
        if allowance < raw_amount:
            return None
        try:
            self.vault.vault_contract.functions.deposit(raw_amount, owner).call({"from": owner})
        except (ContractLogicError, ValueError) as error:
            revert_data = extract_revert_data(error)
            if isinstance(error, ValueError) and revert_data is None:
                raise
            error_selector = revert_data[:ERROR_SELECTOR_LENGTH] if revert_data and len(revert_data) >= ERROR_SELECTOR_LENGTH else None
            reason = "Yearn vault rejected the approved deposit call"
            return self.refuse_deposit(DepositAcceptanceStatus.admission_rejected, reason, owner, detail="deposit_admission_rejected", decoded_error=None, raw_revert_data=revert_data, requested_raw_amount=raw_amount, error_selector=error_selector)
        return None

    def create_deposit_request(  # noqa: PLR0917
        self,
        owner: HexAddress,
        to: HexAddress | None = None,
        amount: Decimal | None = None,
        raw_amount: int | None = None,
        check_max_deposit: bool = True,  # noqa: FBT001, FBT002
        check_enough_token: bool = True,  # noqa: FBT001, FBT002
    ) -> ERC4626DepositRequest:
        """Build a Yearn deposit or expose a predictable refusal before broadcast.

        :param owner:
            Account funding the assets and receiving shares.
        :param to:
            Unsupported separate receiver; inherited behaviour requires owner.
        :param amount:
            Decimal denomination-token amount.
        :param raw_amount:
            Raw denomination-token amount.
        :param check_max_deposit:
            Enable the normal global-closure and capacity preflight.
        :param check_enough_token:
            Enable the inherited denomination-token balance preflight.
        :return:
            Production Yearn ERC-4626 deposit request.
        :raise VaultFlowUnavailable:
            When Yearn is shut down, its global deposit cap is full, an
            already-approved exact deposit call is rejected, or a
            deposit-limit module or hook reports zero capacity for the owner.
        """
        if check_max_deposit:
            # Preserve admission priority: an account-policy denial must never
            # be converted to a temporary closed-deposit simulation outcome.
            self.check_deposit_whitelist(owner)
            requested_raw_amount = raw_amount
            if requested_raw_amount is None:
                assert self.vault.denomination_token is not None, "Vault denomination token data missing: likely flaky RPC"
                requested_raw_amount = self.vault.denomination_token.convert_to_raw(amount)
            closed_reason = self.fetch_global_deposit_closure_reason(owner)
            if closed_reason is not None:
                raise self.refuse_deposit(DepositAcceptanceStatus.closed, closed_reason, owner, detail="deposit_closed", requested_raw_amount=requested_raw_amount, available_raw_amount=0)
            rejection = self.fetch_deposit_rejection(owner, requested_raw_amount)
            if rejection is not None:
                raise rejection
            # Without an allowance the exact call above is skipped, and a
            # module's zero limit would reach the generic capacity check and
            # be stated as closed. A module or hook can return zero for this
            # receiver alone, so that zero is not proof of a global closure
            # and must not authorise closed-deposit Guard validation.
            if self.has_account_deposit_control() and self.fetch_depositable_raw_assets(owner) == 0:
                raise self.refuse_deposit(
                    DepositAcceptanceStatus.admission_rejected,
                    f"Yearn deposit-limit module or hook reports no deposit capacity for {owner} in vault {self.vault.address} on chain {self.vault.chain_id}",
                    owner,
                    detail="deposit_admission_rejected",
                    requested_raw_amount=requested_raw_amount,
                    available_raw_amount=0,
                )
        return super().create_deposit_request(owner, to, amount, raw_amount, check_max_deposit, check_enough_token)

    def create_deposit_request_for_guard_validation(
        self,
        owner: HexAddress,
        raw_amount: int,
    ) -> ERC4626DepositRequest:
        """Build Yearn deposit calldata after a proven global closure.

        :param owner:
            SimpleVaultV0/Safe address that would receive the Yearn shares.
        :param raw_amount:
            Raw denomination-token amount from the rejected live preflight.
        :return:
            Deposit calldata for non-broadcast GuardV0 validation.
        :raise UnsupportedVaultSimulation:
            If the vault has no proven global closure or provider is not Anvil.
        """
        self._assert_anvil_guard_validation()
        if self.fetch_global_deposit_closure_reason(owner) is None:
            raise UnsupportedVaultSimulation(
                f"{self.__class__.__name__} cannot validate a Yearn deposit without a proven global closure",
                unsupported_reason="closed_deposit_guard_validation_not_closed",
                protocol=self.vault.get_protocol_name(),
                vault_address=self.vault.address,
                direction="deposit",
                phase="guard_validation",
            )
        return self.create_deposit_request(
            owner=owner,
            to=owner,
            raw_amount=raw_amount,
            check_max_deposit=False,
            check_enough_token=False,
        )
