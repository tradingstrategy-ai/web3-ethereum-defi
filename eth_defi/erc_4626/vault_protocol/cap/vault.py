"""Covered Agent Protocol (CAP) vault support."""

import datetime
import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3.contract import Contract

from eth_defi.abi import ZERO_ADDRESS_STR, fetch_eip1967_implementation, fetch_erc1167_implementation, get_deployed_contract
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault_protocol.yearn.vault import YearnV3Vault

logger = logging.getLogger(__name__)

#: Reviewed Ethereum fractionally reserved vault, strategy and their deployment wiring.
CAP_PARENT_VAULT: HexAddress = HexAddress("0x3ed6aa32c930253fc990de58ff882b9186cd0072")
CAP_PARENT_RECEIVER: HexAddress = HexAddress("0xcccc62962d17b8914c62d74ffb843d73b2a3cccc")
CAP_AAVE_V3_LENDER: HexAddress = HexAddress("0x7d7f72d393f242da6e22d3b970491c06742984ff")
CAP_YEARN_IMPLEMENTATION: HexAddress = HexAddress("0xd8063123bba3b480569244ae66bfe72b6c84b00d")
CAP_AAVE_LENDER_IMPLEMENTATION: HexAddress = HexAddress("0x254a93feff3beef9ca004e913bb5443754e8ab19")
CAP_AAVE_POOL: HexAddress = HexAddress("0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2")
#: Reviewed PoolInstance releases that use the same floor-rounded scaled mint.
CAP_AAVE_POOL_IMPLEMENTATIONS: frozenset[HexAddress] = frozenset(
    {
        HexAddress("0x728a138a4823392c2efa55e028d434f526fe03cf"),
        HexAddress("0x4295fe69b3e978eb511e4558b4407ad871612fcb"),
    }
)
CAP_AAVE_ATOKEN: HexAddress = HexAddress("0x98c23e9d8f34fefb1b7bd6a91b7ff122f4e16f5c")
CAP_AAVE_ATOKEN_IMPLEMENTATION: HexAddress = HexAddress("0xadc45df3cf1584624c97338bef33363bf5b97ada")
CAP_USDC: HexAddress = HexAddress("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48")
CAP_LIMIT_MODULE: HexAddress = HexAddress("0x1e44d0c6792a7eccfaf1a759202ff80f7d3dfbef")
#: Aave liquidity index unit.
_RAY = 10**27
_UINT256_MAX = 2**256 - 1


class CAPVault(YearnV3Vault):
    """Covered Agent Protocol (CAP) vaults.

    - CAP is a covered call yield protocol
    - Uses Yearn V3 vault infrastructure under the hood
    - Vaults are identifiable by the "cap " prefix in their name
    - Example vault: https://etherscan.io/address/0x3ed6aa32c930253fc990de58ff882b9186cd0072
    """

    @cached_property
    def cap_yearn_contract(self) -> Contract:
        """Bind the complete verified CAP Yearn implementation ABI."""
        return get_deployed_contract(self.web3, "cap/CAPYearnV3Vault.json", self.address)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the USDC floor for the reviewed Ethereum CAP deposit routes.

        The `CAP reserve vault <https://etherscan.io/address/0x3ed6aa32c930253fc990de58ff882b9186cd0072#code>`__
        clones `Yearn V3 <https://etherscan.io/address/0xd8063123bba3b480569244ae66bfe72b6c84b00d#code>`__.
        It requires positive shares. Its verified
        `LimitModule <https://etherscan.io/address/0x1e44d0c6792a7eccfaf1a759202ff80f7d3dfbef#code>`__
        admits the configured receiver and can limit deposits for other
        accounts. When auto-allocation is enabled, Yearn forwards idle assets
        to the first strategy, limited by available debt and its capacity.

        The `reviewed Aave strategy <https://etherscan.io/address/0x7d7f72d393f242da6e22d3b970491c06742984ff#code>`__
        uses `TokenizedStrategy <https://etherscan.io/address/0x254a93feff3beef9ca004e913bb5443754e8ab19#code>`__
        for its share conversion and supplies its loose USDC to Aave. The
        `earlier PoolInstance <https://etherscan.io/address/0x728a138a4823392c2efa55e028d434f526fe03cf#code>`__
        and `later PoolInstance <https://etherscan.io/address/0x4295fe69b3e978eb511e4558b4407ad871612fcb#code>`__
        reject supply that rounds to zero scaled shares of the
        `reviewed aToken <https://etherscan.io/address/0xadc45df3cf1584624c97338bef33363bf5b97ada#code>`__.
        The strategy's floor is the higher of its own share floor and the
        asset amount needed to mint a scaled aToken after using its loose
        balance. The reserve vault includes that floor when it allocates to
        the reviewed strategy. Other allocation routes remain unresolved.

        :param block_identifier: Common block for implementation and amount reads.
        :return: Decimal USDC amount, or ``None`` for an unresolved route.
        """
        address = self.vault_address_checksumless
        if self.chain_id != 1 or address not in (CAP_AAVE_V3_LENDER, CAP_PARENT_VAULT):
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if address == CAP_AAVE_V3_LENDER:
            raw_minimum = self._fetch_aave_lender_minimum_raw(block)
        else:
            raw_minimum = self._fetch_cap_parent_minimum_raw(block)
        if raw_minimum is None:
            return None

        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_minimum) if denomination and denomination.address.lower() == CAP_USDC else None

    def _fetch_aave_lender_minimum_raw(self, block_identifier: BlockIdentifier) -> int | None:
        """Read the two share floors for the verified CAP Aave lender.

        :param block_identifier: Common block for every proxy and state read.
        :return: Raw USDC amount, or ``None`` if the route cannot be verified.
        """
        block = block_identifier
        if fetch_eip1967_implementation(self.web3, CAP_AAVE_V3_LENDER, block) != CAP_AAVE_LENDER_IMPLEMENTATION:
            return None

        lender = get_deployed_contract(self.web3, "cap/AaveV3Lender.json", CAP_AAVE_V3_LENDER)
        erc4626 = get_deployed_erc_4626_contract(self.web3, CAP_AAVE_V3_LENDER)
        parent = lender.functions.vault().call(block_identifier=block)
        pool_address = lender.functions.lendingPool().call(block_identifier=block)
        a_token_address = lender.functions.aToken().call(block_identifier=block)
        asset_address = erc4626.functions.asset().call(block_identifier=block)
        if (parent.lower(), pool_address.lower(), a_token_address.lower(), asset_address.lower()) != (CAP_PARENT_VAULT, CAP_AAVE_POOL, CAP_AAVE_ATOKEN, CAP_USDC):
            return None
        if fetch_eip1967_implementation(self.web3, pool_address, block) not in CAP_AAVE_POOL_IMPLEMENTATIONS:
            return None
        if fetch_eip1967_implementation(self.web3, a_token_address, block) != CAP_AAVE_ATOKEN_IMPLEMENTATION:
            return None

        pool = get_deployed_contract(self.web3, "aave_v3/AaveV3PoolInstance.json", pool_address)
        a_token = get_deployed_contract(self.web3, "aave_v3/ATokenInstance.json", a_token_address)
        if pool.functions.getReserveAToken(asset_address).call(block_identifier=block) != a_token_address:
            return None
        if a_token.functions.POOL().call(block_identifier=block) != pool_address or a_token.functions.UNDERLYING_ASSET_ADDRESS().call(block_identifier=block) != asset_address:
            return None

        wrapper_floor = erc4626.functions.previewMint(1).call(block_identifier=block)
        liquidity_index = pool.functions.getReserveNormalizedIncome(asset_address).call(block_identifier=block)
        if wrapper_floor <= 0 or liquidity_index <= 0:
            return None

        # Aave rounds raw * RAY / index down and rejects a zero scaled mint.
        aave_floor = (liquidity_index + _RAY - 1) // _RAY
        loose_balance = lender.functions.balanceOfAsset().call(block_identifier=block)
        return max(wrapper_floor, aave_floor - loose_balance)

    def _fetch_cap_parent_minimum_raw(self, block_identifier: BlockIdentifier) -> int | None:
        """Read the reserve floor with its reviewed allocation policy.

        :param block_identifier: Common block for the clone and strategy reads.
        :return: Raw USDC amount, or ``None`` for an unreviewed route.
        """
        block = block_identifier
        if fetch_erc1167_implementation(self.web3, self.address, block) != CAP_YEARN_IMPLEMENTATION:
            return None

        vault = self.cap_yearn_contract
        module_address = vault.functions.deposit_limit_module().call(block_identifier=block)
        if module_address != ZERO_ADDRESS_STR:
            if module_address.lower() != CAP_LIMIT_MODULE:
                return None
            limit_module = get_deployed_contract(self.web3, "cap/LimitModule.json", module_address)
            if limit_module.functions.vault().call(block_identifier=block).lower() != CAP_PARENT_RECEIVER:
                return None

        if vault.functions.asset().call(block_identifier=block).lower() != CAP_USDC or vault.functions.isShutdown().call(block_identifier=block):
            return None
        parent_floor = vault.functions.previewMint(1).call(block_identifier=block)
        if parent_floor <= 0:
            return None
        if not vault.functions.auto_allocate().call(block_identifier=block):
            return parent_floor

        queue = vault.functions.get_default_queue().call(block_identifier=block)
        if not queue or queue[0].lower() != CAP_AAVE_V3_LENDER:
            return None

        return self._fetch_cap_parent_allocation_minimum_raw(parent_floor, queue[0], block)

    def _fetch_cap_parent_allocation_minimum_raw(self, parent_floor: int, lender_address: HexAddress, block_identifier: BlockIdentifier) -> int | None:
        """Apply Yearn's debt and idle bounds to the first strategy floor.

        :param parent_floor: Raw USDC needed to mint one reserve vault share.
        :param lender_address: Reviewed first strategy, in checksum form.
        :param block_identifier: Common block for Yearn and strategy reads.
        :return: Raw USDC amount, or ``None`` if an allocation cannot reach
            the nested strategy's floor.
        """
        vault = self.cap_yearn_contract
        block = block_identifier
        _, _, current_debt, max_debt = vault.functions.strategies(lender_address).call(block_identifier=block)
        if current_debt == _UINT256_MAX:
            # Yearn rejects the allocation when the requested debt already equals current debt.
            return None
        if max_debt < current_debt:
            return parent_floor

        lender = get_deployed_erc_4626_contract(self.web3, lender_address)
        lender_capacity = lender.functions.maxDeposit(self.address).call(block_identifier=block)
        allocation_capacity = min(max_debt - current_debt, lender_capacity)
        total_idle = vault.functions.totalIdle().call(block_identifier=block)
        minimum_idle = vault.functions.minimum_total_idle().call(block_identifier=block)
        forwarded = min(allocation_capacity, max(0, total_idle + parent_floor - minimum_idle))
        if forwarded == 0:
            return parent_floor

        lender_floor = self._fetch_aave_lender_minimum_raw(block)
        if lender_floor is None or allocation_capacity < lender_floor:
            return None

        # The vault can pass the required amount only after topping up its idle reserve.
        return max(parent_floor, minimum_idle + lender_floor - total_idle)

    def has_custom_fees(self) -> bool:
        """CAP vaults do not have explicit deposit/withdrawal fees."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Get the current management fee.

        Fees are internalised in the share price.

        :return:
            0.0 as fees are built into returns
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee.

        Fees are internalised in the share price.

        :return:
            0.0 as fees are built into returns
        """
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta:
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link."""
        return f"https://cap.app/asset/1/USDC"
