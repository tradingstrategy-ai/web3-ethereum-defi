# Explain post-processing rebuilds

[Issue #1926](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1926) concerns the 51.4-minute cycle after deployment at 10:19 UTC on 24 December. Cleaning compared 20,761 histories but never logged dirty rows. Cleaner version 1 became 2 for the mWIN cutoff and the Monad release receipt became an input. Subsequent cycles took 36.7 and 23.4 minutes. Check what the retained checkpoints, Parquet footers and source code can establish. Avoid inferring exact historical reasons from timings.

## Changes

- Emit one concise decision per enabled native scope, including each Lighter deployment. Record action, reason and check duration. Distinguish missing source, no previous revision, builder or registry rules, source or inventory changes, Hypercore permission and catalogue checks, legacy Lighter fallback, forced work and reuse. Keep existing writer ordering, rechecks, and failure handling. Never dump a catalogue, revision vectors or paths in the new summaries.
- Explain skip, incremental update and full rebuild with a stable reason, stage timings and counts when comparable. Distinguish missing or unusable state, missing or replaced outputs, policy or schema changes, source changes and the strict dirty-row threshold (over half, including removals). Mark counts unavailable when there is no comparable snapshot. Never treat missing data as zero.
- Keep the existing fast path for identical inputs and outputs, retain full recovery for uncertain provenance, compare all three products and do not weaken the contract version or source revisions. Avoid additional I/O or full history comparisons purely for diagnostics. Narrow redundant work only where equivalence is demonstrable. No persisted format changes or migration.

## Evidence and checks

Exercise unchanged restarts, forced policy invalidation over migrated inputs, normal corrections, and interrupted publication on isolated copies. Compare hourly, daily and crypto against a full rebuild including downstream fields and timestamps at a fixed clock as applicable. Inspect native receipts from actual migration copies if available. Use production logs to verify the following hourly cycles and record cold and warm timings separately, marking incomplete historical evidence. Extend focused tests in tests/research/test_clean_prices.py and tests/erc_4626/test_native_protocol_batch_merge.py. No uploads or production changes.

## Fable 5.2 review and identified optimisation

- Historical evidence comes from existing logs and a pre-149 backup. The new messages can only be verified locally until deployment. Separate that from confirming the observed production cadence.
- The EVM writer in eth_defi/vault/historical.py reads native metadata after VaultHistoricalRead.migrate_parquet_schema() has stripped the native revision key. The 149 backup has no native receipt. Preserve this existing key in the EVM writer only for unrelated EVM changes with an unchanged source schema and untouched native partitions. Leave generic schema migration and uncertain cases conservative. Require a regression that writes through the actual EVM path and demonstrates reuse, plus invalidation for incompatible changes. Do not invent a receipt when absent. A full history fingerprint is necessary even after a policy change to seed future incremental comparisons.
- Resolve simultaneous causes by checking missing state and output provenance first, then policy, schema and history comparisons. Take stable reason codes from the actual decision and log the cause before long operations. At exactly 50% dirty use the targeted path, over 50% use the full path. The numerator sums the larger old or new count per affected history including removals, the denominator is all current published-family raw rows. Test boundary and removals. No change to existing periodic stage progress.


## Incident evidence

At 10:07:23 UTC the production EVM writer completed a Monad price pass. At 10:08:09 the scanner reported zero native skips. The raw Parquet backup immediately before [migration 149](../../migration/scripts/149-monad-native-price-backfill.py) contains no native revision key. [Migration 148](../../migration/scripts/148-monad-native-price-units.py) writes with the source schema. On master at `84e570c2a`, the generic schema migration retained the perpetuals capability registry but dropped the native revision key even for identical columns and types. The EVM writer then looked for the key on the migrated table. This reproduces a way to lose every native receipt before the restart. There is no earlier preserved receipt proving the precise moment of loss. All six logged checks through 12:22 that followed a non-zero EVM write count skipped zero scopes. Seven of the eight checks with zero EVM writes skipped at least one scope. The 10:23 restart was the exception.

The 10:19:21 cycle had no EVM writes. At 10:23:45 it skipped zero native scopes and rebuilt 3,119,436 rows in 12.1 minutes. A missing receipt requires a rebuild of every enabled source present on disk, even when the source has not changed. The new writer carries existing receipts across safe EVM rewrites. A changed schema, uncertain row retention, unrecognised scopes or a write to a native partition still invalidates them. No persisted format or accessor change is needed. The normal native builder recreates an absent receipt on the next successful merge, so no numbered migration or historical backfill is required.

[PR #1911](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1911) raised the cleaner version from 1 to 2 for the mWIN basis correction. [PR #1916](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1916) added the Monad release receipt to the inputs. A version 1 checkpoint must be rebuilt. A receipt change alone requires comparing histories. The old cleaner logged 20,761 histories at 10:36:06 and then a full rebuild without a dirty count. This rules out the dirty-row threshold in the deployed code. The overwritten previous checkpoint prevents distinguishing a contract change from an additional output mismatch.

| Production cycle on 24 December UTC | Native scopes skipped | Cleaning | Whole cycle |
|---|---:|---|---:|
| 10:19 restart | 0 | Full, 910.26 s | 51.4 min |
| 11:19 scheduled | 3 | 231 stablecoin histories, 87.22 s | 36.7 min |
| 12:19 scheduled | 0 | 68 stablecoin and 7 ETH/BTC histories, 56.28 s | 23.4 min |

All three observed cycles finished within an hour. They ran before this patch and had different inputs. Compare the next deployed cycles using the [scanner guide](../../scripts/erc-4626/README-vault-scripts.md#incremental-vault-price-publication).

## Isolated verification

A production copy contained 25,919,096 rows across 34 chains. An empty-range Ethereum write took 33.53 s. The seven native scope revisions survived byte for byte. Counts, sums and XORs of full-row hashes matched per chain before and after the rewrite. The production copy reproduced the 11:19 comparison of 20,761 histories and 16,094,930 eligible rows.

For the cleaner replay, select complete histories from the post-migration copy for 10 stablecoin, 10 ETH and 10 BTC candidates and the 10 addresses from migrations 145–150 and the mWIN correction. The 40-vault extract contains 62,142 raw rows. Use the actual migrated data, settlements and release receipt. Simulate the prior version in the checkpoint, then restore version 2 and renew the receipt. This exercises the invalidation decision without reapplying successful production migrations. Replace the daily output by atomic rename without updating the checkpoint to simulate interruption.

| Local step | Action | Seconds |
|---|---|---:|
| No checkpoint | Full | 1.2223 |
| Unchanged restart | Skip | 0.0004 |
| Version and receipt change | Full | 1.1466 |
| Unchanged inputs and outputs | Skip | 0.0004 |
| Correct a single share price | Replace 1,075 of 56,435 eligible input rows | 0.4846 |
| Independent full comparison | Full | 1.4056 |
| Interrupted publication | Full | 1.5224 |
| Restart after recovery | Skip | 0.0006 |

The targeted and recovered outputs matched the independent full run in all columns, order and values for 19,309 hourly rows, 7,358 stablecoin daily rows and 17,312 crypto daily rows. With both publication clocks set to 12:00 UTC and optional external enrichments disabled, the two local listing exports matched across all 16 published records, including fees, flags, period rankings and generation timestamps. These timings describe the extract only.
