"""Liquid Royalty vault support."""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.liquid_royalty.tags import STRATEGY_TAGS
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

logger = logging.getLogger(__name__)

#: Reviewed Berachain proxy implementations for the supported Liquid Royalty vaults.
_REVIEWED_IMPLEMENTATIONS = {
    # ALAR SailOut Royalty proxy.
    "0x09cea16a2563c2d7d807c86f5b8da760389b5915": frozenset({"0xc046dd6a435d30e716616ef399460ca81eaa35bb"}),
    # Junior tranche proxy.
    "0x3a0a97dca5e6cacc258490d5ece453412f8e1883": frozenset({"0x6db72ed03efea49d00c601fd4738c06a250fe0dd"}),
    # Senior proxy before and after the MetaSeniorVault upgrade.
    "0xc38421e5577250eba177bc5bc832e747bea13ee0": frozenset(
        {
            "0xa4e99ae599e2f656917335a5b09a06c420954768",
            "0x73bc7ad5f8ca395dd43697241f382e3f3ff74e60",
        }
    ),
}


class LiquidRoyaltyVault(ERC4626Vault):
    """Liquid Royalty vault.

    Liquid Royalty is a vault protocol on Berachain implementing a tiered vault
    architecture with profit spillover and cascading backstop mechanisms.

    Vault types include:

    - Senior vault: primary yield-generating vault
    - Junior vault: receives 80% of Senior's excess profits (spillover) and provides secondary backstop
    - ALAR SailOut Royalty vault: uses USDe as the underlying asset

    - Website: https://www.liquidroyalty.com/vaults
    - Smart contracts: https://github.com/stratosphere-network/LiquidRoyaltyContracts
    - Example vault: https://berascan.com/address/0x09cea16a2563c2d7d807c86f5b8da760389b5915
    """

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the maintained strategy tags for this Liquid Royalty vault.

        :return:
            Copy of the tag set, or ``None`` when this address has not yet
            been classified.
        """
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)

    def has_custom_fees(self) -> bool:
        """Liquid Royalty vaults have a 20% early withdrawal penalty within 7-day cooldown."""
        return True

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee.

        :return:
            None as there is no explicit management fee.
        """
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee.

        :return:
            None as there is no explicit performance fee.
        """
        return None

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return zero for the reviewed Liquid Royalty deposits on Berachain.

        The verified `ALAR SailOut implementation <https://berascan.com/address/0xc046dd6a435d30e716616ef399460ca81eaa35bb#code>`__
        and `Junior implementation <https://berascan.com/address/0x6db72ed03efea49d00c601fd4738c06a250fe0dd#code>`__
        deposit USDe through OpenZeppelin's ERC-4626 implementation. It
        permits a zero-asset deposit and rounds down to zero shares for
        sufficiently small amounts. Both the `earlier Senior implementation <https://berascan.com/address/0xa4e99ae599e2f656917335a5b09a06c420954768#code>`__
        and `later Senior implementation <https://berascan.com/address/0x73bc7ad5f8ca395dd43697241f382e3f3ff74e60#code>`__
        also use that conversion. Pause, admission and capacity are separate
        checks. Resolve the proxy target at the observation block.

        :param block_identifier: Block for the proxy implementation lookup.
        :return: Zero in USDe units for the reviewed implementations, or
            ``None`` for other deployments and versions.
        """
        if self.chain_id != 80094:
            return None
        reviewed_implementations = _REVIEWED_IMPLEMENTATIONS.get(self.address.lower())
        if reviewed_implementations is None:
            return None

        implementation = fetch_eip1967_implementation(self.web3, self.address, block_identifier)
        return Decimal(0) if implementation in reviewed_implementations else None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period.

        All Liquid Royalty vaults have a 7-day cooldown period.
        Early withdrawal within this period incurs a 20% liquidation penalty.

        :return:
            7 days cooldown period.
        """
        return datetime.timedelta(days=7)

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link."""
        return "https://www.liquidroyalty.com/vaults"
