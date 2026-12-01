"""Verify the minimum deposit on reviewed Fluid lending tokens."""

import os
from decimal import Decimal

import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.fluid.vault import FluidVault
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import ETHEREUM_MIDNIGHT_BLOCK
from eth_defi.vault.base import VaultSpec

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")


@pytest.mark.skipif(not JSON_RPC_ETHEREUM, reason="JSON_RPC_ETHEREUM required")
@pytest.mark.xdist_group("fork:ethereum:midnight")
@pytest.mark.parametrize("address", ("0x9fb7b4477576fe5b32be4c1843afb1e55f251b33", "0x7f47b1ced85f5d773cd68ca606ed6f0fee381046"))
def test_fluid_minimum_deposit(anvil_fork_pool: AnvilForkPool, address: HexAddress) -> None:
    """Read both lending-token families through the manager's public method."""
    assert JSON_RPC_ETHEREUM
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)
    vault = FluidVault(web3, VaultSpec(1, address))

    assert vault.get_deposit_manager().get_min_deposit() == Decimal("0.000002")
