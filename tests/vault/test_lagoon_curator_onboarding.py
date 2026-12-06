"""Reviewed Lagoon curator records, stale metadata and strategy coverage."""

import pytest

from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.curator import identify_curator
from eth_defi.vault.strategy_tag import StrategyTag


@pytest.mark.parametrize(
    ("chain", "address", "slug"),
    [
        (1, "0x7d2c2f54792ad72cb834d298f542145b06b703cb", "murmurr"),
        (1, "0x47491305479635357df29fe0cb6f1af10e51d4da", "navi"),
        (42161, "0x9e6de1f581d63129af453fe1ea7253b280b4dca8", "volta90"),
        (8453, "0x87b433543660001cf64ad50afc51cc2a27e73e1d", "ark2042"),
    ],
)
def test_reviewed_lagoon_curator_overrides(chain: int, address: str, slug: str) -> None:
    """Exact deployments override stale names, manager fields and declarations.

    An unrelated same-address deployment must not inherit this attribution.
    The Murmurr case covers metadata from its former DeTrade-labelled product.

    :param chain: Reviewed deployment chain.
    :param address: Reviewed contract address.
    :param slug: Verified current or historical curator.
    :return: ``None`` after checking precedence and chain separation.
    """
    assert identify_curator(chain, "", "DeTrade Morpho X-Chain USDC", address.upper(), "lagoon-finance", manager_name="DeTrade", declared_curator_slug="detrade") == slug
    assert identify_curator(31337, "", "Unbranded vault", address, "lagoon-finance") is None


def test_lagoon_co_curator_keeps_gami_primary() -> None:
    """Keep the upstream order unless a reviewed address overrides it.

    :return: ``None`` after checking both co-curator resolution paths.
    """
    assert identify_curator(1, "", "Gami lvlUSD", "0x59b7942f7d2afd085691ce65c152e0d38d4eff22", "lagoon-finance", manager_name="Gami, Stake Capital") == "gami"
    assert identify_curator(8453, "", "MSA - Portefeuille Dynamique", "0xf56bfe07b8d6e6d74258cdb6969a633629b06b08", "lagoon-finance", manager_name="MSA, Gami") == "gami"


@pytest.mark.parametrize(
    ("chain", "address", "expected"),
    [
        (1, "0x7d2c2f54792ad72cb834d298f542145b06b703cb", "algorithmic_trading discretionary_trading lending lending_optimisation"),
        (1, "0x47491305479635357df29fe0cb6f1af10e51d4da", None),
        (42161, "0x9e6de1f581d63129af453fe1ea7253b280b4dca8", "algorithmic_trading directional_trading discretionary_trading perpetual_futures"),
        (1, "0x59b7942f7d2afd085691ce65c152e0d38d4eff22", "lending liquidity_provider multistrategy"),
    ],
)
def test_new_curator_vault_strategy_coverage(chain: int, address: str, expected: str | None) -> None:
    """Resolve representative reviewed strategies and keep unknown strategies empty.

    The reviewed mappings already cover these strategies. NAVI's exact vault
    lacks strategy text and must not inherit lending from its operator's brand.

    :param chain: Reviewed chain identifier.
    :param address: Exact associated vault contract.
    :param expected: Canonical strategy identifiers, or absent information.
    :return: ``None`` after checking the real adapter hook without RPC.
    """
    vault = object.__new__(LagoonVault)
    vault.spec = VaultSpec(chain, address)
    assert vault.get_strategy_tags() == ({StrategyTag(tag) for tag in expected.split()} if expected else None)


@pytest.mark.parametrize(
    ("chain", "address"),
    [
        (1, "0x845339546d90e6e21fdb9638cc7d8d15ebb5e4ac"),
        (143, "0x9f209b43559b13b783eaa0a6686921c7b174f269"),
    ],
)
def test_murmurr_morpho_sleeve_coverage(chain: int, address: str) -> None:
    """Dispatch plain and optimised lending strategies through both Morpho adapters.

    Both Morpho generations expose the optimised and plain lending tags.

    :param chain: Exact chain from the official product link.
    :param address: Exact linked sleeve contract.
    :return: ``None`` after checking adapter strategy resolution.
    """
    for adapter in (MorphoV1Vault, MorphoV2Vault):
        vault = object.__new__(adapter)
        vault.spec = VaultSpec(chain, address)
        expected = {StrategyTag.lending}
        if chain == 1:
            expected |= {StrategyTag.discretionary_trading, StrategyTag.algorithmic_trading, StrategyTag.lending_optimisation}
        assert vault.get_strategy_tags() == expected


def test_unverified_volta_name_does_not_establish_curator() -> None:
    """A product name alone cannot establish a relationship to VOLTA90.

    Only exact operator-linked contracts or upstream manager metadata should
    resolve; an arbitrary other contract bearing this name is insufficient.

    :return: ``None`` after checking the unsupported identity stays missing.
    """
    assert identify_curator(1, "", "VOLTA90 MULTI ASSET STRATEGY", "0x0000000000000000000000000000000000000123", "lagoon-finance") is None
