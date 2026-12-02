"""Umami gmUSDC vault support."""

import datetime
import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3
from web3.contract import Contract
from web3.exceptions import ContractLogicError

from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.deposit_redeem import ERC4626DepositManager, ERC4626DepositRequest
from eth_defi.erc_4626.flow import deposit_4626
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.vault.base import VaultTechnicalRisk
from eth_defi.vault.rpc_scan_state import is_contract_read_failure

logger = logging.getLogger(__name__)

#: Verified BTC-backed Arbitrum AssetVault.
UMAMI_BTC_USDC_VAULT = HexAddress("0x5f851f67d24419982ecd7b7765defd64fbb50a97")

#: Exact direct AssetVault runtime for the reviewed deposit route.
_BTC_USDC_VAULT_CODE_HASH = bytes.fromhex("ace735dd1ded2e4c550eff9e51074b15c3cd2ab4e33db6e4e8c2ce7855ced875")

#: Reviewed aggregate proxy and implementation for the BTC-backed route.
_BTC_USDC_AGGREGATE = HexAddress("0x1e914730b4cd343ae14530f0bbf6b350d83b833d")
_BTC_USDC_AGGREGATE_IMPLEMENTATION = HexAddress("0x36803b5d886898a1e8e90e37b3d63d1693d1ca67")

#: Verified storage word and bit for the optional deposit hook.
_AGGREGATE_HOOKS_CONFIG_SLOT = (int.from_bytes(Web3.keccak(text="AggregateVault.storage"), "big") + 40).to_bytes(32, "big")
_DEPOSIT_HOOK_ENABLED_MASK = 2


class UmamiVault(ERC4626Vault):
    """Umami vaults.

    - GMUSDC, etc: https://umami.finance/vaults/arbitrum/gm/gmusdc

    Umami vaults do not have open source Github repository, developer documentation or easy developer access for integrations,
    making it not recommended to deal with them.

    - Vault smart contract code: https://arbiscan.io/address/0x959f3807f0aa7921e18c78b00b2819ba91e52fef#code
    """

    def get_risk(self) -> VaultTechnicalRisk | None:
        return VaultTechnicalRisk.elevated

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="umami/AssetVault.json",
        )

    def fetch_aggregate_vault(self, block_identifier: BlockIdentifier = "latest") -> Contract:
        """Bind the aggregate vault that processes deposit and withdrawal requests.

        :param block_identifier: Observation block for the active aggregate address.
        :return: ABI-backed aggregate vault contract.
        """
        addr = self.vault_contract.functions.aggregateVault().call(block_identifier=block_identifier)
        return get_deployed_erc_4626_contract(
            self.web3,
            addr,
            abi_fname="umami/AggregateVault.json",
        )

    def has_custom_fees(self) -> bool:
        """Deposit/withdrawal fees."""
        return True

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Umami fees hardcoded because no transparent development/onchain accessors.

        https://umami.finance/vaults/arbitrum/gm/gmusdc
        """
        return 0.02

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Umami fees hardcoded because no transparent development/onchain accessors.

        https://umami.finance/vaults/arbitrum/gm/gmusdc
        """
        return 0.20

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the proven USDC floor for the reviewed BTC-backed route.

        The `AssetVault <https://arbiscan.io/address/0x5f851f67d24419982ecd7b7765defd64fbb50a97#code>`__
        rejects deposits whose fee-aware ``previewDeposit()`` returns zero.
        Its floor-rounded share conversion gives a lower bound before fees.
        A positive preview at that bound proves it is the exact minimum,
        because deducting fees can only reduce the resulting shares.

        The reviewed `AggregateVault implementation
        <https://arbiscan.io/address/0x36803b5d886898a1e8e90e37b3d63d1693d1ca67#code>`__
        requires a positive deposit and can run a configurable deposit hook.
        The result is unknown when that hook is enabled, deposits are paused
        or the fee raises the floor above the proven bound. The reviewed
        `ETH-backed route <https://arbiscan.io/address/0x959f3807f0aa7921e18c78b00b2819ba91e52fef#code>`__
        returned a reverting preview and stays unknown.

        :param block_identifier: Block for the route, hook and share calculations.
        :return: Minimum in USDC units, or ``None`` for an unresolved route or amount.
        """
        if self.chain_id != 42161 or self.vault_address_checksumless != UMAMI_BTC_USDC_VAULT or block_identifier == "pending":
            return None

        block = block_identifier
        if block == "latest":
            block = self.web3.eth.block_number
        elif block in {"safe", "finalized"}:
            block = self.web3.eth.get_block(block)["number"]
        runtime = self.web3.eth.get_code(self.address, block_identifier=block)
        if Web3.keccak(runtime) != _BTC_USDC_VAULT_CODE_HASH:
            return None

        functions = self.vault_contract.functions
        if functions.depositPaused().call(block_identifier=block):
            return None
        aggregate = self.fetch_aggregate_vault(block)
        if aggregate.address.lower() != _BTC_USDC_AGGREGATE or fetch_eip1967_implementation(self.web3, aggregate.address, block) != _BTC_USDC_AGGREGATE_IMPLEMENTATION:
            return None
        (hook_config,) = aggregate.functions.readStorageSlots([_AGGREGATE_HOOKS_CONFIG_SLOT]).call(block_identifier=block)
        if int.from_bytes(hook_config, "big") & _DEPOSIT_HOOK_ENABLED_MASK:
            return None

        try:
            raw_minimum = 1
            if functions.totalSupply().call(block_identifier=block):
                price_per_share = functions.pps().call(block_identifier=block)
                if price_per_share == 0:
                    return None
                share_precision = 10 ** functions.decimals().call(block_identifier=block)
                raw_minimum = (price_per_share + share_precision - 1) // share_precision
            if functions.previewDeposit(raw_minimum).call(block_identifier=block) == 0:
                return None
        except (ContractLogicError, ExtraValueError) as error:
            if not is_contract_read_failure(error):
                raise
            return None

        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_minimum) if denomination else None

    def get_estimated_lock_up(self) -> datetime.timedelta:
        return datetime.timedelta(days=3)

    def get_deposit_manager(self) -> "eth_defi.umami.vault.UmamiDepositManager":
        return UmamiDepositManager(self)


class UmamiDepositManager(ERC4626DepositManager):
    """Umami gmUSDC deposit manager with a non-standard, gas-and-ETH-funded deposit call.

    Umami vaults wrap GMX ``gm`` positions through an aggregate vault that
    executes deposits via an offchain rebalance keeper. The ERC-4626 surface is
    otherwise standard, but the deposit entry point is not: it takes a
    slippage-bounded minimum-shares argument, is gas hungry and must carry
    native ETH to fund keeper execution. This manager therefore overrides only
    deposit construction; everything else stays plain synchronous ERC-4626.

    **Deposit process**

    Synchronous from the caller's perspective, but with a bespoke entry point.
    After ``approve()``, :meth:`create_deposit_request` reads ``previewDeposit``
    to size a minimum-shares floor (default 1% ``max_slippage``), then builds a
    single ``deposit(assets, minOutAfterFees, receiver)`` call. The transaction
    is sent with a high gas limit (default 30,000,000) and ``value`` of 0.1 ETH,
    because the aggregate vault's ``handleDeposit`` requires attached native
    asset to pay the rebalance keeper. Umami also charges a ~0.15% deposit fee
    deducted from minted shares. :meth:`estimate_deposit` is inherited unchanged
    and uses the standard ``previewDeposit`` path, which does not revert on
    these vaults.

    **Redemption process**

    Synchronous. Redemption is not overridden: :meth:`create_redemption_request`
    builds the inherited single ERC-4626 ``redeem`` call returning denomination
    tokens to the owner in the same transaction.

    **Queues and settlement**

    No adapter-level ticket queue. Onchain, ``handleDeposit`` stores a request
    and routes execution through the aggregate vault's rebalance keeper (hence
    the attached ETH), so onchain execution is keeper-mediated; this adapter
    does not model a separate settle or claim step and treats the deposit as a
    single synchronous transaction.

    **Lockups and cooldowns**

    No per-owner cooldown in this manager. :meth:`UmamiVault.get_estimated_lock_up`
    reports a modelling estimate of three days for the keeper/rebalance cycle.

    **Whitelisting / access control**

    Permissionless. No Umami-specific whitelist is applied; the inherited
    :meth:`check_deposit_whitelist` preflight runs, and any real denial (for
    example the vault-cap check) surfaces as an onchain revert.

    **Anvil settlement (force_settle)**

    The ``deposit`` and ``redeem`` calls complete in their originating
    transaction, so the inherited :meth:`force_settle` accepts ``None`` and
    performs the Anvil-validated shared no-op.
    """

    def create_deposit_request(
        self,
        owner: HexAddress,
        to: HexAddress = None,
        amount: Decimal = None,
        raw_amount: int = None,
        check_max_deposit=True,
        check_enough_token=True,
        max_slippage=0.01,
        gas=30_000_000,
    ) -> ERC4626DepositRequest:
        """Umami has a slippage tolerance on deposits.

        - Umami has a 0.15% deposit fee taken from the shares minted.
        - Umami deposit is gas hungry
        - Umami deposit must have ETH attached to the transaction as something spends it there

        .. code-block:: solidity

            // DEPOSIT & WITHDRAW
            // ------------------------------------------------------------------------------------------

            /**
             * @notice Deposit a specified amount of assets and mint corresponding shares to the receiver
             * @param assets The amount of assets to deposit
             * @param minOutAfterFees Minimum amount out after fees
             * @param receiver The address to receive the minted shares
             * @return shares The estimate amount of shares minted for the deposited assets
             */
            function deposit(uint256 assets, uint256 minOutAfterFees, address receiver)
                public
                payable
                override
                whenDepositNotPaused
                nonReentrant
                returns (uint256 shares)
            {
                // Check for rounding error since we round down in previewDeposit.
                require((shares = previewDeposit(assets)) != 0, "ZERO_SHARES");
                require(
                    totalAssets() + assets <= previewVaultCap() + asset.balanceOf(address(this)), "AssetVault: over vault cap"
                );
                // Transfer assets to aggregate vault, transfer before minting or ERC777s could reenter.
                asset.safeTransferFrom(msg.sender, address(this), assets);
                aggregateVault.handleDeposit{ value: msg.value }(assets, minOutAfterFees, receiver, msg.sender, address(0));

                emit Deposit(msg.sender, receiver, assets, shares);
            }

        ETH spend:

        .. code-block:: solidity

            /**
             * @notice Handles a deposit of a specified amount of an ERC20 asset into the AggregateVault from an account, with a deposit fee deducted.
             * @param assets The amount of the asset to be deposited.
             * @param account The address of the account from which the deposit will be made.
             */
            function handleDeposit(uint256 assets, uint256 minOutAfterFees, address account, address sender, address callback)
                external
                payable
                onlyAssetVault
            {
                if (assets == 0) revert AmountEqualsZero();
                if (account == address(0)) revert ZeroAddress();
                AVStorage storage stg = _getStorage();
                uint256 gas = _gasRequirement(callback != address(0));
                if (msg.value < gas * tx.gasprice) revert MinGasRequirement();

                // store request data
                uint256 key = _saveRequest(sender, account, msg.sender, callback, true, assets, minOutAfterFees);

                // send execution gas cost
                TransferUtils.transferNativeAsset(stg.rebalanceKeeper, msg.value);

                _executeHook(HookType.DEPOSIT_HOOK, msg.data[4:]);

                // emit request event
                Emitter(stg.emitter).emitDepositRequest(key, account, msg.sender);
            }
        """

        if not raw_amount:
            raw_amount = self.vault.denomination_token.convert_to_raw(amount)

        vault = self.vault
        from_ = owner
        receiver = owner

        logger.info(
            "Depositing to vault %s, amount %s, raw amount %s, from %s",
            vault.address,
            amount,
            raw_amount,
            from_,
        )

        preview_amount = vault.vault_contract.functions.previewDeposit(raw_amount).call()
        estimated_shares = vault.share_token.convert_to_decimals(preview_amount)

        min_shares = int(preview_amount * (1 - max_slippage))

        logger.info("Estimated %s shares before slippage: %s, slippage set to %s, min amount out %s", vault.share_token.symbol, estimated_shares, max_slippage, min_shares)

        contract = vault.vault_contract

        if not raw_amount:
            assert isinstance(amount, Decimal)
            assert amount > 0
            raw_amount = vault.denomination_token.convert_to_raw(amount)

        if check_enough_token:
            actual_balance_raw = vault.denomination_token.fetch_raw_balance_of(from_)
            assert actual_balance_raw >= raw_amount, f"Not enough token in {from_} to deposit {amount} to {vault.address}, has {actual_balance_raw}, tries to deposit {raw_amount}"

        if check_max_deposit:
            max_deposit = contract.functions.maxDeposit(receiver).call()
            if max_deposit != 0:
                assert raw_amount <= max_deposit, f"Max deposit {max_deposit} is less than {raw_amount}"

        call = contract.functions.deposit(raw_amount, min_shares, receiver)

        return ERC4626DepositRequest(
            vault=self.vault,
            owner=owner,
            to=owner,
            funcs=[call],
            amount=amount,
            raw_amount=raw_amount,
            gas=gas,
            value=Decimal(0.1),
        )
