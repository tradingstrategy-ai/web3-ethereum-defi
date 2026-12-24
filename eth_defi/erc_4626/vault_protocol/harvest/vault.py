"""Harvest Finance vault support."""

import datetime
import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3.contract import Contract

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.chain import get_chain_name
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.token import TokenDetails, fetch_erc20_details
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod
from eth_defi.vault.withdrawal_capacity_readers import harvest_forty_acres_observation

logger = logging.getLogger(__name__)

#: Reviewed Base Harvest deployment that lends through the 40 Acres USDC pool.
HARVEST_FORTY_ACRES_VAULT = (8453, "0xc777031d50f632083be7080e51e390709062263e")
#: Verified USDC denomination for the reviewed Base route.
_HARVEST_FORTY_ACRES_ASSET: HexAddress = HexAddress("0x833589fcd6edb6e08f4c7c32d4f71b54bda02913")
#: VaultV2InKind implementation verified for the reviewed Base proxy.
_HARVEST_FORTY_ACRES_IMPLEMENTATION: HexAddress = HexAddress("0xc74ba1db3140380757d1ea21dac8c8c790c184e8")
#: Active 40 Acres strategy proxy.
_HARVEST_FORTY_ACRES_STRATEGY: HexAddress = HexAddress("0x1d59868d7767d703929393bdab313302840f533c")
#: Verified 40 Acres strategy implementation for the reviewed Base route.
_HARVEST_FORTY_ACRES_STRATEGY_IMPLEMENTATION: HexAddress = HexAddress("0xf9de4e53e87cc73e4f3be9f3cdca23cfb1ed1770")
#: 40 Acres pool used by the reviewed strategy.
_HARVEST_FORTY_ACRES_POOL: HexAddress = HexAddress("0xb99b6df96d4d5448cc0a5b3e0ef7896df9507cf5")


class HarvestVault(ERC4626Vault):
    """Harvest vaults.

    - VaultV1 has underlying strategy contract
    - Each vault has only one strategy
    - Uses a custom proxy pattern not supported by Etherscan family explorers
    - Strategy itself is a proxy
    - Strategy contract inherits from SiloVaultStrategy which contains the main fee logic

    - https://github.com/harvestfi/harvest-strategy-arbitrum/blob/1e53688004af1b31e64fd569f04bf19ec7d4bc16/contracts/base/VaultV1.sol#L18


    Harvest Finance SileVaultStrategy vaults account fees in their profit collection, thus all fees are always reflected in the share price and fees for Harvest Finance are set to zero.
    This may or may not be correct.

    .. code-block:: solidity

            function _liquidateRewards() internal {
            if (!sell()) {
              // Profits can be disabled for possible simplified and rapid exit
              emit ProfitsNotCollected(sell(), false);
              return;
            }
            _handleFee();
            }


          function _handleFee() internal {
            _accrueFee();
            uint256 fee = pendingFee();
            if (fee > 100) {
              _redeem(fee);
              address _underlying = underlying();
              fee = Math.min(fee, IERC20(_underlying).balanceOf(address(this)));
              uint256 balanceIncrease = fee.mul(feeDenominator()).div(totalFeeNumerator());
              _notifyProfitInRewardToken(_underlying, balanceIncrease);
              setUint256(_PENDING_FEE_SLOT, pendingFee().sub(fee));
            }
          }

    """

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment.

        - Example impl https://arbiscan.io/address/0x350856A672e7bF7D7327c8a5e72Ac49833DBfB75#code
        """
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="harvest/VaultV2.json",
        )

    @property
    def name(self) -> str:
        """Fix broken Harvest vault names."""
        name = super().name
        if name == "FARM_USDC":
            return f"Harvest: USDC Vault ({self.vault_address[0:6]})"
        return name

    def has_custom_fees(self) -> bool:
        """Deposit/withdrawal fees."""
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return zero for the reviewed Base USDC deposit route.

        The verified
        `VaultV2InKind implementation <https://sourcify.dev/server/v2/contract/8453/0xc74Ba1db3140380757d1Ea21daC8C8C790c184e8?fields=sources,compilation>`__
        synchronises the strategy before depositing. It requires positive raw
        assets and rounds the share amount down. The bundled token contract
        permits a zero-share mint. When in-kind redemptions are enabled,
        the verified
        `40 Acres strategy <https://sourcify.dev/server/v2/contract/8453/0xF9dE4E53e87cc73e4F3be9f3CdcA23CFb1ed1770?fields=sources,compilation>`__
        accrues fees and refreshes the cached balance in ``syncBalance()``.
        Check both implementations, the denomination and the strategy route
        at the requested block. Enabling ``investOnDeposit()`` delegates
        additional checks to ``invest()`` and ``doHardWork()``.

        The reviewed
        `Arbitrum vault implementation <https://arbiscan.io/address/0x22f6283bb51115db22a9ae7c98b8fedba1a850de#code>`__
        was paused at block 487,039,644. Its
        `Silo strategy <https://arbiscan.io/address/0x573a918f255e751054f7751975d0577cb82f947b#code>`__
        uses a 100-raw-unit threshold to skip part of its investment work.
        Deposit acceptance on that route depends on the delegated state.

        :param block_identifier: Block at which to check the route.
        :return: Zero in USDC units for the reviewed Base route with
            invest-on-deposit disabled, or ``None`` if the floor is unknown.
        """
        if (self.chain_id, self.address.lower()) != HARVEST_FORTY_ACRES_VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if fetch_eip1967_implementation(self.web3, self.address, block) != _HARVEST_FORTY_ACRES_IMPLEMENTATION:
            return None

        vault = get_deployed_contract(self.web3, "harvest/VaultV2InKind.json", self.address)
        if vault.functions.asset().call(block_identifier=block).lower() != _HARVEST_FORTY_ACRES_ASSET:
            return None
        if vault.functions.underlying().call(block_identifier=block).lower() != _HARVEST_FORTY_ACRES_ASSET:
            return None
        if vault.functions.investOnDeposit().call(block_identifier=block):
            return None

        strategy_address = vault.functions.strategy().call(block_identifier=block)
        if strategy_address.lower() != _HARVEST_FORTY_ACRES_STRATEGY:
            return None
        strategy = get_deployed_contract(self.web3, "harvest/FortyAcresLendStrategy.json", strategy_address)
        if fetch_eip1967_implementation(self.web3, strategy_address, block) != _HARVEST_FORTY_ACRES_STRATEGY_IMPLEMENTATION:
            return None
        if strategy.functions.vault().call(block_identifier=block).lower() != self.address.lower():
            return None
        if strategy.functions.underlying().call(block_identifier=block).lower() != _HARVEST_FORTY_ACRES_ASSET:
            return None
        if strategy.functions.eulerVault().call(block_identifier=block).lower() != _HARVEST_FORTY_ACRES_POOL:
            return None

        return Decimal(0)

    def fetch_strategy(self) -> Contract:
        """Fetch the strategy contract used by this vault.

        Example strategy:
        - Impl https://arbiscan.io/address/0x573a918F255E751054f7751975D0577Cb82F947b#code
        - Proxy https://arbiscan.io/address/0x5f19640De4A50e035AB0b50957748bFdEd8F158D#code
        """
        addr = self.vault_contract.functions.strategy().call()
        return get_deployed_erc_4626_contract(
            self.web3,
            addr,
            abi_fname="harvest/SiloVaultStrategy.json",
        )

    def fetch_pending_fee(self) -> int:
        """How many tokens of fee the strategy may collect on next profit taking."""
        return self.strategy.functions.pendingFee().call()

    def fetch_ftoken(self) -> TokenDetails:
        ftoken_addr = self.strategy.functions.fToken().call()
        # Pass the vault's token cache (and the chain id hint it keys on) so this
        # metadata is not re-read over RPC on every vault instance.
        return fetch_erc20_details(
            self.web3,
            ftoken_addr,
            chain_id=self.chain_id,
            cache=self.token_cache,
        )

    @cached_property
    def strategy(self) -> Contract:
        return self.fetch_strategy()

    def fetch_withdrawal_capacity_observation(self, block_identifier: BlockIdentifier) -> dict:
        """Measure the reviewed Base route's immediate USDC liquidity.

        :param block_identifier:
            Resolved block for verifying the active route and reading balances.

        :return:
            Gross cash capacity and the route's structural warning when verified.
        """
        if (self.chain_id, self.address.lower()) == HARVEST_FORTY_ACRES_VAULT:
            return harvest_forty_acres_observation(self, block_identifier)
        return super().fetch_withdrawal_capacity_observation(block_identifier)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta:
        return datetime.timedelta(0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get link to the Harvest Finance app.

        :param referral:
            Optional referral code (not used by Harvest).

        :return:
            URL to the vault on Harvest Finance app.
        """
        chain_name = get_chain_name(self.chain_id).lower()
        return f"https://app.harvest.finance/{chain_name}/{self.vault_address}"
