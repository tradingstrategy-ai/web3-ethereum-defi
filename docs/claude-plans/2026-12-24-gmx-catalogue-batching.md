# Batch Arbitrum GMX catalogue reads

[Issue #1924](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1924) records 349 physical requests on consecutive discovery cache hits. Replay the 170-product catalogue with an isolated token cache, a fixed token registry and numeric blocks 536,147,188 and 536,247,486. These are comparison blocks near the two price passes. Discovery's cached lead cursor does not identify the live GMX block.

## Evidence

At both blocks the original sync issued two getMarkets pages, one getGlvInfoList, 170 getBool and 170 totalSupply requests. No token metadata calls were needed on the copied warm cache. Five connection and block requests brought each replay to 348. Passing an explicit block omits the live head lookup. Existing rows were updated in memory only.

## Implementation and checks

- Preserve Reader and GlvReader pagination and all product discoveries. Use bounded ABI-backed Multicall for independent GM market flags at a single numeric Arbitrum block. Retain the short-circuit GLV component check, which stops at the first available component, including disabled and empty cases. The tiny GLV set offers little saving. Keep other chains and unsupported blocks on their direct path.
- Batch GM and GLV share supply in the sync. Reuse scoped snapshots with exact chain, proxy, adapter and block identity and the normal share token conversion. Never trust cached ERC-20 supply. Use the same Web3 connection and physical accounting. Respect configured limits and keep each response mapped to its input.
- Fall back to the original direct read only where the response is missing, malformed or reverted. Do not mask transport failures or flood a failing provider. Preserve existing per-row recovery, disabled product handling, token registry fallback and first-seen dates. Check new listings and changing availability and supply across refreshes.
- Cover ABI payloads, bounded calls and failed individual reads with a recording transport. Compare every field in both complete catalogue passes against the direct path using the same clock, starting database and registry. Record counts and elapsed time. The discovery schedule and independent event collector stay unchanged. No persisted field change or migration. Confirm production cache-hit counts and continued event collection on two subsequent cycles after deployment.

## Fable 5.2 review

The [cache hit](../../eth_defi/vault/scan_all_chains.py) already reads the head once and passes its number to the sync. Use that L2 block for every page, aggregate and fallback. Never compare it with the L1 block returned by the aggregate. The only snapshot consumer is the same sync's create_vault_scan_record call for that share token. Ten supplies changed between comparison blocks. Never reuse snapshots across passes.

Reject truncated batches or transport failures before any row update. Keep direct retry limited to specific failed subcalls, using bounded chunks and preserving normal failure handling. Avoid converting a failed aggregate into a fan-out of direct calls. With 167 GM, three GLV and a limit of 100, target three Reader pages, three GLV flags and four aggregates plus connection and block costs on the warm cache. Verify actual counts separately. Include new product and cold token metadata coverage.

## Reproduction

The 24 December production [RPC database](../../eth_defi/provider/rpcdb.py) recorded 349 discovery preparation attempts in both Arbitrum cycles. The separate historical phase inserted 17 GMX observations in 1806 and 13 in 1810. The comparison uses the blocks immediately before the price scans' exclusive ends. The production catalogue block itself was not stored in these outcome metrics.

For each pass use four row workers, a copy of the warm token database, the same catalogue rows and one frozen 138-entry index token registry. Fix the update clock so every output field, including detection times, can be compared. There were 150 enabled GM products, 17 disabled GM products and three enabled GLVs. The only inter-block change in the direct reference was the share supply of ten products.

As a separate cold discovery case, remove one market from the in-memory catalogue and its share from the isolated token database. With an unavailable registry, require the same 169 existing names, one new product first seen at block 536,247,486, and the same new share token fields, including its cold symbol, name, scale and supply.

## Replay results

| Arbitrum block and cache | Direct attempts | Batched attempts | Direct seconds | Batched seconds |
| --- | ---: | ---: | ---: | ---: |
| 536,147,188 warm | 348 | 15 | 12.38 | 2.66 |
| 536,247,486 warm | 348 | 15 | 8.58 | 2.39 |
| 536,247,486 one new listing | 352 | 19 | 9.63 | 3.18 |

Every key and field matched the corresponding direct control on each pass. Both warm passes issued two getMarkets calls, one getGlvInfoList, three direct GLV getBool calls and four Multicalls. Each pass also recorded three eth_chainId, one web3_clientVersion and one eth_getBlockByNumber attempt. The one new listing needed four additional ERC-20 metadata calls in both modes. Physical RPC attempts count one aggregate as one request. Provider billing may differ.

The separate live historical integration case observed a GM value and supply event at block 305,647,934 and wrote one price row with the expected share price. Production follow-up should compare two new cache hits, noting the actual product count, component flags tested and any new tokens.

`GMX catalogue batch` reports usable flag and supply subcalls plus planned direct fallbacks at the pinned block. `GMX V2 catalogue sync` confirms the catalogue update and reports the number of supplied snapshots. These are counts of subcalls and snapshots. Physical attempts are recorded in scanner RPC accounting.
