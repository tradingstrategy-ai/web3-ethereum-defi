"""Verify the minimum deposit on direct and wrapped Arcadia tranches."""

import os
from decimal import Decimal

import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.arcadia.vault import ArcadiaVault
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import BASE_MIDNIGHT_BLOCK, ROBINHOOD_MIDNIGHT_BLOCK
from eth_defi.vault.base import VaultSpec

JSON_RPC_BASE = os.environ.get("JSON_RPC_BASE")
JSON_RPC_ROBINHOOD = os.environ.get("JSON_RPC_ROBINHOOD")


@pytest.mark.skipif(not JSON_RPC_BASE, reason="JSON_RPC_BASE required")
@pytest.mark.xdist_group("fork:base:midnight")
@pytest.mark.parametrize(
    ("address", "expected"),
    (
        ("0x393893caeb06b5c16728bb1e354b6c36942b1382", Decimal("2e-18")),
        ("0xbc10718571fcb3c3f67800e7c0887e450d2ff398", Decimal("0.000002")),
    ),
)
def test_arcadia_minimum_deposit(anvil_fork_pool: AnvilForkPool, address: HexAddress, expected: Decimal) -> None:
    """Convert the synced one-share floor to each tranche's denomination."""
    assert JSON_RPC_BASE
    web3 = anvil_fork_pool.get_web3(JSON_RPC_BASE, BASE_MIDNIGHT_BLOCK)
    vault = ArcadiaVault(web3, VaultSpec(8453, address))

    assert vault.get_deposit_manager().get_min_deposit() == expected


@pytest.mark.skipif(not JSON_RPC_ROBINHOOD, reason="JSON_RPC_ROBINHOOD required")
def test_arcadia_robinhood_usdg_minimum_deposit() -> None:
    """Follow the verified USDG wrapper route from its deployment onward."""

    block = 128_034_262
    web3 = create_multi_provider_web3(JSON_RPC_ROBINHOOD)
    vault = ArcadiaVault(web3, VaultSpec(4663, "0x490d997d69ed770cc510ff4a080416bb563b979b"), default_block_identifier=block)

    assert vault.fetch_minimum_deposit(ROBINHOOD_MIDNIGHT_BLOCK) is None
    assert vault.fetch_minimum_deposit(block) == Decimal("0.000002")
