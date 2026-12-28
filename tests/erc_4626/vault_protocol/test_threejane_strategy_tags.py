"""Tests for 3Jane strategy classifications."""

from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.threejane.vault import SUSD3_ADDRESS, ThreeJaneVault
from eth_defi.vault.strategy_tag import StrategyTag


def test_threejane_tranche_strategy_tags() -> None:
    """Resolve checksummed USD3 and its junior tranche without sharing mutable tags."""
    vault = object.__new__(ThreeJaneVault)
    vault.vault_address = HexAddress("0x056B269Eb1f75477a8666ae8C7fE01b64dD55eCc")
    expected = {StrategyTag.lending, StrategyTag.rwa, StrategyTag.rwa_lending, StrategyTag.inventory_financing, StrategyTag.multistrategy}
    tags = vault.get_strategy_tags()
    assert tags == expected
    tags.clear()
    assert vault.get_strategy_tags() == expected
    vault.vault_address = HexAddress(SUSD3_ADDRESS)
    assert vault.get_strategy_tags() == expected


def test_unmapped_threejane_strategy_tags_are_missing() -> None:
    """Other addresses remain unclassified until reviewed."""
    vault = object.__new__(ThreeJaneVault)
    vault.vault_address = HexAddress("0x000000000000000000000000000000000000f00d")

    assert vault.get_strategy_tags() is None
