"""Characterise the published Shift extUSD vault on a fixed Base fork."""

import os
from contextlib import contextmanager
from decimal import Decimal

import pytest
from web3 import Web3

from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.vault_protocol.shift.vault import ShiftVault
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.testing.fork_blocks import BASE_MIDNIGHT_BLOCK
from eth_defi.vault.deposit_redeem import AsyncVaultRequestStatus

JSON_RPC_BASE = os.environ.get("JSON_RPC_BASE")

SHIFT_EXTUSD_BASE = "0x4cE3ec1b7B4FFb33A0B70c64a0560A3F341AA2E1"
SHIFT_LTPARA_BASE = "0xaf69Bf9ea9E0166498c0502aF5B5945980Ed1E0E"

pytestmark = [
    pytest.mark.skipif(JSON_RPC_BASE is None, reason="JSON_RPC_BASE needed to run these tests"),
    pytest.mark.xdist_group("fork:base:midnight"),
]


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Return a read-only shared Base fork at the canonical midnight block."""

    return anvil_fork_pool.get_web3(JSON_RPC_BASE, BASE_MIDNIGHT_BLOCK)


def test_shift_extusd_vault_reads_public_tvl_feed(web3: Web3) -> None:
    """Decode Shift's non-ERC-4626 share price using USDC decimal precision."""

    vault = create_vault_instance_autodetect(web3, SHIFT_EXTUSD_BASE)

    assert isinstance(vault, ShiftVault)
    assert vault.fetch_minimum_deposit(BASE_MIDNIGHT_BLOCK) == Decimal(150)
    assert vault.fetch_share_price() == Decimal("1.026897")
    assert vault.fetch_total_supply() == Decimal("268424.523928582999214656")
    assert vault.fetch_total_assets() == Decimal("275644.410752")
    assert vault.get_management_fee("latest") == pytest.approx(0.0)
    assert vault.get_performance_fee("latest") == pytest.approx(0.0)
    assert vault.fetch_info() == {
        "base_token": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        "timelock_seconds": 604800,
        "whitelist_enabled": False,
    }


def test_shift_ltpara_fee_and_stale_price_semantics(web3: Web3) -> None:
    """Retain the last published price after the quote expires."""

    vault = create_vault_instance_autodetect(web3, SHIFT_LTPARA_BASE)

    assert isinstance(vault, ShiftVault)
    assert vault.fetch_share_price() == Decimal("1.061222")
    assert vault.fetch_total_assets() == Decimal("47393.663005")
    assert vault.get_performance_fee("latest") == pytest.approx(0.05)


def test_shift_ltpara_request_layout(web3: Web3, anvil_fork_pool: AnvilForkPool) -> None:
    """Parse a mined ltPARA request using the legacy deposit mapping."""
    fork = anvil_fork_pool.get_launch(JSON_RPC_BASE, BASE_MIDNIGHT_BLOCK)
    with contextmanager(evm_snapshot_revert)(fork):
        vault = create_vault_instance_autodetect(web3, SHIFT_LTPARA_BASE)
        manager = vault.get_deposit_manager()
        owner = web3.eth.accounts[0]
        request = manager.create_deposit_request(owner, raw_amount=150_000_000, check_max_deposit=False, check_enough_token=False)
        tx_hash = request.funcs[0].transact({"from": owner})
        ticket = request.parse_deposit_transaction([tx_hash])
        assert manager.get_deposit_request_status(ticket) is AsyncVaultRequestStatus.pending
