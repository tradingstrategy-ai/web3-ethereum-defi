"""Exercise D2 catalogue overrides and fallback display fields."""

from types import SimpleNamespace

import pytest
from web3 import Web3

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.d2.vault import (
    D2_GLOBAL_MACRO_ADDRESS,
    D2_GLOBAL_MACRO_BLOG_URL,
    D2_GLOBAL_MACRO_DESCRIPTION,
    D2_GLOBAL_MACRO_UPDATE_URL,
    D2_VAULT_NAMES,
    D2Vault,
)
from eth_defi.vault.base import VaultSpec, normalise_vault_description


@pytest.mark.parametrize("address", [Web3.to_checksum_address(D2_GLOBAL_MACRO_ADDRESS)])
def test_globalmacro_description(address: str) -> None:
    """Resolve Markdown without network access for either address casing.

    The long description must preserve source links and paragraph structure
    while retaining announcement links and existing withdrawal notes.

    :param address: Lowercase or checksummed deployment address.
    :return: ``None`` after checking the display fields.
    """
    vault = D2Vault(None, VaultSpec(4663, address), features={ERC4626Feature.d2_like})
    description = vault.description
    assert description == normalise_vault_description(D2_GLOBAL_MACRO_DESCRIPTION)
    assert description.startswith("#### Vault's trading strategy\n\n")
    assert "USDG" not in description
    assert "Pendle Boros" not in description
    assert "GM 2.0" not in description
    assert "Overnight Edge" not in description
    assert "\n\n#### " in description
    assert "**10% loss-limit policy per trading cycle**" in description
    assert "6% net" not in description
    assert "100,000" not in description
    assert "5 to 20 November" not in description
    assert D2_GLOBAL_MACRO_BLOG_URL in description
    assert D2_GLOBAL_MACRO_UPDATE_URL in description
    assert vault.short_description == "Systematic momentum in equity indices, commodities and currencies through options and Hyperliquid perpetual futures"
    assert "**Deposits and withdrawals are closed during the trading phase.**" in vault.get_notes()


@pytest.mark.parametrize("spec", [VaultSpec(1, D2_GLOBAL_MACRO_ADDRESS), VaultSpec(4663, "0x825216a661e05baf68c8bc8b936a135de3f149d3")])
def test_other_d2_description(spec: VaultSpec) -> None:
    """Keep inherited behaviour outside the reviewed chain and address.

    Neither a matching address on another chain nor another Robinhood vault
    should receive GlobalMacro's description.

    :param spec: Deployment outside the reviewed pair.
    :return: ``None`` after checking the inherited empty description.
    """
    assert D2Vault(None, spec, features={ERC4626Feature.d2_like}).description is None


@pytest.mark.parametrize("chain_id,expected,name", [(8453, "seven US stocks", "Hot7"), (10, "Korean stock-market", "Kimchi Premium")])
def test_d2_same_address_different_products(chain_id: int, expected: str, name: str) -> None:
    """Keep Hot7 and Kimchi Premium distinct despite their shared address.

    A checksum spelling must resolve the same reviewed strategy, while an
    unknown chain must not inherit either investment mandate.

    :param chain_id: Reviewed deployment chain.
    :param expected: Distinguishing words in the strategy summary.
    :param name: Public name on this chain.
    :return: ``None`` after checking chain isolation and casing.
    """
    address = "0xafd240a8e564ad34663b6c42475027ed083088a2"
    vault = D2Vault(None, VaultSpec(chain_id, Web3.to_checksum_address(address)), features={ERC4626Feature.d2_like})
    assert expected in vault.short_description
    unknown = D2Vault(None, VaultSpec(1, address), features={ERC4626Feature.d2_like})
    assert unknown.short_description is None
    unknown.share_token = SimpleNamespace(name="Original token")
    assert unknown.name == "Original token"
    assert vault.name == name


def test_d2_catalogue_name_without_description() -> None:
    """A catalogue label can override the token name without inventing copy."""
    key = (999, "0x7da637df83778704464208f092dbdbf9f386df96")
    vault = D2Vault(None, VaultSpec(*key), features={ERC4626Feature.d2_like})
    assert vault.name == D2_VAULT_NAMES[key]
    assert vault.short_description is None
    assert vault.description is None
