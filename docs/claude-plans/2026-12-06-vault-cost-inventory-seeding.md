# Seed the first vault cost inventory on a lead discovery cache hit

Fixes [issue #1864](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1864).

## Problem

The cost stage measures a chain only when `vault-cost-simulations.sqlite` has a
published `chain_inventory` row for it. `record_chain_success()` in
`eth_defi/vault/scan_all_chains.py` calls `record_refresh()` only when
`result.lead_discovery_cache_hit is not True`. The lead discovery cache lasts
seven days by default, so after a new deployment, or after adding a chain, each
chain waits for its next cache expiry before it gets its first inventory. On
6 December 2026 the production scanner had six chains due and recorded one
inventory. Nothing in the log or the README explains the wait.

## Goal and non-goals

- Every chain gets its first inventory on its first successful scan with vault
  discovery enabled, whether or not the lead discovery cache was hit.
- Later inventories still follow catalogue refreshes only. This is the
  deliberate design from `docs/claude-plans/2026-12-05-vault-cost-simulation.md`
  and does not change.
- The log says, per scanned chain, whether an inventory was recorded and why.
- The README states the dependency on the lead discovery cache.

Not in scope: recording an inventory on every scan, changing the
`_due_directions()` remeasurement cutoff, a database migration (the schema is
unchanged and existing rows stay valid), or any new configuration option.

## Changes

### 1. `eth_defi/vault/cost_worker.py`: `record_refresh()`

Add a keyword argument `only_if_missing: bool = False` and return a `bool`
telling the caller whether a generation was recorded.

- `only_if_missing=False` (catalogue refreshed): the current upsert, which
  inserts the row or increments `refreshed`. Returns `True`.
- `only_if_missing=True` (cache hit): `INSERT ... ON CONFLICT (chain_id) DO NOTHING`.
  Returns `cursor.rowcount == 1`, so `True` only when this call created the
  chain's first row. An existing row, published or still pending, is left
  untouched.

One atomic SQL statement decides the outcome, so there is no separate
"does a row exist" read and no race with the exporter.

Move the `try/except (OSError, sqlite3.Error)` out of `record_refresh()` into
the scanner caller (change 2), so the caller can log the store failure as a
distinct outcome instead of mistaking it for "inventory already exists". The
scanner is the only caller. Update the docstring to describe the new argument,
the return value and that store errors propagate.

### 2. `eth_defi/vault/scan_all_chains.py`: `record_chain_success()`

Change the inventory lines inside the existing closure; no new function. The
existing guard stays: `chain_id is not None and chain.scan_vaults and result.vault_scan_ok`.
Inside it, with exactly one log line per chain:

| Condition | Action | Log line |
| --- | --- | --- |
| cache hit is not `True` | `record_refresh(data_dir, chain_id)` | INFO `Cost inventory recorded for Base: catalogue refreshed` |
| cache hit, call returns `True` | `record_refresh(..., only_if_missing=True)` | INFO `Cost inventory recorded for Base: first inventory seeded on lead discovery cache hit` |
| cache hit, call returns `False` | same call | INFO `Cost inventory not refreshed for Base: lead discovery cache hit` |
| `OSError` or `sqlite3.Error` | caught here | `logger.exception("Cost inventory not recorded for %s: store error", ...)` |

All lines start with `Cost inventory` so `grep 'Cost inventory' scan-all-chains.log`
shows the outcome per chain and tick. The store error is caught before
`on_item_success` and the settlement update, because cost estimation must not
interrupt scanner bookkeeping.

`lead_discovery_cache_hit is None` (a scan path that does not report the cache)
keeps today's behaviour and counts as a refresh.

The trigger is unchanged: `record_chain_success()` runs, on both the initial
and the retry path, only when the chain's overall status is `success`. A chain
whose discovery succeeded but whose enabled price scan failed is not seeded in
that tick and waits for its next successful scan, as it does today for a
refresh. Recording outside that gate is a separate behaviour change and is
left out.

No change is needed downstream. A seeded row has `refreshed=1, published=0`,
which `pending_refreshes()` already picks up. Post-processing runs after the
chain scans in the same tick, so the top-vaults export publishes the seed
through `complete_publication()` and `simulate_published_vault_costs()`, which
receives every configured discovery chain, measures it in that tick. If the
upload fails or is skipped the seed stays pending and the next successful
publication picks it up without another scan of that chain. On a cache hit the
scanner reloads the persisted catalogue, so the published candidate list is
complete.

Production needs no repair step or migration: after the fixed image is
deployed, each chain without a row is seeded on its next successful scan.

### 3. `scripts/erc-4626/README-vault-scripts.md`

In [Vault transaction cost simulation](../../scripts/erc-4626/README-vault-scripts.md#vault-transaction-cost-simulation), add a short paragraph after "As its final stage ...":

- A chain's first inventory is recorded on its first successful scan with
  vault discovery enabled, so chains enter coverage as their scan cycles come
  due (`SCAN_CYCLES`), not all on the first tick.
- Later inventories are recorded only on a
  [lead discovery cache](../../scripts/erc-4626/README-vault-scripts.md#lead-discovery-cache)
  miss: expiry (`LEAD_DISCOVERY_STATE_TIMEOUT`, seven days by default), forced
  discovery or invalidation. A vault that newly qualifies between refreshes
  waits for the next one.
- How to check: `grep 'Cost inventory' scan-all-chains.log` for per-tick
  outcomes, and a query for the store:

  ```shell
  sqlite3 "$PIPELINE_DATA_DIR/vault-cost-simulations.sqlite" \
    "SELECT chain_id, refreshed, published, completed_at FROM chain_inventory ORDER BY chain_id"
  ```

  `published > 0` means the inventory has been handed to the cost stage. It
  does not mean measurements exist: the candidate list can be empty, and
  attempts can fail or be in retry backoff.

Reword "The first scan can take longer because every eligible vault is due" to
refer to the first scan of each chain, and add that the cost stage has no time
budget, so a tick that measures several chains for the first time can exceed
the usual cycle length. State that only chains whose scan succeeds with vault
discovery enabled log a `Cost inventory` line, and that a failed scan seeds
nothing until the next successful one.

### 4. `CHANGELOG.md`

One `fix:` line dated 2026-12-06 referencing #1864.

## Tests

Two tests in `tests/vault/test_cost_worker.py`, using a real SQLite store.

1. **Seeding in the store.** On an empty store `record_refresh(tmp_path, 1, only_if_missing=True)`
   returns `True` and `pending_refreshes()` reports generation 1; a second
   seeding call returns `False` and leaves the generation at 1; after
   `complete_publication()` a seeding call still returns `False` and
   `pending_refreshes()` stays empty, so a cache hit never republishes an
   existing inventory; a plain `record_refresh()` then returns `True` and makes
   generation 2 pending.
2. **Scanner seeds on a warm cache.** Run `run_scan_tick()` twice for one
   chain with `scan_chain` stubbed to return a successful `ChainResult` with
   `lead_discovery_cache_hit=True`, following the stubbing pattern in
   `tests/vault/test_scan_manifest.py`. The stub exists because a real chain
   scan needs RPC access. Post-processing is skipped with
   `skip_post_processing=True`, so the seed stays pending for inspection, and
   `capsys` keeps the tick's JSON-RPC usage report out of the test output.
   Assert that after the first tick `pending_refreshes()` is `{1: 1}` and the
   log has the "first inventory seeded" line, and that after the second tick
   the generation is still 1 and the log has the "not refreshed" line.

The exporter's acknowledgement of a pending generation is already covered by
`test_publish_cost_inventory_after_completed_upload` in
`tests/vault/test_cost_worker.py` and does not depend on which scan outcome
created the row, so it gets no new test.

Run with:

```shell
source .local-test.env && poetry run pytest tests/vault/test_cost_worker.py
```

## Review

Reviewed with Codex CLI (`gpt-6.2-sol`, read-only) on 2026-12-06: no blocking
findings. Applied: kept the logic in the existing closure instead of
extracting a helper, dropped an unreachable "vault scan did not succeed" log
branch, stated the overall-success trigger precisely, replaced the helper
unit test with a `run_scan_tick()` test, and tightened the README wording on
what `published > 0` means.

## Files touched

- `eth_defi/vault/cost_worker.py`
- `eth_defi/vault/scan_all_chains.py`
- `scripts/erc-4626/README-vault-scripts.md`
- `tests/vault/test_cost_worker.py`
- `CHANGELOG.md`
