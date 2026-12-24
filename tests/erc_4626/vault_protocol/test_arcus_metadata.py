"""Offline Arcus pToken metadata tests."""

from eth_defi.erc_4626.vault_protocol.arcus.constants import ARCUS_HOOD_3X_LONG_VAULT
from eth_defi.vault.fee import VaultFeeMode, get_vault_fee_mode


def test_arcus_uses_externalised_vault_fees() -> None:
    """Select the externalised fee mode for a reviewed Arcus deployment."""
    assert get_vault_fee_mode("Arcus", ARCUS_HOOD_3X_LONG_VAULT) is VaultFeeMode.externalised
