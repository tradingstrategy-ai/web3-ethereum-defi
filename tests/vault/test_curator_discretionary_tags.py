"""Reviewed human-selection classifications and their persistence boundaries."""

import datetime

import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault_protocols.repairs.strategy_tags import resolve_strategy_tags

#: Representative reviewed deployments and their previous and current tags.
REVIEWED = (
    (1, "0x10dbaf26e61db145c9af764fcd3bdd3993e3ce8a", "Lagoon Finance", None, None),
    (1, "0x401550bc1ce4fb0ffdd86015f49142bbaad29ad8", "Lagoon Finance", "algorithmic_trading directional_trading discretionary_trading perpetual_futures", "algorithmic_trading directional_trading discretionary_trading perpetual_futures"),
    (1, "0x7d2c2f54792ad72cb834d298f542145b06b703cb", "Lagoon Finance", "algorithmic_trading lending lending_optimisation", "algorithmic_trading discretionary_trading lending lending_optimisation"),
    (8453, "0x8092ca384d44260ea4feaf7457b629b8dc6f88f0", "Lagoon Finance", "amm carry_trade lending lending_looping lending_optimisation liquidity_provider multistrategy", "amm carry_trade discretionary_trading lending lending_looping lending_optimisation liquidity_provider multistrategy rwa"),
    (1, "0x845339546d90e6e21fdb9638cc7d8d15ebb5e4ac", "Morpho", "lending", "algorithmic_trading discretionary_trading lending lending_optimisation"),
    (143, "0x9f209b43559b13b783eaa0a6686921c7b174f269", "Morpho", "lending", "lending"),
)


@pytest.mark.parametrize(("chain", "address", "protocol", "before", "after"), REVIEWED)
def test_reviewed_strategy_tags(chain: int, address: str, protocol: str, before: str | None, after: str | None) -> None:
    """Exercise representative classifications through real accessors and the repair resolver.

    Fixed-universe, automated and undocumented products remain distinct from
    human-selected investments. Mixed execution keeps both supported tags.

    :param chain: Exact deployment chain.
    :param address: Reviewed contract address.
    :param protocol: Protocol identity used to select the real accessor.
    :param before: Frozen prior classifications, used for migration fixtures.
    :param after: Frozen expected canonical identifiers, or missing information.
    :return: None after checking accessors, migration agreement and copy isolation.
    """
    adapters = (MorphoV1Vault, MorphoV2Vault) if protocol == "Morpho" else (LagoonVault,)
    features = (ERC4626Feature.morpho_like, ERC4626Feature.morpho_v2_like) if protocol == "Morpho" else (ERC4626Feature.lagoon_like,)
    spec = VaultSpec(chain, HexAddress(address))
    expected = {StrategyTag(tag) for tag in after.split()} if after else None
    for adapter, feature in zip(adapters, features, strict=True):
        vault = object.__new__(adapter)
        vault.spec = VaultSpec(chain, HexAddress(address.upper()))
        assert vault.get_strategy_tags() == expected
        resolved = resolve_strategy_tags(spec, _row(spec, protocol, {feature}, before))
        assert (resolved[0] if resolved else None) == expected
        tags = vault.get_strategy_tags()
        if tags is not None:
            tags.clear()
            assert vault.get_strategy_tags() == expected
        if before != after:
            vault.spec = VaultSpec(31337, HexAddress(address))
            assert vault.get_strategy_tags() == ({StrategyTag.lending} if protocol == "Morpho" else None)


def _row(spec: VaultSpec, protocol: str, features: set[ERC4626Feature], tags: str | None) -> dict:
    """Create a persisted row with realistic detection and preservation sentinels.

    Tests use only isolated metadata files, with no RPC or provider requests.

    :param spec: Deployment identity.
    :param protocol: Persisted protocol name.
    :param features: Adapter detection evidence.
    :param tags: Previous canonical strategy identifiers, or missing tags.
    :return: A row with independently observable unrelated fields.
    """
    timestamp = datetime.datetime(2026, 11, 10)  # noqa: DTZ001 - Persisted timestamps are naive UTC.
    detection = ERC4262VaultDetection(chain=spec.chain_id, address=spec.vault_address, first_seen_at_block=1, first_seen_at=timestamp, features=features, updated_at=timestamp, deposit_count=1, redeem_count=1)
    return {"Protocol": protocol, "_detection_data": detection, "_description": "Preserve description", "_flags": {"unofficial"}, "_strategy_tags": {StrategyTag(tag) for tag in tags.split()} if tags else None}
