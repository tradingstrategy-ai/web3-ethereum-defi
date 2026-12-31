"""Check the reviewed AlphaPing inventory and adapter description precedence."""

import pytest
from web3 import Web3

from eth_defi.erc_4626.vault_protocol.ipor.vault import IPORVault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.handwritten_metadata import (
    ALPHAPING_IPOR_VAULT_METADATA,
    ALPHAPING_MORPHO_VAULT_METADATA,
    MORINI_CAPITAL_VAULT_METADATA,
    get_handwritten_vault_metadata,
)

FOREX_ADDRESS = "0x153Bd1abE60104Bd46aa05a27fA12D1346D64A57"


def test_handwritten_metadata_normalises_addresses_and_isolates_chains() -> None:
    """Resolve renamed products by address without losing existing Morini copy."""
    metadata = get_handwritten_vault_metadata(1, FOREX_ADDRESS)
    assert metadata is get_handwritten_vault_metadata(1, FOREX_ADDRESS.lower())
    assert metadata.short_description == "USDC lending against tokenised Turkish currency and equity strategies."
    assert get_handwritten_vault_metadata(8453, FOREX_ADDRESS) is None
    assert get_handwritten_vault_metadata(1, "0x0000000000000000000000000000000000000001") is None
    for (chain_id, address), morini_metadata in MORINI_CAPITAL_VAULT_METADATA.items():
        assert get_handwritten_vault_metadata(chain_id, address) is morini_metadata


@pytest.mark.parametrize("vault_class", [MorphoV1Vault, MorphoV2Vault])
def test_morpho_handwritten_descriptions_without_rpc(vault_class: type[MorphoV1Vault | MorphoV2Vault]) -> None:
    """Resolve the same reviewed copy through both Morpho adapter versions."""
    key = (1, FOREX_ADDRESS.lower())
    vault = vault_class(Web3(), VaultSpec(1, FOREX_ADDRESS))
    metadata = ALPHAPING_MORPHO_VAULT_METADATA[key]
    assert vault.description == metadata.description
    assert vault.short_description == metadata.short_description


@pytest.mark.parametrize("vault_class", [MorphoV1Vault, MorphoV2Vault])
def test_unrelated_morpho_vault_keeps_default_descriptions(vault_class: type[MorphoV1Vault | MorphoV2Vault]) -> None:
    """Preserve the normal empty description for unreviewed Morpho products."""
    vault = vault_class(Web3(), VaultSpec(1, "0x0000000000000000000000000000000000000001"))
    assert vault.description is None
    assert vault.short_description is None


@pytest.mark.parametrize("api_metadata", [None, {"description": "An obsolete description."}])
def test_ipor_handwritten_descriptions_override_missing_or_stale_metadata(api_metadata: dict | None) -> None:
    """Legacy IPOR copy remains available with missing or outdated API data."""
    key = (1, "0xb4790cfdf1df71c2e4ac2f5c43dbcb975ad447ae")
    vault = IPORVault(Web3(), VaultSpec(*key))
    vault.__dict__["ipor_metadata"] = api_metadata
    metadata = ALPHAPING_IPOR_VAULT_METADATA[key]
    assert vault.description == metadata.description
    assert vault.short_description == metadata.short_description


@pytest.mark.parametrize("api_metadata", [None, {"description": "First sentence. More detail.", "prospectus_link": "https://example.com/prospectus"}])
def test_unrelated_ipor_vault_keeps_api_copy(api_metadata: dict | None) -> None:
    """Retain IPOR's existing prospectus and first-sentence behaviour."""
    vault = IPORVault(Web3(), VaultSpec(1, "0x0000000000000000000000000000000000000001"))
    vault.__dict__["ipor_metadata"] = api_metadata
    if api_metadata:
        assert vault.description == "First sentence. More detail.\n\n[View prospectus](https://example.com/prospectus)"
        assert vault.short_description == "First sentence."
    else:
        assert vault.description is None
        assert vault.short_description is None
