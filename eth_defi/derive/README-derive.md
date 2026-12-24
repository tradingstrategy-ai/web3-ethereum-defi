# Derive.xyz integration

[Derive.xyz](https://derive.xyz/) (formerly Lyra) is a decentralised perpetuals and options exchange. Its v3 mainnet settles on Ethereum, replacing the Derive Chain (OP Stack L2, chain ID 957) used by v2.

Funding history and instrument discovery use the public v3 mainnet API at
`https://api.derive.xyz/v3`, following the [v3 migration guide](https://docs.derive.xyz/migrating/breaking-changes).
Account authentication remains a v2 integration and needs a separate migration.
For the v3 native vault API, see the [v3 vault collector](../../docs/source/api/derive/v3-vaults.rst).
For operator commands and source limits, see the [Derive vault README](../../scripts/derive/README-Derive-vaults.md).
Its public testnet endpoints can be scanned without credentials using
`scripts/derive/scan-v3-vaults.py`; mainnet and testnet observations are stored
separately.

- [Derive API reference](https://docs.derive.xyz/)
- [Funding rate history endpoint](https://docs.derive.xyz/api-reference/market-data/publicget_funding_rate_history)
- [All instruments endpoint](https://docs.derive.xyz/api-reference/market-data/publicget_all_instruments)

## Collected data overview

Funding rates are collected and stored in a DuckDB database at `~/.tradingstrategy/derive/funding-rates.duckdb`:

| Dataset | Source | Resolution | History |
|---|---|---|---|
| Funding rates | Derive v3 REST API (`get_funding_rate_history`) | Hourly closing rate | Available v3 history; existing v2 rows retained |

Instruments are discovered from the v3 API. On 2026-10-22 it listed 15 active
perpetuals.

Earlier versions also collected hourly open interest, perp price and index
price from Derive Chain contracts. That collector was removed after Derive
retired the chain's public RPC (`rpc.derive.xyz`) with the v3 migration.
Databases it wrote keep their `open_interest` table and sync rows, which are
no longer read or written.

### Example database size (as of 2026-03-20)

A full sync of 12 instruments produces approximately:

| Dataset | Rows | Description |
|---|---|---|
| Funding rates (12 instruments, full history) | ~118,000 | Hourly snapshots from inception |

The DuckDB file is stored at `~/.tradingstrategy/derive/funding-rates.duckdb`.

## DuckDB schema

### `funding_rates` table

| Column | Type | Description |
|---|---|---|
| `instrument` | `VARCHAR` | Instrument name (e.g. `ETH-PERP`) |
| `ts` | `BIGINT` | Timestamp in milliseconds since epoch |
| `funding_rate` | `DOUBLE` | Hourly funding rate as decimal fraction (e.g. `0.00001234`) |

Primary key: `(instrument, ts)`

### `sync_state` table

Tracks per-instrument watermarks for incremental sync.

| Column | Type | Description |
|---|---|---|
| `instrument` | `VARCHAR` | Instrument name |
| `data_type` | `VARCHAR` | `"funding_rates"` (legacy databases may also hold `"open_interest"`) |
| `oldest_ts` | `BIGINT` | Earliest stored timestamp (ms) |
| `newest_ts` | `BIGINT` | Latest stored timestamp (ms) |
| `row_count` | `INTEGER` | Number of stored rows |
| `last_synced` | `BIGINT` | When the sync last ran (ms) |

Primary key: `(instrument, data_type)`

## Scripts

### `scripts/derive/scan-funding-rates.py`

Fetches hourly funding-rate closing values from the Derive v3 REST API. On first run, auto-detects the earliest available v3 observations via binary search and fetches history in 28-day chunks. Subsequent runs resume from the last stored timestamp. Existing v2 observations remain in the database: v3 returned no April 2026 data when checked on 2026-10-22, so a new database cannot currently reconstruct that history.

```shell
# Full sync (all instruments, full history, ~2-3 min first run)
poetry run python scripts/derive/scan-funding-rates.py

# Quick snapshot (1 day, single instrument)
LIMIT_DAYS=1 INSTRUMENTS=ETH-PERP poetry run python scripts/derive/scan-funding-rates.py
```

| Variable | Description | Default |
|---|---|---|
| `INSTRUMENTS` | Comma-separated instrument names | All active perps (auto-discovered) |
| `LIMIT_DAYS` | Limit history to N days | Not set (full history / resume) |
| `DB_PATH` | DuckDB file path | `~/.tradingstrategy/derive/funding-rates.duckdb` |
| `LOG_LEVEL` | Logging level (debug, info, warning, error) | warning |

## Python API

The `DeriveFundingRateDatabase` class in `eth_defi.derive.historical` provides sync and read methods:

```python
from eth_defi.derive.historical import DeriveFundingRateDatabase

db = DeriveFundingRateDatabase()

# Read funding rates as Pandas DataFrame
# Columns: timestamp (datetime64), instrument (str), funding_rate (float64)
fr_df = db.get_funding_rates_dataframe("ETH-PERP", start_time=datetime.datetime(2025, 1, 1))

db.close()
```

## Running tests

```shell
# Funding rate tests
source .local-test.env && poetry run pytest tests/derive/test_funding_rate_history.py -v --timeout=180
```

Tests use the public v3 REST API (no credentials needed).

## API quirks

### Funding rate API

- **Parameter names**: The API requires `start_timestamp` / `end_timestamp` (not `start_time` / `end_time` as the docs suggest). Using the wrong names silently falls back to the most recent 30 days.
- **Boundary samples**: The API may include the hourly sample immediately before `start_timestamp`. `fetch_funding_rate_history()` clips returned rows to the requested inclusive bounds before returning or persisting them.
- **Maximum window**: The API returns empty results for windows >= 30 days. The maximum usable window is **28 days** (29 days also works but 28 is a safe round number).
- **Pagination ignored**: `page` and `page_size` parameters are accepted but have no effect — the API always returns all entries in the requested time window.
- **V3 history boundary**: On 2026-10-22, ETH funding candles began in October 2026. The former v2 API exposed older data, but its replacement currently returns empty results for those windows. Empty responses never erase existing rows or reset sync state.
- **OHLC candles**: V3 includes hourly open/high/low/close rates; the backward-compatible `funding_rate` field mirrors `close` and is stored without changing the database schema.
- **Hourly resolution**: Data is returned at 1-hour intervals. A 28-day chunk returns ~672 entries.

## Performance (benchmarked 2026-03-19)

| Operation | Time | Details |
|---|---|---|
| Full funding rate sync (12 instruments) | ~2-3 min | REST API, 2 req/s, 28-day chunks |
| Incremental sync | seconds | Only fetches new data since last sync |

## Sample output

### Funding rate scan (12 instruments)

```
Instrument      New rows    Total rows  Oldest            Newest
------------  ----------  ------------  ----------------  ----------------
AAVE-PERP           6044          6044  2025-06-17 00:00  2026-03-19 03:00
BNB-PERP            3906          3906  2025-08-12 14:00  2026-03-18 04:00
BTC-PERP           19833         19833  2023-12-14 19:00  2026-03-20 15:00
DOGE-PERP          10760         10760  2024-10-24 21:00  2026-03-17 16:00
ENA-PERP           10565         10565  2024-12-01 11:00  2026-03-19 21:00
ETH-PERP           19311         19311  2024-01-05 15:00  2026-03-20 15:00
HYPE-PERP           3289          3289  2025-11-03 15:00  2026-03-20 15:00
LINK-PERP           1515          1515  2025-12-31 23:00  2026-03-16 10:00
OP-PERP            11139         11139  2024-11-02 18:00  2026-03-16 10:00
SOL-PERP           14484         14484  2024-07-21 22:00  2026-03-20 15:00
SUI-PERP           11468         11468  2024-11-03 01:00  2026-03-20 05:00
XRP-PERP            5627          5627  2025-07-06 10:00  2026-03-18 03:00

Total: 117,941 rows across 12 instruments
```
