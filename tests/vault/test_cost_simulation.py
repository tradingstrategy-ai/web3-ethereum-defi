"""Exercise the vault cost simulator through real protocol adapters."""

import os
from decimal import Decimal

import pytest
from eth_typing import HexAddress
from web3 import HTTPProvider, Web3

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.atoma.vault import ATOMA_VAULT_ADDRESS
from eth_defi.provider.anvil import make_anvil_custom_rpc_request
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import ATOMA_LIFECYCLE_FORK_BLOCK, BASE_MIDNIGHT_BLOCK, ETHEREUM_MIDNIGHT_BLOCK
from eth_defi.vault.cost_simulation import VaultCostCandidate, VaultCostSimulator
from eth_defi.vault.cost_worker import observation_json


@pytest.mark.parametrize(
    "protocol,env_var,chain,block,address,features,amount,expected_exit,expected_raw_amounts",
    [
        # The canonical Arbitrum block cannot execute an Atoma deposit. Reuse
        # the guarded lifecycle fixture’s block to cover its epoch settlement.
        pytest.param("atoma", "JSON_RPC_ARBITRUM", 42161, ATOMA_LIFECYCLE_FORK_BLOCK, ATOMA_VAULT_ADDRESS, (ERC4626Feature.atoma_like.value,), 100, ("requestWithdrawal", "claimWithdrawal"), ("89827696991978", "99500000"), marks=pytest.mark.xdist_group(f"fork:arbitrum:atoma:{ATOMA_LIFECYCLE_FORK_BLOCK}:vault-cost")),
        pytest.param("ipor-fusion", "JSON_RPC_BASE", 8453, BASE_MIDNIGHT_BLOCK, "0x45aa96f0b3188d47a1dafdbefce1db6b37f58216", (ERC4626Feature.ipor_like.value,), 100, ("redeem",), ("9120244337", "99999999"), marks=pytest.mark.xdist_group("fork:base:midnight:vault-cost")),
        pytest.param("accountable", "JSON_RPC_ETHEREUM", 1, ETHEREUM_MIDNIGHT_BLOCK, "0x2b5895b716311a1eac8f93fb88c56af9ec8c1a69", (ERC4626Feature.accountable_like.value,), 100, ("requestRedeem", "redeem"), ("99519038", "99999998"), marks=pytest.mark.xdist_group("fork:ethereum:midnight:vault-cost")),
        pytest.param("ember", "JSON_RPC_ETHEREUM", 1, ETHEREUM_MIDNIGHT_BLOCK, "0xf3190a3ecc109f88e7947b849b281918c798a0c4", (ERC4626Feature.ember_like.value,), 100, ("approve", "redeemShares"), ("95075692", "99999999"), marks=pytest.mark.xdist_group("fork:ethereum:midnight:vault-cost")),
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
        for observation in measured.values():
            assert observation.settlement and observation.settlement["transaction_hashes"]
            assert not ({step.transaction_hash for step in observation.steps} & set(observation.settlement["transaction_hashes"]))
    else:
        assert tuple(step.action for step in measured["entry"].steps) == ("approve", "deposit")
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
