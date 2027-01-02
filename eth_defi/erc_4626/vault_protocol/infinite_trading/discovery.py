"""Identify Infinite Trading pools using the onchain Chamber factory registry."""

import eth_abi
from eth_typing import HexAddress, HexStr
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput
from web3.types import BlockIdentifier

from eth_defi.abi import get_contract, get_deployed_contract, get_topic_signature_from_event
from eth_defi.erc_4626.vault_protocol.infinite_trading.constants import FACTORIES, FACTORY_ABI, LEGACY_FACTORY_ABI, MANAGERS, POOL_ABI

#: Polygon's registry is large enough to exceed some RPCs' default eth_call gas cap.
REGISTRY_CALL_GAS = {137: 150_000_000}


def fetch_managed_pools(web3: Web3, chain_id: int, block_identifier: BlockIdentifier) -> set[HexAddress]:
    """Read the DAO's registered pools at a fixed source block.

    The factory is shared by other managers. Its registry resolves manager
    changes onchain and provides the address filter for pool-local logs.

    :param web3: Connection to the factory's chain.
    :param chain_id: EVM chain to identify in the factory registry.
    :param block_identifier: Block at which to resolve current management.
    :return: Lowercase pool addresses, empty on unsupported chains.
    :raises BadFunctionCallOutput: If the configured registry has no code.
    """
    address = FACTORIES.get(chain_id)
    if address is None:
        return set()
    if not web3.eth.get_code(address, block_identifier=block_identifier):
        # Never interpret a missing contract as every pool leaving the DAO.
        message = f"Missing Chamber factory on chain {chain_id} at {block_identifier}"
        raise BadFunctionCallOutput(message)

    factory = get_deployed_contract(web3, FACTORY_ABI, address)
    # getManagedPools walks every deployed pool on each call.
    transaction = {"gas": REGISTRY_CALL_GAS[chain_id]} if chain_id in REGISTRY_CALL_GAS else {}
    return {HexAddress(pool.lower()) for manager in MANAGERS for pool in factory.functions.getManagedPools(manager).call(transaction, block_identifier=block_identifier)}


def get_creation_topics(web3: Web3) -> tuple[HexStr, HexStr]:
    """Return both stored generations of Chamber's factory creation event."""
    current = get_contract(web3, FACTORY_ABI)
    legacy = get_contract(web3, LEGACY_FACTORY_ABI)
    return get_topic_signature_from_event(current.events.FundCreated), get_topic_signature_from_event(legacy.events.FundCreated)


def get_flow_topics(web3: Web3) -> tuple[HexStr, HexStr]:
    """Return Chamber's pool-local deposit and withdrawal topics, in order."""
    pool = get_contract(web3, POOL_ABI)
    return get_topic_signature_from_event(pool.events.Deposit), get_topic_signature_from_event(pool.events.Withdrawal)


def decode_created_pool(data: str) -> HexAddress:
    """Decode the first unindexed address in either FundCreated ABI.

    Each generation starts with the pool address and encodes different fee
    fields after it. Discovery needs only the canonical first ABI word.

    :param data: Hexadecimal factory event data with its 0x prefix.
    :return: Lowercase pool address.
    :raises ValueError: If event data is malformed.
    """
    (address,) = eth_abi.decode(["address"], bytes.fromhex(data[2:66]))
    return HexAddress(address)
