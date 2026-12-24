# Batch Enzyme Blue metadata outside Polygon

[Issue #1923](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1923) attributes 187,913 physical attempts to metadata and shared preparation on 23 December. The 24 December catalogue contains 1,752 named Ethereum, 474 Arbitrum and 159 Base candidates with only the Enzyme Blue feature. These use individual calls to resolve the share supply, comptroller and denomination. Polygon already batches all three through the same adapter.

## Evidence and change

An isolated Ethereum pilot at block 26,697,941 with four deployments, one worker and PROFILE_VAULT_METADATA_RPC=true cut cold physical attempts from 88 to 59 and warm from 64 to 58. Selector counters showed totalSupply reads and the prepared call log recorded four each of getAccessor, totalSupply and getDenominationAsset. Keep dynamic policy, fee and calcGav calls in the adapter.

- Extend the existing two-stage [metadata input preparation](../../eth_defi/vault/rpc_batch.py) for exact Blue detections on Ethereum, Arbitrum and Base only where the matched replay confirms field equality and savings. Preserve Polygon and reject other chains and ambiguous feature sets. Use identical numeric block, original proxy identity, strict token validation, batch caps and malformed-result fallback. Share no snapshot between cycles.
- Reuse the [parity harness](../../scripts/erc-4626/check-scanner-rpc-recovery.py) to support an opt-in Blue-only sample on the new chains, with a matching direct baseline. Preserve existing default checks for Euler and Polygon. Document the rerun. Cover mixed candidates, wrong source identity, malformed comptroller output and fixed-block dispatch using recorded transport tests.
- Measure cold and warm physical attempts, direct calls by selector, elapsed time and comparable fields on identical cohorts. Report preparation separately. Replay a partial pass and restart on an isolated token cache to measure repeated work. Do not change discovery, refresh policy, checkpoints, persistent fields or fee rules. No migration.
- Keep the issue open for matched seven-day windows after deployment. Separate completed and interrupted refresh attempts. A sample cannot establish fleet-wide savings.

## Fable 5.2 review

The four-vault pilot also reduced Arbitrum attempts from 90 to 61 cold and 66 to 60 warm. Base matched Ethereum. Each chain saved 12 direct reads warm and added six preparation attempts including connection work. Cold caches avoided 24 further direct token reads and needed one additional aggregate. Recheck each selector and method on at least eight deployments per chain. Enable a chain only if both complete passes return identical semantic fields with fewer physical attempts, and confirm per-fund fallback with recorded failures at each stage. The batch cap is tested separately.

At the pilot warm rate the full set would save about 3,578 attempts if all 2,385 candidates ran once, about 1.9% of the recorded metadata day. This is a scale comparison only. Batch sizes, failures, weekly deadlines and the mix of chains actually due will differ.

## Matched replay

On 24 December, select the first eight named Blue deployments per chain by descending deposit count then ascending address. Pin one archive block per chain. Use one worker and fresh RPC accounting per pass. The baseline uses direct Blue reads. Each mode uses a new token cache, reopened for the simulated restart. The independent worker replay compared the catalogue fields including permissions, fees, liquidity and NAV. It compared token chain, address, name, symbol and decimals separately, excluding the detection object, cache provenance and volatile token metadata supply. All comparisons matched. Each new preparation produced all three inputs for every proxy, with no fallback in this sample.

| Chain | Block | Cache | Baseline attempts | Preparation | Remaining attempts | Total | Seconds before → after |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| Ethereum | 26,697,941 | Cold | 164 | 7 | 96 | 103 | 3.81 → 2.86 |
| Ethereum | 26,697,941 | Warm | 120 | 6 | 96 | 102 | 3.15 → 2.87 |
| Arbitrum | 536,247,486 | Cold | 171 | 7 | 99 | 106 | 6.81 → 4.39 |
| Arbitrum | 536,247,486 | Warm | 123 | 6 | 99 | 105 | 4.76 → 4.17 |
| Base | 74,504,405 | Cold | 182 | 7 | 114 | 121 | 4.81 → 3.29 |
| Base | 74,504,405 | Warm | 138 | 6 | 114 | 120 | 3.66 → 4.18 |

Warm direct getAccessor, getDenominationAsset and totalSupply calls each fell from 24 to zero. Cold totalSupply calls fell from 58 to zero including token warmup. The cold passes originally read four methods on each of 34 tokens. The new path spent two aggregates per chain plus four connection checks in preparation, and one further aggregate per cold chain for token details. Total physical attempts fell from 517 to 330 cold and 381 to 327 warm. Timing is a single observation per pass.

### Interrupted refresh

On each chain, prepare eight candidates, extract four, stop and reopen the same temporary token cache with a new connection. Select the same eight candidates again. The partial passes used 59, 61 and 59 attempts. New complete passes used 102, 105 and 120. The combined cost was 506 attempts compared with 330 for one uninterrupted cold pass. Token metadata survived. All twelve partially processed funds repeated dynamic reads. The replay models resubmission of a whole group. The production counters establish 9,821 attempts on interrupted Polygon cycle 1801 and 37,408 on 1802, but cannot attribute individual repeated candidates. No checkpoint change is justified by these counts alone.

A separate run of the committed comparison script on sixteen Ethereum candidates at block 26,697,941 saved 125 of 296 cold attempts (42.2%) and 42 of 212 warm attempts (19.8%). The script compares the listed economic fields and token identity and scale. The [operator instructions](../../scripts/erc-4626/README-vault-scripts.md) give the command.

The live `Enzyme Blue metadata batch` line reports candidates and usable accessor, supply and denomination inputs at the pinned block. Missing inputs can trigger adapter reads. Use scanner RPC accounting for physical request counts.
