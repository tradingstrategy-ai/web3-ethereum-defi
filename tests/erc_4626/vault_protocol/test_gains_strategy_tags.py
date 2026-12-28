"""Evidence-based, deployment-scoped Gains-family strategy classifications."""

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.gains.vault import GainsVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag

EXPECTED_TAGS = {StrategyTag.amm, StrategyTag.liquidity_provider, StrategyTag.market_making, StrategyTag.market_making_amm, StrategyTag.perpetual_futures}


def test_tags_are_copied_and_chain_scoped() -> None:
    """A caller cannot mutate the maintained tags or reuse them on another chain."""
    address = "0xd3443ee1e91af28e5fb858fbd0d72a63ba8046e0"
    vault = GainsVault(web3=None, spec=VaultSpec(42161, address), features={ERC4626Feature.gains_like})
    tags = vault.get_strategy_tags()
    tags.clear()
    assert vault.get_strategy_tags() == EXPECTED_TAGS
    other_chain = GainsVault(web3=None, spec=VaultSpec(1, address), features={ERC4626Feature.gains_like})
    assert other_chain.get_strategy_tags() is None


def test_unmapped_gains_like_vault_returns_none() -> None:
    """An unclassified compatible vault preserves the missing distinction."""
    vault = GainsVault(web3=None, spec=VaultSpec(42161, "0x000000000000000000000000000000000000f00d"), features={ERC4626Feature.gains_like})
    assert vault.get_strategy_tags() is None
