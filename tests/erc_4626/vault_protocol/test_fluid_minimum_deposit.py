"""Verify the minimum deposit on reviewed Fluid lending tokens."""

import os
from decimal import Decimal

import pytest
from eth_typing import HexAddress

from eth_defi.abi import get_deployed_contract
from eth_defi.erc_4626.vault_protocol.fluid.vault import FluidVault
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import ETHEREUM_MIDNIGHT_BLOCK
from eth_defi.vault.base import VaultSpec

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")


@pytest.mark.skipif(not JSON_RPC_ETHEREUM, reason="JSON_RPC_ETHEREUM required")
@pytest.mark.xdist_group("fork:ethereum:midnight")
@pytest.mark.parametrize(
    "address",
    (
        HexAddress("0x9fb7b4477576fe5b32be4c1843afb1e55f251b33"),
        HexAddress("0x7f47b1ced85f5d773cd68ca606ed6f0fee381046"),
        HexAddress("0x273da948aca9261043fbdb2a857bc255ecc29012"),
    ),
    ids=["fusdc", "legacy-iusdc", "lite"],
)
def test_fluid_minimum_deposit(anvil_fork_pool: AnvilForkPool, address: HexAddress) -> None:
    """Read both lending-token families and the Lite route through the manager."""
    assert JSON_RPC_ETHEREUM
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)
    vault = FluidVault(web3, VaultSpec(1, address))

    assert vault.get_deposit_manager().get_min_deposit() == Decimal("0.000002")


@pytest.mark.skipif(not JSON_RPC_ETHEREUM, reason="JSON_RPC_ETHEREUM required")
@pytest.mark.xdist_group("fork:ethereum:midnight")
def test_fluid_liquidity_rounding_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Include the exchange-price conversion when the fToken getter underquotes."""
    assert JSON_RPC_ETHEREUM
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)
    vault = FluidVault(web3, VaultSpec(1, HexAddress("0x15e8c742614b5d8db4083a41df1a14f5d2bfb400")))
    token = get_deployed_contract(web3, "fluid/iToken.json", vault.address)

    assert token.functions.minDeposit().call() == 67_108_864
    assert vault.get_deposit_manager().get_min_deposit() == Decimal("0.000000000068863016")
