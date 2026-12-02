"""Test Yuzu Money vault metadata."""

import os
from decimal import Decimal

import flaky
import pytest
from web3 import Web3

from eth_defi.abi import ZERO_ADDRESS_STR
from eth_defi.erc_4626.classification import create_vault_instance, create_vault_instance_autodetect
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.yuzu_money.vault import YUZU_PROTECTION_POOL_SPEC, YuzuMoneyVault
from eth_defi.provider.anvil import make_anvil_custom_rpc_request, revert, snapshot
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import PLASMA_MIDNIGHT_BLOCK

JSON_RPC_PLASMA = os.environ.get("JSON_RPC_PLASMA")

pytestmark = pytest.mark.skipif(JSON_RPC_PLASMA is None, reason="JSON_RPC_PLASMA needed to run these tests")

#: Verified V3 is active after the canonical Plasma fork block.
YUZU_V3_FORK_BLOCK = 39_223_416
#: First member of YuzuV3MinAmountsStorage in the verified V3 facet.
YUZU_V3_MIN_DEPOSIT_SLOT = "0x3bac632b84cdc99ee809c17a81d1c3af6c49d197442158c702def7699ae31b00"


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Web3 backed by a shared Plasma fork from the session-scoped pool.

    Reuses one Anvil process across every module carrying the matching
    ``xdist_group`` marker. Read-only test, so no snapshot/revert reset is
    needed between tests.
    """
    return anvil_fork_pool.get_web3(JSON_RPC_PLASMA, PLASMA_MIDNIGHT_BLOCK)


# Anvil is broken
@flaky.flaky
@pytest.mark.xdist_group("fork:plasma:midnight")
def test_yuzu_money(web3: Web3) -> None:
    """Read Yuzu Money vault metadata."""

    # yzPP (Yuzu Protection Pool) vault on Plasma
    vault = create_vault_instance_autodetect(
        web3,
        vault_address="0xebfc8c2fe73c431ef2a371aea9132110aab50dca",
    )

    assert isinstance(vault, YuzuMoneyVault)
    assert vault.get_protocol_name() == "Yuzu Money"
    assert vault.features == {ERC4626Feature.yuzu_money_like}
    assert vault.get_deposit_manager().get_min_deposit() == Decimal(0)
    assert vault.fetch_minimum_deposit(3_172_401) is None

    # Yuzu Money has no fees (uses yield-smoothing mechanism)
    # https://yuzu-money.gitbook.io/yuzu-money/faq-1/performance-fee
    assert vault.get_management_fee("latest") == 0.0
    assert vault.get_performance_fee("latest") == 0.0

    # Check the vault link
    assert vault.get_link() == "https://app.yuzu.money/"

    # Check maxDeposit/maxRedeem with address(0)
    max_deposit = vault.vault_contract.functions.maxDeposit(ZERO_ADDRESS_STR).call()
    max_redeem = vault.vault_contract.functions.maxRedeem(ZERO_ADDRESS_STR).call()
    assert max_deposit >= 0
    assert max_redeem == 0

    # Yuzu Money doesn't support address(0) checks for maxDeposit/maxRedeem
    assert vault.can_check_redeem() is False


@pytest.mark.xdist_group("fork:plasma:39223416")
def test_yuzu_money_v3_configured_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Read an updated V3 amount through the real proxy and ABI in USDT0 units."""

    web3 = anvil_fork_pool.get_web3(JSON_RPC_PLASMA, YUZU_V3_FORK_BLOCK, isolation_group="yuzu-v3-minimum-deposit")
    vault = create_vault_instance(web3, YUZU_PROTECTION_POOL_SPEC.vault_address, features={ERC4626Feature.yuzu_money_like})
    assert isinstance(vault, YuzuMoneyVault)
    assert vault.fetch_minimum_deposit(YUZU_V3_FORK_BLOCK) == Decimal(0)

    snapshot_id = snapshot(web3)
    try:
        # Stage a configured minimum on the fork without requiring the protocol's limit manager role.
        raw_minimum = 12_340_000
        make_anvil_custom_rpc_request(web3, "anvil_setStorageAt", [vault.address, YUZU_V3_MIN_DEPOSIT_SLOT, f"0x{raw_minimum:064x}"])
        assert vault.get_deposit_manager().get_min_deposit() == Decimal("12.34")
    finally:
        assert revert(web3, snapshot_id)
