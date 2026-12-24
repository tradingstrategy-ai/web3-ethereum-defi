"""Read Shift ltLLP deposit and withdrawal settings on the Arbitrum fork."""

import datetime
import os
from contextlib import contextmanager
from decimal import Decimal

import pytest
from web3 import Web3

from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.vault_protocol.shift.vault import ShiftVault
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.testing.fork_blocks import ARBITRUM_MIDNIGHT_BLOCK
from eth_defi.token import USDC_NATIVE_TOKEN
from eth_defi.vault.deposit_redeem import AsyncVaultRequestStatus
from eth_defi.vault.flag import VaultFlag

JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")
SHIFT_LTLLP = "0x956bdd9c18b786b082fd50c52722d254f0cb6964"

pytestmark = [
    pytest.mark.skipif(JSON_RPC_ARBITRUM is None, reason="JSON_RPC_ARBITRUM needed to run these tests"),
    pytest.mark.xdist_group("fork:arbitrum:midnight"),
]


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Reuse the canonical fixed-block Arbitrum fork for read-only checks.

    :param anvil_fork_pool:
        Shared session-scoped fork pool.
    :return:
        Read-only Arbitrum fork connection.
    """

    return anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, ARBITRUM_MIDNIGHT_BLOCK)


def test_shift_ltllp_flow_configuration(web3: Web3) -> None:
    """Read ltLLP's native USDC deposit floor and historical withdrawal lock."""

    vault = create_vault_instance_autodetect(web3, SHIFT_LTLLP)
    assert isinstance(vault, ShiftVault)
    assert vault.fetch_denomination_token_address() == USDC_NATIVE_TOKEN[42161]
    assert vault.fetch_minimum_deposit(ARBITRUM_MIDNIGHT_BLOCK) == Decimal(100)
    assert VaultFlag.tokenised_fund not in vault.get_flags()
    # The canonical historical fork predates the current four-day timelock.
    assert vault.get_estimated_lock_up() == datetime.timedelta(days=7)
    assert vault.get_deposit_manager_capability().as_initial_public_schema() == {"can_deposit": False, "can_redeem": False}


def test_shift_ltllp_request_layout(web3: Web3, anvil_fork_pool: AnvilForkPool) -> None:
    """Parse a mined ltLLP request using the Arbitrum deposit mapping."""
    fork = anvil_fork_pool.get_launch(JSON_RPC_ARBITRUM, ARBITRUM_MIDNIGHT_BLOCK)
    with contextmanager(evm_snapshot_revert)(fork):
        vault = create_vault_instance_autodetect(web3, SHIFT_LTLLP)
        manager = vault.get_deposit_manager()
        owner = web3.eth.accounts[0]
        request = manager.create_deposit_request(owner, raw_amount=100_000_000, check_max_deposit=False, check_enough_token=False)
        tx_hash = request.funcs[0].transact({"from": owner})
        ticket = request.parse_deposit_transaction([tx_hash])
        assert manager.get_deposit_request_status(ticket) is AsyncVaultRequestStatus.pending
