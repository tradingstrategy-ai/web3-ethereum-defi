"""Mainstreet Finance protocol vault support.

Mainstreet Finance (developed by Mainstreet Labs) is a synthetic USD stablecoin
ecosystem built on multi-asset collateralisation. The protocol delivers
institutional-grade delta-neutral yield strategies through a dual-token system -
msUSD (the synthetic stablecoin) and smsUSD/Staked msUSD (the staked version
that earns yield from options arbitrage strategies).

Key features:

- 20% protocol fee on yields (10% to insurance fund, 10% to treasury)
- 80% of yields distributed to smsUSD holders
- Cooldown period of up to 90 days for withdrawals (configurable by governance)
- Yield comes from CME index box spreads and options arbitrage strategies

The smart contracts are developed by Mainstreet Labs.

- Homepage: https://mainstreet.finance/
- Documentation: https://mainstreet-finance.gitbook.io/mainstreet.finance
- GitHub: https://github.com/Mainstreet-Labs/mainstreet-core
- Twitter: https://x.com/Main_St_Finance
- Legacy smsUSD contract (Sonic): https://sonicscan.org/address/0xc7990369DA608C2F4903715E3bD22f2970536C29
- Staked msUSD contract (Ethereum): https://etherscan.io/address/0x890a5122aa1da30fec4286de7904ff808f0bd74a
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import WithdrawalDelayType, WithdrawalPeriod

logger = logging.getLogger(__name__)


#: Custom vault names for Mainstreet vaults by address (lowercased)
#:
#: Some vaults have generic on-chain names that we override for clarity.
MAINSTREET_VAULT_NAMES: dict[str, str] = {
    # Ethereum Staked msUSD vault
    "0x890a5122aa1da30fec4286de7904ff808f0bd74a": "Staked msUSD",
}

#: Supported Ethereum UUPS proxy whose reviewed implementation checks minimum share supply.
MAINSTREET_ETHEREUM_VAULT: HexAddress = "0x890a5122aa1da30fec4286de7904ff808f0bd74a"

#: Reviewed StakedmsUSD implementations of the Ethereum UUPS proxy.
_MAINSTREET_IMPLEMENTATIONS = frozenset(
    {
        HexAddress("0x843e3a09675e5fa00951c55727f8b0f2076c0d2c"),
        HexAddress("0x0baaf967c108d7b89b1f44a43e59b74f6c9eb5fe"),
    }
)

#: Both verified implementations enforce this minimum total share supply.
_MAINSTREET_MINIMUM_SHARE_SUPPLY = 10**18


class MainstreetVault(ERC4626Vault):
    """Mainstreet Finance protocol vault support.

    Mainstreet smsUSD vault allows users to stake msUSD and earn yield from
    protocol options arbitrage strategies (CME index box spreads). The vault
    implements a flexible cooldown mechanism controlled by governance.

    The smart contracts are developed by Mainstreet Labs.

    - Homepage: https://mainstreet.finance/
    - Documentation: https://mainstreet-finance.gitbook.io/mainstreet.finance
    - GitHub: https://github.com/Mainstreet-Labs/mainstreet-core
    - Twitter: https://x.com/Main_St_Finance
    - Legacy smsUSD contract (Sonic): https://sonicscan.org/address/0xc7990369DA608C2F4903715E3bD22f2970536C29
    - Staked msUSD contract (Ethereum): https://etherscan.io/address/0x890a5122aa1da30fec4286de7904ff808f0bd74a
    """

    @property
    def name(self) -> str:
        """Return a human-readable name for this vault.

        Uses custom names for known vaults, falls back to on-chain token name.
        """
        custom_name = MAINSTREET_VAULT_NAMES.get(self.vault_address.lower())
        if custom_name:
            return custom_name
        return super().name

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Mainstreet smsUSD vault does not charge deposit/withdrawal fees at the
        smart contract level.
        """
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the Ethereum Staked msUSD amount floor from its share-supply rule.

        The verified `historical implementation <https://etherscan.io/address/0x843e3a09675e5fa00951c55727f8b0f2076c0d2c#code>`__
        and `current implementation <https://etherscan.io/address/0x0baaf967c108d7b89b1f44a43e59b74f6c9eb5fe#code>`__
        reject zero assets and shares in ``_deposit()`` and require the
        resulting supply to reach their constant ``MIN_SHARES`` of 1e18.
        Ceiling-rounded ``previewMint()`` gives the assets needed for the
        missing shares, or for one raw share when supply already qualifies.

        The UUPS implementation slot, total supply and mint quote are read
        at the same block. The legacy Sonic implementation remains
        unresolved. See the `Sonic proxy <https://sonicscan.org/address/0xc7990369da608c2f4903715e3bd22f2970536c29#code>`__.

        :param block_identifier: Block to read the implementation, supply and mint cost.
        :return: Decimal msUSD amount for a reviewed implementation, otherwise None.
        """
        if self.chain_id != 1 or self.vault_address.lower() != MAINSTREET_ETHEREUM_VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        implementation = fetch_eip1967_implementation(self.web3, self.address, block)
        if implementation not in _MAINSTREET_IMPLEMENTATIONS:
            return None

        return self._fetch_minimum_deposit_for_share_supply(_MAINSTREET_MINIMUM_SHARE_SUPPLY, block)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Mainstreet does not charge management fees. However, the protocol takes
        20% of yields (10% insurance fund + 10% treasury).

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Mainstreet takes 20% of gross yields:
        - 10% to insurance fund
        - 10% to treasury

        :return:
            0.1 = 10%
        """
        return 0.20

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Mainstreet smsUSD vault has a governance-configurable cooldown period
        of up to 90 days (MAX_COOLDOWN_DURATION). Default is 7 days.
        When cooldown is enabled, users must initiate cooldownAssets/cooldownShares
        and wait before claiming via unstake(). When cooldown is disabled
        (duration = 0), withdrawals are instant.

        This returns the default cooldown for conservative estimation.
        The actual cooldown duration can be read from the contract.
        """
        return datetime.timedelta(days=7)

    def get_withdrawal_period(self) -> WithdrawalPeriod | None:
        """Read Mainstreet's live cooldown duration from ``StakedmsUSD``.

        See the `Mainstreet protocol documentation <https://mainstreet-finance.gitbook.io/mainstreet.finance>`__.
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
            Link to the Mainstreet Finance app.
        """
        return "https://mainstreet.finance/"
