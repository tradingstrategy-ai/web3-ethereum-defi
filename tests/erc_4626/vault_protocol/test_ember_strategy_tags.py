"""Verify Ember strategy classifications without an RPC connection."""

from web3 import Web3

from eth_defi.erc_4626.vault_protocol.ember.vault import EmberVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag


def test_ember_strategy_tags_are_chain_scoped() -> None:
    """Expose the reviewed tags and give each caller an independent copy."""
    address = "0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a"
    web3 = Web3()
    zodiac = EmberVault(web3, VaultSpec(143, address))
    unrelated = EmberVault(web3, VaultSpec(42161, address))

    tags = zodiac.get_strategy_tags()
    expected = {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending}
    assert tags == expected
    tags.clear()
    assert zodiac.get_strategy_tags() == expected
    assert unrelated.get_strategy_tags() is None
