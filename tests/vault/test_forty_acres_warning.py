"""Keep 40acres warnings visible and refresh only the reviewed deployments."""

import pytest

from eth_defi.research.vault_metrics import apply_bad_flag_check
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import BAD_FLAGS, VaultFlag, get_notes, get_vault_special_flags, is_flagged_vault
from eth_defi.vault.risk import VaultTechnicalRisk

#: Independent expected scope for the persisted warning.
REVIEWED = (
    VaultSpec(8453, "0xb99b6df96d4d5448cc0a5b3e0ef7896df9507cf5"),
    VaultSpec(10, "0x08dcdbf7bade91ccd42cb2a4ea8e5d199d285957"),
    VaultSpec(43114, "0x124d00b1ce4453ffc5a5f65ce83af13a7709bac7"),
    VaultSpec(43114, "0xc0485c4bafb594ae1457820fb6e5b67e8a04bcfd"),
)
#: Liquid 40acres pool excluded from the warning inventory.
HYDREX = VaultSpec(8453, "0x16edb4dfc1d3368d051370699edfb280e9a1b474")


@pytest.mark.parametrize("spec", REVIEWED)
def test_forty_acres_warning_is_visible_and_sourced(spec: VaultSpec) -> None:
    """Expose a sourced warning without blacklisting a reviewed vault.

    The generic protocol path must resolve the dated note for each deployment
    and leave the flag outside catalogue exclusion rules.

    :param spec: Reviewed deployment identity.
    :return: ``None`` after checking visibility and material disclosures.
    """
    flags = get_vault_special_flags(spec.vault_address.upper(), "40acres")
    assert flags == {VaultFlag.forty_acres_withdrawal_risk}
    assert not flags & BAD_FLAGS
    assert not is_flagged_vault(spec.vault_address, "40acres")
    note = get_notes(spec.vault_address, chain_id=spec.chain_id, protocol_name="40acres", include_defaults=False)
    assert note is not None
    assert get_notes(spec.vault_address, chain_id=1, protocol_name="40acres", include_defaults=False) is None
    assert apply_bad_flag_check(VaultTechnicalRisk.low, note, flags) == (VaultTechnicalRisk.low, note, flags)
    assert "bad debt and losses" in note
    for source in ("https://docs.40acres.finance/lending", "https://docs.40acres.finance/risk-disclosure", "https://docs.40acres.finance/contracts"):
        assert f"]({source})" in note
    assert f"/address/{spec.vault_address})" in note
    if spec.chain_id in {10, 8453}:
        assert "https://40acresfinance.substack.com/p/40-acres-lender-update" in note
        assert "https://40acresfinance.substack.com/p/aero-migration-what-40acres-users" in note


def test_hydrex_does_not_inherit_withdrawal_warning() -> None:
    """Do not turn four researched warnings into a protocol-wide exclusion.

    Hydrex had substantial available USDC in the reviewed snapshot.

    :return: ``None`` after verifying unchanged manual classification.
    """
    assert get_vault_special_flags(HYDREX.vault_address, "40acres") == set()
    assert get_notes(HYDREX.vault_address, chain_id=HYDREX.chain_id, protocol_name="40acres", include_defaults=False) is None
    assert not is_flagged_vault(HYDREX.vault_address, "40acres")
