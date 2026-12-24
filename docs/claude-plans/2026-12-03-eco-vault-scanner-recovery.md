# Restore HyperEVM and Avalanche vault scans

## What broke

On 2 December, HyperEVM lead discovery rejected a Buoy creation event
because Hypersync returned three populated topics and a trailing `None`.
A bounded read confirmed that shape at block `52134508`.

Avalanche attempted a GMX live catalogue refresh because the shared
chain mapping includes Avalanche. The vendored v2.2.1 live Reader
deployments only cover Arbitrum, so the refresh raised
`GMXReleaseMismatchError`. Both chains collected some prices despite
the discovery errors. The combined runs still failed and entered backoff.
[Production investigation](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1849)

## Accept Hypersync's Buoy topic padding

In the existing Buoy branch of `HypersyncVaultDiscover.process_log()`,
drop a fourth topic only when it is `None`. Validate that three populated
topics remain, then run the existing address extraction and registry
checks. Extend the existing Buoy factory-event test to exercise both the
compact and padded forms. Add a malformed case with a populated fourth
topic and keep the existing unregistered-vault assertion.
[Buoy decoder](../../eth_defi/erc_4626/hypersync_discovery.py#L276) ·
[Buoy factory-event test](../../tests/erc_4626/vault_protocol/test_buoy.py)

## Gate the scheduled GMX catalogue refresh

In the existing `fetch_and_sync_current_gmx_catalogue()` helper, look up
the chain name in `GMX_CHAIN_NAMES_BY_ID` and check its membership in
`PINNED_CONTRACTS[GMX_VENDORED_ABI_RELEASE]`. Return the existing
`None` outcome before opening the GMX database or token cache if no
compatible deployment is pinned. The helper already serves both
discovery paths. Keep the shared mapping for the historical event reader
and existing GM/GLV records. Arbitrum still goes through the normal live
sync and release validation. New Avalanche GM/GLV products need compatible
Reader deployments before live catalogue discovery can resume.
[Scheduled catalogue refresh](../../eth_defi/vault/scan_all_chains.py#L732) ·
[Pinned deployments](../../eth_defi/gmx/contracts.py) ·
[Historical GMX collector](../../eth_defi/gmx/historical_context.py)

The scanner regression runs discovery twice on each chain to cover a cache
miss and a cache hit. Both paths preserve a stored GMX row and skip live
sync on Avalanche. Both refresh the live catalogue on Arbitrum. The existing
release-guard tests cover incompatible deployments.
[Scanner discovery tests](../../tests/erc_4626/test_lead_discovery_state.py) ·
[GMX release tests](../../tests/gmx/test_contract_pinning.py)

## Verify recovery

1. Run the focused Buoy and scanner regressions in the Python 3.14 Poetry
   environment and follow the Hypersync CI instructions for discovery
   changes.
   [Hypersync CI instructions](../README-hypersync-tests.md)
2. Deploy the stamped scanner image through the existing runbook and let
   the normal loop retry. Check that HyperEVM processes the affected
   discovery range, both chains report success, and the published
   manifest ETag matches the price file. Check the incident vaults'
   price rows alongside their reader progress. Equivalent reads can
   advance the cursor without producing a price row.
   [Production runbook](../../.claude/docs/migration-scripts.md#production-runbook) ·
   [Manifest semantics](../README-vault-scan-manifest.md)
3. Check newly discovered Buoy vaults for missing early history because
   the scheduled price scan resumes from the chain cursor. A read-only
   audit of the known Buoy factory over the failed scan range
   `[51,866,852, 52,857,533)` found 15 creations absent from the production
   catalogue and raw price history. After discovery resumes, check which
   are eligible for prices and where their first retained sample starts.
   The scanner fixes use the existing state and Parquet schemas. Scope
   any confirmed gap separately with the numbered backfill workflow and
   `run_price_backfill()`, using fixed addresses and block ranges. Validate
   the repair on a copy and preserve the reader checkpoints.
   [Stateful scan start](../../eth_defi/vault/historical.py#L1204) ·
   [Backfill workflow](../../.claude/docs/migration-scripts.md#historical-price-backfills)

## ECO freshness follow-up

The scanner fixes restore chain runs. ECO's 36-hour check can still trip
on weekly polling and equivalent reads. Track this separately using Base
Clearstar's cadence transition and Monad's suppressed reads as regression
cases.
