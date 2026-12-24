"""USDX Money protocol vault support.

USDX Money is a synthetic USD stablecoin protocol that provides stability without
relying on traditional banking infrastructure. USDX is backed by delta-neutral
positions across multiple exchanges, seamlessly bridging DeFi, CeFi, and TradFi.

sUSDX (Staked USDX) is a reward-bearing token where users stake USDX to receive
a proportionate share of protocol-generated yield. The value of sUSDX appreciates
over time rather than its quantity increasing (similar to cbETH or rETH for ETH).

Key features:

- Reward-bearing staking token (value appreciation, not quantity increase)
- No explicit management or performance fees
- Yield generated from protocol activities
- Deployed on multiple chains with the same contract address
- 8-hour vesting period for reward distributions
- Configurable cooldown mechanism for unstaking (up to 90 days)

- Homepage: https://usdx.money/
- Documentation: https://docs.usdx.money/
- GitHub: https://github.com/X-Financial-Technologies/usdx
- Twitter: https://x.com/StablesLabs
- Contract (BSC): https://bscscan.com/address/0x7788a3538c5fc7f9c7c8a74eac4c898fc8d87d92
- Contract (Ethereum): https://etherscan.io/address/0x7788a3538c5fc7f9c7c8a74eac4c898fc8d87d92
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import WithdrawalDelayType, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Verified StakedUSDX address on Ethereum, BNB Chain and Arbitrum.
_STAKED_USDX_ADDRESS = HexAddress("0x7788a3538c5fc7f9c7c8a74eac4c898fc8d87d92")

#: Chain-specific deployed bytecode, including immutable staking dependencies.
_STAKED_USDX_CODE_HASHES = {
    1: bytes.fromhex("ecdf147a29df47a61dc916e68d5cc540dc9b3f825c213c647fd0d12a439cce6a"),
    56: bytes.fromhex("462b9e510bbff1f852fae88bc59eaa4840398c76bde05e7ca17e15cc447e6f61"),
    42161: bytes.fromhex("a97f12cf94d9b50d5b9a0e8066e681e173d187f9942241af354115c797a33fae"),
}

#: Minimum raw share supply enforced after deposits when supply is non-zero.
_MINIMUM_RAW_SHARE_SUPPLY = 10**18


class USDXMoneyVault(ERC4626Vault):
    """USDX Money sUSDX vault support.

    sUSDX is the staked version of USDX stablecoin. Users stake USDX and receive
    sUSDX tokens representing their share of protocol-generated yield.

    The vault implements:

    - Role-based access control (REWARDER_ROLE, BLACKLIST_MANAGER_ROLE)
    - Cooldown mechanism for unstaking (governance-configurable, up to 90 days)
    - 8-hour vesting period for reward distributions
    - Blacklist functionality for restricted addresses

    - Homepage: https://usdx.money/
    - Documentation: https://docs.usdx.money/
    - GitHub: https://github.com/X-Financial-Technologies/usdx
    - Twitter: https://x.com/StablesLabs
    - Contract: https://bscscan.com/address/0x7788a3538c5fc7f9c7c8a74eac4c898fc8d87d92
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Fetch the USDX amount required to pass the verified StakedUSDX deposit hook.

        The verified StakedUSDX deployments on
        `Ethereum <https://etherscan.io/address/0x7788a3538c5fc7f9c7c8a74eac4c898fc8d87d92#code>`__,
        `BNB Chain <https://bscscan.com/address/0x7788a3538c5fc7f9c7c8a74eac4c898fc8d87d92#code>`__
        and `Arbitrum <https://arbiscan.io/address/0x7788a3538c5fc7f9c7c8a74eac4c898fc8d87d92#code>`__
        reject zero-share deposits and require a resulting supply of one
        sUSDX (``10**18`` raw shares). The shared ERC-4626 helper reads the
        ceiling-rounded USDX cost of the missing shares, or one raw share
        once the supply floor is met. Caller and receiver restrictions
        apply separately.

        :param block_identifier: Block for the supply and preview reads.
        :return: Dynamic USDX deposit floor, or ``None`` outside the verified
            StakedUSDX deployments or when denomination-token metadata is absent.
        """
        expected_hash = _STAKED_USDX_CODE_HASHES.get(self.chain_id)
        if expected_hash is None or self.vault_address_checksumless != _STAKED_USDX_ADDRESS or block_identifier == "pending":
            return None

        block = block_identifier
        if block == "latest":
            block = self.web3.eth.block_number
        elif block in {"safe", "finalized"}:
            block = self.web3.eth.get_block(block)["number"]
        runtime = self.web3.eth.get_code(self.address, block_identifier=block)
        if Web3.keccak(runtime) != expected_hash:
            return None
        return self._fetch_minimum_deposit_for_share_supply(_MINIMUM_RAW_SHARE_SUPPLY, block)

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        USDX Money sUSDX vault does not charge explicit deposit/withdrawal fees
        at the smart contract level.
        """
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        USDX Money does not charge explicit management fees. Yield comes from
        protocol activities and is distributed to sUSDX holders.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        USDX Money does not charge explicit performance fees on the sUSDX vault.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        USDX Money sUSDX vault has a governance-configurable cooldown period
        of up to 90 days. When cooldown is enabled, users must initiate a
        cooldown and wait before withdrawing.

        The default cooldown duration is typically 7 days.
        """
        return datetime.timedelta(days=7)

    def get_withdrawal_period(self) -> WithdrawalPeriod | None:
        """Read USDX Money's live unstaking cooldown.

        See the `USDX Money documentation <https://docs.usdx.money/>`__.
        """
        try:
            period = datetime.timedelta(seconds=self.vault_contract.functions.cooldownDuration().call())
        except (AttributeError, ValueError):
            return None
        return WithdrawalPeriod(period, period, WithdrawalDelayType.delay)

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the USDX Money staking page.
        """
        return "https://usdx.money/"
