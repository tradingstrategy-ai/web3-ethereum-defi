"""Verify the reviewed illiquidity refresh using isolated persisted metadata."""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import BAD_FLAGS, VaultFlag, get_notes, get_vault_special_flags, is_flagged_vault

#: Reviewed deployments, expected identities and public warning text.
TARGETS = ((VaultSpec(143, "0x6b343f7b797f1488aa48c49d540690f2b2c89751"), "Gearbox", "EDGE UltraYield USDC is illiquid."),)


def test_edge_ultrayield_illiquid_note_and_flag() -> None:
    """Exclude the Monad vault while preserving the Base review status.

    The public URL identifies the Gearbox deployment rather than the similarly
    named Morpho vault. Check both manual lookups to prevent a mistaken target.

    :return: ``None`` after validating flags and the exact public note.
    """
    spec, protocol, note = TARGETS[0]
    assert get_vault_special_flags(spec.vault_address, protocol) == {VaultFlag.illiquid}
    assert get_notes(spec.vault_address, chain_id=spec.chain_id, protocol_name=protocol) == note
    assert is_flagged_vault(spec.vault_address, protocol)
    base_address = "0x5435bc53f2c61298167cdb11cdf0db2bfa259ca0"
    assert get_vault_special_flags(base_address, "Morpho") == {VaultFlag.review_needed}
    assert not get_vault_special_flags(base_address, "Morpho") & BAD_FLAGS
