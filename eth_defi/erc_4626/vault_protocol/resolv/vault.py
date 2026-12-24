"""Resolv protocol vault support.

Resolv is a protocol that maintains USR, a stablecoin fully backed by ETH and BTC
and pegged to the US Dollar. The stablecoin's delta-neutral design ensures price
stability, and is backed by an innovative insurance pool (RLP) to provide additional
security and overcollateralisation.

The wstUSR (Wrapped stUSR) vault is an ERC-4626 compliant wrapper around the rebasing
stUSR (staked USR) token. stUSR is a yield-bearing token that automatically compounds
returns generated from the basis trade. wstUSR provides a non-rebasing representation
of stUSR, making it suitable for DeFi integrations that don't support rebasing tokens.

Key features:

- ERC-4626 wrapper around rebasing stUSR token
- No deposit/withdrawal fees at the smart contract level
- Yield accrues through the underlying stUSR rebasing mechanism
- Instant deposits and withdrawals

- Homepage: https://resolv.xyz/
- Documentation: https://docs.resolv.xyz/
- Twitter: https://x.com/ResolvLabs
- Contract: https://etherscan.io/address/0x1202f5c7b4b9e47a1a484e8b270be34dbbc75055
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Supported Ethereum wstUSR proxy reviewed for the deposit floor.
RESOLV_WSTUSR_VAULT = HexAddress("0x1202f5c7b4b9e47a1a484e8b270be34dbbc75055")

#: stUSR proxy configured in the supported wstUSR deployment.
RESOLV_STUSR_VAULT = HexAddress("0x6c8984bc7dbbedaf4f6b2fd766f16ebb7d10aab4")

#: Verified wrapper implementation for the reviewed deposit route.
_WSTUSR_IMPLEMENTATION = HexAddress("0x4d021a0949086d156746c6dfe9fa8d121a090279")

#: Verified staking implementation with the reviewed share conversion.
_STUSR_IMPLEMENTATION = HexAddress("0xba1600735a039e2b3bf1d1d2f1a7f80f45973da7")


class ResolvVault(ERC4626Vault):
    """Resolv protocol vault support.

    wstUSR (Wrapped stUSR) is an ERC-4626 wrapper around the rebasing stUSR token.
    stUSR is a yield-bearing staked version of USR that compounds returns from
    the Resolv delta-neutral basis trading strategy.

    - Homepage: https://resolv.xyz/
    - Documentation: https://docs.resolv.xyz/
    - Twitter: https://x.com/ResolvLabs
    - Contract: https://etherscan.io/address/0x1202f5c7b4b9e47a1a484e8b270be34dbbc75055
    """

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Resolv wstUSR vault does not charge deposit/withdrawal fees at the smart
        contract level. Yield is distributed through the underlying stUSR rebasing.
        """
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Resolv does not charge management fees on the wstUSR wrapper.
        Yield comes from the underlying stUSR rebasing mechanism.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Resolv does not charge performance fees on the wstUSR vault.

        :return:
            0.1 = 10%
        """
        return 0.0

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the raw USR amount that mints the first nonzero stUSR share.

        The `wstUSR Ethereum proxy <https://etherscan.io/address/0x1202F5C7b4B9E47a1A484E8B270be34dbbC75055#code>`__
        delegates to the reviewed `WstUSR implementation <https://sourcify.dev/server/v2/contract/1/0x4d021a0949086d156746c6dfe9fa8d121a090279?fields=sources,metadata>`__.
        Its ``deposit()`` calls ``previewDeposit()`` and then ``_deposit()``,
        which delegates the same USR amount to the configured
        `stUSR proxy <https://etherscan.io/address/0x6c8984bc7dbbedaf4f6b2fd766f16ebb7d10aab4#code>`__.
        The reviewed `StUSR implementation <https://sourcify.dev/server/v2/contract/1/0xba1600735a039e2b3bf1d1d2f1a7f80f45973da7?fields=sources,metadata>`__
        reverts with ``InvalidDepositAmount`` when its floored share preview is
        zero. It calculates that preview as
        ``assets * (totalShares + 1000) / (underlyingBalance + 1)`` with floor
        rounding. The ceiling inverse is therefore the smallest raw USR amount
        accepted by the delegated call. An accepted deposit can round down to
        zero wstUSR shares in the wrapper.

        Only the registered Ethereum wstUSR proxy and the reviewed WstUSR and
        StUSR implementations are covered. An unreviewed proxy implementation,
        a different configured stUSR vault, or missing denomination metadata
        returns ``None``. ``latest`` is pinned once so the proxy and rate reads
        use one block.

        :param block_identifier: Block for both implementation and rate reads.
        :return: Minimum in denomination-token units, or ``None`` outside the
            reviewed deployment and implementation scope.
        """
        if self.chain_id != 1 or self.address.lower() != RESOLV_WSTUSR_VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if fetch_eip1967_implementation(self.web3, self.address, block) != _WSTUSR_IMPLEMENTATION:
            return None

        wstusr = get_deployed_contract(self.web3, "resolv/WstUSR.json", self.address)
        stusr_address = wstusr.functions.stUSRAddress().call(block_identifier=block)
        if stusr_address.lower() != RESOLV_STUSR_VAULT:
            return None

        if fetch_eip1967_implementation(self.web3, stusr_address, block) != _STUSR_IMPLEMENTATION:
            return None

        stusr = get_deployed_contract(self.web3, "resolv/StUSR.json", stusr_address)
        # StUSR.totalSupply() is its underlying USR balance. Its rebasing
        # shares are exposed separately through totalShares().
        underlying_balance = stusr.functions.totalSupply().call(block_identifier=block)
        total_shares = stusr.functions.totalShares().call(block_identifier=block)

        # StUSR._convertToShares uses floor rounding and a virtual 1,000-share
        # and one-asset offset. Invert that same integer boundary exactly.
        numerator = underlying_balance + 1
        denominator = total_shares + 1000
        raw_minimum = (numerator + denominator - 1) // denominator

        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_minimum) if denomination else None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Resolv wstUSR vault has no lock-up period. Withdrawals are instant.
        """
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the Resolv homepage.
        """
        return "https://resolv.xyz/"
