"""Check the lending vault's maintained copy and isolated metadata refresh."""

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.handwritten_metadata import ROCKAWAYX_LIMINAL_VAULT_METADATA, get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag

#: Exact reviewed deployment and same-address wrong-chain control.
TARGET = VaultSpec(999, "0x83107e84f9c5eaaf31f6d2e2b06e0aa14121370e")


def test_liminal_adapter_copy_and_lending_tags() -> None:
    """Resolve reviewed copy through the adapter without network reads.

    The collateral's trading remit must not become this lender's strategy.
    Chain and address scoping must survive address case changes.

    :return: None after checking descriptions, classification and isolation.
    """
    vault = MorphoV2Vault(None, TARGET, features={ERC4626Feature.morpho_v2_like})
    metadata = ROCKAWAYX_LIMINAL_VAULT_METADATA[TARGET.chain_id, TARGET.vault_address]
    assert vault.description == metadata.description
    assert vault.short_description == metadata.short_description
    assert vault.get_strategy_tags() == {StrategyTag.lending}
    assert get_handwritten_vault_metadata(999, TARGET.vault_address.upper()) == metadata
    assert get_handwritten_vault_metadata(1, TARGET.vault_address) is None
    assert get_handwritten_vault_metadata(999, "0x0000000000000000000000000000000000000001") is None
