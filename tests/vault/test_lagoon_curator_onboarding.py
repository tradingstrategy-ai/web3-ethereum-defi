"""Reviewed Lagoon curator records, stale metadata and strategy coverage."""

from eth_defi.vault.curator import identify_curator


def test_reviewed_lagoon_curator_overrides() -> None:
    """Prefer Murmurr's chain-scoped override over the former DeTrade attribution."""
    address = "0x7d2c2f54792ad72cb834d298f542145b06b703cb"
    assert identify_curator(1, "", "DeTrade Morpho X-Chain USDC", address.upper(), "lagoon-finance", manager_name="DeTrade", declared_curator_slug="detrade") == "murmurr"
    assert identify_curator(31337, "", "Unbranded vault", address, "lagoon-finance") is None


def test_lagoon_co_curator_keeps_gami_primary() -> None:
    """Keep the upstream order unless a reviewed address overrides it.

    :return: ``None`` after checking both co-curator resolution paths.
    """
    assert identify_curator(1, "", "Gami lvlUSD", "0x59b7942f7d2afd085691ce65c152e0d38d4eff22", "lagoon-finance", manager_name="Gami, Stake Capital") == "gami"
    assert identify_curator(8453, "", "MSA - Portefeuille Dynamique", "0xf56bfe07b8d6e6d74258cdb6969a633629b06b08", "lagoon-finance", manager_name="MSA, Gami") == "gami"


def test_unverified_volta_name_does_not_establish_curator() -> None:
    """A product name alone cannot establish a relationship to VOLTA90.

    Only exact operator-linked contracts or upstream manager metadata should
    resolve; an arbitrary other contract bearing this name is insufficient.

    :return: ``None`` after checking the unsupported identity stays missing.
    """
    assert identify_curator(1, "", "VOLTA90 MULTI ASSET STRATEGY", "0x0000000000000000000000000000000000000123", "lagoon-finance") is None
