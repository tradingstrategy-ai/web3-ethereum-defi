"""Verify amounts for reviewed vaults using the generic ERC-4626 adapter."""

import os
from decimal import Decimal

import pytest

from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.vault import ARBITRUM_MAAT_PUBLIC_VAULT, ARBITRUM_STATIC_ATOKEN_VAULT, ERC4626Vault, ETHEREUM_PEAPODS_FRAXLEND_PAIR, RESERVE_VLRSR_VAULT_ADDRESS, SATOSHI_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.maat.vault import MaatVault
from eth_defi.erc_4626.vault_protocol.superform.vault import SuperformVault
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import ARBITRUM_MIDNIGHT_BLOCK, BASE_MIDNIGHT_BLOCK, ETHEREUM_MIDNIGHT_BLOCK

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")
JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")
JSON_RPC_BASE = os.environ.get("JSON_RPC_BASE")


@pytest.mark.skipif(JSON_RPC_ETHEREUM is None, reason="JSON_RPC_ETHEREUM needed for the Ethereum fork")
@pytest.mark.xdist_group("fork:ethereum:midnight")
def test_satoshi_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Expose the reviewed absence of a minimum through the generic manager."""
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)
    vault = create_vault_instance_autodetect(web3, SATOSHI_VAULT_ADDRESS)

    assert type(vault) is ERC4626Vault
    assert vault.get_deposit_manager_capability().can_deposit
    assert vault.get_deposit_manager().get_min_deposit() == Decimal(0)
    assert vault.vault_contract.functions.previewDeposit(1).call(block_identifier=ETHEREUM_MIDNIGHT_BLOCK) == 10**8


@pytest.mark.skipif(JSON_RPC_ETHEREUM is None, reason="JSON_RPC_ETHEREUM needed for the Ethereum fork")
@pytest.mark.xdist_group("fork:ethereum:midnight")
def test_reserve_vlrsr_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Use the reviewed Reserve implementation through the generic manager."""
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)
    vault = create_vault_instance_autodetect(web3, RESERVE_VLRSR_VAULT_ADDRESS)

    assert type(vault) is ERC4626Vault
    assert vault.get_deposit_manager_capability().can_deposit
    assert vault.get_deposit_manager().get_min_deposit() == Decimal(0)


@pytest.mark.skipif(JSON_RPC_ETHEREUM is None, reason="JSON_RPC_ETHEREUM needed for the Ethereum fork")
@pytest.mark.xdist_group("fork:ethereum:midnight")
def test_peapods_fraxlend_pair_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """The Ethereum Peapods pair has no floor with its external vault unset."""
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)
    vault = create_vault_instance_autodetect(web3, ETHEREUM_PEAPODS_FRAXLEND_PAIR.vault_address)
    lending_asset_vault = create_vault_instance_autodetect(web3, "0x3717e340140d30f3a077dd21fac39a86ace873aa")

    assert type(vault) is ERC4626Vault
    assert vault.get_deposit_manager().get_min_deposit() == Decimal(0)
    assert lending_asset_vault.fetch_minimum_deposit(ETHEREUM_MIDNIGHT_BLOCK) is None


@pytest.mark.skipif(JSON_RPC_ARBITRUM is None, reason="JSON_RPC_ARBITRUM needed for the Arbitrum fork")
@pytest.mark.xdist_group("fork:arbitrum:midnight")
def test_static_atoken_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Use the reviewed Aave reserve route through Superform's shared manager."""
    block = ARBITRUM_MIDNIGHT_BLOCK
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, block)
    vault = create_vault_instance_autodetect(web3, ARBITRUM_STATIC_ATOKEN_VAULT.vault_address)

    assert isinstance(vault, SuperformVault)
    assert vault.get_deposit_manager().get_min_deposit() == Decimal("2e-6")
    assert vault.vault_contract.functions.previewDeposit(1).call(block_identifier=block) == 0
    assert vault.vault_contract.functions.previewDeposit(2).call(block_identifier=block) == 1


@pytest.mark.skipif(JSON_RPC_BASE is None, reason="JSON_RPC_BASE needed for the Base fork")
@pytest.mark.xdist_group("fork:base:midnight")
@pytest.mark.parametrize("address", ["0x84d7549557f0fb69efbd1229d8e2f350b483c09b", "0x3a3c8fef7e0f5df9ce2dca6261dabe195d5b42a3", "0x7a63e8fc1d0a5e9be52f05817e8c49d9e2d6efae"])
def test_superform_meta_vault_minimum_deposit(anvil_fork_pool: AnvilForkPool, address: str) -> None:
    """The reviewed Base MetaVault accepts positive requests with no additional floor."""
    web3 = anvil_fork_pool.get_web3(JSON_RPC_BASE, BASE_MIDNIGHT_BLOCK)
    vault = create_vault_instance_autodetect(web3, address)

    assert isinstance(vault, SuperformVault)
    assert vault.fetch_minimum_deposit(BASE_MIDNIGHT_BLOCK) == Decimal(0)
    assert vault.fetch_minimum_deposit(1) is None


@pytest.mark.skipif(JSON_RPC_ARBITRUM is None, reason="JSON_RPC_ARBITRUM needed for the Arbitrum fork")
@pytest.mark.xdist_group("fork:arbitrum:midnight")
def test_maat_public_vault_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Read the public threshold through the generic manager at a fixed block."""
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, ARBITRUM_MIDNIGHT_BLOCK)
    public = create_vault_instance_autodetect(web3, ARBITRUM_MAAT_PUBLIC_VAULT.vault_address)
    strategy = create_vault_instance_autodetect(web3, "0x466aa7fe90e1b2797f53ab303e677379c6542e7f")

    assert type(public) is ERC4626Vault
    assert public.deposit_manager.get_min_deposit() == Decimal(1)
    assert isinstance(strategy, MaatVault)
    assert strategy.fetch_minimum_deposit(ARBITRUM_MIDNIGHT_BLOCK) is None
