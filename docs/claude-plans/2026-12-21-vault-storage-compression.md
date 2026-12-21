# Reduce vault file and backup sizes

Use the [Parquet storage guide](https://github.com/tradingstrategy-ai/freqtrade-strategies/blob/4c2dd40e2bc8d15e67d95d22807d373c9d4fa812/.claude/docs/parquet.md) to reduce hourly exports and future private R2 backups. The 21 December 2026 inventory found 142.30 GiB across five daily backup series and 140.85 GiB in DuckDB snapshots, including 96.44 GiB for Hyperliquid high-frequency data. These are retained sizes. The work applies on the next normal writes and leaves historical objects in place.

## 1. Compress the three Parquet files

- Set `compression="zstd", compression_level=9` in the [Hypercore permissions export](../../eth_defi/hyperliquid/permission.py). The current file uses Snappy. Ordinary Zstd 9 saved half the space.
- Share one small PyArrow options function across the [raw table writer](../../eth_defi/vault/base.py), [historical scanner](../../eth_defi/vault/historical.py) and [full and incremental hourly cleaner](../../eth_defi/research/wrangle_vault_prices.py). Apply the level and encodings below only for Zstd. Exclude explicitly encoded columns from the dictionary list. Keep ordinary encoding for other fields, skip absent fields and warn on incompatible types.

| Encoding | Columns |
|---|---|
| `DELTA_BINARY_PACKED` | `block_number`, `timestamp`, `written_at`, `permission_observed_at`, `capacity_observed_at`, `perp_metrics_observed_at` |
| `BYTE_STREAM_SPLIT` | `share_price`, `raw_share_price`, `returns_1h`, `total_assets`, `total_supply`, `account_pnl` |
| `DELTA_BYTE_ARRAY` | `permission_observation_id` |

Keep existing batches, sort order, validation and atomic replacement. The pilot used up to 262,144 rows per group, so expect some variation in the final sizes.

Check full and incremental writes on frozen data, including an older file. Inspect footer encodings. Compare decoded columns in order, duplicates, nulls, floating-point bits, timestamp units, pandas index and schema metadata. Exercise the [DuckDB cleaner](../../eth_defi/vault/incremental_cleaning.py) and [filtered pandas reads](../../eth_defi/vault/top_vaults_json.py) on supported reader versions. If a reader fails, retest with ordinary Zstd 9 for that file.

## 2. Compress private backups

Use the scanner's existing `zstandard` dependency at level 9. The local Python 3.14 build lacks the optional standard-library Zstd extension. Verify archives against the originals before uploading, streaming the DuckDB archive during verification. Store the original size and SHA-256 in R2 object metadata.

- **Pickle compatibility.** For both vault metadata and reader state, keep publishing the original uncompressed `.pickle` at its existing flat and dated R2 keys alongside `.pickle.zst`. Keep local scanner files directly readable. Continue publishing both formats until all downstream readers and restore jobs have successfully read the compressed copies in production. Retire uncompressed publication in a follow-up change after confirming the upgrade.
- **Pickle retries.** In the [exporter](../../eth_defi/vault/data_file_export.py), publish the original first. Build each compressed copy from its corresponding original, including the first snapshot saved under that day's prefix. On retry, fill a missing dated copy from its existing sibling without overwriting the day's snapshot. Readers fall back to the original if the compressed copy is missing or stale. Cover legacy reads, byte equality, a failed compressed upload and a same-day retry after the flat file changes in the [export tests](../../tests/erc_4626/test_export_data_files.py).
- **Hyperliquid high-frequency DuckDB.** In the [backup job](../../eth_defi/vault/duckdb_backup.py), apply compression only to `hyperliquid-vaults-hf`. Preserve the 48-hour gate, namespace, conditional claims and original digest for deduplication. Use one immutable checkpoint copy for hashing, streaming the `.duckdb.zst` archive and uploading the raw flat file. Verify the archive upload and record its key, compressed size and checksum before the flat upload.
- **Retries.** A failed flat upload stays pending. At the next eligible run, a matching checkpoint supplies the raw bytes without another archive upload. For a changed digest, verify the new archive before superseding the pending snapshot and publishing the latest raw checkpoint. Keep the legacy copy path for raw receipts. Resolve pending compressed uploads before rolling back to a writer that always copies the archive to the flat key. Test both digest cases, receipt recovery and a corrupt archive in the [backup tests](../../tests/vault/test_duckdb_backup.py).

Before enabling compressed uploads, document and test restoration of both formats in the [backup guide](../README-hypercore-permission-recovery.md). Restore to a temporary file on the same filesystem and verify the original digest and size where recorded. Reopen restored DuckDB copies. For live recovery follow the [production runbook](../../.claude/docs/migration-scripts.md#production-runbook), stop writers and preserve the old database and its write-ahead log together before atomic replacement.

## File sizes for the PR description

Include this table under **Summary** in the implementation PR. The measurements use the implemented writer settings on frozen inputs with the original Parquet row groups. The pickle rows show the compressed copy alone.

| File | Input date in 2026 | Before (MiB) | After (MiB) | Saved |
|---|---|---:|---:|---:|
| `vault-prices-1h.parquet` | 14 Dec | 398.40 | 302.56 | 24.1% |
| `cleaned-vault-prices-1h.parquet` | 17 Dec | 395.41 | 264.93 | 33.0% |
| `hypercore-vault-permissions.parquet` | 12 Nov | 172.69 | 84.10 | 51.3% |
| `vault-metadata-db.pickle` daily backup | 21 Dec | 83.94 | 12.25 | 85.4% |
| `vault-reader-state-1h.pickle` daily backup | 21 Dec | 19.49 | 3.75 | 80.7% |
| `hyperliquid-vaults-hf.duckdb` snapshot | 12 Nov | 2,648.51 | 754.16 | 71.5% |

During the transition, storing both pickle formats increases the two daily backups from 103.42 MiB to 119.43 MiB per day on these inputs. The 16.01 MiB compressed pair also occupies space alongside the latest flat copies. The pickle savings in the table apply once uncompressed publication ends.

Raw and cleaned Parquet writes took 8.13 to 15.03 seconds and 8.56 to 11.95 seconds respectively across the old and new settings. Full reads took 5.06 to 5.65 seconds for raw and 3.53 to 3.30 seconds for cleaned. For a single-vault week, filter times were 76 to 77 ms for raw and 25 to 26 ms for cleaned. The Hypercore permissions write took 0.74 to 5.30 seconds, and its full read took 1.00 to 0.78 seconds. DuckDB compression and verification took 34.64 seconds locally. Replacing the server-side flat copy with a raw upload increases scanner uploads from 2.59 GiB to 3.32 GiB per changed snapshot on this input.

Measure a complete hourly scanner cycle including a due backup before production rollout. If it exceeds one hour, try level 3 and defer any change that still misses the window.
