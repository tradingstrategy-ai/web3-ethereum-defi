"""NashPoint protocol support."""

import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3.contract import Contract

from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_7540.vault import ERC7540Vault

logger = logging.getLogger(__name__)

#: Reviewed direct Arbitrum Node deployment.
_REVIEWED_NASHPOINT_NODE_ARBITRUM = HexAddress("0x6ca200319a0d4127a7a473d6891b86f34e312f42")
#: Verified swing-pricing quoter with no lower amount check.
_REVIEWED_NASHPOINT_QUOTER_V1_ARBITRUM = HexAddress("0x23d933b27e73e949453156a1a31c18633a81411a")


class NashpointNodeVault(ERC7540Vault):
    """NashPoint vault.

    Also known as *Node* by NashPoint's internal terminology.

    - Fees are taken at the part of the rebalance, at the start of rebalancing after calculating NAV

    More information:

    - `Contract <https://arbiscan.io/address/0x6ca200319a0d4127a7a473d6891b86f34e312f42#code>`__
    - `Github <https://github.com/nashpoint/nashpoint-smart-contracts>`__
    - `Fee logic <https://github.com/nashpoint/nashpoint-smart-contracts/blob/06d948dd3ac126c389d8cf8f9fd53347a73b5059/src/Node.sol#L377>`__
    - `Docs <https://nashpoint.gitbook.io/nashpoint/user-documentation/node-contract-overview>`__
    """

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="nashpoint/Node.json",
        )

    def has_custom_fees(self) -> bool:
        """Deposit/withdrawal fees."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        return 0.0

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the amount floor for the reviewed direct Arbitrum Node.

        The verified Node's ``deposit`` checks ``maxDeposit`` as an upper
        capacity, calculates shares, then transfers assets and mints those
        shares without rejecting zero assets or zero shares. With swing
        pricing enabled, the reviewed QuoterV1 adjusts the asset amount and
        asks the Node to convert it to shares. This adds no amount floor.
        Return zero only for this exact deployment when swing pricing is
        disabled or its configured quoter is that verified QuoterV1. Both
        configuration reads use the caller's block so a mutable quoter change
        cannot mix states.

        Sources: `verified Node deployment
        <https://arbiscan.io/address/0x6ca200319a0d4127a7a473d6891b86f34e312f42#code>`__
        and `verified QuoterV1 deployment
        <https://arbiscan.io/address/0x23d933b27e73e949453156a1a31c18633a81411a#code>`__.

        :param block_identifier:
            Block at which to read swing pricing and quoter configuration.
        :return:
            Zero in denomination-token units for the reviewed accepted route,
            or ``None`` for other deployments and unverified quoter routes.
        """
        if self.chain_id != 42161 or self.vault_address.lower() != _REVIEWED_NASHPOINT_NODE_ARBITRUM:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        functions = self.vault_contract.functions
        if not functions.swingPricingEnabled().call(block_identifier=block):
            return Decimal(0)
        if functions.quoter().call(block_identifier=block).lower() == _REVIEWED_NASHPOINT_QUOTER_V1_ARBITRUM:
            return Decimal(0)

        return None
