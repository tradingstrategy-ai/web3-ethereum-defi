"""Check the reviewed Accountable strategy inventory without RPC calls."""

from types import SimpleNamespace

import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.accountable.vault import AccountableVault
from eth_defi.vault.strategy_tag import StrategyTag


#: Chain of the independently reviewed BIMA deployment.
BASE_CHAIN_ID = 8453


@pytest.mark.parametrize(
    ("chain_id", "address", "expected"),
    [
        # RWA Backed Lending by Valos
        (143, "0x8d3f9f9eb2f5e8b48efbb4074440d1e2a34bc365", {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending, StrategyTag.lending}),
        # Neutral Trade Autopilot
        (143, "0xaabab7598be3c4fe58c593e73c2f5934b73b573e", {StrategyTag.multistrategy, StrategyTag.delta_neutral, StrategyTag.arbitrage, StrategyTag.funding_rate_arbitrage, StrategyTag.market_making, StrategyTag.perpetual_futures, StrategyTag.options, StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following}),
    ],
)
def test_accountable_reviewed_strategies(chain_id: int, address: str, expected: set[StrategyTag]) -> None:
    """Check published strategies through the adapter used by the scanner.

    Exercise case normalisation and return-value isolation for representative
    reviewed API products, with independent expected categories.

    :param chain_id: Reviewed deployment chain.
    :param address: Reviewed share-token address.
    :param expected: Complete classification supported by the source material.
    :return: ``None`` after validating the classification.
    """
    vault = SimpleNamespace(chain_id=chain_id, address=HexAddress(address.upper()))
    tags = AccountableVault.get_strategy_tags(vault)
    assert tags == expected
    tags.clear()
    assert AccountableVault.get_strategy_tags(vault) == expected


@pytest.mark.parametrize(
    ("chain_id", "address"),
    (
        (1, "0x899e270df335287f687fdac8a9089059b042044f"),
        (1, "0xe4ee0fe4b09021fcdf76b165aa1e8eaf7d447c35"),
        (8453, "0xe4ee0fe4b09021fcdf76b165aa1e8eaf7d447c35"),
    ),
)
def test_accountable_cross_chain_isolation(chain_id: int, address: str) -> None:
    """Keep reused addresses scoped to their separately documented products.

    Ethereum's Tauri lending vault and Base's BIMA options vault share an
    address but must never inherit each other's classifications.

    :param chain_id: Candidate chain.
    :param address: Reused or unrelated share address.
    :return: ``None`` after checking isolation.
    """
    vault = SimpleNamespace(chain_id=chain_id, address=HexAddress(address))
    tags = AccountableVault.get_strategy_tags(vault)
    if chain_id == 1 and address.startswith("0xe4ee"):
        assert tags == {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending, StrategyTag.inventory_financing}
    elif chain_id == BASE_CHAIN_ID:
        assert tags == {StrategyTag.options}
    else:
        assert tags is None
