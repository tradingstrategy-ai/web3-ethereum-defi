"""Yuzu Money protocol vault support.

Yuzu Money is a DeFi protocol that packages high-yield strategies into an
overcollateralised stablecoin (yzUSD). The protocol is deployed on the Plasma
chain and offers multiple products including yzUSD, syzUSD (staked yzUSD),
and yzPP (Yuzu Protection Pool).

Key features:

- yzUSD: Overcollateralised stablecoin targeting $1 USD, backed 1:1 by USDC
- syzUSD: Yield-bearing token received when staking yzUSD (ERC-4626 vault)
- yzPP: Junior tranche / insurance liquidity pool providing first-loss capital
- No performance fees - uses yield-smoothing mechanism instead
- Two-step redemption process with delay period

The yzPP vault (Yuzu Protection Pool) is the insurance liquidity pool that:

- Accrues yield from protocol strategies
- Bears first-loss risk on underlying strategies
- Uses time-delayed redemptions for risk management

Fee structure:

Yuzu Money does not charge traditional performance fees. Instead, they employ
a yield-smoothing mechanism where a consistent weekly yield target is distributed,
backed by a Reserve Fund that acts as a buffer. See:
https://yuzu-money.gitbook.io/yuzu-money/faq-1/performance-fee

Security:

- Audited by Pashov Audit Group (August 2025)
- Hypernative threat monitoring
- Nexus Mutual smart contract insurance
- 3/5 multisig with 48-hour timelock

- Homepage: https://yuzu.money/
- App: https://app.yuzu.money/
- Documentation: https://yuzu-money.gitbook.io/yuzu-money/
- Fee documentation: https://yuzu-money.gitbook.io/yuzu-money/faq-1/performance-fee
- Audit report: https://github.com/pashov/audits/blob/master/team/pdf/YuzuUSD-security-review_2025-08-28.pdf
- DefiLlama: https://defillama.com/protocol/yuzu-money
- Twitter: https://x.com/YuzuMoneyX
- Contract (yzPP): https://plasmascan.to/address/0xebfc8c2fe73c431ef2a371aea9132110aab50dca
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import VaultSpec

logger = logging.getLogger(__name__)

#: The Yuzu Protection Pool proxy registered on Plasma.
YUZU_PROTECTION_POOL_SPEC = VaultSpec(9745, "0xebfc8c2fe73c431ef2a371aea9132110aab50dca")

#: Implementations whose verified issuer path has no lower deposit amount rule.
_LEGACY_IMPLEMENTATIONS = frozenset(
    {
        HexAddress("0x7e8bc59b4126415c86c9bf1f8cb277b9d9249281"),
        HexAddress("0x326839f792ba2ccf98a3ac28bb7de551539309bc"),
    }
)

#: Verified V3 implementation active on the reviewed yzPP proxy.
_YUZU_V3_IMPLEMENTATION = HexAddress("0x9a818df301a3d48f3b7bdb4ab769c8633662ab2e")


class YuzuMoneyVault(ERC4626Vault):
    """Yuzu Money protocol vault support.

    Yuzu Money yzPP (Protection Pool) vault is the junior tranche of the protocol
    that provides first-loss capital and earns higher yields in return.

    Key characteristics:

    - ERC-4626 compliant vault
    - Time-delayed redemptions (not instant)
    - No performance fees (yield-smoothing mechanism)
    - Bears first-loss risk for protocol strategies

    Fee structure:

    Yuzu Money does not charge traditional performance fees. Instead, they employ
    a yield-smoothing mechanism. See:
    https://yuzu-money.gitbook.io/yuzu-money/faq-1/performance-fee

    - Homepage: https://yuzu.money/
    - App: https://app.yuzu.money/
    - Documentation: https://yuzu-money.gitbook.io/yuzu-money/
    - Contract (yzPP): https://plasmascan.to/address/0xebfc8c2fe73c431ef2a371aea9132110aab50dca
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the source-proven Yuzu deposit floor at the requested block.

        The Plasma `yzPP proxy <https://plasmascan.to/address/0xebfc8c2fe73c431ef2a371aea9132110aab50dca#code>`_
        used `YuzuILP V1 <https://plasmascan.to/address/0x7e8bc59b4126415c86c9bf1f8cb277b9d9249281#code>`_
        and `YuzuILP V2 <https://plasmascan.to/address/0x326839f792ba2ccf98a3ac28bb7de551539309bc#code>`_,
        which have no deposit amount floor. `YuzuILP V3 <https://plasmascan.to/address/0x9a818df301a3d48f3b7bdb4ab769c8633662ab2e#code>`_
        delegates to a `fixed deposit facet <https://plasmascan.to/address/0x6bec60d216b6dbd9f0305aad1fcaff725d647036#code>`_
        that rejects gross asset amounts below ``minDeposit()`` before applying
        fees, capacity and receiver limits. The getter is configurable in raw
        denomination-token units.

        :param block_identifier: State block for implementation and threshold reads.
        :return: Minimum in denomination-token units, zero for reviewed V1/V2, or None outside scope.
        """
        if self.spec != YUZU_PROTECTION_POOL_SPEC:
            return None

        state_block = block_identifier if isinstance(block_identifier, int) else self.web3.eth.get_block(block_identifier)["number"]
        implementation = fetch_eip1967_implementation(self.web3, self.address, state_block)
        if implementation in _LEGACY_IMPLEMENTATIONS:
            return Decimal(0)
        if implementation != _YUZU_V3_IMPLEMENTATION:
            return None

        vault = get_deployed_contract(self.web3, "yuzu_money/YuzuILPV3.json", self.address)
        asset_address = vault.functions.asset().call(block_identifier=state_block)
        denomination = self.denomination_token
        if denomination is None or asset_address.lower() != denomination.address.lower():
            return None
        if denomination.contract.functions.decimals().call(block_identifier=state_block) != denomination.decimals:
            return None

        raw_minimum = vault.functions.minDeposit().call(block_identifier=state_block)
        return denomination.convert_to_decimals(raw_minimum)

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Yuzu Money does not charge performance fees. They use a yield-smoothing
        mechanism instead. See:
        https://yuzu-money.gitbook.io/yuzu-money/faq-1/performance-fee
        """
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Yuzu Money does not charge management fees.

        :return:
            0.0 - no management fee
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Yuzu Money does not charge traditional performance fees. Instead, they
        employ a yield-smoothing mechanism where a consistent weekly yield target
        is distributed, backed by a Reserve Fund.

        See: https://yuzu-money.gitbook.io/yuzu-money/faq-1/performance-fee

        :return:
            0.0 - no performance fee
        """
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Yuzu Money yzPP vault uses time-delayed redemptions.
        Users must initiate a redeem order and wait for the delay period
        before finalising the redemption.

        The exact delay period is configurable by the protocol admin.
        """
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the Yuzu Money app.
        """
        return "https://app.yuzu.money/"
