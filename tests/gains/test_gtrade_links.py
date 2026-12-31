"""Deployment-aware Gains-family vault-link tests."""

import pytest

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.gains.vault import GainsVault
from eth_defi.erc_4626.vault_protocol.nova_markets.constants import NOVA_POOL_ADDRESS
from eth_defi.vault.base import VaultSpec


@pytest.mark.parametrize(
    ("chain_id", "address", "expected"),
    [
        (42161, "0xd3443ee1e91af28e5fb858fbd0d72a63ba8046e0", "https://gains.trade/vaults/gUSDC"),
        (4326, "0x46344456f130e9dcdea7f98cdb0e02fb9f4ab72d", "https://gains.trade/vaults/gUSDM"),
    ],
)
def test_verified_product_pages(chain_id: int, address: str, expected: str) -> None:
    """Published token routes and Nova's independently operated app are selected."""
    vault = GainsVault(web3=None, spec=VaultSpec(chain_id, address.upper().replace("0X", "0x")), features={ERC4626Feature.gains_like})
    assert vault.get_link() == expected


@pytest.mark.parametrize(
    ("chain_id", "address"),
    [
        (42161, "0x000000000000000000000000000000000000f00d"),
        (1, NOVA_POOL_ADDRESS),
        pytest.param(42161, "0x20d419a8e12c45f88fda7c5760bb6923cee27f98", marks=pytest.mark.skip(reason="Ostium no longer supported")),
    ],
)
def test_unverified_or_different_chain_retains_explorer(chain_id: int, address: str) -> None:
    """An address or compatible contract alone cannot select a deposit app."""
    vault = GainsVault(web3=None, spec=VaultSpec(chain_id, address), features={ERC4626Feature.gains_like})
    assert vault.get_link().lower() == f"https://routescan.io/address/{address}"
