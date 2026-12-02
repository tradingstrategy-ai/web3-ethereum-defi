"""Test Morpho and Euler deposit permission and minimum metadata."""

import os
from decimal import Decimal
from unittest.mock import patch

import pytest
from eth_typing import HexAddress

from eth_defi.abi import ZERO_ADDRESS_STR, get_deployed_contract
from eth_defi.erc_4626.vault_protocol.euler.vault import EULER_OP_DEPOSIT, EulerEarnVault, EulerVault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.provider.anvil import revert, set_balance, snapshot, unlock_account
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import ARBITRUM_MIDNIGHT_BLOCK, BASE_MIDNIGHT_BLOCK, ETHEREUM_MIDNIGHT_BLOCK
from eth_defi.vault.base import VaultSpec

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")
JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")
JSON_RPC_BASE = os.environ.get("JSON_RPC_BASE")


def test_canonical_morpho_and_euler_earn_vaults_are_permissionless() -> None:
    """Test canonical adapters do not invent a KYC requirement.

    1. Construct adapters whose policy does not need an RPC read.
    2. Query their vault-wide deposit permission.
    3. Confirm each canonical protocol is permissionless.
    """
    # 1. Construct adapters whose policy does not need an RPC read.
    vaults = (
        object.__new__(MorphoV1Vault),
        object.__new__(EulerEarnVault),
    )

    # 2. Query their vault-wide deposit permission.
    permissions = [vault.is_whitelisted_deposit() for vault in vaults]

    # 3. Confirm each canonical protocol is permissionless.
    assert permissions == [False, False]


def test_euler_evk_hook_policy() -> None:
    """Test EVK distinguishes open, disabled, and custom-hook deposits.

    1. Supply representative canonical hook configurations.
    2. Query deposit permissions for open and globally disabled operations.
    3. Confirm an arbitrary custom hook remains explicitly unknown.
    """
    # 1. Supply representative canonical hook configurations.
    vault = object.__new__(EulerVault)
    custom_hook = "0x1111111111111111111111111111111111111111"

    # 2. Query deposit permissions for open and globally disabled operations.
    with patch.object(EulerVault, "fetch_hook_config", return_value=(ZERO_ADDRESS_STR, 0)):
        assert vault.is_whitelisted_deposit() is False
    with patch.object(EulerVault, "fetch_hook_config", return_value=(ZERO_ADDRESS_STR, EULER_OP_DEPOSIT)):
        assert vault.is_whitelisted_deposit() is False

    # 3. Confirm an arbitrary custom hook remains explicitly unknown.
    with (
        patch.object(EulerVault, "fetch_hook_config", return_value=(custom_hook, EULER_OP_DEPOSIT)),
        patch.object(EulerVault, "address", custom_hook),
        pytest.raises(NotImplementedError, match="custom deposit hooks"),
    ):
        vault.is_whitelisted_deposit()


def test_morpho_v2_gate_policy() -> None:
    """Test Morpho V2 distinguishes canonical open vaults from custom gates.

    1. Supply zero and non-zero gate configurations.
    2. Query the canonical ungated vault policy.
    3. Confirm a configured canonical gate is recognised as an admission policy.
    """
    # 1. Supply zero and non-zero gate configurations.
    vault = object.__new__(MorphoV2Vault)
    custom_gate = "0x1111111111111111111111111111111111111111"

    # 2. Query the canonical ungated vault policy.
    with patch.object(MorphoV2Vault, "fetch_deposit_gates", return_value=(ZERO_ADDRESS_STR, ZERO_ADDRESS_STR)):
        assert vault.is_whitelisted_deposit() is False

    # 3. Confirm a configured canonical gate is recognised as an admission policy.
    with (
        patch.object(MorphoV2Vault, "fetch_deposit_gates", return_value=(custom_gate, ZERO_ADDRESS_STR)),
        patch.object(MorphoV2Vault, "address", custom_gate),
    ):
        assert vault.is_whitelisted_deposit() is True


@pytest.mark.skipif(not JSON_RPC_ETHEREUM, reason="JSON_RPC_ETHEREUM required")
@pytest.mark.xdist_group("fork:ethereum:midnight")
def test_euler_evk_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Read the exact one-share minimum for the verified Ethereum EVK route."""
    assert JSON_RPC_ETHEREUM
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)
    vault = EulerVault(web3, VaultSpec(1, "0x1e548cfce5fcf17247e024ef06d32a01841ff404"))

    assert vault.get_deposit_manager().get_min_deposit() == Decimal("0.000000000000000002")
    assert vault.vault_contract.functions.previewDeposit(1).call() == 0
    assert vault.vault_contract.functions.previewDeposit(2).call() == 1

    functions = get_deployed_contract(web3, "euler/EVault.json", vault.address).functions
    governor = functions.governorAdmin().call()
    snapshot_id = snapshot(web3)
    try:
        unlock_account(web3, governor)
        set_balance(web3, governor, 10**18)
        # A deposit hook with the zero target disables the operation.
        tx_hash = functions.setHookConfig(ZERO_ADDRESS_STR, EULER_OP_DEPOSIT).transact({"from": governor})
        assert web3.eth.wait_for_transaction_receipt(tx_hash)["status"] == 1
        assert vault.get_deposit_manager().get_min_deposit() is None
    finally:
        web3.provider.make_request("anvil_stopImpersonatingAccount", [governor])
        assert revert(web3, snapshot_id)


@pytest.mark.skipif(not JSON_RPC_ARBITRUM, reason="JSON_RPC_ARBITRUM required")
@pytest.mark.xdist_group("fork:arbitrum:midnight")
def test_euler_evk_arbitrum_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Read the exact minimum through the verified Arbitrum factory."""
    assert JSON_RPC_ARBITRUM
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, ARBITRUM_MIDNIGHT_BLOCK)
    vault = EulerVault(web3, VaultSpec(42161, "0x05d28a86e057364f6ad1a88944297e58fc6160b3"))

    assert vault.get_deposit_manager().get_min_deposit() == Decimal("0.000002")
    assert vault.vault_contract.functions.previewDeposit(1).call() == 0
    assert vault.vault_contract.functions.previewDeposit(2).call() == 1


@pytest.mark.skipif(not JSON_RPC_ETHEREUM, reason="JSON_RPC_ETHEREUM required")
@pytest.mark.xdist_group("fork:ethereum:midnight")
def test_morpho_v1_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Distinguish a canonical MetaMorpho vault from an unrecognised deployment."""
    assert JSON_RPC_ETHEREUM
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)
    canonical = MorphoV1Vault(web3, VaultSpec(1, "0x4881ef0bf6d2365d3dd6499ccd7532bcdbce0658"))
    unrecognised = MorphoV1Vault(web3, VaultSpec(1, "0x91393f69a308844a1b4830de1a57fb489c9d88ce"))

    assert canonical.get_deposit_manager().get_min_deposit() == Decimal(0)
    assert unrecognised.get_deposit_manager().get_min_deposit() is None


@pytest.mark.skipif(not JSON_RPC_BASE, reason="JSON_RPC_BASE required")
@pytest.mark.xdist_group("fork:base:midnight")
def test_morpho_v2_base_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Expose the zero floor for a verified Base V2 vault with idle assets."""
    assert JSON_RPC_BASE
    web3 = anvil_fork_pool.get_web3(JSON_RPC_BASE, BASE_MIDNIGHT_BLOCK)
    vault = MorphoV2Vault(web3, VaultSpec(8453, HexAddress("0x0b7ee82ad75b2d3fc7f3a110a51ba68714171d25")))

    assert vault.get_deposit_manager().get_min_deposit() == Decimal(0)


@pytest.mark.skipif(not JSON_RPC_ETHEREUM, reason="JSON_RPC_ETHEREUM required")
@pytest.mark.xdist_group("fork:ethereum:midnight")
@pytest.mark.parametrize(
    ("address", "expected"),
    (
        ("0x91393f69a308844a1b4830de1a57fb489c9d88ce", Decimal(0)),
        ("0xe44b314e95a40a590975fc878dabd0c76c25a366", None),
    ),
)
def test_morpho_v2_minimum_deposit(anvil_fork_pool: AnvilForkPool, address: HexAddress, expected: Decimal | None) -> None:
    """Distinguish a direct deposit with no floor from an unresolved allocation route."""
    assert JSON_RPC_ETHEREUM
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)
    vault = MorphoV2Vault(web3, VaultSpec(1, address))

    assert vault.get_deposit_manager().get_min_deposit() == expected
