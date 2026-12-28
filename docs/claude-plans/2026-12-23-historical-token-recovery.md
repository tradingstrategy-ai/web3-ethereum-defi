# Recover historical price scans after incomplete ERC-20 metadata reads

## Root cause and evidence

[PR #1910](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1910)
deployed at 21:42 UTC on 22 December 2026. Through 16:29 UTC on 23 December,
22 of 32 price phases failed across nine chains. All 22 logged a missing token
symbol. Ethereum, Base and Arbitrum lost every price attempt in that window.
The logs record 19 finished scanner cycles because post-processing can finish
after a failed chain. Ethereum discovery recovered from its gas rejections
and the next discovery pass hit the cache.

[Historical reader preparation](../../eth_defi/vault/historical.py) warms the
token cache using Multicall. It accepts partial entries such as an empty
symbol and zero decimals after a revert. With saved state, it then hydrates
both token objects through [fetch_erc20_details](../../eth_defi/token.py).
The stricter cache checks added for Blue valuation force a direct read for
incomplete entries, including recent negatives. The first call is `symbol()`.
Its revert becomes `TokenDetailError` and escapes the whole preparation loop
before historical sampling. Production traces reach both denomination and
share branches. Seven sampled failing cache keys included both direct and
bulk entries, all with missing symbols and unverified zero decimals.

An ERC-20 symbol is optional for numerical conversion. Decimals determine
the scale for assets, share supply and share price. Earlier permissive reads
could persist zero on failure. Reusing an unverified zero can corrupt prices.
The existing reader already uses the unknown USD conversion path for a
missing denomination symbol. Preserve that policy and strict adapter reads.

## Repair

1. Keep the token warmup batched. Deduplicate addresses per chain. Isolate
   malformed optional strings during permissive decoding and retain valid
   numeric data. Record successful, well-formed decimal reads using the
   existing verification flag. Preserve the daily retry of negative symbols.
2. During stateful price preparation, use the warmed scale even if optional
   fields are absent. Resolve ambiguous legacy zeros or capped bulk scales
   with a targeted ABI `decimals()` call, once per token per pass. Preserve
   native HYPE, synthetic denominations and the Arbitrum USDC.e override.
   Keep the existing share-reader restriction on 99 decimals. A reverted or
   undecodable scale defers every dependent reader. Propagate transport,
   rate-limit, storage and unexpected failures. Never log raw provider errors.
3. Allow partial publication only for routine stateful price exports. Resolve
   token eligibility before constructing the replacement mask. Exclude
   deferred addresses from deletion and sampling, including mixed-case rows.
   Merge new progress into the original saved states so the journal keeps
   the deferred entries unchanged. Report unavailable readers through
   scanner metrics and run the usual missing-reader freshness audit.
   Standalone repairs stay strict.
   Abort before publication if a majority of readers lack usable scales
   or any scale is unusable on Monad.
4. Retry at the next normal scan. Shared chain continuation uses the maximum
   committed block, so a returning reader may require a separate bounded
   address-specific repair for missed samples. Preserve historical rows and
   the existing resume rule. This change requires no data rewrite.

## Checks and rollout

- Exercise real reader preparation with seeded token data and mocked RPC.
  Cover both roles, shared failures, a genuine zero, malformed strings,
  native assets, provider outages and first-run empty state.
- Exercise the atomic writer with overlapping rows, a healthy neighbour,
  retained state and retry. Confirm degraded accounting and fail-closed
  behaviour when no reader can run. Check strict metadata regressions.
- After deployment inspect per-chain price outcomes, published rows,
  unavailable addresses, reader progress and backoff. Check the original
  nine chains and verify the Ethereum backlog advances. Compare physical
  attempts over comparable complete refresh windows after catch-up.
  Investigate any remaining gaps by vault and block range before repair.

## Review and decisions

Claude CLI (claude-fable-5-2) reviewed the plan on 23 December. The review
requested direct confirmation, a limit on partial publication and an owner
for missed samples. The revised plan above incorporates those safeguards.

- Direct read-only checks of 11 distinct failure addresses from the rotated
  and current logs found ten contracts reverting on both `symbol()` and
  `decimals()`. Soneium returned empty data at the zero address with no code.
  This wider sample includes later failures outside the 32-phase window.
- A failed subcall alone proves nothing about the contract. Confirm uncertain
  scales once per distinct address per preparation using the direct ERC-20 ABI.
  Accept genuine zero, reject malformed or out-of-range data and prevent
  uint256 overflow when encoding one share. Only confirmed execution failures
  or undecodable output qualify. Propagate transport, throttling and unknown
  errors. Do not cache a direct failure as a permanent rejection. Recheck
  next pass because token contracts can change. Keep daily symbol retries
  and preserve verified scales on failed optional metadata refreshes.
- Limit deferral to routine stateful exports including new readers. Abort if
  a majority of readers would be lost, or on any such failure on Monad where
  the archive window moves. Stateless adapters retain their own read policy.
  Keep deferred state unchanged in the merged publication journal. No reader
  state, database or Parquet schema change is needed.
- Log the role and token and record per-vault deferrals alongside the chain
  and half-open block interval in the existing RPC outcome details. Mark
  the attempt degraded, allow normal scheduling and rerun the scale check
  next pass. Scanner operations follow-up after rollout is to group these
  intervals by chain and vault and run a bounded address-specific price
  repair for recovered contracts where gaps remain. Never rewind the shared
  cursor. This PR does not run a production repair or impute unreadable data.

## Measurements before rollout

The [recording transport](../../tests/vault/test_rpc_batch.py) replayed
reader preparation from commit `ac0170074` and this fix. The comparison used
40 distinct shares, one shared denomination, saved addresses and a limit of
40 encoded subcalls per Multicall. Counts cover physical `eth_call` requests
for preparation only.

| Scenario | Before | After |
| --- | ---: | ---: |
| Cold cache, all fields present | 8 | 5 |
| Warm cache, six decimals and a recent missing asset symbol | 4 | 0 |

The warm case allowed direct metadata calls to succeed. The fixed path
keeps the symbol unknown until its daily retry. Both versions prepared
40 readers with the same numerical scales. In a separate live read-only
replay with temporary caches, all 11 logged addresses raised
`TokenDetailError` on the strict path. The historical resolver classified
all 11 as unavailable. Production totals require a post-deployment check
because restored sampling adds work that the failed scans never reached.
