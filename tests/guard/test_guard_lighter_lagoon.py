"""Guard validation for Lighter L1 deposit/withdraw calls.

Lighter is a zk-rollup perps DEX on Ethereum mainnet (L1), so these tests run
against an Anvil fork of Ethereum mainnet. They exercise the
``GuardV0`` / ``LighterLib`` validation through ``SimpleVaultV0`` and the shared
production whitelisting helper
:py:func:`eth_defi.lighter.deployment.setup_lighter_whitelisting`.

The tests verify:

1. Whitelisting state (isAllowedLighter / isAllowedLighterAssetIndex / receiver).
2. Happy path (``validateCall`` view): approve, deposit, withdraw,
   withdrawPendingBalance to the Safe are accepted.
3. Bad path (``validateCall`` view): deposits/withdrawals to a non-Safe
   receiver, a wrong asset index, the out-of-scope changePubKey selector, a
   random selector, and a wrong target contract are rejected.
4. Execution path: approve + deposit run end-to-end through
   ``SimpleVaultV0.performCall`` and USDC actually leaves the vault.
5. Sub-account egress: an L1 ``withdraw`` of a sub-account index passes the
   guard and the protocol, and the forged pending balance is claimed through
   the guard.
"""

import importlib.util
import os
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from eth_abi import encode
from eth_typing import HexAddress, HexStr
from pytest_mock import MockerFixture
from web3 import HTTPProvider, Web3
from web3.contract import Contract
from web3.contract.contract import ContractFunction
from web3.exceptions import ContractLogicError

from eth_defi.abi import get_deployed_contract
from eth_defi.deploy import GUARD_LIBRARIES, deploy_contract
from eth_defi.hotwallet import HotWallet
from eth_defi.lighter.api import LIGHTER_SUB_ACCOUNT_INDEX_START
from eth_defi.lighter.constants import LIGHTER_L1_CONTRACT, LIGHTER_L1_CORE_MESSAGING, LIGHTER_L1_CORE_MESSAGING_BLOCK, LIGHTER_USDC_ETHEREUM
from eth_defi.lighter.deployment import (
    LIGHTER_CLAIM_SELECTOR,
    LIGHTER_DEPOSIT_SELECTOR,
    LIGHTER_WITHDRAW_SELECTOR,
    LighterDeployment,
    deploy_lighter_lib,
    fetch_lighter_priority_contract,
    setup_lighter_whitelisting,
)
from eth_defi.lighter.lagoon import fetch_lighter_pending_balance, wait_for_lighter_pending_balance
from eth_defi.lighter.testing import credit_lighter_pending_balance_on_anvil, deploy_lighter_simple_vault, register_lighter_account_on_anvil
from eth_defi.provider.anvil import AnvilLaunch, fund_erc20_on_anvil
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.safe.deployment import deploy_safe
from eth_defi.safe.simulate import simulate_safe_execution_anvil
from eth_defi.simple_vault.transact import encode_simple_vault_transaction
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.token import TokenDetails, fetch_erc20_details
from eth_defi.trace import TransactionAssertionError, assert_transaction_success_with_explanation

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")

pytestmark = [
    pytest.mark.skipif(not JSON_RPC_ETHEREUM, reason="Set JSON_RPC_ETHEREUM env to run Lighter guard tests"),
    pytest.mark.xdist_group("fork:ethereum:lighter"),
]

#: Non-whitelisted attacker address for negative tests.
ATTACKER = HexAddress(HexStr("0x2222222222222222222222222222222222222222"))

#: changePubKey selector — intentionally NOT whitelisted (out of scope).
SEL_CHANGE_PUBKEY = bytes.fromhex("17010c68")

#: A Lighter account index the freshly-deployed vault does not own. Used to
#: prove the protocol — not the guard — binds ``withdraw`` to the caller's own
#: account (see test_guard_lighter_withdraw_account_index_bound_by_protocol).
FOREIGN_ACCOUNT_INDEX = 1

#: A guard ``validateCall`` revert surfaces either as web3's ContractLogicError
#: or, through the eth_defi multi-provider, as ExtraValueError. Both carry the
#: revert reason string.
REVERT_ERRORS = (ContractLogicError, ExtraValueError)


@pytest.fixture(scope="session")
def anvil_ethereum_fork(anvil_fork_pool: AnvilForkPool) -> AnvilLaunch:
    """Share the Ethereum fork at the priority-contract activation block."""
    assert JSON_RPC_ETHEREUM
    return anvil_fork_pool.get_launch(JSON_RPC_ETHEREUM, LIGHTER_L1_CORE_MESSAGING_BLOCK)


@pytest.fixture(scope="session")
def web3(anvil_ethereum_fork: AnvilLaunch) -> Web3:
    """Connect to the isolated local Ethereum fork."""
    web3 = create_multi_provider_web3(anvil_ethereum_fork.json_rpc_url, default_http_timeout=(3, 250.0))
    assert web3.eth.chain_id == 1
    return web3


@pytest.fixture(scope="session")
def lighter_lib(web3: Web3) -> Contract:
    """Deploy the shared guard library before taking per-test snapshots."""
    return deploy_lighter_lib(web3, web3.eth.accounts[0])


@pytest.fixture(autouse=True)
def _evm_snapshot(anvil_ethereum_fork: AnvilLaunch, lighter_lib: Contract) -> Iterator[None]:  # noqa: ARG001 -- deploy before taking the snapshot
    """Isolate all per-test changes on the pooled fork."""
    yield from evm_snapshot_revert(anvil_ethereum_fork, strict=True)


@pytest.fixture()
def priority(web3: Web3) -> Contract:
    """Bind the current Lighter withdrawal request contract."""
    return fetch_lighter_priority_contract(web3)


@pytest.fixture()
def deployer(web3: Web3) -> HexAddress:
    return web3.eth.accounts[0]


@pytest.fixture()
def owner(web3: Web3) -> HexAddress:
    return web3.eth.accounts[1]


@pytest.fixture()
def asset_manager(web3: Web3) -> HexAddress:
    return web3.eth.accounts[2]


@pytest.fixture()
def safe(web3: Web3) -> HexAddress:
    """Stand-in for the asset-managed Safe (the only allowed Lighter owner)."""
    return web3.eth.accounts[3]


@pytest.fixture()
def usdc(web3: Web3) -> TokenDetails:
    return fetch_erc20_details(web3, LIGHTER_USDC_ETHEREUM)


@pytest.fixture()
def zk_lighter(web3: Web3) -> Contract:
    """The live ZkLighter L1 contract (via the mainnet fork)."""
    return get_deployed_contract(web3, "lighter/ZkLighter.json", LIGHTER_L1_CONTRACT)


@pytest.fixture()
def vault(
    *,
    web3: Web3,
    deployer: HexAddress,
    owner: HexAddress,
    asset_manager: HexAddress,
    safe: HexAddress,
    lighter_lib: Contract,
) -> Contract:
    """Deploy SimpleVaultV0 with LighterLib linked, then whitelist Lighter.

    Uses the shared production helper ``setup_lighter_whitelisting`` so the test
    exercises the same code path as the Lagoon deployment flow. The vault holds
    the funds and acts as ``msg.sender`` for ``performCall``.
    """
    vault = deploy_lighter_simple_vault(web3, deployer, asset_manager, owner, lighter_lib)
    guard = get_deployed_contract(web3, "guard/GuardV0.json", vault.functions.guard().call())

    setup_lighter_whitelisting(
        web3,
        module=guard,
        owner=owner,
        deployment=LighterDeployment.create_ethereum(),
        safe_address=safe,
    )
    return vault


@pytest.fixture()
def guard(web3: Web3, vault: Contract) -> Contract:
    """The GuardV0 owned by the SimpleVaultV0."""
    return get_deployed_contract(web3, "guard/GuardV0.json", vault.functions.guard().call())


def _calldata(func: ContractFunction) -> str:
    """Return ABI-encoded calldata (selector + args) for a bound function."""
    return func._encode_transaction_data()


def test_guard_lighter_validation(
    *,
    guard: Contract,
    zk_lighter: Contract,
    priority: Contract,
    usdc: TokenDetails,
    asset_manager: HexAddress,
    safe: HexAddress,
) -> None:
    """Lighter whitelisting + happy-path validation.

    1. Assert whitelisting state (contract / asset-index / receiver / sender).
    2. Assert validateCall accepts approve, deposit, withdraw and
       withdrawPendingBalance to the Safe.
    """
    zk_address = Web3.to_checksum_address(LIGHTER_L1_CONTRACT)
    asset_index = zk_lighter.functions.USDC_ASSET_INDEX().call()

    # 1. Whitelisting state
    assert guard.functions.isAllowedLighter(zk_address).call() is True
    assert guard.functions.isAllowedLighterAssetIndex(asset_index).call() is True
    assert guard.functions.isAllowedReceiver(safe).call() is True
    assert guard.functions.isAllowedSender(asset_manager).call() is True

    # 2. validateCall accepts the in-scope custody calls (view: reverts iff disallowed)
    approve_data = _calldata(usdc.contract.functions.approve(zk_address, 1_000 * 10**6))
    guard.functions.validateCall(asset_manager, usdc.address, approve_data).call()

    deposit_data = _calldata(zk_lighter.functions.deposit(safe, asset_index, 0, 1_000 * 10**6))
    guard.functions.validateCall(asset_manager, zk_address, deposit_data).call()

    withdraw_data = _calldata(priority.functions.withdraw(0, asset_index, 0, 1_000_000))
    guard.functions.validateCall(asset_manager, priority.address, withdraw_data).call()

    claim_data = _calldata(zk_lighter.functions.withdrawPendingBalance(safe, asset_index, 1_000 * 10**6))
    guard.functions.validateCall(asset_manager, zk_address, claim_data).call()


def test_guard_lighter_blocks_exfiltration(
    guard: Contract,
    zk_lighter: Contract,
    asset_manager: HexAddress,
    safe: HexAddress,
) -> None:
    """Bad-path: the guard rejects fund-egress and out-of-scope calls.

    1. deposit to a non-Safe receiver is rejected.
    2. deposit with a non-whitelisted asset index is rejected.
    3. withdrawPendingBalance to a non-Safe owner is rejected.
    4. changePubKey (out of scope) and a random selector are rejected.
    """
    zk_address = Web3.to_checksum_address(LIGHTER_L1_CONTRACT)
    asset_index = zk_lighter.functions.USDC_ASSET_INDEX().call()
    wrong_asset_index = asset_index + 123

    # 1. Deposit crediting the attacker -> receiver not whitelisted
    bad_to = _calldata(zk_lighter.functions.deposit(ATTACKER, asset_index, 0, 1_000 * 10**6))
    with pytest.raises(REVERT_ERRORS, match="receiver not whitelisted"):
        guard.functions.validateCall(asset_manager, zk_address, bad_to).call()

    # 2. Deposit with a non-whitelisted asset index -> asset not allowed
    bad_asset = _calldata(zk_lighter.functions.deposit(safe, wrong_asset_index, 0, 1_000 * 10**6))
    with pytest.raises(REVERT_ERRORS, match="asset not allowed"):
        guard.functions.validateCall(asset_manager, zk_address, bad_asset).call()

    # 3. Claiming a withdrawal to the attacker -> owner not whitelisted
    bad_owner = _calldata(zk_lighter.functions.withdrawPendingBalance(ATTACKER, asset_index, 1_000 * 10**6))
    with pytest.raises(REVERT_ERRORS, match="owner not whitelisted"):
        guard.functions.validateCall(asset_manager, zk_address, bad_owner).call()

    # 4. changePubKey (out of scope, not whitelisted) -> generic selector rejection
    change_pubkey_data = "0x" + (SEL_CHANGE_PUBKEY + encode(["uint48", "uint8", "bytes"], [0, 0, b"\x00" * 32])).hex()
    with pytest.raises(REVERT_ERRORS):
        guard.functions.validateCall(asset_manager, zk_address, change_pubkey_data).call()

    # A completely unknown selector on the Lighter contract is rejected too.
    random_selector = "0xdeadbeef" + "00" * 32
    with pytest.raises(REVERT_ERRORS):
        guard.functions.validateCall(asset_manager, zk_address, random_selector).call()

    # 5. The same deposit selector against a NON-whitelisted contract address is
    # rejected by the generic call-site / target check (before LighterLib runs).
    other_target = HexAddress(HexStr("0x4444444444444444444444444444444444444444"))
    good_deposit = _calldata(zk_lighter.functions.deposit(safe, asset_index, 0, 1_000 * 10**6))
    with pytest.raises(REVERT_ERRORS):
        guard.functions.validateCall(asset_manager, other_target, good_deposit).call()


def test_guard_lighter_deposit_execution(
    *,
    web3: Web3,
    vault: Contract,
    zk_lighter: Contract,
    usdc: TokenDetails,
    asset_manager: HexAddress,
    safe: HexAddress,
) -> None:
    """End-to-end: approve + deposit execute through SimpleVaultV0.performCall.

    Proves the linked LighterLib works in the live execution path (not just the
    validateCall view) and that USDC actually leaves the vault into Lighter.

    1. Fund the vault with USDC (Anvil storage override).
    2. approve(ZkLighter, amount) via performCall.
    3. deposit(safe, USDC_ASSET_INDEX, routeType=0, amount) via performCall.
    4. Assert the vault's USDC balance dropped to zero.
    """
    zk_address = Web3.to_checksum_address(LIGHTER_L1_CONTRACT)
    asset_index = zk_lighter.functions.USDC_ASSET_INDEX().call()
    amount = 1_000 * 10**6

    # 1. Fund the vault (the performCall msg.sender / fund holder) with USDC
    fund_erc20_on_anvil(web3, usdc.address, vault.address, amount)
    assert usdc.contract.functions.balanceOf(vault.address).call() == amount

    # 2. approve(ZkLighter, amount) through the guard
    target, call_data = encode_simple_vault_transaction(usdc.contract.functions.approve(zk_address, amount))
    assert_transaction_success_with_explanation(web3, vault.functions.performCall(target, call_data).transact({"from": asset_manager}))

    # 3. deposit(safe, USDC_ASSET_INDEX, 0, amount) through the guard
    target, call_data = encode_simple_vault_transaction(zk_lighter.functions.deposit(safe, asset_index, 0, amount))
    assert_transaction_success_with_explanation(web3, vault.functions.performCall(target, call_data).transact({"from": asset_manager}))

    # 4. USDC left the vault into the Lighter L1 contract
    assert usdc.contract.functions.balanceOf(vault.address).call() == 0


def test_guard_lighter_withdraw_account_index_bound_by_protocol(
    *,
    web3: Web3,
    vault: Contract,
    guard: Contract,
    zk_lighter: Contract,
    priority: Contract,
    asset_manager: HexAddress,
) -> None:
    """The L1CoreMessaging protocol — not the guard — binds withdraw to ``msg.sender``.

    ``LighterLib`` deliberately leaves ``withdraw``'s ``_accountIndex``
    unchecked (it is not a fund-egress vector: it only moves funds to the
    account owner's pending balance, and the only L1 egress,
    ``withdrawPendingBalance``, is receiver-checked). The verified ``L1CoreMessaging``
    source backs this: ``withdraw`` sets
    ``masterAccountIndex = validateAndGetAccountIndexFromAddress(msg.sender)`` —
    the withdrawal is bound to the *caller's* master account, never to the
    attacker-supplied ``_accountIndex``.

    This test isolates that exact failure mode (not an incidental revert):

    1. The guard ALLOWS withdraw(foreign_index, USDC, Perps, amount) — only the
       asset index is validated, not the account index.
    2. Executed through ``performCall`` with otherwise-valid arguments
       (``routeType=Perps=0``, nonzero in-cap ``baseAmount``), the call reverts
       with the specific ``L1CoreMessaging_AccountIsNotRegistered()`` custom
       error: the vault is not a registered Lighter account, proving the binding
       is to ``msg.sender`` and a compromised asset manager cannot withdraw a
       foreign account.
    """
    asset_index = zk_lighter.functions.USDC_ASSET_INDEX().call()

    # Otherwise-valid withdraw: routeType=0 is RouteType.Perps, baseAmount=1 is
    # nonzero and within the deposit cap, USDC withdrawals are enabled. The only
    # remaining failure is the msg.sender account binding (checked last).
    withdraw_args = (FOREIGN_ACCOUNT_INDEX, asset_index, 0, 1)

    # 1. The guard permits the call (asset-index check only; account unbound)
    withdraw_data = _calldata(priority.functions.withdraw(*withdraw_args))
    guard.functions.validateCall(asset_manager, priority.address, withdraw_data).call()

    # 2. The protocol reverts with AccountIsNotRegistered — the withdrawal is
    # bound to msg.sender (the vault), not the supplied _accountIndex. The revert
    # may surface at gas estimation (REVERT_ERRORS) or as a failed receipt.
    not_registered_selector = Web3.keccak(text="L1CoreMessaging_AccountIsNotRegistered()")[:4].hex().removeprefix("0x").lower()
    target, call_data = encode_simple_vault_transaction(priority.functions.withdraw(*withdraw_args))
    with pytest.raises((TransactionAssertionError, *REVERT_ERRORS)) as excinfo:
        tx_hash = vault.functions.performCall(target, call_data).transact({"from": asset_manager})
        assert_transaction_success_with_explanation(web3, tx_hash)

    assert not_registered_selector in str(excinfo.value).lower(), f"Expected AccountIsNotRegistered ({not_registered_selector}), got: {excinfo.value}"


def test_guard_lighter_sub_account_withdraw_and_claim(
    *,
    web3: Web3,
    vault: Contract,
    guard: Contract,
    zk_lighter: Contract,
    usdc: TokenDetails,
    owner: HexAddress,
    asset_manager: HexAddress,
    priority: Contract,
) -> None:
    """A vault drains a sub-account with the key-free L1 withdraw path.

    A Lighter sub-account belongs to its owner's master account. Its API key
    may be held by an external trader, so the vault must be able to pull
    capital out of it without that key: the L1 ``withdraw(subAccountIndex)``
    priority request is bound to the caller's master and the proceeds join the
    owner's pending balance. The proof that makes a balance claimable cannot
    run on a fork, so it is forged with the storage fixture; the guard check,
    the protocol call and the claim are real.

    1. Register the vault as a Lighter master account on the fork and allow it as the claim receiver.
    2. Execute ``withdraw(subAccountIndex, USDC, Perps, amount)`` through the guard.
    3. Forge the proof-backed pending balance and wait for it with the public reader.
    4. Claim the pending balance through the guard and check the vault received the USDC.
    """
    asset_index = zk_lighter.functions.USDC_ASSET_INDEX().call()
    master_index = 4242
    sub_account_index = LIGHTER_SUB_ACCOUNT_INDEX_START + 7
    amount = 25 * 10**6

    # 1. Register the vault as a Lighter master account on the fork and allow it as the claim receiver.
    register_lighter_account_on_anvil(web3, vault.address, master_index)
    assert_transaction_success_with_explanation(web3, guard.functions.allowReceiver(vault.address, "Lighter claim receiver").transact({"from": owner}))

    # 2. Execute withdraw(subAccountIndex, USDC, Perps, amount) through the guard.
    target, call_data = encode_simple_vault_transaction(priority.functions.withdraw(sub_account_index, asset_index, 0, amount))
    assert_transaction_success_with_explanation(web3, vault.functions.performCall(target, call_data).transact({"from": asset_manager}))

    # 3. Forge the proof-backed pending balance and wait for it with the public reader.
    assert fetch_lighter_pending_balance(web3, owner=vault.address, usdc=usdc) == 0
    assert credit_lighter_pending_balance_on_anvil(web3, vault.address, amount) == amount
    pending = wait_for_lighter_pending_balance(web3, owner=vault.address, usdc=usdc, minimum=usdc.convert_to_decimals(amount), timeout=5, poll_seconds=1)
    assert pending == usdc.convert_to_decimals(amount)

    # 4. Claim the pending balance through the guard and check the vault received the USDC.
    target, call_data = encode_simple_vault_transaction(zk_lighter.functions.withdrawPendingBalance(vault.address, asset_index, amount))
    assert_transaction_success_with_explanation(web3, vault.functions.performCall(target, call_data).transact({"from": asset_manager}))
    assert usdc.fetch_raw_balance_of(vault.address) == amount
    assert fetch_lighter_pending_balance(web3, owner=vault.address, usdc=usdc) == 0


def test_guard_lighter_routes_post_upgrade_calls(guard: Contract, priority: Contract) -> None:
    """Fresh guards grant withdrawals on the priority contract only."""
    custody = LIGHTER_L1_CONTRACT
    assert priority.address == LIGHTER_L1_CORE_MESSAGING
    assert guard.functions.isAllowedLighter(priority.address).call()
    assert guard.functions.isAllowedApprovalDestination(custody).call()
    assert not guard.functions.isAllowedApprovalDestination(priority.address).call()
    for selector in (LIGHTER_DEPOSIT_SELECTOR, LIGHTER_CLAIM_SELECTOR):
        assert guard.functions.isAllowedCallSite(custody, selector).call()
        assert not guard.functions.isAllowedCallSite(priority.address, selector).call()
    assert guard.functions.isAllowedCallSite(priority.address, LIGHTER_WITHDRAW_SELECTOR).call()
    assert not guard.functions.isAllowedCallSite(custody, LIGHTER_WITHDRAW_SELECTOR).call()
    assert not guard.functions.isAllowedCallSite(priority.address, SEL_CHANGE_PUBKEY).call()


@pytest.fixture(scope="module")
def upgrade_script() -> ModuleType:
    """Load the operator script through the same entry point used by its CLI."""
    script_path = Path(__file__).parents[2] / "scripts" / "lighter" / "prepare-lighter-guard-upgrade.py"
    spec = importlib.util.spec_from_file_location("prepare_lighter_guard_upgrade", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("module_target", [False, True], ids=["standalone-guard", "trading-module"])
def test_prepare_lighter_guard_upgrade(
    *,
    anvil_ethereum_fork: AnvilLaunch,
    lighter_lib: Contract,
    zk_lighter: Contract,
    upgrade_script: ModuleType,
    mocker: MockerFixture,
    module_target: bool,
) -> None:
    """Simulate a legacy update from the Safe and preserve revoked permissions."""
    web3 = Web3(HTTPProvider(anvil_ethereum_fork.json_rpc_url))
    wallet = HotWallet.create_for_testing(web3, eth_amount=10)
    governance = deploy_safe(web3, wallet.account, [wallet.address], 1)
    if module_target:
        custody = deploy_safe(web3, wallet.account, [wallet.address], 1)
        guard = deploy_contract(
            web3,
            "safe-integration/TradingStrategyModuleV0.json",
            web3.eth.accounts[0],
            web3.eth.accounts[0],
            custody.address,
            libraries={**GUARD_LIBRARIES, "LighterLib": lighter_lib.address},
        )
    else:
        vault = deploy_lighter_simple_vault(web3, web3.eth.accounts[0], web3.eth.accounts[1], web3.eth.accounts[0], lighter_lib)
        guard = get_deployed_contract(web3, "guard/GuardV0.json", vault.functions.guard().call())

    funcs = guard.functions
    asset_index = zk_lighter.functions.USDC_ASSET_INDEX().call()
    approve = Web3.keccak(text="approve(address,uint256)")[:4]
    for call in (
        funcs.whitelistLighter(LIGHTER_L1_CONTRACT, LIGHTER_USDC_ETHEREUM, asset_index, "legacy"),
        funcs.removeCallSite(LIGHTER_L1_CONTRACT, LIGHTER_DEPOSIT_SELECTOR, "wind down"),
        funcs.removeApprovalDestination(LIGHTER_L1_CONTRACT, "wind down"),
        funcs.removeCallSite(LIGHTER_USDC_ETHEREUM, approve, "wind down"),
        funcs.removeAsset(LIGHTER_USDC_ETHEREUM, "wind down"),
    ):
        assert_transaction_success_with_explanation(web3, call.transact({"from": web3.eth.accounts[0]}))

    assert_transaction_success_with_explanation(web3, funcs.transferOwnership(governance.address).transact({"from": web3.eth.accounts[0]}))
    if module_target:
        with pytest.raises(ValueError, match="has not enabled"):
            upgrade_script.prepare_upgrade(web3, guard.address, governance.address)
        tx_hash = simulate_safe_execution_anvil(web3, custody.address, custody.contract.functions.enableModule(guard.address))
        assert_transaction_success_with_explanation(web3, tx_hash)
        with pytest.raises(ValueError, match="does not own"):
            upgrade_script.prepare_upgrade(web3, guard.address, custody.address)

    for change, restore, error in (
        (
            funcs.setAnyAssetAllowed(True, "broad policy"),
            funcs.setAnyAssetAllowed(False, "explicit policy"),
            "explicitly allow",
        ),
        (
            funcs.allowApprovalDestination(LIGHTER_L1_CORE_MESSAGING, "unexpected spender"),
            funcs.removeApprovalDestination(LIGHTER_L1_CORE_MESSAGING, "remove spender"),
            "unexpected custody or spender",
        ),
        (
            funcs.multicall(
                [
                    _calldata(funcs.removeCallSite(LIGHTER_L1_CONTRACT, LIGHTER_WITHDRAW_SELECTOR, "disable old")),
                    _calldata(funcs.allowCallSite(LIGHTER_L1_CORE_MESSAGING, LIGHTER_WITHDRAW_SELECTOR, "selector only")),
                ]
            ),
            funcs.multicall(
                [
                    _calldata(funcs.allowCallSite(LIGHTER_L1_CONTRACT, LIGHTER_WITHDRAW_SELECTOR, "restore old")),
                    _calldata(funcs.removeCallSite(LIGHTER_L1_CORE_MESSAGING, LIGHTER_WITHDRAW_SELECTOR, "remove selector")),
                ]
            ),
            "without registering L1CoreMessaging",
        ),
    ):
        assert_transaction_success_with_explanation(web3, simulate_safe_execution_anvil(web3, governance.address, change))
        with pytest.raises(ValueError, match=error):
            upgrade_script.prepare_upgrade(web3, guard.address, governance.address)
        assert_transaction_success_with_explanation(web3, simulate_safe_execution_anvil(web3, governance.address, restore))

    unsafe_call = funcs.multicall([funcs.whitelistLighter(LIGHTER_L1_CORE_MESSAGING, LIGHTER_USDC_ETHEREUM, asset_index, upgrade_script.NOTES)._encode_transaction_data()])
    builder = mocker.patch.object(upgrade_script, "build_lighter_whitelist_call", return_value=(unsafe_call, []))
    with pytest.raises(RuntimeError, match="unexpected operations"):
        upgrade_script.prepare_upgrade(web3, guard.address, governance.address)
    mocker.stop(builder)

    simulation = mocker.patch.object(upgrade_script, "simulate_safe_execution_anvil", side_effect=RuntimeError("simulation failed"))
    with pytest.raises(RuntimeError, match="simulation failed"):
        upgrade_script.prepare_upgrade(web3, guard.address, governance.address)
    mocker.stop(simulation)
    assert funcs.isAllowedCallSite(LIGHTER_L1_CONTRACT, LIGHTER_WITHDRAW_SELECTOR).call()

    payload = upgrade_script.prepare_upgrade(web3, guard.address, governance.address)
    assert payload["chainId"] == 1
    assert payload["from"] == governance.address
    assert payload["to"] == guard.address
    assert payload["operation"] == 0
    assert payload["nonce"] == governance.retrieve_nonce() == 0
    assert payload["value"] == "0"
    assert guard.decode_function_input(payload["data"])[0].fn_name == "multicall"

    assert funcs.isAllowedCallSite(LIGHTER_L1_CORE_MESSAGING, LIGHTER_WITHDRAW_SELECTOR).call()
    assert not funcs.isAllowedCallSite(LIGHTER_L1_CONTRACT, LIGHTER_WITHDRAW_SELECTOR).call()
    assert not funcs.isAllowedCallSite(LIGHTER_L1_CONTRACT, LIGHTER_DEPOSIT_SELECTOR).call()
    assert not funcs.isAllowedApprovalDestination(LIGHTER_L1_CONTRACT).call()
    assert not funcs.isAllowedCallSite(LIGHTER_USDC_ETHEREUM, approve).call()
    assert not funcs.allowedAssets(LIGHTER_USDC_ETHEREUM).call()
    assert funcs.isAllowedCallSite(LIGHTER_USDC_ETHEREUM, Web3.keccak(text="transfer(address,uint256)")[:4]).call()
    assert funcs.isAllowedCallSite(LIGHTER_L1_CONTRACT, LIGHTER_CLAIM_SELECTOR).call()
    assert upgrade_script.prepare_upgrade(web3, guard.address, governance.address) is None

    for enable_old in (True, False):
        if enable_old:
            call = funcs.allowCallSite(LIGHTER_L1_CONTRACT, LIGHTER_WITHDRAW_SELECTOR, "both targets")
        else:
            call = funcs.multicall([funcs.removeCallSite(target, LIGHTER_WITHDRAW_SELECTOR, "neither target")._encode_transaction_data() for target in (LIGHTER_L1_CONTRACT, LIGHTER_L1_CORE_MESSAGING)])
        tx_hash = simulate_safe_execution_anvil(web3, governance.address, call)
        assert_transaction_success_with_explanation(web3, tx_hash)
        with pytest.raises(ValueError, match="Both withdrawal targets"):
            upgrade_script.prepare_upgrade(web3, guard.address, governance.address)
