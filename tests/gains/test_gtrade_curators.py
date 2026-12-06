"""Operator attribution for vaults that share the gTrade contract family."""

import pytest

from eth_defi.erc_4626.vault_protocol.nova_markets.constants import NOVA_POOL_ADDRESS
from eth_defi.vault.curator import identify_curator


@pytest.mark.parametrize("protocol_slug", ["gains-network", "gtrade"])
def test_nova_operator_corrects_stale_gains_attribution(protocol_slug: str) -> None:
    """Exact identity overrides the shared contract family and stale declarations."""
    assert identify_curator(42161, "nUSDC", "gTrade (Nova USDC)", NOVA_POOL_ADDRESS, protocol_slug, declared_curator_slug="gains-network") == "nova-markets"


@pytest.mark.parametrize(
    ("chain_id", "address", "name"),
    [
        (42161, "0xb7058370db10f0712eddb297bc3a58c3a2e5c3a7", "Gains Network USDC (staging)"),
        (1, NOVA_POOL_ADDRESS, "Nova Markets"),
        (56, "0xfb34af2138280e13b0759fd322fe63fccc7508a6", "Gains Network X-Solaris USD"),
        (42161, "0x000000000000000000000000000000000000f00d", "Gains Network"),
    ],
)
def test_contract_family_does_not_establish_operator(chain_id: int, address: str, name: str) -> None:
    """Names and legacy declared curators do not verify an unknown deployment."""
    assert identify_curator(chain_id, "", name, address, "gains-network", declared_curator_slug="gains-network") is None


def test_gains_name_does_not_attribute_unrelated_protocol() -> None:
    """The Gains organisation name cannot override a different protocol identity."""
    assert identify_curator(1, "GNS", "Gains Network", "0x000000000000000000000000000000000000f00d", "morpho") is None
