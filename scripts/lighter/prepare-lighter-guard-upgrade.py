"""Simulate the Ethereum Lighter guard migration and print an unsigned Safe call.

Supply JSON_RPC_ETHEREUM, GUARD_ADDRESS and SAFE_ADDRESS. SAFE_ADDRESS is
the guard's governance Safe, which can differ from a module's custody Safe.
Only the local Anvil fork executes the migration.
"""

import json
import logging
import os
from urllib.parse import urlsplit

import requests
from eth_typing import HexAddress
from hexbytes import HexBytes
from safe_eth.safe import Safe
from web3 import HTTPProvider, Web3
from web3.contract import Contract
from web3.exceptions import BadFunctionCallOutput, ContractLogicError, Web3Exception

from eth_defi.abi import get_deployed_contract
from eth_defi.lighter.constants import (
    LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID,
    LIGHTER_L1_CONTRACT,
    LIGHTER_L1_CORE_MESSAGING,
    LIGHTER_USDC_ETHEREUM,
)
from eth_defi.lighter.deployment import (
    LIGHTER_CLAIM_SELECTOR,
    LIGHTER_DEPOSIT_SELECTOR,
    LIGHTER_WITHDRAW_SELECTOR,
    LighterDeployment,
    build_lighter_whitelist_call,
    fetch_lighter_priority_contract,
)
from eth_defi.provider.anvil import ArchiveNodeRequired, fork_network_anvil, is_anvil
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.rpc_url import redact_rpc_urls
from eth_defi.safe.deployment import fetch_safe_deployment
from eth_defi.safe.simulate import simulate_safe_execution_anvil
from eth_defi.trace import assert_transaction_success_with_explanation

logger = logging.getLogger(__name__)

NOTES = "Migrate Lighter withdrawals to L1CoreMessaging (#1936)"
TRANSFER_SELECTOR = Web3.keccak(text="transfer(address,uint256)")[:4]
APPROVE_SELECTOR = Web3.keccak(text="approve(address,uint256)")[:4]


def _fetch_guard_and_owner(web3: Web3, guard_address: HexAddress, safe_address: HexAddress) -> tuple[Contract, Safe]:
    """Verify the governance Safe and bind the guard or its enabled trading module.

    :param web3: Pinned Anvil fork.
    :param guard_address: Standalone guard or Zodiac trading module.
    :param safe_address: Expected governance Safe.
    :return: ABI-backed guard or module and the governing Safe.
    """
    if not web3.eth.get_code(guard_address) or not web3.eth.get_code(safe_address):
        msg = "The guard and governance Safe must be deployed contracts"
        raise ValueError(msg)

    module = get_deployed_contract(web3, "safe-integration/TradingStrategyModuleV0.json", guard_address)
    if module.functions.getGovernanceAddress().call() != safe_address:
        msg = "SAFE_ADDRESS does not own the guard"
        raise ValueError(msg)
    safe = fetch_safe_deployment(web3, safe_address)
    if not safe.contract.functions.VERSION().call() or not 1 <= safe.retrieve_threshold() <= len(safe.retrieve_owners()):
        msg = "SAFE_ADDRESS does not have a valid Safe owner threshold"
        raise ValueError(msg)

    # TradingStrategyModuleV0 has advertised a version since before Lighter
    # support. A recognised module must pass the custody Safe checks below.
    try:
        version = module.functions.getTradingStrategyModuleVersion().call()
    except (BadFunctionCallOutput, ContractLogicError):
        return get_deployed_contract(web3, "guard/GuardV0.json", guard_address), safe
    if not version:
        msg = "The trading module returned an empty version"
        raise ValueError(msg)
    avatar = module.functions.avatar().call()
    if module.functions.target().call() != avatar or not web3.eth.get_code(avatar):
        msg = "The trading module must target its custody Safe"
        raise ValueError(msg)
    custody_safe = fetch_safe_deployment(web3, avatar)
    if not custody_safe.contract.functions.isModuleEnabled(guard_address).call():
        msg = "The custody Safe has not enabled the trading module"
        raise ValueError(msg)
    return module, safe


def _fetch_custody_permissions(guard: Contract) -> dict[str, bool]:
    """Read the specific custody and token permissions the batch must preserve.

    :param guard: Guard or trading module whose policy to inspect.
    :return: Named deposit, claim, spender, transfer, approve and explicit asset grants.
    """
    functions = guard.functions
    return {
        "deposit": functions.isAllowedCallSite(LIGHTER_L1_CONTRACT, LIGHTER_DEPOSIT_SELECTOR).call(),
        "claim": functions.isAllowedCallSite(LIGHTER_L1_CONTRACT, LIGHTER_CLAIM_SELECTOR).call(),
        "custodySpender": functions.isAllowedApprovalDestination(LIGHTER_L1_CONTRACT).call(),
        "usdcTransfer": functions.isAllowedCallSite(LIGHTER_USDC_ETHEREUM, TRANSFER_SELECTOR).call(),
        "usdcApprove": functions.isAllowedCallSite(LIGHTER_USDC_ETHEREUM, APPROVE_SELECTOR).call(),
        "usdcAsset": functions.allowedAssets(LIGHTER_USDC_ETHEREUM).call(),
    }


def _check_operation_list(guard: Contract, calldata: str, asset_index: int, preserved: dict[str, bool]) -> list[dict[str, object]]:
    """Allow only the documented owner operations in the unsigned batch.

    Keep the ordered allowlist in sync with intentional migration changes in
    :py:func:`build_lighter_whitelist_call`. Other operations fail before simulation.

    :param guard: ABI used to decode both the outer call and each inner call.
    :param calldata: Exact Safe payload to examine.
    :param asset_index: Already allowed canonical USDC index.
    :param preserved: Permission snapshot used to identify compensating removals.
    :return: Decoded operations for the Safe signers.
    """
    outer, batch = guard.decode_function_input(calldata)
    if outer.fn_name != "multicall":
        msg = "The guard update must be a multicall"
        raise RuntimeError(msg)

    expected = [
        ("whitelistLighter", (LIGHTER_L1_CORE_MESSAGING, LIGHTER_USDC_ETHEREUM, asset_index, NOTES)),
        ("removeCallSite", (LIGHTER_L1_CORE_MESSAGING, LIGHTER_DEPOSIT_SELECTOR, NOTES)),
        ("removeCallSite", (LIGHTER_L1_CORE_MESSAGING, LIGHTER_CLAIM_SELECTOR, NOTES)),
        ("removeApprovalDestination", (LIGHTER_L1_CORE_MESSAGING, NOTES)),
        ("removeCallSite", (LIGHTER_L1_CONTRACT, LIGHTER_WITHDRAW_SELECTOR, NOTES)),
    ]
    for permission, selector in (("usdcTransfer", TRANSFER_SELECTOR), ("usdcApprove", APPROVE_SELECTOR)):
        if not preserved[permission]:
            expected.append(("removeCallSite", (LIGHTER_USDC_ETHEREUM, selector, NOTES)))
    if not preserved["usdcAsset"]:
        expected.append(("removeAsset", (LIGHTER_USDC_ETHEREUM, NOTES)))

    actual = [(function.fn_name, arguments) for function, arguments in map(guard.decode_function_input, batch["data"])]
    if [(function, tuple(arguments.values())) for function, arguments in actual] != expected:
        msg = "The guard batch contains unexpected operations or arguments"
        raise RuntimeError(msg)
    return [{"function": function, "arguments": arguments} for function, arguments in actual]


def _priority_has_custody_permissions(guard: Contract) -> bool:
    """Check for deposit, claim or spender grants on the request-only target.

    :param guard: Guard or trading module whose policy to inspect.
    :return: Whether any custody permissions are present on L1CoreMessaging.
    """
    functions = guard.functions
    return functions.isAllowedApprovalDestination(LIGHTER_L1_CORE_MESSAGING).call() or any(functions.isAllowedCallSite(LIGHTER_L1_CORE_MESSAGING, selector).call() for selector in (LIGHTER_DEPOSIT_SELECTOR, LIGHTER_CLAIM_SELECTOR))


def _has_explicit_custody_registration(guard: Contract, asset_index: int) -> bool:
    """Check that the legacy custody and asset permissions are explicit.

    :param guard: Guard or trading module whose policy to inspect.
    :param asset_index: Canonical USDC asset index from ZkLighter.
    :return: Whether ZkLighter and the asset index are registered with anyAsset disabled.
    """
    functions = guard.functions
    return not functions.anyAsset().call() and functions.isAllowedLighter(LIGHTER_L1_CONTRACT).call() and functions.isAllowedLighterAssetIndex(asset_index).call()


def prepare_upgrade(web3: Web3, guard_address: HexAddress, safe_address: HexAddress) -> dict[str, object] | None:
    """Run the exact unsigned Safe call on Anvil and verify its policy changes.

    Impersonation exercises the guard owner's call on the fork. The Safe's
    signature and transaction guard checks still run when the owners execute it.

    :param web3: Fresh or snapshot-isolated Anvil Ethereum fork.
    :param guard_address: Target guard or module.
    :param safe_address: Governance Safe that owns the target.
    :return: Unsigned Safe call and decoded operations, or None for a migrated guard.
    :raises ValueError: If the guard or its owner is unsuitable for the migration.
    :raises RuntimeError: If the decoded batch or simulated policy differs from the intended update.
    """
    if urlsplit(getattr(web3.provider, "endpoint_uri", "")).hostname not in {"localhost", "127.0.0.1", "::1"} or not is_anvil(web3):
        msg = "Simulation requires a local Anvil Ethereum fork"
        raise ValueError(msg)
    fetch_lighter_priority_contract(web3)
    head = web3.eth.get_block("latest")

    guard, safe = _fetch_guard_and_owner(web3, guard_address, safe_address)
    functions = guard.functions
    priority_allowed = functions.isAllowedCallSite(LIGHTER_L1_CORE_MESSAGING, LIGHTER_WITHDRAW_SELECTOR).call()
    if functions.isAllowedCallSite(LIGHTER_L1_CONTRACT, LIGHTER_WITHDRAW_SELECTOR).call() == priority_allowed:
        msg = f"Both withdrawal targets are {'allowed' if priority_allowed else 'denied'}. Review the guard policy manually."
        raise ValueError(msg)

    asset_index = get_deployed_contract(web3, "lighter/ZkLighter.json", LIGHTER_L1_CONTRACT).functions.USDC_ASSET_INDEX().call()
    if not _has_explicit_custody_registration(guard, asset_index):
        msg = "The guard must already register ZkLighter and explicitly allow its USDC asset index"
        raise ValueError(msg)
    if _priority_has_custody_permissions(guard):
        msg = "L1CoreMessaging has an unexpected custody or spender permission. Review the guard policy manually."
        raise ValueError(msg)

    if priority_allowed:
        if not functions.isAllowedLighter(LIGHTER_L1_CORE_MESSAGING).call():
            msg = "The guard allows the new selector without registering L1CoreMessaging"
            raise ValueError(msg)
        return None

    preserved = _fetch_custody_permissions(guard)
    safe_nonce = safe.retrieve_nonce()
    call, _ = build_lighter_whitelist_call(web3, guard, LighterDeployment.create_ethereum(), NOTES)
    calldata = call._encode_transaction_data()
    operations = _check_operation_list(guard, calldata, asset_index, preserved)

    tx_hash = simulate_safe_execution_anvil(web3, safe_address, call)
    assert_transaction_success_with_explanation(web3, tx_hash)
    executed = web3.eth.get_transaction(tx_hash)
    if executed["input"] != HexBytes(calldata) or executed["to"] != guard_address or executed["from"] != safe_address or executed["value"] != 0:
        msg = "The fork transaction differs from the intended Safe call"
        raise RuntimeError(msg)

    if functions.isAllowedCallSite(LIGHTER_L1_CONTRACT, LIGHTER_WITHDRAW_SELECTOR).call() or not functions.isAllowedCallSite(LIGHTER_L1_CORE_MESSAGING, LIGHTER_WITHDRAW_SELECTOR).call() or not functions.isAllowedLighter(LIGHTER_L1_CORE_MESSAGING).call() or _priority_has_custody_permissions(guard):
        msg = "The simulated migration did not produce the expected Lighter withdrawal policy"
        raise RuntimeError(msg)
    if not _has_explicit_custody_registration(guard, asset_index) or _fetch_custody_permissions(guard) != preserved:
        msg = "The simulated migration changed the custody or USDC permissions"
        raise RuntimeError(msg)

    return {
        "chainId": LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID,
        "from": safe_address,
        "to": guard_address,
        "operation": 0,
        "nonce": safe_nonce,
        "value": "0",
        "data": calldata,
        "forkBlock": head["number"],
        "forkBlockHash": Web3.to_hex(head["hash"]),
        "operations": operations,
        "preservedPermissions": preserved,
    }


def main() -> None:
    """Pin an Ethereum fork, then print the verified call for Safe Transaction Builder."""
    urls = os.environ.get("JSON_RPC_ETHEREUM", "").split()
    if not urls:
        msg = "Set JSON_RPC_ETHEREUM to an Ethereum RPC URL"
        raise ValueError(msg)
    if not os.environ.get("GUARD_ADDRESS") or not os.environ.get("SAFE_ADDRESS"):
        msg = "Set GUARD_ADDRESS and SAFE_ADDRESS to the guard and governance Safe addresses"
        raise ValueError(msg)
    guard_address = Web3.to_checksum_address(os.environ["GUARD_ADDRESS"])
    safe_address = Web3.to_checksum_address(os.environ["SAFE_ADDRESS"])
    upstream = create_multi_provider_web3(" ".join(urls))
    if upstream.eth.chain_id != LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID:
        msg = "JSON_RPC_ETHEREUM must serve Ethereum mainnet"
        raise ValueError(msg)
    block_number = upstream.eth.block_number
    origin = upstream.eth.get_block(block_number)
    fork = fork_network_anvil(urls[0], fork_block_number=block_number)
    try:
        web3 = Web3(HTTPProvider(fork.json_rpc_url))
        if web3.eth.get_block("latest")["hash"] != origin["hash"]:
            msg = "Anvil did not fork the expected Ethereum block"
            raise RuntimeError(msg)
        payload = prepare_upgrade(web3, guard_address, safe_address)
    finally:
        fork.close()

    if payload is None:
        logger.info("The guard already has the expected L1CoreMessaging withdrawal policy")
        return
    if upstream.eth.get_block(block_number)["hash"] != origin["hash"] or fetch_safe_deployment(upstream, safe_address).retrieve_nonce() != payload["nonce"]:
        msg = "The Ethereum block or governance Safe nonce changed while simulating. Prepare the upgrade again."
        raise RuntimeError(msg)
    print(json.dumps(payload, indent=2, default=Web3.to_hex))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        main()
    except (ArchiveNodeRequired, AssertionError, ValueError, RuntimeError, Web3Exception, requests.RequestException) as exc:
        logger.error("%s", redact_rpc_urls(str(exc)))
        raise SystemExit(1) from None
