"""Scan Euler vault metadata"""

import os
from decimal import Decimal
from pathlib import Path

import flaky
import pytest
from web3 import Web3

from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.vault_protocol.umami.vault import UMAMI_BTC_USDC_VAULT, UmamiVault
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import ARBITRUM_MIDNIGHT_BLOCK

JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")

pytestmark = [
    pytest.mark.skipif(JSON_RPC_ARBITRUM is None, reason="JSON_RPC_ARBITRUM needed to run these tests"),
]


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Share the read-only Umami fork and its warmed RPC cache."""
    return anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, 392_313_989, web3_http_timeout=(3.0, 90.0))


@flaky.flaky
@pytest.mark.xdist_group("fork:arbitrum:392313989")
def test_umami(
    web3: Web3,
    tmp_path: Path,
):
    """Read Euler vault metadata offchain"""

    # 0xca11bde05977b3631167028862be2a173976ca11
    # 0x76054B318785b588A3164B2A6eA5476F7cBA51e0
    # 0xca11bde05977b3631167028862be2a173976ca11
    gmusdc = create_vault_instance_autodetect(
        web3,
        vault_address="0x5f851f67d24419982ecd7b7765defd64fbb50a97",
    )

    assert isinstance(gmusdc, UmamiVault)
    aggregate_vault_contract = gmusdc.fetch_aggregate_vault()
    # https://arbiscan.io/address/0x1E914730B4Cd343aE14530F0BBF6b350d83B833d
    assert aggregate_vault_contract.address == "0x1E914730B4Cd343aE14530F0BBF6b350d83B833d"

    assert gmusdc.get_management_fee("latest") == 0.02
    assert gmusdc.get_performance_fee("latest") == 0.20
    assert gmusdc.has_custom_fees() is True
    assert gmusdc.get_protocol_name() == "Umami"


@pytest.mark.xdist_group("fork:arbitrum:midnight")
def test_umami_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """The active BTC route confirms its no-fee share floor in the deposit preview."""
    block = ARBITRUM_MIDNIGHT_BLOCK
    web3 = anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, block)
    btc = create_vault_instance_autodetect(web3, UMAMI_BTC_USDC_VAULT)
    eth = create_vault_instance_autodetect(web3, "0x959f3807f0aa7921e18c78b00b2819ba91e52fef")

    assert btc.get_deposit_manager().get_min_deposit() == Decimal("2e-6")
    assert btc.vault_contract.functions.previewDeposit(1).call(block_identifier=block) == 0
    assert btc.vault_contract.functions.previewDeposit(2).call(block_identifier=block) == 1
    assert eth.fetch_minimum_deposit(block) is None
