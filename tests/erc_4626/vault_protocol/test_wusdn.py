"""Test Spectra vault metadata."""

import logging
import os
from decimal import Decimal

import flaky
import pytest
from web3 import Web3

from eth_defi.abi import get_deployed_contract
from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.spectra.erc4626_wrapper_vault import SpectraERC4626WrapperVault
from eth_defi.provider.anvil import AnvilLaunch, fork_network_anvil
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import ETHEREUM_MIDNIGHT_BLOCK

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")
JSON_RPC_MONAD = os.environ.get("JSON_RPC_MONAD")


@pytest.fixture(scope="module")
def web3_ethereum(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Share the read-only Spectra Ethereum fork and its warmed RPC cache."""
    return anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)


@pytest.fixture(scope="module")
def anvil_monad_fork(request) -> AnvilLaunch:
    """Fork at the latest block — Monad RPCs do not support archive state."""
    launch = fork_network_anvil(JSON_RPC_MONAD)
    try:
        yield launch
    finally:
        launch.close(log_level=logging.INFO)


@pytest.fixture(scope="module")
def web3_monad(anvil_monad_fork):
    web3 = create_multi_provider_web3(
        anvil_monad_fork.json_rpc_url,
        retries=2,
        default_http_timeout=(10, 60),
    )
    return web3


@flaky.flaky
@pytest.mark.skipif(JSON_RPC_ETHEREUM is None, reason="JSON_RPC_ETHEREUM needed to run this test")
@pytest.mark.xdist_group("fork:ethereum:midnight")
def test_spectra_usdn_wrapper_vault(web3_ethereum: Web3) -> None:
    """Read Spectra USDN Wrapper vault metadata on Ethereum."""

    vault = create_vault_instance_autodetect(
        web3_ethereum,
        vault_address="0x06a491e3efee37eb191d0434f54be6e42509f9d3",
    )
    assert vault.features == {ERC4626Feature.spectra_usdn_wrapper_like}
    assert isinstance(vault, SpectraERC4626WrapperVault)
    assert vault.get_protocol_name() == "Spectra"
    assert vault.name == "USDN Wrapper"
    assert vault.get_deposit_manager().get_min_deposit() == Decimal("0.000000000000000002")
    assert vault.fetch_minimum_deposit(21_924_853) is None

    # Spectra USDN wrapper has no fees
    assert vault.get_management_fee("latest") == 0.0
    assert vault.get_performance_fee("latest") == 0.0
    assert vault.has_custom_fees() is False

    # Check link
    assert vault.get_link() == "https://app.spectra.finance"

    # Spectra doesn't support address(0) checks for maxDeposit/maxRedeem
    assert vault.can_check_redeem() is False


@flaky.flaky
@pytest.mark.skipif(JSON_RPC_MONAD is None, reason="JSON_RPC_MONAD needed to run this test")
def test_spectra_erc4626_wrapper_vault_monad(web3_monad: Web3) -> None:
    """Read Spectra ERC4626 Wrapper vault metadata on Monad."""

    # sw-earn on Monad
    # https://monadscan.com/address/0x28e60b466a075cecef930d29f7f1b0facf48f950
    vault = create_vault_instance_autodetect(
        web3_monad,
        vault_address="0x28e60b466a075cecef930d29f7f1b0facf48f950",
    )
    assert vault.features == {ERC4626Feature.spectra_erc4626_wrapper_like}
    assert isinstance(vault, SpectraERC4626WrapperVault)
    assert vault.get_protocol_name() == "Spectra"

    # The underlying vault, whose AUSD ratio can change, requires at least one receipt share.
    block = web3_monad.eth.block_number
    minimum = vault.fetch_minimum_deposit(block)
    assert minimum is not None
    token = vault.denomination_token
    raw_minimum = token.convert_to_raw(minimum)
    wrapper = get_deployed_contract(web3_monad, "spectra/SpectraWrappedEarnAUSD.json", vault.address)
    upshift_address = wrapper.functions.vault().call(block_identifier=block)
    upshift = get_deployed_contract(web3_monad, "spectra/UpshiftTokenizedVaultMonad.json", upshift_address)
    assert upshift.functions.previewDeposit(token.address, raw_minimum).call(block_identifier=block)[0] >= 1
    assert upshift.functions.previewDeposit(token.address, raw_minimum - 1).call(block_identifier=block)[0] == 0

    # Spectra ERC4626 wrapper has no fees
    assert vault.get_management_fee("latest") == 0.0
    assert vault.get_performance_fee("latest") == 0.0
    assert vault.has_custom_fees() is False

    # Check link
    assert vault.get_link() == "https://app.spectra.finance"

    # Spectra doesn't support address(0) checks for maxDeposit/maxRedeem
    assert vault.can_check_redeem() is False
