"""Avant Protocol vault support.

Avant Protocol is a DeFi protocol on Avalanche that provides avUSD, a stablecoin backed
by yield-bearing assets. Users can stake avUSD to receive savUSD (Staked avUSD), an
ERC-4626 vault token that earns yield from the protocol's yield distribution mechanism.

Key features:

- No management or performance fees at the smart contract level
- Yield comes from protocol-distributed rewards via the rewarder role
- 8-hour vesting period for distributed rewards
- Configurable cooldown period for withdrawals (governance controlled)
- Blacklist functionality for compliance

- Homepage: https://www.avantprotocol.com/
- GitHub: https://github.com/Avant-Protocol/avUSD-Contracts
- Contract: https://snowtrace.io/address/0x06d47f3fb376649c3a9dafe069b3d6e35572219e
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import WithdrawalDelayType, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Avalanche savUSD vault with verified, immutable deposit logic.
_REVIEWED_SAVUSD = HexAddress("0x06d47f3fb376649c3a9dafe069b3d6e35572219e")

#: Smallest permitted nonzero share supply from StakedAvUSDV2.MIN_SHARES.
_MIN_SHARE_SUPPLY = 10**18


class AvantVault(ERC4626Vault):
    """Avant Protocol vault support.

    Avant savUSD vault allows users to stake avUSD and earn yield from protocol
    reward distributions. The vault implements a vesting mechanism for rewards
    (8 hours) and a configurable cooldown period for withdrawals.

    - Homepage: https://www.avantprotocol.com/
    - GitHub: https://github.com/Avant-Protocol/avUSD-Contracts
    - Contract: https://snowtrace.io/address/0x06d47f3fb376649c3a9dafe069b3d6e35572219e
    """

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Avant savUSD vault does not charge deposit/withdrawal fees at the
        smart contract level.
        """
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the amount needed to satisfy Avant's post-deposit share floor.

        The `verified Avalanche savUSD source response <https://api.routescan.io/v2/network/mainnet/evm/43114/etherscan/api?module=contract&action=getsourcecode&address=0x06d47f3fb376649c3a9dafe069b3d6e35572219e>`__
        identifies this address as a direct, non-proxy ``StakedAvUSDV2``
        deployment. Its constructor fixes ``asset()`` to avUSD at
        ``0x24de8771bc5ddb3362db529fc3358f2df3a0e346``. The
        `verified avUSD source response <https://api.routescan.io/v2/network/mainnet/evm/43114/etherscan/api?module=contract&action=getsourcecode&address=0x24de8771bc5ddb3362db529fc3358f2df3a0e346>`__
        confirms the denomination token. Its ``contracts/StakedAvUSD.sol``
        base overrides the inherited ERC-4626 ``_deposit()`` hook to reject
        zero assets and shares, then calls ``_checkMinShares()`` after the
        inherited asset transfer and share mint. Caller and receiver
        soft-restriction roles can reject an otherwise valid amount
        independently of this amount floor. Since zero shares are rejected,
        every successful deposit leaves positive supply and must leave at
        least ``MIN_SHARES`` (one full 18-decimal share). Calculate the larger
        of the missing raw shares and one raw share, then use ceiling-rounded
        ERC-4626 ``previewMint()`` at the same block. This also captures the
        positive-share rule when existing supply already meets the threshold.

        :param block_identifier: Block at which both supply and mint rate are read.
        :return: Decimal avUSD amount, or None outside the reviewed deployment.
        """
        if self.chain_id != 43114 or self.vault_address.lower() != _REVIEWED_SAVUSD:
            return None
        return self._fetch_minimum_deposit_for_share_supply(_MIN_SHARE_SUPPLY, block_identifier)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Avant does not charge management fees. Yield comes directly from
        protocol reward distributions managed by governance.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Avant does not charge performance fees on the savUSD vault.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Avant savUSD vault has a governance-configurable cooldown period
        (MAX_COOLDOWN_DURATION is 90 days). Users may need to initiate a
        cooldown and wait before withdrawing depending on the current
        cooldown duration setting.

        The actual cooldown duration can be read from cooldownDuration().
        This returns a conservative estimate.
        """
        return datetime.timedelta(days=7)

    def get_withdrawal_period(self) -> WithdrawalPeriod | None:
        """Read Avant's governance-controlled cooldown from the vault.

        See the `Avant unstaking documentation <https://docs.avantprotocol.com/overview/using-the-avant-protocol/unstaking-savassets>`__.

        :return:
            Fixed cooldown duration, or ``None`` when the deployment does not
            expose the canonical ``cooldownDuration()`` accessor.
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
            Link to the Avant Protocol homepage.
        """
        return "https://www.avantprotocol.com/"
