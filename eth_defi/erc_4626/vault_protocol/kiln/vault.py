"""Kiln OmniVault support.

Kiln OmniVault contracts expose both end-user fees on-chain:

- ``depositFee()`` is a fixed amount in the denomination token's raw units
- ``rewardFee()`` is a percentage of generated rewards, scaled by
  ``100 * 10 ** asset_decimals``

The reward fee is collected by minting vault shares. A deposit fee, when configured,
is deducted from the deposited asset amount. The mixed model cannot be represented by
the protocol-wide :class:`~eth_defi.vault.fee.VaultFeeMode` enum.

- `Kiln administration documentation <https://docs.kiln.fi/v1/kiln-products/omnivaults/how-to-integrate/administration>`__
- `Kiln contract ABI <https://docs.kiln.fi/v1/kiln-products/omnivaults/how-to-integrate/smart-contract-interactions>`__
- `Example vault on Arbiscan <https://arbiscan.io/address/0x19A0F016Ac3989e754ab8216810beD8503bDA37e>`__
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, VaultSpec, WithdrawalPeriod


#: ERC-1967 slot containing the beacon for the reviewed vault proxies.
_KILN_BEACON_SLOT = int.from_bytes(Web3.keccak(text="eip1967.proxy.beacon"), "big") - 1

#: Private _minTotalSupply word in the reviewed ERC-7201 VaultStorage layout.
_KILN_MINIMUM_SUPPLY_SLOT = 0x6BB5A2A0AE924C2EA94F037035A09F65614421E2A7D96C9BCBD59ACDD32E6000 + 5

#: Compound connector's immutable market registry on Arbitrum.
_KILN_COMPOUND_MARKET_REGISTRY = HexAddress("0xF26Dc6992959eE9285994d77eFAe2bD7AA97F66c")

#: Compound's reviewed native USDC market and its verified implementation versions.
_KILN_COMPOUND_MARKET = HexAddress("0x9c4ec768c28520B50860ea7a15bd7213a9fF58bf")
_KILN_COMPOUND_IMPLEMENTATIONS = frozenset({"0x616491636952285f18cb6a973fd33b940fc5e3e7", "0x9398741a8481787ee064293e2da4ad795fa11b7a"})


@dataclass(frozen=True, slots=True)
class _KilnMinimumDepositRoute:
    """Verified vault and connector configuration for a deposit floor."""

    #: Reviewed beacon passed to the proxy constructor.
    beacon: HexAddress
    #: Vault implementation returned by the ERC-1967 beacon.
    implementation: HexAddress
    #: ERC-4626 asset accepted by the vault.
    asset: HexAddress
    #: Registry that resolves the connector name to a delegate-call target.
    registry: HexAddress
    #: Name encoded as bytes32 in the connector registry.
    connector_name: bytes
    #: Reviewed delegate-call target for the deposit.
    connector: HexAddress


#: Known deposit routes keyed by chain and proxy address.
KILN_MINIMUM_DEPOSIT_ROUTES = {
    VaultSpec(1, HexAddress("0xf4918ef824a242602e0d3e5db07ffd4dac4ad3ea")): _KilnMinimumDepositRoute(
        beacon=HexAddress("0x15f7F910e5A8c86e609fd11C58F7342d86d3a25C"),
        implementation=HexAddress("0x0193ba8d74e8c7f51522a25f89c405691406ef20"),
        asset=HexAddress("0x6B175474E89094C44Da98b954EedeAC495271d0F"),
        registry=HexAddress("0xdE63817c82e93499357aE198518f90Ac1bE93A72"),
        connector_name=b"SDAI".ljust(32, b"\0"),
        connector=HexAddress("0x22Fc700401FABbB7de1872461E8733d74e02f88a"),
    ),
    VaultSpec(42161, HexAddress("0x19a0f016ac3989e754ab8216810bed8503bda37e")): _KilnMinimumDepositRoute(
        beacon=HexAddress("0xB03DDF4375E879B8E3bc240527bc55988c975ac4"),
        implementation=HexAddress("0x55a6538ec982abf790e6fe39483a5e19de367324"),
        asset=HexAddress("0xaf88d065e77c8cC2239327C5EDb3A432268e5831"),
        registry=HexAddress("0xDceF4a9535becd16c4ec149980445a4DeA976D89"),
        connector_name=b"COMPOUND_V3".ljust(32, b"\0"),
        connector=HexAddress("0xB1f271411Aecb6cDBbFdf569c987C5F185077Aa0"),
    ),
}


class KilnVault(ERC4626Vault):
    """Read Kiln OmniVault fees.

    Kiln lets each partner configure fees on individual vaults. Reward fees are
    returned as a ratio, such as ``0.20`` for 20%, while the fixed deposit fee
    is exposed separately in denomination-token units.
    """

    def is_whitelisted_deposit(self) -> bool:
        """Kiln deposits have no recipient allowlist; sanctions and pause checks remain onchain.

        :return: ``False`` for the public deposit policy.
        """
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the one-share floor for the reviewed Kiln deposit routes.

        The verified `Ethereum Vault <https://etherscan.io/address/0x0193ba8d74e8c7f51522a25f89c405691406ef20#code>`__
        and `Arbitrum Vault <https://arbiscan.io/address/0x55a6538ec982abf790e6fe39483a5e19de367324#code>`__
        reject zero assets and deposits that round to zero shares. The
        initializer sets a private minimum total share supply. Read that
        guard from the verified storage layout after checking the implementation.
        When existing supply already meets
        that threshold, the fee rate is zero and there is no share-decimal
        offset, ``previewMint(1)`` gives the gross cost of one raw share.
        Both previews include prospective reward-fee share accrual.

        The verified `sDAI connector <https://etherscan.io/address/0x22fc700401fabbb7de1872461e8733d74e02f88a#code>`__
        forwards deposits to `SavingsDai <https://etherscan.io/address/0x83f20f44975d03b1b09e64809b757c47f942beea#code>`__,
        whose mint allows a zero share amount. The verified
        `Compound V3 connector <https://arbiscan.io/address/0xb1f271411aecb6cdbbfdf569c987c5f185077aa0#code>`__
        supplies USDC to the `earlier Comet <https://arbiscan.io/address/0x616491636952285f18cb6a973fd33b940fc5e3e7#code>`__
        or `later Comet <https://arbiscan.io/address/0x9398741a8481787ee064293e2da4ad795fa11b7a#code>`__.
        Both reviewed implementations accept positive base-asset supplies
        even when principal conversion rounds down. Resolve the vault beacon
        and configured connector and market at the observation block.

        :param block_identifier: Block for the route, supply and mint quote.
        :return: DAI or USDC amount for the reviewed configuration,
            or ``None`` when the route or additional amount checks are unresolved.
        """
        route = KILN_MINIMUM_DEPOSIT_ROUTES.get(self.spec)
        if route is None:
            return None

        block = block_identifier if isinstance(block_identifier, int) else self.web3.eth.get_block(block_identifier)["number"]
        beacon_slot = self.web3.eth.get_storage_at(self.address, _KILN_BEACON_SLOT, block_identifier=block)
        beacon = Web3.to_checksum_address(beacon_slot[-20:])
        if beacon != route.beacon:
            return None
        beacon_contract = get_deployed_contract(self.web3, "lagoon/IBeacon.json", beacon)
        if beacon_contract.functions.implementation().call(block_identifier=block).lower() != route.implementation:
            return None

        vault = get_deployed_contract(self.web3, "kiln/Vault.json", self.address).functions
        if vault.asset().call(block_identifier=block) != route.asset or vault.connectorRegistry().call(block_identifier=block) != route.registry:
            return None
        if vault.connectorName().call(block_identifier=block) != route.connector_name or vault.depositFee().call(block_identifier=block) != 0:
            return None
        registry = get_deployed_contract(self.web3, "kiln/ConnectorRegistry.json", route.registry)
        if registry.functions.get(route.connector_name).call(block_identifier=block) != route.connector:
            return None
        if self.chain_id == 42161:
            markets = get_deployed_contract(self.web3, "kiln/MarketRegistry.json", _KILN_COMPOUND_MARKET_REGISTRY)
            if markets.functions.getMarket(route.asset).call(block_identifier=block) != _KILN_COMPOUND_MARKET:
                return None
            if fetch_eip1967_implementation(self.web3, _KILN_COMPOUND_MARKET, block) not in _KILN_COMPOUND_IMPLEMENTATIONS:
                return None

        denomination = self.denomination_token
        if denomination is None or vault.decimals().call(block_identifier=block) != denomination.decimals:
            return None
        minimum_supply = int.from_bytes(self.web3.eth.get_storage_at(self.address, _KILN_MINIMUM_SUPPLY_SLOT, block_identifier=block), "big")
        if vault.totalSupply().call(block_identifier=block) < minimum_supply:
            return None
        raw_minimum = vault.previewMint(1).call(block_identifier=block)
        if raw_minimum <= 0 or vault.previewDeposit(raw_minimum).call(block_identifier=block) <= 0:
            return None
        return denomination.convert_to_decimals(raw_minimum)

    def _fetch_uint256(self, function_signature: str, block_identifier: BlockIdentifier) -> int:
        """Read a no-argument ``uint256`` function without a local ABI file.

        Kiln publishes the complete ABI with its integration documentation. These
        two view methods have stable selectors and the minimal call avoids copying
        a generated ABI JSON file into the repository.

        :param function_signature:
            Canonical Solidity signature of the no-argument function.

        :param block_identifier:
            Block at which to read the fee configuration.

        :return:
            The unscaled ``uint256`` returned by the vault.
        """
        result = self.web3.eth.call(
            {
                "to": self.vault_address,
                "data": Web3.keccak(text=function_signature)[:4],
            },
            block_identifier=block_identifier,
        )
        return int.from_bytes(result, byteorder="big")

    def has_custom_fees(self) -> bool:  # noqa: PLR6301
        """Report Kiln's fixed deposit fee as outside the common percentage model.

        :return:
            Always ``True`` because a fixed asset fee cannot be represented as a
            percentage without choosing a deposit size.
        """
        return True

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:  # noqa: PLR6301, ARG002
        """Return Kiln's management fee.

        Kiln OmniVaults do not configure an annual management fee. The underlying
        lending protocol may have an independent interest-rate spread.

        :param block_identifier:
            Unused because the management fee is structurally zero.

        :return:
            Always ``0.0``.
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float:
        """Read the reward fee as a ratio of generated rewards.

        Kiln stores ``rewardFee()`` using the vault asset's percentage scale of
        ``100 * 10 ** asset_decimals``. The fee is collected by minting shares.

        :param block_identifier:
            Block at which to read the active reward-fee configuration.

        :return:
            A ratio such as ``0.20`` for a 20% reward fee.
        """
        reward_fee = self._fetch_uint256("rewardFee()", block_identifier)
        denomination_token = self.denomination_token
        assert denomination_token is not None, "Kiln vault denomination token is required for reward fee scaling"
        return reward_fee / (100 * 10**denomination_token.decimals)

    def get_deposit_fee(self, block_identifier: BlockIdentifier) -> float | None:  # noqa: PLR6301, ARG002
        """Return ``None`` because Kiln's deposit fee is not percentage based.

        Use :py:meth:`get_deposit_fee_amount` to obtain its exact denomination
        token amount.

        :param block_identifier:
            Unused because the common percentage field is not applicable.

        :return:
            Always ``None``.
        """
        return None

    def get_deposit_fee_amount(self, block_identifier: BlockIdentifier) -> Decimal:
        """Read the fixed deposit fee in denomination-token units.

        :param block_identifier:
            Block at which to read the active deposit-fee configuration.

        :return:
            Fixed fee in human-readable denomination-token units.
        """
        deposit_fee = self._fetch_uint256("depositFee()", block_identifier)
        denomination_token = self.denomination_token
        assert denomination_token is not None, "Kiln vault denomination token is required for deposit fee conversion"
        return denomination_token.convert_to_decimals(deposit_fee)

    def get_estimated_lock_up(self) -> datetime.timedelta:  # noqa: PLR6301
        """Return Kiln's contract-level redemption delay.

        Kiln's published OmniVault ABI has synchronous ``deposit``, ``withdraw``
        and ``redeem`` methods, with no request, queue, cooldown, or withdrawal
        delay methods. This does not guarantee an immediate redemption when the
        underlying lending protocol lacks liquidity or the vault is paused.

        :return:
            Zero, because Kiln does not impose a protocol-level lock-up.
        """
        return datetime.timedelta(0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:  # noqa: PLR6301, ARG002
        """Return Kiln's DeFi product page.

        :param referral:
            Optional referral code, not supported by Kiln's public page.

        :return:
            Kiln's DeFi product URL.
        """
        return "https://www.kiln.fi/defi"
