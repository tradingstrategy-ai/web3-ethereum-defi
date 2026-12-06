# ruff: noqa: PLR6301
"""NaraUSD+ vault support.

NaraUSD+ is Nara's yield-accruing staking token for NaraUSD. Deposits mint
vault shares immediately, while redemptions require the holder to start a
cooldown and later claim NaraUSD. See the `Nara application
<https://app.nara.io/swap>`__ and the `NaraUSD documentation
<https://docs.nara.io/nara-protocol/narausd>`__.
"""

import datetime
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier
from web3.contract import Contract

from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.nara.constants import NARA_CHAIN_ID, NARAUSD_PLUS_IMPLEMENTATION, NARAUSD_PLUS_VAULT
from eth_defi.erc_4626.vault_protocol.nara.deposit_redeem import NaraDepositManager
from eth_defi.vault.base import WithdrawalDelayType, WithdrawalPeriod
from eth_defi.vault.deposit_redeem import VaultDepositManagerCapability


class NaraVault(ERC4626Vault):
    """NaraUSD+ staking vault with a configurable owner cooldown.

    NaraUSD+ holders receive an appreciating share token. The protocol's public
    application reports that yield originates from short-term payment-financing
    assets. The contract does not expose a management or performance fee rate.
    """

    @cached_property
    def narausd_plus_contract(self) -> Contract:
        """Return the NaraUSD+-specific contract interface.

        :return:
            Contract bound to the vault address and NaraUSD+ interface.
        """
        return get_deployed_erc_4626_contract(
            self.web3,
            self.vault_address,
            abi_fname="nara/NaraUSDPlus.json",
        )

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Return the NaraUSD+ management fee when published on-chain.

        :param block_identifier:
            Block number or ``"latest"``; retained for the common vault API.
        :return:
            ``None`` because the reviewed contract does not publish this fee.
        """
        del block_identifier
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Return the NaraUSD+ performance fee when published on-chain.

        :param block_identifier:
            Block number or ``"latest"``; retained for the common vault API.
        :return:
            ``None`` because the reviewed contract does not publish this fee.
        """
        del block_identifier
        return None

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the amount needed to satisfy NaraUSD+'s deposit share guards.

        The `Ethereum NaraUSD+ proxy <https://sourcify.dev/server/v2/contract/1/0x1aa23CDFC941f6b54251C72012A9Bfa4bF5394D6?fields=proxyResolution,compilation>`__
        resolves to the `verified NaraUSDPlus implementation <https://sourcify.dev/server/v2/contract/1/0x9e1d521894C45FA26E0f06809674037c78E3c1b3?fields=sources,compilation>`__.
        Its ``_deposit()`` rejects zero assets and shares, then requires total
        supply to be zero or at least ``MIN_SHARES = 1 ether``. NaraUSD+ uses
        18-decimal shares. The inherited ERC-4626 ``previewMint()`` rounds up,
        so the shared helper prices the greater of one raw share and the gap to
        that supply floor, using the supply and rate at the requested block.
        Nara authorises UUPS upgrades through its admin role, so this reader
        returns ``None`` when the proxy points to an unreviewed implementation.

        :param block_identifier: Block at which the proxy implementation, share supply and mint rate are read.
        :return: Decimal NaraUSD amount for the reviewed deployment, or ``None`` for an unreviewed route.
        """
        if self.chain_id != NARA_CHAIN_ID or self.vault_address.lower() != NARAUSD_PLUS_VAULT:
            return None
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if fetch_eip1967_implementation(self.web3, self.address, block) != NARAUSD_PLUS_IMPLEMENTATION:
            return None
        return self._fetch_minimum_deposit_for_share_supply(10**18, block)

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Read NaraUSD+'s live cooldown duration.

        :return:
            Current cooldown duration, currently seven days on Ethereum.
        """
        duration = int(self.narausd_plus_contract.functions.cooldownDuration().call())
        return datetime.timedelta(seconds=duration)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Return NaraUSD+'s live cooldown duration.

        See the `NaraUSD documentation <https://docs.nara.io/nara-protocol/narausd>`__.
        """
        period = self.get_estimated_lock_up()
        assert period is not None
        return WithdrawalPeriod(period, period, WithdrawalDelayType.delay)

    def get_deposit_manager(self) -> "NaraDepositManager":
        """Create the NaraUSD+ synchronous-deposit, asynchronous-redeem manager.

        :return:
            Protocol-specific NaraUSD+ manager.
        """
        return NaraDepositManager(self)

    def get_deposit_manager_capability(self) -> VaultDepositManagerCapability:
        """Describe NaraUSD+'s complete public request lifecycle.

        :return:
            Synchronous deposits and asynchronous cooldown redemptions.
        """
        return VaultDepositManagerCapability(
            can_deposit=True,
            can_redeem=True,
            deposit_flow="synchronous",
            redemption_flow="asynchronous",
        )

    def get_link(self, referral: str | None = None) -> str:
        """Return Nara's public staking interface.

        :param referral:
            Unsupported referral code.
        :return:
            Nara application URL.
        """
        del referral
        return "https://app.nara.io/swap"
