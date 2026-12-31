"""Read Atoma proxy versions and reconcile historical withdrawal evidence.

The Arbitrum fork and archive RPC cases check which implementation was
active on each reviewed deployment. The upgrade-block case exercises
the ambiguity that arises when a block contains a proxy upgrade and a
receipt must be decoded with the correct ABI.

The Hypersync case follows an indexed request to its claim and checks the
fee against the transfers in that receipt. The guarded transaction lifecycle
for both proxies is covered in :file:`tests/guard/test_guard_atoma.py`.
"""

import os
from decimal import Decimal

import pytest
from eth_typing import HexAddress
from web3 import Web3

from eth_defi.abi import get_topic_signature_from_event
from eth_defi.erc_4626.vault_protocol.atoma.deposit_redeem import AtomaFlowAnalysis
from eth_defi.erc_4626.vault_protocol.atoma.vault import ATOMA_FEE_SPLIT_IMPLEMENTATION, ATOMA_IMPLEMENTATION, ATOMA_LEGACY_IMPLEMENTATION, ATOMA_OPERATOR_CAPITAL_IMPLEMENTATION, ATOMA_VAULT_2_ADDRESS, ATOMA_VAULT_ADDRESS, AtomaVault
from eth_defi.hypersync.utils import configure_hypersync_from_env
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import ARBITRUM_MIDNIGHT_BLOCK, ATOMA_LIFECYCLE_FORK_BLOCK
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.deposit_redeem import AsyncVaultRequestStatus, VaultFlowUnavailable
from eth_defi.vault.flow_events import fetch_vault_flow_logs_hypersync

JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")
pytestmark = pytest.mark.skipif(JSON_RPC_ARBITRUM is None, reason="JSON_RPC_ARBITRUM required")


@pytest.mark.xdist_group("fork:arbitrum:midnight")
@pytest.mark.parametrize("address", [ATOMA_VAULT_2_ADDRESS])
def test_atoma_legacy_readers(anvil_fork_pool: AnvilForkPool, address: HexAddress) -> None:
    """The canonical historical fork binds the legacy ABI but refuses execution."""
    w = anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, ARBITRUM_MIDNIGHT_BLOCK)
    vault = AtomaVault(w, VaultSpec(42161, address))
    contract, implementation = vault.fetch_receipt_contract(ARBITRUM_MIDNIGHT_BLOCK)
    assert implementation == ATOMA_LEGACY_IMPLEMENTATION
    assert contract.functions.MIN_DEPOSIT().call() == 100_000_000
    assert vault.share_token.decimals == 12
    manager = vault.get_deposit_manager()
    minimum = manager.get_min_deposit()
    assert isinstance(minimum, Decimal)
    assert minimum == Decimal("100")
    with pytest.raises(VaultFlowUnavailable, match="Unreviewed"):
        manager.create_deposit_request(w.eth.accounts[1], amount=Decimal(100))


@pytest.fixture(scope="module")
def archive_web3() -> Web3:
    """Share one read-only Arbitrum archive connection across version checks."""
    w = create_multi_provider_web3(JSON_RPC_ARBITRUM)
    assert w.eth.chain_id == 42161
    return w


@pytest.mark.parametrize(
    "address,block,implementation",
    [
        pytest.param(ATOMA_VAULT_ADDRESS, 519_150_162, ATOMA_IMPLEMENTATION, id="initial"),
        pytest.param(ATOMA_VAULT_ADDRESS, 519_510_080, ATOMA_FEE_SPLIT_IMPLEMENTATION, id="index-upgrade-block"),
        pytest.param(ATOMA_VAULT_2_ADDRESS, 519_510_080, ATOMA_FEE_SPLIT_IMPLEMENTATION, id="rwa-upgrade-block"),
        pytest.param(ATOMA_VAULT_ADDRESS, 520_900_000, ATOMA_FEE_SPLIT_IMPLEMENTATION, id="fee-split"),
        pytest.param(ATOMA_VAULT_ADDRESS, ATOMA_LIFECYCLE_FORK_BLOCK, ATOMA_OPERATOR_CAPITAL_IMPLEMENTATION, id="operator-capital"),
    ],
)
def test_atoma_live_rpc(archive_web3: Web3, address: HexAddress, block: int, implementation: str) -> None:
    """Read each reviewed version and check the ambiguous block on both proxies."""
    vault = AtomaVault(archive_web3, VaultSpec(42161, address))
    assert vault.fetch_implementation(block) == implementation
    assert vault.check_execution_version(block) == implementation
    assert vault.fetch_minimum_deposit(block) == Decimal(100)
    assert vault.vault_contract.functions.epochDuration().call(block_identifier=block) == 259_200
    assert vault.vault_contract.functions.maxRedeem(vault.address).call(block_identifier=block) == 0
    if block == 519_510_080:
        # The production upgrade block itself is ambiguous for receipt decoding.
        with pytest.raises(ValueError, match="changed within its block"):
            vault.fetch_receipt_contract(block)
    else:
        assert vault.fetch_receipt_contract(block)[1] == implementation


@pytest.mark.skipif(not os.environ.get("HYPERSYNC_API_KEY"), reason="HYPERSYNC_API_KEY required for real indexed requests")
# 2026-12-03: CI run 47131336002 exhausted the shared Hypersync quota. Attempt 2 and the focused local test passed.
@pytest.mark.hypersync_retry
def test_atoma_live_request_and_claim_discovery() -> None:
    """Bounded real indexed reads recover request evidence and a completed claim."""
    w = create_multi_provider_web3(JSON_RPC_ARBITRUM)
    vault = AtomaVault(w, VaultSpec(42161, "0xcc56410e1a136af0eceb7241c6ae394f4d8b581c"))
    manager = vault.get_deposit_manager()
    client = configure_hypersync_from_env(w).hypersync_client
    flows = list(manager.fetch_vault_flow_events(client, 486_733_515, 486_733_515))
    assert len(flows) == 1
    flow = flows[0]
    assert flow.status is AsyncVaultRequestStatus.pending
    filtered = list(manager.fetch_vault_flow_events(client, 486_733_515, 486_733_515, owner=flow.owner, settlement_epoch=flow.request_id))
    assert filtered == flows
    claims = fetch_vault_flow_logs_hypersync(hypersync_client=client, vault_address=vault.address, topic0_list=[get_topic_signature_from_event(vault.vault_contract.events.WithdrawalClaimed)], start_block=492_170_597, end_block=492_170_597)
    assert len(claims) == 1
    claim = claims[0]
    ticket = manager.reconstruct_redemption_ticket(flow.ticket_data)
    assert not ticket.reconciliation_required
    assert claim.topics[1][-40:].lower() == ticket.owner[2:].lower()
    assert int(claim.topics[2], 16) == ticket.settlement_epoch
    result = manager.analyse_redemption(claim.transaction_hash, ticket)
    assert isinstance(result, AtomaFlowAnalysis)
    assert result.denomination_amount == Decimal("507.202587")
    assert result.withdrawal_fee == Decimal("2.548756")
    receipt = w.eth.get_transaction_receipt(claim.transaction_hash)
    operator = vault.vault_contract.functions.operator().call(block_identifier=492_170_597)
    transfers = manager._receipt_events(vault.denomination_token.contract.events.Transfer, receipt)
    assert any(t["args"]["from"].lower() == vault.address.lower() and t["args"]["to"].lower() == operator.lower() and t["args"]["value"] == 2_548_756 for t in transfers)
    assert manager.fetch_completed_redemption_tx_hash(ticket) == result.tx_hash
