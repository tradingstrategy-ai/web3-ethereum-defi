"""Sentiment protocol vault support.

Sentiment is a decentralised onchain lending protocol that enables users to
programmatically lend and borrow digital assets on Ethereum and L2s.

The protocol uses a SuperPool architecture where deposits are aggregated
across multiple underlying pools with configurable allocation strategies.
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Supported HyperEVM SuperPool used to verify the minimum-deposit rule.
_REVIEWED_MINIMUM_DEPOSIT_VAULT = HexAddress("0xe45e7272da7208c7a137505dfb9491e330bf1a4e")
#: Its immutable Pool address and the reviewed EIP-1967 implementation.
_REVIEWED_POOL_PROXY = HexAddress("0x36bfd6b40e2c9bbcfd36a6b1f1aa65974f4ffa5d")
_REVIEWED_POOL_IMPLEMENTATION = HexAddress("0x36c41ef34231a9b2ecfe24caa62869b836fd0538")


class SentimentVault(ERC4626Vault):
    """Sentiment SuperPool vault.

    Sentiment SuperPools are ERC-4626 vault aggregators that manage deposits
    across multiple underlying lending pools. They implement fee mechanisms
    and asset reallocation strategies.

    Key features:
    - ERC-4626 compliant vault aggregator
    - Fees are taken from interest earned
    - Deposits are allocated across multiple pools via deposit/withdraw queues
    - Supports allocator-based reallocation

    - Homepage: https://www.sentiment.xyz/
    - Documentation: https://docs.sentiment.xyz/
    - GitHub: https://github.com/sentimentxyz/protocol-v2
    - Audits: https://github.com/sentimentxyz/protocol-v2/tree/master/audits
    - Example vault: https://hyperevmscan.io/address/0xe45e7272da7208c7a137505dfb9491e330bf1a4e
    """

    def get_super_pool_contract(self):
        """Get the SuperPool contract instance."""
        return get_deployed_contract(
            self.web3,
            "sentiment/SuperPool.json",
            self.vault_address,
        )

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the rate-dependent one-raw-share floor for the reviewed SuperPool.

        The `verified HyperEVM SuperPool <https://hyperevmscan.io/address/0xe45e7272da7208c7a137505dfb9491e330bf1a4e#code>`__
        accrues first, rounds assets to shares down and rejects zero shares.
        ``previewMint(1)`` simulates the same accrual and fee-share supply, then
        rounds the inverse up to give the minimum raw asset amount.

        The singleton `Pool implementation <https://hyperevmscan.io/address/0x36c41ef34231a9b2ecfe24caa62869b836fd0538#code>`__
        can also reject zero-share deposits. ``_supplyToPools()`` catches that
        failure and leaves the assets idle, so the pool adds no deposit floor.
        The reader checks the configured Pool proxy and implementation before
        applying that result. The SuperPool's immutable asset sets the
        denomination.

        :param block_identifier: Block at which the pool implementation,
            denomination and conversion are read.
        :return: Minimum in denomination-token units, or ``None`` outside the
            reviewed deployment or when its implementation or token metadata
            is unavailable. RPC failures propagate to the caller.
        """
        if self.chain_id != 999 or self.vault_address.lower() != _REVIEWED_MINIMUM_DEPOSIT_VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        super_pool = self.get_super_pool_contract()
        pool_address = super_pool.functions.POOL().call(block_identifier=block).lower()
        if pool_address != _REVIEWED_POOL_PROXY:
            return None
        pool_implementation = fetch_eip1967_implementation(self.web3, pool_address, block)
        if pool_implementation != _REVIEWED_POOL_IMPLEMENTATION:
            return None

        denomination = self.denomination_token
        if denomination is None or denomination.decimals is None:
            return None

        raw_minimum = self.vault_contract.functions.previewMint(1).call(block_identifier=block)
        return denomination.convert_to_decimals(raw_minimum)

    def has_custom_fees(self) -> bool:
        """Sentiment has a configurable fee on interest earned."""
        return True

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Sentiment does not have a separate management fee.

        All fees are taken from interest earned (performance-based).
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the fee taken from interest earned.

        The fee is stored as a value out of 1e18, so we divide by 1e18 to get
        the decimal representation.

        :return:
            Fee as a decimal (e.g., 0.1 for 10% fee), or None if fee reading fails.
        """
        try:
            contract = self.get_super_pool_contract()
            fee_raw = contract.functions.fee().call(block_identifier=block_identifier)
            # Fee is denominated out of 1e18, so divide to get decimal
            return fee_raw / 1e18
        except Exception as e:
            logger.warning("Could not read Sentiment SuperPool fee for %s: %s", self.vault_address, e)
            return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Sentiment SuperPools allow instant withdrawals when liquidity is available.

        Withdrawal may be limited if underlying pools have insufficient liquidity.
        """
        return None

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Report Sentiment's direct withdrawal timing.

        SuperPools do not impose a request, cooldown, or epoch. Underlying
        pool liquidity can still restrict an otherwise immediate redemption.
        See the `Sentiment protocol source
        <https://github.com/sentimentxyz/protocol-v2>`__.

        :return:
            A zero-length ``instant`` period.
        """
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get a link to the vault on Sentiment app.

        Since Sentiment doesn't have individual vault pages with addresses,
        we link to the main lend page.
        """
        return "https://app.sentiment.xyz/"
