"""Rehearse the Shift investor lifecycle with real Base contracts."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest
from eth_typing import HexAddress
from hexbytes import HexBytes
from web3 import Web3
from web3.contract import Contract
from web3.contract.contract import ContractFunction
from web3.exceptions import ContractLogicError

from eth_defi.abi import get_deployed_contract
from eth_defi.deploy import deploy_contract, deploy_vault_guard_libraries
from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.lagoon.deployment import setup_guard
from eth_defi.erc_4626.vault_protocol.shift.vault import ShiftVault
from eth_defi.hotwallet import HotWallet
from eth_defi.provider.anvil import AnvilLaunch, fund_erc20_on_anvil, mine, set_balance, unlock_account
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.simple_vault.transact import encode_simple_vault_transaction
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.testing.fork_blocks import BASE_MIDNIGHT_BLOCK
from eth_defi.trace import assert_transaction_success_with_explanation
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.cost_fee import fetch_vault_gas_estimate
from eth_defi.vault.deposit_redeem import AsyncVaultRequestStatus, VaultFlowUnavailable, VaultRequestInvariantViolation, WhitelistingRequired

RPC = os.environ.get("JSON_RPC_BASE")
EXTUSD = "0x4cE3ec1b7B4FFb33A0B70c64a0560A3F341AA2E1"

pytestmark = [
    pytest.mark.skipif(RPC is None, reason="JSON_RPC_BASE needed"),
    pytest.mark.xdist_group("fork:base:midnight"),
]


@pytest.fixture(scope="module")
def fork(anvil_fork_pool: AnvilForkPool) -> AnvilLaunch:
    """Share the canonical Base fork."""
    return anvil_fork_pool.get_launch(RPC, BASE_MIDNIGHT_BLOCK)


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Use a connection to the shared Base fork."""
    return anvil_fork_pool.get_web3(RPC, BASE_MIDNIGHT_BLOCK)


@pytest.fixture(scope="module")
def custody(web3: Web3, fork: AnvilLaunch) -> Iterator[tuple[Contract, HexAddress, ShiftVault]]:
    """Deploy Guard and register the classified Shift descriptor once."""
    with contextmanager(evm_snapshot_revert)(fork):
        governance, sender = web3.eth.accounts[:2]
        vault = create_vault_instance_autodetect(web3, EXTUSD)
        assert isinstance(vault, ShiftVault)
        simple = deploy_contract(web3, "guard/SimpleVaultV0.json", governance, sender, libraries=deploy_vault_guard_libraries(web3, governance))
        _send(web3, simple.functions.initialiseOwnership(governance), governance)
        guard = get_deployed_contract(web3, "guard/GuardV0.json", simple.functions.guard().call())
        setup_guard(
            web3=web3,
            safe=SimpleNamespace(address=simple.address),
            deployer=HotWallet.from_private_key("0x" + "11" * 32),
            owner=governance,
            asset_managers=[sender],
            vault=None,
            module=guard,
            broadcast_func=lambda func: func.transact({"from": governance}),
            erc_4626_vaults=[ERC4626Vault(web3, VaultSpec(8453, EXTUSD))],
            hack_sleep=0,
        )
        yield simple, sender, vault


@pytest.fixture(autouse=True)
def _snapshot(fork: AnvilLaunch, custody: tuple[Contract, HexAddress, ShiftVault]) -> Iterator[None]:
    """Isolate all investor and keeper state changes."""
    yield from evm_snapshot_revert(fork)


def _send(web3: Web3, function: ContractFunction, sender: HexAddress) -> HexBytes:
    """Send and check one local fork transaction."""
    tx_hash = function.transact({"from": sender})
    assert_transaction_success_with_explanation(web3, tx_hash)
    return HexBytes(tx_hash)


def _guarded(web3: Web3, custody: Contract, sender: HexAddress, call: ContractFunction) -> HexBytes:
    """Compare the guarded estimate to the receipt from the same state."""
    fn = custody.functions.performCall(*encode_simple_vault_transaction(call))
    transaction = fn.build_transaction({"from": sender, "gas": 1})
    gas = fetch_vault_gas_estimate(web3, transaction, transaction_gas_cap=16_777_216)
    tx_hash = fn.transact({"from": sender, "gas": gas.gas_limit})
    assert_transaction_success_with_explanation(web3, tx_hash)
    assert 0 < web3.eth.get_transaction_receipt(tx_hash)["gasUsed"] <= gas.estimated_gas < gas.gas_limit
    return tx_hash


def test_shift_guarded_round_trip(web3: Web3, custody: tuple[Contract, HexAddress, ShiftVault]) -> None:
    """Keep the request unfunded, then check share escrow and final payout."""
    simple, sender, vault = custody
    owner = simple.address
    manager = vault.get_deposit_manager()
    token = vault.denomination_token
    amount = 150_000_000
    estimated_shares = manager.estimate_deposit(owner, Decimal(150))
    fund_erc20_on_anvil(web3, token.address, owner, amount)
    _guarded(web3, simple, sender, token.contract.functions.approve(manager.get_deposit_approval_target(), amount))
    request = manager.create_deposit_request(owner, raw_amount=amount)
    request_hash = _guarded(web3, simple, sender, request.funcs[0])
    ticket = request.parse_deposit_transaction([request_hash])
    ticket = manager.reconstruct_deposit_ticket(manager.serialize_deposit_ticket(ticket))
    assert manager.get_deposit_request_status(ticket) is AsyncVaultRequestStatus.pending
    assert token.fetch_raw_balance_of(owner) == amount
    with pytest.raises(VaultFlowUnavailable, match="active deposit"):
        manager.create_deposit_request(owner, raw_amount=amount)

    # Reuse the last historical publication. Only the test impersonates the feed
    # to drive its authorised callback inside the short request window.
    feed = vault.tvl_feed
    last_index = int.from_bytes(web3.eth.get_storage_at(feed.address, 1)) - 1
    assert feed.functions.getTvlEntry(last_index).call() == feed.functions.getLastTvl().call()
    unlock_account(web3, feed.address)
    set_balance(web3, feed.address, 10**18)
    _send(web3, vault.shift_contract.functions.allowDeposit(owner, last_index), feed.address)
    claim_hash = _guarded(web3, simple, sender, manager.finish_deposit(ticket))
    deposit = manager.analyse_deposit(claim_hash, ticket)
    assert deposit.denomination_amount == Decimal(150)
    assert deposit.share_count == pytest.approx(estimated_shares, rel=Decimal("0.000001"))
    with pytest.raises(VaultRequestInvariantViolation):
        manager.analyse_deposit(claim_hash, replace(ticket, expiry=ticket.expiry + 1))
    assert manager.get_deposit_request_status(ticket) is AsyncVaultRequestStatus.none
    assert token.fetch_raw_balance_of(owner) == 0
    shares = vault.share_token.fetch_raw_balance_of(owner)
    assert shares == 146_071_086_583_769_258_267
    assert vault.share_token.convert_to_raw(deposit.share_count) == shares

    request = manager.create_redemption_request(owner, raw_shares=shares)
    request_hash = _guarded(web3, simple, sender, request.funcs[0])
    ticket = request.parse_redeem_transaction([request_hash])
    ticket = manager.reconstruct_redemption_ticket(manager.serialize_redemption_ticket(ticket))
    assert manager.get_redemption_request_status(ticket) is AsyncVaultRequestStatus.pending
    assert vault.share_token.fetch_raw_balance_of(owner) == 0
    assert token.fetch_raw_balance_of(owner) == 0
    assert manager.reclaim_withdrawal(ticket) is None

    # Supply the batch shortfall on Anvil to model assets the operator
    # must unwind offchain. This proves claim mechanics, not liquidity.
    executor = vault.shift_contract.functions.executor().call()
    unlock_account(web3, executor)
    set_balance(web3, executor, 10**18)
    functions = vault.shift_contract.functions
    _send(web3, functions.processWithdraw(), executor)
    assert manager.fetch_pending_redemption_value(ticket) == manager.estimate_redeem(owner, vault.share_token.convert_to_decimals(shares))
    rate = functions.getSharePrice().call()
    batch_shares = functions.getBatchWithdrawAmount().call({"from": executor})
    payout = batch_shares * rate // 10**18
    assert token.fetch_raw_balance_of(executor) < payout
    fund_erc20_on_anvil(web3, token.address, executor, payout)
    _send(web3, token.contract.functions.approve(vault.address, payout), executor)
    _send(web3, functions.resolveWithdraw(payout, rate), executor)
    assert manager.get_redemption_request_status(ticket) is AsyncVaultRequestStatus.pending
    owed = manager.fetch_pending_redemption_value(ticket)
    assert owed == Decimal("149.999960")
    mine(web3, timestamp=ticket.unlock_at)
    assert manager.get_redemption_request_status(ticket) is AsyncVaultRequestStatus.claimable
    claim_hash = _guarded(web3, simple, sender, manager.finish_redemption(ticket))
    redemption = manager.analyse_redemption(claim_hash, ticket)
    assert redemption.denomination_amount == owed == Decimal("149.999960")
    with pytest.raises(VaultRequestInvariantViolation):
        manager.analyse_redemption(claim_hash, replace(ticket, batch=ticket.batch + 1))
    assert token.fetch_raw_balance_of(owner) == vault.denomination_token.convert_to_raw(owed)
    assert manager.get_redemption_request_status(ticket) is AsyncVaultRequestStatus.none


def test_shift_expiry_and_guard_policy(web3: Web3, custody: tuple[Contract, HexAddress, ShiftVault], monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject the operator selector and allow an unfunded request to expire."""
    simple, sender, vault = custody
    manager = vault.get_deposit_manager()
    with pytest.raises(VaultFlowUnavailable, match="below the minimum"):
        manager.create_deposit_request(simple.address, raw_amount=149_999_999, check_enough_token=False)
    other = get_deployed_contract(web3, "shift/ShiftVault.json", "0xaf69Bf9ea9E0166498c0502aF5B5945980Ed1E0E")
    with pytest.raises((ContractLogicError, ExtraValueError), match="Target not allowed"):
        simple.functions.performCall(*encode_simple_vault_transaction(other.functions.reqDeposit())).call({"from": sender})
    with pytest.raises((ContractLogicError, ExtraValueError), match="Selector not allowed"):
        simple.functions.performCall(*encode_simple_vault_transaction(vault.shift_contract.functions.processWithdraw())).call({"from": sender})
    with pytest.raises((ContractLogicError, ExtraValueError), match="Selector not allowed"):
        simple.functions.performCall(*encode_simple_vault_transaction(vault.shift_contract.functions.cancelWithdraw())).call({"from": sender})
    with pytest.raises((ContractLogicError, ExtraValueError), match="Approve address not allowed"):
        approval = vault.denomination_token.contract.functions.approve(web3.eth.accounts[3], 150_000_000)
        simple.functions.performCall(*encode_simple_vault_transaction(approval)).call({"from": sender})
    request = manager.create_deposit_request(simple.address, raw_amount=150_000_000, check_enough_token=False)
    target, calldata = encode_simple_vault_transaction(request.funcs[0])
    with pytest.raises((ContractLogicError, ExtraValueError), match="Invalid Shift payload"):
        simple.functions.performCall(target, calldata + "00").call({"from": sender})
    with pytest.raises(VaultFlowUnavailable, match="routes tokens to the caller only"):
        manager.create_deposit_request(simple.address, to=sender, raw_amount=150_000_000)
    with pytest.raises(VaultFlowUnavailable, match="routes tokens to the caller only"):
        manager.create_redemption_request(simple.address, to=sender, raw_shares=1)
    guarded = simple.functions.performCall(*encode_simple_vault_transaction(request.funcs[0]))
    transaction = guarded.build_transaction({"from": sender, "gas": 1})
    with pytest.raises(ValueError, match="exceeds the transaction cap"):
        fetch_vault_gas_estimate(web3, transaction, transaction_gas_cap=21_000)
    tx_hash = _guarded(web3, simple, sender, request.funcs[0])
    ticket = request.parse_deposit_transaction([tx_hash])
    feed = vault.tvl_feed
    unlock_account(web3, feed.address)
    set_balance(web3, feed.address, 10**18)
    _send(web3, vault.shift_contract.functions.allowDeposit(simple.address, 0), feed.address)
    assert manager.get_deposit_request_status(ticket) is AsyncVaultRequestStatus.claimable
    with pytest.raises(VaultFlowUnavailable, match="valuation is stale"):
        manager.finish_deposit(ticket)
    mine(web3, timestamp=ticket.expiry + 1)
    assert manager.get_deposit_request_status(ticket) is AsyncVaultRequestStatus.none
    with pytest.raises(VaultFlowUnavailable, match="has expired"):
        manager.finish_deposit(ticket)
    assert vault.denomination_token.fetch_raw_balance_of(simple.address) == 0
    assert manager.can_create_deposit_request(simple.address)

    # Enable the policy in preflight while reading the real onchain membership.
    monkeypatch.setattr(vault, "is_whitelisted_deposit", lambda: True)
    assert not vault.is_account_whitelisted(simple.address)
    with pytest.raises(WhitelistingRequired) as deposit_error:
        manager.create_deposit_request(simple.address, raw_amount=150_000_000)
    assert deposit_error.value.direction == "deposit"
    with pytest.raises(WhitelistingRequired) as redeem_error:
        manager.create_redemption_request(simple.address, raw_shares=1)
    assert redeem_error.value.direction == "redeem"


def test_shift_deposits_with_same_expiry(web3: Web3, custody: tuple[Contract, HexAddress, ShiftVault]) -> None:
    """Reconcile successive intents within and across blocks sharing a timestamp."""
    simple, sender, vault = custody
    owner = simple.address
    manager = vault.get_deposit_manager()
    token = vault.denomination_token
    amount = 150_000_000
    fund_erc20_on_anvil(web3, token.address, owner, 4 * amount)
    _guarded(web3, simple, sender, token.contract.functions.approve(vault.address, 4 * amount))
    request = manager.create_deposit_request(owner, raw_amount=amount)
    feed = vault.tvl_feed
    index = int.from_bytes(web3.eth.get_storage_at(feed.address, 1)) - 1
    unlock_account(web3, feed.address)
    set_balance(web3, feed.address, 10**18)
    request_call = simple.functions.performCall(*encode_simple_vault_transaction(request.funcs[0]))
    claim_call = simple.functions.performCall(*encode_simple_vault_transaction(vault.shift_contract.functions.deposit(amount)))
    approval_call = vault.shift_contract.functions.allowDeposit(owner, index)
    # Equal transaction priority preserves the submission order across actors.
    tx_params = {"gas": 500_000, "gasPrice": web3.eth.gas_price}
    pairs = []
    web3.provider.make_request("evm_setAutomine", [False])
    try:
        for _ in range(2):
            request_hash = request_call.transact({"from": sender, **tx_params})
            approval_hash = approval_call.transact({"from": feed.address, **tx_params})
            claim_hash = claim_call.transact({"from": sender, **tx_params})
            pairs.append((request_hash, approval_hash, claim_hash))
        deferred_request_hash = request_call.transact({"from": sender, **tx_params})
        deferred_approval_hash = approval_call.transact({"from": feed.address, **tx_params})
        mine(web3)
    finally:
        web3.provider.make_request("evm_setAutomine", [True])

    for tx_hash in (*pairs[0], *pairs[1], deferred_request_hash, deferred_approval_hash):
        receipt = web3.eth.get_transaction_receipt(tx_hash)
        assert receipt["blockNumber"] == web3.eth.block_number
        assert receipt["status"] == 1
    first, second = [request.parse_deposit_transaction([request_hash]) for request_hash, _, _ in pairs]
    assert first.expiry == second.expiry
    for ticket, (_, _, claim_hash) in zip((first, second), pairs, strict=True):
        assert manager.analyse_deposit(claim_hash, ticket).denomination_amount == Decimal(150)
    with pytest.raises(VaultRequestInvariantViolation):
        manager.analyse_deposit(pairs[1][2], first)
    deferred = request.parse_deposit_transaction([deferred_request_hash])
    assert deferred.expiry == second.expiry
    with pytest.raises(VaultRequestInvariantViolation):
        manager.get_deposit_request_status(second)
    deferred_claim = simple.functions.performCall(*encode_simple_vault_transaction(manager.finish_deposit(deferred)))
    request_timestamp = web3.eth.get_block(deferred.block_number)["timestamp"]
    web3.provider.make_request("evm_setAutomine", [False])
    try:
        deferred_claim_hash = deferred_claim.transact({"from": sender, **tx_params})
        replacement_request_hash = request_call.transact({"from": sender, **tx_params})
        replacement_approval_hash = approval_call.transact({"from": feed.address, **tx_params})
        mine(web3, timestamp=request_timestamp)
    finally:
        web3.provider.make_request("evm_setAutomine", [True])

    block = web3.eth.get_block("latest")
    assert block["number"] == deferred.block_number + 1
    assert block["timestamp"] == request_timestamp
    assert web3.eth.get_transaction_receipt(replacement_approval_hash)["status"] == 1
    assert manager.analyse_deposit(deferred_claim_hash, deferred).denomination_amount == Decimal(150)
    with pytest.raises(VaultRequestInvariantViolation):
        manager.analyse_deposit(deferred_claim_hash, second)
    replacement = request.parse_deposit_transaction([replacement_request_hash])
    assert replacement.expiry == deferred.expiry
    with pytest.raises(VaultRequestInvariantViolation):
        manager.get_deposit_request_status(deferred)
    replacement_claim_hash = _guarded(web3, simple, sender, manager.finish_deposit(replacement))
    assert manager.analyse_deposit(replacement_claim_hash, replacement).denomination_amount == Decimal(150)
    with pytest.raises(VaultRequestInvariantViolation):
        manager.analyse_deposit(replacement_claim_hash, deferred)
    assert token.fetch_raw_balance_of(owner) == 0
