"""Check Travessia curator attribution and chain-scoped Tauri classifications."""

from types import SimpleNamespace

import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.accountable.vault import AccountableVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.curator import identify_curator
from eth_defi.vault.strategy_tag import StrategyTag

TARGETS = (
    VaultSpec(1, "0x4c18e2bb9942b12b28e780acf2d9ec2dda126df9"),
    VaultSpec(43114, "0x9c3da70cd7fedeaef528d060ea99ace133e08fd2"),
)
EXPECTED = {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending, StrategyTag.inventory_financing}


@pytest.mark.parametrize("spec", TARGETS)
def test_travessia_attribution_and_tags(spec: VaultSpec) -> None:
    """Identify the Tauri product and classify representative share deployments.

    The adapter lookup must normalise address casing, return independent sets
    and leave same-address deployments on unreviewed chains unclassified.

    :param spec: Reviewed chain and share-token address.
    :return: ``None`` after checking curator and strategy resolution.
    """
    assert identify_curator(spec.chain_id, "TTV", "Travessia Tauri Vault", spec.vault_address, "accountable") == "travessia-credit"
    vault = SimpleNamespace(chain_id=spec.chain_id, address=HexAddress(spec.vault_address.upper()))
    tags = AccountableVault.get_strategy_tags(vault)
    assert tags == EXPECTED
    tags.clear()
    assert AccountableVault.get_strategy_tags(vault) == EXPECTED
    vault.chain_id = 42
    assert AccountableVault.get_strategy_tags(vault) is None
