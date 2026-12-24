# Fund any ERC-20 token on an Anvil fork

Reviewed with Codex CLI (`gpt-6.2-sol`); its findings are applied below.

Fixes the `funding_balance_slot_unavailable` failures described in
[this comment on #1867](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1867#issuecomment-7462552204).

## Problem

The vault cost simulator funds its test investor by writing the token balance
straight into the token's storage (`fund_erc20_on_anvil()` in
`eth_defi/provider/anvil.py`). It finds the storage word by guessing: a
Solidity `mapping(address => uint256)` at slots 0–19.

539 vault entries across 89 tokens fail because their balances live elsewhere:
slot 51 (OpenZeppelin upgradeable), an ERC-7201 namespace, a Vyper mapping, a
separate storage contract, or a packed or share-based word.

## Fix

Ask the fork which storage words `balanceOf()` reads instead of guessing.

New functions in `eth_defi/provider/anvil.py`:

```python
def find_erc20_balance_storage(web3, token_address, holder) -> ERC20BalanceStorage
def set_erc20_balance_on_anvil(web3, token_address, holder, amount, storage=None) -> ERC20BalanceStorage
```

`ERC20BalanceStorage` is a `dataclass(slots=True, frozen=True)`: the contract
holding the balance word, its key, and the balance read back after writing the
probe value P. That balance equals P when the word is the balance itself and
differs when the word is scaled.

**Finding the word**

1. Call `eth_createAccessList` for `balanceOf(holder)`. Check the result: an
   `error` in it means `balanceOf()` reverted, so the token cannot be funded.
   If the response has no access list at all, fall back to the existing
   0–19 slot probe.
2. Call `eth_createAccessList` for `balanceOf()` of an unrelated address
   (`0x…dEaD`). Keys read for both holders are shared state, such as a
   rebasing index or a pause flag, and are never written.
3. For each remaining key, starting with the token's own storage:
   - read the original word;
   - write two probe values, P and 2P, reading `balanceOf(holder)` after
     each write;
   - restore the original word in `finally`, so a failed or interrupted
     probe leaves storage unchanged.
4. Accept the key if the balance is positive, grows and doubles within one
   raw unit when the word doubles. This covers a plain balance word (**direct**) as
   well as packed flags or rebasing shares (**scaled**).
5. No accepted key: raise `ERC20BalanceSlotNotFound`.

**Writing the balance**

- Write `ceil(amount × P / balance_at_P)`, which is `amount` for a direct
  word, read the balance, and add one correction step if rounding left it
  short.
- Check that `balanceOf(holder) >= amount`. Otherwise restore the original
  word and raise `ERC20BalanceSlotNotFound`. A failed request also attempts
  to restore the word before the error propagates.

The write replaces the whole word, so any packed flags for the holder are
reset. The investor is a fresh Anvil account, and the balance and transfer
checks catch a broken result.

Provider errors (`RPCRequestError` and transport errors) propagate unchanged,
so the worker's existing fork-replacement path still handles them.

`find_erc20_balance_slot()` stays unchanged. `fund_erc20_on_anvil()` keeps
its first attempt, and falls back to `set_erc20_balance_on_anvil()` only where
it used to raise `ERC20BalanceSlotNotFound`, returning `None` instead of a
slot. No caller here or in trade-executor uses the return value. This was
added during the smoke test: the Lagoon, Ember, Morpho and 40acres Anvil
settlement drivers fund vault-side contracts through this helper, and a Monad
Lagoon vault in AUSD failed there.

### Cache

`VaultCostSimulator` keeps found storage per token in an instance dictionary.
The fork worker keeps one simulator per fork and replaces it with the fork, so
the cache never outlives the fork it was found on.

- On a hit, `set_erc20_balance_on_anvil(..., storage=cached)` writes the cached
  word and checks the balance. If the check fails, it restores the word and
  probes again.
- No negative caching: a token that cannot be funded is probed again for its
  next vault. These tokens are rare after the fix.

### Simulator

`VaultCostSimulator._deposit()` calls `set_erc20_balance_on_anvil()` instead
of `fund_erc20_on_anvil()`. `funding_balance_slot_unavailable` stays as the
reason when it raises `ERC20BalanceSlotNotFound`.

After funding, `eth_call` the token's `transfer(spender, raw_amount)` from the
investor, where `spender` is the deposit approval target. A revert or a
`false` return raises `UnsupportedVaultSimulation` with reason
`denomination_transfer_reverted`, so paused tokens such as GYD get a clear
reason. Transport errors are not caught here.

## Tests

`tests/provider/test_anvil_erc20_funding.py`:

1. **Fork test, happy path.** Ethereum at `ETHEREUM_MIDNIGHT_BLOCK` from the
   shared fork pool, with the matching `xdist_group` and per-test
   `evm_snapshot_revert`. Fund one token of each layout and assert the exact
   storage contract and the balance, then a successful `transfer()` call:
   USDC (slot 9), USDA (slot 51), crvUSD (Vyper), AUSD (packed), OUSD and
   USDN (rebasing shares, USDN needs the correction step), EURe (separate
   storage contract).
2. **Bad paths and cache, no fork.** A small in-memory fake provider that
   implements `eth_call` for `balanceOf`, `eth_createAccessList`,
   `eth_getStorageAt` and `anvil_setStorageAt`. Check that a shared word (read
   by every holder's `balanceOf()`) is never written and the token is rejected
   with `ERC20BalanceSlotNotFound`, that every probed word is restored
   afterwards, that a stale cached storage location is restored and replaced
   by a fresh probe, and that a valid cached location funds again without an
   `eth_createAccessList` request.

If a token does not exist at the test block, replace it with another token of
the same layout from the comment's table.

`tests/vault/test_cost_simulation.py`: the existing round trips keep passing
with the new funding path.

## Smoke test

Run the existing preview on every vault that failed with
`funding_balance_slot_unavailable`, one chain at a time, using
`VAULT_COST_VAULT_IDS`. Done when no vault reports
`funding_balance_slot_unavailable` except USD+ on Polygon, and the GYD vaults
report `denomination_transfer_reverted`. Other failures after funding are out
of scope: report them, do not fix them.

## Not doing

- Changing the callers of `fund_erc20_on_anvil()`.
- Funding from token holders.
- A persistent or negative cache.
- Preserving other bits of a packed balance word.

## Results (6 December 2026)

Smoke test on all 539 vault entries that failed with
`funding_balance_slot_unavailable`, saved listing of 16:56 UTC, forks at the
current chain heads:

| Chain | Vaults | Funded | Entry gas | Exit gas |
| --- | ---: | ---: | ---: | ---: |
| Ethereum | 198 | 198 | 130 | 116 |
| Arbitrum | 180 | 180 | 101 | 59 |
| Monad | 62 | 62 | 52 | 52 |
| Plasma | 57 | 57 | 42 | 37 |
| Polygon | 23 | 22 | 18 | 18 |
| Avalanche | 8 | 8 | 7 | 3 |
| Berachain | 4 | 4 | 1 | 1 |
| HyperEVM | 4 | 4 | 3 | 2 |
| Base | 3 | 3 | 1 | 1 |
| **Total** | **539** | **538** | **355** | **289** |

- The one unfunded vault is USD+ on Polygon, as expected.
- The four GYD vaults report `denomination_transfer_reverted`.
- The remaining failures happen after funding and are vault state or
  protocol issues: closed deposits (93), contract reverts (63), whitelists (9)
  and others. Out of scope here.
