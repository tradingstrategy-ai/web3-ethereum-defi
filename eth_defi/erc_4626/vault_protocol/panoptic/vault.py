"""Panoptic perpetual options vault support."""

from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.panoptic.tags import STRATEGY_TAGS
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

#: Reviewed directly deployed Return Finance USDC vault on Optimism.
RETURN_FINANCE_USDC_VAULT = "0x8718266f35d05a36b9da0a80fde6c7f15e0a241d"
RETURN_FINANCE_USDC_DEPLOYMENT_BLOCK = 97_992_174


class PanopticVault(ERC4626Vault):
    """Panoptic-compatible perpetual-option and Uniswap LP vault.

    The detector also uses this adapter for Return Finance products that share
    Panoptic-compatible vault interfaces.
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report the absence of an amount floor for the reviewed Return Finance vault.

        `ReturnFinanceUSDCVault.deposit() <https://sourcify.dev/server/v2/contract/10/0x8718266f35d05a36b9da0a80fde6c7f15e0a241d?fields=sources>`__
        checks account admission and pause state before calling the inherited
        OpenZeppelin deposit. That path checks the upper deposit limit and
        creates shares without a lower amount check.

        :param block_identifier: State block for the reviewed deployment.
        :return: Zero for this Optimism vault after deployment, otherwise ``None``.
        """
        if self.chain_id != 10 or self.vault_address.lower() != RETURN_FINANCE_USDC_VAULT:
            return None
        if block_identifier == "earliest" or (isinstance(block_identifier, int) and block_identifier < RETURN_FINANCE_USDC_DEPLOYMENT_BLOCK):
            return None
        return Decimal(0)

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the maintained strategy tags for this Panoptic vault.

        :return:
            Copy of the tag set, or ``None`` when this vault has not yet been
            classified.
        """
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)
