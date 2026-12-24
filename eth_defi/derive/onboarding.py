"""Derive.xyz account onboarding and session key management.

This module provides onboarding helpers for the Derive.xyz exchange.

.. important::

    **Derive v3** has no separate "Derive Wallet". The wallet that owns the
    account is the owner EOA or multisig on Ethereum, and v2 Derive Wallets
    were moved to their owners during the v3 migration. Use the owner address
    as ``derive_wallet_address``. An account is created by its first deposit,
    and a multisig owner registers session keys with an onchain action. See
    `smart contracts and multisigs <https://docs.derive.xyz/authentication/contract-owned-accounts>`__.

Once an account and session key exist, :py:func:`verify_session_key`
confirms the session key works by reading account data.

Typical workflow::

    from eth_account import Account
    from eth_defi.derive.authentication import DeriveApiClient
    from eth_defi.derive.account import fetch_account_collaterals

    owner = Account.from_key("0x...")  # Owner wallet private key
    client = DeriveApiClient(
        owner_account=owner,
        derive_wallet_address=owner.address,  # The owner EOA is the wallet in v3
        session_key_private="0x...",  # Registered session key
        is_testnet=True,
    )

    collaterals = fetch_account_collaterals(client)

See also:

- `Derive API documentation <https://docs.derive.xyz/>`__
"""

import logging

from eth_account import Account
from eth_typing import HexAddress

from eth_defi.derive.authentication import DeriveApiClient

logger = logging.getLogger(__name__)


def create_owner_key() -> tuple[str, HexAddress]:
    """Create a fresh Ethereum EOA for use as Derive owner wallet.

    :return:
        Tuple of (private_key_hex, address)
    """
    account = Account.create()
    private_key = account.key.hex()
    logger.info("Created owner key: %s", account.address)
    return private_key, account.address


def create_session_key() -> tuple[str, HexAddress]:
    """Create a fresh Ethereum EOA for use as Derive session key.

    :return:
        Tuple of (private_key_hex, address)
    """
    account = Account.create()
    private_key = account.key.hex()
    logger.info("Created session key: %s", account.address)
    return private_key, account.address


def verify_session_key(client: DeriveApiClient) -> bool:
    """Verify that the session key works by reading account data.

    Makes an authenticated API call to ``private/get_subaccounts``
    to confirm the session key is valid and can access the account.
    This endpoint works even when no subaccounts exist yet.

    :param client:
        Derive API client with session_key_private set.
    :return:
        True if the session key works, False otherwise.
    """
    try:
        result = client._make_jsonrpc_request(
            method="private/get_subaccounts",
            params={"wallet": client.derive_wallet_address},
            authenticated=True,
        )
        subaccount_ids = result.get("subaccount_ids", [])
        logger.info(
            "Session key verified, account has %d subaccount(s)",
            len(subaccount_ids),
        )
        return True
    except Exception as e:
        logger.warning("Session key verification failed: %s", e)
        return False
