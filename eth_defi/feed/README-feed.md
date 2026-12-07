# Feed post collection submodule

## Overview

This submodule collects vault-related posts from public RSS feeds, Twitter/X
usernames, and LinkedIn company feeds, normalises them into a shared post
format, and stores the results in DuckDB for later matching and analysis. Each
feeder file can also carry the feeder company website as metadata.

The current version is collection-only. It does not yet decide which collected
posts belong to which vaults, and it does not generate AI summaries.

## Design goals

The feed collector is built around a few explicit design choices:

- **Unified feeder schema**: protocols, curators, stablecoins, and vaults all
  use the same YAML format
- **Structured feeder folders**: source YAML files are grouped under
  `eth_defi/data/feeds/protocols/`, `eth_defi/data/feeds/curators/`, and
  `eth_defi/data/feeds/vaults/`
- **Slug-based identity**: each feeder is identified by one canonical
  `feeder-id`, which is the same as the curator slug, protocol slug, or vault
  slug
- **Website metadata**: feeder files may store one canonical company website
  alongside the feed sources
- **Idempotent collection**: repeated runs should only insert genuinely new
  posts
- **Public-web compatibility**: Twitter/X and LinkedIn collection use
  operator-supplied live feed bridges instead of API credentials
- **Proxy-aware fetching**: feed reads can use the repository Webshare proxy
  rotator when bridge operators start throttling
- **Conservative failure handling**: a single failing feed should not abort the
  whole run
- **Naive UTC timestamps**: all timestamps follow the repository-wide naive UTC
  convention

## Architecture

The submodule is split into three main Python modules:

- [`sources.py`](./sources.py) loads and validates feeder YAML files
- [`collector.py`](./collector.py) fetches feeds, parses entries, and
  normalises posts
- [`database.py`](./database.py) stores tracked sources and posts in DuckDB

The flow is:

```text
YAML feeder files
  eth_defi/data/feeds/**/*.yaml
        |
        v
sources.py
  load_post_sources()
        |
        v
collector.py
  collect_posts()
  - fetch RSS directly
  - build Twitter and LinkedIn bridge URLs
  - collect feeds with worker threads and tqdm progress reporting
  - parse RSS / Atom with feedparser
  - normalise text, timestamps, ids
        |
        v
database.py
  VaultPostDatabase
  - tracked_sources table
  - posts table
  - source sync state
  - deduplicating inserts
  - retention pruning
```

## Unified feeder schema

Each feeder file uses the same simplified schema:

```yaml
feeder-id: { curator slug, protocol slug, or vault slug }
name: { human-readable name }
role: { curator | protocol | stablecoin | vault }
website: { optional company website URL }
curatorwatch: { optional CuratorWatch curator page URL }
short_description: { optional one-line company or project summary }
long_description: { optional multi-paragraph Markdown company or project description }
risk:
  status: { unknown | whitelisted | blacklisted }
incidents:
  - date: { ISO 8601 incident date }
    links:
      - { canonical evidence URL }
    vault_addresses:
      - { affected vault address }
    protocols:
      - { affected protocol slug }
    title: { short incident title }
    description: { Markdown incident description }
    incident_kind: { collapse | significant_loss | minor_loss | misleading | questionable_behaviour }
    severity: { collapse | significant_loss | minor_loss | other }
ipor-atomist: { optional IPOR Fusion atomist display name, normally curator role }
euler-entity: { optional Euler offchain API entity value, normally curator role }
morpho-curator: { optional Morpho offchain API curator display name, normally curator role }
lagoon-curator: { optional Lagoon API curator display name, normally curator role }
t3tris-curator: { optional T3tris API curator display name, normally curator role }
twitter: { optional Twitter/X username }
linkedin: { optional LinkedIn company id }
rss: { optional RSS or Atom feed URL }
other-links:
  - title: { optional evidence or reference link title }
    url: { optional evidence or reference link URL }
```

Notes:

- `feeder-id` is the canonical slug and acts as the feeder identity
- `role` must be one of `curator`, `protocol`, `stablecoin`, or `vault`
- `website` is optional company metadata and is stored alongside tracked sources
- `curatorwatch` is an optional CuratorWatch profile URL such as
  `https://curatorwatch.com/curator/gauntlet`; it is metadata only and is not
  collected as a feed
- `short_description` is optional feeder metadata for list and card views
- `long_description` is optional Markdown feeder metadata for detail views
- `risk.status` is optional curator-only manual review metadata; it defaults to
  `unknown` when omitted and is one of `unknown`, `whitelisted`, or `blacklisted`
- `incidents` is an optional curator-only list of documented incidents. Every
  entry has an ISO 8601 `date`, one or more canonical evidence `links`, affected
  `vault_addresses` and `protocols` for context, a Markdown `description`, an
  `incident_kind` of `collapse`, `significant_loss`, `minor_loss`, `misleading`,
  or `questionable_behaviour`, and a severity of `collapse`, `significant_loss`,
  `minor_loss`, or `other`
- `ipor-atomist`, `euler-entity`, `morpho-curator`, `lagoon-curator`,
  `t3tris-curator`, and `asseto-role` are
  optional curator metadata fields. They are not collected as feeds; they map
  protocol-native manager names to the canonical curator record
- `twitter` is a username such as `gauntlet_xyz`, not a full profile URL
- `linkedin` is collected through operator-supplied LinkedIn bridge templates
- `linkedin` is a company id such as `gauntlet-xyz`, not a full LinkedIn URL
- `other-links` is an optional list of supporting references, such as forum
  evidence that a company acts as a vault curator
- at least one of `twitter`, `linkedin`, or `rss` must be present for collection
  — **unless** `canonical-feeder-id` is set (see below)
- one YAML file currently produces one to three tracked sources internally:
  - one Twitter source
  - one LinkedIn source
  - one RSS source

## Curator risk and incident metadata

`risk` and `incidents` are accepted only in files whose `role` is `curator`.
Omitting `risk` exports `{"status": "unknown"}`; adding an incident does not
automatically whitelist or blacklist its curator. Risk status is a separate
manual review decision.

Incident dates must use `YYYY-MM-DD`. `links`, `vault_addresses`, and
`protocols` must each contain at least one value, evidence links must use HTTP
or HTTPS, and protocol values must match a lowercase slug under
`eth_defi/data/vaults/metadata/`. Vault context may contain an EVM address or a
protocol-native vault identifier; valid EVM addresses are normalised to
lowercase and malformed `0x` values are rejected. The list may include a
downstream vault when the source explicitly documents contagion through a
position in a directly affected vault.

The loader preserves Markdown in `description` and exports risk and incident
metadata through both `CuratorMetadata` and `CuratorExportRecord`. Consumers
therefore receive a default unknown risk status and an empty incident list even
when the optional YAML fields are absent.

## Protocol manager metadata

Some vault protocols expose the manager or curator identity through an offchain
API field instead of, or in addition to, the vault display name. Curator YAML
files can store these protocol-native names so vault scans can map
`VaultBase.manager_name` directly to a curator slug:

| YAML field | Protocol slug | API/app source | Example |
| --- | --- | --- | --- |
| `ipor-atomist` | `ipor-fusion` | IPOR Fusion atomist name | `TAU Labs` |
| `euler-entity` | `euler` | Euler offchain `entity` string | `mev-capital` |
| `morpho-curator` | `morpho` | Morpho curator display name | `Gauntlet` |
| `lagoon-curator` | `lagoon-finance` | Lagoon curator display name | `Tulipa Capital` |
| `t3tris-curator` | `t3tris` | T3tris API curator display name | `Gami Labs` |
| `asseto-role` | `asseto` | Asseto API investment manager/advisor | `CMS Asset Management (HK)` |

These values are compared case-insensitively after stripping whitespace. They
must be unique within a protocol. If two curator YAML files declare the same
normalised value for the same protocol, `load_curator_map()` raises a
`ValueError` so the data issue is fixed before vault scans continue.

Use the exact value published by the protocol API or app. If the protocol
spelling differs from the organisation's canonical `name`, keep one curator
record and set the protocol-specific field there:

```yaml
feeder-id: tau
name: TAU
role: curator
ipor-atomist: TAU Labs
website: https://www.628labs.ai/
```

```yaml
feeder-id: mev-capital
name: MEV Capital
role: curator
ipor-atomist: MEV Capital
euler-entity: mev-capital
website: https://www.mevcapital.com
```

The curator detector checks protocol manager metadata after priority
vault-name matches, currently used for Frax-branded vaults, and before ordinary
vault-name fuzzy matching. This preserves existing priority curator behaviour
while letting exact protocol metadata win over accidental ordinary vault-name
matches.

Protocol manager metadata can appear on alias curator YAML files too. The alias
still delegates feed collection through `canonical-feeder-id`, but its manager
metadata remains available for curator detection.

## Canonical feeder aliases

When the same organisation's social accounts would be tracked by multiple
YAML files (e.g. Tether's `@tether` Twitter from both `usdt.yaml` and
`usdt-e.yaml`), an alias avoids duplicate fetching and storage:

```yaml
feeder-id: usdt-e
name: Bridged USDT
role: stablecoin
canonical-feeder-id: usdt
```

Alias files contain `feeder-id`, `name`, `role`, and `canonical-feeder-id`,
and may carry non-source metadata like descriptions. They must not contain
feed source fields (`twitter`, `linkedin`, `rss`). They produce no tracked
sources and no posts are collected for them.

`canonical-feeder-id` can cross roles.  When the same entity is a
stablecoin, a protocol, and a curator, the priority order is:

1. **Stablecoin** — keeps feeds (highest priority)
2. **Protocol** — keeps feeds only when no stablecoin overlap
3. **Curator** — always defers to stablecoin or protocol

Alias chains are forbidden — the target of `canonical-feeder-id` must
be a source-bearing feeder, not another alias.

Metadata (website, twitter, linkedin, rss) is inherited from the
canonical feeder at export time.  Post lookup must resolve the alias
to the canonical feeder_id first (via `resolve_feeder_id()`).

## Example feeder files

Morpho protocol feeder:

```yaml
feeder-id: morpho
name: Morpho
role: protocol
website: https://morpho.org/
twitter: morpholabs
linkedin: morpho-association
# Morpho does not currently expose an official public RSS feed
# rss:
```

Gauntlet curator feeder:

```yaml
feeder-id: gauntlet
name: Gauntlet
role: curator
website: https://www.gauntlet.xyz/
short_description: Gauntlet is a DeFi risk manager.
long_description: |
  Gauntlet builds risk management systems for lending markets, vaults and
  other onchain financial applications.
twitter: gauntlet_xyz
linkedin: gauntlet-xyz
rss: https://medium.com/feed/gauntlet-networks
other-links:
  - title: Example curator evidence
    url: https://example.com/curator-announcement
```

See the folder summary in [`eth_defi/data/feeds/README.md`](../data/feeds/README.md).

## Stored data model

DuckDB stores two logical entities:

- `tracked_sources` stores feeder metadata plus sync state such as
  `last_checked_at`, `last_success_at`, `last_error`, and
  `last_post_published_at`
- `posts` stores normalised post content keyed by `(source_id, external_post_id)`

The tracked source row tells us which feeder and source produced the data and
also stores feeder metadata such as `website`. The post row stores the
collected content itself.

## Collection behaviour

### RSS sources

RSS sources are fetched directly from their configured feed URL.

### Twitter/X sources

Twitter/X usernames are normalised to a handle.  In production, when
`TWITTER_BEARER_TOKEN` and an X list ID are available, the collector reads the
X list timeline once and maps returned tweets back to the tracked member
handles.  This avoids one API read per account.

When a handle has no tweets in the list timeline **and** has no stored
`last_post_published_at`, the collector falls back to a single individual
timeline read to seed the timestamp for that handle.  The fallback only fires
for genuinely new handles; on steady-state runs the list fetch stops early at
the first already-known tweet, which would otherwise trigger a per-account
API call for every tracked handle and exhaust X API rate limits.

If list timeline collection is unavailable or fails, the collector falls back
to per-account X API timeline reads and then to RSS bridge URLs built from
`TWITTER_RSS_BASE_URLS` and `TWITTER_FEED_URL_TEMPLATES`.

The fallback bridge collector supports two ways to build live Twitter/X feed
URLs:

- `TWITTER_RSS_BASE_URLS` is for bridges that expose the conventional
  `/{handle}/rss` path
- `TWITTER_FEED_URL_TEMPLATES` is for explicit bridge URL templates, using the
  placeholder `{handle}`

In practice:

1. the feeder YAML stores a username such as `gauntlet_xyz`
2. `sources.py` normalises this to the canonical URL
   `https://x.com/gauntlet_xyz`
3. the live collection key becomes the handle `gauntlet_xyz`
4. `collector.py` expands that handle into one or more candidate live feed URLs
5. the collector tries each candidate URL in order until one returns a valid
   RSS or Atom document

When `TWITTER_RSS_BASE_URLS` is not set, the collector uses
`DEFAULT_TWITTER_URL_TEMPLATES` (`nitter.cf`).

Real live bridge example verified on 2026-09-14:

- `https://nitter.cf/gauntlet_xyz/rss`

### LinkedIn sources

LinkedIn company ids are normalised and then expanded to one or more live feed
URLs using the built-in `DEFAULT_LINKEDIN_URL_TEMPLATES` in `collector.py`.

The LinkedIn path is slightly stricter than Twitter/X:

1. the feeder YAML must contain a LinkedIn company id such as `gauntlet-xyz`
2. `sources.py` validates the company id and builds the canonical URL
   `https://www.linkedin.com/company/gauntlet-xyz`
3. `collector.py` expands that id into one or more candidate live feed URLs
   using the placeholder `{company_id}`
4. each candidate is tried in order until one returns a valid RSS or Atom
   document

The collector currently supports LinkedIn company feeds only. It does not yet
support LinkedIn personal profiles or organisations that require a different
route structure.

Real live bridge example verified on 2026-10-26:

- `https://rsshub-balancer.virworks.moe/linkedin/company/gauntlet-xyz/posts`

The bridges verified on 2026-04-03 (`rsshub.pseudoyu.com`, `rss.owo.nz` and
`rsshub.umzzz.com`) stopped serving LinkedIn on 2026-10-10. Public RSSHub
instances are community-run and change often; to find a replacement, probe the
[public instance list](https://docs.rsshub.app/guide/instances) with a known
company and override the default with `LINKEDIN_FEED_URL_TEMPLATES`.
Self-hosting RSSHub on the production host does not help: LinkedIn redirects
its datacenter IP to the login wall (HTTP 999).

### Feed parsing

The collector uses `feedparser` to support both RSS and Atom feeds. For each
entry it stores:

- source
- title
- timestamp
- short description
- full text
- `ai_summary`, currently always `NULL`

If a feed entry does not expose a stable GUID or entry id, the collector
synthesises a deterministic fallback id from the entry URL and timestamp, with
further fallbacks if those fields are missing.

### Failure handling

The collector is intentionally conservative:

- feed collection is parallelised with worker threads instead of processes
- `MAX_WORKERS` controls how many sources are fetched concurrently
- `REQUEST_DELAY_SECONDS` adds a small per-worker delay before each source read
- there is no heavyweight scheduler-level retry loop or backoff policy
- failures are recorded per source and the run continues

There is still some light resilience built into the HTTP path:

- when Webshare proxies are enabled, the collector can rotate through several
  proxies before giving up
- if proxy-backed reads still fail, the collector falls back to a direct
  request instead of failing immediately
- for Twitter/X and LinkedIn bridges, multiple candidate bridge URLs can be
  configured and are tried in order

## Running the scanner

The main runner is
[`scripts/erc-4626/scan-vault-posts.py`](../../scripts/erc-4626/scan-vault-posts.py).

It uses environment variables instead of a command line parser.

## Stablecoin rate refresh

The post scanner also runs the stablecoin rate refresh side job implemented in
[`stablecoin_rate.py`](./stablecoin_rate.py). The side job reads
`eth_defi/data/stablecoins/*.yaml`, fetches USD prices from the CoinGecko
`/simple/price` endpoint, and writes the current rate metadata back to the YAML
entry:

- `coingecko_id` and `coingecko_link`
- `usd_rate`, `usd_rate_fetched_at`, and `usd_rate_updated_at`
- `peg_rate` and `peg_rate_currency`
- `rate_fetch_failed_at` and `rate_fetch_failed_reason`
- sticky `depegged_at`

The scanner has a durable 24-hour gate, so the refresh is attempted at most
once per day during normal post scanning. Per-entry daily gates also prevent a
missing or failed CoinGecko asset from being retried on every scanner cycle.
Set `FORCE_STABLECOIN_RATE_REFRESH=true` to bypass the scanner-level gate.

If a stablecoin trades below 90% of its nominal peg, the updater stamps
`depegged_at`. The updater does not clear this flag; operators clear it
manually in the YAML file after reviewing the asset. Vault metrics use
`StablecoinRateFeeder` to read the YAML data, export a
`denomination_token_rate` section per vault, and blacklist vaults whose
denomination token has a non-empty `depegged_at` field. This blacklist is
intentionally sticky: a recovered or false-positive asset remains excluded
until an operator clears `depegged_at` in the YAML file.

For initial YAML population or manual refreshes, use:

```shell
poetry run python scripts/erc-4626/populate-stablecoin-rates.py
```

Useful environment variables:

- `STABLECOIN_DATA_DIR`: override stablecoin YAML directory
- `COINGECKO_ID_MAPPING_FILE`: JSON mapping for explicit ambiguous ids
- `FORCE=true`: bypass per-entry daily gates
- `COINGECKO_DEMO_API_KEY`: optional CoinGecko demo API key
- `STABLECOIN_RATE_TIMEOUT`: CoinGecko timeout in seconds

Ambiguous symbols must store an explicit `coingecko_id`. For example, Kava
USDX uses `coingecko_id: usdx` even though older metadata linked to the
CoinGecko Kava Lend page.

### Default run (RSS + Twitter/X + LinkedIn)

Collects all sources.  Twitter/X and LinkedIn bridge URLs are built in as
Python constants (`DEFAULT_TWITTER_URL_TEMPLATES` and
`DEFAULT_LINKEDIN_URL_TEMPLATES` in `collector.py`) so no environment
variables are required for a first run:

```shell
poetry run python scripts/erc-4626/scan-vault-posts.py
```

### Verbose run for debugging

Set `LOG_LEVEL=info` to see per-source HTTP activity and `MAX_WORKERS=1` to
serialise fetches for easier reading:

```shell
export LOG_LEVEL=info
export MAX_WORKERS=1
poetry run python scripts/erc-4626/scan-vault-posts.py
```

### Custom test database path

```shell
# Use test database
export MAX_WORKERS=4
export DB_PATH=~/.tradingstrategy/vaults/vault-post-database-test.duckdb
poetry run python scripts/erc-4626/scan-vault-posts.py
```

### Proxy-backed run (Webshare)

When Twitter/X or LinkedIn bridges start rate-limiting, proxy rotation reduces
the chance of 429 or 403 responses:

```shell
export WEBSHARE_API_KEY=your_webshare_api_key_here
export MAX_PROXY_ROTATIONS=5
poetry run python scripts/erc-4626/scan-vault-posts.py
```

### Backfill new Twitter handles (Docker)

After adding a batch of new feeder YAML files, newly tracked handles have
no stored `last_post_published_at`.  The regular list-timeline scan falls back
to individual reads for new handles, but only processes one cycle's worth.  Use
[`scripts/feed/backfill-twitter-handles.py`](../../scripts/feed/backfill-twitter-handles.py)
to explicitly fetch recent tweets for every handle whose timestamp is still
`NULL`.

```shell
docker compose build vault-scanner
docker compose run --rm -T --no-deps --entrypoint python post-scanner scripts/feed/backfill-twitter-handles.py
```

The script:

1. Loads all Twitter sources from the feeder YAML files
2. Resolves handles to X user IDs via the X API (uses the shared user cache)
3. Queries the database for sources with `last_post_published_at = NULL`
4. For each such handle, fetches up to `MAX_TWEETS_PER_HANDLE` (default 20) recent tweets
5. Inserts posts and stamps `last_post_published_at`
6. Prints a per-handle summary table

Re-running the script is safe — handles that already have a timestamp are
skipped immediately.

Required environment variables:

- `TWITTER_BEARER_TOKEN`

Optional environment variables:

- `DB_PATH`: DuckDB path, default `~/.tradingstrategy/vaults/vault-post-database.duckdb`
- `MAPPINGS_DIR`: feeder YAML root, default `eth_defi/data/feeds`
- `LOG_LEVEL`: logging level, default `info`
- `MAX_TWEETS_PER_HANDLE`: tweets to fetch per handle, default `20`
- `DELAY_BETWEEN_HANDLES`: seconds between X API calls, default `1`

### Sync X list only (Docker)

Use [`scripts/feed/sync-x-list.py`](../../scripts/feed/sync-x-list.py) when you
want to update the configured X list membership without running RSS, LinkedIn,
or post collection.

The script reads Twitter/X handles from the feeder YAML files, resolves them
through the X API, updates the configured X list, and writes a per-list handle
hash (`twitter_handles_hash:<list_id>`) and member cache
(`x_list_member_ids:<list_id>`) to the `feed_sync_state` table.  Both keys are
scoped by list ID so one database can sync multiple X lists without their state
colliding.  Running it again with the same handle set is idempotent and will
skip the external list update.

Because the X API `GET /2/lists/{id}/members` endpoint returns persistent
`503 Service Unavailable` errors, the script does not read current membership
back from X.  Instead it records the member IDs it has successfully added in the
per-list `x_list_member_ids:<list_id>` cache and only writes the delta on later
runs.  Re-adding an existing member is a no-op on X's side, so a cold cache
self-heals on the first run.

If X resolves a handle to a user ID but rejects the list write because the
account is suspended, the scanner and standalone sync command treat this as a
non-retryable account-state failure and stamp the feeder YAML with
`twitter-handle-resolved-unknown-at`. The sync stores the current handle hash so
the same account is not retried every run.

By default the standalone sync script resolves the list named `Best builders in DeFi` from the
authenticated X user's owned lists.  Set `X_LIST_ID` only when you want to
override this automatic lookup with a numeric list ID from a URL like
`https://x.com/i/lists/<id>`.

Current default X list:

- Name: `Best builders in DeFi`
- ID: `2051667540674236789`
- URL: `https://x.com/i/lists/2051667540674236789`

The Docker service already passes through the needed X credentials from the
host environment.  Rebuild the local scanner image after code changes, then run
a single list sync with:

```shell
docker compose build vault-scanner
docker compose run --rm -T --no-deps --entrypoint python post-scanner scripts/feed/sync-x-list.py
```

Required environment variables:

- `TWITTER_BEARER_TOKEN`
- `TWITTER_CONSUMER_KEY`
- `TWITTER_SECRET_KEY`
- `TWITTER_ACCESS_TOKEN`
- `TWITTER_ACCESS_TOKEN_SECRET`

Optional environment variables:

- `X_LIST_ID`: explicit X list ID override; otherwise the default list name is resolved
- `X_LIST_NAME`: X list name to resolve, default `Best builders in DeFi`
- `X_LIST_ADD_DELAY_SECONDS`: delay between list member writes, default `1`
- `X_LIST_RATE_LIMIT_SLEEP_MAX_SECONDS`: maximum automatic rate-limit sleep,
  default `1200`
- `USE_X_LIST_TIMELINE`: use the X list timeline for Twitter reads when a list
  ID is available, default `true`
- `DB_PATH`: DuckDB path, default `~/.tradingstrategy/vaults/vault-post-database.duckdb`
- `MAPPINGS_DIR`: feeder YAML root, default `eth_defi/data/feeds`
- `LOG_LEVEL`: logging level, default `info` for this standalone script

## X collection and credit controls

The Compose post scanner pins the production list ID `2051667540674236789` when
there is no explicit `X_LIST_ID` or custom `X_LIST_NAME`. Set `X_LIST_ID`
for another deployment. Set `X_DEFAULT_LIST_ID` to an empty value to resume
lookup by name. Apply changes at the next post-scanner recreation and check the
effective list ID in the scanner log. The standalone list sync keeps its own
name lookup and accepts an explicit `X_LIST_ID`.

The scanner collects RSS, LinkedIn and stablecoin rates before X. A credit or
request failure leaves the X stage incomplete and lets retention finish.
A truncated list read leaves a coverage gap in the scanner log and database.
Recent Search can catch up from the last verified list coverage within its
seven-day window. Bulk failures trigger zero automatic individual timeline
reads. After a successful
bulk scan, `X_BOOTSTRAP_BUDGET` allows up to five new accounts per cycle by
default, with up to five posts per account. A completed empty bootstrap is
remembered. Cached profiles are reused. `X_PROFILE_REFRESH_BUDGET` limits
routine refreshes of existing accounts to ten per cycle by default.

Recent Search is an opt-in collection mode. Set `USE_X_RECENT_SEARCH=true` to
enable it. `SYNC_X_LIST` controls membership independently. Use
`X_SEARCH_EXCLUDE_REPLIES` or `X_SEARCH_EXCLUDE_REPOSTS` to filter at X.
Excluding replies also drops thread continuations. Both switches default to
off. Query by handle initially. Enable `X_SEARCH_NUMERIC_AUTHORS` after
confirming numeric author queries on the deployed endpoint.

Search stores completed coverage and pending pages in the post database
alongside the deliveries. `X_SEARCH_PAGE_BUDGET` defaults to 100 pages per
cycle. Existing sources with unknown coverage use one scan interval by default.
Set `X_SEARCH_BACKFILL_UNKNOWN=true` to scan close to seven days for those
sources. This can consume the full page budget for several cycles. Accounts
with verified list coverage resume from that point.
`X_SEARCH_OVERLAP_SECONDS` defaults to 600 and
`X_SEARCH_LAG_SECONDS` to 120. The overlap recovers posts indexed shortly
after a previous scan. Watch the oldest pending coverage time and reported
gaps against the seven-day search window. Preserve the post database and
profile cache when switching back to list collection.

Collect seven full UTC days of list-mode API counts before trialling search.
Compare the same coverage and filter policy over comparable days. The scanner
logs returned resources, successful deliveries and distinct new posts. Use
the X Developer Console to verify billed credits after daily deduplication.
See the [rollout plan](../../docs/claude-plans/2026-12-07-post-scanner-x-credits.md)
and [X pricing](https://docs.x.com/x-api/getting-started/pricing).

## Dashboard output

After each run the script prints a two-part dashboard to stdout.

### Run summary

The first table shows totals for the whole run:

```
╒══════════════════╤═════════╕
│ Metric           │   Value │
╞══════════════════╪═════════╡
│ Sources loaded   │     312 │
├──────────────────┼─────────┤
│ Sources succeeded│     289 │
├──────────────────┼─────────┤
│ Sources failed   │      23 │
├──────────────────┼─────────┤
│ Posts fetched    │    3840 │
├──────────────────┼─────────┤
│ Posts inserted   │      47 │
├──────────────────┼─────────┤
│ Posts pruned     │       0 │
╘══════════════════╧═════════╛
```

- **Sources loaded** — total tracked sources found in the YAML feeder files
  (one feeder file can produce up to three sources: RSS, Twitter, LinkedIn)
- **Sources succeeded** — sources that returned a valid feed this run
- **Sources failed** — sources that returned an error or an empty/invalid feed
- **Posts fetched** — total feed entries seen across all successful sources
- **Posts inserted** — genuinely new posts written to the database this run
  (idempotent: re-running inserts 0 if nothing changed)
- **Posts pruned** — old posts removed by the retention window
  (`MAX_POST_AGE_DAYS`, default 36,135 days / 99 years)

### Per-source breakdown

The second table shows one row per tracked source:

```
╒═══════════════════╤════════════╤═══════════╤══════════╤═══════════╤══════════╤═════════════════════╕
│ Feeder            │ Role       │ Source    │ Status   │   Fetched │ Inserted │ Last post           │
╞═══════════════════╪════════════╪═══════════╪══════════╪═══════════╪══════════╪═════════════════════╡
│ morpho            │ protocol   │ rss       │ ok       │        20 │        3 │ 2026-03-31 14:22:05 │
├───────────────────┼────────────┼───────────┼──────────┼───────────┼──────────┼─────────────────────┤
│ gauntlet          │ curator    │ rss       │ ok       │        20 │        0 │ 2026-03-28 09:11:44 │
├───────────────────┼────────────┼───────────┼──────────┼───────────┼──────────┼─────────────────────┤
│ gauntlet          │ curator    │ twitter   │ ok       │        15 │        1 │ 2026-04-02 17:05:31 │
├───────────────────┼────────────┼───────────┼──────────┼───────────┼──────────┼─────────────────────┤
│ gauntlet          │ curator    │ linkedin  │ failed   │         0 │        0 │ -                   │
├───────────────────┼────────────┼───────────┼──────────┼───────────┼──────────┼─────────────────────┤
│ ethena            │ protocol   │ rss       │ ok       │         8 │        8 │ 2026-04-03 06:00:00 │
├───────────────────┼────────────┼───────────┼──────────┼───────────┼──────────┼─────────────────────┤
│ usdc              │ stablecoin │ twitter   │ ok       │         5 │        0 │ 2026-03-25 12:00:00 │
╘═══════════════════╧════════════╧═══════════╧══════════╧═══════════╧══════════╧═════════════════════╛
```

Columns:

- **Feeder** — `feeder-id` from the YAML file (protocol / curator / stablecoin slug)
- **Role** — `protocol`, `curator`, or `stablecoin`
- **Source** — `rss`, `twitter`, or `linkedin`
- **Status** — `ok` or `failed`
- **Fetched** — number of entries seen in the feed this run
- **Inserted** — number of **new** entries written to the database; 0 means
  nothing new since the last run
- **Last post** — publish timestamp of the most recent post in the database for
  this source; `-` if no posts have ever been collected

When a scan inserts posts, a third dashboard table lists each new post's title
or short description, capped at 80 characters. This makes an unexpected
backfill visible without writing complete post bodies to daemon logs.

### Failed sources table

If any sources failed, a separate table lists them with the error message:

```
╒═════════════════╤══════════╤══════════╤═══════════════════════════════════════════════╕
│ Failed feeder   │ Role     │ Source   │ Error                                         │
╞═════════════════╪══════════╪══════════╪═══════════════════════════════════════════════╡
│ hyperliquid     │ protocol │ twitter  │ HTTP 429 after 3 proxy rotations              │
├─────────────────┼──────────┼──────────┼───────────────────────────────────────────────┤
│ lighter         │ protocol │ rss      │ Feed parse error: not well-formed             │
╘═════════════════╧══════════╧══════════╧═══════════════════════════════════════════════╛
```

Common errors and their causes:

- `HTTP 429` — bridge is rate-limiting; try more bridge URLs or enable proxy
  rotation
- `HTTP 403` — bridge or site is blocking the request; try a different bridge
- `Feed parse error` — the URL returned something other than valid RSS/Atom;
  the feed URL may have changed

## Configuration reference

### scan-vault-posts.py

Environment variables accepted by the main scanner:

- `DB_PATH`: DuckDB path, default `~/.tradingstrategy/vaults/vault-post-database.duckdb`
- `MAPPINGS_DIR`: optional override for the feeder directory root, default
  `eth_defi/data/feeds`
- `LOG_LEVEL`: logging level, default `warning`
- `MAX_WORKERS`: worker threads for concurrent feed reads, default `8`
- `MAX_POSTS_PER_SOURCE`: maximum number of latest entries to inspect per source,
  default `20`
- `REQUEST_TIMEOUT`: HTTP timeout in seconds, default `20`
- `REQUEST_DELAY_SECONDS`: delay between source fetches, default `1`
- `TWITTER_RSS_BASE_URLS`: comma-separated Nitter or xcancel-style bridge base
  URLs (conventional `/{handle}/rss` path); Twitter/X and LinkedIn bridge URLs
  are otherwise built in as `DEFAULT_TWITTER_URL_TEMPLATES` and
  `DEFAULT_LINKEDIN_URL_TEMPLATES` in `collector.py`
- `MAX_PROXY_ROTATIONS`: maximum proxy rotations before falling back to a direct
  request, default `3`
- `WEBSHARE_API_KEY`: optional Webshare API token for proxy-backed feed fetches
- `WEBSHARE_PROXY_MODE`: optional Webshare proxy pool mode
- `MAX_POST_AGE_DAYS`: retention window in days for pruning old posts, default
  `36135` (99 years)
- `X_LIST_ID`: optional X list ID override for list sync
- `X_LIST_NAME`: optional X list name to resolve when `X_LIST_ID` is unset,
  default `Best builders in DeFi`
- `X_LIST_ADD_DELAY_SECONDS`: delay between list member writes, default `1`
- `X_LIST_RATE_LIMIT_SLEEP_MAX_SECONDS`: maximum automatic rate-limit sleep,
  default `1200`
- `USE_X_LIST_TIMELINE`: use the X list timeline for Twitter reads when a list
  ID is available, default `true`

### backfill-twitter-handles.py

Environment variables accepted by the one-shot backfill script:

- `TWITTER_BEARER_TOKEN`: **required** — X API v2 bearer token for reading
  individual user timelines
- `DB_PATH`: DuckDB path, default `~/.tradingstrategy/vaults/vault-post-database.duckdb`
- `MAPPINGS_DIR`: feeder YAML root, default `eth_defi/data/feeds`
- `LOG_LEVEL`: logging level, default `info`
- `MAX_TWEETS_PER_HANDLE`: tweets to fetch per handle on first backfill, default `20`
- `DELAY_BETWEEN_HANDLES`: seconds to sleep between X API calls, default `1`

### sync-x-list.py

Environment variables accepted by the X list membership sync script:

- `TWITTER_BEARER_TOKEN`: **required** — X API v2 bearer token
- `TWITTER_CONSUMER_KEY`: **required** — OAuth 1.0a consumer key
- `TWITTER_SECRET_KEY`: **required** — OAuth 1.0a consumer secret
- `TWITTER_ACCESS_TOKEN`: **required** — OAuth 1.0a user access token
- `TWITTER_ACCESS_TOKEN_SECRET`: **required** — OAuth 1.0a user access token secret
- `X_LIST_ID`: explicit X list ID override; otherwise the default list name is resolved
- `X_LIST_NAME`: X list name to resolve, default `Best builders in DeFi`
- `X_LIST_ADD_DELAY_SECONDS`: delay between list member writes, default `1`
- `X_LIST_RATE_LIMIT_SLEEP_MAX_SECONDS`: maximum automatic rate-limit sleep,
  default `1200`
- `DB_PATH`: DuckDB path, default `~/.tradingstrategy/vaults/vault-post-database.duckdb`
- `MAPPINGS_DIR`: feeder YAML root, default `eth_defi/data/feeds`
- `LOG_LEVEL`: logging level, default `info`

## Main files

The main files for this submodule are:

- [`eth_defi/feed/sources.py`](./sources.py): unified feeder schema, URL
  normalisation, and duplicate detection
- [`eth_defi/feed/collector.py`](./collector.py): HTTP reads, RSS/Atom parsing,
  text cleaning, synthetic id generation, and collection orchestration
- [`eth_defi/feed/database.py`](./database.py): DuckDB schema, source sync
  state, idempotent inserts, and retention pruning
- [`eth_defi/feed/constants.py`](./constants.py): shared feed constants such as
  the default X list name
- [`eth_defi/feed/testing.py`](./testing.py): reusable helpers for feed tests
- [`scripts/erc-4626/scan-vault-posts.py`](../../scripts/erc-4626/scan-vault-posts.py):
  standalone operator script for scheduled collection, summary output, and
  per-source dashboard tables
- [`scripts/feed/sync-x-list.py`](../../scripts/feed/sync-x-list.py):
  standalone operator script for synchronising configured Twitter/X handles to
  an X list without collecting posts
- [`scripts/feed/backfill-twitter-handles.py`](../../scripts/feed/backfill-twitter-handles.py):
  one-shot backfill script that fetches recent tweets for all handles whose
  `last_post_published_at` is still `NULL` (new handles not yet seen)
- [`eth_defi/data/feeds/README.md`](../data/feeds/README.md): top-level feed
  folder summary and pointer back to this README

## Current limitations

This module intentionally leaves a few concerns for later iterations:

- no post-to-vault matching yet
- no AI summarisation yet
- no retry or backoff policy beyond the next scheduled run

This keeps the first version easy to understand and easy to extend later.
