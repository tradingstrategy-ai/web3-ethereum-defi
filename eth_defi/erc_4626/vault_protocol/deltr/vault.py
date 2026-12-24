"""Deltr protocol vault support.

- Contract: https://etherscan.io/address/0xa7a31e6a81300120b7c4488ec3126bc1ad11f320
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: The registered Ethereum StakeddUSD proxy and its reviewed UUPS implementation.
_REVIEWED_ETHEREUM_VAULT = HexAddress("0xa7a31e6a81300120b7c4488ec3126bc1ad11f320")
_REVIEWED_IMPLEMENTATION = HexAddress("0x4c849af420a4f4b81320010f5f710069723ae346")

#: Minimum total share supply enforced by StakeddUSD after a non-empty deposit.
_MIN_SHARE_SUPPLY = 10**18


class DeltrVault(ERC4626Vault):
    """Deltr protocol vault support.

    StakeddUSD vault allows users to deposit dUSD and receive sdUSD shares.
    Yield is distributed through owner-initiated reward deposits.

    - Unknown protocol
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the amount needed to satisfy StakeddUSD's share checks.

        The `registered Ethereum proxy <https://etherscan.io/address/0xa7a31e6a81300120b7c4488ec3126bc1ad11f320#code>`_
        points to the `verified StakeddUSD implementation <https://etherscan.io/address/0x4c849af420a4f4b81320010f5f710069723ae346#code>`_.
        Its ``_deposit()`` rejects zero assets and zero shares, then requires a
        post-deposit supply to be at least ``1 ether`` (``10**18`` raw shares)
        whenever it is nonzero. Therefore an initial deposit must mint
        ``10**18`` shares, and a later deposit into a sub-threshold supply must
        mint the shares needed to reach that threshold. Once supply is already
        at or above the threshold, one raw share suffices. The shared
        :meth:`~eth_defi.erc_4626.vault.ERC4626Vault._fetch_minimum_deposit_for_share_supply`
        helper uses ceiling-rounded ``previewMint()``, matching the minimum
        input for ``previewDeposit()``'s downward-rounded share conversion.

        The proxy uses ERC-1967 storage and the implementation authorises UUPS
        upgrades through ``onlyOwner``. Check its implementation at the same
        block as the supply and preview reads so an unreviewed upgrade has no
        reported minimum.

        :param block_identifier: Block for the proxy implementation, supply and mint preview reads.
        :return: Decimal dUSD amount, or None outside the reviewed deployment and implementation.
        """
        if self.chain_id != 1 or self.address.lower() != _REVIEWED_ETHEREUM_VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        implementation = fetch_eip1967_implementation(self.web3, self.address, block)
        if implementation != _REVIEWED_IMPLEMENTATION:
            return None

        return self._fetch_minimum_deposit_for_share_supply(_MIN_SHARE_SUPPLY, block)

    def has_custom_fees(self) -> bool:
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        # Generated: Human can add details later
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        # Generated: Human can add details later
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        return None
