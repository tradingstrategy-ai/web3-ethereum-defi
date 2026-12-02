"""Brink vault support.

Brink is a DeFi protocol providing yield-bearing vaults on Mantle and other chains.

- Homepage: https://brink.money/
- App: https://brink.money/app
- Documentation: https://doc.brink.money/
- Twitter: https://x.com/BrinkDotMoney
- Example vault: https://mantlescan.xyz/address/0xE12EED61E7cC36E4CF3304B8220b433f1fD6e254

BrinkVault uses modified events instead of standard ERC-4626:
- DepositFunds(uint256 assetBalance) instead of Deposit
- WithdrawFunds(uint256 assetBalance) instead of Withdraw

Fees are internalised in the share price. No explicit fee getter functions are exposed on-chain.
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: The reviewed Mantle Brink vault and denomination.
_BRINK_CHAIN_ID = 5000
_BRINK_VAULT_ADDRESS = HexAddress("0xe12eed61e7cc36e4cf3304b8220b433f1fd6e254")
_BRINK_ASSET_ADDRESS = HexAddress("0x5d3a1ff2b6bab83b63cd9ad0787074081a52ef34")

#: Brink stores allocation weights in basis points.
_BRINK_TOTAL_WEIGHT = 10_000

#: Lendle uses 27 decimal places for the liquidity index.
_RAY = 10**27

#: Lendle ReserveConfiguration bits for active, frozen and paused reserves.
_LENDLE_RESERVE_ACTIVE = 1 << 56
_LENDLE_RESERVE_FROZEN_OR_PAUSED = (1 << 57) | (1 << 60)

#: Verified strategy routes as (reserve proxy, pool implementation, aToken proxy, aToken implementation).
_BRINK_STRATEGY_ROUTES: dict[str, tuple[str, str, str, str]] = {
    "0x289c188a3058cb1c5a79633e7ff7234964467b8d": (
        "0x42c5ebfd934923cc2ab6a3fd91a0d92b6064dfbc",
        "0x0a07647d0383870d0138c876ce200783189d1a66",
        "0xd37101aad875ee1b1c630cb080752ae19ae284ac",
        "0x9f971bf2bb5c1dfd93e332b00e5c458c9f11e7d5",
    ),
    "0x5a16ba3465ea1af8761dd5944e6facf2be505d15": (
        "0xa11a13de301c3f17c3892786720179750a25450a",
        "0x6b5e61bf8188decaf0765b813920d14a904b2e68",
        "0x59b2f0aae2128610b0aa8f10f46337c039c589c6",
        "0x8822fb41753d654f02a016e68d0b9764c0a3b9ae",
    ),
    "0x66ee2a4d5aa4cb31c5801b542c219392234a1adf": (
        "0xecce86d3d3f1b33fe34794708b7074cde4abe9d4",
        "0x19a74247863969124e50d37f6fc872597421f7f9",
        "0x6b45202af001b7c89df38d9a9bcb1e3f1f286ab2",
        "0xf00f3499eef624a9c4aaa8108a47db473f70325d",
    ),
    "0x78a9a74f2770c4a9a58383fb7807d22688f08895": (
        "0xee50fb458a41c628e970657e6d0f01728c64545d",
        "0x7278b64f1936943690dbe7b6191902136f9e4a79",
        "0x422028e5af77909c6ae37ff9afa413916635bee4",
        "0x861c91dd9dd5e6736332c186cb6b07069cf0dcf2",
    ),
    "0x020e427a7b8fcd0caa634b74c0b4d211863a3d83": (
        "0xa9c90b947a45e70451a9c16a8d5bec2f855dbd1d",
        "0x054e7621541cdc4c7946766531a316bac17a3e27",
        "0x0abc61618a2e35c5cda43bf6c51164f3e799fa29",
        "0x9bbf5c80e450a2c02d2c31c1e9d2d3539713a56a",
    ),
}


class BrinkVault(ERC4626Vault):
    """Brink vault.

    Brink vaults are ERC4626-compliant yield-bearing vaults that use modified events
    (DepositFunds/WithdrawFunds) instead of standard ERC-4626 Deposit/Withdraw events.

    - Homepage: https://brink.money/
    - App: https://brink.money/app
    - Documentation: https://doc.brink.money/
    - Twitter: https://x.com/BrinkDotMoney
    - Example vault: https://mantlescan.xyz/address/0xE12EED61E7cC36E4CF3304B8220b433f1fD6e254
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the weighted USDe deposit floor of the reviewed Mantle vault.

        The verified `Brink vault
        <https://mantlescan.xyz/address/0xe12eed61e7cc36e4cf3304b8220b433f1fd6e254#code>`__
        gives each strategy ``floor(assets * weight / 10_000)`` raw USDe. Its
        `Lendle strategies
        <https://mantlescan.xyz/address/0x289c188a3058cb1c5a79633e7ff7234964467b8d#code>`__
        forward each slice to a `Lendle pool
        <https://mantlescan.xyz/address/0x7278b64f1936943690dbe7b6191902136f9e4a79#code>`__.
        Supply requires positive assets and a positive scaled ``aToken`` mint.
        The verified `aToken
        <https://mantlescan.xyz/address/0x861c91dd9dd5e6736332c186cb6b07069cf0dcf2#code>`__
        uses half-up division, so its smallest raw slice is the liquidity
        index divided by twice the 27-decimal scale, rounded up. Round up the
        inverse of each strategy's weight and take the largest result.

        ``getReserveNormalizedIncome`` uses the same block timestamp and
        liquidity index as the pool's supply accrual. Check the vault, all
        active strategy routes, and both proxy implementations at that block.
        The ABI inventory lists the five reviewed routes and their source.

        :param block_identifier: Block for allocation, reserve and index reads.
        :return: Decimal USDe minimum, or ``None`` for an unavailable reserve,
            unsupported route or missing denomination metadata.
        """
        if self.chain_id != _BRINK_CHAIN_ID or self.address.lower() != _BRINK_VAULT_ADDRESS:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if not self.web3.eth.get_code(self.address, block_identifier=block):
            return None

        vault = get_deployed_contract(self.web3, "brink/BrinkVault.json", self.address)
        asset = vault.functions.asset().call(block_identifier=block)
        if asset.lower() != _BRINK_ASSET_ADDRESS:
            return None

        strategy_count = vault.functions.numberOfStrategies().call(block_identifier=block)
        if strategy_count <= 0:
            return None

        total_weight = 0
        minimum_deposit_raw = 0
        denomination = self.denomination_token
        if denomination is None or denomination.address.lower() != _BRINK_ASSET_ADDRESS:
            return None

        for index in range(strategy_count):
            strategy_address, weight = vault.functions.strategyConfigs(index).call(block_identifier=block)
            strategy_address = strategy_address.lower()
            route = _BRINK_STRATEGY_ROUTES.get(strategy_address)
            if route is None or weight <= 0:
                return None

            reserve_address, pool_implementation, expected_atoken, atoken_implementation = route
            strategy = get_deployed_contract(self.web3, "brink/LendleStrategy.json", strategy_address)
            if strategy.functions.asset().call(block_identifier=block).lower() != _BRINK_ASSET_ADDRESS:
                return None
            if strategy.functions.brinkVault().call(block_identifier=block).lower() != _BRINK_VAULT_ADDRESS:
                return None

            reserve = strategy.functions.reserve().call(block_identifier=block).lower()
            if reserve != reserve_address:
                return None
            if fetch_eip1967_implementation(self.web3, reserve, block).lower() != pool_implementation:
                return None

            pool = get_deployed_contract(self.web3, "brink/PoolInstance.json", reserve)
            (configuration,) = pool.functions.getConfiguration(asset).call(block_identifier=block)
            if not configuration & _LENDLE_RESERVE_ACTIVE or configuration & _LENDLE_RESERVE_FROZEN_OR_PAUSED:
                return None

            atoken = pool.functions.getReserveAToken(asset).call(block_identifier=block).lower()
            if atoken != expected_atoken:
                return None
            if fetch_eip1967_implementation(self.web3, atoken, block).lower() != atoken_implementation:
                return None

            normalised_income = pool.functions.getReserveNormalizedIncome(asset).call(block_identifier=block)
            if normalised_income <= 0:
                return None

            # Lendle's half-up ray division must leave at least one scaled unit.
            minimum_strategy_slice = max(1, (normalised_income + 2 * _RAY - 1) // (2 * _RAY))
            strategy_floor = (minimum_strategy_slice * _BRINK_TOTAL_WEIGHT + weight - 1) // weight
            minimum_deposit_raw = max(minimum_deposit_raw, strategy_floor)
            total_weight += weight

        if total_weight != _BRINK_TOTAL_WEIGHT:
            return None

        return denomination.convert_to_decimals(minimum_deposit_raw)

    def has_custom_fees(self) -> bool:
        """Brink vaults do not expose explicit fee getters on-chain."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get management fee.

        Fees are internalised in the share price. No explicit fee getter available on-chain.
        """
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get performance fee.

        Fees are internalised in the share price. No explicit fee getter available on-chain.
        """
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period.

        Brink vaults support instant redemption.
        """
        return None

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Report Brink's direct redemption path.

        Brink does not implement a withdrawal request, cooldown, or epoch for
        this ERC-4626 vault adapter. See the `Brink application
        <https://brink.money/app>`__ for an example vault interface.

        :return:
            A zero-length ``instant`` period.
        """
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get link to the vault page.

        Returns a link to the Brink app.
        """
        return "https://brink.money/app"
