# Recover from SQLite token cache contention

## Production evidence

On 23 December 2026 between 18:06:42 and 18:08:44 UTC, Polygon,
Berachain and Plasma each failed both metadata and price scanning. The
first failure was a Polygon token metadata write at `REPLACE INTO kv`.
Five subsequent failures reached `CREATE TABLE IF NOT EXISTS` while opening
a per-thread connection to the same cache. The November logs show the same
failure sequence before [PR #1910](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1910).
The DB was readable again at inspection. The log does not identify the
original lock owner.

The [cache](../../eth_defi/sqlite_cache.py) uses a five-second SQLite busy
timeout and rollback journalling. An isolated reproduction using the same
cache class showed that a busy commit leaves the transaction active and
can make fresh readers time out until rollback. The
[scanner classifier](../../eth_defi/vault/rpc_scan_state.py) treats the
failure as internal, so these chains skipped immediate retry and incurred
the normal one-hour backoff.

## Implementation

1. Keep the existing cache format and rollback journal. Check for the table
   on first use of a connection and run the idempotent initialisation only
   when absent. Publish the connection to the cache only after setup
   succeeds and close a failed connection. Cold starts from multiple cache
   instances or processes can safely race via SQLite's conditional DDL.
2. Bound the total wait for a single cache operation with a short SQLite busy
   timeout and a small number of retries with staggered delays. Retry only
   the SQLite BUSY error family by numeric error code. Retry the entire
   automatic write after its transaction has rolled back. Close point-read
   cursors promptly and use one SELECT for get(). Keep decoding outside the
   retry boundary and avoid starting retries inside caller-owned transactions.
   Preserve explicit commit, delete and iteration semantics.
3. Surface exhausted waits with a cache-specific SQLite exception. Classify
   that exception as transient so the scheduler's existing bounded retry
   can recover; other database and programming errors still fail normally.
   Record the cache operation and file name when logging exhausted retries.
   Keep the SQLite journal mode and on-disk schema compatible with the
   deployed image. No database migration or cache rebuild is required.

## Verification and rollout

- Reproduce contention across separate SQLite connections, including a busy
  commit that previously kept readers blocked. Verify rollback releases the
  pending lock and that newly committed values are visible after retry.
- Exercise existing and new databases, including concurrent worker startup.
  Verify an exhausted lookup can retry on a subsequent call, unrelated
  errors propagate and explicit batched writes still require commit.
- Replay a representative metadata and admission cache mix with 24 workers
  and a separate process holding the lock briefly. Confirm readers recover
  after release and completed writes are visible from a fresh connection.
- After deployment check Polygon, Berachain and Plasma for successful
  metadata and price publication, and inspect cache retry and exhaustion
  messages. Check that delays are bounded and scanner RPC counts do not
  regress from whole-chain retry.

## Opus 5.6 review decisions

Claude CLI (`claude-opus-5-6`) reviewed the full plan on 23 December. The
review approved the approach subject to transaction cleanup and tighter
bounds. The implementation uses the following refinements.

- Roll back every failed write owned by the cache, including on the final
  attempt. A failed implicit `BEGIN` or commit can leave an active
  transaction. Discard a connection if cleanup fails. An explicit commit
  retries only the commit. If the busy budget is exhausted the batch is
  rolled back and the exception identifies the discarded transaction.
- Each SQLite lock wait allows up to two seconds and each operation
  gets up to three attempts with short random delays. The write statement
  and its commit may each wait, so an automatic write can take roughly
  twelve seconds in the worst case, excluding OS scheduling. Connection
  setup has a separate budget. Preserve the error code and original cause
  on exhaustion.
- Checking the schema also needs a read lock. The initialisation change
  keeps DDL off the warm path and makes a busy connection setup recoverable
  without storing a partially initialised connection.
- Point queries close their cursors before returning. Streaming iterators
  use a cursor for their lifetime and close it on exhaustion or early
  close. Cache seeding and maintenance callers consume or materialise
  their keys, while live scanner hot paths use point queries. Retry the
  initial SELECT and retain streaming semantics after the first row.
  Test that stopping an iteration releases its cursor.
- Cache write exhaustion remains visible. Historical reader preparation
  assumes successful warmup actually persisted the token scale, and
  reporting an unrecorded write as success would break that contract.
  Keep retries bounded at the operation and scheduler boundaries.
- On recurrence, correlate the exhausted operation and process ID with
  the cache inode in `/proc/locks` or `lslocks` while the contention is
  active. Check one-shot scanners and other jobs sharing the mount.

## Local contention replay

A separate process held an exclusive SQLite lock for 2.4 seconds while
24 threads tried their first cache lookup and then wrote vault denomination
mappings. Both an empty database and a database with existing token metadata
completed all 24 writes. In each run, 24 operations retried locally and every
written key was visible from a fresh connection. This replay used temporary
files and local SQLite without provider calls.

## Independent PR review

The clean review of [PR #1914](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1914)
reproduced separate lock waits for a statement and its commit. The timeout
description above includes both waits. The iterator now retries setup
before any rows are visible, and the explicit commit documentation calls
out the need to finish raw write cursors first.
