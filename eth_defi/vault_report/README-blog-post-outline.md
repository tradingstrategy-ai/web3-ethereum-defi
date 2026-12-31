# Monthly vault report: blog post outline

This file describes the structure of the monthly "The best-performing stablecoin
vaults" post on the [Trading Strategy blog](https://tradingstrategy.ai/blog). It
covers what each section shows, how its vaults are selected and what the editor
adds. The pipeline that generates the post is described in
[README-vault-report.md](./README-vault-report.md). The section order lives in
`eth_defi.vault_report.post.SECTION_TEMPLATES`, and the thresholds in
`eth_defi.vault_report.sections.ReportCriteria`.

## Post metadata

| Field | Value |
|---|---|
| Title | The best-performing stablecoin vaults, {Month YYYY} |
| Slug | `the-best-performing-stablecoin-vaults-{month}-{yyyy}` |
| Excerpt | The best stablecoin yield in DeFi, {Month YYYY} report. |
| Search title | Best stablecoin yields, {Month YYYY} |
| Search description | Compare {Month YYYY} stablecoin yields across DeFi vaults, with rankings, risk and total value locked. |
| Feature image | Left empty for the editor. The bundle's `hero.png` is a ready-made option, 1200×630: the top 5 stablecoin yield vaults with their curator, protocol and chain, and 90-day sparklines, excluding Dangerous or worse risk ratings, returns above 400%, volatility above 50% and vaults the investability check excluded |
| Social image for X | `hero-square.png`, 1080×1080, attached by hand when posting |

## Vault groups

Every stablecoin vault belongs to one group (`classify_vault()`):

| Group | Rule |
|---|---|
| AMM pool | The `amm_pool_like` vault feature (`ERC4626Feature.amm_pool_like`), which the scanner sets for GMX GM and GLV pools and the Curve-based YieldBasis LTs. Strategy tags are not used: vaults tagged `amm`, such as Gains Network gTrade and KiloEx, stay in their other groups |
| Perpetual futures DEX | Flagged `perp_dex_trading_vault`: Hyperliquid, GRVT, Lighter, Hibachi, ApeX |
| Tokenised fund | Flagged `tokenised_fund`: money market, treasury and credit funds such as BlackRock BUIDL |
| Real-world assets (RWA) | An RWA strategy tag (`RWA_STRATEGY_TAGS`: `rwa`, `rwa_credit`, `rwa_lending`, `rwa_royalties`, `inventory_financing`), e.g. private credit, trade finance and royalty vaults. RWA lending vaults count as RWA, not lending |
| Lending | A lending strategy tag, or a known lending protocol (`LENDING_PROTOCOL_SLUGS`: Aave, Morpho, Euler, Fluid, Spark, Silo, Llama Lend, Curvance and others). Lagoon vaults require `lending` or `lending_optimisation` because looping can finance other strategies. |
| Other | Everything else: yield aggregators, trading vaults and synthetic dollar vaults. No section of its own |

The long/short ranking uses the long/short portfolio strategy tag and can
overlap the groups above. Each vault keeps its existing group for the other
rankings and follows that group’s activity requirement.

## Unidentified protocols

Vaults whose protocol has not been mapped yet form one **Other** pile, never a
protocol of their own. This covers:

- generic ERC-4626 vaults (`erc-4626`)
- unknown and placeholder protocols (`unknown`, `protocol-not-yet-identified`, `unknown-erc-7450`)
- empty protocol names, "Unknown", "Unknown vault protocol" and `<…>` placeholder names

The rule is `is_identified_protocol()` in `eth_defi.vault_report.sections`, the
same as the website's `isUnknownVaultProtocol()` in the frontend
(`src/lib/top-vaults/helpers.ts`).

**These vaults are counted only in TVL summaries, never in performance
comparisons,** because their data is often broken: generic wrappers, lending
pool receipts and tokens with unusual share accounting produce capped returns,
one-day price jumps and similar artefacts. `select_comparable_vaults()` removes
them before any return is compared.

| Section | Unidentified protocol vaults |
|---|---|
| Report statistics (vault count, combined TVL) | Included in the vault count and TVL; not counted as vault protocols |
| Stablecoin TVL by DeFi vault protocol | Included, summed into Other with the protocols outside the top 7 |
| Stablecoin TVL by blockchain | Included, under their blockchain |
| Inflows and outflows | Included |
| Yield by chain and protocol | Left out |
| All best-performing tables and their performance charts | Left out |
| Best-performing new vaults, per-chain table, risk and return, hero image | Left out |

The *Other* vault group, see [Vault groups](#vault-groups), is not the Other
protocol pile: it holds vaults with an identified protocol that are not
lending, RWA, perp DEX, AMM or tokenised fund vaults, for example yield
aggregators. It has no section of its own; its vaults appear in the new
vaults, per-chain, yield by chain and protocol, and risk and return sections.

When a protocol is mapped in the vault metadata, its vaults leave the Other
pile automatically. No report change is needed.

## Common rules

- **Return percentages:** Always annualise the percentages in rankings, tables, chart legends, benchmark end labels and social copy. Use each vault's observed span within the comparison window. Label historical equity curves `Cumulative return` so their growth paths stay distinct from the annualised values.

- **AMM pools:** their returns include the price moves of the pooled assets, so by default they are ranked only in their own *AMM pools* section, with at least $1M TVL (`ReportCriteria.amm_min_tvl`). They are left out of the average yields, the new vaults, the per-chain table, risk and return and the hero image, and counted only in the TVL summaries. `ReportCriteria.include_amm_pools` puts them back in the other rankings.

- **Charts and risk:** charts get shared without the tables around them, so the hero image, the performance charts, the average yield charts and the risk and return chart leave out vaults rated Dangerous or worse (`ReportCriteria.chart_min_excluded_risk`). The tables keep them. Tables have no risk rating column. A performance chart then shows the next vaults instead.
- **No repeated text:** the notes above a chart only add what its title, subtitle and axes do not already say.

- **Investability check:** an agent checks the vaults the rankings would show, see [README-vault-report.md](./README-vault-report.md#investability-check). Vaults that are not investable in practice, such as Morpho or Euler vaults with suspicious collateral or vaults without exit liquidity, are left out of every ranking, chart, the hero image and the inflows and outflows, and the next vaults move up. The TVL totals keep them. Version 1 covers Morpho, Euler and 40acres; more protocols will follow.

- **Eligibility:** blacklisted vaults, rated Blacklisted in the export or given a bad flag in `eth_defi/vault/flag.py` since, and vaults whose data is more than a week older than the report date are left out of every section. Vaults without an identified protocol are left out of every performance comparison, see [Unidentified protocols](#unidentified-protocols).
- **Ranking metric:** tables rank "by return" on the annualised one-month return (1M CAGR), net of fees when fee data exists and gross otherwise, like the website, shown without a net or gross marker. "By Sharpe" is the three-month Sharpe ratio.
- **Chart metric:** all charts use the steadier annualised three-month return (`sections.CHART_RETURN`): the average yield dot plots, the hero image and the choice of vaults in the performance charts, which show the top 8 of each group by three-month return rather than the top of the table. Their legend numbers are chart ranks. The Sharpe ratio chart ranks by three-month Sharpe ratio.
- **Table thresholds:** at least $100k TVL. Lending and RWA vaults, and new vaults, also need at least 10 deposit and redemption events. Tables list the top 20.
- **Performance charts:** 90-day equity curves, in percent, of the top 8 vaults of the group by three-month return, all in one chart with a shared axis so they can be compared directly. The chart subtitle states the minimum TVL and that the legend returns are annualised; the legend shows the numbers only, without "ann." or a start date. The Sharpe ratio section draws the 90-day rolling Sharpe ratio instead of equity, calculated like the table's 3M Sharpe, so the latest values match the table. The legend return is computed from the chart's daily prices over each line's span, so it can differ from the export's three-month return that chooses and ranks the vaults. Legend numbers are chart ranks; each legend entry shows the vault's curator, protocol and chain with their icons under the name. The benchmarks used by at least half of the vaults are drawn in grey: the US 3M T-bill for calm yield vaults, BTC and ETH for perp DEX and volatile vaults. A single vault far above the others is drawn off scale, and returns above 100% switch the axis to a log scale.

## Outline

Every data section and subsection opens with an introduction paragraph that explains what it shows and links to the matching live page or glossary entry on tradingstrategy.ai. *Next steps*, copied from the previous post, is the call to action at the end.

| # | Heading | Content | Editor input |
|---|---|---|---|
| — | *Intro paragraph* | One generated sentence | The month's highlight |
| — | *Table of contents* | `<div id="table-of-contents"></div>` in an HTML card, filled by the Ghost theme from the headings, as in the earlier posts | — |
| 1 | About the report | Copied from the previous post, without empty paragraphs | — |
| 2 | Report content updates | Data statistics with the figures in bold: chains, protocols, vault count, TVL; dataset subscription link after the statistics | The new integrations, under the opening sentence; changelog candidates are in `report.json` |
| 3 | DeFi vault community news, {Month} | Introduction and two empty `h3` subsections: *News item 1* and *News item 2* | Rename and fill the news subsections, or remove unused ones, before publishing |
| 3b | Podcasts | Monthly editions feature the four latest episodes with logos, promotion text and listening links. Annual editions link every published episode from the edition's calendar year in one comma-separated paragraph | — |
| 4 | The best-performing vaults | Section notes on the table ranking and format only: no introduction and no T-bill caption | Comment on the top vaults |
| 4.1 | ↳ Best returns | Annual edition only. One-year return chart and ranking table for vaults with at least $100k TVL | Comment on the leading vaults |
| 4.1 | ↳ New vaults | Monthly edition only. Performance chart of the top 8 of the table, each line from the vault's launch, and table: launched in the last 60 days, at least $15k TVL. The chart subtitle states these rules, so the section has no notes | — |
| 4.2 | ↳ Lending vaults | Performance chart and table, **by return** | — |
| 4.3 | ↳ Real-world asset (RWA) vaults | Performance chart and table, **by return** | — |
| 4.4 | ↳ Perpetual futures DEX vaults by return | Performance chart against BTC and ETH, and table, **by return** | — |
| 4.5 | ↳ Perpetual futures DEX vaults by Sharpe ratio | 90-day rolling Sharpe ratio chart against BTC and ETH, and table, **by 3M Sharpe** | — |
| 4.6 | ↳ Long/short vaults | Performance chart and table of vaults tagged as long/short portfolios | — |
| 4.6b | ↳ Long/short vaults by Sharpe ratio | Rolling Sharpe ratio chart of tagged long/short portfolios. Use 90 days for the monthly edition and 365 days for the annual edition | — |
| 4.7 | ↳ AMM pools | Performance chart and table, **by return**, at least **$1M TVL** | — |
| 4.8 | ↳ Vaults on each chain | Chart of the two best vaults and the runners-up on each chain, 3M return on a log scale; table of the top 3 per chain with at least $100k TVL | — |
| 4.9 | ↳ Tokenised funds | Performance chart and table, by return | — |
| 5 | Yield by chain and protocol | How to read the dot plots | — |
| 5.1 | ↳ Yield by protocol, high TVL | Dot plot of the **10 largest identified protocols by TVL**, each with at least $1M TVL | — |
| 5.2 | ↳ Yield by protocol, high yield | Dot plot of the **10 highest-yielding identified protocols** among those with at least $150k in qualifying TVL. A line chart follows the same protocols over the edition window. Each point weights trailing share-price yields by that week’s average qualifying TVL | Where the yield comes from |
| 5.3 | ↳ Yield by blockchain | Dot plot of the **10 largest blockchains by TVL** | Comment |
| 6 | Risk and return | Chart titled *Volatility risk and return of stablecoin vaults*: a bubble scatter of 3M volatility against 3M return for the yield vaults and the perp DEX vaults, coloured by strategy, with all perp DEX vaults as one *Perpetual futures* category. Vaults are not labelled. The log-scale x axis runs from 0.01% to twice the 98th percentile volatility, at least 1% and at most 100%; the y axis runs from the 1st percentile return, floored at −15%, to 1.1× the 99th percentile return, at least three times the T-bill and 10% and at most `ReportCriteria.scatter_max_return`. Outliers beyond the axes are left out, without an off-scale marker; vaults with no share price movement are left out | — |
| 7 | Vaults and tokenised funds TVL | — | — |
| 7.1 | ↳ Stablecoin TVL by DeFi vault protocol | Stacked weekly TVL over 12 months, the 7 largest protocols and Other; tokenised funds excluded | Comment on the trend |
| 7.2 | ↳ Stablecoin TVL by blockchain | Stacked weekly TVL over 12 months of the same DeFi vaults, the 7 largest blockchains and Other; tokenised funds excluded | Comment on the trend |
| 7.3 | ↳ Stablecoin NAV by tokenised fund | Stacked weekly NAV over 12 months, the 7 largest funds and Other; a fund on several chains under one name counts once | Comment on the trend |
| 8 | Inflows and outflows | Introduction only | Explain the largest moves |
| 8.1 | ↳ Inflows and outflows by vault | The **10 largest vault TVL increases and decreases over 30 days**, in dollars. A single change more than three times the next is drawn off scale | — |
| 8.2 | ↳ Inflows and outflows by blockchain | The same by blockchain: the net change of all vaults on each chain | — |
| 9 | Partners | Each partner by organisation name with a link, from `PARTNERS` in `post.py` | Update `PARTNERS` when the partners change |
| 10 | Next steps | Copied from the previous post | — |

The average yield charts (sections 5.1 to 5.3) show:
- each vault as a small dot and the TVL-weighted average as a large dot;
- the US 3M T-bill as a dashed line;
- a right-hand column with the average and the TVL.

Outliers above 400% annualised return or 50% annualised volatility are left out of the averages. The x axis reaches the 90th percentile vault but at most twice the highest average; vault dots beyond it are not drawn but still count in the averages.

## Writing rules

Editorial decisions made while building the report. The generator follows
them; keep them when changing the templates in `post.py` or the notes in
`report.make_criteria_notes()`, and ask before breaking one.

**Structure**

- Opening paragraph, then the Ghost table of contents card.
- The post has no editor callouts ("post-it" boxes). What the editor writes
  is listed in the *Editor input* column above and in the editor workflow of
  `README-vault-report.md`.
- The draft's community-news section includes two empty `h3` subsections,
  *News item 1* and *News item 2*, after its introduction. Their bodies are
  empty, with no instructions or copied news. The editor renames and fills
  them, or removes unused ones, before publishing.
- *About the report*, *Report content updates*, *DeFi vault community news*
  and the podcast section come before the data sections. *About the report*
  and *Next steps*, the call to action, are copied from the previous post.
  *Partners* names each partner by organisation, never by X handle, with a
  link; the list is `PARTNERS` in `post.py`.
- Data sections in this order: *The best-performing vaults*, *Yield by chain and protocol*,
  *Risk and return*, *Vaults and tokenised funds TVL*, *Inflows and outflows*. See the outline table
  for their subsections.
- *Best returns*, *New vaults*, *Vaults on each chain* and *Tokenised funds* are subsections
  of *The best-performing vaults*, named like the other subsections (no
  "The best-performing …" prefix). *New vaults* is the first subsection of
  the monthly edition. The annual edition's first chart section after the
  prologue is *Best returns*, a chart and table ranked by CAGR
  with at least $100k TVL. The section and chart link to the main vault
  rankings at `/vaults`. *Vaults on each chain* and *Tokenised funds* come
  after the vault groups.
- There is no *Other vaults* section.
- *Yield by chain and protocol* holds *Yield by protocol, high TVL*, *Yield by protocol,
  high yield* and *Yield by blockchain*, in that order.
- *Vaults and tokenised funds TVL* holds the TVL by protocol, TVL by
  blockchain and NAV by tokenised fund charts.
- *Inflows and outflows* is the last data section, with the subsections
  *Inflows and outflows by vault* and *Inflows and outflows by blockchain*,
  one chart each.
- A data grouping heading appears only when one of its subsections has content.
- The post never lists the excluded vaults. They go to a dated Markdown file
  in `eth_defi/vault_report/excluded-vaults/`, committed with the report's
  pull request and posted as a PR comment.

**Text**

- A one-year edition is labelled by its publication month and states the
  trailing 365-day lookback in the opening. Vaults in the review need at least
  180 days of observed price history. Rank by compound annual growth rate
  (CAGR), net of known fees, over the available observations in the window.
  Equity curves show cumulative returns. Legends show the ranking CAGR and
  the annualised benchmark return.
  The Sharpe charts and tables use the available portion of the one-year window.
  Compare annual returns with the annualised return of rolling US
  three-month Treasury bills over the same window.

- The opening describes the best-performing DeFi vaults across blockchains
  and decentralised exchanges for the report month and links to
  [live stablecoin yields](https://tradingstrategy.ai/vaults/stablecoins).
  Link the first relevant mention of an asset or protocol to its listing.
  For example, the lending introduction links to the USDC and Morpho listings,
  and the perpetual futures introduction links to the Hyperliquid listing.
  Use anchor text that names the destination. For an individual vault such as
  Hyperliquidity Provider (HLP), copy the URL from the current vault page.
  Use plain listing URLs with the default page and sort order.
- *About the report*
  describes vaults as smart contracts that let users deposit funds and execute
  a predefined strategy with investors' money.
- *Tokenised funds* explains that vaults and funds use the same smart contract
  technology with whitelisting; the report treats projects as tokenised funds
  when there is evidence they have declared themselves as such. Its definition
  says "if we find evidence that it has self-declared as a tokenised fund".
- *Yield by chain and protocol* opens with the market competition between
  blockchains and protocols, comparing returns as well as TVL, then explains
  the dots and the Treasury bill benchmark in a separate paragraph.
- The podcast table uses `class="podcast-episodes"` and
  `aria-label="Latest podcast episodes"`. Promotion paragraphs use
  `podcast-episode-description` and listening links sit inside a
  `podcast-episode-links` div. Use these stylesheet hooks instead of inline
  styles, line breaks and separators for the podcast layout.
- The podcast introduction describes interviews with onchain strategy
  researchers, quants and vault curators, without promotional superlatives.
- Every section and subsection opens with an introduction paragraph linking
  to the matching tradingstrategy.ai page or glossary entry, except the two
  empty news subsections and *The best-performing vaults*. The latter has no
  introduction or T-bill caption and goes straight to its subsections.
- *Report content updates* links to the most recent earlier published edition
  by report month, when available. The generated figures stay; the editor writes the
  new integrations under the opening sentence. The changelog candidates go
  to `report.json`, not into the post.
- After the statistics, include a permanent paragraph offering access to the
  report's datasets through the *Pro vault data subscription*, linked to
  `https://tradingstrategy.ai/pricing`.
- Statistics are plain counts: "29 blockchains and 116 vault protocols",
  "5,647 stablecoin-denominated vaults, of which 4,255 have up-to-date data",
  "Combined TVL of the vaults is $36.5B". No qualifiers such as "identified"
  or "not blacklisted", and no list of denomination stablecoins. Figures are
  in bold, as in the earlier posts.
- Only *The best-performing vaults* has section notes, three of them: the
  one-month ranking, the table TVL minimums and "View the live vault
  ranking". Every other section and subsection has none: its introduction,
  chart title, subtitle and legend say what readers need. No notes about
  unidentified protocols, AMM pools, outlier filters, blacklists or risk
  filters.
- Returns carry no net or gross marker: tables show the net return when fee
  data exists and the gross return otherwise.
- *Real-world asset (RWA) vaults* has a second introduction paragraph saying
  the category is new and may still contain misclassifications.
- Chart subtitles do not repeat the context: no "top 8", no "over 90 days",
  no "against benchmarks". The performance chart axis title is "Returns".
- Tables show only the current TVL, in a column headed "TVL", with `k`, `M`
  and `B` suffixes, e.g. `$275k` or `$1.2M`, never full digits. The sparkline
  column is headed "3M history".
- Table sparklines use the native 4:1 `sparkline-table-90d-{vault_id}.png`,
  rasterised from the website SVG at 300 × 75 and displayed at 72 × 18 with
  inline sizing. Never substitute the legacy square PNG or SVG in the post:
  the table PNG preserves the website geometry and works in newsletters.
  A missing table variant leaves an empty cell.
- Vault links go to `https://tradingstrategy.ai/vaults/…`, never the old
  `/trading-view/` paths, and table vault names link to the vault page.
- The perp DEX introduction describes the vaults as "discretionary,
  directional algorithmic or market making vaults" and does not explain the
  BTC and ETH benchmarks.
- UK English, sentence case headings, "onchain" without a hyphen.

**Charts**

- Start chart titles with the category and follow with the metric or ranking.
  Use *Lending vaults: best performance* for the lending chart. Use
  *performance* at most once in a title.
- Vaults are compared in one chart with a shared axis, never small multiples.
- Legends show the vault name in bold, the return, then the curator,
  protocol and chain with icons. Omit a chain label that repeats the protocol
  name. Use *Hyperliquid (core)* for the native chain and *Hyperliquid (EVM)*
  for its EVM chain wherever charts name the chain. For native Hyperliquid
  vaults, use *Hyperliquid (core)* in the protocol label. Each benchmark shows
  its logo, name and value on one row.
- The *Stablecoin vaults: risk and return* chart labels series by strategy
  category and groups perp DEX vaults under *Perpetual futures*.
- *Vaults on each chain* names the two best vaults on each chain.
- Inflows and outflows leave out blacklisted and excluded vaults.

**Publishing**

- The feature image is left empty for the editor; `hero.png` is an option.
- The script creates or replaces an unpublished Ghost draft and never
  publishes. It replaces a draft only when nobody has edited it since the
  pipeline wrote it, comparing the draft with its record of the last write;
  opening a draft in the editor re-saves it, which the comparison allows.

## Changes from the earlier outline

| Change | Reason |
|---|---|
| Correlation of returns removed | Hard to read, and little editorial value |
| Top movers replaced with inflows and outflows | Dollar TVL changes show where money moved. Rank moves were dominated by the gap between reports and by changes in the vault universe |
| Best-performing vaults split into lending, perp DEX by return, perp DEX by Sharpe and other | Each group has different risk and return, and a different benchmark |
| AMM pools ranked in their own subsection with at least $1M TVL | Their returns follow the prices of the pooled crypto assets |
| RWA vaults split from lending and other into their own subsection | Their risk is real-world borrowers and collateral, and readers look for them. The group depends on strategy tags, so untagged RWA vaults stay in lending or other until tagged |
| Best-performing large vaults folded into the split tables | The $100k threshold and the TVL column cover large vaults |
| Separate perp DEX section folded into 4.4 and 4.5 | Part of the split |
| Tokenised funds section added | Funds such as BlackRock BUIDL move the largest amounts, and readers compare them with DeFi yield |
| New vaults, vaults on each chain and tokenised funds made subsections of the best-performing vaults, new vaults first | All rankings sit under one heading with the same heading style |
| Yield by protocol added to *Yield by chain and protocol*; yield by blockchain limited to the 10 largest chains | Comparable overviews of the largest markets |
| TVL by protocol split into DeFi vault protocols and tokenised fund NAV | Tokenised funds are a separate market, and their share classes dominated the protocol chart |
| Low-volatility performance chart removed | Covered by the lending section |
| Performance small multiples replaced with one shared chart per section | Equity curves can only be compared on the same axis |
| Stablecoin TVL by blockchain added | The same money as the protocol chart, by where it lives |
| Best-performing vaults first, then yield by chain and protocol, risk and return, the TVL charts, and inflows and outflows last | Readers come for the rankings; the market overview follows |
| Best-performing introduction, T-bill caption, denomination list and chart-repeating section notes removed | Shorter post; the charts already say it |
| *Other vaults* section removed; new vaults first; tables show current TVL only, as `$1.2M` | A shorter, more readable post |
| Latest podcasts added before the data sections | Promotes the podcast episodes to report readers |
| Excluded vaults listed in a dated Markdown file and a PR comment, not in the post | Editors and reviewers see which vaults were left out and why, and the repository keeps the record; the post stays on the rankings |

## Decisions to confirm

1. **"By CAGR" in tables means the annualised one-month return**, the metric the website ranks by; the charts use the three-month return. For perp DEX vaults, both often hit the export's 10,000% cap.
2. **Protocol yields have two charts:** the 10 largest protocols by TVL (at least $1M), and the 10 highest-yielding protocols with at least $150k TVL. Small protocols with a few vaults can top the high yield chart; its TVL column shows how much money earns that yield.
3. **TVL changes include returns as well as deposits and redemptions.** The export has estimated net flows (`flow_value`) for only about 1,100 of 5,500 vaults, so dollar TVL changes are used. Identical listings, with the same name, chain and TVL change, are counted once, but separate share classes of one fund, such as the Janus Henderson Anemoy classes on Centrifuge, each appear.
4. **The lending and RWA classifications depend on strategy tags**, which not every protocol adapter sets, so lending also uses a curated protocol list (`LENDING_PROTOCOL_SLUGS`). Untagged RWA vaults, such as AlphaGrowth Base RWA in September 2026, stay in lending or other until tagged with the `categorise-vault-strategy` skill.
5. **Kept from the earlier outline:** TVL by protocol, now split into DeFi vault protocols and tokenised funds and joined by TVL by blockchain, risk and return, and the per-chain table. Drop any of them to shorten the post.
