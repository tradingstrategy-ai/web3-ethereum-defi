"""Aave ERC-4626 vault support."""

import datetime
import logging
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3
from web3.contract import Contract

from eth_defi.abi import ZERO_ADDRESS_STR, fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.aave.tags import get_strategy_tags as get_aave_strategy_tags
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod
from eth_defi.vault.strategy_tag import StrategyTag

logger = logging.getLogger(__name__)

UINT256_RETURN_SIZE = 32

#: Reviewed Ethereum Core USDC Tokenization Spoke and its Hub implementation.
CORE_USDC_SPOKE = HexAddress("0x531e90a2376902de8915789fcc1075e3b0c153e7")
CORE_USDC_SPOKE_IMPLEMENTATION = HexAddress("0x1ee96dcb226cccf609c80dc394badcbf47d05326")
CORE_USDC_HUB_IMPLEMENTATION = HexAddress("0xfe89fd96f270ac3c0f11921af0390dbb1340f704")
#: Scale used by the Aave V3 liquidity index.
RAY = 10**27


@dataclass(frozen=True, slots=True)
class AaveV3MinimumDepositRoute:
    """An exact ATokenVault deployment and its underlying Aave reserve."""

    #: Verified implementation behind the ATokenVault proxy.
    wrapper_implementation: HexAddress
    #: ERC-20 asset supplied to the reserve.
    asset: HexAddress
    #: Aave V3 pool proxy for this market.
    pool: HexAddress
    #: Interest-bearing reserve token.
    atoken: HexAddress
    #: Complete verified wrapper ABI.
    abi_fname: str


@dataclass(frozen=True, slots=True)
class AaveV4MinimumDepositRoute:
    """An exact Tokenization Spoke, Hub and asset tuple."""

    #: Verified implementation behind the Tokenization Spoke.
    spoke_implementation: HexAddress
    #: Liquidity Hub proxy used by the Spoke.
    hub: HexAddress
    #: Verified Hub implementation with the reviewed share rounding.
    hub_implementation: HexAddress
    #: ERC-20 asset supplied through the Spoke.
    asset: HexAddress


# These routes are the Aave catalogue deployments whose wrapper and delegated
# reserve implementations were checked against verified explorer records.
# Other Aave classifications remain readable but report an unknown floor.
AAVE_V3_MINIMUM_DEPOSIT_ROUTES: dict[tuple[int, HexAddress], AaveV3MinimumDepositRoute] = {
    (1, HexAddress("0x04da4b99ffc82f0e44ded14c3539a6fdad08e2fe")): AaveV3MinimumDepositRoute(
        HexAddress("0x82ef58224dff29e6f61000cdbb99e6e37aa3ac6d"),
        HexAddress("0xdac17f958d2ee523a2206206994597c13d831ec7"),
        HexAddress("0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"),
        HexAddress("0x23878914efe38d27c4d67ab83ed1b93a74d4086a"),
        "aave/ATokenVault.json",
    ),
    (100, HexAddress("0x9f40ca84a70685d2c48003b9dec27b3d98ace348")): AaveV3MinimumDepositRoute(
        HexAddress("0xa7249e2902b956e7127df56bf45d58cff610d832"),
        HexAddress("0xcb444e90d8198415266c6a2724b7900fb12fc56e"),
        HexAddress("0xb50201558b00496a145fe76f7424749556e326d8"),
        HexAddress("0xedbc7449a9b594ca4e053d9737ec5dc4cbccbfb2"),
        "aave/ATokenVault.json",
    ),
    (42161, HexAddress("0x03ee88c9769f2c61a93f1cbaffe89549a9405df1")): AaveV3MinimumDepositRoute(
        HexAddress("0xbfe095c086367c46f8460554199f06142ad5f4ea"),
        HexAddress("0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9"),
        HexAddress("0x794a61358d6845594f94dc1db02a252b5b4814ad"),
        HexAddress("0x6ab707aca953edaefbc4fd23ba73294241490620"),
        "aave/ATokenVaultMerklRewardClaimer.json",
    ),
    (42161, HexAddress("0x68f30a3f6b95c0e7c526d7c480590d86952c7fd9")): AaveV3MinimumDepositRoute(
        HexAddress("0xc2b360e88c2b9f8ae33d4645cd384c8fb642c9c5"),
        HexAddress("0xaf88d065e77c8cc2239327c5edb3a432268e5831"),
        HexAddress("0x794a61358d6845594f94dc1db02a252b5b4814ad"),
        HexAddress("0x724dc807b04555b71ed48a6896b6f41593b8c637"),
        "aave/ATokenVaultMerklRewardClaimer.json",
    ),
    (42161, HexAddress("0x750763ea6f9135d1035951c7c6f7b46364a2f5c1")): AaveV3MinimumDepositRoute(
        HexAddress("0xe2f31545e6ca4dde7549d683eacf035b89039d34"),
        HexAddress("0xaf88d065e77c8cc2239327c5edb3a432268e5831"),
        HexAddress("0x794a61358d6845594f94dc1db02a252b5b4814ad"),
        HexAddress("0x724dc807b04555b71ed48a6896b6f41593b8c637"),
        "aave/ATokenVault.json",
    ),
    (42161, HexAddress("0xffa8a407f067f44fb06de7fae075c8857346a94e")): AaveV3MinimumDepositRoute(
        HexAddress("0x08a9b4aeae7eb7ba8f2354750b577bd3c15fe741"),
        HexAddress("0x7dff72693f6a4149b17e7c6314655f6a9f7c8b33"),
        HexAddress("0x794a61358d6845594f94dc1db02a252b5b4814ad"),
        HexAddress("0xebe517846d0f36eced99c735cbf6131e1feb775d"),
        "aave/ATokenVaultMerklRewardClaimer.json",
    ),
    (56, HexAddress("0x010190578dffba6380f30b5c7c0b3b9aee7d9cc1")): AaveV3MinimumDepositRoute(
        HexAddress("0x21cfee84158fde9ddb89f3404e2ec2148d3f0b91"),
        HexAddress("0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"),
        HexAddress("0x6807dc923806fe8fd134338eabca509979a7e0cb"),
        HexAddress("0x9b00a09492a626678e5a3009982191586c444df9"),
        "aave/ATokenVault.json",
    ),
    (56, HexAddress("0x36b22e03bc9f8d08109ca4bb36241e3bfb7077fa")): AaveV3MinimumDepositRoute(
        HexAddress("0xd311d97bbd853915ea7cb0526a0b5ce0a6bfd274"),
        HexAddress("0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d"),
        HexAddress("0x6807dc923806fe8fd134338eabca509979a7e0cb"),
        HexAddress("0x00901a076785e0906d1028c7d6372d247bec7d61"),
        "aave/ATokenVault.json",
    ),
    (56, HexAddress("0x50cff7e5c7d76a1e8a089625178614c0de63cbe8")): AaveV3MinimumDepositRoute(
        HexAddress("0xd22c20f952f958b9df3c7e2f9eb63c4c92b2a0a5"),
        HexAddress("0x55d398326f99059ff775485246999027b3197955"),
        HexAddress("0x6807dc923806fe8fd134338eabca509979a7e0cb"),
        HexAddress("0xa9251ca9de909cb71783723713b21e4233fbf1b1"),
        "aave/ATokenVault.json",
    ),
    (56, HexAddress("0xfdeb3cf6f7ead01d9c6468dce89082021ecb1238")): AaveV3MinimumDepositRoute(
        HexAddress("0x0eeb3c25acbb3b8379e8dd752dee10d67a848ad9"),
        HexAddress("0xc5f0f7b66764f6ec8c8dff7ba683102295e16409"),
        HexAddress("0x6807dc923806fe8fd134338eabca509979a7e0cb"),
        HexAddress("0x75bd1a659bdc62e4c313950d44a2416fab43e785"),
        "aave/ATokenVault.json",
    ),
    (8453, HexAddress("0x0fa3c7bbc28aae2391effc853b33a77e24db65d8")): AaveV3MinimumDepositRoute(
        HexAddress("0x7becde34344abc0f52ffcb8a02ab4d97cc228f12"),
        HexAddress("0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"),
        HexAddress("0xa238dd80c259a72e81d7e4664a9801593f98d1c5"),
        HexAddress("0x4e65fe4dba92790696d040ac24aa414708f5c0ab"),
        "aave/ATokenVault.json",
    ),
}

AAVE_V3_POOL_IMPLEMENTATIONS_BY_CHAIN: dict[int, frozenset[HexAddress]] = {
    1: frozenset({HexAddress("0x4295fe69b3e978eb511e4558b4407ad871612fcb"), HexAddress("0x728a138a4823392c2efa55e028d434f526fe03cf")}),
    100: frozenset({HexAddress("0x7f0d7d67683c30e5aefc9a13b35cd3db181a5889")}),
    42161: frozenset({HexAddress("0xa6e7d235a5b2fc7811d10669bbe20fa14b658a1e"), HexAddress("0xf05fd3cc911b4c5e36e53c00354f645e22922c9a")}),
    56: frozenset({HexAddress("0x35a50dbe75228e4f02608472a47f5548ed2c549f"), HexAddress("0x5e2b0fcc5b9734c7ec0a03401ee9e6805f783b6d")}),
    8453: frozenset({HexAddress("0xf248dd0adb01e78043e8a423b8504c8129f11918"), HexAddress("0xa4abc5fcba6d0d7e3d144d6dbf6cb6128599dfdb")}),
}

AAVE_V3_ATOKEN_IMPLEMENTATIONS_BY_CHAIN: dict[int, frozenset[HexAddress]] = {
    1: frozenset({HexAddress("0xadc45df3cf1584624c97338bef33363bf5b97ada")}),
    100: frozenset({HexAddress("0xce579ae642e40f8356a9f538c6db4e2ea91c5850")}),
    42161: frozenset({HexAddress("0xadcb7e98a462aa2375d03145083ee68a2148f077")}),
    56: frozenset({HexAddress("0x7e199fc666368d95b9eaefa7d2d8081acab74134")}),
    8453: frozenset({HexAddress("0x273e4b97c3f5280aff4949aa19a27ff54968458d")}),
}

AAVE_V4_MINIMUM_DEPOSIT_ROUTES: dict[tuple[int, HexAddress], AaveV4MinimumDepositRoute] = {
    (1, HexAddress("0x2226749630775ee20230ad65214fb339087ef30d")): AaveV4MinimumDepositRoute(
        HexAddress("0x086e79833e49c0487cb4667704031adf0227254f"),
        HexAddress("0xcca852bc40e560adc3b1cc58ca5b55638ce826c9"),
        CORE_USDC_HUB_IMPLEMENTATION,
        HexAddress("0xcacd6fd266af91b8aed52accc382b4e165586e29"),
    ),
    (1, HexAddress("0x378b4a7c394e22bd562f66eb612165893533c124")): AaveV4MinimumDepositRoute(
        HexAddress("0xc3290708401c194cf01fc04c80a4ba0ac6f80fec"),
        HexAddress("0x62d63197660c080236193ca60b70e49a08e90368"),
        HexAddress("0x5471419839a8c1c03683e7e1bd525539180e0c18"),
        HexAddress("0xe343167631d89b6ffc58b88d6b7fb0228795491d"),
    ),
    (1, CORE_USDC_SPOKE): AaveV4MinimumDepositRoute(
        CORE_USDC_SPOKE_IMPLEMENTATION,
        HexAddress("0xcca852bc40e560adc3b1cc58ca5b55638ce826c9"),
        CORE_USDC_HUB_IMPLEMENTATION,
        HexAddress("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"),
    ),
    (1, HexAddress("0x5ec44a70f309854fe04d495cfe1b5da63dd1cc73")): AaveV4MinimumDepositRoute(
        HexAddress("0x03d5f18fdf82c2a9ea32a7a731e18b2544f6ebe8"),
        HexAddress("0xcca852bc40e560adc3b1cc58ca5b55638ce826c9"),
        CORE_USDC_HUB_IMPLEMENTATION,
        HexAddress("0xdac17f958d2ee523a2206206994597c13d831ec7"),
    ),
    (1, HexAddress("0xac2435e3c25e8246870d33ce0a26988a46d5db68")): AaveV4MinimumDepositRoute(
        HexAddress("0x992266a94dff038ebc0e132c65c4536594326a21"),
        HexAddress("0xcca852bc40e560adc3b1cc58ca5b55638ce826c9"),
        CORE_USDC_HUB_IMPLEMENTATION,
        HexAddress("0xe343167631d89b6ffc58b88d6b7fb0228795491d"),
    ),
}


class AaveVault(ERC4626Vault):
    """Aave V3 ATokenVault and V4 Tokenization Spoke vaults.

    An Aave V3 ``ATokenVault`` wraps an interest-bearing Aave aToken into
    ERC-4626 shares and may charge a fee on earned yield. Aave v4 reorganises
    liquidity around a central :term:`Liquidity Hub` and modular :term:`Spokes`.
    A ``TokenizationSpoke`` tokenises a deposit of a Hub asset into fungible
    ``wa{Hub}{Asset}`` ERC-20 shares (e.g. ``waCoreUSDC``, ``waPrimeWETH``).
    Spoke yield accrues in the share price without a spoke-level fee.

    - Aave: https://aave.com/
    - Aave V3 ATokenVault: https://github.com/aave/aave-vault
    - Aave v4 docs: https://aave.com/docs/aave-v4
    - Tokenization Spoke audit (ChainSecurity, Feb 2026):
      https://github.com/aave/aave-v4/blob/main/audits/2026-02-10_TokenizationSpoke_ChainSecurity.pdf
    - Smart contracts: https://github.com/aave/aave-v4
    - Address registry (bgd-labs): https://github.com/bgd-labs/aave-address-book
    - Example ``CORE_USDC`` spoke:
      https://etherscan.io/address/0x531E90a2376902DE8915789Fcc1075e3B0c153E7

    V3 ATokenVault deployments are identified through a chain-aware address
    registry. V4 spokes are identified through the spoke-specific
    ``SPOKE_REVISION()`` accessor in
    :py:func:`eth_defi.erc_4626.classification.identify_vault_features`.

    .. note::

        Lending available-liquidity and utilisation metrics are intentionally not
        implemented yet, so ``aave_like`` is deliberately left out of
        :py:data:`eth_defi.erc_4626.core.LENDING_PROTOCOL_FEATURES`. Withdrawals are
        subject to Hub liquidity, but the spoke does not custody the underlying token
        (it forwards deposits to the Hub via ``Hub.add()``), so the idle-balance pattern
        used by other lending vaults (``asset().balanceOf(spoke)``) would report zero
        liquidity / 100% utilisation. Correct figures require Hub-level introspection;
        until that is implemented these metrics are unsupported. This matches the
        existing ZeroLend (Aave v3 fork) integration.
    """

    def get_strategy_tags(self) -> set[StrategyTag]:
        """Return automatic lending plus any maintained Aave tags.

        Aave vaults are lending products by construction. Address-specific
        classifications are merged in by the Aave tag registry.

        :return:
            Strategy tags including :attr:`StrategyTag.lending`.
        """
        return get_aave_strategy_tags(self.vault_address)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read a source-derived minimum for reviewed Aave V3 and V4 routes.

        The standard V3 ERC-4626 deposit accepts the wrapper's underlying
        ``asset()``. Verified V3 ``ATokenVault.deposit()`` calls
        ``_handleDeposit()``, floors shares with ``previewDeposit()``,
        rejects ``ZERO_SHARES``, then
        supplies the upward-rounded asset amount from ``_convertToAssets`` to
        Aave. The Aave V3 Pool and aToken implementations reject a supply whose
        scaled aToken mint amount is zero. One scaled unit needs at least
        ``S = ceil(getReserveNormalizedIncome(asset) / 1e27)`` raw assets.
        The smallest wrapper share count whose upward-rounded asset cost
        reaches S is ``convertToShares(S - 1) + 1``. The wrapper's
        ``previewMint()`` gives its raw asset floor, which must still mint
        enough shares if the preview was capped. The wrapper's yield-accrual hook does not
        change the conversion rate: ``totalAssets()`` already subtracts
        ``getClaimableFees()``, including the unaccrued yield fee.

        Verified V4 ``TokenizationSpoke.deposit()`` forwards its underlying
        asset amount to ``Hub.add()``. The Hub requires a positive amount and
        rejects an add that rounds down to zero Hub shares. ``previewMint(1)``
        uses the Hub's upward-rounded ``previewAddByShares(1)`` result.

        Exact deployment and implementation records constrain this reader to
        reviewed routes: `ATokenVault on Ethereum
        <https://etherscan.io/address/0x82ef58224dff29e6f61000cdbb99e6e37aa3ac6d#code>`__,
        `ATokenVault on BNB Chain
        <https://bscscan.com/address/0x21cfee84158fde9ddb89f3404e2ec2148d3f0b91#code>`__,
        `the Arbitrum Merkl wrapper
        <https://arbiscan.io/address/0xbfe095c086367c46f8460554199f06142ad5f4ea#code>`__,
        and other verified wrappers including `Gnosis
        <https://gnosisscan.io/address/0xa7249e2902b956e7127df56bf45d58cff610d832#code>`__,
        `Arbitrum ATokenVault
        <https://arbiscan.io/address/0xe2f31545e6ca4dde7549d683eacf035b89039d34#code>`__,
        `Arbitrum Merkl USDC
        <https://arbiscan.io/address/0xc2b360e88c2b9f8ae33d4645cd384c8fb642c9c5#code>`__
        and `Arbitrum Merkl GHO
        <https://arbiscan.io/address/0x08a9b4aeae7eb7ba8f2354750b577bd3c15fe741#code>`__,
        `BSC USDC ATokenVault
        <https://bscscan.com/address/0xd311d97bbd853915ea7cb0526a0b5ce0a6bfd274#code>`__,
        `BSC USDT ATokenVault
        <https://bscscan.com/address/0xd22c20f952f958b9df3c7e2f9eb63c4c92b2a0a5#code>`__,
        `BSC FDUSD ATokenVault
        <https://bscscan.com/address/0x0eeb3c25acbb3b8379e8dd752dee10d67a848ad9#code>`__,
        and `Base <https://basescan.org/address/0x7becde34344abc0f52ffcb8a02ab4d97cc228f12#code>`__.
        The ABI provenance table is in ``eth_defi/abi/aave/README.md``. Verified
        Pool and aToken implementation records cover Ethereum
        (`Pool <https://etherscan.io/address/0x4295fe69b3e978eb511e4558b4407ad871612fcb#code>`__,
        `older Pool <https://etherscan.io/address/0x728a138a4823392c2efa55e028d434f526fe03cf#code>`__,
        `aToken <https://etherscan.io/address/0xadc45df3cf1584624c97338bef33363bf5b97ada#code>`__),
        Gnosis (`Pool <https://gnosisscan.io/address/0x7f0d7d67683c30e5aefc9a13b35cd3db181a5889#code>`__,
        `aToken <https://gnosisscan.io/address/0xce579ae642e40f8356a9f538c6db4e2ea91c5850#code>`__),
        Arbitrum (`Pool <https://arbiscan.io/address/0xa6e7d235a5b2fc7811d10669bbe20fa14b658a1e#code>`__,
        `older Pool <https://arbiscan.io/address/0xf05fd3cc911b4c5e36e53c00354f645e22922c9a#code>`__,
        `aToken <https://arbiscan.io/address/0xadcb7e98a462aa2375d03145083ee68a2148f077#code>`__),
        BNB Chain (`Pool <https://bscscan.com/address/0x35a50dbe75228e4f02608472a47f5548ed2c549f#code>`__,
        `older Pool <https://bscscan.com/address/0x5e2b0fcc5b9734c7ec0a03401ee9e6805f783b6d#code>`__,
        `aToken <https://bscscan.com/address/0x7e199fc666368d95b9eaefa7d2d8081acab74134#code>`__),
        and Base (`Pool <https://basescan.org/address/0xf248dd0adb01e78043e8a423b8504c8129f11918#code>`__,
        `older Pool <https://basescan.org/address/0xa4abc5fcba6d0d7e3d144d6dbf6cb6128599dfdb#code>`__,
        `aToken <https://basescan.org/address/0x273e4b97c3f5280aff4949aa19a27ff54968458d#code>`__).
        The five verified V4 Spokes use the Core Hub or Global Dollar Hub:
        `Core frxUSD Spoke
        <https://etherscan.io/address/0x086e79833e49c0487cb4667704031adf0227254f#code>`__,
        `Core USDC Spoke
        <https://etherscan.io/address/0x1ee96dcb226cccf609c80dc394badcbf47d05326#code>`__,
        `Core USDT Spoke
        <https://etherscan.io/address/0x03d5f18fdf82c2a9ea32a7a731e18b2544f6ebe8#code>`__,
        `Core USDG Spoke
        <https://etherscan.io/address/0x992266a94dff038ebc0e132c65c4536594326a21#code>`__,
        `Core Hub
        <https://etherscan.io/address/0xfe89fd96f270ac3c0f11921af0390dbb1340f704#code>`__,
        plus the `Global Dollar Spoke
        <https://etherscan.io/address/0xc3290708401c194cf01fc04c80a4ba0ac6f80fec#code>`__
        and `Hub
        <https://etherscan.io/address/0x5471419839a8c1c03683e7e1bd525539180e0c18#code>`__.

        :param block_identifier: Block shared by every wrapper, Pool, aToken
            or Hub implementation check and conversion read.
        :return: Minimum amount in the denomination token, or ``None`` when
            the deployment, implementation, reserve identity or current cap is
            outside the verified route.
        """
        route_key = (self.chain_id, self.vault_address_checksumless)
        v3_route = AAVE_V3_MINIMUM_DEPOSIT_ROUTES.get(route_key)
        v4_route = AAVE_V4_MINIMUM_DEPOSIT_ROUTES.get(route_key)
        if v3_route is None and v4_route is None:
            return None

        block = block_identifier if isinstance(block_identifier, int) else self.web3.eth.get_block(block_identifier)["number"]
        if v3_route is not None:
            return self._fetch_v3_minimum_deposit(v3_route, block)
        return self._fetch_v4_minimum_deposit(v4_route, block)

    def _fetch_v3_minimum_deposit(self, route: AaveV3MinimumDepositRoute, block_identifier: BlockIdentifier) -> Decimal | None:
        """Derive the wrapper amount that supplies at least one Aave scaled unit.

        :param route: Verified wrapper and reserve addresses for this deployment.
        :param block_identifier: Block shared by the complete read path.
        :return: Minimum denomination-token amount, or ``None`` if a verified
            dependency changed, the reserve is unavailable, or capacity binds.
        """
        if fetch_eip1967_implementation(self.web3, self.address, block_identifier) != route.wrapper_implementation:
            return None

        wrapper = get_deployed_contract(self.web3, route.abi_fname, self.address)
        functions = wrapper.functions
        asset = functions.asset().call(block_identifier=block_identifier)
        pool_address = functions.AAVE_POOL().call(block_identifier=block_identifier)
        atoken_address = functions.ATOKEN().call(block_identifier=block_identifier)
        if asset.lower() != route.asset or pool_address.lower() != route.pool or atoken_address.lower() != route.atoken:
            return None

        token = self.denomination_token
        if token is None or token.address.lower() != route.asset:
            return None

        pool_implementation = fetch_eip1967_implementation(self.web3, pool_address, block_identifier)
        if pool_implementation not in AAVE_V3_POOL_IMPLEMENTATIONS_BY_CHAIN[self.chain_id]:
            return None

        atoken_implementation = fetch_eip1967_implementation(self.web3, atoken_address, block_identifier)
        if atoken_implementation not in AAVE_V3_ATOKEN_IMPLEMENTATIONS_BY_CHAIN[self.chain_id]:
            return None

        pool = get_deployed_contract(self.web3, "aave_v3/AaveV3PoolInstance.json", pool_address)
        if pool.functions.getReserveAToken(asset).call(block_identifier=block_identifier) != atoken_address:
            return None

        normalised_income = pool.functions.getReserveNormalizedIncome(asset).call(block_identifier=block_identifier)
        if normalised_income <= 0:
            return None
        pool_minimum = (normalised_income + RAY - 1) // RAY
        wrapper_shares = functions.convertToShares(pool_minimum - 1).call(block_identifier=block_identifier) + 1
        raw_minimum = functions.previewMint(wrapper_shares).call(block_identifier=block_identifier)
        # A capped mint preview can be below the amount needed by the wrapper.
        if raw_minimum <= 0 or functions.previewDeposit(raw_minimum).call(block_identifier=block_identifier) < wrapper_shares:
            return None

        return token.convert_to_decimals(raw_minimum)

    def _fetch_v4_minimum_deposit(self, route: AaveV4MinimumDepositRoute, block_identifier: BlockIdentifier) -> Decimal | None:
        """Read one Hub share's upward-rounded underlying asset cost.

        :param route: Verified Spoke, Hub and denomination-token identities.
        :param block_identifier: Block shared by the Spoke and Hub reads.
        :return: Minimum denomination-token amount, or ``None`` if a verified
            dependency changed, the cap is closed, or metadata disagrees.
        """
        if fetch_eip1967_implementation(self.web3, self.address, block_identifier) != route.spoke_implementation:
            return None

        functions = self.vault_contract.functions
        hub = functions.hub().call(block_identifier=block_identifier)
        if hub.lower() != route.hub:
            return None
        if fetch_eip1967_implementation(self.web3, hub, block_identifier) != route.hub_implementation:
            return None

        asset = functions.asset().call(block_identifier=block_identifier)
        token = self.denomination_token
        if asset.lower() != route.asset or token is None or token.address.lower() != route.asset:
            return None

        raw_minimum = functions.previewMint(1).call(block_identifier=block_identifier)
        maximum_deposit = functions.maxDeposit(ZERO_ADDRESS_STR).call(block_identifier=block_identifier)
        if raw_minimum <= 0 or raw_minimum > maximum_deposit:
            return None
        return token.convert_to_decimals(raw_minimum)

    @cached_property
    def vault_contract(self) -> Contract:
        """Get the Tokenization Spoke deployment using the Aave spoke ABI."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="aave/TokenizationSpoke.json",
        )

    def has_custom_fees(self) -> bool:
        """Check whether this Aave V3 vault exposes a yield-fee accessor.

        V4 spokes have no explicit vault-level fees. ATokenVault exposes
        ``getFee()``, returning the share of earned yield charged as fees.
        """
        return self._fetch_atoken_vault_fee("latest") is not None

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """No explicit management fee at the Aave vault level.

        ATokenVault fees apply only to earned yield. Aave V4 protocol revenue is
        taken as a reserve factor on Hub borrow interest.
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float:
        """Get the ATokenVault yield fee, or zero for a V4 spoke."""
        return self._fetch_atoken_vault_fee(block_identifier) or 0.0

    def _fetch_atoken_vault_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Read the Aave V3 ATokenVault yield fee when the accessor is available.

        The Aave V3 ``getFee()`` value uses a 1e18 scale and applies only to
        yield accrued by the wrapped aToken. V4 Tokenization Spokes do not
        implement the accessor, in which case this returns ``None``.
        """
        try:
            raw_fee = self.web3.eth.call(
                {
                    "to": Web3.to_checksum_address(self.spec.vault_address),
                    "data": self.web3.keccak(text="getFee()")[:4],
                },
                block_identifier=block_identifier,
            )
        except ValueError:
            return None

        if len(raw_fee) != UINT256_RETURN_SIZE:
            return None

        return int.from_bytes(raw_fee, "big") / 10**18

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Redemptions are liquid, subject to available Hub liquidity (no fixed lock-up)."""
        return None

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Report the absence of a protocol withdrawal timing gate.

        ATokenVault and Tokenization Spoke redemption uses the direct ERC-4626
        path. The Aave v4 Hub can still lack the assets required to settle a
        redemption, but this is an availability constraint rather than a
        request, cooldown, or epoch rule. See the `Aave v4 documentation
        <https://aave.com/docs/aave-v4>`__.

        :return:
            A zero-length ``instant`` period.
        """
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Link to the Aave markets app.

        Aave does not expose a stable deep link for every V3 vault or V4 spoke,
        so link to the markets overview.
        """
        return "https://app.aave.com/markets/"
