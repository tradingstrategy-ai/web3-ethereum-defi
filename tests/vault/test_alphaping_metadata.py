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
@pytest.mark.parametrize("key", tuple(ALPHAPING_MORPHO_VAULT_METADATA))
def test_morpho_handwritten_descriptions_without_rpc(vault_class: type[MorphoV1Vault | MorphoV2Vault], key: tuple[int, str]) -> None:
    """Read every reviewed description without requiring API or RPC metadata."""
    vault = vault_class(Web3(), VaultSpec(*key))
    metadata = ALPHAPING_MORPHO_VAULT_METADATA[key]
    assert vault.description == metadata.description
    assert vault.short_description == metadata.short_description


@pytest.mark.parametrize("vault_class", [MorphoV1Vault, MorphoV2Vault])
def test_unrelated_morpho_vault_keeps_default_descriptions(vault_class: type[MorphoV1Vault | MorphoV2Vault]) -> None:
    """Preserve the normal empty description for unreviewed Morpho products."""
    vault = vault_class(Web3(), VaultSpec(1, "0x0000000000000000000000000000000000000001"))
    assert vault.description is None
    assert vault.short_description is None


@pytest.mark.parametrize("key", tuple(ALPHAPING_IPOR_VAULT_METADATA))
@pytest.mark.parametrize("api_metadata", [None, {"description": "An obsolete description."}])
def test_ipor_handwritten_descriptions_override_missing_or_stale_metadata(key: tuple[int, str], api_metadata: dict | None) -> None:
    """Legacy IPOR copy remains available with missing or outdated API data."""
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


def test_only_explicitly_deprecated_ipor_deployment_is_described_as_deprecated() -> None:
    """A hidden listing alone must not be treated as evidence of deprecation."""
    deprecated = ALPHAPING_IPOR_VAULT_METADATA[1, "0x29d322dd088e9b9d1416f43188954f08748fafbb"]
    assert "deprecated" in deprecated.description
    assert "Deprecated" in deprecated.short_description
    assert all("deprecated" not in metadata.description for metadata in ALPHAPING_IPOR_VAULT_METADATA.values() if metadata is not deprecated)
