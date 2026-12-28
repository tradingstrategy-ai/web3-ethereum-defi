"""Check Vectis attribution, chain-scoped tags and the persisted tag refresh."""

import datetime

import pytest
from web3 import Web3

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.accountable.vault import AccountableVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.curator import identify_curator
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault_protocols.repairs.strategy_tags import resolve_strategy_tags

TARGET = VaultSpec(1, "0x05ed3da1deeaaa57c8e09986e95ac271572dcf89")
EXPECTED_TAGS = {StrategyTag.arbitrage, StrategyTag.delta_neutral, StrategyTag.funding_rate_arbitrage, StrategyTag.perpetual_futures, StrategyTag.algorithmic_trading}


def test_vectis_curator() -> None:
    """Resolve Vectis through manager metadata and the verified vault branding.

    Missing manager metadata must still resolve the published vault name,
    while unrelated names must not acquire this curator.

    :return: ``None`` after checking manager and name attribution.
    """
    for name, manager in (("Unbranded vault", " Vectis Finance "), ("Vectis UltraX Arb", "")):
        assert identify_curator(1, "VUXA", name, TARGET.vault_address, "accountable", manager_name=manager) == "vectis-finance"
    assert identify_curator(1, "", "Unrelated Vectis strategy", TARGET.vault_address, "accountable") is None


@pytest.mark.parametrize("chain_id", [1, 143, 8453])
def test_vectis_strategy_tags(chain_id: int) -> None:
    """Keep the reviewed classification on Ethereum and return fresh sets.

    Construct a real adapter without making RPC calls. The same address on
    other chains and unreviewed addresses must retain missing information.

    :param chain_id: Candidate chain for the Vectis share-token address.
    :return: ``None`` after checking exact classifications and copy isolation.
    """
    vault = AccountableVault(Web3(), VaultSpec(chain_id, TARGET.vault_address))
    tags = vault.get_strategy_tags()
    assert tags == (EXPECTED_TAGS if chain_id == 1 else None)
    if tags is not None:
        tags.clear()
        assert vault.get_strategy_tags() == EXPECTED_TAGS
    assert AccountableVault(Web3(), VaultSpec(chain_id, "0x0000000000000000000000000000000000000000")).get_strategy_tags() is None
    spec = VaultSpec(chain_id, TARGET.vault_address)
    now = datetime.datetime(2026, 11, 9)  # noqa: DTZ001 - Repository timestamps use naive UTC.
    detection = ERC4262VaultDetection(chain_id, spec.vault_address, 25888215, now, {ERC4626Feature.accountable_like}, now, 22, 1)
    resolved = resolve_strategy_tags(spec, {"Protocol": "Accountable", "_detection_data": detection})
    assert (resolved[0] if resolved is not None else None) == (EXPECTED_TAGS if chain_id == 1 else None)
