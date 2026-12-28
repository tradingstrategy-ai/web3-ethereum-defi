"""Source-backed Birch Hill hook classification and scoped metadata repair."""

from unittest.mock import MagicMock

import pytest
from web3.exceptions import ContractLogicError

from eth_defi.abi import ZERO_ADDRESS_STR
from eth_defi.erc_4626.scan import fetch_deposit_permission
from eth_defi.erc_4626.vault_protocol.yearn.vault import BIRCH_HILL_DEPOSIT_HOOK, BIRCH_HILL_RWA_USDC, YearnV3Vault
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositPermission


@pytest.mark.parametrize(
    "hook,expected",
    [(BIRCH_HILL_DEPOSIT_HOOK, "whitelisted"), (ZERO_ADDRESS_STR, "permissionless"), ("0x1111111111111111111111111111111111111111", "unknown")],
)
def test_flagship_hook_policy(hook: str, expected: str) -> None:
    """Follow hook replacement without treating arbitrary hooks as public.

    The reviewed hook requires explicit receiver membership. Removing it
    opens deposits; replacing it with unreviewed code requires research.

    :param hook: Simulated hook address at the pinned block.
    :param expected: Scanner enum value for that configuration.
    """
    vault = YearnV3Vault(MagicMock(), BIRCH_HILL_RWA_USDC, default_block_identifier=123)
    vault.__dict__["vault_contract"] = MagicMock()
    call = vault.vault_contract.functions.deposit_hook.return_value.call
    call.return_value = hook
    assert fetch_deposit_permission(vault).value == expected
    call.assert_called_once_with(block_identifier=123)
    vault.vault_contract.functions.deposit_limit_module.assert_not_called()
    assert vault.get_whitelist_notes() is None


@pytest.mark.parametrize("error", [ContractLogicError("execution reverted"), ExtraValueError("RPC timeout")])
def test_flagship_unreadable_hook_is_unknown(error: Exception) -> None:
    """Never turn an unreadable hook into the legacy permissionless default.

    Both EVM failures and transport errors retain the scanner's unknown enum.

    :param error: Concrete simulated failure from the hook read.
    """
    vault = YearnV3Vault(MagicMock(), BIRCH_HILL_RWA_USDC, default_block_identifier=123)
    vault.__dict__["vault_contract"] = MagicMock()
    vault.vault_contract.functions.deposit_hook.return_value.call.side_effect = error
    assert fetch_deposit_permission(vault) is VaultDepositPermission.unknown


def test_flagship_policy_is_chain_scoped() -> None:
    """Do not apply Base's verified hook semantics to another deployment.

    A same-address contract on Ethereum must retain canonical Yearn handling.
    """
    vault = YearnV3Vault(MagicMock(), VaultSpec(1, BIRCH_HILL_RWA_USDC.vault_address), default_block_identifier=123)
    vault.__dict__["vault_contract"] = MagicMock()
    vault.vault_contract.functions.deposit_limit_module.return_value.call.return_value = ZERO_ADDRESS_STR
    assert fetch_deposit_permission(vault) is VaultDepositPermission.permissionless
    vault.vault_contract.functions.deposit_hook.assert_not_called()
