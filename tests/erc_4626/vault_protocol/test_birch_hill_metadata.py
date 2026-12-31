"""Check curator attribution and strategy tags for both Birch Hill deployments."""

import pytest

from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.erc_4626.vault_protocol.yearn.vault import BIRCH_HILL_RWA_USDC, YearnV3Vault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.curator import identify_curator
from eth_defi.vault.strategy_tag import StrategyTag

EXPECTED_TAGS = {StrategyTag.lending, StrategyTag.rwa, StrategyTag.rwa_lending}


@pytest.mark.parametrize("protocol", ["yearn", "erc-4626"])
def test_birch_hill_flagship_curator(protocol: str) -> None:
    """Prefer the reviewed operator over protocol defaults and stale declarations.

    This export-time override repairs existing rows without refreshing a
    persisted curator field and does not claim same-address deployments elsewhere.

    :param protocol: Fresh or legacy protocol label in an exported row.
    """
    assert identify_curator(8453, "", "Renamed vault", BIRCH_HILL_RWA_USDC.vault_address, protocol, declared_curator_slug="yearn") == "birch-hill"
    assert identify_curator(1, "", "Unbranded vault", BIRCH_HILL_RWA_USDC.vault_address, "erc-4626") is None


def test_birch_hill_strategy_tags() -> None:
    """Resolve both real adapters while keeping unknown deployments unmapped.

    Returned tag sets must be independent of the maintained mapping.
    """
    flagship = YearnV3Vault(None, BIRCH_HILL_RWA_USDC)
    ecosystem = MorphoV2Vault(None, VaultSpec(8453, "0xb038cf3e233b78225f6d350ac8319bec8457db4a"))
    assert flagship.get_strategy_tags() == ecosystem.get_strategy_tags() == EXPECTED_TAGS
    flagship.get_strategy_tags().clear()
    assert flagship.get_strategy_tags() == EXPECTED_TAGS
    assert YearnV3Vault(None, VaultSpec(1, BIRCH_HILL_RWA_USDC.vault_address)).get_strategy_tags() is None
    assert YearnV3Vault(None, VaultSpec(8453, "0x0000000000000000000000000000000000000001")).get_strategy_tags() is None
