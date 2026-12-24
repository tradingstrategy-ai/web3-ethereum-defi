"""Lagoon vault + Hypercore CoreWriter integration test on a fixed HyperEVM fork.

- Reuses the shared ``HYPERLIQUID_MIDNIGHT_BLOCK`` Anvil fork and committed RPC trace cache
- Deploys a full Lagoon vault with TradingStrategyModuleV0 on the fork
- Sets up Hypercore CoreWriter whitelisting on the guard
- Uses MockCoreWriter and MockCoreDepositWallet via anvil_setCode
  (real CoreWriter precompiles do not work in Anvil forks)
- Executes the full 4-step deposit and 3-step withdrawal flows through the
  TradingStrategyModuleV0 module

Requires JSON_RPC_HYPERLIQUID environment variable.
"""

import os
from collections.abc import Iterator

import flaky
import pytest
from eth_abi import decode
from eth_account import Account
from eth_account.signers.local import LocalAccount
from eth_typing import HexAddress, HexStr
from web3 import Web3
from web3.contract import Contract

from eth_defi.abi import encode_function_call
from eth_defi.erc_4626.vault_protocol.lagoon.deployment import (
    HYPERCORE_MULTICALL_CHUNK_SIZE,
    LagoonAutomatedDeployment,
    LagoonConfig,
    LagoonDeploymentParameters,
    deploy_automated_lagoon_vault,
)
from eth_defi.hotwallet import HotWallet
from eth_defi.hyperliquid.core_writer import (
    CORE_DEPOSIT_WALLET,
    CORE_WRITER_ADDRESS,
    SPOT_DEX,
    USDC_SYSTEM_ADDRESS,
    USDC_TOKEN_INDEX,
    build_hypercore_approve_deposit_wallet_call,
    build_hypercore_deposit_for_spot_call,
    build_hypercore_deposit_multicall,
    build_hypercore_deposit_to_spot_call,
    build_hypercore_deposit_to_vault_call,
    build_hypercore_send_asset_to_evm_call,
    build_hypercore_transfer_usd_class_call,
    build_hypercore_withdraw_from_vault_call,
    convert_evm_raw_amount_to_linked_token_wei,
    encode_transfer_usd_class,
    encode_vault_deposit,
)
from eth_defi.hyperliquid.testing import (
    deploy_mock_core_deposit_wallet,
    deploy_mock_core_writer,
)
from eth_defi.hyperliquid.block import HYPEREVM_FAST_BLOCK_GAS_LIMIT
from eth_defi.provider.anvil import (
    ANVIL_OWNER_1,
    ANVIL_OWNER_2,
    AnvilLaunch,
    fund_erc20_on_anvil,
)
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.testing.fork_blocks import HYPERLIQUID_MIDNIGHT_BLOCK
from eth_defi.token import USDC_NATIVE_TOKEN, TokenDetails, fetch_erc20_details
from eth_defi.trace import (
    TransactionAssertionError,
    assert_transaction_success_with_explanation,
)

JSON_RPC_HYPERLIQUID = os.environ.get("JSON_RPC_HYPERLIQUID")
CI = os.environ.get("CI") == "true"

pytestmark = [
    pytest.mark.skipif(
        not JSON_RPC_HYPERLIQUID,
        reason="JSON_RPC_HYPERLIQUID environment variable required",
    ),
    # Co-locate all canonical Hyperliquid fork users on one xdist worker.
    pytest.mark.xdist_group("fork:hyperliquid:midnight"),
]

#: Anvil default account #0 private key
DEPLOYER_PRIVATE_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"

#: Test vault address (arbitrary, just needs to be whitelisted)
TEST_HYPERCORE_VAULT = HexAddress(HexStr("0x1111111111111111111111111111111111111111"))

#: More than one Hypercore guard batch, including the vault used for deposits.
HYPERCORE_VAULTS_FOR_BATCH_TEST = [
    TEST_HYPERCORE_VAULT,
    *[HexAddress(HexStr(f"0x{vault_id:040x}")) for vault_id in range(1, HYPERCORE_MULTICALL_CHUNK_SIZE + 1)],
]

#: HyperEVM USDC address
USDC_ADDRESS = USDC_NATIVE_TOKEN[999]


def _perform_call(module: Contract, fn_call, asset_manager: str):
    """Encode and submit a performCall transaction on TradingStrategyModuleV0."""
    target = fn_call.address
    data_payload = encode_function_call(fn_call, fn_call.arguments)
    return module.functions.performCall(
        target,
        data_payload,
    ).transact({"from": asset_manager})


@pytest.fixture(scope="module")
def deployer() -> LocalAccount:
    return Account.from_key(DEPLOYER_PRIVATE_KEY)


@pytest.fixture(scope="module")
def anvil_hyperliquid(anvil_fork_pool: AnvilForkPool) -> AnvilLaunch:
    """Get the shared fixed-block HyperEVM fork with a large block gas limit.

    The session pool owns the Anvil process lifecycle and closes it gracefully,
    allowing Foundry to flush the canonical midnight-block RPC trace cache.
    """
    assert JSON_RPC_HYPERLIQUID, "JSON_RPC_HYPERLIQUID not set"
    return anvil_fork_pool.get_launch(
        JSON_RPC_HYPERLIQUID,
        fork_block_number=HYPERLIQUID_MIDNIGHT_BLOCK,
        gas_limit=30_000_000,
    )


@pytest.fixture(scope="module")
def web3(anvil_hyperliquid):
    web3 = create_multi_provider_web3(
        anvil_hyperliquid.json_rpc_url,
        default_http_timeout=(3, 500.0),
    )
    assert web3.eth.chain_id == 999
    return web3


@pytest.fixture(scope="module")
def dynamic_anvil_hyperliquid(anvil_fork_pool: AnvilForkPool) -> AnvilLaunch:
    """Get an isolated pooled fork for the second full Lagoon deployment.

    Enabling step tracing gives this deployment stress test its own pool key
    and fresh Anvil process. This avoids running another large deployment after
    the baseline process has completed several snapshot/revert cycles, while
    retaining the fixed block, xdist group and graceful cache flush.
    """
    assert JSON_RPC_HYPERLIQUID, "JSON_RPC_HYPERLIQUID not set"
    return anvil_fork_pool.get_launch(
        JSON_RPC_HYPERLIQUID,
        fork_block_number=HYPERLIQUID_MIDNIGHT_BLOCK,
        gas_limit=30_000_000,
        steps_tracing=True,
    )


@pytest.fixture(scope="module")
def dynamic_web3(dynamic_anvil_hyperliquid: AnvilLaunch) -> Web3:
    """Create a Web3 connection to the isolated deployment stress-test fork."""
    web3 = create_multi_provider_web3(
        dynamic_anvil_hyperliquid.json_rpc_url,
        default_http_timeout=(3, 500.0),
    )
    assert web3.eth.chain_id == 999
    return web3


@pytest.fixture(scope="module")
def dynamic_usdc(dynamic_web3: Web3) -> TokenDetails:
    """Get HyperEVM USDC details on the isolated deployment fork."""
    return fetch_erc20_details(dynamic_web3, USDC_ADDRESS)


@pytest.fixture(scope="module")
def dynamic_mock_core_writer(dynamic_web3: Web3) -> Contract:
    """Deploy MockCoreWriter on the isolated deployment fork."""
    return deploy_mock_core_writer(dynamic_web3)


@pytest.fixture(scope="module")
def dynamic_mock_core_deposit_wallet(dynamic_web3: Web3) -> Contract:
    """Deploy MockCoreDepositWallet on the isolated deployment fork."""
    return deploy_mock_core_deposit_wallet(dynamic_web3)


@pytest.fixture()
def _restore_dynamic_hypercore_state(
    dynamic_anvil_hyperliquid: AnvilLaunch,
    dynamic_mock_core_writer: Contract,
    dynamic_mock_core_deposit_wallet: Contract,
) -> Iterator[None]:
    """Revert the isolated deployment stress-test fork on teardown."""
    assert dynamic_mock_core_writer.address == Web3.to_checksum_address(CORE_WRITER_ADDRESS)
    assert dynamic_mock_core_deposit_wallet.address == Web3.to_checksum_address(CORE_DEPOSIT_WALLET[999])
    yield from evm_snapshot_revert(dynamic_anvil_hyperliquid)


@pytest.fixture(scope="module")
def usdc(web3) -> TokenDetails:
    return fetch_erc20_details(web3, USDC_ADDRESS)


@pytest.fixture(scope="module")
def mock_core_writer(web3) -> Contract:
    """Deploy MockCoreWriter at the system address via anvil_setCode."""
    return deploy_mock_core_writer(web3)


@pytest.fixture(scope="module")
def mock_core_deposit_wallet(web3) -> Contract:
    """Deploy MockCoreDepositWallet at the mainnet address via anvil_setCode."""
    return deploy_mock_core_deposit_wallet(web3)


@pytest.fixture(scope="module")
def lagoon_deployment(
    web3,
    deployer,
    mock_core_writer,
    mock_core_deposit_wallet,
) -> LagoonAutomatedDeployment:
    """Deploy a Lagoon vault on HyperEVM fork with Hypercore whitelisting."""
    web3.provider.make_request("anvil_setBalance", [deployer.address, hex(100 * 10**18)])

    wallet = HotWallet(deployer)
    wallet.sync_nonce(web3)

    config = LagoonConfig(
        parameters=LagoonDeploymentParameters(
            underlying=USDC_ADDRESS,
            name="HyperEVM Hypercore Test Vault",
            symbol="HHTV",
        ),
        asset_manager=None,
        asset_managers=[deployer.address],
        safe_owners=[ANVIL_OWNER_1, ANVIL_OWNER_2],
        safe_threshold=2,
        hypercore_vaults=HYPERCORE_VAULTS_FOR_BATCH_TEST,
        group_generic_vaults=True,
        safe_salt_nonce=42,
    )

    deploy_info = deploy_automated_lagoon_vault(
        web3=web3,
        deployer=wallet,
        config=config,
    )

    assert deploy_info.vault is not None
    assert deploy_info.safe is not None
    assert deploy_info.trading_strategy_module is not None

    # setup_guard() must install the entire explicit Hypercore policy as part
    # of the full Lagoon/Safe/module deployment rather than relying on manual
    # post-deployment configuration.
    module = deploy_info.trading_strategy_module
    assert not module.functions.anyAsset().call()
    assert not module.functions.anyHypercoreVault().call()
    assert not module.functions.supportsGenericVaultGroup().call()
    assert module.functions.isAllowedAsset(USDC_ADDRESS).call()
    assert module.functions.isAllowedApprovalDestination(CORE_DEPOSIT_WALLET[999]).call()

    return deploy_info


@pytest.fixture()
def _restore_hypercore_lagoon_state(
    anvil_hyperliquid: AnvilLaunch,
    lagoon_deployment: LagoonAutomatedDeployment,
) -> Iterator[None]:
    """Revert each test to the deployed Hypercore Lagoon baseline on teardown."""

    assert lagoon_deployment.trading_strategy_module is not None
    yield from evm_snapshot_revert(anvil_hyperliquid)


# CI-only skip since 2026-08-06: two CI runs, including a three-attempt retry,
# failed during HyperEVM fork setup with provider HTTP 500 "Temporary internal
# error"; the focused test passes locally.
@pytest.mark.skipif(CI, reason="HyperEVM fork provider returns repeated HTTP 500 errors on CI; run locally")
@flaky.flaky(max_runs=3)
@pytest.mark.timeout(600)
def test_lagoon_hypercore_vault_whitelisting_is_batched(
    web3: Web3,
    lagoon_deployment: LagoonAutomatedDeployment,
) -> None:
    """Deploy more vaults than one Hypercore multicall can contain.

    1. Deploy the Lagoon fixture with one more explicit vault than the batch cap.
    2. Read the guard's Hypercore-vault approval events.
    3. Verify every vault is approved across two transactions below the
       HyperEVM fast-block gas limit.
    """
    # 1. The shared fixture includes one more vault than one batch can hold.
    assert len(HYPERCORE_VAULTS_FOR_BATCH_TEST) == HYPERCORE_MULTICALL_CHUNK_SIZE + 1
    module = lagoon_deployment.trading_strategy_module

    # 2. Scan only blocks mined by the fork, which contain every approval.
    approval_logs = web3.eth.get_logs(
        {
            "fromBlock": HYPERLIQUID_MIDNIGHT_BLOCK + 1,
            "toBlock": "latest",
            "address": module.address,
            "topics": [Web3.keccak(text="HypercoreVaultApproved(address,string)").hex()],
        }
    )

    # 3. Every intended vault is approved in fast-block-safe transactions.
    assert len(approval_logs) == len(HYPERCORE_VAULTS_FOR_BATCH_TEST)
    approved_vaults = {Web3.to_checksum_address(decode(["address", "string"], log["data"])[0]) for log in approval_logs}
    assert approved_vaults == {Web3.to_checksum_address(vault) for vault in HYPERCORE_VAULTS_FOR_BATCH_TEST}
    transaction_hashes = {log["transactionHash"] for log in approval_logs}
    assert len(transaction_hashes) == 2
    assert all(web3.eth.get_transaction_receipt(tx_hash)["gasUsed"] < HYPEREVM_FAST_BLOCK_GAS_LIMIT for tx_hash in transaction_hashes)
    assert all(web3.eth.get_transaction(tx_hash)["gas"] <= HYPEREVM_FAST_BLOCK_GAS_LIMIT for tx_hash in transaction_hashes)


# Flaky on CI since 2026-08-04: HyperEVM fork setup can return provider 500 "Temporary internal error"; this passed locally on 2026-08-04.
@flaky.flaky(max_runs=3)
@pytest.mark.timeout(600)
def test_lagoon_hypercore_vault_deposit(
    _restore_hypercore_lagoon_state: None,
    web3: Web3,
    deployer: LocalAccount,
    lagoon_deployment: LagoonAutomatedDeployment,
    mock_core_writer: Contract,
    mock_core_deposit_wallet: Contract,
    usdc: TokenDetails,
):
    """Execute the full 4-step Hypercore deposit flow through TradingStrategyModuleV0.

    1. Approve USDC to CoreDepositWallet
    2. CoreDepositWallet.deposit(amount, SPOT_DEX)
    3. CoreWriter.sendRawAction(transferUsdClass(amount, true))
    4. CoreWriter.sendRawAction(vaultTransfer(vault, true, amount))
    """
    module = lagoon_deployment.trading_strategy_module
    safe_address = lagoon_deployment.safe.address
    asset_manager = deployer.address
    usdc_amount = 10_000 * 10**6  # 10k USDC

    # Fund the Safe with USDC
    web3.provider.make_request("anvil_setBalance", [safe_address, hex(10 * 10**18)])
    fund_erc20_on_anvil(web3, USDC_ADDRESS, safe_address, usdc_amount)
    balance = usdc.contract.functions.balanceOf(safe_address).call()
    assert balance >= usdc_amount, f"Safe USDC balance {balance} < {usdc_amount}"

    # Step 1: Approve USDC to CoreDepositWallet
    fn_call = usdc.contract.functions.approve(
        Web3.to_checksum_address(CORE_DEPOSIT_WALLET[999]),
        usdc_amount,
    )
    tx_hash = _perform_call(module, fn_call, asset_manager)
    assert_transaction_success_with_explanation(web3, tx_hash)

    # Step 2: CoreDepositWallet.deposit(amount, SPOT_DEX)
    fn_call = mock_core_deposit_wallet.functions.deposit(usdc_amount, SPOT_DEX)
    tx_hash = _perform_call(module, fn_call, asset_manager)
    assert_transaction_success_with_explanation(web3, tx_hash)

    # Verify mock recorded the deposit
    assert mock_core_deposit_wallet.functions.getDepositCount().call() == 1
    sender, amount, dex = mock_core_deposit_wallet.functions.getDeposit(0).call()
    assert sender == safe_address
    assert amount == usdc_amount
    assert dex == SPOT_DEX

    # Step 3: CoreWriter.sendRawAction(transferUsdClass(amount, true))
    hypercore_amount = 10_000 * 10**6
    raw_action = encode_transfer_usd_class(hypercore_amount, to_perp=True)
    fn_call = mock_core_writer.functions.sendRawAction(raw_action)
    tx_hash = _perform_call(module, fn_call, asset_manager)
    assert_transaction_success_with_explanation(web3, tx_hash)

    # Step 4: CoreWriter.sendRawAction(vaultTransfer(vault, true, amount))
    raw_action = encode_vault_deposit(TEST_HYPERCORE_VAULT, hypercore_amount)
    fn_call = mock_core_writer.functions.sendRawAction(raw_action)
    tx_hash = _perform_call(module, fn_call, asset_manager)
    assert_transaction_success_with_explanation(web3, tx_hash)

    # Verify mock recorded both CoreWriter actions
    assert mock_core_writer.functions.getActionCount().call() == 2

    # Check transferUsdClass (action ID 7)
    sender, version, action_id, params = mock_core_writer.functions.getAction(0).call()
    assert sender == safe_address
    assert version == 1
    assert action_id == 7

    # Check vaultTransfer deposit (action ID 2)
    sender, version, action_id, params = mock_core_writer.functions.getAction(1).call()
    assert sender == safe_address
    assert version == 1
    assert action_id == 2


# Flaky on CI since 2026-08-04: HyperEVM fork setup can return provider 500 "Temporary internal error"; this passed locally on 2026-08-04.
@flaky.flaky(max_runs=3)
@pytest.mark.timeout(600)
def test_lagoon_hypercore_deposit_for_activation(
    _restore_hypercore_lagoon_state: None,
    web3: Web3,
    deployer: LocalAccount,
    lagoon_deployment: LagoonAutomatedDeployment,
    mock_core_deposit_wallet: Contract,
    usdc: TokenDetails,
):
    """Execute depositFor() for account activation through TradingStrategyModuleV0.

    depositFor(safe, amount, SPOT_DEX) is used to activate a Safe's HyperCore
    account before the first deposit. New HyperCore accounts require >1 USDC
    (1 USDC account creation fee, deposits <=1 USDC fail silently).
    """
    module = lagoon_deployment.trading_strategy_module
    safe_address = lagoon_deployment.safe.address
    asset_manager = deployer.address
    activation_amount = 5 * 10**6  # 5 USDC

    # Fund the Safe with USDC for activation
    web3.provider.make_request("anvil_setBalance", [safe_address, hex(10 * 10**18)])
    fund_erc20_on_anvil(web3, USDC_ADDRESS, safe_address, activation_amount)
    balance = usdc.contract.functions.balanceOf(safe_address).call()
    assert balance >= activation_amount

    # Step 1: Approve USDC to CoreDepositWallet
    fn_call = usdc.contract.functions.approve(
        Web3.to_checksum_address(CORE_DEPOSIT_WALLET[999]),
        activation_amount,
    )
    tx_hash = _perform_call(module, fn_call, asset_manager)
    assert_transaction_success_with_explanation(web3, tx_hash)

    # Step 2: depositFor(safe, amount, SPOT_DEX) — recipient is the Safe itself
    fn_call = mock_core_deposit_wallet.functions.depositFor(
        safe_address,
        activation_amount,
        SPOT_DEX,
    )
    tx_hash = _perform_call(module, fn_call, asset_manager)
    assert_transaction_success_with_explanation(web3, tx_hash)

    # Verify mock recorded the depositFor
    assert mock_core_deposit_wallet.functions.getDepositCount().call() == 1
    sender, amount, dex = mock_core_deposit_wallet.functions.getDeposit(0).call()
    assert sender == safe_address
    assert amount == activation_amount
    assert dex == SPOT_DEX


# Flaky on CI since 2026-08-04: HyperEVM fork setup can return provider 500 "Temporary internal error"; this passed locally on 2026-08-04.
@flaky.flaky(max_runs=3)
@pytest.mark.timeout(600)
def test_lagoon_hypercore_deposit_for_wrong_recipient(
    _restore_hypercore_lagoon_state: None,
    web3: Web3,
    deployer: LocalAccount,
    lagoon_deployment: LagoonAutomatedDeployment,
    mock_core_deposit_wallet: Contract,
):
    """depositFor() with a recipient other than the Safe should revert.

    The guard checks that the depositFor recipient is an allowed receiver.
    A third-party address that hasn't been whitelisted will be rejected.
    """
    module = lagoon_deployment.trading_strategy_module
    asset_manager = deployer.address
    third_party = "0x4444444444444444444444444444444444444444"

    fn_call = mock_core_deposit_wallet.functions.depositFor(
        third_party,
        5 * 10**6,
        SPOT_DEX,
    )
    tx_hash = _perform_call(module, fn_call, asset_manager)
    with pytest.raises(TransactionAssertionError):
        assert_transaction_success_with_explanation(web3, tx_hash)


# Flaky on CI since 2026-08-04: HyperEVM fork setup can return provider 500 "Temporary internal error"; this passed locally on 2026-08-04.
@flaky.flaky(max_runs=3)
@pytest.mark.timeout(600)
def test_lagoon_hypercore_any_hypercore_vault_allows_non_whitelisted_vault(
    _restore_dynamic_hypercore_state: None,
    dynamic_web3: Web3,
    deployer: LocalAccount,
    dynamic_mock_core_writer: Contract,
    dynamic_mock_core_deposit_wallet: Contract,
    dynamic_usdc: TokenDetails,
):
    """Stress-test anyHypercoreVault through a deployed Lagoon Safe on Anvil.

    This second full deployment uses a separate pool configuration from the
    module-scoped baseline. A fresh Anvil process keeps the stress test
    independent of the baseline process's repeated snapshot/revert cycles.

    1. Deploy a full Lagoon vault, Safe and TradingStrategyModuleV0 on a
       HyperEVM Anvil fork with ``any_hypercore_vault=True`` and no explicit
       native-vault list.
    2. Verify that this leaves the generic anyAsset approval bypass disabled
       and explicitly allowlists USDC for the CoreDepositWallet approval.
    3. Verify that no individual Hypercore vault was whitelisted.
    4. Execute every leg of a deposit to an unlisted Hypercore vault through
       the actual Safe module and injected system-contract mocks.
    """
    dynamic_web3.provider.make_request("anvil_setBalance", [deployer.address, hex(100 * 10**18)])

    wallet = HotWallet(deployer)
    wallet.sync_nonce(dynamic_web3)

    hypercore_amount = 1_000 * 10**6
    non_whitelisted_vault = "0x2222222222222222222222222222222222222222"

    config = LagoonConfig(
        parameters=LagoonDeploymentParameters(
            underlying=USDC_ADDRESS,
            name="HyperEVM Any Hypercore Vault",
            symbol="HHV",
        ),
        asset_manager=None,
        asset_managers=[deployer.address],
        safe_owners=[ANVIL_OWNER_1, ANVIL_OWNER_2],
        safe_threshold=2,
        any_hypercore_vault=True,
        safe_salt_nonce=43,
    )

    # 1. Deploy Lagoon with the dedicated dynamic Hypercore vault policy.
    start_block = dynamic_web3.eth.block_number
    deploy_info = deploy_automated_lagoon_vault(
        web3=dynamic_web3,
        deployer=wallet,
        config=config,
    )
    module = deploy_info.trading_strategy_module
    end_block = dynamic_web3.eth.block_number

    # 2. Verify the dedicated flag did not enable unsafe generic ERC-20 mode.
    assert not module.functions.anyAsset().call()
    assert module.functions.anyHypercoreVault().call()
    assert module.functions.isAllowedAsset(USDC_ADDRESS).call()
    assert module.functions.isAllowedApprovalDestination(
        Web3.to_checksum_address(CORE_DEPOSIT_WALLET[999]),
    ).call()

    flag_events = module.events.AnyHypercoreVaultSet().get_logs(
        from_block=start_block,
        to_block=end_block,
    )
    assert len(flag_events) == 1
    assert flag_events[0]["args"] == {
        "value": True,
        "notes": "Allow any Hypercore vault",
    }

    # 3. Verify no Hypercore vault was individually whitelisted.
    hypercore_vault_approved_logs = dynamic_web3.eth.get_logs(
        {
            "fromBlock": start_block + 1,
            "toBlock": end_block,
            "address": module.address,
            "topics": [Web3.keccak(text="HypercoreVaultApproved(address,string)").hex()],
        }
    )
    assert hypercore_vault_approved_logs == []

    # 4. Execute every Hypercore deposit leg through the deployed Safe module.
    safe_address = deploy_info.safe.address
    dynamic_web3.provider.make_request("anvil_setBalance", [safe_address, hex(10 * 10**18)])
    fund_erc20_on_anvil(dynamic_web3, USDC_ADDRESS, safe_address, hypercore_amount)

    fn_call = dynamic_usdc.contract.functions.approve(
        Web3.to_checksum_address(CORE_DEPOSIT_WALLET[999]),
        hypercore_amount,
    )
    tx_hash = _perform_call(module, fn_call, deployer.address)
    assert_transaction_success_with_explanation(dynamic_web3, tx_hash)

    fn_call = dynamic_mock_core_deposit_wallet.functions.deposit(hypercore_amount, SPOT_DEX)
    tx_hash = _perform_call(module, fn_call, deployer.address)
    assert_transaction_success_with_explanation(dynamic_web3, tx_hash)

    raw_action = encode_transfer_usd_class(hypercore_amount, to_perp=True)
    fn_call = dynamic_mock_core_writer.functions.sendRawAction(raw_action)
    tx_hash = _perform_call(module, fn_call, deployer.address)
    assert_transaction_success_with_explanation(dynamic_web3, tx_hash)

    raw_action = encode_vault_deposit(non_whitelisted_vault, hypercore_amount)
    fn_call = dynamic_mock_core_writer.functions.sendRawAction(raw_action)
    tx_hash = _perform_call(module, fn_call, deployer.address)
    assert_transaction_success_with_explanation(dynamic_web3, tx_hash)

    assert dynamic_mock_core_deposit_wallet.functions.getDepositCount().call() == 1
    assert dynamic_mock_core_writer.functions.getActionCount().call() == 2


# Flaky on CI since 2026-08-04: HyperEVM fork setup can return provider 500 "Temporary internal error"; this passed locally on 2026-08-04.
@flaky.flaky(max_runs=3)
@pytest.mark.timeout(600)
def test_lagoon_hypercore_deposit_multicall(
    _restore_hypercore_lagoon_state: None,
    web3: Web3,
    deployer: LocalAccount,
    lagoon_deployment: LagoonAutomatedDeployment,
    mock_core_writer: Contract,
    mock_core_deposit_wallet: Contract,
    usdc: TokenDetails,
):
    """Execute the full 4-step Hypercore deposit as a single multicall transaction.

    Uses build_hypercore_deposit_multicall() to batch all 4 steps into one
    EVM transaction via TradingStrategyModuleV0.multicall().
    """
    vault = lagoon_deployment.vault
    safe_address = lagoon_deployment.safe.address
    asset_manager = deployer.address
    usdc_amount = 10_000 * 10**6  # 10k USDC

    # Fund the Safe with USDC
    web3.provider.make_request("anvil_setBalance", [safe_address, hex(10 * 10**18)])
    fund_erc20_on_anvil(web3, USDC_ADDRESS, safe_address, usdc_amount)
    balance = usdc.contract.functions.balanceOf(safe_address).call()
    assert balance >= usdc_amount

    hypercore_amount = 10_000 * 10**6

    # Build and execute the multicall in a single transaction
    fn = build_hypercore_deposit_multicall(
        lagoon_vault=vault,
        evm_usdc_amount=usdc_amount,
        hypercore_usdc_amount=hypercore_amount,
        vault_address=TEST_HYPERCORE_VAULT,
    )
    tx_hash = fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)

    # Verify mock recorded the CDW deposit
    assert mock_core_deposit_wallet.functions.getDepositCount().call() == 1
    sender, amount, dex = mock_core_deposit_wallet.functions.getDeposit(0).call()
    assert sender == safe_address
    assert amount == usdc_amount
    assert dex == SPOT_DEX

    # Verify mock recorded both CoreWriter actions
    assert mock_core_writer.functions.getActionCount().call() == 2

    # Check transferUsdClass (action ID 7)
    sender, version, action_id, params = mock_core_writer.functions.getAction(0).call()
    assert sender == safe_address
    assert version == 1
    assert action_id == 7

    # Check vaultTransfer deposit (action ID 2)
    sender, version, action_id, params = mock_core_writer.functions.getAction(1).call()
    assert sender == safe_address
    assert version == 1
    assert action_id == 2


# Flaky on CI since 2026-08-04: HyperEVM fork setup can return provider 500 "Temporary internal error"; this passed locally on 2026-08-04.
@flaky.flaky(max_runs=3)
@pytest.mark.timeout(600)
def test_lagoon_hypercore_granular_roundtrip_calls(
    _restore_hypercore_lagoon_state: None,
    web3: Web3,
    deployer: LocalAccount,
    lagoon_deployment: LagoonAutomatedDeployment,
    mock_core_writer: Contract,
    mock_core_deposit_wallet: Contract,
    usdc: TokenDetails,
):
    """Execute the granular single-leg Hypercore calls through TradingStrategyModuleV0."""
    vault = lagoon_deployment.vault
    safe_address = lagoon_deployment.safe.address
    asset_manager = deployer.address
    usdc_amount = 10_000 * 10**6
    linked_token_amount = convert_evm_raw_amount_to_linked_token_wei(USDC_TOKEN_INDEX, usdc_amount)

    web3.provider.make_request("anvil_setBalance", [safe_address, hex(10 * 10**18)])
    fund_erc20_on_anvil(web3, USDC_ADDRESS, safe_address, usdc_amount)
    balance = usdc.contract.functions.balanceOf(safe_address).call()
    assert balance >= usdc_amount

    approve_fn = build_hypercore_approve_deposit_wallet_call(vault, usdc_amount)
    tx_hash = approve_fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)
    assert usdc.contract.functions.allowance(safe_address, CORE_DEPOSIT_WALLET[999]).call() == usdc_amount

    deposit_fn = build_hypercore_deposit_to_spot_call(vault, usdc_amount)
    tx_hash = deposit_fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)

    assert mock_core_deposit_wallet.functions.getDepositCount().call() == 1
    sender, amount, dex = mock_core_deposit_wallet.functions.getDeposit(0).call()
    assert sender == safe_address
    assert amount == usdc_amount
    assert dex == SPOT_DEX

    move_to_perp_fn = build_hypercore_transfer_usd_class_call(vault, usdc_amount, to_perp=True)
    tx_hash = move_to_perp_fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)

    move_to_spot_fn = build_hypercore_transfer_usd_class_call(vault, usdc_amount, to_perp=False)
    tx_hash = move_to_spot_fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)

    send_asset_fn = build_hypercore_send_asset_to_evm_call(vault, usdc_amount)
    tx_hash = send_asset_fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)

    assert mock_core_writer.functions.getActionCount().call() == 3

    sender, version, action_id, params = mock_core_writer.functions.getAction(0).call()
    assert sender == safe_address
    assert version == 1
    assert action_id == 7
    amount_wei, to_perp = decode(["uint64", "bool"], params)
    assert amount_wei == usdc_amount
    assert to_perp is True

    sender, version, action_id, params = mock_core_writer.functions.getAction(1).call()
    assert sender == safe_address
    assert version == 1
    assert action_id == 7
    amount_wei, to_perp = decode(["uint64", "bool"], params)
    assert amount_wei == usdc_amount
    assert to_perp is False

    sender, version, action_id, params = mock_core_writer.functions.getAction(2).call()
    assert sender == safe_address
    assert version == 1
    assert action_id == 13
    decoded_destination, sub_account, source_dex, destination_dex, token_id, amount_wei = decode(["address", "address", "uint32", "uint32", "uint64", "uint64"], params)
    assert decoded_destination == USDC_SYSTEM_ADDRESS
    assert sub_account == "0x0000000000000000000000000000000000000000"
    assert source_dex == SPOT_DEX
    assert destination_dex == SPOT_DEX
    assert token_id == USDC_TOKEN_INDEX
    assert amount_wei == linked_token_amount


# Flaky on CI since 2026-08-04: HyperEVM fork setup can return provider 500 "Temporary internal error"; this passed locally on 2026-08-04.
@flaky.flaky(max_runs=3)
@pytest.mark.timeout(600)
def test_lagoon_hypercore_granular_vault_transfer_calls(
    _restore_hypercore_lagoon_state: None,
    web3: Web3,
    deployer: LocalAccount,
    lagoon_deployment: LagoonAutomatedDeployment,
    mock_core_writer: Contract,
):
    """Execute standalone HyperCore vault transfer legs through TradingStrategyModuleV0.

    1. Build and execute a standalone vault deposit leg.
    2. Build and execute a standalone vault withdraw leg.
    3. Verify the mock CoreWriter recorded the expected ``vaultTransfer`` actions.
    """
    vault = lagoon_deployment.vault
    asset_manager = deployer.address
    usdc_amount = 10_000 * 10**6

    # 1. Build and execute a standalone vault deposit leg.
    deposit_fn = build_hypercore_deposit_to_vault_call(vault, TEST_HYPERCORE_VAULT, usdc_amount)
    tx_hash = deposit_fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)

    # 2. Build and execute a standalone vault withdraw leg.
    withdraw_fn = build_hypercore_withdraw_from_vault_call(vault, TEST_HYPERCORE_VAULT, usdc_amount)
    tx_hash = withdraw_fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)

    # 3. Verify the mock CoreWriter recorded the expected ``vaultTransfer`` actions.
    assert mock_core_writer.functions.getActionCount().call() == 2

    sender, version, action_id, params = mock_core_writer.functions.getAction(0).call()
    assert sender == lagoon_deployment.safe.address
    assert version == 1
    assert action_id == 2
    vault_address, to_vault, amount_wei = decode(["address", "bool", "uint64"], params)
    assert vault_address == TEST_HYPERCORE_VAULT
    assert to_vault is True
    assert amount_wei == usdc_amount

    sender, version, action_id, params = mock_core_writer.functions.getAction(1).call()
    assert sender == lagoon_deployment.safe.address
    assert version == 1
    assert action_id == 2
    vault_address, to_vault, amount_wei = decode(["address", "bool", "uint64"], params)
    assert vault_address == TEST_HYPERCORE_VAULT
    assert to_vault is False
    assert amount_wei == usdc_amount


# Flaky on CI since 2026-08-04: HyperEVM fork setup can return provider 500 "Temporary internal error"; this passed locally on 2026-08-04.
@flaky.flaky(max_runs=3)
@pytest.mark.timeout(600)
def test_lagoon_hypercore_granular_activation_call(
    _restore_hypercore_lagoon_state: None,
    web3: Web3,
    deployer: LocalAccount,
    lagoon_deployment: LagoonAutomatedDeployment,
    mock_core_deposit_wallet: Contract,
    usdc: TokenDetails,
):
    """Execute granular approve + depositFor activation calls for the Safe."""
    vault = lagoon_deployment.vault
    safe_address = lagoon_deployment.safe.address
    asset_manager = deployer.address
    activation_amount = 5 * 10**6

    web3.provider.make_request("anvil_setBalance", [safe_address, hex(10 * 10**18)])
    fund_erc20_on_anvil(web3, USDC_ADDRESS, safe_address, activation_amount)
    balance = usdc.contract.functions.balanceOf(safe_address).call()
    assert balance >= activation_amount

    approve_fn = build_hypercore_approve_deposit_wallet_call(vault, activation_amount)
    tx_hash = approve_fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)

    deposit_for_fn = build_hypercore_deposit_for_spot_call(vault, activation_amount, destination=safe_address)
    tx_hash = deposit_for_fn.transact({"from": asset_manager})
    assert_transaction_success_with_explanation(web3, tx_hash)

    assert mock_core_deposit_wallet.functions.getDepositCount().call() == 1
    sender, amount, dex = mock_core_deposit_wallet.functions.getDeposit(0).call()
    assert sender == safe_address
    assert amount == activation_amount
    assert dex == SPOT_DEX
