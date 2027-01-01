# ERC-4626 vault scripts

Scripts for discovering, scanning, analysing, and debugging ERC-4626 vault data.

With Docker Compose 2.24.6 or later, `docker compose up -d` from the repository
root reads `../vault-rpc.env` when it exists. Use Compose dotenv syntax for the
file, such as `export NAME="value"`.
Exported shell variables and the checkout's `.env` take precedence over the RPC
file. Compose uses the scanner defaults for settings left unset.

All scripts use environment variables for configuration.
Run with `poetry run python scripts/erc-4626/<script>.py`.

For a stateful manual capacity check on one chain, use
[`refresh-withdrawal-capacity.py`](refresh-withdrawal-capacity.py); see the
[capacity diagnostic instructions](../../docs/README-withdrawal-capacity.md#run-the-scheduled-refresh-manually).
It runs normal due batches against an isolated copy and preserves resumable
check timestamps without changing the source catalogue.

## Incremental vault price publication

The looped scanner, one-shot scanner and standalone post-processing command skip unchanged native merges and reuse cleaned histories by default. Run them with the usual scanner configuration. For a comparison or recovery run, these optional overrides select which work to repeat.

| Optional override | Behaviour |
| --- | --- |
| Neither variable set | Reuse verified native and cleaned histories. |
| `INCREMENTAL_CLEANING=false` | Reuse unchanged native histories and run the full cleaner. |
| `INCREMENTAL_POST_PROCESSING=false` | Run the full native merge and cleaner. |

An EVM price write preserves the native source revisions in the combined raw Parquet footer when the schema and native partitions are unchanged and the receipt covers recognised scopes. If the writer cannot establish this, the next merge rebuilds the native histories from their sources. The scanner compares the configured native sources, including their DuckDB write-ahead logs, before building histories. Lighter Ethereum and Robinhood share a database and have separate content fingerprints. Changed native scopes share one rewrite of the combined raw file. Listings, rankings and exports keep their existing schedules.

ApeX records ranking observations with microsecond timestamps. The raw price file stores milliseconds. The merge matches each ApeX observation by lower-case address and stored millisecond, so a replay updates the existing price. Two source observations in the same millisecond make the price ambiguous and leave the ApeX stage pending. Retained EVM prices can share an address and timestamp across different blocks. A successful top-vault JSON upload is independent of the native merge and does not establish that a new price file was published.

For a raw file affected by the November 2026 ApeX duplication, run [migration 106](../../migration/scripts/106-apex-price-key-collisions.py) with the matching checkpointed ApeX archive. Follow the [production migration runbook](../../.claude/docs/migration-scripts.md#production-runbook). On restart, check the native merge, cleaning and private price export results before considering publication recovered.

The first incremental clean establishes a baseline for the stablecoin hourly, stablecoin daily and combined crypto daily files. When an input changes, the scanner compares raw histories, cleaner metadata and settlements for each chain and vault. A historical correction recalculates the vault's complete history. A changed transform, a missing or replaced output, or changes affecting over half the current eligible raw rows trigger full cleaning. Changing `CRYPTO_VAULTS_MIN_TVL_USD` also invalidates the cleaning baseline. The checkpoint sits beside the hourly file with the suffix `.cleaning.json`.

The cleaner distinguishes changes to the raw schema from changes to the embedded perpetuals capability registry. Read the `Native merge decision` line for each enabled scope and the `Vault price cleaning decision` line for the three cleaned products. Each line identifies the planned action and its reason. Check the stage result to confirm completion. The successful `Raw price writer timing` line reports `native_receipt=preserved` with the number of preserved scopes, or gives the reason the footer was omitted. If it reports `absent`, check whether a previous writer stripped the footer. Never copy a receipt between files to suppress a rebuild.

The cleaner checks the checkpoint and output generations before comparing histories. `dirty_rows=unavailable` means the cleaner did not have a comparable pair of snapshots. When the snapshots are comparable, the cleaner counts the larger of the old and new row counts for each changed vault, including removals. Exactly half of current eligible rows still qualifies for targeted replacement. A larger share triggers `dirty_rows_over_half`. The [24 December replay](../../docs/claude-plans/2026-12-24-scanner-post-processing-rebuilds.md) covers restart, policy changes and interrupted publication.

If an old source database lacks a required column, run its normal schema-owning collector or apply the relevant numbered migration before retrying. A previously published archive that loses a vault or its date range requires a verified source restore or an intentional numbered repair.

If a cycle is interrupted, leave `post-processing-pending.json` in the pipeline data directory. The loop retries interrupted work and failed native merges or cleaning even when no collectors are due. A persistent local failure stops an idle retry before exports. Export-only failures remain pending until the next scheduled publication. The warning gives the failed stages, elapsed time and attempt count. On a fresh scanner, the first EVM price collection creates the combined raw file. Restore or rebuild the EVM history if that file goes missing later. For an intentionally new native-only dataset, run the configured native merge once with `INCREMENTAL_POST_PROCESSING=false` to create the raw file. Subsequent runs use the defaults. For an unexpected canonical-key collision or shortened native archive, inspect the source and last verified file before repairing persisted data. The feature creates its checkpoints on first use. A data repair, if needed, follows the [numbered migration procedure](../../.claude/docs/migration-scripts.md).

To validate a deployment, run the [one-chain comparison and timing procedure](../../docs/claude-plans/2026-11-22-incremental-vault-post-processing.md#manual-test-with-one-chain-due) on an isolated copy of scanner state. Record the complete cycle time alongside the merge and cleaning times.

To diagnose a Base cycle, find a `Scan tick timing` INFO line whose `chains=` list includes Base. It gives wall-clock seconds for preparation, EVM scans and settlements, protocol collectors, retries, withdrawal capacity and shared post-processing. Use the preceding `EVM scan timing chain=Base` for discovery and prices, and `Raw price writer timing chain=8453` for the cost of reading and copying history versus collecting and writing new rows. The writer reports the final counts of retained, removed and new rows after restoring any protected history. `Post-processing timing` splits shared work into native merge, cleaning, listing, crypto metrics and individual export phases, including the names of failed steps. These breakdowns are nested within the tick. Compare the existing `Vault scanner cycle` total against the one-hour budget because it also includes scheduler and lock time.

## Instructions for migration scripts

For a database repair, persisted accessor refresh or historical backfill, add a [numbered migration](../../.claude/docs/migration-scripts.md#authoring-a-migration). The runner previews and applies pending scripts in order.

### Pull request run reminder

Include the [migration run reminder](../../.claude/docs/migration-scripts.md#pull-request-reminder-and-checks) with the scope, expected changes and production commands.

### Reading the legacy catalogue

The standalone repair and one-off backfill sections below document earlier repairs. Port any required operation into a new numbered migration before use. Scheduled collectors and read-only diagnostics retain their normal entry points.

### Hyperliquid corruption recovery

The one-off `scripts/hyperliquid/recover-permissions.py` repair for
[issue #1628](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1628)
handles both daily and HF scanner databases. It uses the normal pipeline
directory and automatically selects the retained 2026-09-29 through 2026-10-05
scanner backups plus the 2026-10-05 raw price archive. `DRY_RUN` is its only
migration-specific input:

```shell
DRY_RUN=true poetry run python scripts/hyperliquid/recover-permissions.py
DRY_RUN=false poetry run python scripts/hyperliquid/recover-permissions.py
```

Dry run creates no persistent files. Apply holds the shared writer lock, takes
its own verified backup of each database, restores missing price keys and
repairs permission evidence and cached metadata. Unrecoverable permissions stay
Unknown. Stop database owners before applying and use the mounted oneshot
container. No RPC or R2 credentials are required. The
[recovery runbook](../../docs/README-hypercore-permission-recovery.md) gives the
production shell and validation commands.

The follow-up `scripts/hyperliquid/recover-leader-shares.py` repair for
[issue #1633](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1633)
restores missing recorded leader shares and explicit deposit caps. It uses the
same archive dates, plus evidence retained inside each repaired database:

```shell
DRY_RUN=true poetry run python scripts/hyperliquid/recover-leader-shares.py
DRY_RUN=false poetry run python scripts/hyperliquid/recover-leader-shares.py
```

Stop database owners before applying. Dry run writes no files; apply takes its
own verified backup under `migration-backups/hypercore-leader-shares-1633/` and
writes `recovery-report.json`. Existing prices, permission flags and write times
are preserved. Missing inputs stay NULL; explicit zero caps stay zero. A
separate capacity clock is not required to read recorded historical values.
Restart the normal scanner afterwards to republish prices and the sidecar.

Normal post-processing merges daily and HF permissions into
`hypercore-vault-permissions.parquet` and inserts missing shared vault catalogue
entries before cleaning. Existing metadata and manual reviews are retained.
Private price files and their readiness receipt are uploaded before sparkline
rendering and protocol metadata export. No extra operator switches are needed.

Chains without Hypersync timestamp support, including Katana, fill only missing
exact sampled blocks through the configured RPC providers. Existing sparse
cache endpoints or neighbouring timestamps do not prove the requested sampling
grid is complete; subsequent scans reuse the exact entries already stored.

### Monad historical state

Monad full nodes keep only a provider-dependent window of historical state, so
the price reader starts at the oldest block whose state the configured RPC can
read and preserves earlier rows. See the
[Monad backfill rules](../../.claude/docs/migration-scripts.md#monad) in the
migration guide before attempting any Monad history repair.

## Perp DEX vault account metrics

Native perpetual DEX readers persist fundamental account observations and
non-zero signed position notionals in their protocol DuckDB database. Native
post-processing applies one shared temporal join to raw price rows. A bounded
generic latest-row alignment handles daily or delayed feeds such as Lighter
without changing the original measurement timestamp. The cleaner carries the
results to `cleaned-vault-prices-1h.parquet`, and the JSON exporter derives
gross/net exposure and concentration under `other_data.perp_dex`. No
protocol-specific JSON reader is maintained.

| Protocol | Public account equity | Public open positions | Exported position status |
|---|---|---|---|
| Hyperliquid | Yes | Yes | `available` |
| Lighter | Yes | Yes | `available` |
| Pacifica | Unsupported | Unsupported | Unsupported |
| GRVT | Yes | No | `authentication_required` |
| Hibachi | Yes | No | `not_public` |
| ApeX | Yes | No | `authentication_required` |
| Derive v3 (perp-classified vaults only) | Yes | No | `authentication_required` |

The shared cleaned columns are `perp_long_notional`, `perp_short_notional`,
`perp_open_position_count`, `perp_largest_position_notional`,
`perp_quote_asset`, `perp_position_data_status` and
`perp_metrics_observed_at`. The timestamp uses one-second resolution and remains
attached when values are stale, allowing consumers to calculate measurement
age. The source deliberately excludes cross-margin,
portfolio-margin, margin-account, leverage, liquidation and order fields.
Unavailable positions are null and never interpreted as zero. See
[`perp-dex-account-metrics.rst`](../../docs/source/vaults/perp-dex-account-metrics.rst)
for formulas, storage and temporal-staleness semantics.

## Production pipeline

These scripts form the core data pipeline for vault discovery, price scanning, and export.

### Vault export post-processing hooks

Before metrics and public vault JSON records are built, the exporter runs a
small ordered set of in-memory cleanup hooks. The first hook,
`clean_yearn_vault_metadata`, checks rows currently attributed to Yearn against
the official [Yearn Kong registry](https://kong.yearn.fi/api/rest/list/vaults).
It uses one catalogue request and a vectorised Pandas metadata join. A
row keeps Yearn attribution only when the matching registry entry has
`inclusion.isYearn == true`. An absent, empty, or negative inclusion is marked
with `yearn_registry_excluded`; technical Yearn features remain available for
adapter behaviour. The protocol is then derived from the remaining non-Yearn
features, which normally produces generic `ERC-4626` but may retain a more
specific detected protocol. The homepage becomes a generic explorer link.
Rows already carrying the marker are revisited so an old sticky export cannot
retain a Yearn curator or homepage link.

The hook is best effort by design. A Yearn API timeout, malformed response, or
implausibly small positive catalogue is logged and contained by the hook
runner; the scanner continues with the existing metadata and publishes
unrelated vaults. The hook never writes `vault-metadata-db.pickle`, reads RPC
state, or scans price Parquet. Corrected rows with stale sticky JSON records are
refreshed once; already-corrected records retain the normal metrics freshness
cadence.

To verify a generated export without changing production state:

```shell
VAULT_JSON=~/.tradingstrategy/vaults/top_vaults_by_chain.json \
  poetry run python scripts/erc-4626/yearn/verify-yearn-export-cleanup.py
```

The verifier reports Monad Yearn-compatible rows in a table and exits non-zero
for a row still attributed to Yearn without a positive match, an excluded row
that still has Yearn attribution, or an invalid generated JSON file. Rows
already attributed to another protocol are outside this hook's scope.

### Period flow metrics

Every period result has an optional signed ``flow_value`` field representing
deposits minus redemptions. For stablecoin-denominated ERC-4626 vaults, the
metrics exporter estimates each daily flow from consecutive total-assets,
total-supply and share-price states:
``delta(total_assets) - previous_total_supply * delta(share_price)``. The value
is denominated in the vault's stablecoin. Deposits and redemptions within the
same day are netted and cannot be separated. Fee shares minted to a manager are
also part of the supply change and therefore cannot be distinguished from
investor deposits by this state-based estimate.

Days without a fresh, internally consistent scanner state remain unknown
instead of being treated as zero flow, and any period containing such a gap
remains null. ``deposit_value``, ``redeem_value``, ``deposit_count`` and
``redemption_count`` are only populated when individual directional events were
extracted for the complete period. They are currently null for ERC-4626 vaults
and most other protocols. Indexing individual ERC-4626 ``Deposit`` and
``Withdraw`` events could provide these gross flows and counts, but that more
granular event reading is outside the scope of the current state-based
calculation. Lifetime flow values also remain null because the dataset does not
record a reliable flow-coverage start. The top-level ``netflow`` export is
deprecated and retained only for compatibility.

### Private crypto-vaults bundle

When all-chain post-processing runs, it also builds the isolated private
``crypto-vaults`` bundle. It preserves the existing public stablecoin files and
contains stablecoin, reviewed ETH-like and reviewed BTC-like denominations.
The symbol policy is maintained as the ``DENOMINATION_SYMBOLS`` Python
dictionary in ``eth_defi/vault/denomination.py``. It deliberately includes
wrapped, bridged, liquid-staking, restaking and protocol-specific wrappers. It
does not use token addresses as an inclusion criterion.

The bundle is written below the pipeline data directory as
``crypto-vaults/crypto-cleaned-vault-prices-1d.parquet`` and its separate JSON
metadata and sticky state. R2 publication additionally writes the current
manifest. Its Parquet retains the final valid price row for each vault/UTC date
and each vault's initial valid observation before the first daily close. A first
day can therefore contain two rows. Timestamps remain the actual observation
times, and missing dates are not inserted. It keeps the established
``CleanedVaultPriceRow`` columns without adding denomination metadata or a
crypto-specific return column. The legacy ``returns_1h`` column is recomputed
between consecutive exported observations: it is a sparse return, not an
hourly or guaranteed one-day return, and existing TVL-filtered rows remain
zeroed. Absolute returns and CAGR use real observation endpoints. Daily risk
and flow calculations use the forward-filled daily closing series. The
[private metadata builder](../../eth_defi/vault/crypto_vaults.py) keeps these
inputs separate: the initial row defines the return basis, while daily states
take the first day's close and fill calendar gaps. It drops
cleaned-price columns unused by returns and lifetime metrics before this step.
Negative or non-finite prices and missing timestamps are excluded from the
derived daily bundle; raw and hourly source history is preserved. Equal
timestamps use the final block. The daily sidecar carries an observation-policy
version: an older or unversioned sidecar falls back to the hourly source even
if its modification time is newer.
INFO logs report source read, freshness filtering, daily preparation and metric
calculation times separately, with row counts and a preparation-end RSS sample.
ETH and BTC amounts stay in their denomination units. Native admission
uses each family lifetime peak ``total_assets`` with hard thresholds of
``2.5`` ETH-family units and ``0.1`` BTC-family units. The older fixed
USD-to-denomination values (USD 2,000/ETH and USD 60,000/BTC) remain only as
compatibility metadata for older consumers; they do not determine ETH/BTC
admission. The separate USD threshold continues to govern stablecoin records.

Every vault entry in ``crypto-vault-metadata.json`` uses the existing
``denomination``, ``denomination_token_address`` and ``denomination_decimals``
fields for the observed token, and adds its ``canonical_underlying`` mapping
(for example ``WBTC`` to ``BTC``). The existing boolean ``stablecoinish`` is
``true`` when the vault reuses standard stablecoin history and ``false`` for
ETH/BTC vaults whose historical cleaning is private crypto-bundle processing.
The added classification and mapping fields exist only in the JSON bundle;
consumers join JSON vault records to the daily crypto Parquet using the existing
vault ``id`` column. No duplicate denomination-symbol, decimals or total-assets
unit aliases are added: ``denomination`` is also the unit for
``current_total_assets``, ``peak_total_assets`` and ``qualification_threshold``.
Shared period ranking fields are left unset because USD-gated rankings across
stablecoin, ETH and BTC native units would not be comparable.

ETH/BTC records additionally contain ``periodic_metrics_usd``. It has the same
per-period shape as ``period_results`` but converts native share-price and TVL
bars using the canonical ETH/BTC USD rate; it is JSON-only and does not change
the crypto Parquet schema or the established native CAGR fields. The metadata
``usd_metrics`` section records the exact cleaned ``exchange-rates.parquet``
snapshot, rate direction, effective-date convention and bounded-fill coverage.
Each USD period also includes ``exchange_rate_start`` and
``exchange_rate_end`` in USD per canonical underlying unit (for example, the
Bitcoin prices used for a BTC vault's period endpoints).
The provider date ``D`` is applied to the preceding UTC vault day ``D - 1``;
gaps are forward filled for at most three days, after which USD calculations
use only the latest contiguous covered window. Consequently, a later long
provider gap restarts the USD lifetime view and excludes earlier rate history.
This is a provider-snapshot guideline, not a wrapper redemption oracle.

ETH/BTC vault flows, including their ``periodic_metrics_usd`` views, remain
unavailable until historical denomination conversion is implemented.

Only the configured alternative R2 bucket receives this bundle. Its objects use
flat root keys with the ``crypto-`` prefix, such as
``crypto-cleaned-vault-prices-1d.parquet``, ``crypto-vault-metadata.json`` and
``crypto-vault-manifest.json``. With ``UPLOAD_PREFIX=test-``, the first key is
``test-crypto-cleaned-vault-prices-1d.parquet``. The manifest is uploaded last
and daily R2 backups use the established backup layout. A crypto phase failure
is logged and contained so public exports can still complete. The crypto cleaner
is still attempted when the common
cleaner fails, but its metadata and R2 publication are withheld rather than
publishing stale stablecoin rows. There is no crypto-specific skip flag: configure the
alternative bucket and data/metadata R2 credentials for every post-processing
run that should publish the bundle.

Use the read-only audit before extending the whitelist or rolling out a new
inventory:

```shell
VAULT_DATABASE=~/.tradingstrategy/vaults/vault-metadata-db.pickle \
UNCLEANED_PRICE_DATABASE=~/.tradingstrategy/vaults/vault-prices-1h.parquet \
CRYPTO_VAULT_AUDIT_STRICT=true \
poetry run python scripts/erc-4626/audit-crypto-vault-denominations.py
```

The ETH/BTC substring candidate table is deliberately advisory. It can include
LP, basket and unrelated protocol symbols, so strict mode does not treat an
unreviewed candidate as proof of a missing wrapper. Strict mode does fail when
an active classified vault has no raw price history.

Run only the crypto cleaner, metadata build and private R2 export when
repairing or publishing this bundle independently of the all-chain scanner:

```shell
source .local-test.env && \
poetry run python scripts/erc-4626/export-crypto-vaults.py
```

Use ``CRYPTO_VAULTS_PUBLISH=false`` to generate local artefacts for inspection
when the private R2 bucket is intentionally unavailable.

Measure the native metadata optimisation against a deterministic local subset
without publishing anything. Set ``CRYPTO_BENCHMARK_PRICE_DATABASE`` to a
retained unfiltered crypto Parquet to report threshold admission counts;
``CRYPTO_BENCHMARK_N=0`` runs all native candidates:

```shell
CRYPTO_BENCHMARK_N=50 \
CRYPTO_BENCHMARK_PRICE_DATABASE=~/.tradingstrategy/vaults/crypto-vaults/crypto-cleaned-vault-prices-1d.parquet \
poetry run python scripts/erc-4626/benchmark-crypto-vault-metadata.py
```

The benchmark selects candidate IDs by SHA-256 and reports qualifying and
rejected counts separately. Both timed routes receive exactly the same
qualifying rows, so the reported speed-up measures the projected metric path
and does not count the threshold reduction as an algorithmic gain. Process RSS
is intentionally omitted because sequential routes in one interpreter do not
have independent high-water marks. The script never writes bundle files or
uploads to R2.

Afterwards, inspect the local artefacts without network access. The report
lists ETH- and BTC-denominated vault name, protocol, denomination token,
base and USD lifetime CAGR, the USD metric start date, native-unit TVL and
approximate USD-equivalent TVL. It reads the
latest ETH and BTC rates from the local currency API DuckDB database and treats
each wrapper as its canonical underlying; this is a comparison estimate, not a
wrapper redemption valuation. Stablecoin and blacklisted vaults, plus values
above the existing $100bn scanner sanity bound, are omitted from the report,
but not changed in the exported data.

```shell
poetry run python scripts/erc-4626/examine-crypto-vault-performance.py
```

### scan-vaults.py

Discovery scan for ERC-4626 vaults on a single chain. Stores metadata in the vault database.

```shell
JSON_RPC_URL=$JSON_RPC_BASE poetry run python scripts/erc-4626/scan-vaults.py
```

For Tempo or Robinhood Chain, set `JSON_RPC_TEMPO` or
`JSON_RPC_ROBINHOOD` to an archive-capable provider endpoint and pass it
through as the single-chain `JSON_RPC_URL`. Use the isolated Arc bootstrap
script below for Arc's initial discovery.

```shell
LOG_LEVEL=info JSON_RPC_URL=$JSON_RPC_TEMPO poetry run python scripts/erc-4626/scan-vaults.py
```

| Variable | Description |
|----------|-------------|
| `JSON_RPC_URL` | Required. RPC endpoint for the chain. |
| `LOG_LEVEL` | Optional. Default: WARNING. |
| `SCAN_BACKEND` | Optional shared Hypersync configuration. Use `auto` (default) or `hypersync`; discovery requires a Hypersync client and rejects RPC fallback. |
| `FORCE_LEAD_DISCOVERY` | Optional. Default: false. Refresh classification and metadata immediately; event discovery always uses Hypersync. |
| `END_BLOCK` | Optional. Stop scanning at this block. |
| `HYPERSYNC_API_KEY` | Required. API key for indexed event discovery. |
| `HYPERSYNC_RPM` | Optional. Hypersync API requests-per-minute limit. Default: 80. Throttling is always on, but the default can exceed your API key's quota: the local Monad check on 2026-10-01 reported a 30-request quota. Set this below the quota reported by the service, leaving room for other scanners sharing the key; that check used 20 RPM. |
| `HYPERSYNC_CONCURRENCY` | Optional. Number of Hypersync requests in flight per stream — the main throughput knob. Default: server default (10). Increase for dense workloads, decrease for rate-limited plans. See [Envio StreamConfig tuning](https://docs.envio.dev/docs/HyperSync/stream-config-tuning). |
| `RPC_TRACKING_DATABASE_PATH` | Optional. Shared JSON-RPC accounting DuckDB. Default: `~/.tradingstrategy/rpc-tracking.duckdb`. |

### scan-arc-vaults.py

Run the initial Arc mainnet discovery locally without altering the shared vault
scanner database, price Parquet files, reader state or exports. Its Arc vault
database, incremental lead cursor and log live in
`~/.tradingstrategy/vaults/arc-initial-scan` by default. Normal metadata reads
may refresh chain-keyed token and protocol caches outside that directory. The
script performs no historical price scan or post-processing. Do not copy its
isolated vault pickle over the production vault database.

[Arc mainnet uses chain ID 5042](https://developers.circle.com/stablefx/howtos/connect-wallet-console),
and [Envio provides first-class Arc HyperSync support](https://envio.dev/chains/arc)
at `https://arc.hypersync.xyz`. The script requires `HYPERSYNC_API_KEY` and
uses that service for historical event discovery. It prefers `JSON_RPC_ARC`;
when that is unset, it derives the Goldsky Arc endpoint from a Goldsky entry in
`JSON_RPC_ETHEREUM` by replacing the final `/1` chain-id component with
`/5042`. Its own status messages identify only the environment source, while
the provider preflight reports redacted domains and failure categories instead
of credential-bearing URLs.

```shell
source .local-test.env && \
poetry run python scripts/erc-4626/scan-arc-vaults.py
```

| Variable | Description |
|----------|-------------|
| `JSON_RPC_ARC` | Optional preferred archive-capable Arc provider. A space-separated fallback configuration is accepted. The preflight reads account state at block 1 and the chain head. |
| `JSON_RPC_ETHEREUM` | Fallback source only: must contain a compatible Goldsky Ethereum endpoint ending in `/1`. |
| `HYPERSYNC_API_KEY` | Required Envio API key for Arc historical discovery. |
| `ARC_PIPELINE_DATA_DIR` | Optional isolated local state directory. Default: `~/.tradingstrategy/vaults/arc-initial-scan`. |
| `MAX_WORKERS` | Optional metadata-reader worker count. Default: 16. |
| `LOG_LEVEL` | Optional logging level. Default: `info`. |

#### Required protocol-specific lead migrations

The vault scanner is incremental — it only scans new blocks since the last run.
When support for a new protocol's custom events is added (e.g. Ember's `VaultDeposit`),
vaults that emitted events before the code change will not be discovered because the scanner
has already passed those blocks.

Each new protocol integration must put any required historical lead repair in
a new numbered migration. Seed only the reviewed addresses and metadata rows;
run address-scoped history only where the reviewed migration requires it and
a historical reader is supported. Standalone protocol repair scripts are legacy
format and must not be generated or run for this task. Follow
[`README-vault-leads.md`](../../eth_defi/erc_4626/README-vault-leads.md) and the
migration documentation linked above. Recovered vaults whose early price
history is missing need a fixed-scope price backfill; see the
[historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills)
section.

#### Rysk Premium migration

`scripts/erc-4626/migrate-rysk-vaults.py` is the legacy one-off metadata
repair and epoch-price backfill of eight Rysk Premium pools on Ethereum and
HyperEVM. Port a new Rysk repair into a numbered migration; see the
[historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills) section of the migration guide and the
[Rysk vault documentation](../../eth_defi/erc_4626/vault_protocol/rysk/README-Rysk-vaults.md).

#### Enzyme Blue and Onyx history

`scripts/enzyme/backfill-history.py` is the legacy one-off backfill of the
Enzyme families that do not implement ERC-4626, on Ethereum, Polygon, Base and
Arbitrum. Port a new Enzyme history repair into a numbered migration; the
[historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills) section of the migration guide lists its
lessons, including chain-wide Multicall scans and the handling of
`MulticallHistoricalDataUnavailable` provider responses.

Historical fees are intentionally TODO. Current Blue metadata exports
the user-facing management fee as the manager rate plus the additional
ProtocolFeeTracker rate. Enzyme defines protocol access as a fee on Assets
Under Technology, rather than a high-water-mark performance fee, so it is
included in management. ``Protocol fee`` is exported separately so consumers
can calculate ``manager fee = Mgmt fee - Protocol fee``.
See Enzyme's [canonical Protocol Fees documentation](https://docs.enzyme.finance/user-documentation/blue-general-info/protocol-fees).

Historical Enzyme price rows intentionally do not populate ``deposits_open``
or ``redemption_open``. Enzyme Blue policies and Onyx handler configurations
are mutable and may apply to a particular investor or transaction, so a
historical GAV, supply or share-price multicall cannot prove universal action
availability. The current metadata export instead reports Blue's reviewed
``ALLOWED_DEPOSIT_RECIPIENTS`` policy as ``deposit_permission=whitelisted``.
Onyx Shares cannot enumerate active deposit handlers through a view function,
so the migration reconstructs the active set from
``DepositHandlerAdded``/``DepositHandlerRemoved`` events in the same Hypersync
pass used for factory discovery. It then classifies the current handler
configuration at the fixed migration end block with one batched Multicall.
The reconstructed set is persisted on the Onyx lead. Future ordinary scanner
cycles update it from their incremental Hypersync stream and refresh the
fixed-block permission with the same batched reader, so the migration result
does not regress to ``unknown``.

The scanner does not support whole-chain lead resets. `RESET_LEADS` has been
removed and setting it causes `scan-vaults.py` to fail before it makes any
database or network changes.

#### Yearn catalogue metadata migration

`migrate-yearn-vault-metadata.py` refreshes cached descriptions and Yearn links
for existing Yearn V3-family rows. A match in the public [yDaemon detected-vault
catalogue](https://ydaemon.yearn.fi/vaults/detected?limit=2000) positively
confirms a public Yearn vault page, supplies its description and overrides a
lagging static record. It never treats an absence as `unofficial`: the catalogue
does not fully cover TokenizedStrategy, compounder, or Morpho compounder adapter
shapes. Only direct Yearn V3 rows use the versioned static yDaemon metadata for
the negative `unofficial` decision. The result is not an endorsement or safety
assessment.

Always inspect the non-mutating default first:

```shell
DRY_RUN=true poetry run python scripts/erc-4626/migrate-yearn-vault-metadata.py
```

Set `DRY_RUN=false` only to create a sibling backup and atomically update
`vault-metadata-db.pickle`. The migration does not alter leads, reader state,
or price Parquet files. Use `VAULT_DB_PATH` to choose a non-default metadata
database.

#### Yearn primary-list attribution migration

`migrate-yearn-endorsement.py` removes the Yearn protocol and curator
attribution from cached rows with an explicit negative Yearn registry decision.
It reads the live [Yearn vault registry](https://kong.yearn.fi/api/rest/list/vaults)
once per run. This classification covers Yearn's explicit `isSet`/`isYearn`
decision and an empty `inclusion` object.

An empty inclusion object is deliberately treated as not Yearn-operated for
our catalogue, rather than as an unknown state. The registry includes a large
number of uncurated strategy targets and wrappers alongside Yearn products;
keeping them would overwhelm the Yearn protocol and curated-vault lists with
noise. Examples include Katana Stablecoin Transformer depositors
[`0x63a0…1117`](https://yearn.fi/vaults/1/0x63a028963907f5a0c1ceb7e47100f52dfc611117)
and
[`0xbc64…f2e3`](https://yearn.fi/vaults/1/0xbc64210d565aabca8eb6eb795833cc505ac3647f).
Yearn's generic route may render a page shell for an arbitrary address, so the
existence of that URL is not positive catalogue membership.

The technical Yearn adapter and its deposit, redemption and fee handling remain
in place; the exported protocol becomes `ERC-4626` (or another retained
protocol feature), the curator is no longer Yearn, and the link becomes the
generic block-explorer link. This does not make a claim about contract safety
or code provenance.

The scanner refreshes its registry index daily per worker. If Yearn is
temporarily unavailable, it uses the previous successful index; without one,
it leaves the normal technical classification unchanged. The migration instead
fails before writing when it cannot obtain the registry, so do not apply a
partial or guessed scope.

This migration is intentionally narrower than the export hook above: it only
persists explicit negative decisions. It does not treat a missing registry row
as negative. The export hook closes that gap safely by requiring a positive
match in memory and failing open when the complete catalogue is unavailable.

Inspect the live scope before writing:

```shell
source .local-test.env && \
  DRY_RUN=true \
  poetry run python scripts/erc-4626/migrate-yearn-endorsement.py
```

Set `DRY_RUN=false` only after reviewing the output. The script copies a
non-overwriting `vault-metadata-db.pickle.bak-yearn-registry-exclusion*` backup
before atomically updating `vault-metadata-db.pickle`. It does not alter vault
leads, reader state, price Parquet files or historical observations. Use
`VAULT_DB` to select a non-default metadata database.

Run the public registry integration check when changing this integration. It
requires no credentials and is intentionally opt-in so the ordinary unit suite
remains deterministic:

```shell
source .local-test.env && \
  RUN_YEARN_REGISTRY_TEST=1 \
  poetry run python -m pytest tests/erc_4626/test_migrate_yearn_endorsement.py -k live
```

### update-vault-links.py

Metadata-only repair for persisted native vault-app links. The script selects
one protocol using `PROTOCOL_ID`, rebuilds only the relevant vault adapters
from their stored detection data, and updates `Link` values atomically. It does
not discover vaults, scan prices, or alter reader state. It does verify each
affected chain's configured JSON-RPC endpoint while constructing the adapters.

Always inspect the changes first:

```shell
source .local-test.env && \
  DRY_RUN=true \
  LOG_LEVEL=debug \
  PROTOCOL_ID=euler \
  poetry run python scripts/erc-4626/update-vault-links.py
```

The dry run logs a summary at `info` level and every proposed old/new link at
`debug` level.

After the updated adapter is deployed, apply the Euler link migration in the
production checkout. This changes only `vault-metadata-db.pickle`. Run
`export-data-files.py` afterwards to publish the refreshed pickle; it does not
rescan historical prices.

```shell
source ~/vault-scanner/vault-rpc.env && \
  (cd ~/vault-scanner/web3-ethereum-defi && \
    PROTOCOL_ID=euler \
    poetry run python scripts/erc-4626/update-vault-links.py)

source ~/vault-scanner/vault-rpc.env && \
  (cd ~/vault-scanner/web3-ethereum-defi && \
    poetry run python scripts/erc-4626/export-data-files.py)
```

| Variable | Description |
|----------|-------------|
| `PROTOCOL_ID` | Required protocol slug, such as `euler`. |
| `DRY_RUN` | Optional. Set to `true` to log proposed changes without writing. Default: `false`. |
| `VAULT_DB` | Optional metadata-pickle path. Default: `~/.tradingstrategy/vaults/vault-metadata-db.pickle`. |
| `LOG_LEVEL` | Optional console log level. Default: `info`. |

### backfill-tokenised-funds.py

Legacy one-off dispatcher for tokenised-fund metadata and NAV histories,
implemented per protocol under `eth_defi/tokenised_fund/<protocol>/backfill.py`.
Port a new tokenised-fund repair into a numbered migration that reuses those
helpers; see the [historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills) section of the migration
guide. Fundamental NAVs use daily sampling. Securitize BUIDL deployments use
the reviewed USD 1 estimate; ACRED, VBILL, STAC, HLSCOPE, BCAP and MI4 read
RedStone push feeds onchain, because RedStone's REST API rejects history older
than 30 days. Funds without an authoritative NAV source remain metadata leads
and their existing price rows are untouched.

### backfill-tokenised-fund-prices.py

Legacy one-off price-only repair of registered tokenised-fund products through
the recurring scan path. Port a new repair into a numbered migration; see the
[historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills) section of the migration guide.

### scan-vaults-all-chains.py

Scan ERC-4626 vaults across all supported chains with a live console dashboard.

```shell
poetry run python scripts/erc-4626/scan-vaults-all-chains.py
```

| Variable | Description |
|----------|-------------|
| `SCAN_PRICES` | Optional. Scan generic ERC-4626 prices after vault discovery for chains whose configuration permits it, and enable separately scheduled tokenised-fund feeds. Default: false in the command; production Compose defaults to true. Arc, Worldchain and Plume use this global switch. |
| `SKIP_TOKENISED_FUNDS` | Optional. When `SCAN_PRICES=true`, disable dedicated tokenised-fund price feeds and return their registered products to the generic chain price scan. Default: false. |
| `TOKENISED_FUND_PROTOCOLS` | Optional. Comma-separated focused feed selection, e.g. `securitize,asseto`. Unselected feeds remain visible as disabled; their products stay in the generic chain scan. |
| `TOKENISED_FUND_MAX_WORKERS` | Optional. Historical reader workers for tokenised-fund feeds. Default: 8. |
| `WISDOMTREE_DATASPAN_API_KEY` | Optional. Enables the WisdomTree DataSpan NAV feed; without it WisdomTree remains visibly disabled. |
| `RETRY_COUNT` | Optional. Number of retries on failure. |
| `TEST_CHAINS` | Optional. Comma-separated chain names to scan (for testing). Use `none` to skip all EVM chains. |
| `DISABLE_CHAINS` | Optional. Comma-separated chain names to exclude. |
| `SKIP_POST_PROCESSING` | Optional. Skip post-processing steps. |
| `MAX_WORKERS` | Optional. Parallel workers. Default: 50. |
| `LOG_LEVEL` | Optional. Default: WARNING. |
| `PIPELINE_DATA_DIR` | Optional. Directory for all pipeline files (parquet, pickle, DuckDB, state). Default: `~/.tradingstrategy/vaults`. |
| `LOOP_INTERVAL_SECONDS` | Optional. When >0, enables looped mode — ticks every N seconds. Default: 0 (single run). |
| `SCAN_CYCLES` | Optional. Per-item cycle intervals, e.g. `Ethereum=8h,Base=8h,Arbitrum=8h,Lighter Ethereum=4h,Lighter Robinhood=4h,GRVT=4h,Hypercore=4h,Hibachi=4h,ApeX=4h,Derive V3=24h,Core3=24h`. Legacy `Lighter=4h` applies to both Lighter deployments. |
| `DEFAULT_CYCLE` | Optional. Default cycle for items not in `SCAN_CYCLES`. Default: `24h`. |
| `MAX_CYCLES` | Optional. Exit after N cycles (for testing). Default: 0 (unlimited). |
| `LEAD_DISCOVERY_STATE_TIMEOUT` | Optional. Lead-discovery cache lifetime. A matching per-chain JSON state skips the incremental lead scan until it expires. An expiry resumes from the saved cursor and refreshes due vault metadata. Default: `7d`. |
| `FORCE_LEAD_DISCOVERY` | Optional. Bypass a valid lead-discovery cache for this invocation. In looped mode, it makes all configured EVM chains due in the next tick, then resets. It resumes from saved cursors while refreshing all vault classifications and metadata; replacement state is written only after persistence succeeds. Default: false. |
| `SCAN_HYPERCORE` | Optional. Enable Hyperliquid native vault scanning. Default: false. |
| `SCAN_GRVT` | Optional. Enable GRVT native vault scanning. Default: false. |
| `SCAN_LIGHTER` | Optional. Enable native pool scanning for both Lighter Ethereum and Lighter Robinhood. Default: false. |
| `SCAN_HIBACHI` | Optional. Enable Hibachi native vault scanning. Default: false. |
| `SCAN_APEX` | Optional. Enable ApeX native vault scanning and due history maintenance. Default: false. |
| `SCAN_DERIVE_V3` | Optional. Set to `false` to skip Derive v3 mainnet native vault scanning. Default: true. |

| `SCAN_VAULT_SETTLEMENTS` | Optional. Scan Lagoon and D2 settlement events during each successful EVM chain cycle. Default: true. The scan fills `vault-settlements.duckdb` before price cleaning; `vault_settlement_at` is then merged into the cleaned price frame during cleaning. Set to `false` only for debugging runs where new settlement event reads are deliberately skipped. Settlement scan failures are logged and shown in the dashboard without aborting the rest of the scanner cycle. |
| `VAULT_SETTLEMENT_START_BLOCK` | Optional. Inclusive settlement scan start block for forced backfills. Normally unset so scans continue incrementally from `vault-settlements.duckdb`. |
| `VAULT_SETTLEMENT_END_BLOCK` | Optional. Inclusive settlement scan end block for forced backfills. Normally unset so scans continue up to the just-completed chain scan end block. |
| `SKIP_CORE3` | Optional. Skip Core3 risk intelligence enrichment. Default: false. Core3 runs when its API key is configured and adds risk data to the top-vaults JSON. |
| `CORE3_API_KEY` | Optional. Core3 API key. If missing, Core3 is disabled for the run with a warning. |
| `CORE3_DATABASE_PATH` | Optional. Core3 DuckDB path. Default: `~/.tradingstrategy/vaults/core3/core3.duckdb`. |
| `CURRENCY_API_DB_PATH` / `CURRENCY_API_DATABASE_PATH` | Optional. Exchange-rate DuckDB bundle path. Default: `$PIPELINE_DATA_DIR/exchange-rates.duckdb`. |
| `CORE3_MAX_WORKERS` | Optional. Core3 API worker threads. Default: 8. |
| `CORE3_FETCH_SECTIONS` | Optional. Fetch detailed Core3 section endpoints. Default: true. Set to `false` to skip. |

#### Published price readiness

The all-chains pipeline publishes a small private `vault-scan-manifest.json`
after a successful cleaned-price data export. Live strategies can poll this
receipt instead of repeatedly downloading the full Parquet history. See the
[manifest contract and operations guide](../../docs/README-vault-scan-manifest.md)
for the JSON schema, storage mapping and deployment checks.

- Successful EVM and HyperCore price scans update
  `$PIPELINE_DATA_DIR/vault-price-scan-state.json`. Metadata-only scans do not
  advance these timestamps; skipped chains retain their previous provenance.
- Post-processing combines this provenance with per-chain maximum timestamps
  from the cleaned prices, obtains the uploaded price object's ETag, and writes
  `{UPLOAD_PREFIX}vault-scan-manifest.json` to
  `R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME` with `Cache-Control: no-store`.
- `SKIP_POST_PROCESSING=true` prevents publication. A failed or skipped data
  export cannot publish a new receipt. The old remote receipt may remain, so
  its existence alone is not evidence of a successful current scan.
- HyperCore uses chain ID `9999`, not HyperEVM's `999`. Approximately four-hour
  source observations do not imply an observation exactly at midnight or 24
  independent hourly samples. The chain maximum is not per-vault completeness.

No separate manifest enable flag is needed. The authenticated serving endpoint
and its Worker/CDN cache policy must be deployed and checked before a strategy
uses the receipt; uploading the R2 object alone does not enable the endpoint.

To smoke-test the manifest producer against the production local price snapshot
and private R2 bucket without replacing the live receipt, run:

```shell
# On the scanner host, from its deployed checkout.
source ~/vault-scanner/vault-rpc.env && \
  poetry run python scripts/erc-4626/smoke-test-vault-scan-manifest.py
```

The script uploads a uniquely named JSON object below `smoke-tests/`, reads it
back, and verifies its JSON, MIME type, `no-store` policy and ETag binding to
the existing private price object. It also requires the local and private price
files to have the same byte length before it writes the receipt, preventing a
manual test from pairing freshness fields with a stale uploaded Parquet. It
leaves the audit object in R2 and refuses any `MANIFEST_SMOKE_OBJECT_KEY`
outside that namespace. Local secret files that omit the production deployment
bucket variable may select an equivalent private test destination with
`MANIFEST_SMOKE_BUCKET_NAME`; the production alternative bucket remains the
default.

### Removed Xerberus risk enrichment

Xerberus discontinued the public REST API that supplied pool and protocol risk
scores, so the scanner no longer fetches or exports them. See
[issue #1862](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1862).
The `XERBERUS_*` and `SKIP_XERBERUS` variables are ignored. An existing
`~/.tradingstrategy/vaults/xerberus/` directory is no longer read or backed up
and can be deleted.
| `SKIP_SAMPLES` | Optional. Skip Ethereum-only sample file export. Default: false. |
| `HYPERSYNC_RPM` | Optional. Hypersync API requests-per-minute limit. Default: 80. Set below your API key's actual quota, leaving room for other scanners sharing the key. A local Monad check on 2026-10-01 reported a 30-request quota and used 20 RPM. |
| `HYPERSYNC_CONCURRENCY` | Optional. Hypersync stream concurrency. Default: 1 (sequential) in the all-chains scanner to avoid API pressure when scanning many chains. Set higher for faster throughput. See [Envio StreamConfig tuning](https://docs.envio.dev/docs/HyperSync/stream-config-tuning). |
| `RPC_TRACKING_DATABASE_PATH` | Optional. Shared JSON-RPC accounting DuckDB used by the generic EVM lead and price scanners. Default: `~/.tradingstrategy/rpc-tracking.duckdb`. |

The recurring tokenised-fund rows are `Asseto`, `Franklin`, `Libeara`, `Midas`,
`Ondo`, `OpenEden`, `Securitize`, `Spiko`, `Superstate`, `Sygnum`, `USYC` and
`WisdomTree`. They default to a 24-hour cycle and have their own dashboard and
cycle-state entries. Each product is continued from its latest valid raw price
in a separate stateless, address-scoped daily scan; newer missing-price rows
(stored as either null or `NaN`) do not conceal a price gap. These products
receive daily rather than hourly samples even though they share the historical
`vault-prices-1h.parquet`
file with generic vault price rows. If a product has no raw price row, its
first recurring cycle starts from the reviewed token deployment block. Keeping
one rewrite window per product prevents a new backfill from deleting a
neighbouring product's newer history. This favours broad history coverage over
an exact initial oracle boundary. Price rows begin only where the product
adapter's oracle or issuer source is available; pre-source sample points may be
empty. Disabled, unselected and product-filtered vaults remain under the generic
chain scanner. The dashboard's
`Last data` value is the newest valid daily sample timestamp, not the
original publication time of an oracle or issuer observation. Securitize is
therefore the recurring owner of BCAP and fills its missing sampled history as
far back as its reviewed source permits.

### Asseto registry refresh

The daily `Asseto` tokenised-fund row refreshes Asseto's public product registry
before it creates any Asseto adapter. The validated registry cache survives a
scanner restart at `~/.tradingstrategy/cache/asseto/registry-cache.json`; a
temporary upstream failure may rebuild known adapters from that cache but cannot
write stale metadata or introduce a new product. See
[`README-Asseto.md`](../../eth_defi/tokenised_fund/asseto/README-Asseto.md) for
source precedence, daily history, stale-cache and repair behaviour.

Dedicated tokenised-fund feeds retain one daily sample per selected block even
when the NAV is unchanged. This is intentional: a stable share price is still
a fresh observation and must advance the dashboard's `Last data` timestamp.

#### check-asseto-registry.py

Inspect the live Asseto registry and report products that the scheduled scanner
can or cannot use. The command is read-only.

```shell
poetry run python scripts/erc-4626/check-asseto-registry.py
```

#### Sparse observations and daily risk metrics

The common lifetime-metrics path regularises sparse price observations for
every vault, not only GMX. It builds one calendar-day share-price series per
vault, forward fills missing days and reuses that series for volatility,
Sharpe and drawdown calculations across all periods. This replaces the older
behaviour that treated irregularly spaced observations as equally spaced
returns, so historical Sharpe and volatility values can differ from older
exports.

Forward filling is an explicit approximation: an unobserved day receives a
zero return and accumulated movement falls on the next observed day. Metrics
therefore depend on observation cadence. For an otherwise eligible flat period,
the common export uses zero for volatility and null for Sharpe, because Sharpe
is mathematically undefined without volatility. Sharpe is also null for
periods shorter than 14 days or with fewer than 10 daily prices.

Absolute returns use the first and last valid real observations, including
the first day's movement before its daily close. They are available with two
observations with a non-zero starting price. Unavailable lifetime and fixed-period
fields remain null rather than implying zero performance, including when a
window starts at a zero price. A young vault's fixed-period
absolute return covers its available observations, which can be shorter than
the requested lookback; the period's sample timestamps identify that span.
Annualised returns are null until a fixed lookback has its full requested
history; lifetime CAGR requires 30 days. The elapsed-time calculation
includes fractional days. Each period includes `annualisation_error_reason`
when absolute returns exist but annualisation is withheld. A calculation
version change invalidates cached metrics, causing one full recomputation.

The annualisation floor prevents short extrapolations from entering CAGR
rankings; it is not a claim of statistical sufficiency. Sharpe and volatility
retain their separate data-quality rules and calendar-day approximation. A
partial first-day interval, including a flat one, contributes one observed
return to that approximation. Published sample counts refer to valid stored
observations rather than forward-filled calendar days. Native and USD views
use the same real observation cutoff whenever exchange rates cover it.

Arcus pTokens retain their first funded observation even before share supply
changes, and the generic spike filter preserves their observed leveraged NAV
moves. Daily bundles also keep the initial observation before the first day's
close so new vaults can publish charts on their first day. Every detected
Arcus pToken automatically receives
`directional_leverage` and `perpetual_futures` strategy tags, including products
without an address-specific display name. Existing metadata can be updated
with migration `008-vault-strategy-tags.py` after deployment; stop the persistent
scanner, inspect a dry run, apply the migration and restart the scanner. A
normal post-processing run then regenerates metrics and charts from existing
raw prices without a historical RPC rescan or reader-state changes.

Follow the numbered migration guide for the stopped-scanner preview/apply
procedure. Restart the same inspected image afterwards; the normal scanner
cycle performs cleaning, exports and uploads.

#### Lifetime metrics benchmark

``calculate_lifetime_metrics()`` and its daily preparation work on NumPy
arrays built once for the whole multi-vault frame, rather than on a pandas
DataFrame per vault. To measure a change to this code and prove that its
output is unchanged, record a reference run first, then compare against it:

```shell
LIFETIME_BENCHMARK_OUTPUT=/tmp/before.pickle \
poetry run python scripts/erc-4626/benchmark-lifetime-metrics.py

# After changing the code:
LIFETIME_BENCHMARK_COMPARE_WITH=/tmp/before.pickle \
poetry run python scripts/erc-4626/benchmark-lifetime-metrics.py
```

The script reads the cleaned hourly Parquet with the same columns as the
top-vault export and selects stablecoin vaults deterministically by SHA-256.
It reports the daily-preparation time, the metrics time and peak RSS.
``LIFETIME_BENCHMARK_N`` sets the sample size (default 1,000; ``0`` runs every
stablecoin vault). The comparison checks the rows exactly as they are exported
to JSON: column order, value types, since JSON writes ``0`` and ``0.0``
differently, and floats within a relative tolerance of ``1e-9``. It reads local
files only and never uploads.

On the 2026-09-25 production snapshot of 12,795 stablecoin vaults, daily
preparation took 9.6 s instead of 75.9 s and ``calculate_lifetime_metrics()``
22.8 s instead of 235.3 s, with no differing exported values.

#### GMX V2 liquidity-provider vaults

Arbitrum and Avalanche cycles include GMX V2 GM market tokens and GLV
multi-market tokens in the ordinary EVM vault scan. GMX V1 GLP is not
supported. The chain cycle is:

```text
lead discovery and GMX catalogue sync
  → prefill GMX value-and-supply observations
  → scan_prices_for_chain() for all eligible EVM vaults
  → common raw Parquet
  → common cleaning and lifetime metrics
```

GMX has no ERC-4626 ``convertToAssets()`` share price. Instead the reader uses
deposit-context ``MarketPoolValueUpdated`` and ``GlvValueUpdated`` events:

```text
share price equivalent = event USD value / corresponding event token supply
```

For GM, only post-deposit updates are accepted. GMX values deposits and
withdrawals with different PnL-factor and maximise/minimise settings, so mixing
the two contexts would create false returns. For GLV, ``GlvValueUpdated``
contains value and supply after execution; GLV shares are minted or burned
proportionally using the pre-flow ratio. GMX notes that GLV values can omit
shift, deposit or withdrawal fees when a GLV oracle price is used. The result
is an event-observed share-price approximation rather than a continuously
sampled canonical NAV.

The common writer retains the first row and subsequent share-price moves above
``DEFAULT_HISTORICAL_SHARE_PRICE_CHANGE_THRESHOLD``; it ignores flow-only
changes and sub-threshold noise. Raw Parquet remains sparse. Metric calculation
uses observed endpoints for returns and CAGR. For daily path metrics, the common
reader forward fills the last observation: an unobserved day receives a zero
return and the complete intervening movement falls on the next event day. This
is an accepted approximation that makes volatility, Sharpe and drawdown
available. Volatility and Sharpe remain sensitive to GMX operation cadence and
must not be interpreted as continuously sampled NAV statistics.

The resulting GMX share curve is displayed in USDC, while GMX itself values the
underlying shares in USD. The USDC label is a comparison convention: it does
not mean every product accepts USDC or has an onchain USDC NAV. It approximates
a single-sided USDC deposit only where USDC is accepted and does not model an
individual request. Accepted deposit tokens are product-specific. The curve excludes
execution fees, price impact, token spreads, deposit or withdrawal fees and
waiting time. GMX's transaction costs are not management or performance fees;
those two depositor-facing fields are zero in the common fee interface.

The observation cache is
``$PIPELINE_DATA_DIR/vault-historical-context.duckdb``. The file is shared by
the scanner, but GMX owns the ``gmx_historical_context`` table. It stores only
source event observations. Calculated share prices and TVL are written to the
normal vault Parquet files.

The original metadata migration, full backfill and examiner commands
(`migrate-gmx-vaults-metadata.py`, `backfill-gmx-vault-prices.py`,
`examine-gmx-vault-backfill.py` and `examine-gmx-vault-performance.py`) are
legacy one-offs. Port a new GMX history repair into a numbered migration that
prefills the event observations and then calls the common address-scoped
writer; see the [historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills) section of the migration
guide. The examiners remain useful read-only checks. A GMX history repair must
keep these rules:

- Read source events through bounded Hypersync `get()` pages rather than
  concurrent native streams, so dense history does not accumulate native
  response buffers; cache insertion stays idempotent.
- The GMX DuckDB table avoids `PRIMARY KEY` and `UNIQUE` constraints because
  DuckDB 1.5.0 ART indexes can corrupt the native heap on large file-backed
  databases under Python 3.14. Existing indexed tables are migrated
  transactionally, and application-level batch joins preserve idempotency.
- `examine-gmx-vault-backfill.py` checks source linkage, positive values, the
  ``total_assets = share_price × total_supply`` identity, duplicates and the
  common change threshold. `examine-gmx-vault-performance.py` reports
  ``3M CAGR``, ``3M volatility`` and ``3M Sharpe`` as ``N/A`` when the
  observation window does not satisfy the common three-month period rules.

The scheduled pipeline prefills at most
``GMX_INITIAL_CONTEXT_LOOKBACK_BLOCKS`` on its first run (default 100,000
blocks), then follows the existing per-chain price-reader state. This avoids
re-fetching a growing empty range when a chain has no recent GMX event. Use the
numbered backfill migration for older history.

#### YieldBasis leveraged LT markets

The Ethereum YieldBasis integration covers the four reviewed transferable yb-LP
markets: WBTC (market 7), cbBTC (market 8), tBTC (market 9) and WETH (market
10). The full product, accounting, risk and pipeline explanation is in
[`README-YieldBasis.md`](../../eth_defi/yield_basis/README-YieldBasis.md).

The ordinary Ethereum cycle performs this protocol-specific sequence:

```text
YieldBasis Factory pre-scan
  → lead-cache decision
  → generic lead discovery (only when due)
  → one metadata reconciliation
  → prefill yield_basis_historical_context
  → common raw Parquet price scan and cleaning
```

The pre-scan validates only reviewed products and the LT, Curve and AMM links
used by valuation and deposit availability. Its fixed snapshot is reconciled
once: immediately on a lead-cache hit, or after discovery on a cache miss so
any same-address generic
row is repaired. A failure leaves existing YieldBasis data intact and does not
stop unrelated Ethereum work. The price phase revalidates independently before
sampling the underlying LT PPS, asset/crvUSD oracle, effective and staked
supply, underlying decimal precision and marginal redemption preview. The
preview is the primary gross share-price input. A deterministic contract revert
leaves a logged sample gap instead of creating a fundamental-value fallback. A
transient provider error stops the manual bounded backfill for retry; the
recurring scanner instead withholds YieldBasis for that cycle and continues
unrelated Ethereum vaults. Products are not scheduled before their reviewed
deployment block, and context is committed in bounded idempotent batches.

The scheduled scanner bounds its first context prefill with
``YIELD_BASIS_INITIAL_CONTEXT_LOOKBACK_BLOCKS`` (default 100,000 blocks). Use
a numbered backfill migration for complete reviewed history. Later cycles follow the
shared per-chain price-reader position; YieldBasis contextual readers do not
own separate reader-state entries. ``MAX_WORKERS`` controls the threaded
archive-state reads and defaults to 4 in the backfill script.

The original metadata migration, history backfill and examiner commands
(`migrate-yield-basis-vaults-metadata.py`, `backfill-yield-basis-vault-prices.py`,
`examine-yield-basis-vault-backfill.py` and `examine-yield-basis-performance.py`)
are legacy one-offs. Port a new YieldBasis history repair into a numbered
migration that prefills the context table and then calls the common
address-scoped writer; see the [historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills) section of
the migration guide. The examiners remain useful read-only checks.

A YieldBasis history repair must keep these accounting rules:

- The first run after upgrading from earlier accounting logs and removes
  context rows for the four reviewed products that cannot reproduce a
  TRD-inclusive share price; context for products outside the current
  allow-list is preserved. Endpoint conversion is a fixed VaultBase cost
  assumption and is not historical context.
- The full backfill reconstructs redemption inputs and replaces the four
  earlier YieldBasis histories in the address-scoped Parquet write. Do not rely
  on an ordinary bounded scanner cycle for this accounting migration.
- After a full backfill, `examine-yield-basis-vault-backfill.py` with
  `REQUIRE_ALL_PRODUCTS=true` must reproduce every gross raw share price from
  the exact redemption inputs. `examine-yield-basis-performance.py` prints
  redemption-basis gross USD CAGR and depositor net USD CAGR alongside
  fundamental underlying-token lifetime and three-month CAGR using identical
  endpoint blocks. Depositor net CAGR uses fundamental PPS at entry, redemption
  value at exit and the fixed 10-bps generic stablecoin conversion once at each
  endpoint; it does not include price impact.

Both Lighter deployments use synthetic native-pool chain ID `9998`; their
address prefixes distinguish price series. Lifetime-metrics export the
additional `deployment_chain_id` (`1` for Ethereum or `4663` for Robinhood)
and `deployment` slug. The Lighter DuckDB schema migration runs automatically
when an existing database is opened. See the
[Lighter native-pool pipeline](../lighter/README-lighter-vaults.md) for the
storage and partial-scan replacement rules.

#### Flying Tulip reward-equivalence backfill

The backfill command in this section is a legacy one-off. Port a new
history repair into a numbered migration; see the
[historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills) section of the migration guide.

Flying Tulip sftUSD has separately claimable FT rewards. Its historical series
is therefore a non-redeemable,
reward-reinvested ftUSD share-price equivalent. The complete backfill streams
the official Ethereum, BNB Chain and Sonic sftUSD event histories with
Hypersync, and records FT/ftUSD Curve oracle provenance in the shared context
database. It does not directly write common price Parquet rows.

Performance tracking starts at Ethereum Curve pool deployment block
`25,531,725` (Unix timestamp `1,784,042,255`). The first sftUSD settlement on
or after that boundary establishes an equivalent price of 1.0, and subsequent
settlements compound returns. Earlier epochs are excluded because the
canonical FT/ftUSD market did not yet exist. Deployment-to-boundary mint and
burn events remain in the source cache solely to reconstruct the correct
post-boundary supply and TVL.

Curve EMA observations may be at most seven days old. This ceiling was chosen
after the complete real backfill observed a longest post-deployment no-update
interval of about 4.7 days. The collector and replay both enforce it, so a
previous accepted price cannot silently bridge a longer future market gap.

```shell
source .local-test.env && \
  poetry run python scripts/erc-4626/backfill-flying-tulip-history.py

source .local-test.env && \
  poetry run python scripts/erc-4626/examine-flying-tulip-vaults.py

# Refresh only previously discovered Flying Tulip metadata rows; this never
# changes reader state or historical price Parquet files.
source .local-test.env && DRY_RUN=true \
  poetry run python scripts/erc-4626/migrate-flying-tulip-vault-metadata.py
```

The examiner is read-only and fails on incomplete source history, duplicate
event keys, non-contiguous epochs, missing or stale Curve prices, or a
contextual-reader replay invariant failure. Set `CONTEXT_DATABASE` to inspect
an isolated DuckDB; the reviewed dormant BNB Chain deployment is accepted as
empty. Use `REQUIRE_ALL_CHAINS=false` only for an intentionally bounded or
in-progress backfill.

The backfill defaults to one concurrent Hypersync stream at 20 requests per
minute. It displays progress for source chunks, timestamp cache gaps and Curve
oracle reads; stopping it is safe because every completed source chunk,
timestamp chunk and oracle observation is committed. A provider may still
return a retryable rate-limit response. Use
`FLYING_TULIP_HYPERSYNC_RPM` and `FLYING_TULIP_HYPERSYNC_CONCURRENCY` only when
the available provider quota supports higher values. Generic `HYPERSYNC_RPM`
and `HYPERSYNC_CONCURRENCY` take precedence.

#### Flying Tulip ssftUSD metadata refresh

Migration `001-flying-tulip-ssftusd-metadata.py` refreshes the fixed Ethereum
ssftUSD deployment's classification, descriptions, notes, fees and capacity.
Use the numbered migration guide linked above and the production host launcher.
Both preview and apply require the looped scanner to be stopped. The broader
tool for the original three sftUSD deployments is legacy reference; port any
later repair into a new numbered migration instead of running that entrypoint.

The numbered repair preserves price Parquet, reader state, leads and timestamp
caches. Missing or conflicting target identity fails before writing. After the
batch succeeds, restart the same inspected scanner image for publication.
Check the exported target for protocol `Flying Tulip`, ssftUSD descriptions and
removal of the zero-address cap reason. Earlier capacity values remain historical
observations of an invalid receiver, rather than evidence of a global cap.

#### Flying Tulip description migration

Migration `010-flying-tulip-strategy-descriptions.py` restores the strategy
explanation and refreshes the copy for the three reviewed sftUSD deployments
on Ethereum, BNB Chain and Sonic, plus Ethereum ssftUSD. It updates only
`_description`, `_short_description` and `_notes`, together with sftUSD's
`_protocol_notes`. Expect up to four existing rows and fifteen changed fields.
Missing rows are reported without creating them; conflicting protocol
classifications abort before any metadata is changed. No RPC is needed.

The standalone `migrate-flying-tulip-descriptions.py` is legacy reference and
must not be run for this refresh. Use the [numbered migration production
runbook](../../.claude/docs/migration-scripts.md#production-runbook). Deploy the
new accessor code and build the stamped image before maintenance; stop the
daemon and competing writers before preview and apply. Review the preview
counts, then apply all pending migrations through `vault-migrate`.

The repair preserves names, flags, fees, unrelated metadata, price Parquet,
reader state, leads, timestamps and historical context. A successful migration
is skipped on later runs. Restart the same inspected image with normal export
and upload work enabled to publish the refreshed vault fields and the protocol
and curator YAML. Validate both staking products' descriptions and strategy
notes in the public exports after a successful scanner cycle.

#### Lead discovery cache

Each EVM chain stores its successful lead and metadata refresh status in
`$PIPELINE_DATA_DIR/lead-discovery-state-{chain_id}.json`. While its signature
and timestamp are valid, the scanner can skip lead discovery and reuse
`vault-metadata-db.pickle` while price scans continue. The signature covers
lead detection, the enabled chain configuration, classifier rules, reviewed
deployments on this chain and the metadata version. Pending work with
outdated or missing classification details also triggers discovery before
the scanner chooses an adapter. It verifies the chain ID before selecting
cached metadata. A missing, malformed, expired or changed state triggers an
incremental event read from the saved cursor, followed by classification and
metadata refreshes where their separate cache deadlines or code versions
require them. Missing catalogue rows are rebuilt even if a metadata sidecar
still marks them fresh. The cache can therefore delay
a new lead by up to the configured timeout, but it never resets price Parquet
or reader-state data.

After reclassification, a fresh observation can keep its deadline when the
features, adapter class and metadata version match. A failed observation
also requires the original classifier signature. The discovery receipt
expires at the earlier of the configured timeout and the first completed
metadata observation due for refresh. The scanner checks pending retries
on each cycle. [Migration 144](../../migration/scripts/144-vault-metadata-rpc-provenance.py)
adds these details to verified legacy records without extending deadlines.
Follow the [migration runbook](../../.claude/docs/migration-scripts.md#production-runbook)
before deploying the scanner.

Minimum deposits use a separate 30-day metadata tier in the existing vault
catalogue. A live metadata rebuild reuses these fields until 30 days have
elapsed since the last successful read. The first rebuild at or after expiry
refreshes them. A failed read retains the previous value so the next rebuild
can retry. Classification or denomination changes trigger a fresh read.
`FORCE_LEAD_DISCOVERY=true` bypasses the deadline. A failed forced read
clears the date so the next rebuild retries.

The initial discovery for a chain requires HyperSync. The scanner refuses a
genesis-to-head JSON-RPC event read rather than putting uncontrolled load on an
RPC provider.

Routine price selection applies `BROKEN_VAULT_CONTRACTS` before constructing
adapters or qualifying freshness coverage. These intentionally excluded
contracts retain their catalogue entries, old prices and saved reader state,
and the admission log and accounting metrics report the number skipped.
An address-scoped historical repair that explicitly selects a blacklisted
contract, or whose activity/adapter filtering leaves a requested address
without a supplied vault, fails before replacing any rows. This also applies
when the historical writer is called directly through `scan-prices.py`.

The local Monad check on 2026-10-01 also found three aPriori/ShMonad vaults
whose asset address is the native-token sentinel `0xEeee…`. The generic
ERC-20 metadata path leaves their denomination unavailable; their USD TVL
cannot be verified. This produces a `degraded` accounting outcome even when
all required vaults have recent prices and the stablecoin JSON export succeeds.
Native-asset metadata support remains a separate follow-up; do not interpret
these unverified values as USD TVL.

#### JSON-RPC usage accounting

Set `PROFILE_VAULT_METADATA_RPC=true` and `LOG_LEVEL=info` on the all-chain
scanner to log direct metadata attempts by adapter, method and four-byte
selector. The profile includes retries. Shared Multicall inputs are reported
as subcalls separately from physical requests. The profile is disabled by
default and adds no DuckDB columns.

The [manual recovery check](check-scanner-rpc-recovery.py) replays two
Ethereum failures or compares metadata reads using a trusted catalogue copy.
See the [fixed-block instructions and results](../../docs/claude-plans/2026-12-21-vault-scanner-rpc.md#implementation-and-measured-verification)
for the required inputs and the scope of the before and after counts.

The Enzyme Blue comparison defaults to Ethereum. To compare direct and batched metadata at a fixed block, use a
trusted local catalogue copy and load the archive RPC configuration for the
chosen chain. For Ethereum, run the following command.

```bash
PYTHONPATH="$PWD" SCANNER_RPC_METADATA_BLUE_ONLY=true \
  SCANNER_RPC_METADATA_CATALOGUE=/path/to/vault-catalogue.pickle \
  SCANNER_RPC_METADATA_CHAIN_ID=1 SCANNER_RPC_METADATA_BLOCK=26697941 \
  PROFILE_VAULT_METADATA_RPC=true MAX_WORKERS=1 \
  poetry run python scripts/erc-4626/check-scanner-rpc-recovery.py
```

Use chain ID `1` with `JSON_RPC_ETHEREUM`, `42161` with
`JSON_RPC_ARBITRUM`, or `8453` with `JSON_RPC_BASE`. Replay an archive block
for the selected chain. The check samples up to sixteen named vaults whose
only detected feature is Enzyme Blue, ordered by deposit count and address.
It uses separate temporary token caches for the direct and batched passes
and repeats each with its cache warmed. It compares metadata fields and
reports physical RPC attempts, preparation time and direct methods and selectors.
`PROFILE_VAULT_METADATA_RPC=true` also logs the encoded preparation subcalls.

The all-chain scanner, `scan-vaults.py`, and `scan-prices.py` store physical
EVM JSON-RPC attempts in `~/.tradingstrategy/rpc-tracking.duckdb`. Override the
path for an isolated run with `RPC_TRACKING_DATABASE_PATH`. The scanners hold
the normal pipeline writer lock for the complete DuckDB connection lifetime,
so standalone and daemon scans cannot write concurrently. A standalone command
exits with an operator-readable error if another scanner still holds the lock
after 60 seconds; stop the daemon or retry when its tick has finished.

Calls are separated into `lead_discovery` and `price_scan` phases. For lead
discovery, `items_scanned` is the number of unique candidate addresses sent to
onchain feature probing. For price scans it is the number of filtered,
supported vault readers sent to the historical scan. A retry appends its calls
to the same cycle; daily aggregation sums calls but takes the maximum item count
for the cycle so the retried population is not multiplied.

Each physical fallback-provider attempt is counted under its concrete provider
hostname, including failed attempts and provider-switch `eth_chainId` checks.
Provider-domain values omit schemes, credentials, URL paths, query strings,
and API keys. A Multicall3 batch is one `eth_call`; its inner encoded contract
calls are not counted separately. Transport retries hidden below
`HTTPProvider.make_request()` cannot be observed. Failed or terminated
subprocess tasks may also leave a lower-bound count because their in-memory
counter cannot be returned to the parent.

The separate `vault_rpc_api_errors` table stores the provider error-message
breakdown by chain, phase, cycle, provider domain, error code, and message.
JSON-RPC codes use their decimal value, HTTP failures use values such as
`http_429`, and transport failures use the exception class name. Error messages
are stored as received from the provider. They may contain endpoint credentials
or request-specific values, and distinct messages create distinct database
rows. Treat the tracking database and scanner logs as sensitive operational
data and monitor their size during sustained provider failures.

Hypersync, archive-node preflight, native protocol APIs, settlement scanning,
post-processing, Core3, currency-rate, and export traffic are excluded. A scan
crossing midnight remains attributed to the UTC date on which its cycle began.
After each EVM chain the scanner displays current-cycle method totals, daily
phase/provider totals, and any current-cycle RPC errors.

Daily calls and item counts can be queried without double-counting methods or
retries:

```sql
WITH cycles AS (
    SELECT
        chain,
        phase,
        cycle_started,
        cycle_number,
        SUM(call_count) AS calls,
        MAX(items_scanned) AS items_scanned
    FROM vault_rpc_api_calls
    WHERE cycle_started = CURRENT_DATE
    GROUP BY chain, phase, cycle_started, cycle_number
)
SELECT
    chain,
    phase,
    SUM(calls) AS calls,
    SUM(items_scanned) AS items_scanned
FROM cycles
GROUP BY chain, phase
ORDER BY chain, phase;
```

Arc, Worldchain, Plume, Tempo and Robinhood Chain are included in the default
all-chain schedule when their respective `JSON_RPC_*` variables are configured.
Discovery runs by default, and their generic hourly price scans run when
`SCAN_PRICES=true`. Both Compose scanner services pass the RPC variables
through. An explicit `CHAIN_ORDER` or `DISABLE_CHAINS` setting can still
exclude a chain. The Nest migration backfills Nest entrypoints and fills the
timestamp cache over their required historical range. Earlier vaults from
other protocols may need additional cached blocks; restore or prepopulate
those ranges on the production host before enabling recurring price updates.
Dedicated tokenised-fund
feeds and settlement-event scanning retain their independent selection. For a
focused Tempo-only dry run:

```shell
source .local-test.env && \
TEST_CHAINS=Tempo \
SCAN_PRICES=false \
SKIP_POST_PROCESSING=true \
poetry run python scripts/erc-4626/scan-vaults-all-chains.py
```

Adding chains changes the lead-discovery configuration signature. The first
production cycle after deployment will therefore refresh discovery and
metadata for every configured EVM chain once; schedule the rollout with that
one-off provider load in mind.

#### Pipeline logs and JSON provenance

The all-chains scanner appends its primary operational log to
`logs/scan-all-chains.log`. Post-processing helpers also append their detailed
logs to `logs/export-data-files.log`, `logs/export-protocol-metadata.log`, and
`logs/export-spark-lines.log`.

The exported `top_vaults_by_chain.json` and `stablecoin-vault-metrics.json`
contain `generated_at` and `metadata.version.commit_hash`. The Ethereum sample
JSON carries this metadata unchanged. `vault-export-state.json` records the
same commit under `metadata.version.commit_hash` with its `updated_at`
timestamp, while `scan-cycle-state.json` contains `generated_at`,
`metadata.version.commit_hash`, and an `items` mapping.

These operational/version records are not price-readiness receipts.
`vault-price-scan-state.json` separately tracks successful price collection;
the remote `vault-scan-manifest.json` binds that provenance and cleaned
timestamps to the uploaded price ETag. It does not certify the freshness of
metadata, risk metrics, crypto-bundle files or public samples.

The raw `vault-prices-1h.parquet`, cleaned
`cleaned-vault-prices-1h.parquet`, and Ethereum sample Parquet carry the same
Docker version mapping in their file-level `metadata.version` key. The value
is a UTF-8 JSON object containing `tag`, `commit_message`, and `commit_hash`.
For example, inspect it with PyArrow:

```python
import json
import pyarrow.parquet as pq

metadata = pq.read_metadata("cleaned-vault-prices-1h.parquet").metadata
version = json.loads(metadata[b"metadata.version"])
print(version["commit_hash"])
```

After the raw and Brotli top-vault JSON objects have been uploaded to every
configured bucket, the scanner logs one grep-friendly success record:

```text
VAULT_JSON_PUBLISHED: object=top_vaults_by_chain.json generated_at=... commit_hash=...
```

Use `rg 'VAULT_JSON_PUBLISHED' logs/scan-all-chains.log` to find the latest
fully published vault JSON and the exact scanner build that produced it.

Core3 runs after EVM and native vault scans and before post-processing. This
keeps the Core3 DuckDB closed before `eth_defi.vault.top_vaults_json` reads it
and before `export-data-files.py` uploads it to R2.

### scan-prices.py

Scan historical vault share prices and fees for all discovered vaults on a single chain.

```shell
JSON_RPC_URL=$JSON_RPC_BASE poetry run python scripts/erc-4626/scan-prices.py
```

| Variable | Description |
|----------|-------------|
| `JSON_RPC_URL` | Required. RPC endpoint. |
| `FREQUENCY` | Optional. Sampling frequency (`1h`, `1d`). Default: `1h`. |
| `START_BLOCK` | Optional. Start scanning from this block. Default: auto-detected from reader states. |
| `END_BLOCK` | Optional. Stop at this block. Default: latest. |
| `MAX_WORKERS` | Optional. Parallel workers. Default: 20. |
| `VAULT_ID` | Optional. Comma-separated list of vault specs to scan (format: `chain_id-address`). When set, only those vaults are scanned and their saved reader states are cleared for a fresh scan. Parquet deletion is vault-aware — other vaults' data is preserved. |
| `READER_STATE_DATABASE` | Optional. Custom reader state pickle path. |
| `UNCLEANED_PRICE_DATABASE` | Optional. Custom parquet output path. |
| `OUTPUT_FOLDER` | Optional. Custom output directory. |

#### Scanning specific vaults

You can scan a subset of vaults using `VAULT_ID` with comma-separated vault specs.
This is safe to run against production data — only the specified vaults' parquet rows
are deleted and rewritten.

```shell
# Scan all Ember vaults on Ethereum from scratch
VAULT_ID="1-0xf3190a3ecc109f88e7947b849b281918c798a0c4, 1-0x373152feef81cc59502da2c8de877b3d5ae2e342, 1-0x0b9342c15143e8f54a83f887c280a922f4c48771, 1-0x821fc97196d47566b618d27515df2c5201cc4125, 1-0xde88c15bbc9c4254a147a964f1fc937bae12712e, 1-0xb920ed46dec7455d0caf52b357d9a9f55b4daeca, 1-0x7e1916fa3bb694d4e7a038771e8fe97222e775ca, 1-0x9be9294722f8aad37b11a9792be2c782182cafa2, 1-0x2b13311fd553e74b421d4ccc96e348f71e179dcf" \
JSON_RPC_URL=$JSON_RPC_ETHEREUM \
START_BLOCK=1 \
poetry run python scripts/erc-4626/scan-prices.py
```

### Nest migrate-vaults.py

`scripts/nest/migrate-vaults.py` is the one-off Nest migration entry point. It
verifies every active first-party route onchain, repairs the metadata pickle,
then fills the dense per-chain timestamp cache through Envio HyperSync and
backfills hourly raw and cleaned prices through the common address-scoped
writers. The backfill replaces only selected Nest entrypoint histories. It
uses the freshly fetched catalogue when rebuilding adapter rows, and preserves
cached descriptions during a temporary CMS outage in normal scanner reads.
It retains every hourly observation because daily NAV changes can be smaller
than the shared scanner's 10-basis-point sparse retention threshold. Existing
sparse histories may therefore give slightly different monthly CAGR until
they are rescanned with this migration.
Routine Nest readers also retain every successful sample, so the recurring
scanner does not restore the sparse retention threshold on these routes.
They bypass the generic deposit-count activity shortcut because a catalogue
import has no observed event counts. Their original history start is retained.
Stateful polling remains adaptive: a routine rescan of small or inactive routes
can replace hourly migrated observations with daily or weekly samples.
The migration does not clear or advance the recurring scanner's reader states
or discovery cursors. On Monad, the historical reader starts at the provider's oldest
readable state and retains older existing prices. Raw prices cover every
selected route; the public cleaned Parquet receives only denominations that
the shared stablecoin policy recognises, including Plume's `pUSD`, whose
[issuer documents 1:1 USDC backing and redemption](https://www.plume.org/pusd).
Routes denominated in `PRIME` or `XUPL` remain in raw history until their
denomination policy is reviewed separately.

The default scope is every active route on every supported Nest chain. As of
2026-10-06, the public catalogue had 81 active EVM routes on 10 chains.
The migration excludes Solana mints published for nine active products.
Nest's product-level TVL may include positions beyond these entrypoints. A dry run
verifies all selected contracts and prints each chain's earliest published start
block and timestamp-cache status without writing pipeline data:

```shell
source .local-test.env && PYTHONPATH=. DRY_RUN=true poetry run python scripts/nest/migrate-vaults.py
```

Apply the metadata and historical migration after coordinating with the
looped scanner. The command holds the shared `scan-pipeline` writer lock from
the metadata read through the final export. Its HyperSync cache
fill may take time on chains without a retained dense timestamp cache:

```shell
source .local-test.env && PYTHONPATH=. DRY_RUN=false poetry run python scripts/nest/migrate-vaults.py
```

The applied run requires `JSON_RPC_*` URLs for all active Nest chains and
`HYPERSYNC_API_KEY`. `MAX_WORKERS` controls threaded RPC reads (default 8), and
`PIPELINE_LOCK_TIMEOUT` controls how long to wait for the scanner lock (default
60 seconds). Set `HYPERSYNC_RPM` below the Envio token's request quota, leaving
room for other processes using the same token. The cache reads timestamp-only
pages and acquires a rate-limit slot for every HTTP request, then saves each
500,000-block chunk. An exhausted quota stops the run; wait for the provider
window to reset and rerun with a lower request rate or higher provider quota.
Completed cache chunks are reused. Use `NETWORKS` for a focused repair. Set
`NEST_SCAN_PRICES=false` only when historical prices must deliberately be left
unchanged. An isolated run must set `VAULT_DB_PATH`,
`UNCLEANED_PRICE_DATABASE`, `CLEANED_PRICE_DATABASE` and
`TIMESTAMP_CACHE_DIR` together to avoid mixing private metadata with shared
price or timestamp data. The raw and cleaned Parquet copies must exist before
an applied history run. The migration backs up metadata and can be rerun after
an interrupted chain because every price write is address-scoped and atomic.
The script does not save a migration completion cursor: rerunning the default
command rescans completed chains as well. Use `NETWORKS` with the remaining
chain names to resume a partially completed run. A cleaned-history validation
failure stops the migration while preserving the existing cleaned file; the
raw history already committed for that chain remains available for diagnosis.
The migration preserves scheduled reader state, so a chain without saved
progress can be rescanned by its first routine cycle. Prepopulate or restore
the production timestamp cache before enabling the recurring price scanner.

The final stage rebuilds the public JSON using the normal exporter, including
the Plume, Ethereum, alphabetical chain preference, then USDC, USDT, pUSD
within the chosen chain, and reviewed curator records. Selected
Nest identities bypass the metrics freshness cache so repaired classifications
replace stale retained records. Historical returns are calculated from the
existing cleaned Parquet; the normal TVL qualification still applies. Export
and metrics state are refreshed, with backups of their original files, while
reader state and price files are preserved by a metadata-only run. Set
`NEST_EXPORT=false` to defer the export stage. If the cleaned Parquet is absent,
the script logs a warning and leaves export generation to a later run.

#### Repair cached Arc classifications

Arc rows discovered before Nest's Arc probe was enabled can still be saved as
`<unknown ERC-7540>`. The discovery cache now includes the classifier signature,
so future classifier changes invalidate it immediately. For an immediate repair,
the migration verifies all three active Arc routes onchain, refreshes metadata,
and regenerates listings from collected history. It requires `JSON_RPC_ARC`;
this metadata and export repair does not require HyperSync.

In Bash inside the scanner Docker container, preview then apply:

```bash
NETWORKS=arc NEST_SCAN_PRICES=false DRY_RUN=true python scripts/nest/migrate-vaults.py
NETWORKS=arc NEST_SCAN_PRICES=false DRY_RUN=false python scripts/nest/migrate-vaults.py
```

Use the deployed checkout containing this fix and the normal mounted scanner
data. To test a private copy locally, set `VAULT_DB_PATH` to its metadata pickle;
the cleaned Parquet and rebuilt JSON default to that pickle's directory. Export
state overrides must also stay in this directory. Use `source .local-test.env`
and `PYTHONPATH=. poetry run python` for local commands. Vaults without enough
price history or TVL remain absent from the public export. This repairs Arc's
classification; it does not establish parity with Nest's product-level TVL.
If a preferred chain already represents the product, the repaired Arc route
keeps its metadata and history without receiving a separate public listing.
The rebuild covers the entire stablecoin export. Optional Core3 and
feed databases are read from this pipeline directory, never from a different
checkout's default state. Copy those databases too when testing a complete
export with risk scores and feed metadata; absent databases omit their optional
enrichment. Export rebuilding can be rerun after metadata has already been
repaired, including after an interrupted export stage.

After the scan, run `scripts/nest/list-vaults.py` against the resulting metadata
and export files to check route names, curator records, TVL, one-month CAGR and
all-time CAGR. The public export lists each Nest share token once across chains,
preferring Plume, then Ethereum, then other chains alphabetically by their
canonical display name. Within that chain it prefers USDC, then USDT, then pUSD.
The catalogue audit still shows alternative chain and deposit routes:
`Export: NO` is expected when another route represents their product.
TVL and returns belong to the selected chain; balances on omitted chains are
excluded from public totals. All entrypoints retain their scanner
metadata and price histories. The report prefers net returns when available
and labels gross fallbacks. `History since` defines the available window behind
all-time CAGR.
The Nest adapter does not decode management or performance fees, so gross
CAGR does not establish returns after all fees. Report name checks compare
the export against local metadata rather than independently verifying the CMS
name of every legacy route.
Nest's displayed yield may instead use simple annualisation or composition
yield; compare against its NAV yield over the same dates before interpreting a
difference as an incorrect price. Timestamp caches with legacy primary keys are
migrated transactionally before ingestion, preserving their existing rows.

### Nest migrate-export-routes.py

`scripts/nest/migrate-export-routes.py` repairs duplicate Nest listings in an
existing public JSON export. It uses the recurring exporter's selection rule:
one entrypoint per share token across chains, preferring Plume, then Ethereum,
then other chains alphabetically. Within the preferred chain it selects USDC,
then USDT, then pUSD. The selected record's TVL, returns, dates and stale flags
are preserved; TVL is not summed across chains. Public Nest TVL therefore falls
when other chain balances are omitted, and should not be interpreted as total
product assets across every deployment. The preview logs both listing counts
and selected-chain TVL before and after the repair.
Existing category TVL totals are recalculated for the selected records, and unused curator/protocol metadata is removed from the
export. An export without categories keeps that optional field absent.

The scanner metadata pickle contains legitimate contracts on different chains
and for different assets, so it keeps every entrypoint. Prices, reader state,
metrics state and sticky qualification records are preserved. This repair replaces only the
public export, under the shared pipeline writer lock, after saving a unique
sibling backup. Price timestamps and the original exporter build stamp remain
unchanged. A repeated run on a repaired export does not rewrite it.

First test a copy with an isolated `PIPELINE_DATA_DIR`, then preview and apply:

```shell
export PIPELINE_DATA_DIR=/tmp/nest-route-migration-copy
poetry run python scripts/nest/migrate-export-routes.py
DRY_RUN=false poetry run python scripts/nest/migrate-export-routes.py
```

The directory must already contain `top_vaults_by_chain.json`. Set
`VAULT_EXPORT_PATH` to repair a differently named JSON file; the lock still
comes from `PIPELINE_DATA_DIR`. No RPC or HyperSync token is required.

On the production host, enter the configured Compose service so the existing
scanner state is mounted:

```bash
source ~/vault-scanner/vault-rpc.env
(cd ~/vault-scanner/web3-ethereum-defi && docker compose run --rm --entrypoint /bin/bash vault-scanner-oneshot)
```

Then, in Bash inside the updated scanner Docker container:

```bash
export PIPELINE_DATA_DIR=/root/.tradingstrategy/vaults
python scripts/nest/migrate-export-routes.py
DRY_RUN=false python scripts/nest/migrate-export-routes.py
```

Deploy the updated exporter before using the repair, since an older scanner can
restore duplicate listings. The next normal export/upload publishes selected
routes and regenerates public samples. This offline repair is optional when
the updated scanner will generate a fresh export immediately.

### Enzyme backfill-history.py

`scripts/enzyme/backfill-history.py` is the targeted migration for both
non-ERC-4626 Enzyme families. Enzyme Onyx is discovered from the official Base
SharesFactory's `ProxyDeployed` events. Enzyme Blue is discovered from each
reviewed chain's persistent Dispatcher `VaultProxyDeployed` event stream. The
script scans each supported chain once, then upserts only those Enzyme leads
and metadata; it never resets general vault discovery.

Historical reads are scoped to the discovered vault addresses, preserving all
unrelated raw and cleaned price histories. One shared history-reader invocation
handles every Enzyme vault on each chain; at each sampled block, the adapter's
share-price and total-supply calls are combined by Multicall3. Existing good
metadata is not read again unless `ENZYME_REFRESH_EXISTING_METADATA=true`,
except that Blue or Onyx rows with missing or ``unknown`` deposit permission
are automatically repaired from the current PolicyManager or active Onyx
deposit-handler index. Rows whose `Link` still targets the generic Enzyme
discovery catalogue are rewritten locally so both architectures publish a
direct address-specific vault page; this deterministic repair makes no token,
fee or policy RPC calls. The calculated total value is denominated in the vault's
named value asset, so it is not necessarily a US-dollar valuation. Metadata
refreshes read current management, performance, entrance, exit and (for Blue)
protocol fees.
Historical fee rates remain TODO because fee-handler/tracker replacement and
fee-configuration events must first be backfilled.

The current standard Onyx FeeHandler exposes management, performance, entrance
and exit settings, but no separately configured protocol fee. Its ``Mgmt fee``
is therefore its full user-facing recurring management charge. Blue's ``Mgmt
fee`` is the corresponding investor-facing sum of the fund manager fee and
ProtocolFeeTracker rate. Enzyme's protocol fee applies to Assets Under
Technology rather than gains above a high-water mark, so it is included in
``Mgmt fee``. ``Protocol fee`` is exported separately for the calculation
``manager fee = Mgmt fee - Protocol fee``.

Run a read-only discovery plan first:

```shell
source .local-test.env && \
DRY_RUN=true \
poetry run python scripts/enzyme/backfill-history.py
```

Run the full migration with archive-capable RPC URLs for Ethereum, Polygon,
Base and Arbitrum, plus retained per-chain timestamp caches:

```shell
source .local-test.env && \
DRY_RUN=false \
FREQUENCY=1d \
poetry run python scripts/enzyme/backfill-history.py
```

| Variable | Description |
|----------|-------------|
| `JSON_RPC_ETHEREUM` / `JSON_RPC_POLYGON` / `JSON_RPC_BASE` / `JSON_RPC_ARBITRUM` | Required archive-capable RPC connections for the supported Enzyme chains. |
| `HYPERSYNC_API_KEY` | Required for the official factory-event stream and historical timestamp cache. |
| `DRY_RUN` | Discover and print the plan without writing. Default: false. |
| `ENZYME_SCAN_PRICES` | Set to `false` to add leads and metadata only. Default: true. |
| `ENZYME_CLEAN_PRICES` | Set to `false` to leave cleaned histories unchanged. Cleaning runs only after a raw-price scan. The exhaustive factory discovery includes inactive vaults that have no cleanable history; these are omitted from cleaned output without failing the migration. Default: true. |
| `ENZYME_REWRITE_TARGETED` | Rewrite every selected Enzyme history from its factory creation block. Otherwise resumes after each vault's latest raw row; a new vault starts at its factory creation block. Default: false. |
| `ENZYME_DISCOVERY_START_BLOCK` | Optional lower block for factory-event discovery. Default: the reviewed Enzyme deployment block for each chain. |
| `ENZYME_REFRESH_EXISTING_METADATA` | Refresh good metadata rows as well as missing or broken rows. Default: false. |
| `ENZYME_REFRESH_BLUE_FEES` | Refresh every Blue row's current fees without refreshing healthy Onyx rows. Used by `migrate-blue-fees.py`. Default: false. |
| `ENZYME_REFRESH_ENZYME_FEES` | Refresh every Blue and Onyx row's current fee schedule. Used by `migrate-enzyme-fees.py`. Default: false. |
| `FREQUENCY` | Historical frequency, `1h` or `1d`. Default: `1d`. |
| `START_BLOCK` / `END_BLOCK` | Optional inclusive historical price bounds. `START_BLOCK` overrides the normal per-vault resume point, so use it only for a scoped repair. |
| `ENZYME_END_BLOCK_<chain-id>` | Optional per-chain inclusive end block, useful for diagnosis without changing other chains. |
| `MAX_WORKERS` | Historical multicall worker count. Default: 8. |
| `ENZYME_CHECKPOINT_PATH` | Optional durable migration checkpoint. Move it only together with the associated database, parquet and reader-state files. |
| `VAULT_DB_PATH` / `UNCLEANED_PRICE_DATABASE` / `CLEANED_PRICE_DATABASE` / `READER_STATE_DATABASE` | Optional isolated pipeline state paths. |

### Enzyme export-vaults.py

`scripts/enzyme/export-vaults.py` prints the latest collected Enzyme rows as
a Markdown table. It is read-only and includes the chain, name, curated short
description, accounting unit, total value, share price, performance fee,
user-facing management fee, and the protocol-fee breakdown. It calculates share price
from the latest onchain `NAV` and `Shares` stored in the metadata database.
An Onyx value asset can be a named accounting unit instead of an ERC-20
stablecoin, so the reported total value must not be treated as USD TVL without
an independent conversion.

```shell
source .local-test.env && \
poetry run python scripts/enzyme/export-vaults.py
```

### Enzyme report-whitelist.py

`scripts/enzyme/report-whitelist.py` is a read-only audit of the current
deposit-permission enums persisted for Enzyme Blue and Onyx. It groups the
database by chain and architecture, and counts ``whitelisted``,
``permissionless`` and ``unknown`` separately. This is the quickest way to
check exactly what the website export will publish without starting a scan.

```shell
poetry run python scripts/enzyme/report-whitelist.py
```

Set `DETAILS=true` to list every vault. Blue can also be independently checked
against Enzyme's authenticated `GetVaultConfiguration` API; the comparison
uses only enabled account-admission policies and reports only mismatches or
failed requests. Onyx is not checked through this Blue API because its status
depends on the active modular deposit handlers.

```shell
CHECK_ENZYME_API=true \
ENZYME_API_TOKEN="$ENZYME_API_TOKEN" \
MAX_WORKERS=8 \
poetry run python scripts/enzyme/report-whitelist.py
```

### Enzyme migrate-current-metadata.py

`scripts/enzyme/migrate-current-metadata.py` is a legacy implementation for
current Enzyme catalogue repairs. Do not run its standalone commands for a
new repair; port the required operation into a numbered migration. It
uses the same one-scan-per-chain discovery and durable metadata batches as the
historical backfill, but forcibly disables raw-price scanning, cleaned-Parquet
replacement and unconditional metadata refreshes.

The migration applies the architecture-specific description policy, repairs
direct vault links locally, refreshes complete current adapter metadata for
affected rows, and resolves current deposit permission for Blue and Onyx. Blue uses the
reviewed release PolicyManager addresses and investor-whitelist identifiers
published by Enzyme, matching the policies used by the Enzyme website. Onyx
uses an event-reconstructed active handler set plus current-state Multicall:
an unrestricted standard deposit handler is permissionless, a built-in
allowlist/controller restriction or admin-only mint handler is whitelisted,
and an unreviewed hook or handler remains unknown. A vault with no active
deposit handler is permissionless for identity policy, while no handler can
currently accept a deposit.
Name, symbol and denomination are mandatory. Blue descriptions are optional
official API fields; Onyx has no short description and uses the explicit
``Description is not publicly available`` long-description marker. Current NAV
and fees can be blank for deprecated vaults whose old valuation or extension
calls no longer execute. A completed row is skipped after an interruption, and
a successful metadata-only run marks
its separate metadata checkpoint complete. The script holds the shared scanner
writer lock for the complete database read/write lifetime so a concurrent
process cannot replace its metadata updates.

For local development, review the factory coverage without writing:

```shell
source .local-test.env && \
DRY_RUN=true \
poetry run python scripts/enzyme/migrate-current-metadata.py
```

Apply the migration locally:

```shell
source .local-test.env && \
MAX_WORKERS=8 \
poetry run python scripts/enzyme/migrate-current-metadata.py
```

In production, inspect `docker-compose.yml`, load the production environment,
and stop the looped scanner before starting the long-running maintenance
container:

```shell
source ~/vault-scanner/vault-rpc.env
cd ~/vault-scanner/web3-ethereum-defi
docker compose ps vault-scanner-looped
docker compose stop vault-scanner-looped

docker compose run --rm \
  --entrypoint /bin/bash \
  -e MAX_WORKERS=8 \
  vault-scanner-oneshot \
  -lc 'poetry run python scripts/enzyme/migrate-current-metadata.py'

docker compose start vault-scanner-looped
```

Stopping the looped service avoids holding it idle behind the migration lock.
If another writer still owns the lock, the migration exits without touching
the pickle; rerun it after that writer finishes.

Then audit the persisted Blue/Onyx permission distribution:

```shell
poetry run python scripts/enzyme/report-whitelist.py
```

The command requires all four Enzyme chain RPC variables and
`HYPERSYNC_API_KEY`. Preserve the production `~/.tradingstrategy` mount and
rerun the same command after an interruption; never delete its metadata-only
checkpoint or metadata database. This checkpoint is intentionally separate
from `enzyme-backfill-history-state.json`, so a metadata repair cannot discard
an unfinished historical-price backfill.

### Enzyme migrate-enzyme-fees.py

`scripts/enzyme/migrate-enzyme-fees.py` refreshes the complete current
investor-facing fee schedule for every factory-confirmed Enzyme Blue and Onyx
vault. It writes management, performance, deposit and withdrawal fee fields;
Blue retains its reference protocol-fee breakdown. An authoritative fee
component enumeration that proves a class disabled is exported as ``0.0``.
An RPC, contract or unsupported-reader failure remains unknown and prevents a
net return from being published rather than being silently represented as zero.
Failed fee reads are deliberately not marked complete, so rerunning the
migration retries only those rows while completed batches remain resumable.
The migration never changes historical fee data, price Parquet files or reader
state.

```shell
source .local-test.env && \
DRY_RUN=true \
poetry run python scripts/enzyme/migrate-enzyme-fees.py

source .local-test.env && \
MAX_WORKERS=8 \
poetry run python scripts/enzyme/migrate-enzyme-fees.py
```

The script needs the four Enzyme RPC configurations and `HYPERSYNC_API_KEY`.
It uses `enzyme-fees-state.json` beside the vault database by default and
forces historical-price work off.

### Enzyme migrate-blue-fees.py

`scripts/enzyme/migrate-blue-fees.py` refreshes only current Enzyme Blue fee
metadata. It re-enumerates each Blue vault's configured FeeManager contracts
and ProtocolFeeTracker, and writes management, performance, deposit,
withdrawal and reference protocol-fee fields to the metadata database. Protocol
access is included in management, and ``Protocol fee`` allows the manager-only
rate to be calculated by subtraction. It never changes historical fee data,
price Parquet files or reader state.

The reader exports a zero when the authoritative FeeManager enumeration proves
that a standard fee plugin is absent. The reader covers Enzyme Blue's complete
canonical plugin set. Use this targeted command only when Onyx fees do not
need refreshing; use `migrate-enzyme-fees.py` after a change shared by both
architectures. The ordinary all-chain scanner refreshes the same current
metadata on its next lead-discovery cache expiry (seven days by default), so
later configuration changes reach the vault JSON export without rerunning this
migration.

```shell
source .local-test.env && \
DRY_RUN=true \
poetry run python scripts/enzyme/migrate-blue-fees.py

source .local-test.env && \
MAX_WORKERS=8 \
poetry run python scripts/enzyme/migrate-blue-fees.py
```

The script needs the four Enzyme RPC configurations and `HYPERSYNC_API_KEY`.
It uses `enzyme-blue-fees-state.json` beside the vault database by default and
forces historical-price work off.

| Variable | Description |
|----------|-------------|
| `VAULT_DB_PATH` | Optional metadata database path. Default: production path. |
| `ENZYME_CHECKPOINT_PATH` | Optional Blue-fee checkpoint path. Default: `enzyme-blue-fees-state.json` beside the vault database. |
| `PIPELINE_LOCK_TIMEOUT` | Seconds to wait for the shared scanner writer lock. Default: `60`. |

### fix-t3tris-vaults.py

Targeted repair script for all supported EVM T3tris vaults returned by the
official T3tris API. The script has a baked API snapshot as a fallback, so
operators can review the current vault address list in the script even if the
API is temporarily unavailable. It also always retains the reviewed migration
registry, including Strada Yield, because these vaults can be absent from the
frontend API and do not have vault-local flow events for discovery.

This follows the [required protocol-specific lead migrations](#required-protocol-specific-lead-migrations)
for adding T3tris vaults to an existing production database after protocol
support has been merged. It does not wipe whole-chain discovery or price data.
It upserts lead rows for the selected
T3tris API vaults, repairs missing or broken metadata rows for those same vaults,
and scans historical prices only for those listed vault addresses. Historical
prices are scanned at most once per supported chain per run. Caught-up vaults
are skipped. For the remaining selected vaults on the chain, the scan starts
from the earliest missing block any of those vaults needs, and parquet deletion
remains scoped to those listed T3tris vault addresses.

```shell
source .local-test.env && poetry run python scripts/erc-4626/fix-t3tris-vaults.py
```

| Variable | Description |
|----------|-------------|
| `DRY_RUN` | Optional. Show planned work without writing metadata or prices. Default: false. |
| `T3TRIS_FETCH_API` | Optional. Fetch the live T3tris API and prefer it over the baked snapshot. Default: true. |
| `T3TRIS_VERIFIED_ONLY` | Optional. Process only API-verified vaults, while retaining reviewed migration vaults. Default: false. |
| `T3TRIS_CHAIN_IDS` | Optional. Comma-separated chain IDs that restrict the repair scope. |
| `T3TRIS_VAULT_ADDRESSES` | Optional. Comma-separated vault addresses that restrict the repair scope. |
| `T3TRIS_SCAN_PRICES` | Optional. Set to `false` to update only leads and metadata. Default: true. |
| `T3TRIS_REWRITE_TARGETED` | Optional. Rescan every selected T3tris vault from its first known API block and rewrite only that vault's rows. Default: false. |
| `T3TRIS_REFRESH_EXISTING_METADATA` | Optional. Refresh existing good metadata rows as well as missing or broken rows. Default: false. |
| `MAX_WORKERS` | Optional. Historical multicall worker count. Default: 8. |
| `FREQUENCY` | Optional. Historical price frequency, `1h` or `1d`. Default: `1h`. |
| `START_BLOCK` | Optional. Global start block override. Use only for a carefully scoped targeted backfill. |
| `END_BLOCK` | Optional. Global end block override. |
| `VAULT_DB_PATH` | Optional. Metadata DB path. Default: production vault metadata DB. |
| `UNCLEANED_PRICE_DATABASE` | Optional. Raw price parquet path. Default: production uncleaned price DB. |
| `READER_STATE_DATABASE` | Optional. Reader-state pickle path. Default: production reader state DB. |

The script reads RPC URLs using normal `JSON_RPC_<CHAIN_NAME>` variables where
the chain is known by `eth_defi.chain`. T3tris currently has Arbitrum and
Robinhood deployments, so configure `JSON_RPC_ARBITRUM` and/or
`JSON_RPC_ROBINHOOD` as needed.

#### Robinhood migration

Use the same targeted migration script for the reviewed Morini and Kingfisher
vaults on Robinhood. The chain and address filters ensure that it refreshes
Kingfisher's old generic ERC-4626 row and adds Morini without resetting the
global discovery cursor or changing unrelated vaults. Run this metadata-only
repair inside the production one-shot container. This preserves the mounted
metadata database and reader state; enable price history only after inspecting
the result.

```shell
source ~/vault-scanner/vault-rpc.env && \
(cd ~/vault-scanner/web3-ethereum-defi && \
  docker compose run --rm \
  -e T3TRIS_CHAIN_IDS=4663 \
  -e T3TRIS_VAULT_ADDRESSES="0x5b93dd3eb7fd224565498045f5e1a2ebda49e672,0xd4d607239dcbdb5cc3a301266433810bb63c63bf" \
  -e T3TRIS_FETCH_API=false \
  -e T3TRIS_REFRESH_EXISTING_METADATA=true \
  -e T3TRIS_SCAN_PRICES=false \
  --entrypoint /bin/bash vault-scanner-oneshot \
  -lc "python scripts/erc-4626/fix-t3tris-vaults.py")
```

### migrate-t3tris-robinhood-vaults.py

One-use production migration for the audited Robinhood T3tris vaults Morini
and Kingfisher. Its chain, vault addresses, metadata refresh, baked snapshot
and metadata-only mode are hardcoded; it cannot widen the repair scope or
rewrite price data. Set DRY_RUN=true for a no-write inspection.

```shell
source ~/vault-scanner/vault-rpc.env && \\
(cd ~/vault-scanner/web3-ethereum-defi && \\
  docker compose run --rm \\
  -e DRY_RUN=true \\
  --entrypoint /bin/bash vault-scanner-oneshot \\
  -lc "python scripts/erc-4626/migrate-t3tris-robinhood-vaults.py")
```

After inspecting the dry-run output, omit -e DRY_RUN=true to apply it.

### backfill-frankencoin-shares.py

Legacy one-off metadata reclassification and price backfill of Ethereum
Frankencoin Shares (FCS) at `0xdb861830d9ae2d1fcf99fa0cfd3973de382b0b5b`. Port
a new FCS repair into a numbered migration; see the
[historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills) section of the migration guide.

### fix-frankencoin-tvl.py

Manual repair script for Frankencoin savings vault TVL in the uncleaned price
parquet. Before the Frankencoin-specific historical reader was added, generic
ERC-4626 reads wrote only `svZCHF.totalAssets()` to `total_assets`. This
underreported Frankencoin product TVL because most ZCHF is held directly by the
underlying savings module.

The script updates only hardcoded Frankencoin savings vault rows and preserves
all other vault rows and columns. It keeps the existing share-price samples and
replaces `total_assets` with:

```text
ZCHF.balanceOf(savings_module) + ZCHF.balanceOf(svZCHF_wrapper)
```

```shell
source .local-test.env && poetry run python scripts/erc-4626/fix-frankencoin-tvl.py
```

| Variable | Description |
|----------|-------------|
| `DRY_RUN` | Optional. Show selected rows without writing. Default: false. |
| `UNCLEANED_PRICE_DATABASE` | Optional. Path to the uncleaned price parquet. Default: production uncleaned price DB. |
| `START_BLOCK` | Optional. Inclusive lower block bound for a scoped repair. |
| `END_BLOCK` | Optional. Inclusive upper block bound for a scoped repair. |
| `MAX_WORKERS` | Optional. Per-chain parallel RPC workers. Default: 8. |
| `JSON_RPC_ETHEREUM` | Required if Ethereum Frankencoin rows are present. |
| `JSON_RPC_BASE` | Required if Base Frankencoin rows are present. |
| `JSON_RPC_GNOSIS` | Required if Gnosis Frankencoin rows are present. |

After repair, rerun post-processing and data export so cleaned parquet and JSON
outputs pick up the corrected TVL:

```shell
poetry run python scripts/erc-4626/post-process-prices.py
poetry run python scripts/erc-4626/export-data-files.py
```

### fix-upshift-vaults.py

Targeted repair script for all EVM Upshift vaults returned by the official
Upshift API. The script has a baked API snapshot as a fallback, so operators can
review the full vault address list in the script even if the API is temporarily
unavailable.

This follows the [required protocol-specific lead migrations](#required-protocol-specific-lead-migrations).
It does not wipe whole-chain discovery or price data. It upserts lead rows for
the selected Upshift API vaults, repairs
missing or broken metadata rows for those same vaults, and scans historical
prices only for those listed vault addresses. Historical prices are scanned at
most once per supported chain per run. Caught-up vaults are skipped. For the
remaining selected vaults on the chain, the scan starts from the earliest
missing block any of those vaults needs, and parquet deletion remains scoped to
those listed Upshift vault addresses.

```shell
source .local-test.env && poetry run python scripts/erc-4626/fix-upshift-vaults.py
```

| Variable | Description |
|----------|-------------|
| `DRY_RUN` | Optional. Show planned work without writing metadata or prices. Default: false. |
| `UPSHIFT_FETCH_API` | Optional. Fetch the live Upshift API and prefer it over the baked snapshot. Default: true. |
| `UPSHIFT_STATUS` | Optional. Comma-separated statuses to include, or `all`. Default: `all`. |
| `UPSHIFT_VISIBLE_ONLY` | Optional. Process only API-visible vaults. Default: false. |
| `UPSHIFT_SCAN_PRICES` | Optional. Set to `false` to update only leads and metadata. Default: true. |
| `UPSHIFT_REWRITE_TARGETED` | Optional. Rescan every selected Upshift vault from its first known API block and rewrite only that vault's rows. Default: false. |
| `UPSHIFT_REFRESH_EXISTING_METADATA` | Optional. Refresh existing good metadata rows as well as missing or broken rows. Default: false. |
| `MAX_WORKERS` | Optional. Historical multicall worker count. Default: 8. |
| `FREQUENCY` | Optional. Historical price frequency, `1h` or `1d`. Default: `1h`. |
| `START_BLOCK` | Optional. Global start block override. Use only for a carefully scoped targeted backfill. |
| `END_BLOCK` | Optional. Global end block override. |
| `VAULT_DB_PATH` | Optional. Metadata DB path. Default: production vault metadata DB. |
| `UNCLEANED_PRICE_DATABASE` | Optional. Raw price parquet path. Default: production uncleaned price DB. |
| `READER_STATE_DATABASE` | Optional. Reader-state pickle path. Default: production reader state DB. |

The script reads RPC URLs using normal `JSON_RPC_<CHAIN_NAME>` variables where
the chain is known by `eth_defi.chain`. Upshift API chains not yet present in
the global chain metadata are skipped. For supported chains, lead rows are still
upserted if an RPC URL is missing; only metadata repair and historical price
scanning for that chain are skipped.

### post-process-prices.py

Standalone post-processing pipeline: merges native protocol data, cleans prices,
and uploads to R2. Each step reports success/failure and exits with code 1 if any step fails.
Use to debug post-processing independently of the full chain scan.

```shell
# Full pipeline (merge + clean + export to R2)
source .local-test.env && poetry run python scripts/erc-4626/post-process-prices.py

# Skip main data-file upload and its readiness manifest (other exports still run)
SKIP_DATA=true poetry run python scripts/erc-4626/post-process-prices.py

# Include native protocol merges
source .local-test.env && \
  MERGE_HYPERCORE=true MERGE_GRVT=true MERGE_LIGHTER=true \
  poetry run python scripts/erc-4626/post-process-prices.py
```

| Variable | Description |
|----------|-------------|
| `MERGE_HYPERCORE` | Optional. Merge Hyperliquid native vault data. Default: false. |
| `MERGE_GRVT` | Optional. Merge GRVT native vault data. Default: false. |
| `MERGE_LIGHTER` | Optional. Merge Lighter native pool data. Default: false. |
| `SKIP_DATA` | Optional. Skip main data-file export and readiness manifest publication. Other exports, including the private crypto bundle, still run. Default: false. |
| `SKIP_SPARKLINES` / `SKIP_METADATA` / `SKIP_TOP_VAULTS` | Optional. Independently skip the corresponding export. These do not disable main data-file or manifest publication. Default: false. |
| `FORCE_SPARKLINE_EXPORT` | Optional. Force sparkline rendering/publication despite the low-TVL cadence, retry backoff or local input-digest match. Default: false. |
| `PIPELINE_DATA_DIR` | Optional. Pipeline files and price-scan provenance directory. Default: `~/.tradingstrategy/vaults`. |
| `SKIP_SAMPLES` | Optional. Skip Ethereum-only sample file export. Default: false. |
| `LOG_LEVEL` | Optional. Default: info. |

This wrapper also publishes the readiness manifest after successful main data
export. It reads existing price-scan provenance; rerunning post-processing does
not invent a new scan completion time. Missing provenance is published as
`null`. `SKIP_EXPORT` is not a supported switch, and `SKIP_DATA` is not a
general offline mode: the separate crypto bundle still requires private R2
configuration. Use `clean-prices.py` for the standalone cleaner rather than
assuming the full post-processing pipeline is non-mutating.

### repair-vault-features.py

Repair stale top-level feature fields in `vault-metadata-db.pickle`.

Use this after classifier or scan-record changes when `_detection_data.features`
contains protocol flags but the top-level `features` field is missing or empty.
The detection features are authoritative: the script copies them to the
top-level `features` field and does not mutate `_detection_data.features`.
This repairs metadata only: it does not touch `vault-prices-1h.parquet`,
`cleaned-vault-prices-1h.parquet`, reader state, or any vault history rows.

Run a dry run first:

```shell
source .local-test.env && \
DRY_RUN=true \
poetry run python scripts/erc-4626/repair-vault-features.py
```

Then repair the local production pickle:

```shell
source .local-test.env && poetry run python scripts/erc-4626/repair-vault-features.py
```

The script creates a `*.bak-feature-repair` backup next to the pickle before
writing. If that backup already exists, it appends a numeric suffix instead of
overwriting it. After repairing production data, upload the fixed pickle with
`export-data-files.py`.

Run this script from a checkout that can unpickle the current production
metadata schema. If the production pickle contains newer enum members or
dataclass fields than the local checkout, update the checkout first.

Use `purge-royco-tranche-data.py` instead when stale feature flags also caused
bad historical price rows or reader-state progress and affected vaults need to
be purged and rescanned.

| Variable | Description |
|----------|-------------|
| `VAULT_DB` | Optional. Path to the vault metadata pickle. Default: `~/.tradingstrategy/vaults/vault-metadata-db.pickle`. |
| `DRY_RUN` | Optional. Set to `true` to report without modifying the pickle. |
| `LOG_LEVEL` | Optional. Default: info. |

### migrate-lagoon-fee-mode.py

Historical repair for the Lagoon scanner protocol name change. It wrote the
former `externalised` classification. Numbered migration
[`107-vault-high-water-marks.py`](../../migration/scripts/107-vault-high-water-marks.py)
updates saved Lagoon vaults to `internalised_minting`. Follow the
[production migration runbook](../../.claude/docs/migration-scripts.md#production-runbook)
for the metadata refresh and subsequent export.

### rescan-lagoon-vaults.py

[`scripts/lagoon/rescan-lagoon-vaults.py`](../lagoon/rescan-lagoon-vaults.py)
asks [Lagoon](https://app.lagoon.finance/) about every stored vault again and
runs the normal metadata scan on it. It prints each vault's listing, status,
blacklist, warnings and descriptions before and after, and lists the ones that
fail a check. Run it after a Lagoon migration, or when a vault page looks wrong.

It is not a repair script. If a migration missed or broke a row, add a corrected
[numbered migration](../../.claude/docs/migration-scripts.md).

A preview saves only its report, so it can run while the scanner does. All
714 vaults take about five minutes:

```shell
source .local-test.env && poetry run python scripts/lagoon/rescan-lagoon-vaults.py
```

After an export, also check what the website receives:

```shell
source .local-test.env && \
TOP_VAULTS_JSON=~/.tradingstrategy/top_vaults_by_chain.json \
poetry run python scripts/lagoon/rescan-lagoon-vaults.py
```

To save in production, stop the looped scanner and use its image, mounts and
`HOME`:

```shell
source ../vault-rpc.env && docker compose run --rm --no-deps -e DRY_RUN=false --entrypoint python vault-scanner-oneshot scripts/lagoon/rescan-lagoon-vaults.py
```

Saving takes the scanner guard and the writer lock, backs up the database as
`vault-metadata-db.pickle.bak-lagoon-rescan-<time>` and writes it once. Vaults
that could not be checked keep their stored row. Prices, reader state,
timestamps and scanner queues are not touched.

The script exits with status 1 if a vault could not be checked or a check failed.
Missing descriptions are reported but are not failures.

| Variable | Description |
|----------|-------------|
| `DRY_RUN` | Optional. Report without saving. Default: true. |
| `CHAIN_ID` | Optional. Limit to one chain. |
| `VAULT_IDS` | Optional. Comma-separated `chain-address` IDs. |
| `VAULT_DB_PATH` | Optional. A copy of the database in its own directory. Default: the production database, which follows `PIPELINE_DATA_DIR`. |
| `TOP_VAULTS_JSON` | Optional. Published file to check as well. |
| `OUTPUT_DIR` | Optional. Directory for the CSV and Markdown reports. Default: a temporary directory. |
| `MAX_WORKERS` | Optional. Parallel reads. Default: 4. |
| `JSON_RPC_<CHAIN>` | Required for every scanned chain. |

### migrate-lagoon-private-vaults.py

Superseded by [migration 160](../../migration/scripts/160-lagoon-listing-status.py),
which covers every Lagoon vault. Kept for reference.

Repair the exact eight reviewed private Lagoon rows after their public-listing
allowlist and corrected onchain deposit-policy reads are deployed. The script
removes only the obsolete ``unofficial`` flag, replaces only the stale
missing-frontend note, and refreshes ``_deposit_permission`` through the live
Lagoon adapter. Its reviewed scope is fixed to six Ethereum and two Arbitrum
addresses. It does not discover vaults or touch price Parquet files, reader
state, lead state, timestamp caches, or historical observations.

Inspect the live plan first:

```shell
source .local-test.env && \
DRY_RUN=true \
poetry run python scripts/erc-4626/migrate-lagoon-private-vaults.py
```

Expected against the pre-migration production pickle: eight updated rows;
TowerBridge, Der base USDC, Der USDC, Muchacho USDC and Odyssey Stablecoins
Discretionary become ``whitelisted``; UEB3, Angmar Capital and Dynamic Alpha
Fundamental 2X become ``permissionless``. No files change in dry-run mode.

After deployment, stop the looped scanner and apply the metadata-only repair in
the production one-shot container so the host ``~/.tradingstrategy`` mount is
preserved:

```shell
source ~/vault-scanner/vault-rpc.env && \
(cd ~/vault-scanner/web3-ethereum-defi && \
  docker compose stop vault-scanner-looped)

source ~/vault-scanner/vault-rpc.env && \
(cd ~/vault-scanner/web3-ethereum-defi && \
  docker compose run --rm --entrypoint /bin/bash \
    -e DRY_RUN=false \
    vault-scanner-oneshot \
    -lc 'python scripts/erc-4626/migrate-lagoon-private-vaults.py')

source ~/vault-scanner/vault-rpc.env && \
(cd ~/vault-scanner/web3-ethereum-defi && docker compose start vault-scanner-looped)
```

Persistent mode takes the shared ``scan-pipeline`` writer lock, creates a
non-overwriting ``*.bak-lagoon-private-vaults`` sibling backup, and atomically
replaces only ``vault-metadata-db.pickle``. Validate by rerunning with
``DRY_RUN=true`` and requiring zero updates, then run the ordinary data export
to publish the corrected metadata.

| Variable | Description |
|----------|-------------|
| ``DRY_RUN`` | Optional. Report without writing. Defaults to ``true``. |
| ``VAULT_DB_PATH`` | Optional metadata-pickle path. Defaults to the pipeline data directory. |
| ``JSON_RPC_ETHEREUM`` | Required current-state Ethereum RPC URL or fallback list. |
| ``JSON_RPC_ARBITRUM`` | Required current-state Arbitrum RPC URL or fallback list. |
| ``PIPELINE_LOCK_TIMEOUT`` | Optional writer-lock timeout in seconds. Defaults to 60. |
| ``LOG_LEVEL`` | Optional console log level. Defaults to ``info``. |

### backfill-kamui-vault-prices.py

Legacy one-off backfill of three Ethereum Kamui Lagoon vaults. Its approach
is now the shared numbered-migration helper; see the
[historical price backfills](../../.claude/docs/migration-scripts.md#historical-price-backfills) section of the migration guide.

### migrate-arcus-vault-metadata.py

Reclassify the two reviewed Arcus BTC and HOOD pTokens on Robinhood Chain after
the Arcus detector was added to an already-progressed incremental scanner. The
script rebuilds only their metadata rows, retaining the discovery event counts
and first-seen blocks that already exist in the metadata database. It does not
modify reader-state or raw/cleaned price parquet files.

Inspect the proposed changes first:

```shell
source .local-test.env && \
DRY_RUN=true \
poetry run python scripts/erc-4626/migrate-arcus-vault-metadata.py
```

Then write the metadata repair and regenerate a local vault JSON for review:

```shell
source .local-test.env && \
DRY_RUN=false \
poetry run python scripts/erc-4626/migrate-arcus-vault-metadata.py

OUTPUT_JSON=/tmp/top-vaults-by-chain.json \
VAULT_EXPORT_STATE_PATH=/tmp/vault-export-state.json \
poetry run python scripts/erc-4626/vault-analysis-json.py
```

`JSON_RPC_ROBINHOOD` is required to confirm that both pTokens still classify as
Arcus. Set `VAULT_DB_PATH` to operate on a downloaded or test metadata pickle.
The script defaults to dry-run mode and writes a non-overwriting
`*.bak-arcus-metadata` backup before it changes the metadata database. The
production scanner's normal post-processing cycle uploads the regenerated JSON.

### clean-prices.py

Clean raw scanned vault data. Reads `vault-prices-1h.parquet` and generates `cleaned-vault-prices-1h.parquet`.

```shell
poetry run python scripts/erc-4626/clean-prices.py
```

| Variable | Description |
|----------|-------------|
| `VAULT_ID` | Optional. Debug a single vault only. |

### export-sparklines.py

The looped and one-shot scanners publish eligible vault share-price
sparklines to Cloudflare R2 during post-processing. If the previous
deployment started a background publisher, run
`docker compose stop sparkline-worker` from that deployment's checkout
before switching to the new Compose configuration.
The exporter reuses existing publication state. The change requires no data
migration.

Run the standalone exporter after generating the daily crypto price file
`crypto-vaults/crypto-cleaned-vault-prices-1d.parquet`. Use
`post-process-prices.py` to clean and validate the current scan before
publication. Run manual exports between scanner cycles so they can acquire
the shared pipeline lock.

A vault is eligible when its denomination is a supported stablecoin, ETH or
BTC family and it has two valid share-price observations at distinct timestamps,
including on its first trading day. Low-TVL vaults (below 5,000 stablecoin units, 2.5 ETH or 0.1
BTC) are successfully published at most once every 72 hours; high-TVL vaults
are considered on every invocation. The persistent
`sparkline-export-state.json` file records cadence, input hashes, bounded
failure backoff, renderer version, confirmed image digests and the non-secret
R2 destination identity. Existing state gains the optional image digests as
vaults publish successfully, so the change needs no migration.
The BTC boundary is the explicit 0.1 BTC native-unit policy; its USD-equivalent
conversion is only a fixed consistency check, not a live valuation. Set
`FORCE_SPARKLINE_EXPORT=true` to repair state or remote object drift.

Every published chart has a 90-day horizontal axis ending on the vault's own
latest observation timestamp. A vault with less than 90 days of history is drawn on the
right, while the period before its first observation stays blank. An inactive
vault whose latest observation is older than the dataset-wide latest timestamp
is still rendered from its own history. The exporter publishes one 100 × 25
SVG, one legacy 300 × 300 PNG and one native 300 × 75 table PNG for each vault.
Pillow draws the square chart at twice its output resolution and downsamples
with a box filter before [fpng](https://github.com/dofuuz/py-fpng-nb) encodes
the PNG. Previously published charts adopt these settings on their next render.
The existing `sparkline-90d-{vault_id}.svg` and `.png` object names remain;
the new `sparkline-table-90d-{vault_id}.png` rasterises the canonical SVG with
uniform 3× scaling, including its 3 px stroke, for 72 × 18 blog/email cells.
All three assets are required before completion state advances. A missing
variant or partial upload fails that vault and retains its previous completion
until a complete retry succeeds.
All assets are gzip-compressed. During normal exports, matching chart input
digests for the current renderer and destination skip rendering and R2
requests. A matching source fingerprint also skips chart preparation.
When a rendered image differs from its last confirmed digest for the same
object and destination, the exporter sends it straight to R2. The remote
check still verifies matching and unknown digests, and runs during forced
exports and retries. The export summary reports total time and upload wall
time, including the wait for the last request in each batch.

```shell
poetry run python scripts/erc-4626/export-sparklines.py
```

| Variable | Description |
|----------|-------------|
| `R2_SPARKLINE_BUCKET_NAME` | Required. Destination R2 bucket name. |
| `R2_SPARKLINE_ENDPOINT_URL` | Required. R2 S3-compatible endpoint URL. |
| `R2_SPARKLINE_ACCESS_KEY_ID` | Required. R2 access key ID. |
| `R2_SPARKLINE_SECRET_ACCESS_KEY` | Required. R2 secret access key. |
| `SPARKLINE_RENDER_WORKERS` | Optional. Number of sparkline preparation and rendering workers. Default: 6 processes; set `SPARKLINE_RENDER_BACKEND=threads` to use threads. |
| `SPARKLINE_UPLOAD_WORKERS` | Optional. Number of concurrent R2 upload threads. Default: 16. |
| `SPARKLINE_RENDER_BACKEND` | Optional. `processes` or `threads`. Default: `processes`. |
| `SPARKLINE_MAX_WORKERS` | Deprecated. Fallback for upload threads only; it does not increase the default process count. |
| `SPARKLINE_BATCH_SIZE` | Optional. Vaults retained in one render/upload batch. Default: 100. |
| `FORCE_SPARKLINE_EXPORT` | Optional. Bypass cadence, retry backoff and local unchanged-input skips. Default: false. |

For a production-shaped no-upload benchmark, run
`poetry run python scripts/erc-4626/benchmark-sparklines.py`. It selects the
first 100 eligible IDs in stable order, prepares them in the parent for an
isolated render comparison, measures three runs after a warm-up, and reports
render/compression timings, image hashes and sampled process-tree RSS. It never
creates an R2 client. Set
`SPARKLINE_BENCHMARK_SAMPLE_SIZE=all` to benchmark every eligible vault.
`SPARKLINE_BENCHMARK_REPEATS` and `SPARKLINE_BATCH_SIZE` control repetitions
and batch size. Set `SPARKLINE_BENCHMARK_FULL_EXPORT=true` to run one forced
full coordinator benchmark, including worker-side preparation and cadence
checks, with uploads disabled and state written only to a temporary directory.
Compare `SPARKLINE_RENDER_BACKEND=threads` with
`processes` at render worker counts 4, 6 and 8; keep input files and worker
IDs the same for each comparison.

The exporter now sends each vault's price rows to a render worker for history
preparation, TVL classification, cadence and digest checks, and image rendering.
The parent retains publication state and uploads finished images using threads.
It groups source rows once into contiguous vault slices and saves state after
each batch. Earlier process-only rendering gave little full-run benefit because
preparation and eligibility checks remained in the parent.
The completion log's `insufficient_history` count now reports supported vaults
without two valid observations at distinct timestamps; they are not counted as eligible.

On the same 15,340-vault input, forced full exports without uploads measured:

| Implementation | Workers | Time | Peak sampled process-tree RSS |
|---|---:|---:|---:|
| Previous, threaded rendering | 8 | 81.47 s | 3.73 GiB |
| Previous, process rendering only | 8 | 79.21 s | 5.17 GiB |
| Current, worker-side preparation and rendering | 6 processes | 37.02 s | 4.63 GiB |
| Current, worker-side preparation and rendering | 8 processes | 33.23 s | 5.10 GiB |

Six render processes are the default: about 55% less no-upload time than the
previous threaded run while staying below the 5 GiB process-tree RSS target.
Eight processes saved another 3.8 seconds but exceeded that target. These
full-run timings are individual local measurements, not a prediction of live
R2 upload throughput. Summed process-tree RSS counts shared pages more than
once; it is useful for comparing settings, not an exact physical-memory cost.
A 100-vault isolated sample took 0.690 seconds with one thread and 0.175
seconds with eight, so rendering already benefited from threads; the larger
gain comes from moving the surrounding per-vault work to child processes.
The RSS numbers are for the standalone sparkline export, not the complete
scanner; monitor the scanner container after deployment because Joblib may
retain idle worker processes between exports.

### export-protocol-metadata.py

Export vault protocol metadata and logos to Cloudflare R2.

```shell
poetry run python scripts/erc-4626/export-protocol-metadata.py
```

| Variable | Description |
|----------|-------------|
| `R2_VAULT_METADATA_BUCKET_NAME` | Required. R2 bucket name. |
| `R2_VAULT_METADATA_ACCESS_KEY_ID` | Required. R2 access key. |
| `R2_VAULT_METADATA_SECRET_ACCESS_KEY` | Required. R2 secret key. |
| `R2_VAULT_METADATA_ENDPOINT_URL` | Required. R2 endpoint URL. |
| `R2_VAULT_METADATA_PUBLIC_URL` | Required. R2 public URL. |
| `R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME` | Optional. Mirrors protocol metadata into the alternative bucket. |
| `MAX_WORKERS` | Optional. Default: 20. |

### export-data-files.py

Export production data files to Cloudflare R2: raw and cleaned price Parquet,
vault metadata pickle, reader state pickle, sticky vault export state JSON
files, Core3 risk intelligence DuckDB, and exchange-rate DuckDB.

```shell
source .local-test.env && poetry run python scripts/erc-4626/export-data-files.py
```

Files are uploaded only to `R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME`. Daily
`daily/YYYY-MM-DD/...` backup copies are created in that private bucket. Missing
files, including the Core3 and exchange-rate DuckDB files, are logged and skipped.
Existing `vault-export-state.json` is included
so sticky qualification history is backed up with the rest of the production data set.
This exporter does not remove any historic objects from other buckets; remove
legacy public Pro artefacts separately through a controlled R2 operation.
The exchange-rate DuckDB path uses the same `CURRENCY_API_DB_PATH` /
`CURRENCY_API_DATABASE_PATH` configuration as the scheduled currency-rate scanner;
without an override it is read from `$PIPELINE_DATA_DIR/exchange-rates.duckdb`.
Run this after metadata-only repairs such as `repair-vault-features.py` so the
fixed `vault-metadata-db.pickle` is published.

Running `export-data-files.py` directly does **not** publish a new scan
manifest. The post-processing wrapper owns that step after export succeeds.
Replacing the price object directly can leave the previous receipt's ETag
unmatched; readiness consumers must wait for a matching publication, not use
the old receipt with the new bytes. The scan receipt is separate from the
crypto-vaults bundle's own manifest.

| Variable | Description |
|----------|-------------|
| `R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME` | Required. Private R2 bucket for data files. |
| `R2_DATA_ACCESS_KEY_ID` | R2 access key (falls back to `R2_VAULT_METADATA_ACCESS_KEY_ID`). |
| `R2_DATA_SECRET_ACCESS_KEY` | R2 secret (falls back to `R2_VAULT_METADATA_SECRET_ACCESS_KEY`). |
| `R2_DATA_ENDPOINT_URL` | R2 endpoint (falls back to `R2_VAULT_METADATA_ENDPOINT_URL`). |
| `R2_DAILY_BACKUP` | Optional. Set to `false` to disable daily backup copies. Default: true. |
| `CORE3_DATABASE_PATH` | Optional. Core3 DuckDB path. Default: `~/.tradingstrategy/vaults/core3/core3.duckdb`. |
| `CURRENCY_API_DB_PATH` / `CURRENCY_API_DATABASE_PATH` | Optional. Exchange-rate DuckDB bundle path. Default: `$PIPELINE_DATA_DIR/exchange-rates.duckdb`. |
| `UPLOAD_PREFIX` | Optional. Prefix for S3 keys. |

### export-sample-files.py

Export Ethereum-only sample versions of cleaned vault data files to Cloudflare R2.
Generates `vault-historical.sample.parquet` and `vault-metadata.sample.json`
filtered to Ethereum mainnet (chain_id=1) only, for free download.

Sample files are uploaded to the primary (public) R2 bucket only, not the alternative bucket.

```shell
source .local-test.env && poetry run python scripts/erc-4626/export-sample-files.py
```

| Variable | Description |
|----------|-------------|
| `R2_DATA_BUCKET_NAME` | R2 bucket for data files (falls back to `R2_VAULT_METADATA_BUCKET_NAME`). |
| `R2_DATA_ACCESS_KEY_ID` | R2 access key (falls back to `R2_VAULT_METADATA_ACCESS_KEY_ID`). |
| `R2_DATA_SECRET_ACCESS_KEY` | R2 secret (falls back to `R2_VAULT_METADATA_SECRET_ACCESS_KEY`). |
| `R2_DATA_ENDPOINT_URL` | R2 endpoint (falls back to `R2_VAULT_METADATA_ENDPOINT_URL`). |
| `R2_DATA_PUBLIC_URL` | Public base URL (falls back to `R2_VAULT_METADATA_PUBLIC_URL`). |
| `UPLOAD_PREFIX` | Optional. Prefix for S3 keys. |

Public download URLs:
- `https://vault-protocol-metadata.tradingstrategy.ai/vault-historical.sample.parquet`
- `https://vault-protocol-metadata.tradingstrategy.ai/vault-metadata.sample.json`

### scan-vault-posts.py

Collect tracked RSS, Twitter/X, and LinkedIn posts into the vault post DuckDB.
Prints a summary table plus per-source loaded and failed dashboards.

The normal vault data export includes the feed database in private R2 backups,
with at most one backup attempt every 48 hours. The backup path uses
`FEED_DB_PATH`, then the collector's `DB_PATH`, then the default below. The
existing backup owner check refuses a snapshot while the collector holds the
database open; the collector closes it between collection cycles.

```shell
poetry run python scripts/erc-4626/scan-vault-posts.py
```

| Variable | Description |
|----------|-------------|
| `DB_PATH` | Optional. DuckDB output path. Default: `~/.tradingstrategy/vaults/vault-post-database.duckdb`. |
| `MAPPINGS_DIR` | Optional. Feeder YAML directory. Default: repo `eth_defi/data/feeds`. |
| `MAX_WORKERS` | Optional. Worker threads for concurrent feed collection. Default: 8. |
| `MAX_POSTS_PER_SOURCE` | Optional. Default: 20. |
| `REQUEST_TIMEOUT` | Optional. Default: 20. |
| `REQUEST_DELAY_SECONDS` | Optional. Default: 1. |
| `TWITTER_RSS_BASE_URLS` | Optional. Comma-separated list of Nitter or xcancel-style RSS bridge base URLs. No default is shipped. |
| `TWITTER_FEED_URL_TEMPLATES` | Optional. Comma-separated URL templates with `{handle}` for Twitter/X live feed bridges. |
| `LINKEDIN_FEED_URL_TEMPLATES` | Optional. Comma-separated URL templates with `{company_id}` for LinkedIn company live feed bridges. |
| `MAX_PROXY_ROTATIONS` | Optional. Default: 3. Maximum Webshare proxy rotations before direct fallback. |
| `WEBSHARE_API_KEY` | Optional. Enables Webshare proxy-backed feed requests when set. |
| `WEBSHARE_PROXY_MODE` | Optional. Webshare proxy mode if supported by the account. |
| `MAX_POST_AGE_DAYS` | Optional. Default: 365. |
| `LOG_LEVEL` | Optional. Default: warning. |

## Docker usage

### Run numbered database migrations

Follow the [production runbook](../../.claude/docs/migration-scripts.md#production-runbook) for image preparation, stopping writers, preview, apply and service restart. Both preview and apply require the looped scanner to be stopped.

### Scanner image and exports

Pro vault datasets—price Parquet, local metadata pickle, data DuckDB files,
export-state JSON and the crypto bundle—are uploaded only to their configured
private R2 bucket. The public top-vaults feed, protocol metadata, logos and
sparklines retain their established publication configuration. The Ethereum-only
sample files remain the free download artefacts.

The vault scanner is packaged as a Docker image via `Dockerfile.vault-scanner`.
The default entrypoint is `scan-vaults-all-chains.py`, which scans **all chains**.
Vault settlement scanning is enabled by default in both the one-shot and looped
Docker Compose services with `SCAN_VAULT_SETTLEMENTS=true`, so Lagoon and D2
settlement events are stored before price cleaning and `vault_settlement_at`
markers are merged into the cleaned price data before export.
The scanner runs settlements as part of each successful EVM chain cycle. For
each chain it queries all supported vault addresses as one batch, chunked by
block range for the JSON-RPC fallback, and then filters the returned logs back
to each vault's incremental block range. The loop uses the just-completed
chain scan's end block and cached vault metadata to select settlement ranges,
so it does not re-read the raw price parquet for each chain settlement pass.
Successful empty settlement scans advance per-vault scan watermarks in
`vault-settlements.duckdb`, so vaults without settlement events are not
rescanned from their first price block on every cycle.
The raw price parquet is not rewritten for settlement markers; the cleaner reads
the sparse DuckDB event store and annotates the cleaned price frame only.
If one chain's settlement event read fails, the failure is logged and displayed
as `<chain> settlements`, while the rest of the scan and post-processing can
continue with the previously stored `vault-settlements.duckdb` data. If one
vault in a chain batch cannot be prepared or decoded, it is skipped and
settlement events for the other vaults in the batch are still stored.

### Linea historical block headers

Linea changed its block header `extraData` shape during the
[Beta v4.0 Paris upgrade](https://docs.linea.build/changelog/release-notes#beta-v40)
on 2025-10-22. The last pre-upgrade block is `24787631`
(`2025-10-22 05:47:11` UTC) and still has 97-byte Clique-style
`extraData`; the first post-upgrade block is `24787632`
(`2025-10-22 05:47:35` UTC) and has 32-byte `extraData`.

The reason is Linea's move from the Clique proof-of-authority sequencer
mechanism to the Maru/QBFT consensus client, documented in the
[Linea Maru node guide](https://docs.linea.build/network/how-to/run-a-node/maru).
When backfilling Linea vault settlement events before block `24787632`, raw
JSON-RPC block headers may therefore need Web3.py's
`ExtraDataToPOAMiddleware` or another path that avoids formatting the historical
`extraData` as a fixed 32-byte field.

To run a **single-chain** script or override the command, you must use `--entrypoint`
because the Dockerfile sets `ENTRYPOINT` (not just `CMD`). Without `--entrypoint`,
any command you pass is appended as arguments to the all-chains script.

### Scan only Ethereum (vault discovery)

```shell
docker compose --profile oneshot run --rm \
  --entrypoint python \
  -e JSON_RPC_URL="$JSON_RPC_ETHEREUM" \
  -e LOG_LEVEL=info \
  vault-scanner \
  scripts/erc-4626/scan-vaults.py
```

### Scan historical prices for specific vaults only (e.g. ForgeYields)

Use `VAULT_ID` with comma-separated `chain_id-address` pairs. This is safe
to run against production data — only the specified vaults' parquet rows
are deleted and rewritten.

```shell
# ForgeYields: fyUSDC, fyETH, fyWBTC on Ethereum (chain_id=1)
docker compose --profile oneshot run --rm \
  --entrypoint python \
  -e JSON_RPC_URL="$JSON_RPC_ETHEREUM" \
  -e VAULT_ID="1-0x943109dc7c950da4592d85ebd4cfed007af64670,1-0x98cd770b4e9905b1263f0c9ae6cde34e1923508e,1-0xedca8230366b9eaff06becdd1d261577836aa507" \
  -e LOG_LEVEL=info \
  vault-scanner \
  scripts/erc-4626/scan-prices.py
```

### Run the all-chains scanner (default)

```shell
docker compose --profile oneshot run --rm vault-scanner
```

### Interactive shell inside the container

```shell
docker compose --profile oneshot run --rm --entrypoint /bin/bash vault-scanner
```

## Debugging and verification

Scripts for checking individual vault data and diagnosing issues.

### poke-hyperevm-vault-calls.py

Manual HyperEVM diagnostic for finding vault calls that can poison historical
scanner Multicall3 batches. The script loads HyperEVM vault rows from the local
vault metadata database, builds the same per-vault historical reader calls as
`scan-prices.py`, and executes each call as an isolated `eth_call` with an
optional `eth_estimateGas` preflight.

The script is read-only for pipeline state. It does not mutate reader-state,
parquet, or the vault metadata database. It writes CSV and JSONL diagnostics and
prints a tabulated `Problematic vault calls` section for reverts, errors, and
out-of-gas suspects.

```shell
source .local-test.env && \
  poetry run python scripts/erc-4626/poke-hyperevm-vault-calls.py
```

To retest only the vaults from a failed Multicall3 batch:

```shell
source .local-test.env && \
VAULT_ID="999-0x2b37f3566933E4DBe59c6b86BedbC91c1E04D774,999-0x6ED613E86e8D0b6617e445f17323AC0162FF6ce6,999-0xEB71A37713B56646916152F2D063E3251Ef9211D" \
OUTPUT_CSV=/tmp/hyperevm-vault-call-poke.csv \
OUTPUT_JSONL=/tmp/hyperevm-vault-call-poke.jsonl \
poetry run python scripts/erc-4626/poke-hyperevm-vault-calls.py
```

Use `MIN_DEPOSIT_THRESHOLD=0` to inspect every HyperEVM row in the vault
database. The default `MIN_DEPOSIT_THRESHOLD=5` mirrors the production scanner
activity filter so the report focuses on vaults likely to enter historical
price scanning. When `VAULT_ID` is set, the script bypasses this threshold for
the explicitly named vaults so failed Multicall3 batches can be retested even
for fresh or low-activity vaults.

| Variable | Description |
|----------|-------------|
| `JSON_RPC_URL` | Optional. HyperEVM RPC endpoint. Defaults to `JSON_RPC_HYPERLIQUID`. |
| `VAULT_DB_PATH` | Optional. Vault metadata pickle. Default: `~/.tradingstrategy/vaults/vault-metadata-db.pickle`. |
| `OUTPUT_CSV` | Optional. CSV diagnostic report. Default: `logs/hyperevm-vault-call-poke.csv`. |
| `OUTPUT_JSONL` | Optional. JSONL diagnostic report with RPC headers. Default: `logs/hyperevm-vault-call-poke.jsonl`. |
| `BLOCK_NUMBER` | Optional. Decimal, hex, or `latest`. Default: resolves the latest block once at startup. |
| `CALL_GAS` | Optional. Gas cap for each isolated `eth_call`. Default: `2000000`. |
| `MAX_ESTIMATED_GAS` | Optional. Gas-estimate threshold for marking a call as an out-of-gas suspect. Default: `CALL_GAS`. |
| `ESTIMATE_GAS` | Optional. Run `eth_estimateGas` before the direct call. Default: true. |
| `MIN_DEPOSIT_THRESHOLD` | Optional. Minimum deposit-event count for generic vaults. Default: `5`. |
| `VAULT_ID` | Optional. Comma-separated `chain_id-address` filters. HyperEVM uses chain id `999`. |
| `LIMIT` | Optional. Maximum number of selected vaults to inspect. |
| `LOG_LEVEL` | Optional. Default: info. |

### check-price-freshness.py

Check how fresh the cleaned vault price data is. Prints absolute and median latest timestamps
(with IQR outlier removal) and exits with code 1 if the median age exceeds the threshold.

```shell
# Check local file (default)
poetry run python scripts/erc-4626/check-price-freshness.py

# Check production data
PARQUET_URL=https://vault-protocol-metadata.tradingstrategy.ai/cleaned-vault-prices-1h.parquet \
  poetry run python scripts/erc-4626/check-price-freshness.py
```

| Variable | Description |
|----------|-------------|
| `PARQUET_URL` | Optional. URL to load parquet from. Default: local file. |
| `MAX_AGE_HOURS` | Optional. Maximum allowed age in hours. Default: 24. |

### check-vault-onchain.py

Check a vault's current onchain data: name, TVL, share price, descriptions, flags, deposit/redemption status.
Edit the vault spec inside the script to change the target vault.

```shell
source .local-test.env && poetry run python scripts/erc-4626/check-vault-onchain.py
```

### check-vault-history.py

Check historical data for a single vault using the same `VaultHistoricalReadMulticaller` pipeline as `scan-prices.py`.
Displays tabulated head + tail output.

```shell
VAULT_ID="143-0x8d3f9f9eb2f5e8b48efbb4074440d1e2a34bc365" \
  poetry run python scripts/erc-4626/check-vault-history.py
```

| Variable | Description |
|----------|-------------|
| `VAULT_ID` | Required. Format: `chain_id-address`. |
| `START_BLOCK` | Optional. First block to read. |
| `END_BLOCK` | Optional. Last block to read. Default: latest. |
| `STEP` | Optional. Block step. Default: ~1h based on chain block time. |
| `LIMIT` | Optional. Rows in head + tail display. Default: 10. |
| `MAX_WORKERS` | Optional. Parallel workers. Default: 4. |

### check-vault-historical-data.py

Simpler block-by-block historical data checker. Reads one block at a time (no multicall batching).

```shell
VAULT_ID="1-0xF0A33207A6e363faa58Aed86Abb7b4d2E51591c0" \
  JSON_RPC_URL=$JSON_RPC_ETHEREUM \
  poetry run python scripts/erc-4626/check-vault-historical-data.py
```

| Variable | Description |
|----------|-------------|
| `VAULT_ID` | Required. Format: `chain_id-address`. |
| `LIMIT` | Optional. Rows in head + tail display. Default: 20. |
| `BLOCK_COUNT` | Optional. Number of blocks to scan. Default: 50. |

### check-vault-metadata.py

Check the written metadata of a vault and validate scanner identification.

```shell
poetry run python scripts/erc-4626/check-vault-metadata.py
```

### check-reader-states.py

Examine vault reader states from the state pickle file. Prints broken contracts and state summaries.

```shell
poetry run python scripts/erc-4626/check-reader-states.py
```

| Variable | Description |
|----------|-------------|
| `READER_STATE_PATH` | Optional. Default: `~/.tradingstrategy/vaults/reader-state.pickle`. |

### check-share-price.py

Check a vault share price at specific blocks.

```shell
poetry run python scripts/erc-4626/check-share-price.py
```

### check-prices-parquet.py

Check and inspect the Parquet vault share prices file.

```shell
poetry run python scripts/erc-4626/check-prices-parquet.py
```

### examine-vault-state.py

Examine scan state for a single vault. Superseded by the `erc-4626-examine-vault-reader-state.ipynb` notebook.

```shell
VAULT_ID="1-0x..." poetry run python scripts/erc-4626/examine-vault-state.py
```

## Data repair

For these one-off database repair tasks, follow the
[numbered migration guide](../../.claude/docs/migration-scripts.md). The
standalone mutation commands retained in this section use legacy format and
must not be used for new repairs. Port the reviewed operation into a new
numbered migration; read-only diagnostics retain their existing commands.

Scripts for fixing data issues in the pipeline.

### purge-stale-chain-ids.py

Purge stale vault entries with obsolete chain IDs from the vault database.
When a synthetic chain ID is changed (e.g. Hypercore from -999 to 9999),
old entries remain in the pickle and cause slug collisions.

```shell
# Dry-run (just report)
DRY_RUN=true poetry run python scripts/erc-4626/purge-stale-chain-ids.py

# Actually purge
poetry run python scripts/erc-4626/purge-stale-chain-ids.py
```

| Variable | Description |
|----------|-------------|
| `DRY_RUN` | Optional. Report only, no changes. |
| `LOG_LEVEL` | Optional. Default: info. |

### heal-broken-vaults.py

Heal broken vault metadata entries caused by transient RPC failures.
When the vault scanner hits an HTTP error or timeout, it stores a placeholder
record with `<broken: ...>` as the name. This script re-reads those vaults
from the chain and replaces the broken records with fresh data.

```shell
source .local-test.env && poetry run python scripts/erc-4626/heal-broken-vaults.py
```

| Variable | Description |
|----------|-------------|
| `MAX_WORKERS` | Optional. Thread pool size. Default: 8. |
| `DRY_RUN` | Optional. Report broken vaults without healing. Default: false. |
| `HEAL_ALL` | Optional. Also attempt empty-name entries (likely false positives). Default: false. |
| `JSON_RPC_<CHAIN>` | Required per chain with broken vaults. |
| `LOG_LEVEL` | Optional. Default: info. |

### migrate-vault-deposit-permissions.py

Legacy standalone repair; do not run it for a new classification correction.
Use a numbered migration through the guarded runner described above. In
particular, `019-upshift-deposit-permissions.py` refreshes
`_deposit_permission` for **all existing Upshift rows**, including restricted
USPC and deployments outside migration 018's USDC lifecycle inventory.

The former Upshift adapter reported every deployment as permissionless. A
configured sender allow-list now exports `whitelisted`; accepted-token lists,
pauses and transaction capability remain independent. Permissionless strategy
shortlists exclude restricted deployments, even if one custody account is
admitted. The read-only `check-upshift-usdc.py` reports them as
`permissioned_excluded`.

Migration 019 changes only the permission field and fails on unresolved reads.
See [migration 019](../../migration/scripts/019-upshift-deposit-permissions.py) for its scope and expected counts, and the [31 October 2026 snapshot](../../docs/protocol-research/2026-10-31-upshift-availability.json) for the observed availability.

### migrate-withdrawal-period-estimates.py

Repair metadata pickles written before ``WithdrawalPeriod`` gained its nullable
``estimated_settlement`` field. These legacy slotted objects load successfully,
but lifetime-metrics export raises an attribute error when it reads the missing
field. The migration replaces only those objects, preserving every binding
timing value and setting ``estimated_settlement`` to ``None``. It performs no
network reads and does not modify price Parquet files, reader state or any other
metadata.

Always inspect the dry run first:

```shell
source .local-test.env && \
  DRY_RUN=true \
  poetry run python scripts/erc-4626/migrate-withdrawal-period-estimates.py
```

Then back up and apply the metadata-only repair, followed by JSON export:

```shell
source ~/vault-scanner/vault-rpc.env && \
  (cd ~/vault-scanner/web3-ethereum-defi && \
    DRY_RUN=false \
    poetry run python scripts/erc-4626/migrate-withdrawal-period-estimates.py)

source ~/vault-scanner/vault-rpc.env && \
  (cd ~/vault-scanner/web3-ethereum-defi && \
    poetry run python scripts/erc-4626/export-data-files.py)
```

The migration creates a non-overwriting
``*.pickle.bak-withdrawal-period-estimates`` backup before it writes.

| Variable | Description |
|----------|-------------|
| `VAULT_DB_PATH` | Optional vault metadata pickle path. Defaults to `~/.tradingstrategy/vaults/vault-metadata-db.pickle`. |
| `DRY_RUN` | Report only when true. Default: true. |
| `LOG_LEVEL` | Optional console log level. Default: info. |

### migrate-vault-token-metadata.py

Refresh persisted vault `Name` and `Symbol` fields when an ERC-20/ERC-4626
share token changes its `name()` or `symbol()` accessor value. The script reads
all recognised EVM vault rows through Multicall3, tabulates differences, and
does not overwrite metadata when either accessor fails or returns an empty
value. Native vault datasets and known Multicall-unsafe contracts are skipped.

Always inspect the dry run before writing the vault database:

```shell
# Report changes without writing (default)
source .local-test.env && \
  DRY_RUN=true \
  poetry run python scripts/erc-4626/migrate-vault-token-metadata.py

# Persist complete name/symbol pairs after review
source .local-test.env && \
  DRY_RUN=false \
  poetry run python scripts/erc-4626/migrate-vault-token-metadata.py
```

| Variable | Description |
|----------|-------------|
| `VAULT_DB_PATH` | Optional vault metadata pickle path. Default: `~/.tradingstrategy/vaults/vault-metadata-db.pickle`. |
| `DRY_RUN` | Optional. Report only when true. Default: true. |
| `MAX_WORKERS` | Optional Multicall worker threads per chain. Default: 8. |
| `JSON_RPC_<CHAIN>` | Required for every recognised EVM chain represented in the vault database. |
| `LOG_LEVEL` | Optional. Default: info. |

### migrate-atoma-vault-names.py

Persist the curated strategy names for the two supported Atoma vaults on
Arbitrum. This migration targets only those two cached rows, makes no RPC
calls, and creates a sibling metadata-pickle backup before writing. Do not use
`migrate-vault-token-metadata.py` for this repair: that generic command reads
the contracts' generic onchain token names and would overwrite the curated
strategy labels.

```shell
# Report the two name updates without writing (default)
source .local-test.env && \
  DRY_RUN=true \
  poetry run python scripts/erc-4626/migrate-atoma-vault-names.py

# Back up and persist the curated display names
source .local-test.env && \
  DRY_RUN=false \
  poetry run python scripts/erc-4626/migrate-atoma-vault-names.py
```

| Variable | Description |
|----------|-------------|
| `VAULT_DB_PATH` | Optional vault metadata pickle path. Default: `~/.tradingstrategy/vaults/vault-metadata-db.pickle`. |
| `DRY_RUN` | Optional. Report only when true. Default: true. |
| `LOG_LEVEL` | Optional. Default: info. |

### migrate-vault-strategy-tags.py

This standalone entrypoint is retired. Migration `008-vault-strategy-tags.py`
refreshes supported strategy tags after the Nova repair, retaining unrelated
metadata, prices and reader state. Use the numbered migration system linked
above; new accessor changes need a new numbered migration after 008 succeeds.

### prepopulate-timestamps.py

Prepopulate the Hypersync block timestamp DuckDB cache for all scanner chains.
The cache consists of one file per chain at
`~/.tradingstrategy/block-timestamp/{chain_id}-timestamps.duckdb`; preserve and
copy this directory between scanner hosts. The legacy
`~/.tradingstrategy/block-timestamps.*` path is not read by the current
timestamp reader.
Use this to recover chains stuck in a 429 rate-limit spiral — when a chain's
timestamp cache falls behind, each scan cycle needs more blocks, making it more
likely to hit 429 again. Running this script during a quiet period (with the
looped scanner stopped) lets the cache catch up without competing for API quota.

The script uses the same chain list as `scan-vaults-all-chains.py` and only
fetches the delta since the last cached block — it never re-downloads data that
is already in the cache. Large ranges are chunked into 100k-block pieces with
durable saves after each chunk.

```shell
# All chains (skips those without JSON_RPC_* or Hypersync support)
source .local-test.env && poetry run python scripts/hypersync/prepopulate-timestamps.py

# Specific stuck chains only
CHAIN_FILTER="Polygon,Binance,Plasma" \
  source .local-test.env && poetry run python scripts/hypersync/prepopulate-timestamps.py
```

Inside the Docker container:

```shell
docker compose --profile oneshot run --rm \
  --entrypoint python \
  -e CHAIN_FILTER="Polygon,Binance,Plasma" \
  -e LOG_LEVEL=info \
  vault-scanner \
  scripts/hypersync/prepopulate-timestamps.py
```

| Variable | Description |
|----------|-------------|
| `CHAIN_FILTER` | Optional. Comma-separated chain names to process. Default: all chains. |
| `HYPERSYNC_API_KEY` | Required. Envio Hypersync API key. |
| `HYPERSYNC_RPM` | Optional. Requests-per-minute limit. Default: 80. Lower after persistent 429 errors. |
| `HYPERSYNC_CONCURRENCY` | Optional. Stream concurrency. Default: server default (10). |
| `JSON_RPC_<CHAIN>` | Required per chain. Same env vars as docker-compose. |
| `LOG_LEVEL` | Optional. Default: info. |

### heal-timestamps-all-chains.py

Detect and heal gaps in block timestamp DuckDB caches across all chains.
Scans `~/.tradingstrategy/block-timestamp/` for existing databases, detects
interior gaps left by dropped Hypersync batches, and re-fetches them. No RPC
URLs needed — chain IDs are extracted from database filenames and Hypersync
servers are resolved automatically.

```shell
# Diagnose gaps without healing (recommended first step)
DRY_RUN=true poetry run python scripts/erc-4626/heal-timestamps-all-chains.py

# Heal all chains
poetry run python scripts/erc-4626/heal-timestamps-all-chains.py

# Heal specific chains only
TEST_CHAINS=Monad,Base poetry run python scripts/erc-4626/heal-timestamps-all-chains.py
```

Inside the Docker container:

```shell
docker compose --profile oneshot run --rm \
  --entrypoint python \
  -e DRY_RUN=true \
  -e LOG_LEVEL=info \
  vault-scanner \
  scripts/erc-4626/heal-timestamps-all-chains.py
```

| Variable | Description |
|----------|-------------|
| `DRY_RUN` | Optional. Report gaps without healing. Default: false. |
| `TEST_CHAINS` | Optional. Comma-separated chain names to heal. Default: all. |
| `HYPERSYNC_API_KEY` | Optional but recommended. Envio Hypersync API key. |
| `HYPERSYNC_RPM` | Optional. Requests-per-minute limit. Default: 80. |
| `HYPERSYNC_CONCURRENCY` | Optional. Stream concurrency. Default: server default (10). |
| `LOG_LEVEL` | Optional. Default: info. |

### heal-timestamps.py

Heal gaps in the block timestamp DuckDB cache for a single chain. Use
`heal-timestamps-all-chains.py` above for multi-chain healing.

```shell
JSON_RPC_URL=$JSON_RPC_MONAD poetry run python scripts/erc-4626/heal-timestamps.py
```

| Variable | Description |
|----------|-------------|
| `JSON_RPC_URL` | Required. RPC endpoint. |
| `DRY_RUN` | Optional. Diagnose gaps without healing. |

### fix-token-cache.py

Look at the token cache for bad entries and attempt to heal them.

```shell
poetry run python scripts/erc-4626/fix-token-cache.py
```

### purge-price-data.py

Purge vault share price data for a chain. The next scan starts from scratch.

```shell
CHAIN_ID=8453 poetry run python scripts/erc-4626/purge-price-data.py
```

| Variable | Description |
|----------|-------------|
| `CHAIN_ID` | Required. Chain to purge. |
| `LOG_LEVEL` | Optional. |

## Analysis and reporting

Scripts for generating analysis reports and statistics.

### identify-curators.py

Identify vault curators and print a per-curator summary (vault count, total TVL).

```shell
poetry run python scripts/erc-4626/identify-curators.py
```

| Variable | Description |
|----------|-------------|
| `DATA_DIR` | Optional. Vault data directory. Default: `~/.tradingstrategy/vaults`. |

### vault-analysis-json.py

Multi-chain vault analysis with JSON export and lifetime metric analysis. The
implementation lives in `eth_defi.vault.top_vaults_json`; the script is a
compatibility wrapper for manual operator runs. The all-chains scanner writes
and uploads `top_vaults_by_chain.json`, while a direct manual run defaults to
`stablecoin-vault-metrics.json` unless `OUTPUT_JSON` is set. Standalone runs
configure INFO logging, including phase duration, boundary RSS, major page
faults and the due-vault counts. `LOG_LEVEL` overrides the log level.
In the looped scanner, these INFO lines are written to
`logs/scan-all-chains.log`. The default `LOG_LEVEL=warning` keeps them out of
`docker compose logs`; set `LOG_LEVEL=info` to include them there.

The generated JSON has the following top-level structure:

```json
{
  "generated_at": "2026-06-08T12:00:00Z",
  "metadata": {
    "version": {
      "tag": "v0.31",
      "commit_message": "feat: stamp version",
      "commit_hash": "4cea3aa3deadbeef"
    }
  },
  "core3_protocols": {
    "morpho": { "slug": "morpho", "pol": {...}, "fetched_at": "2026-06-07T12:00:00", ... },
    "fluid": { "slug": "instadapp", "pol": {...}, ... }
  },
  "curators": {
    "gauntlet": { "slug": "gauntlet", "name": "Gauntlet", "twitter": "https://x.com/gauntlet_xyz", "recent_posts": [...], ... },
    "hyperliquid": { "slug": "hyperliquid", "name": "Hyperliquid", "protocol_curator": true, ... }
  },
  "categories": {
    "lending": { "label": "Lending", "description": "...", "vault_count": 123, "tvl_usd": 456.0, "one_month_apy": 0.05 }
  },
  "vaults": [ ... ]
}
```

The `metadata.version` dict carries the git version stamp of the exporter
Docker image (see `eth_defi.version_info.VersionInfo` and
`Dockerfile.vault-scanner`), so any generated JSON can be traced back to the
exact code revision that produced it. All version fields are `null` when the
exporter runs outside a stamped Docker image, e.g. from a source checkout.
Each field can also be `null` individually when its build ARG was not passed —
in particular `tag` is `null` for images built from an untagged commit, so
consumers should treat `commit_hash` as the primary build identifier.
The Ethereum-only `vault-metadata.sample.json` carries the same `metadata` key.

Core3 risk intelligence records are attached at the top level keyed by protocol
slug (not duplicated per-vault). The `core3_protocols` dict is built directly
from the Core3 DuckDB at export time and only includes protocols present in the
exported vaults.

Curator metadata and recent feed entries are attached at the top level keyed by
curator slug. The `curators` dict is built from curator/protocol YAML files and
the vault post feed database at export time, and only includes curators present
in the exported vaults. Each curator record includes up to 10 recent posts from
Twitter, LinkedIn, and RSS feeds.

The top-level `categories` dict contains every maintained strategy tag, keyed
by its stable identifier. Each record has a plain human-readable `label`, an
exactly two-sentence `description` that may contain Markdown glossary links,
`vault_count`, `tvl_usd`, and `one_month_apy`; the last field is a current-
TVL-weighted annualised one-month return, not a quoted yield, and is `null`
when no eligible tagged vault has at least 28 days of one-month observations.
It uses a net return when fees are known and otherwise falls back to gross
return. Blacklisted vaults, stale fallback/current rows, and broken TVL values
are excluded from every category aggregate, while annualised-return outliers
are excluded from return weighting only. Because strategy tags are additive,
a vault's current TVL contributes to every category it carries. Category
aggregation is best effort:
if it fails, the vault JSON is still published without `categories` and the
scanner logs the error. The Ethereum-only `vault-metadata.sample.json`
recalculates categories from its Ethereum vaults, so its figures do not
describe the full multi-chain export.

The export is append-biased. Once a vault passes the production `MIN_TVL` peak
TVL filter, it is recorded in a sticky state file and remains in later exports
even if current metrics are temporarily missing, stale, or below the current
threshold. Sticky state is always enabled. The default state file is
`~/.tradingstrategy/vaults/vault-export-state.json` or, when
`PIPELINE_DATA_DIR` is set, `<PIPELINE_DATA_DIR>/vault-export-state.json`.
Both `scan-vaults-all-chains.py` and `post-process-prices.py` route
top-vaults generation through this shared pipeline data directory.
Manual scratch runs should set `VAULT_EXPORT_STATE_PATH` if they should not
read or update the shared state file.

Sticky fallback rows carry `sticky_export=true`; rows replayed from the stored
fallback record also carry `stale_export=true` and
`risk_possibly_stale=true`. Current rows that are old but still present remain
exported with `stale_current_row=true` and `risk_possibly_stale=true`.

Rows with the exact `Blacklisted` risk label remain available in the JSON,
including safe sticky fallback records, so consumers can retain their identity
and exclusion status. Rankings and strategy-category aggregates exclude them.
Sticky fallback records that no longer contain a safe vault identity are
structurally suppressed instead of being exported.

Nest deposit entrypoints sharing a token on the same chain report the same
pool TVL. Across chains, that token identifies deployments of one product,
whose chain balances can differ. After sticky replay, the public export selects
one eligible entrypoint per share token across all chains: Plume first,
Ethereum second, then other chains alphabetically by canonical display name.
Within the preferred chain, it selects USDC, then USDT, then pUSD.
Equal asset ranks use the lowest entrypoint address as a deterministic tie
breaker; bridged USDC/USDT symbols are normalised and other assets rank last.
Chain and asset preference also apply to stale cached records: a retained
Plume route can represent the product even when another chain has newer
observations. The chosen row keeps its own TVL, returns, observation timestamps
and stale flags; other chain balances are not included in public totals.
This selection runs before category and curator export construction. Every
route keeps its scanner metadata, price history, metrics state and sticky
record. The next export applies the selection
to existing current and cached records, preserving their collected history.
For an immediate offline repair of the saved JSON, use
`scripts/nest/migrate-export-routes.py` as described above. Records without a
share-token or chain identity remain separate.
Recorded per-route rankings retain the original metrics-calculation cohort;
route selection does not renumber those historical rankings. Sticky state
timestamps describe candidate-record preparation and retention, so a saved
entrypoint record does not prove it appeared in the public vault list.

A corrupt sticky state file aborts the top-vaults export instead of resetting
qualification history. The post-processing wrapper reports this as `False`, the
same boolean it uses for upload failures.

#### Brotli-compressed R2 upload

When the top-vaults JSON is uploaded to R2 (via the post-processing pipeline or
`scan-vaults-all-chains.py`), both the raw `.json` and a brotli-compressed
`.json.br` variant are uploaded to each configured bucket. The `.json.br` object
uses `Content-Encoding: br` and `Content-Type: application/json` so that
browsers transparently decompress it.

Brotli compression uses quality 11 (maximum, suitable for offline pipelines).
When an alternative bucket is configured, the same compressed bytes and source
digest are reused for both bucket uploads.
If the `brotli` package is not installed, the upload fails with a logged warning
and the function returns `False` — the raw JSON is still uploaded first.

The `brotli` package is included in the `cloudflare_r2` poetry extra:

```shell
poetry install -E cloudflare_r2
```

In production, run with `OUTPUT_JSON` pointing to the upload path. This uses the
shared sticky state file under the pipeline data directory:

```shell
OUTPUT_JSON=~/.tradingstrategy/top_vaults_by_chain.json poetry run python scripts/erc-4626/vault-analysis-json.py
```

For local scratch exports, set the output and both freshness-state paths to
temporary locations:

```shell
OUTPUT_JSON=/tmp/top-vaults.json VAULT_EXPORT_STATE_PATH=/tmp/vault-export-state.json VAULT_METRICS_STATE_PATH=/tmp/vault-metrics-state.json poetry run python scripts/erc-4626/vault-analysis-json.py
```

| Variable | Description |
|----------|-------------|
| `OUTPUT_JSON` | Optional. Output file path. Default: `~/.tradingstrategy/vaults/stablecoin-vault-metrics.json`. |
| `CORE3_DATABASE_PATH` | Optional. Core3 DuckDB path. Default: `~/.tradingstrategy/vaults/core3/core3.duckdb`. |
| `FEED_DB_PATH` | Optional. Vault post feed DuckDB path. Falls back to `DB_PATH` (used by the feed collector). Default: `~/.tradingstrategy/vaults/vault-post-database.duckdb`. |
| `R2_VAULT_METADATA_PUBLIC_URL` | Optional. Public base URL for curator logo URLs in the export. |
| `VAULT_EXPORT_STATE_PATH` | Optional. Explicit sticky export state path for scratch or alternate-pipeline runs. Defaults to `vault-export-state.json` under the data directory. |
| `VAULT_METRICS_STATE_PATH` | Optional. Explicit metric freshness state path for scratch runs. Defaults to `vault-metrics-state.json` under the data directory. |
| `FORCE_EXPORT_PROTOCOLS` | Optional. Comma-separated protocol slugs, such as `lagoon-finance`, whose vaults are all recalculated in this export. Use it for the first export after a migration that changes curators, manual notes or manual blacklists, because low-TVL vaults otherwise keep the old values for days. An unknown slug stops the export. Compose does not pass it on from the shell, so give it to one run with `docker compose run --rm --no-deps -e FORCE_EXPORT_PROTOCOLS=lagoon-finance --entrypoint python vault-scanner-oneshot scripts/erc-4626/vault-analysis-json.py`. Default: none. |
| `LOG_LEVEL` | Optional. Standalone log level. Defaults to `info`. |
| `STICKY_STALE_WARNING_AGE_DAYS` | Optional. Age in days after which stale annotations and warnings are emitted. Default: 14. |

After generating, upload to R2 with rclone:

```shell
rclone copy ~/.tradingstrategy/top_vaults_by_chain.json vaults-storage:top-defi-vaults/
```

### list-vault-strategy-categories.py

Print the exported strategy-category breakdown in descending USD TVL order.
The script is local-only and deliberately requires a JSON export containing
`categories`; it stops instead of incorrectly presenting an older untagged
export as a zero-valued category table.

```shell
INPUT_JSON=~/.tradingstrategy/vaults/top_vaults_by_chain.json \
  poetry run python scripts/erc-4626/list-vault-strategy-categories.py
```

| Variable | Description |
|----------|-------------|
| `INPUT_JSON` | Local vault JSON to tabulate. Default: `~/.tradingstrategy/vaults/top_vaults_by_chain.json`. |

### vault-analysis-gsheet.py

Vault analysis with Google Sheets upload and lifetime metric analysis.

```shell
poetry run python scripts/erc-4626/vault-analysis-gsheet.py
```

| Variable | Description |
|----------|-------------|
| `SELECTED_CHAIN_ID` | Chain to analyse. |
| `MONTHS` | Lookback period in months. |
| `MIN_TVL` | Minimum TVL filter. |
| `DATA_DIR` | Data directory path. |
| `PARQUET_FILE` | Input parquet file. |
| `MAX_ANNUALISED_RETURN` | Cap for annualised return filter. |
| `GS_SERVICE_ACCOUNT_FILE` | Google Sheets service account credentials. |
| `GS_SHEET_URL` | Target Google Sheet URL. |
| `GS_WORKSHEET_NAME` | Target worksheet name. |

### vault-price-stats.py

Print statistics about vault price data parquet files (uncleaned and cleaned).

```shell
poetry run python scripts/erc-4626/vault-price-stats.py
```

### render-sparkline.py

Render one vault with the same two-observation eligibility and fixed 90-day axis as the
production exporter, then open the PNG in a browser. Set `VAULT_ID` to override
the example vault. If `R2_SPARKLINE_BUCKET_NAME` is configured, the script also
uploads the PNG under a `test-<vault-id>.png` object name.

```shell
poetry run python scripts/erc-4626/render-sparkline.py
```

### list-depegged-vaults.py

Report which vaults are blacklisted because their denomination stablecoin has
depegged, and the total TVL impact. Cross-references the vault metadata database
against the stablecoin depeg markers (`depegged_at` in
`eth_defi/data/stablecoins/*.yaml`) using the same lookup the export pipeline
uses (`build_depegged_stablecoin_lookups`), so the figures match what gets
blacklisted in production. Prints a per-stablecoin summary (vault count, nominal
TVL, and estimated real USD value at the current depegged rate), a grand total,
and an optional per-vault detail table. It also logs a warning for any depegged
stablecoin that cannot be enforced because it has no `contract_addresses` and an
ambiguous ticker (e.g. multi-entry tokens such as USDX before their address is
pinned).

```shell
# Use the locally cached vault database
poetry run python scripts/erc-4626/list-depegged-vaults.py

# Point at an explicitly downloaded database and hide the per-vault detail
VAULT_DB_PATH=/tmp/vault-metadata-db.pickle SHOW_DETAIL=false \
    poetry run python scripts/erc-4626/list-depegged-vaults.py
```

| Variable | Description |
|----------|-------------|
| `VAULT_DB_PATH` | Optional. Path to the vault metadata database pickle. Default: `~/.tradingstrategy/vaults/vault-metadata-db.pickle`. |
| `STABLECOINS_DIR` | Optional. Stablecoin metadata YAML directory. Default: packaged `eth_defi/data/stablecoins`. |
| `MIN_TVL` | Optional. Ignore vaults whose NAV is below this nominal value. Default: 0. |
| `SHOW_DETAIL` | Optional. Print the per-vault detail table. Default: true. |
| `LOG_LEVEL` | Optional. Default: warning. |

## Data extraction

Scripts for extracting subsets of data for testing or analysis.

### extract-single-vault.py

Extract single chain price data from the bundled cleaned data file with resampling.

```shell
poetry run python scripts/erc-4626/extract-single-vault.py
```

### extract-cleaned-price-data-sample.py

Extract single chain price data from the cleaned bundled data file.

```shell
poetry run python scripts/erc-4626/extract-cleaned-price-data-sample.py
```

### extract-uncleaned-price-data-sample.py

Extract single chain price data from the uncleaned bundled data file.

```shell
poetry run python scripts/erc-4626/extract-uncleaned-price-data-sample.py
```

### extract-test-set.py

Extract a test set for a single vault from local metadata and uncleaned price Parquet.

```shell
poetry run python scripts/erc-4626/extract-test-set.py
```

| Variable | Description |
|----------|-------------|
| `CHAIN_ID` | Optional. Default: 8453. |
| `VAULT_ADDRESS` | Optional. Default provided in script. |
| `TEST_NAME` | Optional. Default: `base_usdc_yield_dynavault_v3`. |

## Utilities

### create-protocol-slug.py

Create a URL-friendly vault protocol slug from a protocol name.

```shell
PROTOCOL_NAME="My Protocol" poetry run python scripts/erc-4626/create-protocol-slug.py
```

### examine-scan-prices-profiling.py

Examine profiler output from scan-prices profiling.

```shell
poetry run python scripts/erc-4626/examine-scan-prices-profiling.py
```

### wrangle-single-vault.py

Inspect data cleaning functions for problematic vaults.

```shell
poetry run python scripts/erc-4626/wrangle-single-vault.py
```

## Examples and demos

### read-historical-apy.py

Example script to estimate the historical APY of an ERC-4626 vault. Requires an
archive-state node; Monad cannot provide arbitrary-depth historical state.

```shell
JSON_RPC_URL=$JSON_RPC_BASE poetry run python scripts/erc-4626/read-historical-apy.py
```

### read-live-apy.py

Example script to estimate the live APY of an ERC-4626 vault. Requires an archive node.

```shell
JSON_RPC_URL=$JSON_RPC_BASE poetry run python scripts/erc-4626/read-live-apy.py
```

### read-share-prices.py

Read share prices of all previously discovered vaults.

```shell
poetry run python scripts/erc-4626/read-share-prices.py
```

### erc-4626-deposit-redeem.py

ERC-4626 vault deposit and redeem script. Supports simulation mode on Anvil mainnet fork with multichain support.

```shell
JSON_RPC_URL=$JSON_RPC_BASE poetry run python scripts/erc-4626/erc-4626-deposit-redeem.py
```

### probe-vault-deposits.py

Probe public vault deposit adapters through a freshly deployed
``SimpleVaultV0`` and its ``GuardV0`` on an Anvil fork. Synchronous adapters
must also redeem the minted shares through the same guard before the attempt
is successful; asynchronous redemption remains a separately documented,
unexercised lifecycle. The control wallet is ephemeral and pays only gas. The
script uses Anvil's ERC-20 storage deal to fund the SimpleVault with the
denomination token; resulting shares or async requests belong to that
SimpleVault. Each candidate receives a fresh Anvil process so a blocked
upstream state read cannot contaminate the next attempt. The script never
broadcasts to the source RPC and refuses to run unless ``SIMULATE=true``. The
detailed table records
each ERC-4626 ``maxDeposit(address(0))`` response in its **maxDeposit
guidance** column, but this advisory value never determines whether a vault is
tested or marked depositable; only the guarded deposit transaction does. This
is required for contracts such as Morpho V2 that intentionally always return
zero. The saved result is historical adapter evidence, not a permission to
deposit later: production callers must execute their own current-state
preflight or handle the live transaction revert.

Start with one explicit vault:

```shell
SIMULATE=true \
VAULT_SELECTION=vault_ids \
VAULT_IDS="8453-0xYourVault" \
DEPOSIT_AMOUNT=10 \
poetry run python scripts/erc-4626/probe-vault-deposits.py
```

For a bounded protocol or same-token NAV run, also set ``CONFIRM_ALL=true``
when more than one vault is selected:

```shell
SIMULATE=true VAULT_SELECTION=protocol PROTOCOL=Lagoon CHAIN_ID=42161 MAX_VAULTS=5 \
CONFIRM_ALL=true DEPOSIT_AMOUNT=10 \
poetry run python scripts/erc-4626/probe-vault-deposits.py
```

To test the five largest candidates of every Arbitrum protocol in one fork
batch, use the explicit legacy-row opt-in until the scanner has regenerated
the metadata pickle:

```shell
SIMULATE=true VAULT_SELECTION=all_protocols CHAIN_ID=42161 MAX_VAULTS=5 \
ALLOW_UNCERTIFIED_CANDIDATES=true CONFIRM_ALL=true DEPOSIT_AMOUNT=10 \
poetry run python scripts/erc-4626/probe-vault-deposits.py
```

| Variable | Description |
|----------|-------------|
| `SIMULATE` | Required. Must be exactly `true`; the script is Anvil-only. |
| `VAULT_SELECTION` | Exactly one mode: `vault_ids`, `protocol`, `all_protocols`, or `min_tvl`. |
| `VAULT_IDS` | Comma-separated `chain_id-vault_address` values for `vault_ids`. |
| `PROTOCOL` | Case-insensitive protocol name for `protocol`. |
| `CHAIN_ID` | Optional chain filter for every selection mode. |
| `ALLOW_UNCERTIFIED_CANDIDATES` | Set to `true` only to probe legacy rows lacking scanner metadata; live Anvil capability checks still fail closed. |
| `MIN_TVL` | Minimum USD NAV for `min_tvl`. |
| `DENOMINATION_TOKEN` | Optional denomination-token filter for `min_tvl`. |
| `DEPOSIT_AMOUNT` | Positive, human-readable denomination-token amount. |
| `VAULT_DATABASE_PATH` | Optional metadata-pickle path. |
| `VAULT_DEPOSIT_STATUS_PATH` | Optional status-artifact path; default `eth_defi/data/deposit-status/vault-deposit-status.json`. See [`README-deposit-status.md`](../../eth_defi/data/deposit-status/README-deposit-status.md) for the review and refresh procedure. |
| `MAX_VAULTS` | Optional limit. Protocol mode ranks candidates by descending scanned NAV before truncating; `all_protocols` applies it independently to each protocol. |
| `CONFIRM_ALL` | Must be `true` when probing more than one selected vault. |

The status file stores durable evidence only: fork block, adapter capability,
amount, outcome and synchronously minted share amount where applicable. It
does not store transaction hashes, request IDs, private keys, or addresses of
the temporary Anvil-deployed contracts.

After every run, the script prints a detailed table with protocol, vault
address, name, denomination token and failure reason. Successful rows appear
first with `Ok` as their failure reason. A second table provides outcome counts
and percentages. For a mined failed call, the separate **Revert reason** column
contains the reason replayed on the temporary Anvil fork.

## Reducing and measuring scanner RPC usage

The [October RPC measurements](../../docs/performance/2026-10-23-scanner-rpc/analysis.md) cover historical polling and metadata batching. RPC reductions
are always enabled: successful node detection is cached, unused timestamps are
omitted, classification and metadata observations have bounded lifetimes,
admission is scheduled before adapter construction, ordinary inputs are batched,
and Morpho v1/IPOR lending reads are combined.

Crash/backoff handling, publication receipts, pending metadata queues,
unavailable-reader diagnostics and prior-qualified coverage remain active.
Token reads use threads and daily negative retries. HyperEVM batches refresh
current heads, and Monad state-window measurements remain bounded.
`fetch_batched_tvl_probes()` and `fetch_metadata_snapshots()` in
[`eth_defi/vault/rpc_batch.py`](../../eth_defi/vault/rpc_batch.py) take a
keyword-only `batch_size` argument, defaulting to 100 **encoded subcalls** per
chunk. `prepare_metadata_batch()` also includes paused/fee inputs, shared token
warmup and eligible idle balances. Scanner entrypoints read `MULTICALL_BATCH_SIZE`
(default 100); set it to 40 for a complete payload rollback, including discovery
classification and token warmup. Python callers can pass a smaller explicit
limit. Mantle/Gnosis retain a maximum of 16, regular HyperEVM retains 40, and
greylisted reads remain isolated. Existing bounded retries can split further.
The scanner has no switch to restore the expensive unoptimised paths.

HyperEVM retains specialised current-state paths, while explicit historical
metadata blocks stay pinned. Monad observations cap retries without deleting
rows before its state boundary. Discovery requires a configured Hypersync
client and has no RPC event fallback. Katana has no endpoint in the
repository server list, so its configured all-chain discovery is disabled;
price scans of already known vaults continue. New vault discovery on Katana
requires adding a supported indexer.

Hemi, Blast and Mode are no longer supported by the all-chain scanner. They
are omitted from its chain configuration, disabling discovery, prices,
settlements and RPC provider verification. Existing RPC environment variables
cannot enable them; legacy `CHAIN_ORDER` entries are reported as unknown and
skipped. Previously collected historical data remains in persistent state.

Configured RPC providers for supported chains are retained
until completion, fallback and invoice measurements support consolidation.

Historical readers with no verified USD TVL yet use an hourly cadence labelled
`unverified_tvl`, independently of admission-probe deadlines. Missing
denomination metadata can advance genuine source progress while leaving TVL
unknown; this cadence lets the reader continue without treating unknown TVL
as zero. Saved qualified TVL remains intact during a metadata outage. A later
scan with repaired metadata returns to ordinary TVL-based scheduling.

YieldBasis and Kinexys use explicitly declared synthetic USD denominations:
their valuation adapters already return USD, so admission and freshness use
a unit exchange rate without requiring an ERC-20 token. An absent token for
these adapters is valid metadata. Other adapters with an unavailable or
unconfigured denomination remain unverified; do not guess a token from a
vault's name or substitute zero TVL.

ForgeYields offchain fetching is disabled because the API is no longer working.
The scanner reads the existing metadata copy at
`~/.tradingstrategy/cache/forgeyields/forgeyields_strategies.json` regardless of
its age, without issuing HTTP requests, refreshing its modification time or
writing replacement data. Keep this file when moving or restoring scanner state.
Cached TVL and APY are last-known metadata, not fresh API observations. Without
an existing copy, these values remain unavailable rather than becoming zero.

Offchain historical backfills abort explicitly because the metadata snapshot
contains no raw `historyReports`; previously collected price history is preserved.
The API-backed live tests and refresh cooldown are removed while fetching is
disabled. Re-enabling the source requires a reviewed code change.

On 3 October 2026 the public website still rendered, but its numbers came from
hardcoded fallbacks. The app displayed “Failed to fetch strategies” and used the
same HTTP-500 `/strategies` endpoint as our scanner. A working landing page is
not evidence that the source feed has recovered.

Tokens that permanently omit their symbol keep the existing unknown-token
scheduling estimate and inactivity cadence; that estimate cannot qualify USD TVL.
If an adapter permanently has no denomination object, the hourly fallback
continues until the adapter supplies an appropriate conversion. Check such
adapters separately; missing metadata is not evidence of low TVL or inactivity.

The reviewed disabled GMX markets in
`eth_defi.vault.risk.REVIEWED_DISABLED_GMX_VAULTS` are marked `Blacklisted` for
reporting and excluded from price-reader selection and indexed valuation-event
prefill. All 14 Arbitrum entries were confirmed disabled through GMX DataStore at block
510,963,697 on 2026-10-02; each source entry records its product name and last
positive cached deposit-context valuation timestamp. Catalogue synchronisation
continues to retain their metadata and current enablement flags. Existing prices, context
events and reader state remain available. If a product is re-enabled, verify
its source observations and remove its reviewed entry to restore reporting and
scanning. A quiet enabled market or a failed generic conversion alone does not
justify adding it to this list.

The full GMX backfill script applies the same exclusions before fetching source
events or choosing addresses for Parquet replacement. An entirely excluded
chain returns without changing prices or context, allowing the next chain to run.

Admission probes use a daily interval for new/unverified vaults, eight hours
when a verified probe reports at least USD 750, and seven days for mature tiny vaults. Previously
qualified vaults continue historical scanning. Positive classification has a
28-day lifetime with address-based jitter; negative classification expires
weekly. Metadata refreshes weekly, with transient candidates due daily for at most three attempts, then weekly.
Unsupported versions and persistent negatives leave the pending queue and
receive weekly checks; changed classification and forced discovery refresh
bypass that deadline. The
`rpc-*.json` sidecars live beside the metadata pickle. They can be ignored by
an older release; preserve them during normal operation. Damaged sidecars fail
loudly. Classifier-signature changes and forced invalidations are logged; protocol
additions can refresh the whole catalogue and must be recorded as measurement
events. Retry deadlines become due at the next scheduler tick.
`FORCE_LEAD_DISCOVERY=true` bypasses discovery, classification and metadata
deadlines for an intentional repair in either scanner entrypoint. Python callers
can use the documented `scan_leads()` arguments `force_metadata_refresh` and
`force_classification_refresh` for narrower repairs; classification refresh
also refreshes metadata. `FORCE_VAULT_TOKEN_MAPPING_REFRESH=true` bypasses
the separate current token-relationship cache;
`FORCE_RPC_RETRY=true` bypasses a persisted chain deadline for an intentional
repair. These overrides must be explicitly supplied with Compose `-e`.

### Back up and reset counters

The script calls `snapshot_and_reset_rpc_counters()`: a snapshot is always
verified before an optional reset. Its earlier `backup_rpc_counters` import
remains a compatibility alias. Protected-state hashes verify that prices,
reader progress and timestamp caches stayed unchanged; they do not back up
those files. Keep the separate pipeline backup procedure for that purpose.

`reset-rpc-counters.py` defaults to a read-only inventory. It does not run a
scan or make provider calls. Before maintenance, finish the current scanner
cycle and stop the accounting writer. Inspect `docker compose logs` and ensure
no manual scanner is running. The script takes the scanner's `scan-pipeline`
lock and DuckDB's exclusive file lock; it aborts on conflicts. Use the mounted
one-shot service and override its image entrypoint, which otherwise starts a
scan.

```shell
source ~/vault-scanner/vault-rpc.env
cd ~/vault-scanner/web3-ethereum-defi
docker compose stop vault-scanner-looped
docker compose run --rm --no-deps --entrypoint python \
  -e LOG_LEVEL=info vault-scanner-oneshot \
  scripts/erc-4626/reset-rpc-counters.py
```

For an intentional reset, choose one stable ID for the maintenance operation:

```shell
docker compose run --rm --no-deps --entrypoint python \
  -e LOG_LEVEL=info -e RESET_RPC_COUNTERS=true \
  -e RPC_COUNTER_RESET_ID=rpc-reduction-2026-09-30 \
  vault-scanner-oneshot scripts/erc-4626/reset-rpc-counters.py
docker compose up -d vault-scanner-looped
```

Replace the example date with the actual deployment date. By default, the
source is `/root/.tradingstrategy/rpc-tracking.duckdb`. An override uses
`RPC_TRACKING_DATABASE_PATH`; `PIPELINE_DATA_DIR` selects the shared pipeline
lock directory. Pass overrides with `-e` to the one-shot service and use the
same paths as the running scanner. `RPC_COUNTER_BACKUP_DIR` defaults to
`backups/rpc-counters` beside the database. Keep it on the persistent mount.

The script checkpoints the database and creates an exclusive, date-stamped
file such as
`rpc-tracking-before-rpc-reduction-2026-09-30T143000Z.duckdb`. It verifies its
byte checksum, all table schemas/content digests, grouped totals, dates and
cycle high-water mark before deleting counters in one transaction. Private
`.json` and `.completed.json` receipts accompany the backup. Backups use mode
0600 and are never overwritten or automatically rotated. Copy the backup and
receipts to the normal off-host backup destination before relying on them.

Critical pipeline pickles, Parquet, scheduling sidecars and dense timestamp
cache files are hashed before maintenance and rechecked before reset commit.
This can take time on large caches; progress is logged and no RPCs are made.
The manifest reads the maintenance image's existing version stamp automatically.
Unstamped source checkouts report null version fields. This identifies the image
running maintenance; record the actual scanner image and deployment boundary
from scanner logs separately when selecting comparison windows.

Only `vault_rpc_api_calls`, `vault_rpc_api_errors` and the new
`vault_rpc_operation_calls` are cleared. A zero-call reset marker preserves
the old cycle high-water mark, so numbering continues. Reader state, metadata,
price Parquet, timestamp caches and scheduler state are untouched. A reset
receipt is committed inside DuckDB in the same transaction as deletion.

After interruption, rerun **the same `RPC_COUNTER_RESET_ID`**. If it already
committed, the script verifies the original backup and returns the receipt
without clearing newer calls. A partial backup remains for diagnosis; a retry
at a later second creates a new filename. A filename collision aborts. Do not
restore a counters backup over a live database or invent a new reset ID merely
to recover an interrupted operation.

### Compare after two and three weeks

Preserve the dated pre-deployment backup before resetting counters. After
starting the updated scanner, take follow-up snapshots at 14 and 21 days using
the same idle-writer procedure, with `BACKUP_RPC_COUNTERS=true` and no reset.
Optimisations apply immediately; there is no flag-off measurement period.

Select complete UTC windows with comparable chains, cadence and completed work.
Use a healthy pre-deployment window from the saved old counters when one is
available. If old counters contain only incidents or incomplete coverage, report
that comparison as incident-inclusive and use the first healthy post-deployment
week as a monitoring baseline for later weeks. That monitoring baseline does not
measure the effect of enabling optimisations.

Exclude the first deployment week if it contains mapping refreshes or queue/cache
migration. In that case day 14 is interim and day 21 can supply fourteen
steady-state days; delay a savings verdict if incidents leave fewer than two
healthy metadata periods. Use this command for follow-up snapshots:

```shell
docker compose stop vault-scanner-looped
docker compose run --rm --no-deps --entrypoint python \
  -e LOG_LEVEL=info -e BACKUP_RPC_COUNTERS=true \
  vault-scanner-oneshot scripts/erc-4626/reset-rpc-counters.py
docker compose up -d vault-scanner-looped
```

Use the actual filenames printed by the script. Compare explicit complete UTC
windows; each end date is exclusive. The stored date is the cycle-start date,
not the execution timestamp of each request. Long scans can cross midnight;
ensure the included cycles finished before taking a comparison snapshot.
For example, a seven-day pre-deployment window and a 14-day post-deployment
window after a seven-day migration period. These filenames and dates are
illustrative; the September window includes known incidents and must be labelled
incident-inclusive rather than treated as a healthy baseline:

```shell
docker compose run --rm --no-deps --entrypoint python \
  -e LOG_LEVEL=info \
  -e RPC_COUNTER_BEFORE=/root/.tradingstrategy/backups/rpc-counters/rpc-tracking-before-rpc-reduction-2026-10-01T000100Z.duckdb \
  -e RPC_COUNTER_AFTER=/root/.tradingstrategy/backups/rpc-counters/rpc-tracking-snapshot-2026-10-22T000100Z.duckdb \
  -e RPC_COUNTER_BEFORE_START=2026-09-24 -e RPC_COUNTER_BEFORE_END=2026-10-01 \
  -e RPC_COUNTER_AFTER_START=2026-10-08 -e RPC_COUNTER_AFTER_END=2026-10-22 \
  vault-scanner-oneshot scripts/erc-4626/compare-rpc-counters.py
```

The comparison is read-only and reports physical requests/day by chain, phase,
method and provider, deduplicated items/cycles, available completion outcomes,
and separate operation counts. Outcome rows count cycles containing each
status; a failed then successful retry can appear under both statuses. These
are not attempt counts or mutually exclusive categories. The script reports
items and cycle denominators separately, without inferring successful work
from legacy counters. Operation detail describes the same requests
as legacy totals: never add it to them. Old counters cannot establish success
or invoice costs. Compare billing units using provider invoices separately.
Inspect freshness warnings, unavailable readers, pending metadata and logs
alongside rates. Exclude partial deployment days and document cadence, enabled
chains, queue drainage, incidents and cache warmup. The old incident-heavy
backup measures incident-inclusive savings; it is not a healthy baseline.

### Real-provider batching check

Run the guarded parity script after loading the usual test secrets. It uses
three reviewed Ethereum products (sDAI, Morpho v1 and IPOR), pins all comparisons
to one current numeric block, compares metadata values and eligible TVL probes,
and writes token caches only into a temporary directory:

```shell
source .local-test.env
PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" RPC_PARITY_CHECK=true \
  poetry run python scripts/erc-4626/check-rpc-batch-parity.py
```

A successful run logs `PASS` and the source block for all selected targets
(six across Ethereum, Arbitrum and Base by default).
The transport-level unit tests separately assert that 40 ordinary TVLs require
one physical `eth_call`, with equal values and no timestamp requests.

A pending publication journal must be recovered by a normal scanner run before
a manual backfill can rewrite the shared price file. Successful reader-state
persistence consumes the journal; damaged critical receipts fail loudly.

### Point-in-time NAV on HyperEVM

Each scheduled HyperEVM price scan collects one current observation per
admitted live-only vault, before sampling the archive-readable vaults. This
includes classified Pear vaults and the Hyperdrive HYPED deployment. A
HyperEVM archive node can replay EVM storage while lacking the HyperCore state
needed to value these vaults. The ERC-4626 reader therefore collects NAV,
supply, share price and block time together at `latest`. Each row records its
own execution block and EVM timestamp at the unconfirmed head. The timestamp
can differ from a header fetched later. Retries at the same head preserve the original row.
Missed scans leave gaps; explicit block-range repairs preserve these samples.

The [selection rule](../../eth_defi/erc_4626/core.py) accepts a protocol feature
or a reviewed deployment address. The Multicall gas greylist and the scanner
blacklist retain their separate roles in batching and admission.

The [manual Pear report](examine-pear-vault-performance.py) runs the numbered
metadata and historical price migrations in temporary files, then samples current prices. It uses
verified launch-to-date observations for gross lifetime CAGR and annualised
Sharpe. The report requires 30 days for CAGR, and at least 14 days and ten
price samples for Sharpe.

After merge, run the numbered migrations using the [production migration
procedure](../../.claude/docs/migration-scripts.md). Migration 097 refreshes
HYPED's native HYPE denomination and current catalogue NAV. Check its
`legacy_hyped_price_rows_for_unit_review` count before using a series that
spans the unit correction. The raw file retains those rows for inspection. The cleaner excludes them from published returns.

Migration 098 imports the four reviewed Pear vaults from the public
[Pear catalogue](https://pro-gateway.pearprotocol.io/vaults). It keeps the last
funded observation in each UTC hour before the first hour with a usable
`latest` or `pear_api` observation.
If the vault has no saved price, the import ends at the start of the current
UTC hour. The migration keeps existing block observations, refreshes the four
curator assignments and vault descriptions, and reports row counts per vault.
Review the `legacy_pear_price_rows_for_review` counts for any older Pear rows
whose source was unverified. The raw file retains them for inspection.
Both the cleaner and the manual report exclude them when calculating returns.
The preview reports vaults missing from the catalogue. Ensure migration 096
has registered the four targets before applying the price import.
The API supplies the recorded timestamps and blocks, so no dense timestamp
cache is needed for this migration. The scheduled scanner reads Pear NAV
onchain on subsequent runs.

Migration 099 refreshes the HyperCore trading account and investor fee fields
for the four Pear vaults already registered by migration 096. Run it with the
same stopped-scanner production procedure as the other migrations. The next
scanner cycle publishes the updated vault JSON.

Migration 100 refreshes the four vaults' strategy tags from the maintained
Pear registry. It updates the catalogue without RPC calls or a price backfill.

### HyperEVM greylist batching and diagnostic check

Reviewed HyperCore-reading targets are isolated by the shared Multicall reader.
In the ordinary block reader, normal targets retain standard batching; greylisted targets use separate
one-subcall requests, never mixed with normal calls or another greylisted target.
The documented `greylist_batch_size` function argument defaults to one and can
be passed to chunked and historical reader functions. No environment toggle is
needed. Maintain entries and their evidence comments in
`HYPEREVM_MULTICALL_GREYLIST` in
[`eth_defi/hyperliquid/constants.py`](../../eth_defi/hyperliquid/constants.py);
this does not remove existing blacklist entries. `main()` selects this list for
Hyperliquid and passes it through the scanner as the generic `greylist` argument,
including feature probes and price-history preservation. Library readers default
to an empty list; Python callers must supply `greylist` explicitly to enable
isolation. The standalone `scan-prices.py`, `scan-vaults.py` and
`check-vault-history.py` entrypoints also select the HyperEVM list after chain
verification. The diagnostic below supplies that list itself.

See the [HyperCore gas investigation](../../docs/README-hyperevm-hypercore-read-gas.md)
for the initial addresses, bounded retry policy, unavailable observations,
address/block-scoped preservation and operation-counter suffixes. Operation
labels come from explicit recorders attached to worker-owned providers; they
share the existing counters without thread-local accounting state or additional
lane-counter merging. Successful regular reads are not replayed after an
isolated failure. Saved source rows are
kept when an isolated observation is unavailable rather than rewritten as zero.
This cannot recover historical HyperCore state that a provider does not serve.
Deferral is enabled only for the historical price path that preserves saved
rows. Metadata and feature probes still raise transport failures rather than
caching them as contract reverts.
Generic historical callers also retain strict errors by default. Only consumers
that preserve existing source data should pass `allow_greylist_unavailable=True`.

To exercise real providers without modifying production metadata, prices or
reader state:

```shell
source .local-test.env && poetry run python scripts/erc-4626/check-hyperevm-greylist.py
```

The command uses supplied `JSON_RPC_HYPERLIQUID`, checks at most three providers
at head and two older blocks, and compares mixed versus isolated HYPED requests
with a USDt0 control. It does not automatically validate every greylist entry.
Provider hosts and availability are printed with raw integer observations;
successful subcalls, served reverts and exhausted gas failures are distinguished.
The pure-EVM USDt0 control must succeed; failed Core reads are recorded explicitly.
Compare availability rather than expecting identical live-Core values across
separate requests. Do not repeatedly rerun the check during an upstream outage.

### Manual RPC reduction checks

Run the guarded checks with the current checkout importable; when using a parent
Poetry environment in a worktree, set ``PYTHONPATH="$PWD"``. All scan output,
reader state and caches are temporary. Supply credentials through the existing
local secrets loader, never as command arguments.

```shell
source .local-test.env
PYTHONPATH="$PWD" RPC_PARITY_CHECK=true timeout 180 poetry run python scripts/erc-4626/check-rpc-batch-parity.py
PYTHONPATH="$PWD" RPC_SCAN_CHECK=true MULTICALL_BATCH_SIZE=100 MAX_WORKERS=2 timeout 180 poetry run python scripts/erc-4626/check-rpc-batch-parity.py
PYTHONPATH="$PWD" RPC_BATCH_CHECK=true RPC_CHECK_CHAIN_ID=42161 timeout 180 poetry run python scripts/erc-4626/check-rpc-batch-parity.py
```

Metadata parity covers reviewed Ethereum, Arbitrum and Base targets; set
`RPC_CHECK_CHAIN_ID` to check one chain. The Arbitrum scan uses nine hourly-grid
samples within 129,600 blocks and verifies prices and saved progress through the
real Parquet writer. Repeat with `MULTICALL_BATCH_SIZE=40` and the printed
`START_BLOCK`/`END_BLOCK` to compare identical source observations. The small
scan does not claim a full 100-call payload saving. The separate batch-size
check reads known distinct targets from the local catalogue (`VAULT_DATABASE`
can select a read-only copy) and compares raw metadata inputs and all attempts.
Hypersync rate limits can dominate elapsed time; retain the response and allow
the configured backoff rather than treating retries as a faster scanner.

For a recent HyperEVM check, use `RPC_SCAN_CHECK=true RPC_CHECK_CHAIN_ID=999`
with the same command. It uses `JSON_RPC_HYPERLIQUID`, nine samples across at most
90 recent blocks, the existing regular 40-call cap and the isolated greylist.
Unavailable isolated observations are reported separately. Native-asset
placeholders with unavailable decimals fail metadata validation; successful
HyperCore calls alone do not establish historical NAV semantics. As recorded in
the 2026-10-23 validation results, the two regular controls passed while HYPED's
native-HYPE denomination metadata failed.

## Neutral Trade native source

`SCAN_NEUTRAL_TRADE=true` enables the partner REST collector, requiring
`NEUTRAL_TRADE_API_KEY`. It follows the native DuckDB-to-shared-price pipeline,
with a four-hour scheduling default. See the
[operator guide](../../eth_defi/neutral_trade/README-delta-neutral.md) for manual
collection, resumable backfills, data-quality review and migration 066.

## Vault transaction cost simulation

The stablecoin vault export publishes `transaction_costs` for eligible EVM
vaults with a deposit manager. Candidates follow the stablecoin publisher’s
peak NAV and sticky qualification rules. The simulator checks the adapter’s
deposit, redemption and Anvil settlement capabilities on the fork. A failed
or unsupported direction can therefore leave a separately successful direction
available. Unsupported protocols and native data sources lack measurements.
Upshift also measures a third-party batch payout for vaults with a claimable
redemption route.

The current catalogue NAV is checked separately against the existing
USD 10,000 tiny-TVL threshold. The cost export marks these vaults as
`too_small_tvl` in both directions and the worker skips their fork simulation.
Missing current NAV leaves the route eligible for measurement. The catalogue
and usable historical measurements remain available to existing holders.
Migration 127 republishes the cost inventories with current TVL. It also
backs up the cost store and clears successful observations that have neither
chargeable gas for every investor step nor a complete native cost, and old
Ember observations for both queue vaults. It also clears retry backoff for
Lagoon vaults on HyperEVM and DeTrade's exit where no usable success remains.
Cleared directions are due on the next successful cost scan
if the candidate is still eligible. The following catalogue upload publishes
the replacement observations. Preview and apply migration 127 from the stamped
scanner image before restarting the scanner. Follow the [production migration
runbook](../../.claude/docs/migration-scripts.md#production-runbook).
The first upload after migration precedes remeasurement, so it may show the
stored catalogue admission for DeTrade until the next upload carries the new
valuation result.

Per-direction `status` is a `VaultCostStatus`
value. `reason` is a human-readable explanation. Failed exit setup sets
`blocked_by_entry` and reports `not_supported` or the specific valuation
refusal. A successful fork route can still have an unset native fee total when
a chain-specific fee component is unavailable. The reader translates legacy
failure statuses from existing SQLite observations.


### Timing and queued entry on forks

A manager can supply a minimum simulation delay before exit. The default is
zero and delegates to the vault adapter. The simulator advances the disposable
fork to the later of this delay and the investor's existing redemption unlock
time. It records the seconds advanced in `unlock_time_advanced_seconds`.
Lagoon v0.6 uses a one-second delay so the next valuation cannot have the same
timestamp as entry settlement. A valuation rejected by guardrails when the
helper proposes the existing NAV produces `deposit_closed_when_underwater`.
The status can appear on either direction because both settlements require an
accepted valuation. On DeTrade's exit it identifies a flat update below the
configured minimum growth rate. The report retains the successful entry while
the exit awaits an accepted operator valuation. [Lagoon valuation guardrails](https://github.com/hopperlabsxyz/lagoon-v0/blob/c39fe2ba60e78790558c271f38e01ed300144abd/src/v0.6.0/libraries/GuardrailsLib.sol#L42-L82)

For DeTrade Morpho X-Chain USDC, the public catalogue marks deposits closed
when this status appears in the latest default attempt for either direction.
A successful entry during the same round trip can coexist with the exit
valuation refusal. The catalogue still publishes the independently measured
account permission and keeps the vault eligible for cost retries. The closure
survives missing observations. The exporter clears it when the latest entry
and exit attempts both succeed. [DeTrade incident](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1872#issuecomment-7480238699)

The Ember cost simulator uses the public ParkingLot route for the reviewed
Ethereum TulipaPRWA and Enigma ONE USD deployments. Their vaults allow direct
deposits only from the queue or explicitly approved direct depositors. The
simulated investor uses the queue even when the direct vault adapter advertises
a positive deposit maximum. [Ember deposit gate](https://github.com/ember-protocol/Ember-Vaults-EVM/blob/1fe2b69ad29eb7f3c5718119caa48bdc178a3c31/contracts/EmberVault.sol#L1912-L1926)

1. Read the vault's current ParkingLot and verify the queue implementation,
   vault and collateral token. Check both deposit pauses and the queue's
   account allowlist.
2. Approve the **queue** for the denomination token. Its `deposit` call
   escrows the assets and emits `DepositRequested`. The investor has no
   newly minted shares at this point.
3. On Anvil only, impersonate the configured operator and call
   `processDepositsUpTo` with the request sequence from the investor receipt.
   The queue processes earlier requests in order. A successful operator
   transaction alone does not establish that the selected request succeeded,
   because the queue can skip and refund an individual request.
4. Require the exact request's `DepositForwarded` event and matching positive
   share balance increase. Shares arrive directly without an investor claim.
   Only approval and queue submission enter investor gas. The report retains
   the operator receipt separately. The existing Ember redemption queue then
   measures the exit from the minted shares.
   [Ember operator queue](https://github.com/ember-protocol/Ember-Vaults-EVM/blob/1fe2b69ad29eb7f3c5718119caa48bdc178a3c31/contracts/EmberDepositParkingLot.sol#L528-L622)

The queue adapter is selected by the fork cost simulator. The existing live
deposit manager and guard integrations retain their direct deposit contract.
Live queued execution needs ticket persistence, operator completion lookup and
guard support for approvals and deposits addressed to the ParkingLot.

As its final stage, `scan-vaults-all-chains.py` measures costs for the configured
discovery chains after post-processing successfully uploads the top-vaults JSON.
The scanner dispatches due routes to four worker processes by default. Each
worker owns a local Anvil fork and restores its snapshot between vaults.
Workers share the same source block and fee quote for each chain. A timeout,
transport failure or failed snapshot restore replaces the affected fork and
retries the route once at the same block. Set `VAULT_COST_MAX_WORKERS` to a
lower positive count for constrained RPC providers. The override applies to
the scanner and the local preview.

The first measurement is due immediately. Successful measurements come due
30 to 60 days after observation, depending on a stable offset derived from
the vault ID. The scanner applies that cutoff at inventory publication so
vaults measured together come due over several scans. Failed attempts follow
the retry backoff. A failed or skipped top-vaults upload skips the stage.
The first scan of each chain can take longer because every eligible vault on it
is due. The stage has no overall time budget, so a tick that measures several
chains for the first time can exceed the usual cycle length.

The cost stage measures only chains with a published inventory, which is the
chain's candidate list handed over by the top-vaults upload. A chain's first
inventory is recorded on its first successful scan with vault discovery
enabled, so chains enter coverage as their scan cycles (`SCAN_CYCLES`) come
due, not all in the first tick. Later inventories are recorded only when the
[lead discovery cache](#lead-discovery-cache) misses because it expired
(`LEAD_DISCOVERY_STATE_TIMEOUT`, seven days by default), was forced or was
invalidated. A vault that qualifies between refreshes waits for the next one.

Each chain whose scan succeeds with vault discovery enabled logs one
`Cost inventory` line per tick saying whether an inventory was recorded and
why not. A chain whose discovery or price scan fails logs nothing and is not
seeded until its next successful scan. To see which chains have an inventory:

```bash
grep 'Cost inventory' scan-all-chains.log
sqlite3 "$PIPELINE_DATA_DIR/vault-cost-simulations.sqlite" \
  "SELECT chain_id, refreshed, published, completed_at FROM chain_inventory ORDER BY chain_id"
```

`published > 0` means the inventory has reached the cost stage. It does not
mean measurements exist: the candidate list can be empty, and attempts can
fail or wait in retry backoff.

After the cost stage, the scanner logs one line per discovery chain, including
chains without an inventory:

```text
Vault cost coverage chain=Base inventory=published candidates=606 entry_gas=412 exit_gas=301 failed=37 unavailable=150 unpriced=11 too_small_tvl=18 not_attempted=24
```

`entry_gas` and `exit_gas` count vaults with fork receipt gas from a successful
route, including a measurement kept from an earlier success. `failed` and
`unavailable` count the latest attempts across both directions.
`too_small_tvl` counts vaults excluded by the current TVL floor, and
`not_attempted` counts candidates without an observation or eligibility decision.
`inventory` is `missing`, `pending` (waiting for its first
upload) or `published`. The public listing picks these numbers up on its next
upload, because the cost stage runs after the upload. To check coverage:

```bash
grep 'Vault cost coverage' scan-all-chains.log | tail -n 30
```

The `unpriced` count records successful simulations whose latest attempt lacks
a complete fee. A retained fee from an earlier compatible observation can
still appear in the export.

The scanner commits each attempt to `vault-cost-simulations.sqlite`. A later
scan resumes due work and the next regular metadata export includes the
observations. A failed attempt preserves the last success and its original UTC
`observed_at`. Build the scanner image with `scripts/build-container.sh` to
include Anvil. Local runs need `anvil` on `PATH`.

For an existing catalogue, preview and apply
[migration 123](../../migration/scripts/123-eco-vault-cost-coverage.py) and
[migration 124](../../migration/scripts/124-morpho-vault-cost-coverage.py) using
the [production migration runbook](../../.claude/docs/migration-scripts.md#production-runbook).
They refresh the saved capabilities and Vectis UltraX redemption minimum.
These metadata changes leave price history intact and require no backfill.

For local inspection, set `PIPELINE_DATA_DIR` to a directory containing a
matching catalogue, cleaned price Parquet and sticky state, or an already
published `top_vaults_by_chain.json`. The preview copies its inputs, runs
the packaged cost-store migration in dry-run mode and keeps simulation results
in memory until it writes the report. It uses the publisher's
stablecoin and TVL scope, including prior qualifications retained by the
publisher. Set the required chain RPCs in the local test environment. The
report names missing RPC variables, excludes non-EVM venues from fork
simulation and lists configured scanner chains absent from the input.

An unfiltered preview attempts every eligible vault in the inventory. Use a
positive `VAULT_COST_MAX_PER_GROUP` for a deterministic sample per chain and
protocol. Set `VAULT_COST_CHAINS` to space-separated numeric chain IDs, or
`VAULT_COST_VAULT_IDS` to space-separated `chain_id-address` values. Explicit
vault IDs bypass the cap and still respect the chain filter.

```bash
source .local-test.env
PIPELINE_DATA_DIR=/tmp/vault-cost-dev VAULT_COST_REPORT=/tmp/vault-cost-all.json \
  poetry run python scripts/erc-4626/preview-vault-cost-simulations.py

PIPELINE_DATA_DIR=/tmp/vault-cost-dev VAULT_COST_MAX_PER_GROUP=3 \
  VAULT_COST_REPORT=/tmp/vault-cost-sample.json \
  poetry run python scripts/erc-4626/preview-vault-cost-simulations.py
```

For a long run, put one saved `top_vaults_by_chain.json` in a directory of its
own and generate a separate unpriced report for each chain. A catalogue in
that directory triggers a fresh export with a different timestamp for each
slice, so the reports cannot share an inventory. List retries after the
reports they supersede. Merge coverage includes every eligible vault in the
shared snapshot and retains earlier attempts and recovered chain errors. The
merge prices the combined report using one quote per native asset.

```bash
PIPELINE_DATA_DIR=/tmp/vault-cost-snapshot VAULT_COST_CHAINS=1 \
  VAULT_COST_PRICE_USD=false VAULT_COST_REPORT=/tmp/vault-cost-1.json \
  poetry run python scripts/erc-4626/preview-vault-cost-simulations.py

PIPELINE_DATA_DIR=/tmp/vault-cost-snapshot VAULT_COST_CHAINS=8453 \
  VAULT_COST_PRICE_USD=false VAULT_COST_REPORT=/tmp/vault-cost-8453.json \
  poetry run python scripts/erc-4626/preview-vault-cost-simulations.py

VAULT_COST_MERGE_REPORTS='/tmp/vault-cost-1.json /tmp/vault-cost-8453.json' \
  VAULT_COST_REPORT=/tmp/vault-cost-combined.json \
  poetry run python scripts/erc-4626/preview-vault-cost-simulations.py
```

The terminal table and JSON report show entry and exit min, median and max
by chain and protocol. Upshift batch exits have their own row. Gas is the
investor's fork receipt gas, including approvals and claims. Setup deposits
and operator settlement do not contribute to exit gas. The report retains
observation timestamps, fork blocks, per-vault outcomes and coverage counts.

The standalone preview uses the current DefiLlama quote through
`eth_defi.gasd_price.get_current_gas_token_price()`. Execution and full-route
USD statistics include their own priced sample counts. The full route
requires every applicable gas fee component, including rollup data fees.
Native fees and USD estimates can be unavailable, including for standard
Anvil on Monad. USD fields live in the preview’s `observations` and aggregate
rows. They describe gas only and leave fixed protocol fees separate. `VAULT_COST_PRICE_USD=false` skips quote lookups. The report is
still written when a selected simulation fails or has missing results, and
the preview exits with status 1. HyperEVM quotes use the upstream small-block
market as a reference. Calls above the fast-block gas limit retain their
fork gas measurements with the reference quote unavailable. USD quote failures leave the simulation
exit status unchanged.
