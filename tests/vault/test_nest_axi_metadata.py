"""Check the AXI description override and its isolated persisted-copy repair."""

import pytest
from web3 import Web3

from eth_defi.erc_4626.vault_protocol.nest.vault import NestVault
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata

TARGET = VaultSpec(98866, "0xe154b281bd9ef3bd94df2364799d0b22b1d4ebd0")


@pytest.mark.parametrize("cached_metadata", [None, {"description": "Old marketing copy", "short_description": "Old summary"}])
def test_nest_axi_override(cached_metadata: dict | None) -> None:
    """Prefer reviewed copy even when the provider cache is absent or stale.

    The override supplies both fields with their respective output formats.
    A checksum address must resolve to the same reviewed entrypoint.

    :param cached_metadata: Missing or stale first-party cache record.
    :return: ``None`` after checking the rendered text.
    """
    vault = NestVault(web3=None, spec=TARGET)
    vault.__dict__["nest_metadata"] = cached_metadata
    metadata = get_handwritten_vault_metadata(TARGET.chain_id, Web3.to_checksum_address(TARGET.vault_address))
    assert metadata is not None
    assert vault.description == metadata.description
    assert vault.short_description == metadata.short_description
    assert vault.description == normalise_vault_description(vault.description)
    assert vault.short_description == normalise_vault_short_description(vault.short_description)
    assert "\n\n" in vault.description


def test_nest_axi_override_avoids_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep reviewed descriptions available without a provider metadata read.

    Make provider metadata access fail so the test covers an uncached adapter,
    rather than just a cached empty response.

    :param monkeypatch: Replace the provider metadata accessor.
    :return: ``None`` after reading both descriptions without provider access.
    """

    def unavailable(_vault: NestVault) -> None:
        """Reject an unexpected provider read during override resolution.

        :param _vault: Adapter whose descriptions must use maintained copy.
        :return: Never returns; a provider read is a test failure.
        """
        pytest.fail("AXI descriptions must not read provider metadata")

    monkeypatch.setattr(NestVault, "nest_metadata", property(unavailable))
    vault = NestVault(web3=None, spec=TARGET)
    assert vault.description
    assert vault.short_description


@pytest.mark.parametrize("spec", [VaultSpec(1, TARGET.vault_address), VaultSpec(98866, "0x0000000000000000000000000000000000000001")])
def test_nest_axi_override_scope(spec: VaultSpec) -> None:
    """Retain provider descriptions for other chains and vault addresses.

    Reusing the AXI address on another chain must not apply the Plume override.

    :param spec: A deployment outside the reviewed chain/address pair.
    :return: ``None`` after checking provider fallback.
    """
    assert get_handwritten_vault_metadata(spec.chain_id, spec.vault_address) is None
    vault = NestVault(web3=None, spec=spec)
    vault.__dict__["nest_metadata"] = {"description": "Provider description.", "short_description": "Provider summary."}
    assert vault.description == "Provider description."
    assert vault.short_description == "Provider summary."
