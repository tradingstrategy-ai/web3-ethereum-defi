"""Lighter API-key registration (``changePubKey``) for a Safe-controlled account.

Creating a Lighter API key is two steps:

1. **Generate** the API keypair off-chain with
   :py:func:`eth_defi.lighter.api_key.generate_lighter_api_key`; no L1 private
   key is needed. Use indices 4-254 for automated keys; Lighter's dedicated
   API-key documentation reserves indices 0-3 for the web/mobile UI.
2. **Register** its public key with the Lighter account on L1 via
   ``L1CoreMessaging.changePubKey(accountIndex, apiKeyIndex, pubKey)``. For a Gnosis
   Safe / Lagoon vault this is done as a **Safe transaction** — Lighter
   explicitly recommends the onchain ``ChangePubKey`` "if you're running a
   multi-sig" (the SDK's EOA ``sign_change_api_key`` path needs a raw private
   key, which a Safe does not have).

This module covers step 2 for a Safe: validating the pubkey, encoding the
``changePubKey`` call, and building / executing the Safe transaction. To collect
multisig signatures, print the transaction with
``scripts/lighter/lagoon-lighter-change-pubkey.py`` and use the Safe{Wallet}
Transaction Builder.

.. note::

    ``changePubKey`` is intentionally **not** part of the asset-manager guard
    whitelist (:py:mod:`eth_defi.lighter` ``LighterLib``). It is a privileged
    setup action performed by the Safe owners (governance), so it goes
    **directly through the Safe**, not the ``TradingStrategyModule``'s
    restricted ``performCall`` path. The asset-manager hot wallet cannot rotate
    trading keys.

Authoritative docs:

- Lighter API keys: https://apidocs.lighter.xyz/docs/api-keys
"""

import logging

from eth_account import Account
from eth_typing import HexAddress
from hexbytes import HexBytes
from safe_eth.safe import Safe
from safe_eth.safe.safe_tx import SafeTx
from web3 import Web3

from eth_defi.abi import get_deployed_contract
from eth_defi.hotwallet import HotWallet
from eth_defi.lighter.constants import LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID, LIGHTER_L1_CONTRACT, LIGHTER_L1_CORE_MESSAGING, LIGHTER_L1_CORE_MESSAGING_BLOCK
from eth_defi.safe.execute import execute_safe_tx
from eth_defi.trace import assert_transaction_success_with_explanation

logger = logging.getLogger(__name__)

#: Required Lighter API-key public-key length in bytes.
#:
#: 5 Goldilocks field limbs of 8 bytes each. From ``ZkLighter.PUB_KEY_BYTES_SIZE``.
PUB_KEY_BYTES_SIZE = 40

#: Goldilocks field modulus (``2**64 - 2**32 + 1``).
#:
#: Each 8-byte little-endian limb of the pubkey must be strictly below this.
#: From ``ZkLighter.GOLDILOCKS_MODULUS`` (``0xffffffff00000001``).
GOLDILOCKS_MODULUS = 0xFFFFFFFF00000001

#: Maximum API-key index. From ``ZkLighter.MAX_API_KEY_INDEX``.
MAX_API_KEY_INDEX = 254

#: Minimum user API-key index.
#:
#: Indices 0-3 are reserved for the Lighter web/mobile interfaces; user keys are
#: 4-254. We refuse to build a transaction targeting a reserved slot.
MIN_API_KEY_INDEX = 4


def validate_lighter_pubkey(pubkey: bytes) -> None:
    """Validate a Lighter API-key public key client-side.

    Mirrors the onchain checks in ``changePubKey`` so callers fail
    fast before submitting a transaction: the pubkey must be exactly
    :py:data:`PUB_KEY_BYTES_SIZE` bytes, each 8-byte little-endian limb must be
    strictly below :py:data:`GOLDILOCKS_MODULUS`, and it must not be all-zero.

    :param pubkey:
        The API-key public key produced by the native key generator.

    :raises ValueError:
        If the pubkey is malformed.
    """
    if len(pubkey) != PUB_KEY_BYTES_SIZE:
        raise ValueError(f"Lighter pubkey must be {PUB_KEY_BYTES_SIZE} bytes, got {len(pubkey)}")

    all_zero = True
    for i in range(5):
        limb = int.from_bytes(pubkey[8 * i : 8 * (i + 1)], "little")
        if limb >= GOLDILOCKS_MODULUS:
            raise ValueError(f"Lighter pubkey limb {i} ({limb}) >= Goldilocks modulus")
        if limb != 0:
            all_zero = False

    if all_zero:
        msg = "Lighter pubkey must not be all zero"
        raise ValueError(msg)


def encode_change_pubkey(
    web3: Web3,
    account_index: int,
    api_key_index: int,
    pubkey: bytes,
    zk_lighter: HexAddress | str = LIGHTER_L1_CORE_MESSAGING,
) -> tuple[HexAddress, HexBytes]:
    """Encode an offline ``changePubKey(accountIndex, apiKeyIndex, pubKey)`` call.

    Validates ``api_key_index`` and ``pubkey`` before encoding.

    :param web3:
        Web3 connection (for the ABI / encoding).

    :param account_index:
        The Lighter account index whose key is being set.

    :param api_key_index:
        The API-key slot (4-254 for automated user keys).

    :param pubkey:
        The API-key public key (see :py:func:`validate_lighter_pubkey`).

    :param zk_lighter:
        The priority request target. Defaults to L1CoreMessaging. Use
        ZkLighter explicitly when encoding for a historical fork.

    :return:
        ``(target, calldata)``.
    """
    if not (MIN_API_KEY_INDEX <= api_key_index <= MAX_API_KEY_INDEX):
        raise ValueError(f"api_key_index must be {MIN_API_KEY_INDEX}..{MAX_API_KEY_INDEX} (0-3 reserved for web/mobile), got {api_key_index}")
    validate_lighter_pubkey(pubkey)

    zk_lighter = Web3.to_checksum_address(zk_lighter)
    abi = "lighter/L1CoreMessaging.json" if zk_lighter == LIGHTER_L1_CORE_MESSAGING else "lighter/ZkLighter.json"
    priority = get_deployed_contract(web3, abi, zk_lighter)
    data = priority.functions.changePubKey(account_index, api_key_index, pubkey)._encode_transaction_data()
    return zk_lighter, HexBytes(data)


def _fetch_key_registry_address(web3: Web3, zk_lighter: HexAddress | str) -> HexAddress:
    """Resolve the historical or current key registry for Safe registration.

    :param web3: Connection supplying the chain and head block.
    :param zk_lighter: Custody deployment or explicit key registry address.
    :return: Address of the deployment's onchain key registry.
    """
    address = Web3.to_checksum_address(zk_lighter)
    if address == LIGHTER_L1_CORE_MESSAGING or (address == LIGHTER_L1_CONTRACT and web3.eth.chain_id == LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID and web3.eth.block_number >= LIGHTER_L1_CORE_MESSAGING_BLOCK):
        if not web3.eth.get_code(LIGHTER_L1_CORE_MESSAGING):
            msg = "Lighter L1CoreMessaging has no code at the configured chain head"
            raise RuntimeError(msg)
        return LIGHTER_L1_CORE_MESSAGING
    return address


def build_change_pubkey_safe_tx(  # noqa: PLR0917
    web3: Web3,
    safe: Safe,
    account_index: int,
    api_key_index: int,
    pubkey: bytes,
    zk_lighter: HexAddress | str = LIGHTER_L1_CONTRACT,
) -> SafeTx:
    """Build an unsigned Safe transaction calling the chain's Lighter key registry.

    The Safe is the Lighter account's L1 owner. Sign and execute the result with
    the Safe owners, or submit the encoded transaction through the Safe
    Transaction Service.

    :param web3: Connection used to select the key registry for the chain and block.
    :param safe: Safe that owns the Lighter account and will execute the call.
    :param account_index: Lighter master or sub-account index.
    :param api_key_index: Automated API-key slot from 4 to 254.
    :param pubkey: Raw 40-byte Lighter public key.
    :param zk_lighter: Custody deployment or explicit key registry address.
    :return: An unsigned :class:`~safe_eth.safe.safe_tx.SafeTx`.
    """
    target = _fetch_key_registry_address(web3, zk_lighter)
    target, data = encode_change_pubkey(web3, account_index, api_key_index, pubkey, target)
    return safe.build_multisig_tx(target, 0, bytes(data))


def execute_change_pubkey(  # noqa: PLR0917
    web3: Web3,
    safe: Safe,
    owner_private_key: str,
    account_index: int,
    api_key_index: int,
    pubkey: bytes,
    zk_lighter: HexAddress | str = LIGHTER_L1_CONTRACT,
    hot_wallet: HotWallet | None = None,
) -> HexBytes:
    """Build, sign and execute the ``changePubKey`` Safe transaction immediately.

    For a single-owner Safe (or local simulation). For a real multisig, build the
    transaction with :py:func:`build_change_pubkey_safe_tx` (or print it with
    ``scripts/lighter/lagoon-lighter-change-pubkey.py``) and collect the owner
    signatures in the Safe UI.

    :param owner_private_key:
        The executing owner's hexadecimal private key, with or without a
        ``0x`` prefix.

    :param hot_wallet:
        Optional owner wallet for nonce allocation. Use this in scripts that
        already submit transactions through :class:`~eth_defi.hotwallet.HotWallet`
        to avoid stale RPC nonce reads.

    :return:
        The executed transaction hash.
    """
    safe_tx = build_change_pubkey_safe_tx(web3, safe, account_index, api_key_index, pubkey, zk_lighter)
    safe_tx.sign(owner_private_key)
    gas_price = max(web3.eth.gas_price * 3, 2_000_000_000)
    tx_nonce = None if hot_wallet else web3.eth.get_transaction_count(Account.from_key(owner_private_key).address, "pending")
    tx_hash, _ = execute_safe_tx(
        safe_tx,
        tx_sender_private_key=owner_private_key,
        tx_gas_price=gas_price,
        tx_nonce=tx_nonce,
        hot_wallet=hot_wallet,
    )
    assert_transaction_success_with_explanation(web3, tx_hash)
    logger.info("Lighter changePubKey executed: %s", tx_hash.hex())
    return tx_hash
