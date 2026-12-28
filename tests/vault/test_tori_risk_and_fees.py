"""Verify Tori exposure disclosures and the guarded metadata refresh."""

import pytest

from eth_defi.erc_4626.vault_protocol.tori.disclosures import TORI_EXPOSURE_NOTES, TORI_EXPOSURES, append_tori_disclosure
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VAULT_FLAGS_AND_NOTES, VaultFlag, get_notes
from eth_defi.vault.risk import VaultTechnicalRisk, get_vault_risk

EXPECTED_EXPOSURES = 17
NATIVE = VaultSpec(1, "0x280839980a7ed0d7717f64125fe241012e5f5815")
UPSHIFT = VaultSpec(1, "0xcd69123b3fbbfc666e1f6a501da27b564c00de54")


def test_exposure_inventory_and_notes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cover each reviewed exposure without masking warnings or other chains.

    Junior first-loss terms, yield-token maturity and strUSD income retention
    must remain distinct. Existing bad flags still outrank reviewed risk.

    :param monkeypatch: Temporary incident warning support.
    :return: ``None`` after verifying scoped disclosures and precedence.
    """
    assert len(TORI_EXPOSURES) == EXPECTED_EXPOSURES
    assert {key[0] for key in TORI_EXPOSURES} == {1, 143}
    for (chain, address), exposure in TORI_EXPOSURES.items():
        assert address == address.lower()
        assert get_notes(address, chain_id=chain, protocol_name=exposure.protocol, include_defaults=False) is None
        note = append_tori_disclosure(None, address.upper(), chain)
        assert note == TORI_EXPOSURE_NOTES[chain, address]
        assert "collateral" in note if exposure.protocol in {"Morpho", "Term Finance"} else "external custodians" in note
        assert "fee" in note.lower() or "charge" in note.lower()
        assert "\n" not in note
        assert append_tori_disclosure(None, address, 8453) is None
        assert append_tori_disclosure(note, address, chain) == note
    assert get_vault_risk("Tori Finance", NATIVE.vault_address) is VaultTechnicalRisk.high
    assert get_vault_risk("Upshift", UPSHIFT.vault_address) is VaultTechnicalRisk.severe
    assert get_vault_risk("Morpho", "0x3bd9adae6643ddcddd02746b8b60075e56df9478") is VaultTechnicalRisk.negligible
    assert get_vault_risk("Royco", "0x3b0cecd83bb9ee016587cbe61bea89e429da7a09") is None
    assert "Tori's retained income share as a direct fee" in TORI_EXPOSURE_NOTES[1, "0x3bd9adae6643ddcddd02746b8b60075e56df9478"]
    assert "undisclosed share of trading income" not in TORI_EXPOSURE_NOTES[1, "0xcab1d2a2973763bed06e782b65a43fb3cfe27f13"]
    assert "before the senior" in TORI_EXPOSURE_NOTES[1, "0x3b0cecd83bb9ee016587cbe61bea89e429da7a09"]
    assert "not a claim to the underlying principal" in TORI_EXPOSURE_NOTES[1, "0x10b2487173d9f7087c8bdce9e70fd135212a8d7d"]
    assert "5%" in TORI_EXPOSURE_NOTES[UPSHIFT.chain_id, UPSHIFT.vault_address]
    monkeypatch.setitem(VAULT_FLAGS_AND_NOTES, NATIVE.vault_address, (VaultFlag.illiquid, "Existing incident warning."))
    assert get_notes(NATIVE.vault_address, chain_id=1).startswith("Existing incident warning.")
    assert get_vault_risk("Tori Finance", NATIVE.vault_address) is VaultTechnicalRisk.blacklisted
