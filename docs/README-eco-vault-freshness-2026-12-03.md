# ECO vault price freshness on 3 December 2026

ECO's 2 December live decision halted after its 36-hour candle freshness
check flagged 55 vaults. Of those, 33 still had price observations older
than 36 hours at the reconstructed 3 December 13:12 CET snapshot. The affected addresses
were matched against the exception logged at 00:09 UTC on 2 December.
[Executor incident logs](https://defi-ecosystem-vault.tradingstrategy.ai/logs)

## Findings

**Twenty vaults were on the seven-day polling schedule.** The 3 December
reader-state backup records `peaked` for all 20. The scanner applies that
schedule after TVL falls more than 98% from a recorded peak above $200,000,
so these vaults regularly exceed ECO's 36-hour tolerance. The exception in
the published labels is Base Clearstar USDC Reactor #695. Its last price
row, at 13:18:49 UTC on 30 November, still says `large_tvl`. Reader state
shows the switch to `peaked` at 16:06:49 that day, when TVL fell to $226,778
against a peak of $11.34 million and a threshold of about $226,863.
The $226,913 in the PR table is the TVL recorded by ECO. An exemption based
on the cadence of the last published price row would miss this transition.
[Vault polling rules](../eth_defi/erc_4626/vault.py)

**Six Monad vaults were sampled but their newer observations were
suppressed.** The scheduled 2 December scan completed at 12:19:55 UTC and
wrote 775 price rows across the chain. For each of the six vaults, reader
state advanced to 2 December 10:59:23 UTC, with one retained row, 15
suppressed writes and no increase in recorded RPC errors. The retained row
was a historical observation from 1 December 12:18:09 UTC in all six
cases. The writer collapses economically equivalent reads and retains
unchanged observations for eligible vaults on a seven-day interval. That
interval allows gaps longer than ECO's 36-hour tolerance even during
successful daily runs. The next scheduled scan completed at 13:30:45 UTC on 3 December, after the
snapshot. The 14:03:56 UTC publication brought all six within 36 hours.
Five advanced to 2 December 12:29:54 UTC and earnAUSD Loop advanced to
3 December 11:08:28 UTC. The two weekly Steakhouse vaults remained stale.
[Price-row retention](../eth_defi/vault/historical.py) ·
[Retention interval](../eth_defi/vault/base.py)

**Four HyperEVM vaults had sparse price writes followed by chain
backoff.** The 2 December run sampled all four through 21:24:00 UTC. Each
retained one observation from 1 December 22:46:38 UTC and suppressed 15
writes during the run, with no increase in recorded RPC errors. Across
the chain, the price stage persisted 536 rows. Lead discovery failed
because the Buoy decoder expects exactly
three topics and Hypersync returns an empty fourth slot. The chain run was
marked failed at 22:00:49 UTC, with its next retry scheduled for
3 December 22:00:49 UTC. The last fully successful run was 28 November.
[Buoy event decoder](../eth_defi/erc_4626/hypersync_discovery.py#L276) ·
[Chain scan stages](../eth_defi/vault/scan_all_chains.py)

**Three Avalanche vaults had sparse price writes followed by chain
backoff.** The 2 December run sampled all three through 22:39:32 UTC. Each
retained one observation from 1 December 22:37:47 UTC and suppressed 44
writes during the run, with no increase in recorded RPC errors. Across
the chain, the price stage persisted 604 rows. Discovery failed when the
GMX catalogue refresh invoked the Arbitrum-only v2.2.1 deployment for
Avalanche. The chain run was marked failed at 22:50:34 UTC, with its next
retry scheduled for 3 December 22:50:34 UTC. The last fully successful run
was 25 November.
[Catalogue refresh](../eth_defi/vault/scan_all_chains.py#L732) ·
[GMX release guard](../eth_defi/gmx/contracts.py#L808)

Measured at the 14:03:56 UTC publication, **27 of the 33** still exceeded
36 hours by raw sample time. The later publication made fresh samples
available for the six Monad vaults. ECO evaluates resampled candles in
its active universe.

## Evidence and scope

The production logs record the 3 December price upload at 12:12:32 UTC
and its manifest at 12:12:46 UTC. The later upload superseded that R2
object before it could be downloaded by its recorded ETag. The snapshot
was reconstructed by selecting the latest positive-price row per vault
written by 12:12:32 UTC in the later, integrity-checked production Parquet.
All 33 timestamps agree with the scanner's raw price file under the same
cut-off and reproduce the supplied ages to two decimal places. The
reconstruction depends on those rows surviving in the later files. Changes in
retention counters were checked against the midnight reader-state backups
for 2 and 3 December. The chain failures and retry times are recorded in
`scan-all-chains.log.2026-12-02` and `scan-all-chains.log`.

A successful chain run, a recent read and a recently retained price row
are separate signals. The Buoy decoder and GMX catalogue need separate
repairs to restore full chain runs. ECO also needs a freshness check and
a source of current poll cadence that account for weekly vaults and
unchanged observations.
[Scan manifest contract](README-vault-scan-manifest.md)
