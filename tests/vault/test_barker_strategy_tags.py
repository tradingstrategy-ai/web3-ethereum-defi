"""Verify Barker H1 strategy tags and their persisted refresh without RPC."""

from eth_defi.erc_4626.vault_protocol.barker.vault import BARKER_H1_VAULT_ADDRESS, BarkerVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag

#: Reviewed Barker H1 deployment.
TARGET = VaultSpec(999, BARKER_H1_VAULT_ADDRESS)

#: Canonical tags exposed in vault exports.
EXPECTED = {
    StrategyTag.algorithmic_trading,
    StrategyTag.carry_trade,
    StrategyTag.delta_neutral,
    StrategyTag.lending,
    StrategyTag.leveraged_portfolio,
    StrategyTag.perpetual_futures,
    StrategyTag.portfolio_3x,
    StrategyTag.staff_pick,
}


def test_barker_strategy_tags() -> None:
    """Return canonical tags only for the reviewed HyperEVM deployment."""
    assert StrategyTag("basis_trade") is StrategyTag.basis_trade is StrategyTag.carry_trade
    for spec, expected in (
        (TARGET, EXPECTED),
        (VaultSpec(1, TARGET.vault_address), None),
        (VaultSpec(999, "0x0000000000000000000000000000000000000001"), None),
    ):
        vault = object.__new__(BarkerVault)
        vault.spec = spec
        assert vault.get_strategy_tags() == expected
        assert vault.short_description == ("HYPE carry trade with 3x leverage" if expected else None)
        assert vault.description == ("#### Vault's trading strategy\n\nHYPE carry trade with 3x leverage" if expected else None)
