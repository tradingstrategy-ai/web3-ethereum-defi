"""Test Aave V3 wrapper and V4 Tokenization Spoke metadata."""

import os
from decimal import Decimal

import flaky
import pytest
from web3 import Web3

from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.aave.vault import AaveVault
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import BASE_MIDNIGHT_BLOCK

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")
JSON_RPC_BASE = os.environ.get("JSON_RPC_BASE")

#: Aave v4 CORE_USDC Tokenization Spoke on Ethereum mainnet
#: https://etherscan.io/address/0x531E90a2376902DE8915789Fcc1075e3B0c153E7
AAVE_CORE_USDC_SPOKE = "0x531E90a2376902DE8915789Fcc1075e3B0c153E7"


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Share the read-only Aave fork and its warmed RPC cache."""
    return anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, 25_354_000, web3_retries=2)


@flaky.flaky
@pytest.mark.skipif(JSON_RPC_ETHEREUM is None, reason="JSON_RPC_ETHEREUM needed to run this test")
@pytest.mark.xdist_group("fork:ethereum:25354000")
def test_aave(web3: Web3) -> None:
    """Read Aave (v4) Tokenization Spoke vault metadata.

    1. Autodetect the CORE_USDC spoke
    2. Check it classifies as Aave
    3. Check share/denomination tokens and fixed-block ERC-4626 reads
    """

    # 1. Autodetect the CORE_USDC spoke
    vault = create_vault_instance_autodetect(
        web3,
        vault_address=AAVE_CORE_USDC_SPOKE,
    )

    # 2. Check it classifies as Aave
    assert isinstance(vault, AaveVault)
    assert vault.features == {ERC4626Feature.aave_like}
    assert vault.get_protocol_name() == "Aave"
    assert vault.name == "Wrapped Aave Core USDC"

    # Share token is the wa{Hub}{Asset} ERC-20, denomination is the underlying USDC
    assert vault.share_token.symbol == "waCoreUSDC"
    assert vault.share_token.decimals == 6
    assert vault.denomination_token.symbol == "USDC"
    assert vault.denomination_token.address == "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"

    # No explicit spoke-level fees; yield is internalised in the Hub-derived share price.
    # These are a known 0% (not unknown/None) at the Tokenization Spoke level.
    assert vault.get_management_fee("latest") == 0.0
    assert vault.get_performance_fee("latest") == 0.0

    # 3. Fixed-block ERC-4626 reads (absolute values at the pinned fork block)
    assert float(vault.fetch_share_price(25_354_000)) == pytest.approx(1.0074095943073379)
    assert float(vault.fetch_total_assets(25_354_000)) == pytest.approx(68.088438)
    assert vault.get_deposit_manager().get_min_deposit() == Decimal("0.000002")


@pytest.mark.skipif(JSON_RPC_BASE is None, reason="JSON_RPC_BASE needed to run this test")
@pytest.mark.xdist_group("fork:base:midnight")
def test_aave_v3_wrapper_minimum_deposit(anvil_fork_pool: AnvilForkPool) -> None:
    """Publish the floor once the wrapper and reserve can both mint shares."""

    web3 = anvil_fork_pool.get_web3(JSON_RPC_BASE, BASE_MIDNIGHT_BLOCK)
    vault = create_vault_instance_autodetect(web3, vault_address="0x0fa3c7bbc28aae2391effc853b33a77e24db65d8")

    assert isinstance(vault, AaveVault)
    assert vault.get_deposit_manager().get_min_deposit() == Decimal("0.000002")
