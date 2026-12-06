"""ZeroLend protocol vault support."""

import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import (
    ZERO_ADDRESS_STR,
    fetch_eip1967_implementation,
    fetch_erc1167_implementation,
    get_deployed_contract,
)
from eth_defi.erc_4626.vault_protocol.royco.vault import RoycoVault
from eth_defi.vault.base import VaultSpec

logger = logging.getLogger(__name__)

#: The Ethereum ZeroLend RWA USDC market uses a Royco minimal clone.
ZEROLEND_ROYCO_USDC_SPEC = VaultSpec(1, "0x887d57a509070a0843c6418eb5cffc090dcbbe95")

#: Known wrapper implementation and its reviewed lending route.
_ZEROLEND_ROYCO_WRAPPER_IMPLEMENTATION = HexAddress("0x3c44c20377e252567d283dc7746d1bea67eb3e66")
_ZEROLEND_STATIC_ATOKEN = HexAddress("0x942bed98560e9b2aa0d4ec76bbda7a7e55f6b2d6")
_ZEROLEND_STATIC_ATOKEN_IMPLEMENTATION = HexAddress("0x4ceef8393e283314a818c024a73f4e46dadcf4a7")
_ZEROLEND_POOL = HexAddress("0xd3a4da66ec15a001466f324fa08037f3272bdbe8")
_ZEROLEND_ATOKEN = HexAddress("0x3ce38a9e2403415c50661a3f78acf4d392320e7e")
_ZEROLEND_USDC = HexAddress("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48")

# The market used two reviewed implementation pairs during its observed life.
# Each pool implementation is linked to the verified SupplyLogic below.
_ZEROLEND_POOL_IMPLEMENTATIONS: frozenset[HexAddress] = frozenset(
    {
        HexAddress("0xdb3871495157dabf65fc792c9df884be0590e022"),
        HexAddress("0x9667aaec17c58b6520c86269a0d22a8a92ba6451"),
    }
)
_ZEROLEND_ATOKEN_IMPLEMENTATIONS: frozenset[HexAddress] = frozenset(
    {
        HexAddress("0x23b71447976905073e7861a7e5a49a8bf3d96706"),
        HexAddress("0x3fafa5171dee3c3341a12942593199644983e16a"),
    }
)


class ZeroLendVault(RoycoVault):
    """ZeroLend protocol vault support.

    ZeroLend is a multi-chain DeFi lending protocol built on Layer 2 solutions,
    based on Aave V3. It specialises in Liquid Restaking Tokens (LRTs) lending,
    Real World Assets (RWAs) lending, and account abstraction.

    ZeroLend vaults use Royco Protocol's WrappedVault infrastructure for
    incentivised vault wrappers with integrated rewards systems.

    - Homepage: https://zerolend.xyz/
    - Application: https://app.zerolend.xyz/
    - Documentation: https://docs.zerolend.xyz/
    - Github: https://github.com/zerolend
    - Twitter: https://x.com/zerolendxyz
    - DefiLlama: https://defillama.com/protocol/zerolend

    Example vault (ZeroLend RWA USDC wrapped by Royco):
    - https://etherscan.io/address/0x887d57a509070a0843c6418eb5cffc090dcbbe95

    Audits:
    - Mundus Security
    - PeckShield
    - Halborn
    - Zokyo Security
    - Immunefi Bug Bounty

    See: https://docs.zerolend.xyz/security/audits
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Quote the smallest USDC amount that mints one share on the reviewed market.

        The registered `ZeroLend clone <https://etherscan.io/address/0x887d57a509070a0843c6418eb5cffc090dcbbe95#code>`__
        uses the verified `Royco WrappedVault implementation <https://etherscan.io/address/0x3c44c20377e252567d283dc7746d1bea67eb3e66#code>`__.
        It forwards ``deposit`` and ``maxDeposit`` to the configured
        `StaticATokenLM proxy <https://etherscan.io/address/0x942bed98560e9b2aa0d4ec76bbda7a7e55f6b2d6#code>`__
        and its verified `implementation <https://etherscan.io/address/0x4ceef8393e283314a818c024a73f4e46dadcf4a7#code>`__.
        Its deposit path rejects a zero-share ``previewDeposit`` result, which
        rounds down. ``previewMint(1)`` rounds the inverse conversion up and
        therefore quotes the first raw USDC amount that clears that boundary.

        The StaticATokenLM ``POOL()`` and ``aToken()`` targets are also checked
        against their reviewed `Ethereum pool proxy <https://etherscan.io/address/0xd3a4da66ec15a001466f324fa08037f3272bdbe8#code>`__
        and `aToken proxy <https://etherscan.io/address/0x3ce38a9e2403415c50661a3f78acf4d392320e7e#code>`__.
        The pool implementations at
        `the current deployment <https://etherscan.io/address/0xdb3871495157dabf65fc792c9df884be0590e022#code>`__
        and `the earlier active deployment <https://etherscan.io/address/0x9667aaec17c58b6520c86269a0d22a8a92ba6451#code>`__
        both link the verified `SupplyLogic library <https://etherscan.io/address/0x4db095bd39bde10a4b9be6ff63d98fceb2381fdc#code>`__,
        which requires a positive amount and an active, unpaused, unfrozen
        reserve. The aToken proxy uses the reviewed `current implementation <https://etherscan.io/address/0x23b71447976905073e7861a7e5a49a8bf3d96706#code>`__
        and `earlier implementation <https://etherscan.io/address/0x3fafa5171dee3c3341a12942593199644983e16a#code>`__.
        Both scaled-mint paths round to nearest, so they do not impose a
        stricter amount floor than StaticATokenLM's round-down share preview.
        The wrapper's block-pinned ``maxDeposit`` read checks reserve status
        and supply-cap capacity before the quote is returned.

        :param block_identifier: State block for implementation, route, quote
            and capacity reads. ``latest`` is resolved once to a block number.
        :return: Minimum in denomination-token units, or ``None`` for an
            unsupported wrapper, route, implementation, denomination
            or a block where the quote is not currently admissible.
        """
        if self.spec != ZEROLEND_ROYCO_USDC_SPEC:
            return None

        block = block_identifier if isinstance(block_identifier, int) else self.web3.eth.get_block(block_identifier)["number"]

        if fetch_erc1167_implementation(self.web3, self.address, block) != _ZEROLEND_ROYCO_WRAPPER_IMPLEMENTATION:
            return None

        wrapper = get_deployed_contract(self.web3, "zerolend/WrappedVault.json", self.address)
        wrapper_functions = wrapper.functions
        static_atoken_address = wrapper_functions.VAULT().call(block_identifier=block)
        if static_atoken_address.lower() != _ZEROLEND_STATIC_ATOKEN:
            return None

        if wrapper_functions.asset().call(block_identifier=block).lower() != _ZEROLEND_USDC:
            return None

        static_atoken = get_deployed_contract(self.web3, "zerolend/StaticATokenLM.json", static_atoken_address)
        if fetch_eip1967_implementation(self.web3, static_atoken_address, block) != _ZEROLEND_STATIC_ATOKEN_IMPLEMENTATION:
            return None

        static_functions = static_atoken.functions
        if static_functions.asset().call(block_identifier=block).lower() != _ZEROLEND_USDC:
            return None

        pool_address = static_functions.POOL().call(block_identifier=block)
        atoken_address = static_functions.aToken().call(block_identifier=block)
        if pool_address.lower() != _ZEROLEND_POOL or atoken_address.lower() != _ZEROLEND_ATOKEN:
            return None

        if fetch_eip1967_implementation(self.web3, pool_address, block) not in _ZEROLEND_POOL_IMPLEMENTATIONS:
            return None
        if fetch_eip1967_implementation(self.web3, atoken_address, block) not in _ZEROLEND_ATOKEN_IMPLEMENTATIONS:
            return None

        denomination = self.denomination_token
        if denomination is None or denomination.address.lower() != _ZEROLEND_USDC:
            return None

        max_deposit = wrapper_functions.maxDeposit(ZERO_ADDRESS_STR).call(block_identifier=block)
        if max_deposit == 0:
            return None

        raw_minimum = static_functions.previewMint(1).call(block_identifier=block)
        if not 0 < raw_minimum <= max_deposit:
            return None
        return denomination.convert_to_decimals(raw_minimum)

    def get_link(self, referral: str | None = None) -> str:
        """Link to ZeroLend homepage."""
        return "https://zerolend.xyz/"
