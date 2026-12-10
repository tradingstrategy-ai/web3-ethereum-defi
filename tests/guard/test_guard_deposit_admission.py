"""Check deposit admission against a real GuardV0 on the shared Arbitrum fork.

Reproduces the production failure shape behind trade-executor issue #1758: a
vault that the guard owner never registered is refused at its USDC approval
with ``Approve address not allowed``. The guard is asked through its read-only
``validateCall()``; no approval or deposit is broadcast.

The vault is the canonical-fork ERC-4626 vault already used by
``test_guard_standard_erc4626_rejection.py``. Its deposit manager builds a
plain ``deposit()`` request at this block, which gives the guard two calls to
validate: the inserted approval and the deposit.
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass, replace
from decimal import Decimal

import pytest
from eth_account import Account
from eth_typing import HexAddress
from hexbytes import HexBytes
from web3 import Web3
from web3.contract import Contract
from web3.contract.contract import ContractFunction

from eth_defi.abi import get_deployed_contract
from eth_defi.deploy import deploy_contract, deploy_vault_guard_libraries
from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.hotwallet import HotWallet
from eth_defi.provider.anvil import AnvilLaunch, set_balance
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.testing.fork_blocks import ARBITRUM_MIDNIGHT_BLOCK
from eth_defi.trace import assert_transaction_success_with_explanation
from eth_defi.vault.deposit_admission import (
    GuardAdmissionOutcome,
    GuardEvidenceScope,
    assemble_deposit_calls,
    fetch_deposit_admission,
    fetch_guard_deposit_admission,
)

JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")

#: Standard ERC-4626 vault at ``ARBITRUM_MIDNIGHT_BLOCK``, shared with the guard rejection test.
POLICY_TEST_ERC4626_VAULT: HexAddress = "0x030cdecbdca6a34e8de3f49d1798d5f70e3a3414"

#: ``approve(address,uint256)`` and ERC-4626 ``deposit(uint256,address)`` selectors.
APPROVE_SELECTOR = HexBytes("0x095ea7b3")
DEPOSIT_SELECTOR = HexBytes("0x6e553f65")

pytestmark = [
    pytest.mark.skipif(JSON_RPC_ARBITRUM is None, reason="JSON_RPC_ARBITRUM needed to run these tests"),
    pytest.mark.xdist_group("fork:arbitrum:midnight"),
]


@pytest.fixture(scope="module")
def anvil_fork(anvil_fork_pool: AnvilForkPool) -> AnvilLaunch:
    """Return the cacheable canonical Arbitrum fork."""
    return anvil_fork_pool.get_launch(JSON_RPC_ARBITRUM, ARBITRUM_MIDNIGHT_BLOCK)


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Connect to the pooled canonical Arbitrum fork."""
    return anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, ARBITRUM_MIDNIGHT_BLOCK)


@pytest.fixture(autouse=True)
def _evm_snapshot(anvil_fork: AnvilLaunch) -> Iterator[None]:
    """Revert each test's guard deployment and permissions."""
    yield from evm_snapshot_revert(anvil_fork)


@dataclass(frozen=True, slots=True)
class GuardedAccount:
    """A guarded custody account with no protocol permissions yet."""

    #: Guard owner who grants permissions.
    owner: HotWallet
    #: The only sender the guard accepts.
    asset_manager: HexAddress
    #: Custody account that would own vault shares.
    custody: Contract
    #: The custody account's guard.
    guard: Contract


@pytest.fixture
def guarded(web3: Web3) -> GuardedAccount:
    """Deploy SimpleVaultV0 and its GuardV0 with a funded owner."""
    owner = HotWallet(Account.create())
    set_balance(web3, owner.address, Web3.to_wei(10, "ether"))
    owner.sync_nonce(web3)
    asset_manager = HexAddress(Account.create().address)
    custody = deploy_contract(web3, "guard/SimpleVaultV0.json", owner, asset_manager, libraries=deploy_vault_guard_libraries(web3, owner))
    _broadcast(web3, owner, custody.functions.initialiseOwnership(owner.address))
    guard = get_deployed_contract(web3, "guard/GuardV0.json", custody.functions.guard().call())
    return GuardedAccount(owner=owner, asset_manager=asset_manager, custody=custody, guard=guard)


@pytest.fixture
def vault(web3: Web3) -> ERC4626Vault:
    """Open the policy-test vault through autodetection, as a strategy would."""
    vault = create_vault_instance_autodetect(web3, POLICY_TEST_ERC4626_VAULT)
    assert isinstance(vault, ERC4626Vault)
    return vault


def _broadcast(web3: Web3, wallet: HotWallet, func: ContractFunction) -> None:
    """Send one guard-owner transaction and require success."""
    signed = wallet.sign_bound_call_with_new_nonce(func, {"gas": 3_000_000}, web3=web3, fill_gas_price=True)
    assert_transaction_success_with_explanation(web3, web3.eth.send_raw_transaction(signed.rawTransaction))


def test_unregistered_vault_is_denied_at_its_approval(web3: Web3, guarded: GuardedAccount, vault: ERC4626Vault) -> None:
    """The incident case: USDC is a permitted asset, the vault is not registered."""
    _broadcast(web3, guarded.owner, guarded.guard.functions.whitelistToken(vault.denomination_token.address, "Allow the custody account's USDC"))

    admission = fetch_deposit_admission(vault, guarded.custody.address, Decimal(10), guarded.guard, guarded.asset_manager)

    assert admission.venue.acceptance.accepted
    assert admission.guard.outcome is GuardAdmissionOutcome.denied
    assert admission.guard.scope is GuardEvidenceScope.complete
    assert admission.guard.reason == "Approve address not allowed"
    assert admission.guard.denied_call.target == vault.denomination_token.address
    assert admission.guard.denied_call.selector == APPROVE_SELECTOR
    assert admission.guard.validated_calls == ()


def test_registered_vault_is_allowed(web3: Web3, guarded: GuardedAccount, vault: ERC4626Vault) -> None:
    """After ``whitelistERC4626`` the approval and the deposit both pass."""
    _broadcast(web3, guarded.owner, guarded.guard.functions.whitelistERC4626(vault.address, "Allow the policy-test vault"))

    admission = fetch_deposit_admission(vault, guarded.custody.address, Decimal(10), guarded.guard, guarded.asset_manager)

    assert admission.guard.outcome is GuardAdmissionOutcome.allowed
    assert admission.guard.scope is GuardEvidenceScope.complete
    assert [(call.target, call.selector) for call in admission.guard.validated_calls] == [
        (vault.denomination_token.address, APPROVE_SELECTOR),
        (Web3.to_checksum_address(vault.address), DEPOSIT_SELECTOR),
    ]


def test_permitted_spender_with_unregistered_deposit_target_is_denied(web3: Web3, guarded: GuardedAccount, vault: ERC4626Vault) -> None:
    """A passing approval must not stand in for the deposit call."""
    _broadcast(web3, guarded.owner, guarded.guard.functions.whitelistToken(vault.denomination_token.address, "Allow USDC"))
    _broadcast(web3, guarded.owner, guarded.guard.functions.allowApprovalDestination(vault.address, "Allow the vault as spender only"))

    admission = fetch_deposit_admission(vault, guarded.custody.address, Decimal(10), guarded.guard, guarded.asset_manager)

    assert admission.guard.outcome is GuardAdmissionOutcome.denied
    assert admission.guard.reason == "Target not allowed"
    assert len(admission.guard.validated_calls) == 1
    assert admission.guard.denied_call.selector == DEPOSIT_SELECTOR


def test_unlisted_sender_is_denied(web3: Web3, guarded: GuardedAccount, vault: ERC4626Vault) -> None:
    """The guard validates the caller before any target."""
    _broadcast(web3, guarded.owner, guarded.guard.functions.whitelistERC4626(vault.address, "Allow the policy-test vault"))

    admission = fetch_deposit_admission(vault, guarded.custody.address, Decimal(10), guarded.guard, HexAddress(Account.create().address))

    assert admission.guard.outcome is GuardAdmissionOutcome.denied
    assert admission.guard.reason == "Sender not allowed"


def test_without_a_request_only_the_approval_is_validated(web3: Web3, guarded: GuardedAccount, vault: ERC4626Vault) -> None:
    """A venue refusal leaves partial evidence that still catches an unregistered spender."""
    _broadcast(web3, guarded.owner, guarded.guard.functions.whitelistERC4626(vault.address, "Allow the policy-test vault"))

    allowed = fetch_guard_deposit_admission(vault, guarded.guard, sender=guarded.asset_manager, owner=guarded.custody.address, amount=Decimal(10), request=None)

    assert allowed.outcome is GuardAdmissionOutcome.allowed
    assert allowed.scope is GuardEvidenceScope.partial
    assert [call.selector for call in allowed.validated_calls] == [APPROVE_SELECTOR]


def test_guard_without_code_is_unknown(web3: Web3, guarded: GuardedAccount, vault: ERC4626Vault) -> None:
    """An empty account returns nothing for any call, so it cannot count as a pass."""
    no_code = get_deployed_contract(web3, "guard/GuardV0.json", Account.create().address)

    admission = fetch_deposit_admission(vault, guarded.custody.address, Decimal(10), no_code, guarded.asset_manager)

    assert admission.guard.outcome is GuardAdmissionOutcome.unknown
    assert "has no code" in admission.guard.reason


def test_manager_supplied_approval_is_not_duplicated(guarded: GuardedAccount, vault: ERC4626Vault) -> None:
    """Keep the manager's own approval and its ordinals; insert nothing."""
    manager = vault.get_deposit_manager()
    request = manager.create_deposit_request(owner=guarded.custody.address, amount=Decimal(10), check_enough_token=False)
    inserted = assemble_deposit_calls(vault, manager, request, Decimal(10))
    assert [(call.is_input_approval, call.request_ordinal) for call in inserted] == [(True, None), (False, 0)]

    own_approval = vault.denomination_token.approve(manager.get_deposit_approval_target(), Decimal(10))
    with_approval = replace(request, funcs=[own_approval, *request.funcs])
    calls = assemble_deposit_calls(vault, manager, with_approval, Decimal(10))
    assert [(call.is_input_approval, call.request_ordinal) for call in calls] == [(False, 0), (False, 1)]
