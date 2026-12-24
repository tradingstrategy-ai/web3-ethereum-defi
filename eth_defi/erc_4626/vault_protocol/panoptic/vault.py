"""Panoptic perpetual options vault support."""

from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.panoptic.tags import STRATEGY_TAGS
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

#: Reviewed directly deployed Return Finance USDC vault on Optimism.
RETURN_FINANCE_USDC_VAULT = "0x8718266f35d05a36b9da0a80fde6c7f15e0a241d"
RETURN_FINANCE_USDC_DEPLOYMENT_BLOCK = 97_992_174

#: Reviewed Panoptic POPT-V1.1 USDC vault on Base.
PANOPTIC_BASE_USDC_VAULT = "0xabbad7a755bdf9bbec357e2bdf4c02934a8d7a71"

#: First Base block with the reviewed POPT-V1.1 clone's runtime code.
PANOPTIC_BASE_USDC_DEPLOYMENT_BLOCK = 29_548_373


class PanopticVault(ERC4626Vault):
    """Panoptic-compatible perpetual-option and Uniswap LP vault.

    The detector also uses this adapter for Return Finance products that share
    Panoptic-compatible vault interfaces.
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report no amount floor for the reviewed Panoptic and Return Finance vaults.

        The `Base POPT-V1.1 vault <https://basescan.org/address/0xabbad7a755bdf9bbec357e2bdf4c02934a8d7a71#code>`__
        is a minimal proxy to the exact-match verified
        `CollateralTracker implementation <https://sourcify.dev/server/v2/contract/8453/0x00000000000308ea65edd5142b8189a17d2decfa?fields=sources,compilation,proxyResolution>`__.
        Its ``deposit()`` caps assets at ``type(uint104).max`` and rounds the
        share quote down. ``_mint()`` accepts zero shares, initialization
        seeds virtual assets and shares, and the PoolManager callback makes
        no transfer for a zero asset delta.

        `ReturnFinanceUSDCVault.deposit() <https://sourcify.dev/server/v2/contract/10/0x8718266f35d05a36b9da0a80fde6c7f15e0a241d?fields=sources>`__
        checks account admission and pause state before calling the inherited
        OpenZeppelin deposit. That path checks the upper deposit limit and
        creates shares without a lower amount check.

        The `Return Finance Spark USDC implementation on Ethereum
        <https://sourcify.dev/server/v2/contract/1/0x7c8b58478e993aa04354fc8634c0192afb487425?fields=sources>`__
        swaps USDC for DAI through Uniswap V3 after deposit, then deposits
        the result into sDAI. The pool state and configured slippage affect
        deposit acceptance, leaving the amount floor unknown for this route.

        :param block_identifier: State block for the reviewed deployment.
        :return: Zero for the reviewed Base and Optimism vaults, otherwise
            ``None``.
        """
        address = self.vault_address.lower()
        if self.chain_id == 8453 and address == PANOPTIC_BASE_USDC_VAULT:
            deployment_block = PANOPTIC_BASE_USDC_DEPLOYMENT_BLOCK
        elif self.chain_id == 10 and address == RETURN_FINANCE_USDC_VAULT:
            deployment_block = RETURN_FINANCE_USDC_DEPLOYMENT_BLOCK
        else:
            return None
        if block_identifier == "earliest" or (isinstance(block_identifier, int) and block_identifier < deployment_block):
            return None
        return Decimal(0)

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the maintained strategy tags for this Panoptic vault.

        :return:
            Copy of the tag set, or ``None`` when this vault has not yet been
            classified.
        """
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)
