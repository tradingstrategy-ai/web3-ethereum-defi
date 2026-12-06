"""Fund ERC-20 tokens on Anvil forks whatever their balance storage layout.

The vault cost simulator funds its test investor by writing the token balance
straight into storage. The older slot probe only found Solidity mappings at
slots 0–19, which failed for 89 stablecoins in production (issue #1867). These
tests cover the access-list probe that replaced it in the simulator.
"""

import os
from collections import defaultdict
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from eth_abi import decode
from web3 import Web3
from web3.providers.base import BaseProvider

from eth_defi.provider.anvil import AnvilLaunch, ERC20BalanceSlotNotFound, ERC20BalanceStorage, fund_erc20_on_anvil, set_erc20_balance_on_anvil
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.testing.fork_blocks import ETHEREUM_MIDNIGHT_BLOCK
from eth_defi.token import fetch_erc20_details

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")

#: Anvil's first default account, the investor the cost simulator funds.
HOLDER = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


@pytest.fixture
def fork_connection(anvil_fork_pool: AnvilForkPool) -> tuple[Web3, AnvilLaunch]:
    """Share the canonical Ethereum fork from the session pool."""
    return anvil_fork_pool.get_web3_with_launch(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)


@pytest.fixture
def restore_fork(fork_connection: tuple[Web3, AnvilLaunch]) -> Iterator[None]:
    """Undo the balance writes so the shared fork stays at its original state."""
    yield from evm_snapshot_revert(fork_connection[1])


@pytest.mark.skipif(JSON_RPC_ETHEREUM is None, reason="JSON_RPC_ETHEREUM needed")
@pytest.mark.xdist_group("fork:ethereum:midnight")
@pytest.mark.usefixtures("restore_fork")
def test_fund_tokens_with_any_balance_layout(fork_connection: tuple[Web3, AnvilLaunch]) -> None:
    """Each kind of balance word the probe handles gets a usable balance.

    Every token here failed with ``funding_balance_slot_unavailable`` before,
    so a regression would bring back hundreds of vaults without gas
    estimates. One token per code path: a plain word, a packed word, a
    share-based word that needs the correction step, a separate storage
    contract, and the fallback in :func:`fund_erc20_on_anvil` that the Anvil
    settlement drivers use.

    1. Fund 1,000 tokens of each kind of balance word.
    2. Check the storage contract and key that were found.
    3. Check the balance is exact, or at most rounding above for a share-based token.
    4. Check the funded investor can transfer the tokens.
    5. Fund a Vyper token through the old helper, whose slot probe cannot find it.
    """
    web3 = fork_connection[0]
    # (token, storage contract, storage key, rounding excess allowed in raw units)
    cases = {
        # Plain word: OpenZeppelin upgradeable mapping at slot 51.
        "USDA": ("0x0000206329b97DB379d5E1Bf586BbDB969C63274", "0x0000206329b97DB379d5E1Bf586BbDB969C63274", "0xf6d04bbe1a75429862aa97cc198c639a5559580c07ae94016a2b25986f2e3abd", 0),
        # Packed word: the balance shifted left by eight bits.
        "AUSD": ("0x00000000eFE302BEAA2b3e6e1b18d08D69a9012a", "0x00000000eFE302BEAA2b3e6e1b18d08D69a9012a", "0xde9225d66e9b1b434dc49256ceab265e6504c3cc2d588b28c1149de35a3750c7", 0),
        # Rebasing shares where the first write rounds short and needs the correction step.
        "USDN": ("0xde17a000BA631c5d7c2Bd9FB692EFeA52D90DEE2", "0xde17a000BA631c5d7c2Bd9FB692EFeA52D90DEE2", "0xcb8911fb82c2d10f6cf1d31d1e521ad3f4e3f42615f6ba67c454a9a2fdb9b6a7", 10**12),
        # Balances kept in a separate storage contract under an ERC-7201 namespace.
        "EURe": ("0x3231Cb76718CDeF2155FC47b5286d82e6eDA273f", "0x39b8B6385416f4cA36a20319F70D28621895279D", "0x03b401b7b39ad5148aeb9ef28bef316a982c01bdaadee32abc45fed3bc7f4746", 0),
    }
    for symbol, (address, storage_address, storage_key, excess) in cases.items():
        # 1. Fund 1,000 tokens of each kind of balance word.
        token = fetch_erc20_details(web3, address)
        amount = token.convert_to_raw(1000)
        storage = set_erc20_balance_on_anvil(web3, address, HOLDER, amount)

        # 2. Check the storage contract and key that were found.
        assert (storage.address, storage.key) == (storage_address, storage_key), symbol

        # 3. Check the balance is exact, or at most rounding above for a share-based token.
        assert amount <= token.fetch_raw_balance_of(HOLDER) <= amount + excess, symbol

        # 4. Check the funded investor can transfer the tokens.
        assert token.contract.functions.transfer("0x000000000000000000000000000000000000bEEF", amount).call({"from": HOLDER}) is True, symbol

    # 5. Fund a Vyper token through the old helper, whose slot probe cannot find it.
    crvusd = fetch_erc20_details(web3, "0xf939E0A03FB07F59A73314E73794Be0E57ac1b4E")
    assert fund_erc20_on_anvil(web3, crvusd.address, HOLDER, crvusd.convert_to_raw(1000)) is None
    assert crvusd.fetch_raw_balance_of(HOLDER) == crvusd.convert_to_raw(1000)


#: Token address served by :class:`FakeAnvilToken`.
FAKE_TOKEN = "0x00000000000000000000000000000000000000aa"

#: Shared word read by every holder's ``balanceOf()``, such as a rebasing index.
INDEX_KEY = 1


def holder_key(holder: str) -> int:
    """Storage key of a holder's own word in the fake token."""
    return int.from_bytes(Web3.keccak(hexstr=holder), "big")


class FakeAnvilToken(BaseProvider):
    """Serve the Anvil requests the funding helpers make, over an in-memory token.

    A real fork cannot easily produce a token whose holder word has no effect,
    so this provider models storage directly. ``balance`` computes a holder's
    balance from storage; ``balanceOf()`` reads the shared index word and the
    holder's own word.
    """

    def __init__(self, balance: Callable[[dict[int, int], str], int]) -> None:
        super().__init__()
        self.storage: dict[int, int] = defaultdict(int)
        self.balance = balance
        #: JSON-RPC methods received, in order.
        self.methods: list[str] = []

    def make_request(self, method: str, params: Any) -> dict:
        self.methods.append(method)
        if method == "eth_chainId":
            result = "0x1"
        elif method in ("eth_call", "eth_createAccessList"):
            (holder,) = decode(["address"], bytes.fromhex(params[0]["data"][10:]))
            if method == "eth_call":
                result = "0x" + self.balance(self.storage, holder).to_bytes(32, "big").hex()
            else:
                keys = ["0x" + key.to_bytes(32, "big").hex() for key in (INDEX_KEY, holder_key(holder))]
                result = {"accessList": [{"address": FAKE_TOKEN, "storageKeys": keys}], "gasUsed": "0x0"}
        elif method == "eth_getStorageAt":
            result = "0x" + self.storage[int(params[1], 16)].to_bytes(32, "big").hex()
        elif method == "anvil_setStorageAt":
            self.storage[int(params[1], 16)] = int(params[2], 16)
            result = True
        else:
            raise NotImplementedError(method)
        return {"jsonrpc": "2.0", "id": 1, "result": result}


def test_funding_rejects_shared_words_and_recovers_from_a_stale_cache() -> None:
    """Probing never writes a shared word and always restores what it tried.

    A shared word such as a rebasing index would change every holder's balance,
    and an unrestored probe would leave corrupted state for the rest of the
    simulation. A storage location cached on an earlier fork must be checked
    and replaced when it no longer gives the balance. A fork test cannot set
    these cases up reliably, so an in-memory provider models the token.

    1. A token whose balance depends only on a shared index cannot be funded, and its storage is unchanged.
    2. A rebasing token with a stale cached location gets the stale word restored and the right word found.
    3. A valid cached location funds the next vault without probing again.
    """
    # 1. A token whose balance depends only on a shared index cannot be funded, and its storage is unchanged.
    provider = FakeAnvilToken(lambda storage, holder: storage[INDEX_KEY])
    provider.storage.update({INDEX_KEY: 5, holder_key(HOLDER): 7})
    with pytest.raises(ERC20BalanceSlotNotFound):
        set_erc20_balance_on_anvil(Web3(provider), FAKE_TOKEN, HOLDER, 1000)
    assert provider.storage == {INDEX_KEY: 5, holder_key(HOLDER): 7}
    # The shared word was skipped, so only the holder's word was ever written.
    assert provider.methods.count("anvil_setStorageAt") == 3

    # 2. A rebasing token with a stale cached location gets the stale word restored and the right word found.
    provider = FakeAnvilToken(lambda storage, holder: storage[holder_key(holder)] * storage[INDEX_KEY] // 10**18)
    other = "0x000000000000000000000000000000000000bEEF"
    provider.storage.update({INDEX_KEY: 3 * 10**18, holder_key(other): 11})
    web3 = Web3(provider)
    stale = ERC20BalanceStorage(Web3.to_checksum_address(FAKE_TOKEN), "0x" + holder_key(other).to_bytes(32, "big").hex(), 3 * 2**100)
    storage = set_erc20_balance_on_anvil(web3, FAKE_TOKEN, HOLDER, 10**21, storage=stale)
    assert storage.key == "0x" + holder_key(HOLDER).to_bytes(32, "big").hex()
    assert provider.storage[holder_key(other)] == 11
    assert provider.storage[INDEX_KEY] == 3 * 10**18
    assert 10**21 <= provider.balance(provider.storage, HOLDER) <= 10**21 + 3

    # 3. A valid cached location funds the next vault without probing again.
    provider.methods.clear()
    assert set_erc20_balance_on_anvil(web3, FAKE_TOKEN, HOLDER, 2 * 10**21, storage=storage) is storage
    assert "eth_createAccessList" not in provider.methods
    assert 2 * 10**21 <= provider.balance(provider.storage, HOLDER) <= 2 * 10**21 + 3
