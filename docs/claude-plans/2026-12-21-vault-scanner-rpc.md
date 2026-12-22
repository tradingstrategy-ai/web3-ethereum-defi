# Reduce JSON-RPC requests in the vault scanner

Restore Ethereum discovery and price coverage first and start profiling
Polygon metadata alongside it. Then limit cache invalidation and batch the
most expensive remaining metadata reads. Add classification checkpoints if
replay is still costly. Keep historical sampling, TVL admission and refresh
deadlines unchanged. The final section records which changes are implemented
and which checks still require production measurements.

## Production baseline

The scanner recorded **764,141 physical JSON-RPC attempts** across 24 chains
for cycles starting 14–20 December 2026 UTC. This includes retries and failed
attempts. A Multicall carrying 100 reads counts as one attempt. Hypersync,
REST, clients outside phase accounting and provider billing weights are
outside this measure. [Counter definitions](../../eth_defi/provider/rpc_counter_comparison.py)

| Operation | Attempts | Share |
|---|---:|---:|
| Metadata extraction | 282,768 | 37.0% |
| Historical reading, including preparation within the operation | 241,740 | 31.6% |
| Feature probes | 154,599 | 20.2% |
| TVL admission | 57,778 | 7.6% |
| Other, including batched metadata inputs | 27,256 | 3.6% |

Ethereum used 253,932 attempts. Its 18 failed discovery phases used 99,168
feature probes and its 12 failed price phases used 105,224 historical
requests. These 204,392 attempts (26.7% of the fleet) measure work exposed
to failures. Successful recovery will still require productive reads and
catch-up work. Each of the 30 terminal errors in the rotated
`/root/vault-scanner/web3-ethereum-defi/logs/scan-all-chains.log*` files
reported `revert: OutOfGas(Basic)`. Three price failures occurred at 33
subcalls and the rest at 100. Include the first hour of 21 December when
checking the logs because the last cycle crossed midnight.

## 1. Recover a rejected Multicall at the same block

- Reproduce one discovery failure (Ethereum block 26,677,808 on 21 December)
  and one price failure (26,677,572) using the logged inputs in an isolated
  harness. Strip headers and endpoints. Bisect at the original block with
  a bounded request budget, recording provider labels, sizes, selectors and
  outcomes. Check whether a singleton fails, only larger aggregates fail,
  or responses vary by provider. The error spelling explains why recovery
  stops, while the underlying cause of gas exhaustion remains open.
- Teach `is_multicall_gas_error()` to recognise the observed code 3 message
  `revert: OutOfGas(Basic)` case-insensitively alongside the existing gas
  spellings. Match the provider error, keeping ordinary contract reverts
  and individual unsuccessful subcalls on their existing paths.
  [Gas detection and exception routing](../../eth_defi/event_reader/multicall_batcher.py#L219)
- Reuse `fetch_multicall_batch_with_retries()`. Retain completed results
  in order and split only the unread suffix at the original block. Preserve
  provider rotation, archive-gap handling, the retry ceiling and the stricter
  HyperEVM greylist rules. If recovery exhausts the budget, fail the regular
  batch, log an error with a redacted provider label, chain, block, batch size
  and retry count, and retain chain backoff. A reproducible singleton failure
  blocks rollout until a working provider or reviewed adapter fix restores
  that read. Never infer a broken vault from a rejected aggregate.
  [Retry loop](../../eth_defi/event_reader/multicall_batcher.py#L1779)
- Drive both discovery and historical reads with a recording transport.
  Return the raw code 3 payload at size 100, succeed on the first 33 reads,
  then reject the next 33. Assert the next request starts at index 33,
  all 100 results match the reference in order, and the eight aggregate
  attempts have sizes `100, 33, 33, 16, 16, 16, 16, 3`. Count provider
  verification separately. With the default five retry rounds, successive
  rejections at the start give limits `100, 33, 16, 8, 4, 2`. Test mixed
  timeouts and gas failures against that shared ceiling. Use the diagnostic
  harness for deeper bisection. Assert exhaustion publishes neither partial
  price rows nor advanced reader state. Cover a normal code 3 revert, a
  served inner revert and the isolated lane.
  [Batch tests](../../tests/event_reader/test_multicall_batcher.py) ·
  [Greylist tests](../../tests/event_reader/test_hyperevm_multicall_greylist.py)
- If gas rejection persists, compare Ethereum limits of 100, 40, 32 and 16
  on the same recorded workloads and bounded fixed-block provider reads.
  Include retries and elapsed time. Adopt a chain-specific limit only if
  it reduces attempts with identical results and meets the scan interval.
  Avoid a global reduction based on a single expensive target.

## 2. Resume classification after a late failure

After recovery, measure repeated feature attempts for previously completed
groups on the same chain and signature over a full refresh window. Log
completed address counts and group request counts on a bounded replay to
estimate recoverable work. Implement staging only if avoided replay exceeds
the additional requests from group boundaries and a timed trial still fits
the scan interval. Defer it if failures disappear.

The scanner already commits complete Hypersync event ranges before feature
probes. `probe_vaults()` accumulates all results before yielding ordinary
addresses. Saving each yielded detection alone would recover little work.
[Lead scan](../../eth_defi/erc_4626/lead_scan_core.py#L354) ·
[Probe collection](../../eth_defi/erc_4626/classification.py#L2077)

1. Split the pending generic addresses into deterministic groups, initially
   250 unique lower-case addresses each. Keep existing Multicall packing
   within a group. Validate the complete expected set of probes per address
   after chain filtering, including served reverts. Reject missing, duplicate
   or unexpected results. Preserve special deployments, factory overrides,
   current permissions and greylist routing. Measure worker setup and partial
   batches before choosing the group size.
   [Discovery dispatch](../../eth_defi/erc_4626/discovery_base.py#L1074)
2. Under the scanner writer lock, atomically save completed groups in a
   separate per-chain staging file shared by both scanner entrypoints.
   Bind it to a digest of the committed classification cache before the pass.
   Key by chain, lower-case address and classifier signature, independent
   of group boundaries. Include schema, first-seen block, configuration
   count, original check time, expiry and source block. Retain complete
   positive and negative generic observations. Before staging, compare each
   group with the committed cache using the existing mass regression check.
   Withhold suspect groups from staging and re-probe them after interruption.
   Reuse validated entries on ordinary current-state retries across advancing
   heads while valid, rebuilding activity from the latest cumulative leads.
   Reject entries for absent or changed candidates, future blocks, expired
   observations or incompatible provenance. Bypass staging on explicit
   historical ranges and forced refreshes. Start with Ethereum and exclude
   special factory paths from reuse.
3. Keep resumed entries separate from ordinary cache hits. Run duplicate
   identity checks and `check_mass_broken_reclassification()` on the full
   pass, comparing **all resumed and newly classified entries** with the
   previous committed cache. Discard suspect staging on a guard failure.
   Publish the validated classification cache atomically, then remove
   staging. Reject a mismatched base digest after a crash or restore.
   Quarantine malformed staging with a warning and redo the pending work.
   Continue through the existing pending metadata queue and save the
   discovery completion receipt only after successful reconciliation.
   [Reclassification guard](../../eth_defi/erc_4626/lead_scan_core.py#L70) ·
   [Completion receipt](../../eth_defi/vault/scan_all_chains.py#L886)
4. Interrupt a three-group scan in group three and retry at a later head.
   Assert zero repeat probes for the two valid groups and compare the
   catalogue with an uninterrupted scan on identical inputs. Exercise
   a split address, corrupt staging, an intervening signature change or
   expiry, new leads shifting group boundaries, one-shot to looped restart,
   a mass regression spread across groups and a crash between publication
   and cleanup.
   Check that replay preserves original expiry and event coverage.
   [Lead scan tests](../../tests/erc_4626/test_lead_scan_core.py)

## 3. Limit invalidation to affected chains

The deployed classifier hashed its entire source file, including comments. The outer
discovery receipt, feature cache and metadata scheduler all depend on the
result. On 15–16 December, Polygon refreshed metadata twice (52,092 and
52,016 attempts) and Base three times (76,917 combined). Base first hit
weekly expiry. The next two refreshes on both chains followed classifier
changes. The logged hashes match the source and version at
[Pallas on Arbitrum](https://github.com/tradingstrategy-ai/web3-ethereum-defi/commit/1ae22a27e211ba62e510d6fa678e2f72f881622c)
(`cb5af275`) and [AlphaPrimer on Arbitrum](https://github.com/tradingstrategy-ai/web3-ethereum-defi/commit/dd0f0b5c20e09a0ca4a5e74c5ee00aa36afe59ab)
(`7ed0575f`). Those changes invalidated 5,910 then 5,987 Polygon entries
and 14,398 then 14,419 Base entries. Replay both changes to count which
metadata reads were independently due before estimating savings.
[Classifier signature](../../eth_defi/erc_4626/classification.py#L2064) ·
[Discovery signature](../../eth_defi/erc_4626/lead_discovery_state.py#L141)

- Use a shared rules version and a canonical per-chain registry digest.
  Move deployment-specific branches, lead additions and adapter mappings
  into reviewed registry data. Check normalised executable code, common
  probes and imported dependencies in CI, requiring a version bump for
  shared behaviour changes. Treat uncertain dependencies as global.
  Test cross-chain address collisions and preserve precedence. Recheck
  all candidates on affected chains, including generic vaults that could
  gain a new identity.
- Pass the same effective signature through the outer receipt, staged and
  committed classifications, metadata scheduling, success and failure
  records, and pending recovery. Preserve the no-argument global signature
  for callers without a chain. Audit every cache writer for an explicit
  chain ID. Reconcile stale pending features before dispatch, including on
  cache hits. Only reuse fresh metadata after reclassification when features,
  adapter identity and metadata behaviour version all match. Include that
  version in the inner scheduling decision. Refresh on unknown provenance,
  expired deadlines, missing rows or operator force.
  [Metadata scheduling](../../eth_defi/vault/rpc_scan_state.py#L225) ·
  [Pending recovery](../../eth_defi/erc_4626/lead_scan_core.py#L612)
- Ship a compatibility reader first. Map only an exact, reviewed legacy
  hash to equivalent effective signatures and test the mapping against
  the old classifier. Roll back to that reader. Budget a cold refresh for
  any unrecognised version in either direction. Add a numbered migration
  for persisted metadata provenance and accessor changes, preserving
  timestamps, pending candidates and prior rows. Disposable staging starts
  empty and requires no conversion.
  Test a comment edit, an Arbitrum-only deployment change, a global
  rule change, an old multi-chain receipt and an interrupted upgrade.
  Run two idle cycles and require zero extra generic probes and metadata
  reads on unaffected chains with fresh caches. Verify due work still runs.
  [Receipt tests](../../tests/erc_4626/test_lead_discovery_state.py) ·
  [Metadata recovery tests](../../tests/erc_4626/test_rpc_metadata_recovery.py)

## 4. Profile and batch Polygon metadata

- Measure a bounded Polygon refresh first. Aggregate physical attempts by
  adapter, RPC method and four-byte selector for direct contract reads in
  the metadata worker. Use worker-local attribution, merge once on success
  or failure and keep unknown calls explicit. Count shared Multicalls once
  in `metadata_inputs`. Record subcall mix separately. Reconcile totals
  with existing phase counters and keep addresses, URLs and payloads out
  of diagnostics. Use aggregate logs to avoid changing the accounting schema.
  [Metadata worker](../../eth_defi/erc_4626/scan.py#L674) ·
  [Physical attempts](../../eth_defi/provider/fallback.py#L617)
- Start batching with the largest group of equivalent direct reads if
  bounded replay projects at least 10% fewer combined Polygon metadata
  attempts. This is a proposed threshold. Stop after profiling if the
  opportunities are too dispersed. Extend
  the existing generic ERC-4626, Morpho and IPOR snapshot path only for
  reviewed adapter methods. Reuse raw inputs at one chain, address and
  block. Retain specialised accounting, dynamic flags, permissions, token
  conversion and existing fallback for missing or malformed results.
  Apply the same preparation to initial discovery and pending recovery.
  [Shared snapshots](../../eth_defi/vault/rpc_batch.py) ·
  [Adapter guide](../../.claude/docs/vault-integration.md)
- Compare direct and prepared reads at identical blocks with independent
  cold and warm caches. Check token identity and decimals, NAV, supply,
  fees, liquidity, utilisation, permissions, flags and stale markers.
  Require fewer combined input and extraction attempts, including fallback
  and warmup, with identical records and queue outcomes. Repeat on Base
  and Arbitrum where the chosen adapter is used.
  [Batch tests](../../tests/vault/test_rpc_batch.py) ·
  [Parity harness](../../scripts/erc-4626/check-rpc-batch-parity.py)

## Rollout and acceptance

Use the [October validation](../performance/2026-10-23-scanner-rpc/validation.md)
as a guide for isolated replays. Follow the [Hypersync test rules](../README-hypersync-tests.md)
for discovery changes. Use temporary data and recorded timestamps. Follow
the [migration runbook](../../.claude/docs/migration-scripts.md) for any
persisted accessor change, data repair or fixed-scope historical gap backfill.

1. Before deployment, compare committed reader progress with expected
   sample blocks. Time a bounded catch-up on a copy. Use normal resume
   for pending blocks within the scan budget and a fixed-scope numbered
   backfill for skipped history or a backlog exceeding one scan interval.
   Verify the first recovered Ethereum discovery and price runs, the last
   published source blocks, missing hourly samples and the next scheduled
   run. Investigate gaps against expected reader cadence. Record catch-up
   volume and cold refreshes separately from steady operation.
2. Establish a new baseline after Ethereum catches up. Profiling and
   offline replays can overlap this window. Compare each behavioural
   change with the preceding stable window, reusing its measured result
   as the next baseline. Compare read-only snapshots of
   `/root/.tradingstrategy/rpc-tracking.duckdb`
   for matched windows of at least seven complete UTC days spanning a
   metadata refresh each. Use `vault_rpc_api_calls` for totals and
   `vault_rpc_operation_calls` for their breakdown. Group by chain, phase,
   cycle date and number before matching outcomes. Report mixed outcomes
   separately. Compare attempts per day, per completed refresh and per
   published observation alongside failed and degraded cycles, eligible
   vaults, price freshness and elapsed time.
3. Accept recovery on restored coverage. Accept each optimisation on a
   reduction in its targeted requests for equivalent completed work.
   Revert the affected change if observations differ, retries lose work,
   or freshness declines. Preserve the catalogue, price history, timestamp
   caches and `reader-state.pickle`. Older code can ignore staging and
   rebuild incompatible cache entries through normal discovery.

## Plan review

Claude CLI reviewed the draft and revision with `claude-fable-5-2` on
21 December 2026. The review prompted the fixed-block gas investigation,
conditional checkpointing, compatibility rollout and measurement criteria.
The final review of the plan text found no blocking issues.

## Implementation and measured verification

The scanner handles the recorded code 3 gas error through its existing
bounded retry path. The classification key scopes the reviewed Pallas and
AlphaPrimer address registry and the Pallas deployment leads by chain.
Shared rules still invalidate all chains. Matching legacy keys retain their
original discovery deadlines. An early reclassification carries the earliest
outstanding metadata deadline into the new discovery receipt. It also
refreshes Onyx deposit permissions from the current detection.

[Migration 144](../../migration/scripts/144-vault-metadata-rpc-provenance.py)
matches the source block of the completed scan and its shared check time
for failed observations. It also recognises subsequent pending retries.
The scanner records the check time before writing the completion receipt.
Using receipt time alone would have skipped all 6,002 Polygon observations.

On disposable copies from Polygon, Base and Arbitrum, preview and apply
both identified 29,249 observations. All retained their original deadlines,
none became due on 21 December, and the catalogue was byte-for-byte unchanged.
These checks covered existing scheduling records only. The migration creates
no entries for catalogue rows without a scheduling record. Before deployment,
review the migration and follow the [production runbook](../../.claude/docs/migration-scripts.md#production-runbook)
to stop writers, preview and apply with the same commit-stamped Compose image.

Run the manual check with the supplied archive RPC environment and a readable
copy of the 21 December scanner log. It uses two exact source blocks and
prints physical attempts, aggregate requests and resulting subcall coverage.

```bash
source .local-test.env
SCANNER_RPC_LOG=/root/vault-scanner/web3-ethereum-defi/logs/scan-all-chains.log \
  poetry run python scripts/erc-4626/check-scanner-rpc-recovery.py
```

In each before/after pair, the first aggregate receives the recorded error
through the provider boundary. Later attempts use the configured live archive
providers. The successful values and all subcall success flags matched an
independently read small-fragment reference. The discovery batch had 2
successful feature probes and 98 served reverts. The historical batch had
94 successful subcalls and 6 served reverts. The unmodified live provider
responses also let the patched reader complete both payloads.

| Ethereum payload | Block | Before attempts | After attempts | Returned subcalls before → after |
|---|---:|---:|---:|---:|
| Discovery | 26,677,808 | 3 (1 aggregate) | 59 (52 aggregates) | 0 → 100 |
| Historical prices | 26,677,572 | 3 (1 aggregate) | 17 (12 aggregates) | 0 → 100 |

On a repeat run, the historical batch completed in 8 attempts including
5 aggregates. The discovery count stayed at 59. Live providers can accept
different fragment sizes even at the same block. Both runs returned the
same success flags and successful values.

These attempts measure recovery of one failed batch each. Full-scan
request savings depend on how much completed work the scanner otherwise
repeats after each aborted phase.

The Polygon profile covered 32 vaults across eight families and attributed
all 416 direct metadata attempts. The largest repeated groups included
ERC-20 token and supply reads and Enzyme Blue contract inputs. Euler EVK
now uses shared ERC-4626 inputs. Polygon Enzyme Blue reuses the VaultProxy's
comptroller and supply, then batches denomination reads against the paired
comptroller at the same block. Both paths reuse the existing token warmup
and preserve adapter-owned fees, permissions and liquidity logic. A token
with missing or malformed metadata is skipped during warmup so its adapter
can read it directly. Before using a cached zero as the scale for a Blue
valuation, the strict reader checks that it came from a successful decimals
read. Older cache entries with an ambiguous zero are checked on demand.
[Metadata batch preparation](../../eth_defi/vault/rpc_batch.py)

Use a trusted local copy of the metadata catalogue to repeat the matched
Polygon check. Both passes run the current scanner code. The baseline
disables only the new Euler and Enzyme Blue batching, keeping the previous
generic, Morpho and IPOR batching. Base uses chain ID 8453 and Arbitrum uses 42161 through
`SCANNER_RPC_METADATA_CHAIN_ID`. Each mode has an independent token cache
and the warm pass repeats its own cold pass.

```bash
source .local-test.env
SCANNER_RPC_METADATA_CATALOGUE=/path/to/vault-metadata-db.pickle \
SCANNER_RPC_METADATA_BLOCK=99449838 \
  poetry run python scripts/erc-4626/check-scanner-rpc-recovery.py
```

| Chain and cohort | Block | Cold attempts before → after | Warm attempts before → after |
|---|---:|---:|---:|
| Polygon, 32 vaults | 99,449,838 | 426 → 349 (18.1% fewer) | 271 → 242 (10.7% fewer) |
| Base, 16 Euler vaults | 73,452,803 | 290 → 117 (59.7% fewer) | 186 → 111 (40.3% fewer) |
| Arbitrum, 16 Euler vaults | 535,449,017 | 318 → 133 (58.2% fewer) | 202 → 127 (37.1% fewer) |
| **All 64 vaults** | | **1,034 → 599 (42.1% fewer)** | **659 → 480 (27.2% fewer)** |

The counts include shared preparation, checks within each pass and direct
extraction. The one-off endpoint validation and automatic block selection
are outside the comparison. The checked metadata fields, including token
addresses and decimals, matched for every pair. Set
`PROFILE_VAULT_METADATA_RPC=true` with `LOG_LEVEL=info` to collect the
adapter and selector aggregates in a scheduled scanner run.
[Manual scanner check](../../scripts/erc-4626/check-scanner-rpc-recovery.py)

The deployment and catch-up rehearsal are rollout steps. The feature probe
now reports fully served candidates when a pass aborts. Use those counts to
decide whether the checkpoint in section 2 is warranted after the first
complete refresh window. Compare production snapshots only once the scanner
has caught up. [Production counter comparison](../../scripts/erc-4626/compare-rpc-counters.py)
