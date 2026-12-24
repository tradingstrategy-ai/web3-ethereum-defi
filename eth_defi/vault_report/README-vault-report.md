# Monthly best-performing stablecoin vaults report

Automates the monthly "The best-performing stablecoin vaults" posts on the
[Trading Strategy blog](https://tradingstrategy.ai/blog). The last manually
produced edition was
[February 2026](https://tradingstrategy.ai/blog/the-best-performing-stablecoin-vaults-february-2026),
built by copy-pasting output from the
`docs/source/tutorials/erc-4626-vault-report-markdown.ipynb` notebook.

The pipeline generates the data-driven parts: tables, branded charts, a social
hero image and statistics. The editor writes the monthly news and commentary in
Ghost Admin and publishes the post. For the goal of the skeleton, the
architecture, and how drafts are previewed in a GitHub pull request comment and
created in Ghost, see [`README-best-vaults-news.md`](README-best-vaults-news.md).

## Running

```shell
source .local-test.env && poetry run python scripts/erc-4626/generate-monthly-vault-report.py
```

When reusing another checkout's Poetry environment in a git worktree, run
from the worktree root and run `export PYTHONPATH="$PWD"` before invoking the script.
Otherwise the environment's editable installation can load the other checkout's
code and run the investability agent there, writing its proposed vault flags
outside the report worktree.

Without the investability check, a run with cached downloads took about 40
seconds on 2026-09-29, most of it rendering the charts. With the check, which
runs an LLM agent, a run with Sonnet 5.5 took about 5 minutes on 2026-09-30;
with Opus 5.5 it took about 32 minutes on 2026-09-26, see
[Investability check](#investability-check). Production downloads younger than one day
are reused. The script:

1. Refreshes `top_vaults_by_chain.json` directly from the private production R2 bucket.
   This is the same data the [vault dashboard](https://tradingstrategy.ai/vaults) renders, so the report numbers match the website.
2. Refreshes the ~250 MB `cleaned-vault-prices-1h.parquet` from the same bucket
   before generating any charts. Missing configuration or a failed refresh
   aborts the run; old cached data is never used as a fallback.
3. Reads the most recent earlier published edition by report month with the Ghost Content API
   (`GHOST_CONTENT_API_URL`, `GHOST_CONTENT_API_KEY`). The new post links back to it
   and copies its *About the report* and *Next steps* sections. *Partners* is
   rendered from `PARTNERS` in `post.py`.
   Changelog entries added since its publication are offered to the editor.
   The same API reads the four latest [podcast](https://tradingstrategy.ai/podcast)
   episodes for monthly editions and the calendar year's podcasts for annual
   editions. See [Latest podcasts](#latest-podcasts).
4. Optionally runs the [investability check](#investability-check), which
   removes vaults that are not investable in practice from the rankings.
   Rankings, performance charts and TVL-change charts also exclude vaults
   with an active production withdrawal capacity warning, regardless of
   whether the editorial check runs. This uses the export's
   `withdrawal_capacity_limit.capacity_warning` decision, including measured,
   structural and look-through warnings. Missing or unknown decisions leave
   vaults available for editorial review. Market-wide TVL includes their balances.
5. For charts, downloads the [3-month US Treasury yield](https://fred.stlouisfed.org/series/DGS3MO),
   daily BTC and ETH closes from Coinbase and chain logos from the website.
   Missing benchmarks and logos are omitted. `RENDER_CHARTS=false` skips these
   downloads and the chart images. Table sparklines have their own setting.
6. Writes a local bundle to `~/.cache/tradingstrategy/vault-report/reports/{slug}/`:
   `post.html`, a browser-viewable `preview.html`, `report.json`, `hero.png`,
   `hero-square.png`, `charts/*.png`, `tables/*.csv`, the podcast images in
   `podcasts/` and the investability check files `vault-check-*`.
7. Uploads the charts and the podcast images to Ghost and
   creates an unpublished **draft** post. The feature image is left for the
   editor; `hero.png` in the bundle is a ready-made option.
   The script never publishes. This needs `GHOST_ADMIN_API_KEY`; without a
   usable key the script stops at startup, before any download, unless
   `GHOST_DRAFT=false` asks for the local bundle only.

See the script docstring for all environment variables.

Set `REPORTING_PERIOD=1Y` for a trailing 365-day edition. The default `1M`
keeps one-month rankings and TVL changes alongside the usual three-month
comparison charts. The annual review requires at least 180 days of observed
prices. It ranks by CAGR over the available history in the one-year window,
net of fees when known. Sharpe, volatility and vault TVL changes use that same
history. Equity curves show cumulative returns and their legends show the
ranking CAGR and the annualised benchmark return. Table sparklines use the same
window and are generated from the cleaned prices. The annual edition omits the monthly New vaults section. Use
the same period when running the standalone investability check.

### Where to change the report

- [sections.py](sections.py) defines eligibility and calculates metrics.
- [rankings.py](rankings.py) selects the rows for tables and charts. The
  investability check uses the same selectors with extra candidates so an
  excluded vault can be replaced. Saved decisions depend on the order of
  the lists and their rows.
- [panels.py](panels.py) loads shared histories, groups the figures from
  [charts.py](charts.py) and writes branded images.
- [report.py](report.py) assembles the local bundle. Creating a Ghost draft
  is a separate step. Edit the post templates in [post.py](post.py).

### Production data refresh

Set `R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME` to the production private bucket.
The credentials are `R2_DATA_ENDPOINT_URL`, `R2_DATA_ACCESS_KEY_ID` and
`R2_DATA_SECRET_ACCESS_KEY`, each falling back to its `R2_VAULT_METADATA_*`
equivalent, matching the scanner's private exporter. `UPLOAD_PREFIX` is the
literal production object prefix, normally empty. The newsletter and the
standalone investability check share the same inputs and cache.

When using a shared Poetry environment, run from the worktree root with
`PYTHONPATH="$PWD"` so both commands load the worktree's code.

Both inputs are cached for **one day from their download time**, under
`{CACHE_DIR}/downloads/r2/{source digest}/`. The digest separates endpoints,
buckets and prefixes, and these files are separate from old HTTP downloads and
the scanner's persistent state. Downloads show progress and replace the cache
atomically. Remove this report cache directory to force an immediate refresh.
Changing the downloaded data invalidates the saved investability decisions.

### Ghost Admin API key

The Content API key (`GHOST_CONTENT_API_KEY`, 26 hex characters) is read-only
and cannot create posts, drafts included, see the
[Content API documentation](https://ghost.org/docs/content-api/). Creating the
draft needs the [Admin API](https://ghost.org/docs/admin-api/#authentication):
add a custom integration in Ghost Admin under *Settings → Integrations → Add
custom integration* and store its Admin API key, or use the *Staff access
token* from your staff user profile. Both have the format `{id}:{secret}`.
Store it as `GHOST_ADMIN_API_KEY`. The `GHOST_ADMIN_API_URL` defaults to
`GHOST_CONTENT_API_URL`.

The script checks the key at startup: a missing key, a Content API key or a
malformed key stops it with instructions, and the key is never printed. After
the data download it checks the Admin API login and the post slug, before the
investability check and chart rendering take minutes.

The script refuses to overwrite an existing draft with the same slug, because
that would lose the editor's work, and it never touches a published post. Delete
the draft, or set `GHOST_OVERWRITE_DRAFT=true` to regenerate it. With `true`
the script still refuses a draft edited since its last write, compared with
the record in `{CACHE_DIR}/ghost-drafts/`; `force` skips that comparison.

To move a waiting draft to the new report month, set `GHOST_DRAFT_SLUG` to its
existing slug and `GHOST_OVERWRITE_DRAFT=true`. The script updates its title,
excerpt, slug, tables and charts in place, preserving the post id and editor
link. The existing draft must pass the same edit protection, and the new slug
must be free. Unset `GHOST_DRAFT_SLUG` after the rename; subsequent runs find
the draft by its new month slug.

The Admin API key was added on 2026-09-30. `test_ghost_admin_api_draft` (see
[Tests](#tests)) passed against the live site that day, and the September 2026
draft was created and then updated in place with `GHOST_OVERWRITE_DRAFT=true`.
Reading the draft back through the Admin API showed every heading, image,
table and the table of contents intact.

The Ghost site is private and the blog frontend renders only published posts,
so the draft can be read only in the Ghost editor. Check the first branded post
right after publishing: the tables, the image cards and the link previews on X
and LinkedIn.

### Charts and visual identity

Charts follow the dark look of the website's vault pages. The blog itself is
rendered by the website frontend in dark mode, so the charts sit naturally on
the page. `CHART_THEME=light` switches to a light theme, e.g. for newsletters.

- **Rendering:** Plotly figures are rendered by Kaleido (headless Chrome) on a
  transparent background, then framed with Pillow: a rounded panel with a title
  header, a green corner glow and a footer carrying the brand, the data date
  and a link to the live chart. The chart is cropped to its drawn content and
  fitted to the panel's inner width, so every panel is 1400 px wide with a
  44 px margin on all four sides, whatever its Plotly margins. Keep new Plotly
  layouts within 5% of that inner width; the pipeline warns otherwise. These
  are design pixels: Kaleido and the frame render them at
  `branding.CHART_SCALE`, 4/3, so the exported PNGs are 1867 px wide and stay
  sharp on high-density screens. The social hero images keep their fixed
  1200×630 and 1080×1080 sizes.
  Wherever a chart names a vault (the hero image, performance chart legends and
  inflows and outflows), the curator, protocol and chain follow under the name
  in that order, each with its own icon. Logos are trimmed of their
  transparent margins (`charts.trim_logos()`) and each icon is sized to its
  mark, so every icon sits the same distance from its text. A curator that is the protocol itself,
  or a chain named after the protocol, is shown once. Titles, subtitles, legend
  entries and vault labels word-wrap instead of being truncated, so names are
  always shown in full.
- **Font:** the bundled [Inter](https://rsms.me/inter/) (SIL Open Font Licence)
  font is used both by Chrome, through a private `FONTCONFIG_FILE`, and by Pillow.
  Nothing is installed system-wide.
- **Chrome:** install it with `poetry run plotly_get_chrome`, or point
  `BROWSER_PATH` at an existing Chrome binary. Set `RENDER_CHARTS=false` to skip the charts.
- **Brand assets:** `logo-horizontal.svg` and `brand-mark.svg` in
  `eth_defi/vault_report/assets` are copied from the frontend
  (`src/lib/assets`); re-copy them if the brand changes. The panel footers
  and hero images use the TradingStrategy.ai logo,
  `logo-horizontal-ai.svg`: the website logo with a `.ai` suffix built from the
  wordmark's own glyphs. `scripts/erc-4626/render-vault-report-logo.py`
  rebuilds it and its PNG renders for the Pillow-drawn footers and heroes;
  rerun it after re-copying `logo-horizontal.svg`. The BTC, ETH and US
  Treasury logos in `assets/benchmarks` come from the frontend's
  `src/lib/assets/logos/tokens`, as used by its vault comparison chart; the
  performance charts show them in the legend and at the benchmark line ends.
  Protocol logos come from `eth_defi/data/vaults/formatted_logos`.
- **Palettes:** eight fixed-order categorical colours, checked for colour vision
  deficiency on both theme surfaces; see `eth_defi.vault_report.theme`.

Chrome rasterisation is not bit-stable across Chrome versions or machines, so
image tests check sizes and pixel alpha rather than whole-image hashes.

### Using local pipeline data

Both commands can read input files directly from the vault pipeline data
directory. **Set both paths together** to bypass the production freshness
check. The directory is
`~/.tradingstrategy/vaults`, or `PIPELINE_DATA_DIR` when set; see
`eth_defi.vault.vaultdb.get_pipeline_data_dir()`. The script only reads these files:

```shell
TOP_VAULTS_JSON=~/.tradingstrategy/vaults/top_vaults_by_chain.json \
VAULT_PRICES_PARQUET=~/.tradingstrategy/vaults/cleaned-vault-prices-1h.parquet \
poetry run python scripts/erc-4626/generate-monthly-vault-report.py
```

### Benchmarks

Each vault is compared with the benchmark that matches its activity, following
the website's rules (`vault-price-benchmarks.ts` in the frontend):

| Vault | Benchmark |
|---|---|
| Perpetual futures DEX vaults (Hyperliquid, GRVT, Lighter, Hibachi, ApeX), GMX GLV and crypto GM pools | BTC and ETH; GM BTC or ETH pools only their own asset |
| Other volatile vaults: 3M volatility ≥ 25% or 3M drawdown ≤ −10% | BTC and ETH |
| Calm yield vaults: lending, credit and GMX stablecoin-only pools | US 3M T-bill |

The website compares every non-perp, non-GMX vault with the T-bill. The report
adds the activity rule, because a trading-like stablecoin vault is better judged
against the crypto market it trades. Both thresholds are in `ReportCriteria`.

## Report content

The section order, selection rules and editor input of each section are
described in [README-blog-post-outline.md](./README-blog-post-outline.md). In
short, the post has:

- the four latest podcast episodes in monthly editions, or the calendar year's episode links in annual editions;
- the annual *Best returns* chart and ranking table, with at least $100k TVL per vault, at the start of the chart sections after the prologue;
- the best-performing vaults: new vaults first in the monthly edition, then lending, real-world asset
  (RWA), perp DEX by return, perp DEX by Sharpe ratio and AMM pools, each with
  a performance chart and a table, then the best vaults on each chain and
  tokenised funds;
- yield by chain and protocol: dot plots for the 10 largest protocols by TVL, the 10
  highest-yielding protocols with at least $150k TVL and the 10 largest
  blockchains, against the T-bill. The high-yield protocol section also has a
  time series for the same protocols, with trailing share-price yields weighted
  by each completed week’s eligible TVL. The lines use 90-day returns for the
  monthly edition and 365-day returns for the annual edition. The report-date
  dot plot uses the export’s fee-adjusted yields when available. The history
  uses recorded share prices without an additional fee adjustment. A labelled
  triangle marks a peak above the plot’s range.
- a risk and return scatter of the yield and perp DEX vaults by strategy;
- vaults and tokenised funds TVL: stablecoin TVL by DeFi vault protocol and by
  blockchain and stablecoin NAV by tokenised fund over 12 months;
- last, inflows and outflows: the largest 30-day TVL changes in dollars, in
  the subsections *Inflows and outflows by vault* and *Inflows and outflows by
  blockchain*.

The post does not list the vaults the investability check excluded: they are
recorded in a dated Markdown file, see [Investability check](#investability-check).

The hero image shows the top 5 yield vaults with their curator, protocol and
chain, 90-day price sparklines and the return as a large number: 1200×630 as
the social image for link previews and a ready-made feature image the editor
can pick, and a 1080×1080 version for X, which shows blog links as square
cards. It leaves out vaults above 400% annualised
return, above 50% volatility or with a Dangerous or worse risk rating; the
performance charts, the average yield charts and the risk and return chart leave
out Dangerous or worse vaults as well, while the tables keep them. The image does not state these
filters; its footer shows only the minimum TVL and the data date.

All listings exclude blacklisted vaults, rated Blacklisted in the export or
given a bad flag in `eth_defi/vault/flag.py` since, and vaults whose data is
more than a week older than the report date. Performance charts draw the 90-day equity
curves, in percent, of the top vaults of each group by three-month return in one
chart with a shared axis labelled `Cumulative return`. Always annualise
headline return percentages in rankings, tables, chart legends, benchmark
end labels and social copy. For a legend based on the chart data, compound
daily prices over each line's span and apply the same >9,999% display cap
as the tables. The vaults
are chosen and ranked by the export's three-month return instead, so a legend
number can be lower than the one below it, e.g. for a vault younger than 90
days or one whose export metrics lag the price data. The legend
numbers are chart ranks, repeated as badges at the line ends. Days without a share price update are interpolated, so sparsely
updated vaults do not draw staircases. Vaults younger than 90
days start at 0% at launch. A single vault far
above the others is drawn off scale with a ▲ marker, and the axis switches to
a log scale when returns exceed 100%. The perp DEX Sharpe ratio chart draws the
90-day rolling Sharpe ratio on a scale starting at 0 instead, calculated from forward-filled daily prices
like the exported 3M Sharpe, so its latest values match the table.

### AMM pools

AMM pools, GMX GM and GLV pools and the Curve-based YieldBasis, are the vaults
with the `amm_pool_like` feature that the scanner sets. They earn trading fees
on pooled crypto, so their returns follow the price of the pooled assets. They get their own *AMM pools* section with at least $1M TVL
and are left out of every other ranking and chart by default, counted only in
the TVL summaries. Set `ReportCriteria.include_amm_pools` to rank them with
the other vaults. See
[README-blog-post-outline.md](./README-blog-post-outline.md#common-rules).

### Latest podcasts

The monthly edition lists the four latest episodes of the
[Trading Strategy podcast](https://tradingstrategy.ai/podcast) before the data
sections (`eth_defi.vault_report.podcasts`). Episodes are blog posts on Ghost,
selected like the website's podcast page: the latest published posts whose
title contains "episode". From each post the section takes:

- the title, linked to the blog post;
- the first paragraph, the episode's promotion text;
- the YouTube and Spotify links, without share-tracking parameters, each with
  the service's brand-coloured icon (`assets/podcast`, the website's footer
  icons rendered to PNG by `scripts/erc-4626/render-vault-report-logo.py`);
- the guest's logo, found from the post's link to the guest's curator or
  protocol page on the website, e.g. `/vaults/curators/yearn`.

Logos come from `eth_defi/data/vaults/formatted_logos` and are drawn on a dark
rounded tile, because many are white and would disappear in light newsletter
emails. The tiles are written to `podcasts/` in the bundle and uploaded to
Ghost with the charts. An episode post without a Spotify, YouTube or guest page
link logs a warning and is shown without it. The section is left out when the
Ghost Content API is not configured.

The annual edition lists every numbered episode published from 1 January
through the edition's data date. It includes Ghost titles beginning with
either *Episode #* or *Podcast #*. One comma-separated paragraph links each
episode number and name to its blog post.

### Centrifuge vaults

The report counts one Centrifuge vault per share token on each chain in
rankings and TVL totals. Centrifuge vaults that issue the same token can report
the same fund assets. Blacklisted routes are removed before selecting a route.

### Unidentified protocols

Generic ERC-4626 vaults, unknown and placeholder protocols form one "Other" pile
until their protocols are mapped, following the website's rule. Their data is
often broken, so they are counted only in TVL summaries (statistics, TVL by
protocol and by blockchain, inflows and outflows) and left out of every table and chart that
compares performance. See
[README-blog-post-outline.md](./README-blog-post-outline.md#unidentified-protocols).

### Tables

- Returns are annualised, net of fees when fee data is available and gross
  otherwise, without a marker. The export caps annualised returns at 10,000%, shown as `>9,999%`
  like on the website; ties are ranked by the absolute one-month return.
- Tables rank by the annualised one-month return, like the website. All charts
  use the steadier annualised three-month return instead, see
  [README-blog-post-outline.md](./README-blog-post-outline.md#common-rules).
- "3M history" uses the dedicated `sparkline-table-90d-{vault_id}.png` asset,
  a native 300 × 75 raster of the website's canonical 100 × 25 SVG. The uniform
  3× scale preserves its 1 px stroke as 3 px, step path, 90-day bounds, padding,
  colours and gradient. PNG survives newsletter email clients. The legacy
  square PNG must never be squeezed into a table: that compresses its stroke.
  Images keep `width="72" height="18"` and
  `style="width:72px;max-width:none;height:18px;vertical-align:middle"`.
  Availability checks request this exact table variant; missing assets leave
  empty cells, even if a legacy PNG or SVG exists.
- "TVL" is the current TVL, e.g. `$275k` or `$1.2M`; the CSV files keep the
  exact current and peak values.
- Tables have no risk rating column. The technical risk rating is used only to
  leave Dangerous or worse vaults out of the charts.

The thresholds live in `eth_defi.vault_report.sections.ReportCriteria`.

### Checking table images

Deploy the updated sparkline exporter and let its renderer version invalidate
previous completions before generating the next report. Every vault must have
its SVG, square PNG and table PNG published successfully; a partial upload
retains its previous completion and retries after the normal backoff. Existing
square PNG and SVG URLs keep their consumers. CairoSVG is included in the
`data` extra; the scanner image installs its native `libcairo2` dependency.

Generate a complete local bundle with `GHOST_DRAFT=false`, then run this
read-only integration check against the real public CDN:

```shell
source .local-test.env && REPORT_DIR=/tmp/vault-report MAX_WORKERS=8 \
    poetry run python scripts/erc-4626/check-report-sparklines.py
```

It checks both `post.html` and `preview.html`, the exact variant and 72 × 18
markup, and downloads and decodes every unique PNG at 300 × 75. HTTP 200 is
insufficient evidence of the right asset. An empty set fails the check.

Before publishing, inspect the bundle preview and generated HTML in the
frontend from master, using a local fixture for an unpublished draft. At 1440,
768 and 390 px in both colour modes, scroll through every table and wait for
image decoding. Confirm PNG `currentSrc`, 4:1 natural dimensions, 72 × 18
rendered boxes, no failed image requests and no page overflow; wide tables
scroll within their wrappers. Compare normal, short/sparse and constant-price
vaults against the same live `/vaults` SVGs, both at equal displayed sizes and
in their usual layouts. Save desktop/mobile and comparison screenshots and
check regular performance charts keep their intrinsic proportions and labels.
Finally send a Ghost test newsletter and inspect the received message in Gmail
and another target client. Record web and received-email checks separately.

## Investability check

Some top-ranking vaults are not investable in practice: a Morpho vault lending
against a token with no market, or a pool whose depositors cannot withdraw.
Deciding this takes research outside the data we collect, such as block
explorers, DexScreener, protocol forums and X, so an LLM agent does it with the
[check-top-list-vaults skill](../../.claude/skills/check-top-list-vaults/SKILL.md).

Version 1 covers:

| Protocol | Checks |
|---|---|
| Morpho | suspicious collateral or positions; no exit liquidity |
| Euler | suspicious collateral or positions; no exit liquidity |
| 40acres | no exit liquidity |

The check will be extended to other protocols by adding a row to
`vault_checks.CHECK_SCOPE`, a probe to `vault_probes.py` and a section to the
skill. Vaults of other protocols pass through unchecked.

### How it runs

`eth_defi.vault_report.vault_checks.run_vault_checks()` runs before the report
is rendered:

1. It collects every ranked list the report would publish (the tables, the
   performance charts, the per-chain chart and the hero image) with the real
   selectors, 50% deeper than they are shown, so excluded vaults can be
   replaced. The largest vaults of the average yield charts are prescreened
   too.
2. `vault_probes.fetch_candidate_facts()` reads the in-scope vaults onchain:
   Morpho withdraw-queue markets and their collateral, Euler Earn strategies
   and EVK collateral, 40acres free liquidity, DEX liquidity of the collateral
   from DexScreener, and the last 30 days of liquidity from the price Parquet.
   It raises deterministic signals, which are triggers for research, not
   verdicts.
3. The agent CLI runs unattended with the skill, the candidates and the facts,
   and writes a decisions file: `exclude`, `keep` or `uncertain` for every
   candidate, with evidence. The pipeline validates the file and aborts on a
   missing, stale or malformed one.
4. If exclusions make the lists shorter than shown, the next vaults are
   checked in another round, up to three rounds
   (`ReportCriteria.check_max_rounds`). If in-scope vaults in the top lists
   are still unchecked after the last round, the report stops with an error
   rather than show them; the finished rounds' decisions are reused on the
   rerun.
5. Excluded vaults leave every ranking, chart and the hero
   image, and the inflows and outflows. They are not listed in the post but in
   a dated Markdown file, `{date}-excluded-vaults.md`, written to
   `eth_defi/vault_report/excluded-vaults/` in the repository
   (`EXCLUDED_VAULTS_DIR`) and to the bundle, with the undecided vaults and a
   summary of the run; commit it with the report's pull request and post it as
   a PR comment. They stay in the TVL totals, which report where
   money is, not where to invest. `uncertain` vaults stay in the report and are listed in
   the log and the excluded vaults file, and the agent records each of them in `flag.py` with
   `VaultFlag.review_needed`, see [Vaults under review](#vaults-under-review).

The check files go to the report bundle: `vault-check-candidates-N.json`,
`vault-check-facts-N.json`, `vault-check-decisions-N.json` and the agent
transcript `vault-check-agent-N.jsonl`. A rerun on the same data reuses the
decisions instead of running the agent again. Each decisions file is tied to
its candidate lists by a digest, so a rerun after the downloads have refreshed,
one day later, usually needs the agent again.

The agent runs without a sandbox, because it needs web search, X and the
repository's RPC scripts. It is told to only read, and to write only the
decisions file and `eth_defi/vault/flag.py`. The September 2026 runs took
26–32 minutes over three rounds with the Claude CLI on its default model,
Opus 5.5; the check now runs on Sonnet 5.5, see *Agent CLIs*.

The agent is not deterministic. Two runs on 2026-09-26, on data a few hours
apart, agreed on the clear cases (King RSS, the 40acres pools, the Stream and
Elixir bad-debt pools) but not on every borderline vault: a vault lending
against its curator's own token was excluded by one run and left `uncertain`
by the other. Two runs on 2026-09-30, one on Opus 5.5 and one on Sonnet 5.5,
disagreed on 15 of the vaults both checked. Check the `uncertain` and
borderline decisions each month.

### Vaults under review

`VaultFlag.review_needed` marks a vault we are unsure about. It is **not** a
bad flag: the vault stays on the website, in the exports and in the report,
and its public note says it is under review. Its comment block in `flag.py`
records each run's decision, date and model, what conflicts, and what a
reviewer should check. The agent adds one for every `uncertain` vault, or adds
its finding to an existing entry; the pipeline warns about `uncertain` vaults
without an entry. The first entries, from the two 2026-09-30 runs, cover the
vaults either run left `uncertain` and those the runs decided differently.

Resolve an entry by replacing the flag with a bad flag, with the evidence in
its comment, or by removing the entry once the vault is cleared.

### Agent CLIs

The Claude CLI, the default, runs Sonnet 5.5 (`claude-sonnet-5-5`) with
medium thinking effort:

```shell
claude -p "<prompt>" --model claude-sonnet-5-5 --effort medium \
    --permission-mode dontAsk \
    --allowedTools "Bash,Read,Write,Edit,Grep,Glob,WebSearch,WebFetch" \
    --output-format stream-json --verbose --no-session-persistence
```

This is important: a run makes up to three rounds that each research dozens
of vaults with web searches, onchain reads and sub-agents, so it consumes a lot
of LLM tokens. Opus with high effort, the CLI default, costs several times more
for no better decisions here, and we do not want to overspend. The model and
effort are `CLAUDE_CHECK_MODEL` and `CLAUDE_CHECK_EFFORT` in
`vault_checks.py`; `VAULT_CHECK_MODEL` and `VAULT_CHECK_EFFORT` override them
for one run. The model id is pinned rather than the `sonnet` alias, so a CLI
update cannot change the cost silently.

The Codex CLI:

```shell
codex --search exec --json --ephemeral --sandbox danger-full-access [-m gpt-6-sol] "<prompt>"
```

The Claude CLI bills `ANTHROPIC_API_KEY` when it is set, ahead of the
claude.ai login. If `.local-test.env` exports an API key without credit, the
agent stops with "Credit balance is too low": run the report with
`unset ANTHROPIC_API_KEY` after sourcing the environment to use the login.

The Claude CLI in print mode stops waiting for the agent's background
sub-agents after 600 seconds and exits, even when the decisions are not yet
written. The runner sets `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` so it waits
for them; the round timeout still bounds the run.

`vault_checks.build_agent_command()` builds both commands, with stdin closed
and the JSONL stream written to the transcript. Read
`.claude/docs/agent-tricks-and-troubleshooting.md` before changing them.

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `VAULT_CHECK_AGENT` | `none` | `claude`, `codex`, `reuse` (only reuse saved decisions) or `none` (no check) |
| `VAULT_CHECK_MODEL` | `claude-sonnet-5-5` for Claude, CLI default for Codex | Model for the agent, e.g. `gpt-6-sol` for Codex |
| `VAULT_CHECK_EFFORT` | `medium` | Claude CLI thinking effort: `low`, `medium`, `high`, `xhigh` or `max`; mind the token cost |
| `VAULT_CHECK_DECISIONS` | | Comma-separated bundle directories whose decisions files can be reused |
| `VAULT_CHECK_OVERRIDES` | | Path to a JSON file with a list of editor decision records that replace the agent's |
| `VAULT_CHECK_TIMEOUT` | `60` | Agent timeout per round, in minutes |
| `MAX_WORKERS` | `8` | Parallel onchain probes |

Without the check, the script logs a warning saying the top lists were
not checked.

To check the lists without rendering the report, use the same local paths or
private R2 configuration and `CACHE_DIR` as the report. The second command
probes a single vault.

```shell
source .local-test.env && VAULT_CHECK_AGENT=claude \
    poetry run python scripts/erc-4626/check-top-list-vaults.py

source .local-test.env && VAULT_ID=8453-0xf80c0529bd94c773844e459853cd91b9263dd525 PROTOCOL_SLUG=morpho \
    poetry run python scripts/erc-4626/probe-vault-positions.py
```

### Blacklisting

When the agent finds a likely scam, or a vault whose positions cannot be
valued or exited by construction, it adds a `VAULT_FLAGS_AND_NOTES` entry to
`eth_defi/vault/flag.py`, with confidence high. The skill suggests
`malicious`, `misleading_valuation`, `illiquid` or `controversial`; the pipeline
accepts any flag in `eth_defi.vault.flag.BAD_FLAGS`, e.g.
`depegged_denomination_token` for a vault denominated in a collapsed stablecoin.
That hides the vault on the website and in the data exports too. Merely illiquid
vaults, such as 40acres pools, are excluded from the report but not
blacklisted.

The agent never commits. The script prints the `flag.py` diff: review it,
then commit it in a pull request of its own.

### Review workflow

1. Read the dated `excluded-vaults` Markdown file and the check's summary in
   the script log.
2. Check the evidence of any surprising decision in
   `vault-check-decisions-N.json`.
3. To overrule the agent, write an overrides file and rerun on the same data
   with `VAULT_CHECK_AGENT=reuse`, `VAULT_CHECK_OVERRIDES` pointing to the file
   and, unless the rerun writes to the same bundle, `VAULT_CHECK_DECISIONS`
   pointing to the bundle with the decisions:

   ```json
   [{"vault_id": "8453-0x...", "decision": "keep", "reason": "Collateral has a primary-market NAV"}]
   ```

## Editor workflow

1. Run the script in the last week of the month.
2. Open the draft in Ghost Admin using the editor link the script prints.
3. Add the feature image in the post settings; `hero.png` in the bundle is a
   ready-made option.
4. Rename and fill the empty *News item 1* and *News item 2* subsections, or
   remove unused ones before publishing. Write the other editorial parts:
   a one or two sentence highlight after the opening paragraph, the new
   integrations under the *Report content updates* opening sentence
   (changelog candidates are in `report.json`, `changelog_entries`; the figures
   are generated), and, where useful, comments on the top vaults, the yields,
   the TVL trends and the largest inflows and outflows.
5. Review the investability check, see [Review workflow](#review-workflow),
   and commit any `flag.py` blacklist and `review_needed` entries separately.
6. Review the tables. Unusual entries, such as capped `>9,999%` returns or
   leveraged tokens, deserve a comment or a vault note.
7. Publish, then share the post. Attach `hero-square.png` when posting on X.

## Tests

Run the offline newsletter suite with synthetic data.

```shell
source .local-test.env && poetry run pytest tests/vault_report/test_vault_report.py tests/vault_report/test_report_data.py
```

The tests cover ranking, chart rendering, drafts and the daily production cache.
Local fixtures exercise the Treasury archive fallback, paginated Coinbase
candles and chain logo caching.

The live tests require credentials. To read the private R2 inputs and Ghost
Content API without writing to Ghost, run

```shell
source .local-test.env && poetry run pytest tests/vault_report/test_vault_report_live.py -k 'not test_ghost_admin_api_draft'
```

The R2 test downloads both production inputs into a temporary directory.
The Content API tests read a previous report and the latest podcast episodes.
The separate `test_ghost_admin_api_draft` test uploads a 64×64 pixel image,
creates a draft and deletes the draft. The image stays in the media library.
