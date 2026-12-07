"""Measure complete investor routes against deployed vaults at fixed fork blocks.

Each round trip goes through :meth:`~eth_defi.vault.cost_simulation.VaultCostSimulator.simulate`.
Its assertions follow the assets from the original deposit through minted
shares to the redemption payout. Checking the ordered receipts catches
missing approvals, extra claims and operator transactions charged to the
investor. Restoring the original block makes the fork reusable by another
case.

The gas-market and balance-slot tests vary provider responses separately.
These cases distinguish a usable gas measurement with an unavailable price
from an RPC fault that calls for a new fork.
"""

import datetime
import os
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from eth_typing import HexAddress
from hexbytes import HexBytes
from requests.exceptions import ConnectionError as RequestsConnectionError
from web3 import HTTPProvider, Web3
from web3.exceptions import ContractCustomError, Web3RPCError

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.atoma.vault import ATOMA_VAULT_ADDRESS
from eth_defi.gas import BlockType
from eth_defi.hyperliquid.block import HYPEREVM_BIG_BLOCK_GAS_LIMIT, HYPEREVM_FAST_BLOCK_GAS_LIMIT
from eth_defi.provider import anvil
from eth_defi.provider.anvil import make_anvil_custom_rpc_request
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import ACCOUNTABLE_VECTIS_FORK_BLOCK, ARBITRUM_MIDNIGHT_BLOCK, ATOMA_LIFECYCLE_FORK_BLOCK, BASE_MIDNIGHT_BLOCK, D2_HYPE_FUNDING_FORK_BLOCK, EMBER_QUEUED_DEPOSIT_FORK_BLOCK, ETHEREUM_MIDNIGHT_BLOCK
from eth_defi.vault import cost_simulation
from eth_defi.vault.cost_simulation import VaultCostCandidate, VaultCostObservation, VaultCostSimulator, VaultCostStatus, classify_vault_cost_error
from eth_defi.vault.cost_worker import observation_json
from eth_defi.vault.deposit_redeem import UnsupportedVaultSimulation, VaultFlowUnavailable, WhitelistingRequired


@pytest.mark.parametrize(
    "protocol,env_var,chain,block,address,features,amount,expected_exit,expected_raw_amounts",
    [
        # The canonical Arbitrum block cannot execute an Atoma deposit. Reuse
        # the guarded lifecycle fixture’s block to cover its epoch settlement.
        pytest.param("atoma", "JSON_RPC_ARBITRUM", 42161, ATOMA_LIFECYCLE_FORK_BLOCK, ATOMA_VAULT_ADDRESS, (ERC4626Feature.atoma_like.value,), 100, ("requestWithdrawal", "claimWithdrawal"), ("88518128204485", "99500000"), marks=pytest.mark.xdist_group(f"fork:arbitrum:atoma:{ATOMA_LIFECYCLE_FORK_BLOCK}:vault-cost"), id="atoma-index"),
        # HYPE++ requires the sender to retain over one USDC for the redeem call.
        pytest.param("d2-finance", "JSON_RPC_ARBITRUM", 42161, D2_HYPE_FUNDING_FORK_BLOCK, "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004", (ERC4626Feature.d2_like.value,), 100, ("redeem",), ("65125030", "99999998"), marks=pytest.mark.xdist_group(f"fork:arbitrum:d2:{D2_HYPE_FUNDING_FORK_BLOCK}:vault-cost"), id="d2-hype"),
        pytest.param("morpho", "JSON_RPC_ARBITRUM", 42161, ARBITRUM_MIDNIGHT_BLOCK, "0x7e97fa6893871a2751b5fe961978dccb2c201e65", (ERC4626Feature.euler_earn_like.value, ERC4626Feature.morpho_like.value), 100, ("redeem",), ("96161247948712442025", "100000000"), marks=pytest.mark.xdist_group("fork:arbitrum:midnight:vault-cost"), id="morpho-v1"),
        pytest.param("morpho", "JSON_RPC_ARBITRUM", 42161, ARBITRUM_MIDNIGHT_BLOCK, "0xbeeff1d5de8f79ff37a151681100b039661da518", (ERC4626Feature.morpho_v2_like.value,), 100, ("redeem",), ("97874894337069012473", "100000000"), marks=pytest.mark.xdist_group("fork:arbitrum:midnight:vault-cost"), id="morpho-v2"),
        pytest.param("ipor-fusion", "JSON_RPC_BASE", 8453, BASE_MIDNIGHT_BLOCK, "0x45aa96f0b3188d47a1dafdbefce1db6b37f58216", (ERC4626Feature.ipor_like.value,), 100, ("redeem",), ("9120244337", "99999999"), marks=pytest.mark.xdist_group("fork:base:midnight:vault-cost")),
        pytest.param("accountable", "JSON_RPC_ETHEREUM", 1, ETHEREUM_MIDNIGHT_BLOCK, "0x2b5895b716311a1eac8f93fb88c56af9ec8c1a69", (ERC4626Feature.accountable_like.value,), 100, ("requestRedeem", "redeem"), ("99519038", "99999998"), marks=pytest.mark.xdist_group("fork:ethereum:midnight:vault-cost")),
        # Default deposits mint fewer than the strategy's 100-share minimum.
        pytest.param("accountable", "JSON_RPC_ETHEREUM", 1, ACCOUNTABLE_VECTIS_FORK_BLOCK, "0x05ed3da1deeaaa57c8e09986e95ac271572dcf89", (ERC4626Feature.accountable_like.value,), 100, ("requestRedeem", "redeem"), ("100000001", "104713695"), marks=pytest.mark.xdist_group(f"fork:ethereum:accountable:{ACCOUNTABLE_VECTIS_FORK_BLOCK}:vault-cost"), id="accountable-vectis"),
        pytest.param("ember", "JSON_RPC_ETHEREUM", 1, ETHEREUM_MIDNIGHT_BLOCK, "0xf3190a3ecc109f88e7947b849b281918c798a0c4", (ERC4626Feature.ember_like.value,), 100, ("approve", "redeemShares"), ("95075692", "99999999"), marks=pytest.mark.xdist_group("fork:ethereum:midnight:vault-cost")),
        # Both reviewed deposit queues were configured after the canonical fork block.
        pytest.param("ember", "JSON_RPC_ETHEREUM", 1, EMBER_QUEUED_DEPOSIT_FORK_BLOCK, "0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26", (ERC4626Feature.ember_like.value,), 100, ("approve", "redeemShares"), ("96687580", "99999999"), marks=pytest.mark.xdist_group(f"fork:ethereum:ember:{EMBER_QUEUED_DEPOSIT_FORK_BLOCK}:vault-cost"), id="ember-tulipaprwa-queue"),
        pytest.param("ember", "JSON_RPC_ETHEREUM", 1, EMBER_QUEUED_DEPOSIT_FORK_BLOCK, "0xbfda6fb6e61bdeb2a2ce3befebbd4939d0d828aa", (ERC4626Feature.ember_like.value,), 100, ("approve", "redeemShares"), ("98340615", "99999999"), marks=pytest.mark.xdist_group(f"fork:ethereum:ember:{EMBER_QUEUED_DEPOSIT_FORK_BLOCK}:vault-cost"), id="ember-enigma-queue"),
        pytest.param("yo", "JSON_RPC_ETHEREUM", 1, ETHEREUM_MIDNIGHT_BLOCK, "0x0000000f2eb9f69274678c76222b35eec7588a65", (ERC4626Feature.yo_like.value,), 100, ("redeem",), ("94612212", "99998999"), marks=pytest.mark.xdist_group("fork:ethereum:midnight:vault-cost")),
        pytest.param("lagoon-finance", "JSON_RPC_ETHEREUM", 1, ETHEREUM_MIDNIGHT_BLOCK, "0x03d1ec0d01b659b89a87eabb56e4af5cb6e14bfc", (ERC4626Feature.erc_7540_like.value, ERC4626Feature.erc_7575_like.value, ERC4626Feature.lagoon_like.value), 100, ("requestRedeem", "redeem"), ("86854846633313869360", "99999982"), marks=pytest.mark.xdist_group("fork:ethereum:midnight:vault-cost")),
        pytest.param("upshift", "JSON_RPC_ETHEREUM", 1, ETHEREUM_MIDNIGHT_BLOCK, "0x80e1048ede66ec4c364b4f22c8768fc657ff6a42", (ERC4626Feature.upshift_like.value,), 10, ("requestRedeem",), ("9463784", "9999999"), marks=pytest.mark.xdist_group("fork:ethereum:midnight:vault-cost")),
        pytest.param("upshift", "JSON_RPC_ETHEREUM", 1, ETHEREUM_MIDNIGHT_BLOCK, "0x74ad2f789ed583dbd141bbdafc673fe1f033718b", (ERC4626Feature.upshift_like.value, ERC4626Feature.upshift_multi_asset_like.value), 10, ("approve", "requestRedeem", "claim"), ("9696832", "9999999"), marks=pytest.mark.xdist_group("fork:ethereum:midnight:vault-cost")),
    ],
)
def test_measure_investor_round_trip(
    anvil_fork_pool: AnvilForkPool,
    request: pytest.FixtureRequest,
    protocol: str,
    env_var: str,
    chain: int,
    block: int,
    address: HexAddress,
    features: tuple[str, ...],
    amount: int,
    expected_exit: tuple[str, ...],
    expected_raw_amounts: tuple[str, str],
) -> None:
    """A round trip must pay the investor through the expected calls and restore the original fork block."""
    upstream = os.environ.get(env_var)
    if not upstream:
        pytest.skip(f"{env_var} required")
    # Guard fixtures deploy contracts on their pooled forks. Keep the original
    # block and timestamp here so balance assertions start from reviewed state.
    group = request.node.get_closest_marker("xdist_group")
    assert group is not None
    launch = anvil_fork_pool.get_launch(upstream, block, isolation_group=group.args[0])
    web3 = Web3(HTTPProvider(launch.json_rpc_url, request_kwargs={"timeout": 30}))
    price = web3.eth.get_block("latest").get("baseFeePerGas")
    simulator = VaultCostSimulator(web3, price)
    candidate = VaultCostCandidate(chain, address, protocol, features)
    # Time-dependent share prices can change by a raw unit between
    # approval and deposit. Keep the fixture's mined times reproducible.
    make_anvil_custom_rpc_request(web3, "anvil_setBlockTimestampInterval", [1])
    try:
        measured = simulator.simulate(candidate, amount=Decimal(amount))
    finally:
        make_anvil_custom_rpc_request(web3, "anvil_removeBlockTimestampInterval")
    assert simulator.usable
    assert web3.eth.block_number == block
    assert measured["entry"].status == "success", measured["entry"]
    assert measured["exit"].status == "success", measured["exit"]
    if protocol == "lagoon-finance":
        assert tuple(step.action for step in measured["entry"].steps) == ("approve", "requestDeposit", "deposit")
    else:
        assert tuple(step.action for step in measured["entry"].steps) == ("approve", "deposit")
    queued_ember = protocol == "ember" and block == EMBER_QUEUED_DEPOSIT_FORK_BLOCK
    if protocol == "lagoon-finance" or queued_ember:
        for observation in measured.values():
            assert observation.settlement and observation.settlement["transaction_hashes"]
            assert not ({step.transaction_hash for step in observation.steps} & set(observation.settlement["transaction_hashes"]))
    elif protocol == "ember":
        assert measured["entry"].settlement is None
    assert tuple(step.action for step in measured["exit"].steps) == expected_exit
    assert measured["entry"].output_raw == measured["exit"].input_raw
    assert (measured["entry"].output_raw, measured["exit"].output_raw) == expected_raw_amounts
    if ERC4626Feature.upshift_multi_asset_like.value in features:
        batch = simulator.simulate(candidate, ("exit",), amount=Decimal(amount), batch_payout=True)["exit"]
        assert batch.status == "success", batch
        assert tuple(step.action for step in batch.steps) == ("approve", "requestRedeem")
        assert batch.output_raw == measured["exit"].output_raw
        assert len(batch.settlement["transaction_hashes"]) == 1
        assert batch.route == "third_party_batch"
    for direction, result in measured.items():
        exported = observation_json(result, chain)
        assert exported["direction"] == direction
        assert exported["fork_block"] == block
        assert exported["totals"][0]["gas_used"] == sum(step.gas_used for step in result.steps)


@pytest.mark.parametrize("price_available", [True, False])
def test_hyperevm_fork_prices_the_small_block_market(monkeypatch: pytest.MonkeyPatch, price_available: bool) -> None:
    header = {"number": 45, "hash": HexBytes("0x12"), "gasLimit": HYPEREVM_BIG_BLOCK_GAS_LIMIT, "baseFeePerGas": 8}
    upstream = Mock()
    upstream.eth.chain_id = 999
    upstream.eth.block_number = header["number"]
    upstream.eth.get_block.return_value = header
    fork = Mock(provider=HTTPProvider("http://localhost:8545"))
    fork.eth.chain_id = 999
    fork.eth.accounts = ["0x" + "12" * 20]
    fork.eth.get_block.return_value = header
    fork.eth.wait_for_transaction_receipt.return_value = {"status": 1, "gasUsed": 200_000}
    rpc = Mock(json_rpc_url="http://localhost:8545")
    monkeypatch.setattr(cost_simulation, "fork_network_anvil", Mock(return_value=rpc))
    monkeypatch.setattr(cost_simulation, "create_multi_provider_web3", Mock(return_value=upstream))
    monkeypatch.setattr(cost_simulation, "install_chain_middleware", Mock())
    monkeypatch.setattr(cost_simulation, "Web3", Mock(return_value=fork))
    monkeypatch.setattr(cost_simulation, "is_anvil", Mock(return_value=True))
    quote = Mock(return_value=SimpleNamespace(base_fee=20, max_priority_fee_per_gas=2))
    if not price_available:
        quote.side_effect = RequestsConnectionError("Live quote missing")
    monkeypatch.setattr(cost_simulation, "estimate_gas_price", quote)

    with VaultCostSimulator.fork("http://localhost:8545", 999) as simulator:
        assert simulator.gas_price_basis == "hyperevm_small_block_reference"
        quote.assert_called_once_with(upstream, chain_id=999, block_type=BlockType.small)
        step = Mock(fn_name="approve")
        step.transact.return_value = HexBytes("0x21")
        observation = VaultCostObservation("entry", "direct_investor", "2026-12-05T00:00:00Z", 45, "0x12")
        for gas_limit in (HYPEREVM_FAST_BLOCK_GAS_LIMIT, HYPEREVM_FAST_BLOCK_GAS_LIMIT + 1):
            fork.eth.get_transaction.return_value = {"gas": gas_limit}
            simulator._send(step, observation)
        normal, oversized = observation.steps
        assert normal.gas_price_wei == ("22" if price_available else None)
        assert oversized.gas_price_wei is None
        assert normal.gas_used == oversized.gas_used == 200_000
        assert normal.fee_asset == oversized.fee_asset == "HYPE"
        assert normal.gas_cost_raw is oversized.gas_cost_raw is None


def test_anvil_balance_slot_probe_restores_snapshot_on_rpc_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Surface a write failure so funding can discard the unhealthy fork."""
    web3 = Mock()
    web3.provider.make_request.return_value = {"error": {"message": "Anvil storage write failed"}}
    monkeypatch.setattr(anvil, "snapshot", Mock(return_value=1))
    revert = Mock(return_value=True)
    monkeypatch.setattr(anvil, "revert", revert)

    with pytest.raises(anvil.RPCRequestError, match="storage write failed"):
        anvil.find_erc20_balance_slot(web3, "0x" + "12" * 20, "0x" + "34" * 20)
    revert.assert_called_once_with(web3, 1)


@pytest.mark.parametrize(
    "error,status,reason",
    [
        (ContractCustomError("0x8d66bceb", data="0x8d66bceb"), VaultCostStatus.unknown_smart_contract_error, "0x8d66bceb"),
        (ContractCustomError("0x068ca9d8", data="0x068ca9d8"), VaultCostStatus.vault_permissioned, "access manager denied"),
        (ContractCustomError("0xded0652d", data="0xded0652d"), VaultCostStatus.vault_closed, "caps are exhausted"),
        (Web3RPCError("intrinsic gas too high -- tx.gas_limit > env.block.gas_limit"), VaultCostStatus.unknown_infrastructure_error, "fork's block gas limit"),
        (VaultFlowUnavailable("Deposits are paused.", preflight_result="deposit_paused"), VaultCostStatus.vault_paused, "paused"),
        (VaultFlowUnavailable("The deposit has closed.", preflight_result="deposit_closed", decoded_error="ContractCustomError"), VaultCostStatus.vault_closed, "has closed"),
        (VaultFlowUnavailable("The simulated owner cannot send shares.", preflight_result="redemption_call_reverted", decoded_error="CannotSendShares"), VaultCostStatus.vault_permissioned, "cannot send shares"),
        (WhitelistingRequired("The owner needs prior approval."), VaultCostStatus.vault_permissioned, "prior approval"),
        (VaultFlowUnavailable("The IPOR AccessManager requires a role the simulated account does not hold.", preflight_result="vault_permissioned"), VaultCostStatus.vault_permissioned, "requires a role"),
        (VaultFlowUnavailable("The IPOR AccessManager does not allow immediate vault flow.", access_delay=0), VaultCostStatus.not_supported, "immediate vault flow"),
        (VaultFlowUnavailable("The requested amount exceeds the deposit limit.", preflight_result="deposit_capacity_limited"), VaultCostStatus.not_supported, "deposit limit"),
        (UnsupportedVaultSimulation("The valuation guard rejected settlement.", unsupported_reason="lagoon_valuation_guardrails"), VaultCostStatus.not_supported, "valuation guard"),
        (UnsupportedVaultSimulation("The valuation guard rejected the existing NAV.", unsupported_reason="deposit_closed_when_underwater"), VaultCostStatus.deposit_closed_when_underwater, "existing NAV"),
    ],
)
def test_classify_cost_errors_observed_in_production(error: BaseException, status: VaultCostStatus, reason: str) -> None:
    """Publish a stable status while keeping the diagnostic reason readable."""
    actual_status, actual_reason = classify_vault_cost_error(error)
    assert actual_status is status
    assert reason in actual_reason


def test_exit_only_retry_retains_valuation_refusal_from_deposit_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the catalogue closure signal when only the exit is scheduled."""
    simulator = object.__new__(VaultCostSimulator)
    simulator.web3 = Mock()
    simulator.chain_id = 1
    simulator.usable = True
    simulator.block = {"number": 26_578_131, "hash": HexBytes("0x12")}
    simulator.gas_price_basis = "fork_block_base_fee"
    vault = Mock()
    vault.get_deposit_manager_capability.return_value.deposit_flow = "asynchronous"
    vault.get_deposit_manager_capability.return_value.supports_anvil_settlement = True
    monkeypatch.setattr(cost_simulation, "snapshot", Mock(return_value="0x1"))
    monkeypatch.setattr(cost_simulation, "revert", Mock(return_value=True))
    monkeypatch.setattr(cost_simulation, "create_vault_instance", Mock(return_value=vault))
    monkeypatch.setattr(simulator, "_deposit", Mock(side_effect=UnsupportedVaultSimulation("Lagoon rejected the proposed valuation.", unsupported_reason="deposit_closed_when_underwater")))
    candidate = VaultCostCandidate(1, HexAddress("0x7d2c2f54792ad72cb834d298f542145b06b703cb"), "lagoon-finance", (ERC4626Feature.lagoon_like.value,))

    result = simulator.simulate(candidate, ("exit",))

    assert set(result) == {"exit"}
    assert result["exit"].status is VaultCostStatus.deposit_closed_when_underwater
    assert result["exit"].blocked_by_entry
    assert "Lagoon rejected the proposed valuation" in result["exit"].reason


@pytest.mark.parametrize("delay,lock_seconds,advanced", [(0, None, 0), (1, None, 1), (1, 10, 11), (0, -5, 0)])
def test_exit_clock_honours_manager_delay_and_share_lock(delay: int, lock_seconds: int | None, advanced: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Advance the fork once to the later of the two exit constraints."""
    timestamp = 1_790_000_000
    simulator = object.__new__(VaultCostSimulator)
    simulator.web3 = Mock()
    simulator.web3.eth.get_block.return_value = {"timestamp": timestamp}
    unlock = None if lock_seconds is None else datetime.datetime.fromtimestamp(timestamp + lock_seconds, tz=datetime.UTC).replace(tzinfo=None)
    manager = Mock()
    manager.get_simulation_exit_delay_seconds.return_value = delay
    manager.vault.fetch_redemption_request_unlock.return_value = unlock
    mine = Mock()
    monkeypatch.setattr(cost_simulation, "mine", mine)
    assert simulator._advance_exit_clock(manager, HexAddress("0x" + "11" * 20)) == advanced
    if advanced:
        mine.assert_called_once_with(simulator.web3, timestamp=timestamp + advanced)
    else:
        mine.assert_not_called()
