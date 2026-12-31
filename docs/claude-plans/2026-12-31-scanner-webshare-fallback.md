# Complete vault scanner cycles when Webshare proxies fail

## Incident

On 31 December 2026 the live Hyper-AI executor stopped at 08:00 UTC. It had waited eight hours for HyperCore prices covering the 00:00 decision slot, and they never arrived.

The scanner reads HyperCore vaults through [Webshare](https://www.webshare.io/) proxies. Since the scan of 29 December 18:15 UTC, Webshare has answered `402 Payment Required` whenever the scanner asks it to open a tunnel. Calling `api.hyperliquid.xyz` directly from the same host works.

| Scan finished (UTC) | Proxies at start | Vaults read | Duration |
| --- | --- | --- | --- |
| 29 December 14:15 | 13 usable | 548 of 548 | 2 minutes |
| 29 December 21:44 | 13 usable | 0 of 548 | 209 minutes |
| 30 December 01:48 and 05:49 | all blocked, direct | 548 of 548 | 21 minutes |
| 30 December 10:57 and 16:24 | 2 and 1 usable | 0 of 548 | 90 and 62 minutes |
| 30 December 21:11 | all blocked, direct | 548 of 548 | 21 minutes |
| 31 December 03:13 and 08:45 | 2 and 1 usable | 0 of 548 | 95 and 69 minutes |

Every scan since then succeeded only if all 100 proxies were already blocked, because `load_proxy_rotator()` then returns no proxies. As soon as the 14-day block of one proxy expired, the next scan used it and failed. All failed scans were reported as a success.

The published manifest then held a HyperCore scan time of 31 December 03:14 with a newest candle of 30 December 21:08. The executor checks both values, so it correctly refused the data. A check on scan time alone would have traded on stale prices.

## Defects

1. **No direct fallback.** `HyperliquidSession.post_info()` rotates through proxies and then raises. `load_proxy_rotator()` falls back to direct access only when no proxy is usable at load time. The feed collector already makes a final direct attempt.
2. **An account problem is recorded against each proxy.** A 402 concerns the Webshare account, but every rotation blocks one more proxy for 14 days. At the 07:36 scan 99 of 100 proxies were blocked. The pool stays small after the account is repaired.
3. **Failing is slow.** A failed scan took between 62 and 209 minutes, because every vault repeats the same doomed attempts. The tick must finish before any other chain is scanned again.
4. **Throttled proxies do not rotate.** With proxies, the adapter has zero retries. A real HTTP 429 or 5xx therefore raises `RetryError`, and that branch sleeps for up to 630 seconds on the same proxy. A local HTTP server reproduced six sleeps and zero rotations. The existing tests mock `post()` with a 429 response, which the real adapter never returns.
5. **A scan that read nothing counts as a success.** `_run_hypercore_scan()` ignores the failure count. The scanner then waits four hours before trying again and advances the manifest's `last_successful_price_scan_ended_at`.
6. **A small pool is oversubscribed.** The vault detail phase starts `MAX_WORKERS` workers, 50 by default in the all-chain scanner, whatever the pool size. Each has its own limiter, so many workers on one proxy exceed the per-IP allowance.
7. **Proxy failure records are not thread safe.** Workers share one `ProxyStateManager`, which changes and serialises a dictionary without a lock. A concurrent failure can break the iteration or leave a truncated file.

## Design

### Direct fallback is opt-in (`eth_defi/hyperliquid/session.py`)

Add `direct_fallback: bool = False` to `create_hyperliquid_session()`. Only `scan_hypercore_hf_fn()` enables it. The trade history sync uses a higher request rate that has not been checked against a single IP, so it does not get the fallback. It does get the two corrections below that apply to every proxied session: it rotates on `RetryError`, and it no longer blocks a proxy for a 402. Sessions without a rotator, including live executors, do not change.

With the option enabled:

- The session creates one direct adapter with the caller's rate and normal retries. Every clone shares it, so workers falling back together stay on one limiter.
- `post_info()` goes direct when the pool is disabled, or when the current call has used its rotation budget.
- `proxy_enabled` is false once the pool is disabled. A clone made after that uses direct access only. The perp phase then takes its existing direct path: one worker with its dedicated 9 requests per second limiter.
- If the pool is disabled during the perp phase, its existing workers move to the shared direct adapter. That is slower than the dedicated limiter but cannot multiply the rate.

For every proxied session, `RetryError` now rotates without sleeping and without blocking the proxy. This is what the `post_info()` docstring already promises. Once the rotation budget is used, a session without the fallback keeps the existing outer retry policy.

### Pool health shared by all workers (`eth_defi/event_reader/webshare.py`)

Add `ProxyPoolHealth`, a lock-protected record shared by a session and its clones. Once disabled it stays disabled for that scan. The next scan loads a new rotator and tries the proxies again, so it recovers by itself once the account works.

The pool is disabled by either of:

- one HTTP 402 from the proxy tunnel, which refuses the whole account
- 10 failed proxied attempts in a row across all workers, with no success between them: connection errors, and HTTP 403, 407, 408, 429 and 5xx responses. Only a response below 400 counts as a success

Ten allows for a group of dead proxies at the start of a scan. Disabling a pool wrongly only makes the scan slower. A pool that fails often but not always is covered by the fallback of each call and by the time budget.

A connection failure is written to `ProxyStateManager` only after a request through a different proxy succeeds. That success shows that the pool works and the single proxy was at fault. When the pool is disabled, the waiting failures are dropped. An outage therefore no longer blocks healthy proxies for 14 days.

`ProxyStateManager` gets a lock and replaces its file atomically. A file that cannot be written is logged and does not fail the request. Two processes can still overwrite each other's records, as before.

### Bounded duration (`high_freq_metrics.py`, `perp_metrics.py`)

- `run_high_freq_scan()` stops reading vault details after 40 minutes and the perp phase stops after 10. Workers carry the limit in `request_deadline`, so it also ends the retries, sleeps and pagination of a vault under way. Unread vaults count as failed. Lifecycle updates and saving still run.
- The limit is approximate. Socket timeouts do not bound a response that arrives very slowly, and the wait for the rate limiter is not cut short. The catalogue request before the first phase is limited to three attempts instead.
- The scanner session uses no adapter retries and 4 outer retries. Adapter retries bypass the rate limiter and obey any `Retry-After` header. The session defaults tolerate an outage of more than ten minutes per request, which suits a live executor but not 548 vaults.
- Limit vault detail workers to the number of usable proxies.

Direct scans in production took about 18 minutes for the details of 548 vaults and 3 minutes for perp accounts.

### Report the scan honestly (`high_freq_metrics.py`, `scan_all_chains.py`)

- `run_high_freq_scan()` records attempted and successful vault counts on the returned database object.
- `_run_hypercore_scan()` merges metadata as before, then returns `failed` when nothing was attempted or fewer than 90% of vaults succeeded. Healthy scans read 548 of 548. A failed result is retried on the next hourly tick and does not advance the manifest's scan time. Post-processing still publishes the rows that were read.
- Log a warning, not a debug line, when the Webshare API itself cannot be reached.

The 90% limit reduces a risk and does not remove it. The executor checks the newest candle on the chain, so one fresh vault satisfies the candle check. The scan time check then protects it only if a mostly failed scan leaves that time alone. Coverage of the particular vaults an executor holds belongs in the executor.

## Out of scope

- Paying or changing the Webshare account.
- The daily HyperCore scanner, which has the same status defect but uses no proxies and is not used in production.
- Changing the executor's readiness check.

A failed deposit history read stored zero flows over measured values. The time limit would have made that common, so it is fixed here, in both HyperCore scanners.

These existing defects were found in review and need their own issues:

- A truncated vault catalogue from the bulk endpoint would mark missing vaults as disappeared.
- A vault counts as read even when the API returned no new candle.

## Tests

Use local HTTP servers for the transport cases, because mocks hid defect 4.

1. A 402 tunnel refusal: the call succeeds directly, the pool is disabled for sibling clones, and no proxy is blocked.
2. A real 429 through a proxy rotates without sleeping and without blocking a proxy.
3. Ten failures in a row disable the pool and block nothing. A success before that blocks only the failed proxies.
4. An exhausted rotation budget makes one direct call while the pool stays enabled.
5. Clones share one direct limiter, and concurrent fallback respects its rate by request arrival time.
6. Without `direct_fallback`, an exhausted budget still raises or returns the last response.
7. Concurrent failures leave a complete, readable state file.
8. An expired time budget ends both phases and counts unread vaults as failed.
9. `_run_hypercore_scan()` returns `failed` for 0 of 0, 0 of 10 and 8 of 10 vaults, and `success` for 9 of 10. A failed scan still merges metadata.
10. Through `run_scan_tick()`, a failed scan calls neither success callback, and a recovered scan calls both.
11. HTTP 403 from every proxy exit falls back and disables the pool.
12. A proxy that recovers does not block itself, and an unwritable state file does not discard a good response.
13. A deadline ends a request that is already retrying, and a repeated ledger page ends pagination.
14. A failed deposit read keeps stored flows, and a vault without new details still gets the TVL of the bulk listing.

## Review

Codex CLI with `gpt-6.3-astra` reviewed the first version on 31 December 2026 and asked for changes. Accepted: the time budget, the opt-in fallback, thread-safe failure records, the rule for which limiter applies, separate handling of pool and proxy faults, zero attempts as a failure, and the scheduler test. It also corrected the worker count.

Not accepted: one weighted budget covering every retry and both phases. Direct scans already run with these limiters, and a brief excess at the change of phase returns 429, which is retried. The three data defects found in that review were deferred because they do not depend on the proxies.

Codex CLI then reviewed the implementation and answered "fix first" with seven findings. All were accepted, apart from three limits stated above: no total bound on a slowly arriving response, none on the limiter wait, and no merge of state files between processes. A second pass confirmed the fixes and found two follow-on faults, which are fixed: the daily scanner could also store zero flows after a failed deposit read, and a timeout shortened by the deadline could block a healthy proxy.

## Steps

1. Done: plan, and plan review with Codex CLI.
2. Done: branch `fix/scanner-webshare-fallback` in its own worktree, from current `master`.
3. Done: implementation and tests. A scan of four vaults with the real Webshare account met the 402, continued directly and read all four.
4. Done: implementation review with Codex CLI and `gpt-6.3-astra`, and fixes for its findings.
5. Open the pull request and merge it once the required checks pass.
6. Deploy to vitalik7 as described below.

## Deployment

Follow the [scanner update guide](https://github.com/tradingstrategy-ai/strategies/blob/master/.claude/docs/vault-scanner.md#update-guide).

1. List every commit and migration that `master` will bring in, and check for feed files that would block the pull. Stop if a migration needs a preview.
2. Run `update.sh` in `tmux` between two ticks. This change needs no migration.
3. Open the update issue in the strategies repository.
4. Check that the container runs the merged commit and that a tick completes.
5. After the next HyperCore scan, check that `HF scan complete` reports successful vaults, that the log contains the pool warning at most once per scan, and that both HyperCore times in the manifest advance.
6. Close the update issue.

To roll back, build and start the previous commit. The stored data does not change format.

Paying Webshare is a separate operator task. Afterwards, clear the blocked proxies with `scripts/erc-4626/reset-proxy-state.py`. Otherwise the scanner clears them after 24 hours without new failures.
