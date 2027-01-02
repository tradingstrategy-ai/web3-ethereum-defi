# 1.2

- feat: Index Infinite Trading’s Chamber vaults on five chains with optional manager descriptions and historical USD share prices (2027-01-02, [#1960](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1960)).
- feat: Chart 2026 Lighter vault returns after operator fees, and add the KIMCHI Capital curator with strategy tags and correct Candle Effect's website, X account and descriptions (2027-01-02).

- feat: Add Working USDC vault descriptions covering Goldstein LP rewards on Robinhood Chain (2027-01-01).

- feat: Refresh the 2026 Lagoon vault rankings and social draft with year-end prices and reviewed vault metadata (2027-01-01).

- fix: Show hidden, closed and paused Lagoon vaults with a warning instead of blacklisting them, keep paused and misreporting vaults out of rankings, and add a manual Lagoon rescan (2027-01-01, [#1954](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1954)).

- feat: Refresh descriptions for 49 Lagoon vaults, add the Etesia Research curator, credit 15 more vaults to their curators and stop crediting trading venues from Lagoon vault names (2027-01-01, [#1955](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1955)).

- fix: Retry Derive v3 vault requests after the wait Derive asks for when it reports its rate limit inside a successful HTTP response (2026-12-31).

- feat: Chart 2026 Lagoon stablecoin vault returns across all chains (2027-01-01, [#1953](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1953)).

- feat: Chart 2026 Euler and BNB Chain stablecoin vault returns, with a collateral and exit review that accepts less known collateral when it is well covered and redeemable (2026-12-30).

- feat: Chart 2026 IPOR stablecoin vault returns across all chains, for public vaults with at least $50k, counting returns from the point a vault first holds that amount (2026-12-30).

- feat: Chart 2026 Morpho stablecoin vault returns across all chains, leaving out vaults that failed an exit liquidity and risk review (2026-12-29).

- feat: Use D2 Finance catalogue names, refresh vault descriptions and discover HGB on HyperEVM (2026-12-28, [#1940](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1940)).

- feat: Chart 2026 Base stablecoin vault returns, counting listings of the same portfolio once, and generate HyperEVM and Base rankings with one script (2026-12-28).

- feat: Chart 2026 HyperEVM stablecoin vault returns and include qualifying vaults with closed deposit or redemption windows (2026-12-26).

- fix: Prepare fork-verified Safe migrations for legacy Lighter guards, require L1CoreMessaging for canonical Ethereum withdrawals and guard setup from block 26,370,475, and check published contract addresses daily (2026-12-25, [#1936](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1936)).

- feat: Chart 2026 Monad stablecoin vault returns and add an X template for annual chain rankings (2026-12-25).

- fix: Recognise Upshift batch payouts that emit no `WithdrawalProcessed` event, as Wildcat's wildUSD does, by finding the reference-token transfer to the receiver, and report an unrecognised payout separately from Hypersync lag (2026-12-24, [#1927](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1927)).

- feat: Rank eligible Arbitrum stablecoin vaults by annualised 2026 returns and chart their cumulative returns against US Treasury bills (2026-12-24).

- feat: Reduce vault scanner JSON-RPC requests by batching Euler and Polygon Enzyme Blue metadata, preserve fresh metadata across reclassification and recover rejected Ethereum Multicalls at the original block (2026-12-21, [#1910](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1910)).

- feat: Map the verified Bitwise and Dialectic Morpho vaults on Arc (2026-12-24, [#1598](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1598)).
- feat: Export the D2 half-epoch settlement estimate for backtesting (2026-12-24, [#1466](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1466)).
- feat: Export verified creator profit shares and known subscription fees from ApeX vault profiles (2026-12-24, [#1626](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1626)).
- feat: Compress hourly vault price files, the Hypercore permissions export and private vault backups while keeping the original pickle files available for downstream readers (2026-12-21, [#1909](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1909)).

- feat: Describe the Pallas Basis & Funding vault's strategy, venues, trading decisions and risks, classify it as an algorithmic, delta-neutral basis trade and arbitrage of prices and funding rates between perpetual futures venues with a 3x leveraged long/short portfolio, and add migration 143 to publish the text and strategy tags (2026-12-21, [#1908](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1908)).

- feat: Chart curators with at least $10,000 in stablecoin vault TVL, top-quartile vault returns by protocol and vault deployments alongside US mutual fund and ETF launches. Flag ABRC on Sonic and ASY on Avalanche as illiquid in migration 150 (2026-12-24, [#1902](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1902)).

- fix: Rate Pallas's technical risk as Severe instead of Dangerous, and correct its description to state that two of five signers control each Arbitrum vault's trading account (2026-12-15).

- feat: Add AlphaPrimer DeFi Autopilot vault protocol support on Arbitrum with fee reading, deposits and redemptions, descriptions and strategy tags (2026-12-15, [#1900](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1900)).

- feat: Add IPOR Fusion curator profiles and vault mappings, correct manager attribution and classify eight vault strategies (2026-12-14, [#1898](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1898)).

- fix: Attribute the Derive RWA Options MM vault to OrderX and the live Flippening.money vault to its existing curator profile, and classify both strategies (2026-12-14).

- feat: Improve vault report links and Ghost search metadata, add long/short and protocol yield charts, and support annual CAGR rankings for vaults with at least six months of price history (2026-12-14, [#1896](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1896)).

- fix: Classify the Pallas Basis & Funding and Alpha Factor vaults on Arbitrum, which showed as an unknown protocol without fees, report the shared Pallas performance-fee high-water mark, rate Pallas's technical risk as Dangerous, and add migration 133 to repair the stored rows (2026-12-11, [#1894](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1894)).

- fix: Replace upstream `orjson` with `fastsimdjson` for JSON-RPC reads and JSON output, and update the optional chart and exchange dependencies (2026-12-10).

- fix: State deposit refusals more precisely and document what each `DepositAcceptanceStatus` means: an Ember pause is `paused` rather than `closed`, a missing IPOR AccessManager role raises `WhitelistingRequired`, an IPOR delayed-execution rule and a Yearn deposit-limit module or hook reporting zero for the owner are `admission_rejected`, and Atoma and queued Ember refusals carry the raw amounts they compared (2026-12-10, [#1892](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1892)).

- feat: Check before any transaction whether a vault's deposit preflight and a guarded account's `validateCall()` would accept a deposit, share the deposit call assembly with executors, and have every deposit manager state its refusals as a typed `DepositAcceptance` (2026-12-10, [#1891](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1891)).

- feat: Warn automatically when the Fluid Lite USD vault's fUSDC withdrawal buffer falls below the capacity threshold (2026-12-10).

- chore: Remove the legacy Derive Chain open interest collector, its `scan-open-interest.py` script and tutorial notebook, v2 LightAccount wallet resolution, the unused Derive Chain constants and the unused v2 `api.lyra.finance` endpoint constants, after Derive retired the chain's public RPC with its v3 migration. `DeriveFundingRateDatabase` keeps funding rates only; existing `open_interest` tables are left untouched (2026-12-10).

- fix: Retry a transient eRPC "block not available" refusal on the next configured RPC provider instead of failing the chain's vault price scan, and apply the chain tip delay to routine numbered vault price scans, with a 20-block default on HyperEVM and Arbitrum One (2026-12-09, [#1885](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1885)).

- fix: Drop Python 3.10 support and fix DuckDB 2 connection errors in the block timestamp cache, Infinit history and Lighter daily scan (2026-12-09).

- feat: Add guarded Shift deposit and withdrawal requests and estimate gas for wrapped vault transactions (2026-12-07).

- fix: Mark Pear deposits and withdrawals as unsupported while the deployed transaction ABI remains unverified (2026-12-07).

- feat: Export complete native vault fee estimates with their source block and fee basis, and retain the last usable fee when a refresh cannot price the route (2026-12-07).

- feat: Reduce post-scanner X API usage with bounded profile refreshes and opt-in incremental Recent Search (2026-12-07).

- feat: Publish structured vault cost outcomes, apply the current TVL floor, and measure reviewed Ember queue and HyperEVM Lagoon routes (2026-12-07, [#1872](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1872)).

- feat: Classify Barker H1 as a 3x HYPE carry strategy and publish Basis trade as a Carry trade alias (2026-12-07).

- feat: List every supported vault protocol, integration, data source and chain with icons in the README and documentation landing page, and link each vault protocol documentation page to its Trading Strategy vault listing (2026-12-06).

- fix: Measure vault costs for a chain from its first successful scan instead of waiting for its lead discovery cache to expire, and log per chain whether a cost inventory was recorded (2026-12-06, [#1864](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1864)).

- chore: Remove the Xerberus integration after Xerberus discontinued its public REST API. Drops the `eth_defi.xerberus` module, the scanner step, the per-vault `xerberus` field and the `xerberus_protocols` and `xerberus_stats` keys from the vault JSON export (2026-12-06, [#1862](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1862)).

- feat: Extend vault cost simulations to supported EVM vaults, including Morpho V1 and V2, with reusable Anvil workers and chain-by-protocol smoke reports (2026-12-06, [#1860](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1860)).

- feat: Look up the current USD market price of native gas tokens on 34 EVM mainnets (2026-12-05).

- feat: Publish simulated vault entry and exit costs as the final stage of the all-chains vault scan (2026-12-05, [#1857](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1857)).

- feat: Classify FuturAI Labs - High Sharpe, Medium Volatility as a leveraged long-short Hyperliquid portfolio with daily rebalancing (2026-12-05, [#1856](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1856)).

- feat: Attribute BTC DCA - Regime Vault on Base to ark2042 in vault exports (2026-12-04, [#1853](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1853)).

- feat: Detect Ember vaults across EVM chains and restore catalogue data and early price history for seven reviewed deployments (2026-12-02, [#1845](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1845)).

- feat: Identify the curators of five Derive mainnet vaults in catalogue exports (2026-12-02, [#1843](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1843)).

- feat: Add reviewed strategy tags and descriptions for six Derive mainnet vaults (2026-12-02, [#1842](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1842)).

- feat: Export source-backed minimum deposits and exact raw amounts, including Hyperliquid and Lighter investor app minimums. Cache onchain reads for 30 days and refresh existing catalogue rows with migration 112 (2026-12-01, [#1841](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1841)).

- feat: Expose the minimum deposit through the vault deposit manager and vault JSON, with onchain support for Atoma (2026-12-01).

- feat: Add onchain settlement pricing for Shift DeFi Liquid USDC (2026-12-01).

- feat: Add grouped ERC-4626 registration on Lagoon guards and link vault calldata validation through ERC4626Lib (2026-12-01).

- feat: Measure Staked USDS withdrawal capacity on Ethereum and surface low liquidity through the shared catalogue warning (2026-11-27).

- feat: Publish a withdrawal notice and measure immediate USDC capacity for the Harvest 40 Acres vault on Base (2026-11-26).

- feat: Pin GMX to the v2.2.1 contracts and vendored ABIs, read Reader results by field name, decode v2.2.1 custom errors, refuse orders when the resolved ExchangeRouter is not whitelisted on the vault guard, and run GMX fork tests at a fixed post-deployment Arbitrum block (2026-11-17, [#1789](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1789)).

- fix: Install the sparkline PNG encoder and Pillow with core eth-defi so vault metadata loading works without the data extra (2026-11-24).

- feat: Reduce sparkline R2 requests for changed images, use 16 upload workers by default, and log upload wall time (2026-11-24).

- fix: Decode the Lagoon Safe trading module's Solidity version string when selecting its `performCall` signature (2026-11-24, [#1823](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1823)).

- feat: Export the performance-fee high-water mark scope for Pear and Lagoon, and correct Lagoon net returns to account for fees already reflected in its share price (2026-11-24, [#1823](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1823)).

- fix: Restore inline vault sparkline publishing, speed up square PNG downsampling and encoding, and reduce state writes (2026-11-23).

- feat: Publish vault sparklines in the background and skip chart preparation for unchanged vault inputs (2026-11-23).

- feat: Load an optional `../vault-rpc.env` at Docker Compose scanner startup while preserving exported shell overrides (2026-11-23, [#1811](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1811)).

- fix: Match ApeX replays at stored millisecond precision, preserve same-second EVM block observations and repair historical ApeX duplicates with migration 106 (2026-11-23).
- feat: Surface Morpho vault liquidity warnings through the withdrawal-capacity flag in vault JSON exports (2026-11-23).
- feat: Make the vault scanner skip unchanged native price merges and recalculate only affected vault histories by default (2026-11-23).

- feat: Complete σ-Labs curator attribution, descriptions and strategy tags for seven vaults, and add migrations to refresh metadata and backfill early hourly prices (2026-11-20).

- fix: Preserve reported protocol fee components in vault JSON exports when normalising fee metadata; complete Buoy fee fields and document HYPE request charges outside read-only analytics (2026-11-20, [#1801](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1801)).
- feat: Add read-only Buoy vault discovery, published onchain NAV provenance and optional descriptive metadata (2026-11-20, [#1801](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1801)).
- feat: Add HyperEVM Pear vault discovery, curator attribution and a one-off historical NAV import from Pear’s API. Capture point-in-time ERC-4626 valuations for Pear and Hyperdrive HYPED during HyperEVM price scans (2026-11-20).

- Add the Podcast available tag to 25 vault deployments covered in the first 16 Trading Strategy podcast episodes (2026-11-20).

- Add the Staff pick tag to 15 vaults selected by Trading Strategy staff across Hyperliquid, Lighter and GRVT (2026-11-20).

- feat: Review all 349 Lighter public pools, add strategy tags to 42 Core pools and refresh their persisted classifications with migration 092 (2026-11-19, [#1795](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1795)).

- feat: Tag nine more Hyperliquid long-short portfolios and classify HyperNeutral #1 and Quantitative Market Neutral Strategy in the diversified low-exposure long–short category. Tag five portfolios above 120% median gross exposure as leveraged and five below 120% as unlevered. Tag four vaults with a median rebalance gap of 22 to 26 hours as daily rebalance. Classify two leveraged portfolios in the 280%–320% median gross exposure band as 3x portfolios. Classify two leveraged portfolios in the 180%–220% median gross exposure band as 2x portfolios. Tag two vaults with a 61.5-hour median rebalance gap as two and half days rebalance. Assign algorithmic trading across all ten reviewed vaults. Migrations 083–091 refresh the persisted tags (2026-11-19, [#1794](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1794)).

- feat: Apply manual Lighter vault flags alongside description overrides and mark Robinhood LLP deposits closed (2026-11-17).

- Replace withdrawal-capacity ABI stubs with complete verified Sourcify/Etherscan interfaces and require per-folder source inventories (2026-11-16, [#1788](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1788)).

- Add a resumable single-chain manual withdrawal-capacity runner using normal scanner batches and isolated state, with published-catalogue JSON input and tabulated scheduling/warnings (2026-11-16, [#1788](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1788)).

- Refresh withdrawal capacity independently every 24 hours for vaults meeting the shared USD 10,000 denomination guideline and weekly otherwise, with matching export freshness; use the Percent float alias for thresholds at Python API boundaries (2026-11-16, [#1788](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1788)).
- Add block-pinned withdrawal capacity and pause warnings, Euler EVK coverage, and the USD 10,000 tiny-TVL warning to vault metadata exports, with a manual list scanner showing coloured warning and unknown states (2026-11-16, [#1788](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1788)).
- Measure Fluid native reserves separately from wrapped-token balances (2026-11-16, [#1788](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1788)).
- fix: Add Bitcoin-only trading to the +convexity Hyperliquid vault while retaining its existing strategy tags, with a targeted persisted-tag refresh in migration 080 (2026-11-16, [#1787](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1787)).

- feat: Record T3tris `DepositsSettled` events in the vault settlement database, so backtests can settle queued deposits at measured onchain settlements, and publish T3tris' average settlement interval as a non-binding `estimated_settlement` fallback with its weaknesses documented, refreshed by numbered migration 079 (2026-11-15, [#1784](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1784)).
- fix: Preserve synchronous guarded ERC-4626 redemption analysis without an async ticket and keep Guard fixtures compatible with added libraries and later interface versions (2026-11-15).

- feat: Add explicitly authorised Morpho V2 public liquidity recovery with fee-burn tickets and capped Guard validation. Reuse exact direct-redemption preflight and keep protocol evidence in request hooks (2026-11-15, [#1783](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1783)).

- feat: Add positive and negative convexity strategy categories with glossary links, classify the +convexity Hyperliquid vault as positive convexity, algorithmic trading and directional trading, and refresh its persisted tags through migration 077 (2026-11-15, [#1781](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1781)).

- fix: Group batched vault classification results by vault address regardless of letter case, so the checksummed `tvlCap()` probe no longer creates a second, broken classification for every vault and crashes metadata preparation. Lead discovery now refuses to persist classifications when it produces more detections than leads or marks a large share of working vaults as broken (2026-11-14).
- feat: Add the long-short portfolio strategy tag, classify HyperNeutral #1, and add its curator profile, X feed and logo with a targeted strategy-tag migration (2026-11-14, [#1778](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1778)).

- Mark all VaultMorpho integrations unsupported_protocol and add opt-in Morpho complete-route admission checks; prepare permission refresh migration 078 (2026-11-15).


- fix: Separate the unattributed VaultMorpho adapter and ABI from canonical Morpho, remove inherited Morpho metadata assumptions, and correct existing catalogue attribution through migration 075 (2026-11-14, [#1777](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1777)).

- docs: Explain Morpho interface detection and the capped VaultMorpho variant in feature comments and the canonical integration guide, including verified sources and the distinction between compatibility and protocol identity (2026-11-14, [#1777](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1777)).

- fix: Enforce legacy Upshift pauses, Lagoon pending-deposit capacity and VaultMorpho TVL caps; decode IPOR stale observations and Morpho exit failures, identify zero-cap allocation routes, and stop Lagoon fork settlement when its valuation guard needs operator input. Refresh reviewed catalogue fields with migration 075 (2026-11-14, [#1777](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1777)).

- docs: Explain vault permission, withdrawal and precision decisions in plain language; clarify Lagoon version support and unused options, and record comment-writing guidance (2026-11-14).

- refactor: Use the stored Morpho V2 ABI for owner and nested-vault deposit predicates, preserving typed admission errors; document ABI-backed contract proxies as the default (2026-11-14).

- fix: Probe versionless Lagoon settlement interfaces before fork broadcasts; update exact unlimited-capacity expectations and Ember validator admission coverage (2026-11-14).

- feat: Simulate Accountable request fulfilment on Anvil through its configured strategy, preserving exact ticket attribution and existing vault liquidity checks (2026-11-14).

- fix: Preserve token units beyond the caller's Decimal precision; bound vault payout comparisons with explicit token-unit tolerances and distinguish Fluid interest-driven fork liquidity shortages from rounding (2026-11-14).

- fix: Resolve vault admission through protocol gates, correct MAAT classification, reconstruct Accountable requests after mining, recognise the Atoma fee-split upgrade and Upshift getter variant, and support Lagoon synchronous deposits and versioned fork settlement; refresh affected metadata through migration 074 (2026-11-14).

- feat: Add T3tris deposits and redemptions: an asynchronous request, settlement and claim manager with typed preflights and an Anvil settlement driver, `GuardV0.whitelistT3tris()` with receiver, owner and `unsafe` checks, and numbered capability migration 072. Pass `bytes calldata` to the internal `GuardV0Base` validators, freeing about 1,200 bytes in `TradingStrategyModuleV0` (2026-11-14, [#1774](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1774)).
- fix: Map each Infinit price observation to the last Arbitrum block at or before its timestamp, so a second without its own block no longer defers Infinit history (2026-11-13).
- fix: Preserve existing vault URLs while filling missing metadata slugs, isolate metrics fixtures and give transient live Hypersync test failures a five-minute retry budget (2026-11-13).
- feat: Add the `martingale_like` strategy tag for limit order ladder based market making strategies with Martingale-like behaviour, apply it to PF1, BitRocket, Bunny, Growi HF, Steady Wealth Builder, FuturAI Labs, Stratwise, Cold Process and Passivbot Canon, add high-frequency, high-win-rate trading to PF1, reclassify both pmalt vaults from high-frequency, high-win-rate to discretionary trading, and refresh their persisted tags with numbered migration 071 (2026-11-13, [#1770](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1770)).
- fix: Keep HyperSync timestamp caches dense regardless of price sampling and add numbered migration 070 to fill existing historical gaps (2026-11-13, [#1770](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1770)).
- fix: Drain Forge subprocess output during execution, terminate child processes on timeout and keep private command arguments out of parse errors (2026-11-12).

- fix: Leave three-month net Sharpe empty when a vault's fees are unknown, matching the other net-return fields (2026-11-12).

- fix: Share the reserved Solana mainnet dataset ID 9992, accept case-sensitive base58 vault identities through VaultSpec, validate complete native accounts and preserve existing reversible storage keys (2026-11-12).

- fix: Publish reviewed Neutral Trade native curator names and vault descriptions, add sourced curator profiles and strategy classifications, prevent venue-name curator matches and refresh cached metadata through migration 068 (2026-11-12).

- fix: Classify native Neutral Trade risk as High and fees as externalised (feeless for explicit zero schedules), wire base-schedule net estimates into JSON and refresh cached classifications through migration 067 (2026-11-12).

- feat: Collect Neutral Trade native vaults through one resumable REST discovery/backfill/live pipeline, with private DuckDB history, shared native exports, WSOL exclusion, manual verification tables, real API tests and numbered onboarding migration (2026-11-12).

- feat: Add the `amm_stablecoin` strategy category for stablecoin pair market making with minimal volatility risk, tag GLV [USDG-USDG] and eight stablecoin-only GMX swap pools, add a scoped tag migration, and add a researched handwritten description for GLV [USDG-USDG] (2026-11-12, [#1765](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1765)).
- fix: Preserve ordered timestamp-cache writes and add validated numbered cache compaction with recoverable backups (2026-11-12).
- fix: Pace Morpho warning metadata requests across workers and processes, honour persisted provider cooldowns, and retain existing warnings during transient API failures (2026-11-12).
- feat: Retry blocked Webshare proxies in the looped vault scanner when their shared failure-state file has been untouched for 24 hours (2026-11-12).
- feat: Index Wildcat version 2 lending markets on Ethereum as read-only vaults, with registry discovery, scale-factor share prices, lending metrics, deposit permission from access hooks, borrower descriptions from the Wildcat app, a `delinquent_markets` flag for defaulted borrowers, a new `unsecured_credit` strategy tag, and numbered migrations that seed the markets and backfill their price history (2026-11-10).
- fix: Include curator-selected yield allocations in discretionary strategy tags, review the 34-vault curator inventory, and add a scoped metadata refresh (2026-11-10, [#1757](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1757)).
- feat: Add verified Lagoon curator profiles and logos for Murmurr, VOLTA90, NAVI Protocol and Stake Capital, correct stale vault attribution, and fill verified curator feed sources; add reviewed curator copy and manual descriptions for 25 associated vaults, preserving empty fields for nine without sufficient evidence (2026-11-10, [#1757](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1757)).
- fix: Review all known Lagoon deployments, add evidence-backed strategy tags for 40 vaults, correct eight existing classifications and add a metadata-only tag refresh migration (2026-11-10).
- fix: Fetch Lagoon descriptions for known unlisted vaults without changing listing approval, retain published text after failed or empty reads, and add a scoped description migration (2026-11-10).
- feat: Add limUSD classification, verified multichain metadata, news feed and artwork, plus researched RockawayX Liminal USDC vault descriptions and a targeted lending-tag refresh (2026-11-10, [#1755](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1755)).
- feat: Add K3 vault classification and offchain metadata for five reviewed deployments on Ethereum, Arc, Base and Monad, plus the `risk_premium_harvest` strategy category with K3 cirBTC as a documented example (2026-11-10).
- fix: Publish reviewed zero management/performance fees and a fixed 0.5% withdrawal reference for Veranta avUSDC, explain that actual withdrawal fees are dynamic, and add a targeted fee and description refresh (2026-11-09, [#1752](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1752)).
- feat: Add the Bitcoin-only strategy category for Bunny and BitRocket, and classify Bunny as high-frequency, high-win-rate trading (2026-11-09).

- fix: Classify both FuturAI Labs branded Hyperliquid vaults as high-frequency, high-win-rate trading and refresh their persisted strategy tags (2026-11-09).

- feat: Add FuturAI Labs curator metadata, partner links and logo, attribute its three Hyperliquid vaults and classify their trading strategies (2026-11-09).

- fix: Unblock Travessia migration 043 by deferring the Polygon BRZ vault with generic ERC-7540 detection, preserving its metadata while refreshing the six Accountable-classified vaults (2026-11-09).

- feat: Add Vectis Finance curator metadata and logo, attribute UltraX Arb and classify its automated funding-rate arbitrage strategy (2026-11-09).

- feat: Add Travessia Credit curator descriptions and logos, classify seven Tauri vaults as real-world credit and lending, and require specific business details in public descriptions (2026-11-09).

- feat: Publish researched Birch Hill curator and individual vault descriptions, attribute and tag the Flagship's real-world lending strategy, classify its verified deposit whitelist hook, and require Trading Strategy destinations for public vault links (2026-11-06).

- fix: Price HyperEVM transactions from the latest small block with `fetch_small_block_base_fee()`, because `estimate_gas_price()` could read a big block's 0.1 gwei base fee from `latest`, which left a Lagoon settlement unmined for 96 minutes and stopped a live executor, and document how `eth_gasPrice` differs between RPC providers, and add `chain_id` and `block_type` arguments with `BlockType` and `fetch_big_block_gas_price()` (2026-11-06, [#1737](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1737)).
- feat: Read Lighter payouts with HyperSync and an RPC tail, retry failed indexer reads with RPC, and verify Lagoon settlement stream completion with explicit credentials and optional whole-read timeouts (2026-11-06).

- feat: Trade GMX markets that moved to single-token USDG pools (ZEC, HYPE, XRP, NEAR) with USDC by opening and closing through the USDC/USDG swap pool, and skip markets whose long and short open-interest caps are both zero in every market loader (2026-11-05).
- fix: Type GMX preflight gas refusals as a lower-preflight refusal with zero fill and no transaction, so Freqtrade never latches them as a possibly-submitted order and retries the exit normally (2026-11-06).
- fix: Resolve synthetic GMX market ids (`HYPE2`, `XRP2`, `ZEC2`, `NEAR2`) to their underlying token symbol through the index token address for `/prices/candles` and `/prices/tickers`, which returned HTTP 400 for the market id, and tolerate a degraded `/tokens` payload (2026-11-06).
- test: Record that the GMX Freqtrade patched entrypoint imports and installs the async GMX bridge on freqtrade 2026.9 and CCXT 4.5.84 (2026-10-01).
- feat: Print a final migration batch summary for preview and apply, showing completed, skipped, failed and unattempted migrations with reported row and field counts (2026-11-05).
- fix: Recognise Lighter withdrawals paid by its relayer with `wait_for_lighter_withdrawal()`, `is_lighter_withdrawal_paid()` and `fetch_lighter_claimed_usdc()`, return `completed` rows from `wait_for_claimable_withdrawal()`, explain that an empty master gets `21129 too many sub accounts`, and document Lighter's sub-account limits (2026-11-05).
- fix: Give every Lighter API call exponential backoff with `LighterSDKSession` for the official SDK and `create_lighter_submission_session()` for persisted transactions, treat HTTP 405 as a rate limit, let sub-account creation wait out the 2-per-minute limit that stopped a four-sub-account deployment, and remove the unused `api_url` argument of `create_lighter_sub_accounts()` and `api_key_index` of `request_lighter_transfer()` (2026-11-05).
- fix: Publish handwritten Veranta vault descriptions through the vault adapter and a targeted metadata migration; require per-vault handwritten copy for protocols with fewer than 10 supported vaults (2026-11-05, [#1728](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1728)).
- feat: Add Veranta (formerly Avantis) avUSDC classification, guarded deposits and redemptions, protocol curator attribution, fee and admission metadata, a Severe technical risk assessment, artwork and a targeted metadata migration (2026-11-04, [#1725](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1725)).
- fix: Parse Lighter pool `entry_timestamp` as Unix milliseconds and end withdrawal history on an empty page, as observed on a funded mainnet pool round trip (2026-11-03).
- feat: Add the `inventory_financing` strategy tag, classify the 3Jane USD3 and sUSD3 vaults with a targeted numbered migration, and rewrite the 3Jane curator, protocol and stablecoin descriptions around the November 2026 Settle forward-flow agreement (2026-11-03).
- feat: Preserve monthly vault report editorial text, add empty news sections and record the November 2026 report exclusions (2026-11-02).
- feat: Add researched manual descriptions for Nest AXI Vault, a targeted metadata refresh and clearer public writing guidance (2026-11-02).
- feat: `LoggingRetry(max_retry_duration=...)` keeps retrying with exponential backoff until a time budget runs out, and `create_lighter_session(max_retry_duration=...)` passes it through, so a live executor can wait out a Lighter API outage instead of failing a valuation after about 15 seconds (2026-11-02, [#1710](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1710)).
- feat: Support guarded Upshift deposits and queued withdrawals, classify account admission per deployment and repair cached metadata without changing price history (2026-10-31).
- feat: Add historical price backfills to numbered migrations with a shared address-scoped helper, a preview-only block limit for local checks and a migration guide section, and backfill the early price history of the Neutral Trade Autopilot vaults on Ethereum and Monad (2026-10-30, [#1704](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1704)).
- fix: Reconstruct escrowed Atoma redemption requests without repeating submission admission, and require attributable canonical claim quotes at a consistent block (2026-10-30).
- feat: Add NuWealth.ai curator metadata and artwork, attribute Agent RockSteady on Hypercore, distinguish the separate NuWealth Morpho curator and include a targeted strategy-tag migration (2026-10-30, [#1701](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1701)).
- fix: Link Tori-related vault fee disclosures to canonical documentation and clarify protocol fee descriptions where percentages are missing or apply to different income sources (2026-10-29).
- feat: Cover risk and fees for 17 native and third-party Tori exposures, with sourced fee and withdrawal disclosures and a guarded numbered fee refresh that preserves historical data (2026-10-29).
- feat: Add Tori Finance native strUSD staking vault classification, protocol and curator metadata, withdrawal timing, strategy tags and a targeted numbered metadata migration (2026-10-29).
- feat: Add Atoma Index and RWA deposits and epoch-based withdrawal requests and claims, with persistent tickets, payout analysis and Guard/Safe support (2026-10-29).
- feat: `deploy_automated_lagoon_vault(lighter_api_key_callback=...)` and `LagoonConfig.lighter_api_key_callback` receive each generated Lighter API key and its role before the key is registered, so a caller can save it and a later deployment failure cannot lose a registered key (2026-10-28).
- fix: Preserve exact requested ERC-4626 redemption shares in metadata and calldata; refuse finite capacity shortfalls unless bounded EulerEarn, Morpho V1 or Yearn rounding is confirmed by a positive exact-call simulation (2026-10-29).
- feat: Add Tori trUSD stablecoin classification, verified Ethereum metadata, news feed and official artwork so Tori Ecosystem Vault remains in cleaned price history, and require writing style checks during PR cleanup (2026-10-28, [#1692](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1692)).
- feat: Add numbered vault database migrations with persistent run records, staged previews and a daemon lifetime guard; consolidate the 28 October metadata repairs (2026-10-28).
- fix: Apply current manual vault warnings before cached strategy notes during metadata export (2026-10-28).
- feat: Add exact-address Nova Markets Conviction Pool classification, independent protocol metadata, source-reproduced feeless accounting, audit and centralisation research, and epoch lifecycle support; attribute the Lagoon-based Nova NLP vault to Nova Markets and mark both Nova vaults Dangerous; improve gTrade vault strategy notes, app links and curator history (2026-10-28).

- feat: Add source-linked descriptions for 36 AlphaPing Morpho and IPOR vaults, a metadata-only repair command, and a reviewed PR cleanup skill (2026-10-28).
- feat: Classify KangCFA and nine other GRVT vaults as high-frequency, high-win-rate strategies following a review of current strategy disclosures and equity curves, preserving their existing tags (2026-10-28).
- feat: Recognise Ethereum ssftUSD under Flying Tulip with redeemable price history, announcement-linked product notes and a targeted metadata refresh preserving historical data (2026-10-28).
- feat: Add the sentiment trading and social trading strategy categories and classify all six Centaur Lighter pools, which trade signals extracted from public traders' posts (2026-10-28).
- feat: Add Arcadia offchain vault metadata, generated short and long lending descriptions when provider narrative is unavailable, and a metadata-only repair script (2026-10-28).
- fix: Anvil connections made by `create_multi_provider_web3()` return from a send only once the transaction is mined (`AnvilSyncSendMiddleware`: EIP-7966 `eth_sendRawTransactionSync` for raw sends, a 5 ms receipt poll for `eth_sendTransaction`, both bounded at 1 s), and the confirmation helpers poll every 0.05 s on Anvil, because Anvil 1.8 mines asynchronously and every wait slept a full second; the MEV blocker provider routes the sync send methods to its transaction endpoint (2026-10-28).
- fix: The proxy that `launch_anvil()` starts answers `eth_getTransactionReceipt` and `eth_getTransactionByHash` for unknown hashes itself with `null` (`RPCProxyConfig.local_null_methods`) instead of forwarding them upstream; a test that reads transactions mined before the fork block passes `launch_anvil(..., pre_fork_transaction_lookups=True)` to hedge them across upstreams instead: a test's transactions are only mined by the fork, and a slow provider turned every Anvil 1.8 receipt poll into a multi-second wait (Goldsky Ethereum: 6 s) whenever a chain had a single upstream and hedging could not help (2026-10-27).
- fix: Point `DeriveApiClient` at the Derive v3 API with the `X-DeriveWallet`, `X-DeriveTimestamp` and `X-DeriveSignature` headers, discover subaccounts through the public v3 endpoint and read v3 collateral balances, as the v2 API at `api.lyra.finance` is shut down (2026-10-27).
- fix: Whitelist ERC-4626 vaults on HyperEVM two per GuardV0 multicall: a `whitelistERC4626()` call writes about 30 storage slots, so a batch of the generic 40 ran out of a HyperEVM fast block's 2M gas and reverted the satellite guard setup (2026-10-27).
- fix: Build HyperCore deposit and withdrawal calls for a `LagoonSatelliteVault` on HyperEVM, which has no vault contract or `spec`; its Safe's USDC is the chain's native USDC (2026-10-27).
- feat: Add Lighter Core pool execution helpers and accounted Ethereum satellite activation for multichain Lagoon deployments, with protected key backups and manual lifecycle scripts (2026-10-27).
- chore: Disable Aave v2/v3 integration tests, the Hardhat-based Aave test deployment, its Anvil saved state and the Aave ABI builds as unsupported until a reintegration with Aave v4, and upgrade the CI Foundry/Anvil toolchain from v1.3.2 to v1.8.6 so the committed fork RPC cache seeds load again (2026-10-27).
- fix: Alias committed Anvil fork cache seeds to Anvil 1.8's per-endpoint `storage-<keccak256(fork_url)>.json` name and merge them back on shutdown, count `transaction already imported` replies as successful broadcasts, and wait for receipts in tests that read state right after sending, because Anvil 1.8 automines asynchronously (2026-10-27).
- feat: Classify pmalt's Hyperliquid and Lighter vaults as high-frequency, high-win-rate strategies using reviewed public trade samples, preserving their algorithmic and pair-trading tags (2026-10-27).
- feat: Add the hardcoded Soneium IP Vault under Asseto with read-only valuation, under-verification status and a targeted metadata migration (2026-10-27).
- fix: Classify Shift ltPARA, extUSD and ltLLP as DeFi vaults, read their live investor allow-list policy, and provide a metadata-only repair preserving historical prices (2026-10-27).
- feat: Add ipUSD stablecoin classification, verified Soneium metadata, news source and official token artwork (2026-10-27).
- feat: `LagoonConfig.lighter_sub_account_labels` creates one Lighter sub-account per stable label during activation and records the label on every `LighterSubAccountSetup` report (2026-10-26).
- feat: Lower the Lighter-enabled Lagoon bootstrap subscription to the 1 USDC Lighter deposit minimum, so deploying a vault needs only 1 USDC and leaves no idle USDC in the Safe (2026-10-26).
- feat: Lighter sub-accounts for Safe-owned master accounts: account discovery and one-snapshot equity, sub-account creation and key registration during Lagoon activation, fee-free same-owner transfers, the key-free L1 withdraw path, an Anvil pending-balance fixture, and a single-owner Safe sweep helper, verified live on Ethereum mainnet (2026-10-26).
- feat: Add Apex Quant Capital curator metadata and artwork, attribute the reviewed Infinit vault, and consolidate Infinit migration into one script with a DRY_RUN switch (2026-10-26).
- feat: Add Centaur curator metadata, descriptions and discretionary directional strategy tags for six Lighter pools, with supplied brand artwork (2026-10-26).
- feat: Add Infinit APEX MultiStrategy data with Dangerous risk, source-gap preservation, indexed receipt supply and staged local migration and backfill scripts (2026-10-26).
- feat: Add the high-frequency, high-win-rate strategy category with drawdown context and a required algorithmic trading pairing, and classify 12 reviewed Growi, Gucky, Candle Effect, Cold Process, Steady Wealth Builder, BitRocket and Stratwise vaults (2026-10-26).
- feat: Export Kestner's 2013 K-ratio for every vault metric lookback, including USD views, using a reusable NumPy calculator (2026-10-26).
- fix: Shorten configured RPC URLs throughout logs, exception tracebacks, Anvil output and example scripts, while preserving unrelated links (2026-10-26).
- perf: Increase regular vault Multicall batches from 40 to 100, retain constrained-chain limits, and allow a complete scanner rollback through `MULTICALL_BATCH_SIZE`, including token-cache warmup (2026-10-23).

- perf: Stop repeated low-frequency vault polls within historical buffers and batch paused, fee and lending metadata inputs while preserving source blocks and pending recovery (2026-10-23).

- fix: Treat Lighter operator performance fees as externalised withdrawal-time charges in JSON and Parquet exports, correct protocol documentation, and add a live Candle Effect v2 export check (2026-10-22).
- feat: Add Ryllo curator metadata and official artwork, and classify its Glasgow Cosmic vault as receivables-backed RWA lending (2026-10-22).
- feat: Add verified independent and protocol curator metadata, repair 43 address-scoped vault assignments, and maintain reviewed strategy tags and official artwork (2026-10-22).
- fix: Import CairoSVG only inside `render_sparkline_table_png()`, so importing `eth_defi.vault.curator` or `eth_defi.research.vault_metrics`, and parsing vault metadata in trading-strategy, no longer requires the native libcairo library (2026-10-14).
- fix: Evaluate all HyperCore uncertainty boundaries of a vault at once in `select_permission_state()`, so permission projection no longer slows down with the boundary count, with unchanged output (2026-10-08).
- fix: Invalidate discovery caches after classifier changes and rebuild cached Arc Nest classifications, curator records and public listings during the Nest migration (2026-10-07).
- fix: Publish one Nest vault entrypoint per chain and share token, preferring USDC, then USDT, then pUSD, and add an offline export migration to remove old duplicate listings and repeated pool TVL (2026-10-07).
- feat: Expand Nest vault coverage to Arc, Worldchain and Plume, enrich product and curator metadata, and add historical migration and CAGR audit scripts (2026-10-07).
- fix: Correct ApeX user-vault links and add a metadata-only migration for cached links, preserving the official-vault view (2026-10-05).
- perf: Reuse real GMX token metadata within fork tests, omit GMX submodule checkout, refresh Ember's historical cache with CI-pinned Anvil and bound its archive-provider failover (2026-10-04).

- perf: Skip unsupported Ostium tests, avoid Anvil nonce propagation sleeps, use the existing Lagoon factory for Ember lifecycle coverage and cache complete Aave test installations (2026-10-03).

- perf: Share GMX PnL deployments across three isolated groups and consolidate fork stop-loss checks while preserving payout and order-history coverage (2026-10-03).

- perf: Consolidate live GMX data checks, reuse isolated trading baselines, bound scanner work, repair cold disk-cache writes and retain complete CI timing and resource reports (2026-10-03).
- perf: Reduce test load by removing empty and redundant smoke tests, reusing an existing GMX deployment for wallet checks and bounding live Hyperliquid reconstruction to one day (2026-10-03).
- feat: Isolate reviewed HyperEVM HyperCore contracts in small Multicall batches, avoid successful retry replay and preserve unavailable source observations (2026-10-03).
- fix: Disable broken ForgeYields offchain fetching while preserving cached metadata and recognise YieldBasis and Kinexys synthetic USD valuations in scanner admission and freshness (2026-10-03).
- fix: Stop all-chain vault scanning of unsupported Hemi, Blast and Mode chains, including price reads and settlement discovery (2026-10-03).
- fix: Preserve initial vault price observations and Arcus leveraged NAV moves, withhold annualised returns until the requested history is available, publish young-vault sparklines and automatically classify Arcus pToken strategies (2026-10-02).
- fix: Refresh monthly Ghost vault report inputs from private production R2 with a one-day cache, update waiting drafts in place across report months, and preserve the published editorial introductions and podcast styling hooks (2026-10-01).
- feat: Automate the monthly best-performing stablecoin vaults blog post as an unpublished Ghost draft, with generated tables, branded charts in the website's visual identity, latest podcasts, an AI-assisted investability check, `review_needed` vault flags and a dated excluded-vaults record (2026-10-01).
- feat: Add Antarctic AMLP and AHLP vaults with onchain settlement prices, Hypersync context, all-chain Parquet/JSON pipeline support, manual backfill tooling and equity/TVL charts (2026-09-30).
- feat: Add Open Standard's live Open USD stablecoin metadata and feed, preserving Origin Dollar as a separate OUSD issuer (2026-09-30).
- feat: Track Frankencoin Shares equity with Ethereum address classification, protocol curation, equity and underlying lending/RWA strategy tags, revenue-stream documentation and a targeted metadata and price backfill (2026-09-30).
- feat: Reduce vault scanner RPC requests with staged batching, bounded discovery and admission caches, recoverable scan progress and date-stamped counter backup/reset/comparison scripts (2026-09-30).
- feat: Retain genuine EVM vault price observations for meaningful-TVL vaults on a seven-day live interval and report overdue source rows across EVM and native feeds (2026-09-28).
- fix: Retry Derive v3 transient application error 9002 with bounded exponential backoff instead of failing live vault-listing reads immediately (2026-09-28).
- fix: List Kamui's three permissioned Lagoon vaults through one chain-aware address registry, bypass their inapplicable generic Deposit-event threshold, and refresh their onchain whitelist and unofficial metadata (2026-09-28).
- feat: Include eight reviewed, economically material private Lagoon vaults through a chain-aware address allowlist, correct their v0.5/v0.6 onchain deposit-permission reads, and provide a metadata-only migration while keeping unreviewed hidden deployments unofficial (2026-09-28).
- feat: Categorise all currently listed Lagoon vault strategies from exact-address evidence, preserve four insufficient-evidence deployments as unclassified, and isolate reused contract addresses by chain (2026-09-28).
- feat: Add Kamui curator metadata and address-scoped attribution for its three permissioned Ethereum Lagoon vaults, with reviewed real-world asset strategy classifications and official artwork (2026-09-28)
- feat: List the tokenised ARK Venture Fund (ARKVX) on Securitize with NAV history reconstructed from onchain subscription settlements, prospectus-reviewed fees and an ARK Invest curator (2026-09-25).
- perf: Calculate vault lifetime metrics and daily returns on NumPy arrays built once for the whole frame, cutting the full stablecoin metrics run from 311 s to 32 s with identical exported values, and add a benchmark with an exported-row parity check (2026-09-25).
- feat: Add mainnet-only Derive v3 native vault discovery, daily price history and shared vault export, with separate testnet inspection and storage (2026-09-24).
- feat: Add Arc mainnet metadata, HyperSync lookup, generic share-price-gated vault-scanner scheduling, temporary Morpho API coverage handling, Docker RPC wiring and an isolated initial vault-discovery script (2026-09-24)
- fix: Clip Derive funding-rate API responses to the requested time range when the service includes a preceding boundary sample (2026-09-24)
- feat: Clean public Yearn vault attribution against the official positive catalogue before JSON export, without allowing an offchain API failure to stop the scanner (2026-09-23).
- feat: Prepare and render vault sparklines in bounded process batches by default while retaining threaded R2 uploads (2026-09-23).
- feat: Bound deterministic sparkline rendering and R2 publication with daily crypto input, persistent cadence state and a three-day low-TVL throttle (2026-09-22).
- feat: Recalculate low-TVL vault metrics only every three days with a staggered freshness gate, per-vault metrics state files and a validated crypto record patch, cutting the hourly metrics workload to the due cohort and peak export memory from 26.9 GiB to 15.7 GiB (2026-09-22).
- feat: Add fixed-block-tested Lagoon 1.0 vault read and scanner compatibility using the official v0.6 ABI surface (2026-09-22).
- feat: Reduce private BTC/ETH vault export work with fixed native peak-TVL thresholds and a projected per-vault metric path, while leaving stablecoin and generic exports unchanged (2026-09-22).
- fix: Accept decimal scaled Ember API values when parsing vault fees, APY and TVL, and preserve numeric zero (2026-09-22).
- feat: Publish an uncached vault scan manifest after cleaned price uploads, with per-chain price-scan provenance, cleaned timestamps and the source price ETag (2026-09-22).
- fix: Make the GMX oracle price query (`/signed_prices/latest`) fail over across all four API tiers (primary, backup, fallback, fallback-2) instead of stopping after the backup, log which endpoint served the prices when the primary is down, and remember hosts that fail at connection level across the sync, async and oracle failover drivers so that one dead host no longer costs every request its own retries (2026-09-21)
- feat: Read public Enzyme Blue manager profiles from the app's undocumented GraphQL endpoint, persist public contact channels and manager identifiers with a website-domain fallback, and expose them through Blue vault metadata (2026-09-19)
- feat: Add Flying Tulip perpetual-PUT options strategy classification and linked strategy descriptions (2026-09-17)
- fix: Accumulate all automated Lagoon settlement gross flow in a fixed daily budget window (2026-09-17)
- fix: Add a guarded Lagoon Safe claim helper and automatically refresh short-lived Lighter SDK authentication tokens for idempotent calls (2026-09-14)
- feat: Add concise public strategy-category descriptions and classify Morini Capital foreign-currency vaults with the new FX category (2026-09-11)
- feat: Add deployment-time Lighter account activation and API-key registration for Lagoon vaults, including private deployment-report output and an end-to-end ETH perpetual trading tutorial (2026-09-11)
- feat: Classify every Enzyme Blue and Onyx vault as discretionary trading by default and migrate cached tags (2026-09-08)
- feat: Export documented vault strategy categories with quality-filtered TVL and one-month return aggregates, plus a local category-breakdown helper (2026-09-04)
- feat: Add canonical signed per-period vault flow values, expose gross directional values and counts only from individually extracted events, estimate netted stablecoin ERC-4626 flows from daily vault states, and deprecate the legacy top-level netflow export (2026-08-31)
- fix: Publish YieldBasis protocol metadata, description and listing logos under the canonical website slug (2026-08-31)
- feat: Classify Axis's Ethereum V2 StakedUSDx vault, correct Plasma V1 redemption metadata, and migrate existing cached records (2026-08-30)
- fix: Restore `GMX.get_on_chain_index_tokens()`'s oracle-decoupled whitelist enumeration by calling `Markets._fetch_markets_from_onchain()` instead of a method deleted in the same commit that added this enumerator (2026-08-29)
- feat: Export cleaned exchange-rate Parquet and USD-denominated period metrics for private ETH/BTC vault records (2026-08-28)
- feat: Add YieldBasis Earn vault discovery, crvUSD and native-asset performance tracking, historical backfill tooling and reviewed Ethereum market metadata (2026-08-28)
- feat: Add a private crypto-vaults Parquet bundle for stablecoin, ETH and BTC-denominated vaults (2026-08-27)
- feat: Mark GMX GM and GLV vaults as automated-market-maker pool shares (2026-08-26)
- feat: Add directional-leverage classifications for Lighter's fixed 2x long and short pool family (2026-08-26)
- feat: Categorise all current Lighter public vault strategies, including auto-rebalanced directional products, documented managed pools and both protocol liquidity pools (2026-08-26)
- feat: Add Dima curator attribution for three Lighter pools, including the automated breakout and long/short strategies (2026-08-26)
- feat: Add Rysk Premium onchain option-pool discovery, finalised epoch share-price history, backfill tooling and vault metadata (2026-08-25)
- feat: Add GMX V2 GM and GLV vault catalogue discovery, supply-normalised historical USD equity curves and incremental all-chain scanner integration (2026-08-23)
- fix: Regularise sparse observations for every vault to one forward-filled calendar-day series before calculating volatility, Sharpe and drawdown metrics (2026-08-23)
- Fix bounded vault-price rescans to replace only the requested half-open block range while preserving the legacy ERC-4626 sparse-change rules (2026-08-23)
- feat: Add Flying Tulip sftUSD protocol metadata, documentation, feed registration and vault risk and fee classifications (2026-08-24)
- fix: Stop GMX profitable-long closes from leaking PnL as unaccounted native ETH into the Safe, and price GMX positions and non-stablecoin Safe reserves correctly in vault NAV (2026-08-20)
- feat: Add authenticated Enzyme Blue manager-entered listing descriptions with neutral Blue fallback copy; mark all Onyx descriptions as not publicly available rather than publishing unverified manager copy; replace the horizontal wordmark listing artwork with the official standalone Enzyme brand mark; add direct address-specific vault links; and add a resumable current-metadata migration plus current handler-indexed Onyx and PolicyManager-based Blue deposit-permission auditing with an optional official Enzyme API comparison (2026-08-21)
- feat: Fix GMX API failover so a transient upstream 5xx on one price endpoint no longer kills live trading bots. The sync and async ticker transports now fail over immediately on non-retryable 4xx, treat a degraded 200 (empty, truncated or wrong-schema ticker payload) as an endpoint failure instead of caching it, and raise `ccxt.ExchangeNotAvailable` instead of a fatal `ValueError`/`ExchangeError` when a ticker is missing or every endpoint is down. Adds a default-off stale-price fallback and a per-endpoint `GMXAPIUnavailable` attempt summary for diagnostics. The async driver now retries 3 times per tier (was 2) to match the sync driver (2026-08-21)
- feat: Add Pallas HyperEVM vault recognition, onchain fee reads and curator attribution for the Basis Trading HIP-3 and Directional Volatility vaults (2026-08-20)
- feat: Replace the unsupported Arcus attribution for two Robinhood Chain pTokens with an address-scoped unknown-issuer pToken protocol and metadata repair (2026-08-20)
- feat: Add Enzyme Blue and Onyx vault discovery, direct accounting adapters, current fee reads and resumable historical price migration (2026-08-20)
- feat: Classify explicitly documented grid-trading vaults across Hyperliquid, GRVT and Lighter (2026-08-18)
- feat: Add vault investment strategy tag classifications across ERC-4626 adapters, tokenised funds and native perpetual DEX exports (2026-08-18)
- fix: Add a targeted Arcus pToken metadata migration so pre-existing Robinhood Chain vault rows export with Arcus protocol and curator data (2026-08-17)
- feat: Add Robinhood-only Arcus pToken recognition through its reviewed bridge-vault selector, address-scoped product copy and protocol-curator attribution (2026-08-14)
- feat: Add read-only Barker H1 HyperEVM vault tracking with hardcoded address recognition (2026-08-08)
- fix: Start initial and post-wipe-out Hypercore performance curves at their first $1,000 NAV observation (2026-08-08)

- feat: Add Yearn Curation curator metadata and automatically attribute all Yearn protocol vaults to Yearn (2026-08-07)
- feat: Add curator risk-review status and documented incident metadata to the YAML and JSON export schemas (2026-08-07)

- fix: Send an explicit 100k gas limit with the HyperCore `coreUserExists` read precompile call instead of letting the node apply its own `eth_call` gas cap — a failing precompile consumes all remaining gas, so a transient node-side HyperCore read failure was reported as `out of gas: gas exhausted during precompiled contract execution: 300000000`, which reads like a caller mistake and hides the real cause (2026-08-07)
- feat: Start published Hypercore performance curves only after vault TVL reaches $20,000, preventing insignificant bootstrap capital from producing misleading lifetime drawdowns (2026-08-05)
- feat: Add a narrowly scoped Hypercore dynamic-vault guard flag, keeping generic anyAsset out of native-vault policy and covering the full Safe execution path on Anvil (2026-08-03)

- feat: Add NestVault protocol detection, first-party Nest API metadata, scoped historical backfill and public catalogue tooling (2026-08-06)

- feat: Refresh and persist the dynamic Asseto product registry before each daily Asseto price cycle, allowing known products to recover after scanner restarts and new supported products to enter the address-scoped daily scan safely (2026-08-01)
- feat: Schedule reviewed tokenised-fund price feeds independently, retain daily samples for unchanged NAVs, and provide a recurring-path targeted price backfill command (2026-08-01)
- feat: Refresh Lagoon offchain vault metadata daily in persistent scanner processes while retaining stale descriptions during transient API failures (2026-08-01)
- feat: Add hardcoded classification and discovery for Axis's StakedUSDx Plasma rewards vault (2026-07-30)

- feat: Add `extract_revert_data()` for provider-independent recovery of ABI-encoded custom errors from reverted `eth_call` simulations (2026-07-30)

- fix: Harden vault settlement diagnostics with canonical wrapped Gains redemption evidence, exact Ember operator preflights, cSigma daily pause detection and typed Morpho V2 redemption reverts (2026-07-29)

- feat: Complete Anvil settlement for Ember direct payouts and Plutus role-gated redemptions, with terminal evidence, typed settlement failures and shared warm-fork coverage (2026-07-29)

- feat: Export vault share-price provenance and add Lighter ownership, account snapshots and conservative net-flow metrics (2026-07-28)

- feat: Read complete Accountable fee-manager terms and effective vault deposit minimums onchain across legacy and current contract versions (2026-07-28)

- feat: Add Spiko EUTBL on Arbitrum with EUR source-denomination export and USD-normalised NAV history (2026-07-28)
- fix: Pin and cache GMX contract address resolution instead of fetching `gmx-io/gmx-synthetics` on every order, and refresh the vendored `Reader`, `GlvReader` and `ExchangeRouter` ABIs to GMX v2.2c — `get_contract_addresses()` previously fetched the `updates` branch per call and fell back to `main`, so the `ExchangeRouter` a live bot traded through changed when GMX shipped v2.2c and flip-flopped back to v2.2b whenever GitHub replied HTTP 429; against a Lagoon vault guard's fixed address allowlist that made every order-creating transaction revert with `execution reverted: Target not allowed`, exits included, leaving the bot unable to flatten risk. Addresses now come from `PINNED_CONTRACTS` (default `v2.2c`), overridable per call or via the `GMX_CONTRACT_RELEASE` environment variable, with `remote` restoring live resolution behind a 1-hour cache. Adds `assert_gmx_router_whitelisted()` so a router/allowlist mismatch fails once at startup rather than being discovered by broadcasting a reverting transaction per order, and corrects `GMX_ARBITRUM_ADDRESSES`, which held an `ExchangeRouter` older than either pinned release (2026-07-28)
- fix: Repair six defects that together made GMX trading through a Lagoon vault impossible on Arbitrum Sepolia, each found by running the full deploy → deposit → open → close flow end to end against live testnet keepers. (1) `NETWORK_CONTRACTS` still pointed at GMX's superseded Sepolia deployment: GMX shipped the same upgrade there that produced mainnet v2.2c, rotating `ExchangeRouter`, `Reader`, `GlvReader` and `OrderHandler`, but Sepolia has no entry in GMX's `docs/contracts.json` so the hand-maintained table silently drifted. The stale `Reader` failed to decode `getAccountOrders` — but only once an order was actually pending, since an empty array decodes fine against either struct layout, which is why it looked healthy until a live order existed. (2) `OrderArgumentParser._get_oracle_address_for_token()` kept a private copy of the testnet→mainnet oracle token map that had drifted from the canonical `TESTNET_TO_MAINNET_ORACLE_TOKENS`: it omitted Sepolia's regular USDC, so any order collateralised in it failed with `KeyError` during price lookup, and it mapped Sepolia CRV to SOL's mainnet feed, silently pricing collateral off the wrong asset. (3) `Markets` accepted the REST `/markets` list verbatim; on Sepolia that advertises 16 markets against 10 registered in the DataStore, and ordering against a phantom market reverted with GMX's `EmptyMarket` after the guard had already approved the call — `IS_MARKET_DISABLED` cannot catch these, since a flag never written reads as "enabled". (4) The `executionBuffer` constructor parameter was silently dropped when opening a position, because `_convert_ccxt_to_gmx_params()` never emits `execution_buffer`, so GMXTrading fell back to its own default and orders reverted with `InsufficientExecutionFee`. (5) `size_usd` was honoured for opens but ignored for reduce-only closes, which sized from the token `amount` alone, so a USD-sized close computed to zero; and once supported, such a close reported `filled=0` for a position closed in full on chain. (6) The Lagoon tutorial slept a fixed 30s instead of waiting for the keeper, so the close could run before the open was filled, report "already closed" having done nothing, and strand the position and its collateral. Also stops reporting a missing `gmxapi.ai` host as a failure: GMX runs no wallet-scoped REST service for Arbitrum Sepolia, so that tier now raises `GMXAPIChainUnsupported` and is skipped at DEBUG rather than warning on every call (2026-07-28)
- feat: Add Anvil-only closed-vault GuardV0 deposit-calldata validation for globally closed ERC-4626 and Yearn vaults, D2 funding windows and paused cSigma pools, with structured closure/call evidence; preserve account admission while keeping approvals and call ordering out of non-broadcast simulation, and record explicit share/cash balance deltas for successful guarded vault probes (2026-07-27)
- feat: Add hardcoded ShiftVault support for Base and Arbitrum, including TVL-feed valuation, historical reads and safe request-and-batch flow handling (2026-07-27)

- fix: Build a private multicall reader in `detect_vault_features()` instead of `read_multicall_chunked()`, which memoises one reader per chain id in a thread-local — an Anvil-fork reader created by an earlier test was silently reused for a later live-RPC call on the same chain, causing `BlockOutOfRangeError` (2026-07-25)
- fix: Batch `detect_vault_features()` probes through Multicall3 (`chunk_size=10`) instead of issuing ~50 sequential `eth_call`s, and accept a `web3factory` (the existing `web3` becomes a legacy parameter, wrapped on demand) — on an uncached Anvil fork each probe previously triggered its own lazy upstream archive fetch, so a cold vault could exhaust the caller's read timeout and never finish detection; the Upshift vault tests went from 4 failed in 7m17s to 6 passed in ~4s (2026-07-25)
- fix: Recycle a wedged pooled Anvil fork instead of failing every test that shares it — `AnvilForkPool` now probes a reused fork with a short `eth_chainId` liveness check and relaunches an unresponsive one, so a single degraded Anvil no longer errors its whole `xdist_group` at a 60-second read timeout each (measured: 8 wedged forks caused 44 vault-protocol failures) (2026-07-25)
- fix: Correct the 40acres fee assertions — the vault deliberately reports `0.0` lender fees (its 5% treasury cut comes from borrower rewards), not `None`, which the vault API reserves for "fee not exposed" (2026-07-25)
- test: Extend the committed Anvil fork RPC cache from the 10 canonical midnight blocks to all 39 fixed fork blocks the vault-protocol suite uses (1.7 MB), measured from a full local run — Monad is deliberately excluded because it can only fork the chain tip, so a committed block would never be hit again (2026-07-25)
- fix: Ship a committed ERC-20 / vault token cache for tests and install it as the vault default — vault token-address caching only engages for a `TokenDiskCache`, so the in-memory LRU default silently disabled it and started empty in every xdist worker, making vaults re-read token addresses and metadata over RPC on each cold fork; also pass the vault token cache through in the Upshift deposit analyser and Harvest `fetch_ftoken()` (2026-07-25)
- test: Commit the warm Anvil fork RPC cache seed (`eth_defi/testing/rpc_cache_seed/`, one small `storage.json` per canonical midnight block) and remove the per-run `actions/cache` fork-cache steps from the workflows — the committed seed is auto-applied by the session fixture, so every runner (GitHub Actions, other CI, local first runs) starts warm with no GitHub-Actions-cache dependency (2026-07-25)
- fix: Persist the Anvil fork RPC cache by shutting Anvil down gracefully (SIGTERM + bounded wait for the flush, then SIGKILL fallback) instead of an immediate SIGKILL — Anvil only writes its `storage.json` fork cache on a graceful exit, so the previous hard kill meant the cache was never written and CI cold-fetched (and got rate-limited) every run; this is what makes the committed cache seed generatable in the first place (2026-07-25)
- feat: Surface ApeX Omni on the vaults site with protocol metadata and logo, and a rollout-period TVL export threshold for ApeX copy-trading vaults; also record reference metadata (captured onchain addresses and curated descriptions) for the ApeX official Protocol Vaults ahead of a dedicated official-vault reader (2026-07-25)
- fix: Reduce vault-protocol CI RPC flakiness — cap test workers at 4, add a 5-minute per-test hard timeout under a 15-minute job cap, rely on the bounded fail-fast upstream failover proxy (one attempt per provider, no dead-provider re-hammer), normalise flaky retries to one, and document a provider-redundancy + failure-diagnostics plan (2026-07-25)
- fix: Add RPC failure-mode diagnostics (out-of-credits / rate-limited / timeout, key-redacted provider names and upstream vendor domain in fork-setup errors), a single-upstream-provider warning for fork test sessions, a repository-seedable Foundry fork RPC cache, documented `latest`-fork exemptions for chains without reliable archive state, and capped all CI workflow timeouts at 15 minutes while running the full GMX suite only when GMX files change (2026-07-25)

- feat: Add Xerberus Dendrogram backlinks to exported pool and protocol risk ratings (2026-07-28)
- feat: Add Xerberus vault risk classification with DuckDB cache, paced public REST scanner, per-vault scores in lifetime metrics and top-level `xerberus_protocols` JSON export (2026-07-25)
- fix: Close remaining cross-chain vault deposit/redemption simulation gaps — typed `VaultFlowUnavailable` preflights across the generic ERC-4626 flow, Anvil `force_settle` drivers for Ember and Gains, Lagoon settlement Safe approval/liquidity provisioning with honest synthetic-injection signalling, Accountable strategy minimum-deposit preflight, YieldNest and cSigma capacity preflights with decoded custom errors, a Plutus async-redemption manager, an Upshift deposit-limit hook, and a distinct `WhitelistingRequired` exception (2026-07-25)
- feat: Add shared perp DEX vault exposure metrics for Hyperliquid and Lighter, explicit unavailable-position states for GRVT, Hibachi and ApeX, and cleaned-Parquet/JSON export support (2026-07-24)
- feat: Add an ApeX Omni all-vault reader with bounded public API access, flexible timestamp observations, historical backfills, DuckDB storage and all-chain vault pipeline integration (2026-07-23)
- feat: Automatically migrate Core3 risk databases to the latest DuckDB format and native Zstandard-compress historical raw JSON snapshots (2026-07-23)
- feat: Report vault deposit permission policy, preflight IPOR Fusion and Lagoon access restrictions, and classify tokenised-fund deposits as permissioned (2026-07-23)
- feat: Add capacity-aware cSigma V2 deposit and redemption simulation support (2026-07-22)
- feat: Add optional atomic gross-settlement and cooldown safety controls for asset-manager Lagoon v0.5 transactions (2026-07-22)
- fix: Publish Bulla Network protocol metadata under the canonical `bulla-network` slug (2026-07-22)
- fix: `is_blacklisted_address()` no longer asserts a `0x` prefix; synthetic non-EVM vault ids (e.g. Lighter `lighter-pool-`) return `False` instead of raising, since the rugpull blacklist only holds EVM addresses (2026-07-22)
- feat: Add Bulla Network Factoring vault recognition, native fee reads and safe read-only support (2026-07-21)
- feat: Add multi-deployment Lighter vault scanning for Ethereum and Robinhood Chain with deployment-aware metrics and automatic legacy data migration (2026-07-22)
- feat: Track per-chain vault scanner JSON-RPC calls and errors in DuckDB (2026-07-20)
- feat: Add Hypersync-backed Chainlink bundle aggregator history and FILQ NAV support (2026-07-20)
- feat: Backfill OpenEden TBILL oracle price history while preserving supply-only FDIT and CASHx metadata (2026-07-20)
- feat: Complete Asseto live-feed discovery, standardise tokenised-fund vault flags and add verified curator logo coverage (2026-07-20)
- feat: Fill supported-chain tokenised-fund discovery gaps for mTBILL, FDIT, CASHx, TBILL, FILQ-D and Ethereum ULTRA (2026-07-20)
- feat: Backfill HKD exchange rates and keep HKD-denominated Asseto histories out of the stablecoin-only cleaned dataset (2026-07-18)
- feat: Add NaraUSD+ hardcoded Ethereum vault tracking with cooldown redemption support (2026-07-20)
- feat: Add a protocol-selectable generic HyperSync backfill command for tokenised funds (2026-07-17)
- feat: Start hardcoded tokenised-fund protocol coverage with an EVM integration roadmap (2026-07-17)
- feat: Add Ondo USDY and OUSG tokenised-fund support with issuer NAV history and curator attribution (2026-07-17)
- feat: Add Circle USYC tokenised money-market fund support with official oracle NAV history and permissioned Teller flow metadata (2026-07-17)
- feat: Add Franklin Templeton Benji Ethereum tokenised-fund discovery, issuer reference-price history and curator metadata (2026-07-17)
- feat: Add read-only Centrifuge JTRSY Tranche tokenised-fund support (2026-07-17)
- feat: Add read-only WisdomTree WTGXX tokenised-fund coverage (2026-07-17)
- feat: Add read-only Superstate USTB tokenised-fund tracking, curator metadata and scoped historical backfill support (2026-07-17)
- feat: Add hardcoded Kinexys MONY tokenised-fund tracking with supply-only data and J.P. Morgan curator attribution (2026-07-17)
- feat: Add read-only Libeara CMTAT tokenised fund support for CUMIU and BELIF (2026-07-17)
- feat: Add Spiko USTBL tokenised-fund tracking with issuer Oracle NAV history and curator attribution (2026-07-17)
- feat: Add read-only Sygnum FILQ tokenised-fund support with supply-only history (2026-07-17)
- feat: Add read-only Theo thBILL tokenised-fund tracking and curator attribution (2026-07-17)
- feat: Add read-only Libeara ULTRA tokenised-fund tracking on Arbitrum with supply-only history (2026-07-17)
- feat: Backfill all reviewed Securitize funds with archive-block RedStone NAV reads and official cross-chain BUIDL deployments (2026-07-16)
- feat: Add off-chain Securitize NAV, share-price and TVL history sources with in-memory scanner enrichment (2026-07-16)
- feat: Backfill all supported Asseto products from its live registry using daily NAV history and skip chains without configured RPCs (2026-07-16)
- feat: Add read-only Asseto vault protocol support, public product, fee and role extraction, curator metadata, and blocked deposit manager (2026-07-16)
- feat: Add Securitize fund descriptions and curator attribution for selected DSTokens, including BCAP, COSX, SCI2 and PRTS (2026-07-16)
- feat: Replace whole-chain vault lead resets with generated protocol-specific migrations and add the targeted Securitize DSToken backfill helper (2026-07-16)
- feat: Add Securitize DS Protocol vault support with BUIDL DSToken detection, historical supply scanning and tokenised-fund vault notes (2026-07-16)
- feat: Publish Hypercore cleaned economic share prices from retained observations at up to four-hour granularity (2026-07-16)
- feat: Export Midas issuance-vault payment tokens as scanner denominations and add a manual payment-token audit script (2026-07-16)
- feat: Add Kiln OmniVault protocol metadata, documentation, feed registration and regression coverage (2026-07-15)
- feat: Add wstGBP vault support with hardcoded Ethereum discovery, NAV/share TVL history and Anvil-fork integration tests (2026-07-17)
- feat: Add Accountable vault synchronous deposits, self-controlled asynchronous redemption claims and historical settlement event scanning (2026-07-14)
- feat: Add handwritten Piku/Morini vault strategy descriptions and Piku detail links (2026-07-14)
- feat: Add Ember synchronous deposit and operator-finalised redemption manager, historical `RequestProcessed` settlement collection, and GuardV0/Lagoon Safe lifecycle support (2026-07-14)
- feat: Add pathUSD stablecoin classification, Tempo denomination-rate metadata and official packaged logo (2026-07-14)
- feat: Add Vault Street primeUSD tracking with a direct VaultBase adapter, hardcoded Ethereum discovery and PriceStorage historical NAV reader (2026-07-14)
- feat: Export vault deposit-manager capabilities, package Anvil fork probe results and provide a guarded deposit-probe refresh script (2026-07-13)
- feat: Add KiloEx Hybrid Vault protocol support with hardcoded BNB Chain and Base deployment detection (2026-07-13)
- feat: Add Piku curator attribution for USP and Morini Capital vaults using hardcoded Ethereum contract addresses (2026-07-13)
- feat: Add Midas strategy curator attribution for Fasanara, Apollo Crypto and Edge Capital vault products (2026-07-10)
- feat: Add Tempo chain metadata, Hypersync lookup, vault scanner scheduling and Docker RPC wiring (2026-07-10)
- feat: Add USDU Finance stablecoin metadata, Ethereum deployment, feed registration and symbol classification (2026-07-11)
- feat: Batch ERC-4626 vault settlement event scans by chain, track empty settlement scan watermarks, avoid per-chain raw price parquet rereads, and make settlement scan failures non-fatal for the vault scanner cycle (2026-07-10)
- feat: Expand Midas vault scanning to all registry-scannable products with custom feed fallback and explicit unscannable feed exclusions (2026-07-10)
- feat: Add a manual HyperEVM vault call probe and blacklist out-of-gas vaults that poison historical scanner Multicall3 batches (2026-07-10)
- feat: Add Midas vault protocol support with registry metadata, live NAV/share-price history scanning and fee-preserving lifetime metrics export (2026-07-10)
- feat: Add Frankencoin ERC-4626 savings vault protocol support with hardcoded Ethereum, Base and Gnosis svZCHF vault addresses (2026-07-09)
- feat: Add stale-NAV corrected historical share price reading for T3tris async vaults (2026-07-09)
- feat: Add Robinhood Chain metadata, Hypersync lookup, vault scanner scheduling and Docker RPC wiring (2026-07-09)
- feat: Add USDG Robinhood Chain metadata, official Paxos links and stablecoin rate chain aliases (2026-07-09)
- feat: Add T3tris ERC-4626 vault protocol support with custom lead-detection events, offchain metadata, protocol logos, fee/risk metadata and curator mappings (2026-07-06)
- feat: Mark Kinexys vault onchain deposits and redemptions as whitelist-only and unavailable to the general public (2026-07-06)
- fix: Treat IPOR Fusion vaults listed in the public app vault API as official even when they do not have sparse customisation metadata (2026-07-06)

- feat: Add broad new vault protocol coverage for [Aave v4 ERC-4626 spokes](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1119), [Aera](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1111), [Royco senior/junior tranches](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1063), [Ostium V1.5](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1066), [Mellow Core Vaults](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1163), [Kinexys JLTXX](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1188), [3Jane](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1102), [Domination Finance](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1055), [ForgeYields](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1032), [40acres](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/967), [CrystalClear](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1065), Inverse Finance, [Secured Finance](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/806) and [Liquid Royalty](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/837)

- feat: Expand native and perpetual vault data support across [Hyperliquid](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/946), [HyperCore](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/818), [GRVT and Lighter](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1089), and [Hibachi](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/969). This release adds high-frequency Hyperliquid collection, trade-history reconstruction, S3 archive backfill, HFT trader analytics, Google Sheets manual review sync, GRVT extended metadata, Lighter/GRVT curator attribution, Hibachi vault ingestion and richer vault metric exports

- feat: Add [Lighter integration for Lagoon and Guard deployments](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1140). Lighter deposits, withdrawals and pending-balance withdrawals can now be whitelisted in GuardV0 / TradingStrategyModuleV0, Safe-owned API keys can be registered through transaction-builder tooling, and the [Lagoon + Lighter mainnet lifecycle scripts](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1141) cover deposit, trading, withdrawal and redemption flows

- feat: Improve Lagoon, ERC-7540 and multichain deployment operations. [Lagoon async settlement tickets](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1110) can now be serialised and reconstructed across restarts, [pending deposit and redemption flow events](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1118) can be rediscovered from chain history, [multi-key asset-manager deployments](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/855) are supported, and [CCTP V2 event scanning](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1099) plus LI.FI gas-feeding utilities improve cross-chain vault operations

- feat: Add the [`eth_defi.currency_api` historical exchange-rate pipeline](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1158). Currency rates are scanned incrementally into DuckDB, scheduled as part of [`scan-vaults-all-chains`](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1161), exported and backed up with the vault artefacts, and the [default USD quote set](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1164) now includes EUR, GBP, JPY, AUD, BTC, ETH, SGD, TRY, CHF and CAD

- feat: Add [Core3 risk intelligence](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1053) to the vault scanner and JSON export pipeline. Core3 data is fetched into DuckDB, [mapped to vault protocol slugs](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1057), refreshed on a [24h scanner schedule](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1068), exported through R2 and [normalised into a top-level protocol-risk payload](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1075) for downstream consumers

- feat: Rework the vault export and scanner data pipeline. [Top-vaults JSON generation](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/945) is part of post-processing, public and private R2 uploads support [daily backups](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1026), [sticky append-biased export state](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1136) keeps previously accepted vaults visible through temporary data gaps, [sample data files](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/998) are published, and vault price pipelines now use [atomic writes](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1025), incremental cycle state and `written_at` timestamps

- feat: Expand [stablecoin](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/857) and denomination metadata. Stablecoin metadata now lives in YAML with logo and feed metadata, the scanner recognises [FIDD](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1107), [tGBP](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1157) and [several yield-bearing stablecoin derivatives](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1091), and [CoinGecko-backed denomination rate monitoring](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1143) can mark depegged denominations and blacklist affected vaults

- feat: Improve curator, protocol and feed metadata coverage. The release adds [manager-name curator attribution](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1123) for Euler, Morpho, Lagoon, GRVT and Lighter vaults; canonical feeder aliases; [richer short and long curator descriptions](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1081); many new curator records; and a [DuckDB-backed post feed pipeline](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/988) using X API v2, RSS and LinkedIn sources

- feat: Update the [GMX CCXT, Freqtrade and Lagoon integration](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1008) with liquidity-aware and collateral-aware market selection, shared async/sync market-loader disambiguation, REST / Reader / EventEmitter / Subsquid order-resolution fallbacks, persistent order keys across restarts, implemented fetch-trades support, [GMX Lagoon guard support for cancellation, update and claim multicalls](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1051), pre-flight rejection of markets that cannot accept the requested collateral, one bounded market-snapshot refresh before failing closed when collateral verification is unavailable, entry-price repricing for reduce-only closes so full closes do not leave dust positions, corrected order-state handling after restarts and partial data outages, non-market limit/stop orders protected from stale zombie cancellation, cache-miss timestamps based on block timestamps instead of block numbers, REST/on-chain market-cache revalidation, vanilla Freqtrade backtest behaviour for pairs with short candle history, and Sphinx-native GMX API docstrings

- fix: Improve scanner resilience against flaky data providers and rate limits. [HyperSync textual server rate limits](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1153) are retried, subprocess workers no longer storm RPC providers with [repeated chain ID checks](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1128), [HyperEVM scans](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1090) pin retries away from failing Goldsky consensus endpoints, [unsupported Morpho chains](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1132) are short-circuited, and transient RPC failures no longer wipe existing vault metadata

- fix: Improve transaction and accounting safety for live vault operations. [Nonce checks](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1135) now tolerate lagging fallback RPC nodes while preserving strict hot-wallet nonce ownership, [transaction receipt waits](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1097) are based on wall-clock confirmation time, [mainnet priority-fee floors](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1095) avoid slow inclusion, [HyperCore deposit verification](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1174) tolerates normal vault NAV drift, and exported vault JSON includes [token decimals](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1088) needed by consumers

- fix: Resolve several vault metric correctness issues. [Hyperliquid share-price reset cycles](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/804) are chain-linked, closed Hyperliquid vault deposits are detected correctly, [average utilisation](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/958) and deposit-closed reasons are exported, [period starts](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/869) are clamped to vault inception, [external TVL](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1046) can be stamped for offchain-only vaults, and [Lagoon false-positive detection](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/823) no longer crashes scans

- fix: Make feed and social collection more robust. [X list-member outages](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1086), suspended accounts, zero-result list timelines and [long note tweets](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1082) are handled without crashing scan loops or repeatedly retrying permanently bad accounts, while LinkedIn bridge failures can be auto-disabled with explicit metadata stamps

- refactor: Move shared HTTP retry support to [`eth_defi.logging_retry`](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1146) and normalise Core3 export placement. Shared retry logic is now reusable outside Velvet, and Core3 records moved from per-vault `other_data` into a top-level `core3_protocols` export keyed by protocol slug

- docs: Restore and improve generated documentation. [Read the Docs](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1113) now publishes pre-built HTML from GitHub Actions, and Python 3.13/3.14 Sphinx builds work through the [`standard-imghdr` backport](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1083)

# 1.1

- Add Symbiotic Core V2 vault detection, fee reading, metadata and documentation (2026-07-24)

- **Add: GMX Lagoon tutorial with testnet support, dynamic market resolution, and forward_eth keeper fee funding (2026-03-03)**
- **Add: GMX order cancellation for all order types**
- **Add: GMX fee and rebate data in CCXT**
- **Add: Lagoon guard configuration reading (2026-03-02)**
- **Add: Lighter vaults (2026-03-01, [#781](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/781))**
- Add Lagoon vault share claiming to `fund_lagoon_vault` and new `redeem_vault_shares()` testing helper for ERC-7540 async redemption flow (2026-03-01, [#780](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/780))
- **Fix: Refactor Safe guard to multiple separate contracts, harden security(https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/769))**
- **Add**: testnet mode (Arbitrum Sepolia + Base Sepolia) to multichain Lagoon deployment with CCTP bridging, testnet contract address resolution (2026-02-23)
- **Add: Parallel CCTP bridging (2026-02-23)**
- **Add: Per-chain LagoonConfig for multichain deployment(2026-02-23)**
- **Add: Hypercore native vault guard support with CoreWriter whitelisting (2026-02-23)
- **Add: GRVT (Gravity Markets) vaults (2026-02-20)**
- **Add: Ember protocol (2026-02-20, [#755](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/755))**
- **Add: Hyperliquid native vaults (2026-02-19)**
- **Add: Circle CCTP V2 cross-chain USDC transfer support with guard whitelisting and Lagoon vault integration (2026-02-15)**
- Fix: Auto-heal gaps in HyperSync timestamp collection on fast chains like Monad (2026-02-19, [#750](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/750))
- Fix: from ujson to orjson for faster JSON-RPC response decoding (2026-02-18)
- Add: Add Accountable Capital offchain metadata for vault descriptions, company info, and performance fees (2026-02-18)
- Fix: Accountable vault NAV calculation to use convertToAssets(totalSupply()) instead of totalAssets() which only returns idle liquidity (2026-02-18)
- Add: Deterministic cross-chain Safe deployment using CREATE2 via canonical SafeProxyFactory (2026-02-16)

# 1.0.2

- **Fix: Add 12% gas price buffer to EIP-1559 `maxFeePerGas` estimation to prevent L2 base fee race condition rejections on Arbitrum and similar chains (2026-02-12)**
- Extract GMX execution buffer constants and logic into dedicated `execution_buffer` module with comprehensive documentation (2026-02-12)
- Fix threading.Timer crash when HTTP timeout tuple leaks into web3 session cache eviction under high concurrency (2026-02-12)
- Fix Euler vault description crash when vault is not in Euler's GitHub labels metadata (2026-02-12)
- Lagoon vaults now return offchain description as notes when no manual notes are set (2026-02-12)
- Lagoon vault lockup estimation now uses average settlement time from offchain metadata (2026-02-12)
- Add: GMX Lagoon adapter with LagoonGMXTradingWallet to trade through vault instead of hot wallet (2026-02-11)
- Add: Guard contract GMX multicall validation with asset/market whitelisting and receiver checks (2026-02-11)
- Rename IPOR protocol to "IPOR Fusion" with slug `ipor-fusion` to match official branding (2026-02-11)
- Remove unreliable maxRedeem lock-up check from IPOR Fusion vaults (2026-02-11)

# 1.0.1

- Make pandas a required dependency instead of optional, as it is used across core modules (2026-02-11)
- Update README with pip, uv, installation instructions (2026-02-11)

# 1.0

- Full GMX support for CCXT and FreqTrade
- Remove web3.py v6 support, web3.py v7+ is now required, unblocking installation compabilit with `uv` and other Python package managers (2026-02-11)

# 0.41

- Fix: Autopool (Tokemak / AUTO Finance) vaults no longer crash on `previewRedeem()` revert — `AutoPoolDepositManager` bypasses it and estimates redemption value via share price; generic `estimate_4626_redeem()` also catches reverts as a safety net (2026-02-11)
- Fix: Guard contract now validates Umami non-standard ERC-4626 deposit/redeem selectors instead of reverting with "Unknown function selector" (2026-02-10)
- Add: Lagoon vault offchain metadata - fetch per-vault descriptions and curator info from Lagoon's web app API, with disk and in-process caching (2026-02-10)
- Update: Upgrade Docker images and ReadTheDocs from Python 3.11 to 3.12; fix `datetime.utcnow()` deprecation for forward compatibility (2026-02-10)
- Add: Archive node verification for `launch_anvil()` / `fork_network_anvil()` - new `archive=True` parameter validates RPC can access historical blocks before forking, with `ArchiveNodeRequired` exception including HTTP response headers for debugging (2026-02-10)
- Add: Lending protocol utilisation metrics (`available_liquidity`, `utilisation`) for vault scanning and historical readers across Gearbox, Euler, Morpho, IPOR, and Llama Lend protocols (2026-02-09)
- Fix: Replace deprecated `datetime.utcnow()` and `pd.Timestamp.utcfromtimestamp()` with Python 3.12+ compatible alternatives (2026-02-08)
- Add: New protocol: [sBOLD](https://tradingstrategy.ai/vaults/protocols/sbold) - yield-bearing tokenised representation of deposits into Liquity V2 Stability Pools by K3 Capital (2026-02-08)
- Fix: Multi-chain vault scanner now captures and displays exceptions per chain instead of crashing, with full tracebacks printed before the final dashboard (2026-02-05)

# 0.40

- Update: Relax NumPy version constraint from `<2` to `<3` to allow NumPy 2.x (2026-02-05)
- Add: New protocol: [BaseVol](https://tradingstrategy.ai/vaults/protocols/basevol) - onchain options protocol with AI-managed yield vaults on Base (2026-02-05)
- Add: Cloudflare Pages documentation hosting with custom domain `web3-ethereum-defi.tradingstrategy.ai` (2026-02-03)
- Add: [Derive.xyz](https://www.derive.xyz/) perpetuals and options DEX integration with session key authentication and account balance reading (2026-02-03)
- Fix: ERC-4626 core result processing gracefully handles missing `total_supply` and `total_assets` calls instead of crashing with asserts (2026-02-02)
- Fix: Broken vault contracts filtering in `scan_historical_prices_to_parquet` now properly applies to all subsequent code instead of being silently ignored (2026-02-02)
- Add: Vault state fields (`max_deposit`, `max_redeem`, `deposits_open`, `redemption_open`, `trading`) to historical vault reads with protocol-specific readers for Gains/Ostium, D2 Finance, and Plutus (2026-01-31)
- Add: New protocol: [Frax Finance](https://tradingstrategy.ai/vaults/protocols/frax-finance) - Fraxlend lending pair vault on Ethereum (2026-01-28)
- Add: [YieldFi](https://tradingstrategy.ai/vaults/protocols/yieldfi) yUSD vault on Ethereum (2026-01-28)
- Add: [Gearbox](https://tradingstrategy.ai/vaults/protocols/gearbox) PoolV3 GHO vault on Ethereum mainnet with `poolQuotaKeeper()` detection for older deployments (2026-01-27)
- Add: `remove_inactive_lead_time()` function to remove initial inactive period from vault price history where total supply hasn't changed (2026-01-26)
- Add: New protocol: [Yo](https://tradingstrategy.ai/vaults/protocols/yo) - decentralised yield optimisation platform with multi-chain asset allocation on Ethereum (2026-01-24)
- Add: New protocol: [aarnâ](https://tradingstrategy.ai/vaults/protocols/aarna) - Agentic Onchain Treasury (AOT) protocol using AI agents for DeFi management on Ethereum (2026-01-23)
- Add: [YieldFi](https://tradingstrategy.ai/vaults/protocols/yieldfi) vyUSD vault on Base and yUSD vault on Ethereum (2026-01-23)
- Add: New protocol: [Avant](https://tradingstrategy.ai/vaults/protocols/avant) - decentralised stablecoin protocol on Avalanche with savUSD staking vault (2026-01-19)
- Add: New protocol: [Renalta](https://tradingstrategy.ai/vaults/protocols/renalta) - yield protocol on Base blockchain with unverified smart contract source code (2026-01-19)
- Add: New protocol: [infiniFi](https://tradingstrategy.ai/vaults/protocols/infinifi) - on-chain fractional reserve banking protocol with siUSD liquid staking vault on Ethereum (2026-01-18)
- Add: [Spark](https://tradingstrategy.ai/vaults/protocols/spark) spUSDT (Spark Savings USDT) vault on Ethereum (2026-01-18)
- Add: [Sky](https://tradingstrategy.ai/vaults/protocols/sky) sDAI (Savings DAI) vault on Ethereum (2026-01-18)
- Fix: YieldNest protocol detection now uses hardcoded address for ynRWAx vault on Ethereum, with fixed maturity date (15 Oct 2026) and vault-specific notes (2026-01-18)
- Add: New protocol: [Sentiment](https://tradingstrategy.ai/vaults/protocols/sentiment) - decentralised leverage lending protocol with SuperPool vault aggregators on HyperEVM (2026-01-18)
- Add: New protocol: [Hyperlend](https://tradingstrategy.ai/vaults/protocols/hyperlend) - Wrapped HLP vault on HyperEVM for tokenised HyperLiquidity Provider (2026-01-18)
- Add: New protocol: [USDX Money](https://tradingstrategy.ai/vaults/protocols/usdx-money) - synthetic USD stablecoin protocol with sUSDX staking vault (2026-01-16)
- Add: New protocol: [Fluid](https://tradingstrategy.ai/vaults/protocols/fluid) - DeFi liquidity layer by Instadapp with ERC-4626 compliant fToken lending vaults (2026-01-16)
- Add: New protocol: [HypurrFi](https://tradingstrategy.ai/vaults/protocols/hypurrfi) - lending market on HyperEVM for leveraged yield strategies (2026-01-16)
- Add: New protocol: [Dolomite](https://tradingstrategy.ai/vaults/protocols/dolomite) - next-generation DeFi lending and borrowing platform on Arbitrum (2026-01-16)
- Add: New protocol: [YieldNest](https://tradingstrategy.ai/vaults/protocols/yieldnest) - automated liquid restaking with AI-enhanced strategy optimisation on Ethereum and BSC (2026-01-15)

# 0.39

- Add: `get_safe_cached_latest_block_number()` function to work around broken JSON-RPC providers with time-based caching (2026-01-13)
- Optimisation: Chain-based filtering for `create_probe_calls()` - skips protocol-specific probes on chains where protocols aren't deployed, reducing unnecessary RPC calls (2026-01-13)
- Add: New protocol: [Accountable Capital](https://tradingstrategy.ai/vaults/protocols/accountable) - blockchain-based financial verification vaults on Monad (2026-01-13)
- Add: New protocol: [Brink](https://tradingstrategy.ai/vaults/protocols/brink) - yield-bearing vaults on Mantle with modified ERC-4626 events (2026-01-12)
- Add: [Morpho Vault V2](https://tradingstrategy.ai/vaults/protocols/morpho) adapter-based architecture support (2026-01-12)
- Fix: GMX CCXT limit order tests and price sanity test flakiness - added `get_mock_oracle_price()` helper for fork tests, fixed ticker cache mutation, and updated examples to use mock oracle prices (2026-01-13)
- Add: [YieldFi](https://tradingstrategy.ai/vaults/protocols/yieldfi) yUSD vault on Arbitrum (2026-01-12)
- Add: New vault type: [Mainstreet Finance](https://tradingstrategy.ai/vaults/protocols/mainstreet-finance) Staked msUSD vault on Ethereum (2026-01-12)
- Add: New protocol: [Singularity Finance](https://tradingstrategy.ai/vaults/protocols/singularity-finance) - AI-powered DeFi yield vaults on Base (2026-01-12)
- Fix: ResourceWarning for unclosed sockets and subprocess handles in `eth_defi.utils` (2026-01-07)
- Add: New vault type: [Spectra](https://tradingstrategy.ai/vaults/protocols/spectra) ERC4626 wrapper (sw-earn) on Monad (2026-01-07)
- Add: New protocol: [Curvance](https://tradingstrategy.ai/vaults/protocols/curvance) - next-generation DeFi lending protocol on Monad and other chains (2026-01-07)
- Add: New protocol: [Resolv](https://tradingstrategy.ai/vaults/protocols/resolv) - delta-neutral stablecoin protocol with wstUSR vault (2026-01-07)
- Add: New protocol: [YieldFi](https://tradingstrategy.ai/vaults/protocols/yieldfi) - Web3 asset management platform with vyToken vaults (2026-01-07)
- Add: New vault type: [CAP](https://tradingstrategy.ai/vaults/protocols/cap) AaveV3Lender USDC vault on Ethereum (2026-01-07)

# 0.38

- Add: Claude Code skill for post-processing vault protocol logos using Nano Banana AI (2026-01-06)
- Add: New protocol: [Mainstreet Finance](https://tradingstrategy.ai/vaults/protocols/mainstreet-finance) - synthetic USD stablecoin ecosystem on Sonic (2026-01-05)
- Add: New protocol: [Gearbox](https://tradingstrategy.ai/vaults/protocols/gearbox) - composable leverage protocol lending pools (2026-01-05)
- Add: New vault type: [Maple Finance](https://tradingstrategy.ai/vaults/protocols/maple) AQRU Pool - Real-World Receivables vault (2026-01-05)
- Add: New protocol: [Spectra](https://tradingstrategy.ai/vaults/protocols/spectra) USDN Wrapper - ERC4626 wrapper for WUSDN (SmarDex) (2026-01-05)
- Add: New protocol: [Altura](https://tradingstrategy.ai/vaults/protocols/altura) - multi-strategy yield protocol on HyperEVM (2026-01-05)
- Add: New protocol: [Yuzu Money](https://tradingstrategy.ai/vaults/protocols/yuzu-money) - overcollateralised stablecoin protocol on Plasma chain (2026-01-05)
- Add: [cSigma Finance](https://tradingstrategy.ai/vaults/protocols/csigma-finance) cSuperior Quality Private Credit vault (2026-01-05)
- Add: New protocol: [ETH Strategy](https://tradingstrategy.ai/vaults/protocols/eth-strategy) - DeFi treasury protocol with ESPN vault (2026-01-05)
- Add: New protocol: [ZeroLend](https://tradingstrategy.ai/vaults/protocols/zerolend) - multi-chain DeFi lending with Royco integration (2026-01-05)
- Add: Claude Code skill for identifying vault protocols (2026-01-05)
- Add: New protocol research: ZeroLend Royco wrapped vault (2026-01-05)
- Add: New protocol: [Royco Protocol](https://tradingstrategy.ai/vaults/protocols/royco) - incentivised ERC-4626 vault wrappers (2026-01-05)
- Add: Claude Code support
- Add: New chain: Monad
- Add: New protocol: [CAP](https://tradingstrategy.ai/vaults/protocols/cap) (Covered Agent Protocol)
- Add: New protocol: [Foxify](https://tradingstrategy.ai/vaults/protocols/foxify) (Sonic chain)
- Add: New protocol: [Liquid Royalty](https://tradingstrategy.ai/vaults/protocols/liquid-royalty) (Berachain)
- Add: New protocol: [cSigma Finance](https://tradingstrategy.ai/vaults/protocols/csigma-finance) (Ethereum)
- Add: New protocol: [Spark](https://tradingstrategy.ai/vaults/protocols/spark) (Ethereum)
- Add: New vault type: [Yearn](https://tradingstrategy.ai/vaults/protocols/yearn) Morpho Compounder strategy
- Add: New protocol: [Teller](https://tradingstrategy.ai/vaults/protocols/teller) (Base)
- Add: New protocol: [Deltr](https://tradingstrategy.ai/vaults/protocols/deltr) (Ethereum)
- Add: New protocol: [Upshift](https://tradingstrategy.ai/vaults/protocols/upshift) (Ethereum)
- Add: New protocol: [Sky](https://tradingstrategy.ai/vaults/protocols/sky) (Ethereum) - formerly MakerDAO, stUSDS and sUSDS vaults
- Add: New protocol: [Maple Finance](https://tradingstrategy.ai/vaults/protocols/maple) - syrupUSDC and syrupUSDT vaults
- Add: New protocol: [Centrifuge](https://tradingstrategy.ai/vaults/protocols/centrifuge) - RWA tokenisation and financing with ERC-7540 liquidity pools
- Add: New protocol: [Ethena](https://tradingstrategy.ai/vaults/protocols/ethena) - sUSDe synthetic dollar staking vault
- Add: New protocol: [Decentralized USD](https://tradingstrategy.ai/vaults/protocols/decentralized-usd) (USDD) - sUSDD savings vaults on Ethereum and BNB Chain
- Add: New protocol: [Term Finance](https://tradingstrategy.ai/vaults/protocols/term-finance) - fixed-rate DeFi lending via auction-based matching
- Add: New protocol: [EulerEarn](https://tradingstrategy.ai/vaults/protocols/euler) - Metamorpho-based yield aggregator on Euler Vault Kit
- Fix: Various RPC error code workarounds (Monad, Arbitrum, Hyperliquid)

# 0.37

- Add: USDT and other token symbol normalisation in `normalise_token_symbol()`
- Add: New Protocol: Gyroscope
- Add: GMX CCXT/FreqTrade live trading initial implementation
- Add: New vault performance metrics calculations
- Fix: Various RPC issue workaround and fixes

# 0.36

- Add: GMX CCXT/FreqTrade integrat ion
- Add: Rewrite block timestamp cache to use DuckDB and Hypersync
- Fix: Multiple RPC issue workarounds
- Fix: Make `launch_anvil()` multi process locked, as likely Anvil has some internal conditions
- Fix: Various vault data issue workarounds

# 0.35

- Add: Initial skeleton for GMX CCXT adapter
- Add: New protocol: [Silo Finance](https://tradingstrategy.ai/vaults/protocols/silo-finance)
- Add: New protocol: [Summer.fi Earn](https://tradingstrategy.ai/vaults/protocols/summer-fi)
- Add: New protocol: [Curve LLAMMA](https://tradingstrategy.ai/vaults/protocols/llamma)
- Add: Net/gross vault fee analysis
- Fixes: Multiple RPC and workaround fixes for reading vault onchain data

# 0.34

- Add: New protocol: [Plutus](https://tradingstrategy.ai/vaults/protocols/plutus)
- Add: New protocol: [D2 Finance](https://tradingstrategy.ai/vaults/protocols/d2-finance)
- Add: New protocol: [Umami Finance](https://tradingstrategy.ai/vaults/protocols/umami)
- Add: New protocol: [Untangled Finance](https://tradingstrategy.ai/vaults/protocols/untangle-finance)
- Add: New protocol: [Harvest Finance](https://tradingstrategy.ai/vaults/protocols/harvest-finance)
- Add: New protocol: [Yearn Finance](https://tradingstrategy.ai/vaults/protocols/yearn)
- Add: New protocol: [Goat protocol](https://tradingstrategy.ai/vaults/protocols/goat-protocol)
- Add: New protocol: [USDai](https://tradingstrategy.ai/vaults/protocols/usdai) protocol and StakedUSDai vault
- Add: New protocol: [AUTO Finance](https://tradingstrategy.ai/vaults/protocols/auto-finance) (prev. Tokemak)
- Add: New protocol: [NashPoint](https://tradingstrategy.ai/vaults/protocols/nashpoint)
- Add: Vault protocol fee classification (internal/external/feeless)
- Add: Vault fees and net profit calculations
- Add: `get_block_timestamps_using_hypersync()`
- Add: Expand `TradingStrategyModuleV0` to cover ERC-7540 and Gains deposit/rdeem
- Add: Guard updates: Whitelist Lagoon vault deposits into other ERC-7540 vaults (Lagoon vaults)
- Add: Guard updates: Whitelist Lagon vault deposits into Gains/Ostium
- Add: Docker image to run the ERC-4626 vault scanner
- Fix: Lagoon has changed their vault factory ABI
- Add: Use normal JSON-RPC eth_getLogs to discover vaults for chains not supported by Hypersync
- Add: Rearchitecture the vault discovery logic a bit, add resuming the scan
- Add: Euler offchain vault metadata support
- Add: Get Aave v3 liquidations across multiple chains using HyperSync
- Add: Native multicall support to TradingStrategtModuleV0 to allow more efficient
- Add: Safe propose_transaction()
- Add: Example tutorial how to analyse Aave liquidations

# 0.33

- Migrate to Web3.py 7.x with the optional Web3 6.x dependency available. See [README](README.md) for updated installation instruction details.
- Add: Support `swapExactTokensForTokensSupportingFeeOnTransferTokens` in GuardV0 and `swap_with_slippage_protection()`
- Add: `VaultDepositManager` interface which abstracts deposit/redeem process over different vaults: ERC-4626, ERC-7540, Gains-like
- Add: [Initial support for Gains](https://web3-ethereum-defi.tradingstrategy.ai/vaults/gains/index.html)
- Add: [Initial support for Ostium](https://web3-ethereum-defi.tradingstrategy.ai/vaults/gains/index.html)
- Fix: Custom gas limit fixes needed for Base, Mantle

# 0.32

- Last release before Web3.py 7.x update
- Add: [Token Risk API by Hexen](https://hexens.io/solutions/token-risks-api/)
- Add: Vault 1h price scanning and cleaning pipeline
- Add: Move a lot of vault analysis functionality to their own Python modules, instead of copy-pasting in notebook to improve documentation and reusability
- Add: Lagoon contract size fizes
- Add: Customise Anvil `--code-size-limit`
- Add: `check_etherscan_api_key()` to do a pre-flight check your Etherscan API key works
- Add: Lagoon custom deployments for BNB Chain and Mode
- Fix: `TradingStrategyModuleV0` Zodiac module contract size for deployment
- Fix: [Vault share price for gTrade (Gains Network) and other vaults using non-standard formula which is not total assets / total supply](https://web3-ethereum-defi.readthedocs.io/tutorials/erc-4626-single-vault.html)

- Add: `get_tx_broadcast_data` is added to get raw transaction bytes using both versions web3py i.e. `v6` & `v7`

# 0.31

- Add: Lagoon vault guard re-deployment against an existing vault
- Add: ERC-7540 flag on `ERC4626Vault`, disable functions that are on ERC-4262 but not 7540
- Add: Gnosis Safe Anvil mainnet fork transaction simulation, when you do not all private keys of Gnosis Safe multisig co-signers
- Add: `ignore_error` flag for `eth_call` in fallback/retry middleware. Allow the caller to signal that it is normal for `eth_call` request to fail, and retries should not be ignored, or the failure should not be logged
- Add: [ERC-4626 deposit and redeem workflow improvements, tutorial](https://web3-ethereum-defi.readthedocs.io/tutorials/erc-4626-deposit-redeem.html)
- Add: `disable_safe_module()` for Safe multisigs
- Add: Support accessing IPOR redemption delay
- Add: Support Etherscan-style ABI files that are just a JSON list of ABI items, not a full ABI dictionary
- Add: `detect_vault_features(address)` to easily detect arbitrary vaults
- Add: Ruff linting of the code
- Add: `fetch_block_timestamps_multiprocess()`: fast block timestamp prefetch for dRPC and legacy RPC
- Add: `read_multicall_historical_stateful()`: Read historical data using multicall with reading state and adaptive frequency filtering
- Add: Support for ERC-4626 historical vault reads with adaptive frequency per vault
- Add: Upgrade [Lagoon](https://web3-ethereum-defi.readthedocs.io/api/lagoon/index.html) compatibility to v0.5.0 vault smart contracts

# 0.30

- Add: GMX support
- Add: ERC-4626 APY calculation, both live and historical
- Add: Gnosis Safe guard support for ERC-4626 vaults using [TradingStrategyModuleV0](https://github.com/tradingstrategy-ai/web3-ethereum-defi/tree/master/contracts/safe-integration) Zodiac module
- Add: [More ERC-4626 tutorials](https://web3-ethereum-defi.readthedocs.io/tutorials/index.html)
- Update: Stablecoin token lists

# 0.29.1

- Add: ERC-4626 deposit/redeem
- Add: ERC-4626 vault flow transaction analysis
- Add: ERC-4626 share price redemption estimator
- Fix: Upgrade Velvet vault swap API to their new version, old API no longer works
- Bump dependencies, inc. Plotly

# 0.29

- Add: Abstract ERC-4626 vault base class out from Lagoon implementation
- Add: Multicall historical reader
- Add: ERC-4626 automatic discovery onchain
- Add: ERC-4626 vault type classification
- Add: ERC-4626 historical price reading
- Add: IPOR vault support
- Add: Morpho vault support
- Add: `eth_defi.token.TokenDiskCache`
- Add: `get_last_headers()`: Expose JSON-RPC server HTTP reply headers in every JSON-RPC call, to allow debugging RPC providers like dRPC
- Add new chain support: Abstract, Optimism, Celo, ZKSync, Gnosis chain, Soneium, Zora, Hyperliquid, Blast, Mantle, Unichain, Berachain
-

# 0.28.1

- Expose `TokenSnifferError.status_code` attribute so clients can handle sniffer errors

# 0.28

- Add: Google Cloud HSM hardware wallet support in `eth_defi.gcloud_hsm_wallet`
- Add Multicall3 support in `multicall_batcher` module
- Add `SwapRouter02` support on Base for doing Uniswap v3 swaps
- Add Uniswap V3 quoter for the valuation
- Add `buy_tokens()` helper to buy multiple tokens once, automatically look up best routes
- Fix: Base MEV protected broadcast failed
- Add: Integrate `TradingStrategyModuleV0` module to Gnosis Safe-based protocols using Zodiac module. Mainly needed for Lagoon vaults, but can work for others: vanilla Safe, DAOs.
- Change: Default to Anvil 0.3.0, Cancun EVM hardfork

# 0.27

- Add: Support for [Velvet Capital vaults](https://www.velvet.capital/)
- Add: Support for [Lagoon vaults](https://lagoon.finance/)
- Add: Support for Gnosis Safe [Lagoon vaults](https://safe.global/) via `safe-eth-py` library integration
- Add: Vault abstraction framework to easily work with different onchain vaults. Abstract away vault interactions to its own encapsulating interface.
- Add: `wait_and_broadcast_multiple_nodes_mev_blocker()` for [MEV Blocker](https://mevblocker.io) - because the tx
  broadcast must be sequential
- Add: `fetch_erc20_balances_multicall` and `fetch_erc20_balances_fallback` read multiple ERC-20 balances using Multicall library
- Add: `QuoterV2` support for Uniswap v3 - needed to get Base prices
- Change `launch_anvil()` to use latest hardfork by default instead of `london`
- Various smaller bug fixes and optimisations

# 0.26.1

- Add: TokenSniffer API wrapper with a persistent cache
- Add: Enzyme vault deployments on Arbitrum
- Add: Custom cache interface support for `CachedTokenSniffer()`

# 0.26

- Add: dRPC `x-drpc-provider-id` header support for troubleshooting issues with decentralised node providers
- Fixed: Whitelist HTTP 403 Forbidden for dRPC as a retryable error
- Add: `wait_and_broadcast_multiple_nodes(inter_node_delay)` to fix Alchemy https://github.com/ethereum/go-ethereum/issues/26890
- Internal change: Move `deploy_guard()` to its own function and refactor Enzyme vault deployment to more manageable
- Dependencies: Numpy < 2.x for now as it breaks too much stuff, updating dependencies is a headache
- Add and fixed: Various logging and diagnostics lines
- Fixed: [Uniswap Subgraphs now require an API key](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/215)

# 0.25.7

- Update Aave deploymenet list

# 0.25.6

- Add Aave v2 event reader support

# 0.25.5

- Handle HTTP 410 retryable, as returned by dRPC

# 0.25.4

- Make it possible to deploy in-house contracts without installing Enzyme toolchain:
  node.js, hardhat and node-gyp were un-co-operative. Instead, now we just flatten out Enzyme sol
  files and store them in the source tree as copies.
- Improved error messages for `GuardV0`
- Handle HTTP 520 retryable, as returned by Alchemy JSON-RPC
- Handle `ValueError: {'code': -32000, 'message': 'execution aborted (timeout = 5s)'}` as returned by Alchemy RPC

# 0.25.3

- Improve graphql support check in `has_graphql_support()`

# 0.25.2

- Handle HTTP 525 retryable, as returned by Alchemy JSON-RPC

# 0.25.1

- Add: `VaultPolicyConfiguration.shares_action_timelock` Have a safe redemption time lock on Enzyme vault deployments
- Add: [header not found](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/201) in retryable exceptions

# 0.25

- Bump web3.py to 6.12.x
- Add Foundry and Forge integration: `deploy_contract_with_forge()`
- Add initial Etherscan integration
- Add [Terms of Service acceptance manager integration](https://github.com/tradingstrategy-ai/terms-of-service)
- Add GuardV0 and SimpleVaultV0 implementations for creating safe automated asset managers
- Add support for Enzyme policies
- Added GuardV0 support for Enzyme vaults and generic adapters
- Add `get_native_token_price_with_chainlink()` to easily convert native token prices to USD\
- Add 1delta price estimation helper `OneDeltaPriceHelper`
- Add `fetch-all-vaults.py` export all Enzyme vaults from the chain to a CSV file
- Add `deploy_generic_adapter_vault` for correctly configured policy and safe vault deployment
- Add Enzyme vault deployment tutorial
- Improve logging in `wait_and_broadcast_multiple_nodes` for post-mortem analysis
- `hash(SignedTransactionWithNonce)` now is `SignedTransactionWithNonce.hash`, Ethereum transaction hash
- Improve various utility functions
- Fix issues cleaning AST information from Enzyme contracts on certain UNIX shells
- Fix log message in the fallback provider that if we have only a single
  provider don't call error handling "switching"
- Fix Sphinx dependencies to be dev dependencies

# 0.24.6

- Fix: invalid None check for sign_bound_call_with_new_nonce"
- Fix: Python pinning to 3.12.x

# 0.24.5

- Fix: `HotWallet.sign_bound_call_with_new_nonce` tries to avoid calling broken Web3 gas estimation
  machine if the gas parameters are already given as the arguments
- Fix: Raise `OutOfGasFunds` in `_broadcast_multiple_nodes` and
  avoid transaction broadcast retry if we do not have gas money
- Fix: Don't swallow nonce errors and chain id errors in `broadcast_multiple_nodes`
- Fix type normalisation of `tx_hash` in `fetch_transaction_revert_reason`

# 0.24.4

- Figure out how to tackle Anvil unreliability issues
- Mark `evm_mine` JSON-RPC method not retryable
- Fix `anvil.mine()` without parameters do not attempt to guess next block timestamp, as this
  was wrong under a load, probably due to Anvil's internal race conditions
- Add `is_retryable_http_exception(method, params)` to allow decide the retry of a JSON-RPC request based
  on its inputs, not just the output exception
- Add `eth_defi.timestamp.get_latest_block_timestamp()`
- Add `eth_defi.timestamp.get_block_timestamp()`

# 0.24.3

- Change 1delta `close_short_position()` API to be able to
  be able to specify the amount of collateral to withdraw

# 0.24.2

- Add `is_anvil(web3)` method
- Add `fetch_erc20_balances_by_token_list(decimalise=True)` to
  get multiple token balances with decimal conversaion
  as a batch operation
- Fix: `set_block_tip_latency()` defauts to 0 when
  connected to `create_multi_provider_web3` to simplify testing
- Remove LlamaNodes from Github CI configuration as was causing too much maintenance
  work and random failures

# 0.24.1

- Unpin some dependencies to make package installation easier

# 0.24

- Debian Bullseye and pyenv was picking up old web3-ethereum-defi version
- Create a Docker script to check installation on Debian Bullseye
- This did not then use the correct version of [safe-pysha3](https://github.com/5afe/pysha3), but picked up the old pysha3 package
- Make `pyproject.toml` to say we are compatible all they way to Python 3.12
- [pkgutil compatibility fixes](https://stackoverflow.com/questions/77364550/attributeerror-module-pkgutil-has-no-attribute-impimporter-did-you-mean).
- [Upgrade to Pandas 2.x](https://github.com/pandas-dev/pandas/issues/53665), needed for Python 3.12 compatibility
- Upgrade to the latest Web3.py 6.x version
- Python 3.12 changes `ast` module and this has breaking changes with `eth_trace` library. Workaround them.
- Disable `test_fallback_double_fault` because new Web3.py does not like `MagicMock` results
- Bump to `zope.dottedname` 6.0 needed [for Python 3.11 compatibility](https://pypi.org/project/zope.dottedname/)

# 0.23.2

- Fix installation error on Debian Bullseye and Python 3.11: `fatal error: pystrhex.h: No such file or directory`
- Bump compatibility all the way up to Python 3.12

# 0.23.1

- Feature: Add 1delta integration position handlers

# 0.23

- Various improvements when working with low quality JSON-RPC nodes
- Uniswap v3 price tutorial is now runnable with low quality nodes
- API chance: `fetch_erc20_details(cache)` has now an internal cache, implemented
  with Python's cachetools package.
- Add: `static_call_cache_middleware` to reduce the amount of `eth_chainId` API calls
- Add: `TrackedLazyTimestampReader` to help working with slow nodes
- Add: `MultiProviderWeb3.get_api_call_counts` to see JSON-RPC API call stats across all providers
- Fix: `swap_with_slippage_protection(max_slippage)` is BPS
- API change: `swap_with_slippage_protection(max_slippage=15)` - change the default Uniswap v3
  trade slippage tolerance from (unrealistic) 0.1 BPS to 15 BPS.
- Fix: The madness of JSON-RPC providers abuse the error code `-32000`.
  We check for _error message_ now instead of error code.
- Internal change: When reading events, only notify progress bar when we have an event hit,
  to avoid unnecessary `eth_getBlockByNumber` calls for timestamps.

# 0.22.30

- API change: Handle `wait_and_broadcast_multiple_nodes()` so that it will attempt
  to retry multiple providers multiple times before raising the last exception

# 0.22.29

- Add `launch_anvil(fork_block_number)` option to create mainnet works on a specific block number.
  Naturally works only with archive nodes.
- API change: If all providers fail in `wait_and_broadcast_multiple_nodes()`,
  raise the exception from the last provider.

# 0.22.28

- More retryable JSON-RPC errors whitelisted. Now `ValueError: {'code': -32701, 'message': 'Please specify address in your request or, to remove restrictions, order a dedicated full node here: https://www.allnodes.com/bnb/host'}`.

# 0.22.27

- More retryable JSON-RPC errors whitelisted. Now `{'code': -32005, 'message': 'limit exceeded'}`.

# 0.22.26

- Add `eth_defi.confirmation.check_nonce_mismatch` to verify our signed transactions
  have good nonces based on on-chain data
- Add `wait_and_broadcast_multiple_nodes(check_nonce_validity)` and by default
  try to figure nonce issues before attemping to broadcast transactions

# 0.22.25

- Internal change: Increased logging for transaction broadcast issues
- Internal change: more aggressive change reading nodes in multi-node tx broadcast

# 0.22.24

- Internal change: more verbose logging for `wait_and_broadcast_multiple_nodes`

# 0.22.23

- API change: add `fetch_erc20_balances_by_token_list(block_identifier)`

# 0.22.22

- Add: `wait_and_broadcast_multiple_nodes` to work around transaction broadcasts and confirmations failing on LlamaNodes
- Fix: First workaround for `JSON-RPC error: {'code': -32003, 'message': 'max priority fee per gas higher than max fee per gas'}` in `eth_defi.gas`

# 0.22.21

- Don't pin down `pyarrow` version to make it easier to use different Arrow
  reading backends

# 0.22.20

- Add `eth_defi.provider.broken_provider.get_almost_latest_block_number()`
  for developer ergonomics when working with Ankr and LlamaNodes
- If using `FallbackProvider` switch node providers in `wait_transactions_to_complete`
  because Ankr and LlamaNodes low service quality issues

# 0.22.19

- Work around `web3.exceptions.BlockNotFound` with LlamaNodes.com

# 0.22.18

- Added `ChunkedEncodingError` to automatically retryable errors.
  This error happens on LlamaNodes.com and is likely a quality of a service issue
  on their behalf.

# 0.22.17

- Make testing and `launch_anvil` distrubuted safe by randomising Anvil localhost port it binds.
  Test now run in few minutes instead of tens of minutes. Tests must be still run with
  `pytest --dist loadscope` as individual test modules are not parallel safe.
- Add `eth_defi.broken_provider.set_block_tip_latency()` to control the default delays
  for which we expect the chain tip to stabilise.

# 0.22.16

- Work around `BadFunctionCallOutput`: Insufficient bytes exception: A special case of eth_call returning an empty result.
  This happens if you call a smart contract for a block number
  for which the node does not yet have data or is still processing data.
  This happens often on low-quality RPC providers (Ankr)
  that route your call between different nodes between subsequent calls, and those nodes
  see a different state of EVM.
  Down the line, not in the middleware stack, this would lead to `BadFunctionCallOutput` output. We work around this by detecting this condition in the middleware stack and triggering the middleware fall-over node switch if the condition is detected.
- Set `FallbackProvider` to have the default `4` blocks latency for all `latest` calls,
  in `get_default_block_tip_latency()` so that fail over switches are more robust.

# 0.22.15

- Fix [FallbackProvider](https://web3-ethereum-defi.readthedocs.io/api/provider/_autosummary_provider/eth_defi.provider.fallback.html) to work with [certain problematic error codes](https://twitter.com/moo9000/status/1707672647264346205)
- Log non-retryable exceptions in fallback middleware, so
  there is better diagnostics why fallback fails
- Add `HotWallet.fill_in_gas_estimations()`

# 0.22.14

- Add `{'code': -32043, 'message': 'Requested data is not available'}` to RPC exceptions where we assume it's
  an error we can either resume or switch to the next node provider. This error was encoureted with `eth_getLogs`
  when using LlamaNodes.

# 0.22.13

- Allow passing `request_kwargs` to [create_multi_provider_web3](https://web3-ethereum-defi.readthedocs.io/api/provider/_autosummary_provider/eth_defi.provider.multi_provider.create_multi_provider_web3.html#eth_defi.provider.multi_provider.create_multi_provider_web3)
- When setting up [TunedWeb3Factory](https://web3-ethereum-defi.tradingstrategy.ai/api/event_reader/_autosummary_event_reader/eth_defi.event_reader.web3factory.TunedWeb3Factory.html) use `create_multi_provider_web3` to set up the connections
  instead pooled threads and processed
- Switch to ujson for JSON-RPC decoding by default with `create_multi_provider_web3`
- Fix `test_block_reader` tests

# 0.22.12

- Retry [nonce too low errors](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/153),
  (related to LLamaNodes).

# 0.22.11

- Add `eth_defi.provider.llamanodes` and work around issues with LlamaNodes.com

# 0.22.10

- Move Ankr specific functionality to its own `eth_defi.provider.ankr` module
  that will see more changes in the future

# 0.22.9

- Add `eth_defi.rpc.broken_provider` for workaround for the quirks and features of different JSON-RPC providers
- Ankr workaround for `BlockNotFound` exception.

# 0.22.8

- Add: Aave v3 reserve data queries
- Add: More logging to `swap_with_slippage_tolerance` for Uniswap v3 to diagnose failed trades

# 0.22.7

- Fix: Decimal place adjustment when calculating Uniswap v3 fees

# 0.22.6

- Fix: Aave v3 event reader dealing with different
  block number formats from JSON-RPC nodes

# 0.22.5

- Add: Uniswap v3 LP fees are now accounted in the trade analysis
- Fix: Documentation now generates proper title and description HTML
  meta tags for automatically generated API documentation

# 0.22.4

- [JSON-RPC fallback and MEV protection tutorial](https://web3-ethereum-defi.tradingstrategy.ai/tutorials/mev-blocker.html)
- Added missing `sigfig` lib dependency

# 0.22.3

- Fix: `eth_defi.chain.has_graphql_support` to support `MultiProviderWeb3`

# 0.22.2

- Add: `eth_defi.provider.multi_provider.create_multi_provider_web3`: An easy way to configure a Web3 instance with
  multiple providers

# 0.22.1

- Add logging to `swap_with_slippage_protection()` on Uniswap v3
  to trace slippage issues

# 0.22

- Refactor a lot of functionality to a new
  submodule [eth_defi.provider](https://web3-ethereum-defi.readthedocs.io/api/provider/index.html)
- Add MEV blocking support in the form of `eth_defi.mev_blocker.MEVBlockerProvider`
- Add JSON-RPC fallback switching in the form of `eth_defi.fallback_provider.FallbackProvider`
- Add `HotWallet.create_for_testing`
- Add utility function `get_onchain_price()` to ask on-chain price of a
  Uniswap v3 pool at any given block number
- Add `eth_defi.event_reader.logresult.decode_log` and better
  documentation for `LogResult` class
- Deprecate `eth_defi.anvil` -> `eth_defi.provider.anvil`
- Deprecate `eth_defi.ganache` -> `eth_defi.provider.ganache`

# 0.21.8

- Add test coverage for `extract_timestamps_json_rpc_lazy`
- Expose API call counter in `LazyTimestampContainer`

# 0.21.7

- Add `block_identifier` parameteter to `estimate_buy_received_amount() / estimate_sell_received_amount()`,
  so we can ask historical prices and also track the price information per block
- Fix `0x` hash prefix missing in `LazyTimestampContainer` - looks like live RPC nodes  
  where returning JSON-RPC responses differently formatted

# 0.21.6

- Add `HotWallet.sign_bound_call_with_new_nonce`

# 0.21.5

- Create `extract_timestamps_json_rpc_lazy` that instead of reading block timestamps upfront for the given range,
  only calls JSON-RPC API when requested. It works on the cases where sparse event data is read over long block range
  and it is likely only few timestamps need to be fetched in this range.

# 0.21.4

- Added `eth_defi.enzyme.erc_20` helpers

# 0.21.3

- Fix error message `fetch_transaction_revert_reason()` crashing.
  Also made the error message prettier and more helpful.

# 0.21.2

- Add `AssetDelta.__mul__` method

# 0.21.1

- Attempt to fix packaging to [workaround the new PyPi ZIP bomb check](https://github.com/pypi/warehouse/issues/13962).
  Enzyme ABI files no longer include AST data.
- Add `fetch_vault_balances()` state reading balance support for Enzyme vaults.

# 0.21

- Add EIP-3009 `transferWithAuthorization` support.
  Related refactoring of EIP-3009 module.

# 0.20.1

- Fix: Token equality: `TokenDetails` does a logical comparison with chain id and address,
  instaed of object comparison. This makes TokenDetails good for ifs and hash maps. This
  adds `TokenDetails.__eq__` and `TokenDetails.__hash__`.
- Fix `TradeSuccess.price` is in Python `Decimal`
- Add: `TradeSucces.get_human_price(reverse_token_order: bool)`

# 0.20

- Add USDC (Centre FiatToken)
- Add EIP-712
- Add EIP-3009
- Add `transferWithAuthorization` and `receivedWithAuthorization`
- Add Enzyme vault USDC payment forwarder allowing single click purchases (no `approve` step)
- Fix: Don't try to `trace_transaction` unless we know we are on Anvil
- Add Aave v3 loan support in `eth_defi.aave_v3.loan` module

# 0.19.2

- Add: Enzyme's FundValueCalculator contract as part of the deployment

# 0.19.1

- Fix: Excessive log output if `__repr__` on GraphQLReorganisationMonitor
- Fix: Aave deployer tests fail on Github

# 0.19

- Add [Aave v3 deployer support](https://github.com/aave/aave-v3-deploy) in`eth_defi.aave_v3.deployer` module
- Add Solidity library linking support for Hardhat-based deployments in `eth_defi.abi.get_linked_contract`
- Add: More logging and better error messages to some parts
- Add: `figure_reorganisation_and_new_blocks(max_range)` to catch situations you somehow feed a too long block range to
  scan
- Add: `analyse_trade_by_receipt(input_args)` to analyse the success of Uni v3 trades when trading on Enzyme

# 0.18.4

- Fix: Use `web3.eth.wait_for_transaction_receipt` in appropriate places
- Add: Helper functions to interact with `UniswapV3PriceHelper`

# 0.18.3

- Add: TQDM progress bar support for event reading in the form
  of `eth_defi.event_reader.progress_update.TQDMProgressUpdate`
- Add: Enzyme price feed removal support
- Add: `eth_defi.chain.fetch_block_timestamp` shortcut method
- Fix: Web3 6.0 compatibility
- Fix: Better error message when reorganisation monitor is missing blocks
- Fix: `EnzymePriceFeed.primitive_token` resolution fails on some Enzyme tokens on Polygon

# 0.18.2

- Add argument `Vault.fetch(generic_adapter_address)`

# 0.18.1

- Fix: Handle `HexBytes` event signatures for Web3 6.0
- API change: No longer allow `HexBytes` results to fall through in `LogResult` to make sure
  all event readers get the data in the same format

# 0.18

- Dependency version updates
- Fix: Various fixes to transaction receipt handling
- Fix: Report the revert reason why Uniswap v2 pair deployment fails
- Fix: `eth_defi.uniswap_v2.analysis.analyse_trade_by_receipt` supports complex compounded transactions
- Add: `eth_defi.deploy.get_registered_contract` for unit test contract diagnosis
- API change: `VaultControllerWallet.sign_transaction_with_new_nonce` has new API
- API change: Use bound `ContractFunction` in `EnzymeVaultTransaction`

# 0.17

- Reorganise ABI compilation process, source dependencies and `eth_defi.abi` folder layout
- In-house contracts are now compiled using [Foundry](https://book.getfoundry.sh/)
- Add `VaultSpecificGenericAdapter.sol` for Enzyme
- Add `eth_defi.enzyme.vault_controlled_vallet`
- Add `eth_defi.tx.AssetDelta`

# 0.16.1

- Add `Vault.fetch_denomination_token_usd_exchange_rate`

# 0.16

- Add initial Chainlink support
- Add [eth_defi.reader.multithread.MultithreadEventReader for easy to use high-speed Solidity event reading](https://web3-ethereum-defi.readthedocs.io/tutorials/multithread-reader.html)
- Add Enzyme's price feeds
- Add Enzyme's `Vault.fetch`
- Add `eth_defi.utils.to_unix_timestamp`
- Add `eth_defi.reorganisation_monitor.create_reorganisation_monitor`
- Rename: `eth_defi.enzyme.events.Withdrawal` -> `Redemption`
- Optimize `get_contract` with improved caching
- Add preliminary `assert_call_success_with_explanation` - but looks like Anvil support is still missing,
  so currently hacked together

# 0.15.3

- Add `EnzymeDeployment.fetch_vault`
- Add `Vault.fetch_deployment_event`
- Add `BroadcastFailure` exception
- Fix token sorting condition in Uniswap v2 pair deployment
- Fix Anvil launch to do three attempts by default if the process fails to launch
- Web3.py 6.0 release API fixes

# 0.15.2

- Add API call count middleware
- Fix: Clean accidentally released breakpoint code in revert middleware

# 0.15.1

- Added [a script for verifying the integrity of your EVM JSON-RPC node data](https://web3-ethereum-defi.readthedocs.io/tutorials/index.html)
- Added `TunedWeb3Factory(thread_local_cache)` option for more performant web3 connection when using thread pooling

# 0.15

- Migrate to Web3.py 6.0. Notable Web3.py API changes:
  - `toChecksumAddress` -> `to_checksum_address`
  - `processReceipt` -> `process_receipt`
  - `web3.contract.Contract` -> `web3.contract.contract.Contract`
  - `solidityKeccak` -> `solidity_keccak`
  - `decode_function_input` returns dict instead of tuple
- Support Anvil as the unit test backend ove `EthereumTester` - Anvil is much faster
- `deploy_contract()` tracks deployed contracts and their ABIs so we can print symbolic Solidity stack traces
- Print Solidity stack traces of failed transactions using `print_symbolic_trace()` and `trace_evm_transaction()`
- Adding initial Enzyme Protocol APIs
- Adding dHEDGE Protocol ABI files and compile commands
- Add `revert_reason_middleware`
- Documentation restructure

# 0.14.1

- Add Ethereum to `AAVE_V3_NETWORKS` configuration
- Fix price calculation in Uniswap v3 `analysis.py`

# 0.14

- Replace `ganache` with `anvil` as the mainnet fork solution. Anvil is much more stable
  than Ganache what comes to JSON-RPC. Anvil is much faster. You can now call
  [fork_network_anvil](https://web3-ethereum-defi.tradingstrategy.ai/api/provider/_autosummary_provider/eth_defi.provider.anvil.html)
  that is a drop-in replacement for old
  Ganache based `fork_network`.
- Move internal test suite to use Anvil instead of Ganache. This allows us to remove
  `flaky` decorators on tests.
- Add `analysis.py` for Uniswap V3 and relevant tests
- Add `mock_partial_deployment` function for V3
- Abstract `TradeResult`, `TradeSuccess`, and `TradeFailure` out of Uniswap V2 and into eth_defi.trade, since also used
  in Uniswap V3
- Add Uniswap V3 `increase_liquidity()` and `decrease_liquidity()` by @pbharrin

# 0.13.11

- Add Uniswap V3 decode_path method

# 0.13.10

- Uniswap v3 fixes

# 0.13.9

- Add middleware support for Avalanche C-chain

# 0.13.8

- Fix retry sleep not reset between function calls in `exception_retry_middleware`

# 0.13.7

- Fix `extract_timestamps_json_rpc` to be compatible with both middlewared and non-middlewared JSON-RPC
  request format (string hex numbers vs. converted ints).

# 0.13.6

- Attempt to overcome `ValueError: {'message': 'Internal JSON-RPC error.', 'code': -32603}` if served by a Pokt relay

# 0.13.5

- `has_graphql_support` made more robust

# 0.13.4

- Retry middleware fine tuning

# 0.13.3

- Off by one fix in read_events_concurrent max block range
- More event reader test coverage

# 0.13.2

- Better test and exception coverage if bad `extract_timestamps`
  is passed while reading events. This prevents the library
  user to write a bad timestamp provider function.

# 0.13.1

- Fix `filter` and `event` assert in `read_events_concurrent()`

# 0.13

- Fix: Duplicate events appearing when using the concurrent event reader
- Added `ReorganisationMonitor` and `ChainReorganisationDetected` to deal with unstable chain tips when
  doing event ignestion
- Added `uniswap-v2-pairs-swap-live.py` example that shows real-time
  swaps happening on QuickSwap (Polygon) in a terminal
- Add `has_graphql_support()` to detect GraphQL interface on GoEthereum
- Add `GraphQLReorganisationMonitor` for very fast downloading
  of block headers and timestamps using GoEthereum /graphql API

# 0.12

- Added `generate_fake_uniswap_v2_data()` to generate synthetic Uniswap v2 trade feeds
- Improved `PairDetails` API, added `get_current_mid_price()`
- Add `PairDetails.checksum_free_address` to shortcut getting lowercased Ethereum address
- Added `convert_jsonrpc_value_to_int()` to deal differences between real JSON-RPC and EthereumTester
- Add `install_chain_middleware()` and `install_retry_middleware()`
- Add `measure_block_time()`
- Add multiple contract address filtering to the event reader
- Add `fetch_deployment` for Uniswap v3
- Add `swap_with_slippage_protection` for Uniswap v3

# 0.11.3

- Add new PriceOracle types for unit testing

# 0.11.2

- Adding Trader Joe compatibility. Unlike other clones, Trader Joe uses `Router.WAVAX` instead `Roueter.WETH`
  for the native token variable.
- Document BNB Chain "Limits exceeded" error - BNB Chain eth_getLogs have been
  disabled on public endpoints

# 0.11.1

- Moving `nbsphinx` to optional dependency, was as core dependency by accident

# 0.11

- Feature: generic price oracle implementation with configurable price function
- Feature: time weighted average price (TWAP) price function for price oracle
- Feature: price oracle implementation for Uniswap v2 and v3 pools
- Feature: `update_live_price_feed` for real-time Uniswap v2 and v3 price oracles
- Feature: `fetch_pair_details` to get info on Uniswap v2 pairs
- API change: Refactored event filter implementation to `eth_defi.reader.filter`

# 0.10.0

- Fix: Python 3.9 or later required
- Feature: Added Uniswap V3 price helper (both single hop and multi hops)
- API change: Moved Uniswap V3 `add_liquidity` to its own function
- Fix: Correct slippage calculation to match official Uniswap v2 SDK
- Fix: Microsoft Windows compatibility: Always use utf-8 when reading and writing text files

# 0.9

- Feature: [High speed Solidity events / eth_getLogs fetching and decoding](https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/994647de416e4096b4ae910d2b51b16f11796bd1/scripts/read-uniswap-v2-pairs-and-swaps-concurrent.py)
- Feature: [JSON-RPC retry middleware with sleep and backoff](https://web3-ethereum-defi.tradingstrategy.ai/api/core/_autosummary_core/eth_defi.middleware.html#eth_defi.middleware.http_retry_request_with_sleep_middleware)
- Feature:
  Added [decode_signed_transaction](https://web3-ethereum-defi.tradingstrategy.ai/api/core/_autosummary_core/eth_defi.tx.html#eth_defi.tx.decode_signed_transaction)
  with EIP-2718 and EIP-2930 tx support
- Feature: Added `estimate_buy_received_amount_raw` and `estimate_sell_received_amount_raw`
- Fix: pairFor could give a wrong address for trading pair
- Fix: Cosmetic API improvements and fixes, with more asserts
- API change: Split `analyse_trade` -> `analyse_trade_by_hash` and `analyse_trade_by_receipt`
- API change: Rename module `txmonitor` -> `confirmation`

# 0.8

- Update web3.py dependency to 5.28.0
- Feature: Added Uniswap v2 swap function with slippage protection
- Feature: Added support for `fee` and `slippage` to Uniswap v2 price calculations
- Feature: Added Uniswap v2 pair liquidity fetch
- Feature: Added support for three-way swap (swap through an intermediate token) and price calculations
- Feature: Added support
  for [transfer fee, token tax and honeypot checks](https://tradingstrategy.ai/docs/programming/token-tax.html)
- API change: Moved `get_amount_in` and `get_amount_out` to `UniswapV2FeeCalculator` class
- Fix: Improve exception message when transactions timeout
- Feature: [Added ERC-20 transfer tutorial](https://web3-ethereum-defi.tradingstrategy.ai/tutorials/transfer.html)

# 0.7.1

- Completed migration to new [web3-ethereum-defi](https://github.com/tradingstrategy-ai/web3-ethereum-defi) package name

# 0.6

- Feature: Added revert reason extraction for failed transactions
- Feature: Added `eth_defi.gas.node_default_gas_price_strategy` to support BNB Chain
- Fix: BNB Chain compatibility fixes because of brokeness in Ethereum JSON-RPC
- Fix: Ganache compatibility fixes because of brokeness in Ethereum JSON-RPC
- Fix: Wait 10 seconds instead of 5 seconds to ganache-cli to launch, as the latter is too slow for some computers
- Fix: Optimize `wait_transactions_to_complete`
- API change: Created a separate `broadcast_transactions` function

# 0.5

- Feature: Added initial Uniswap v3 testing support
- Feature: Allow override init code hash for `eth_defi.uniswap_v2.fetch_deployment`
- Feature: Faster failing if ganache-cli RPS port is already taken
- Feature: Added `fetch_erc20_balances_by_token_list`
- Feature: Added `get_transaction_data_field`
- API change: `uniswap_v2` or `uniswap_v3` are now their respective submodules
- API change: Rename `fetch_erc20_balances` -> `fetch_erc20_balances_by_transfer_event`
- API change: Removed `fetch_erc20_balances_decimal_by_transfer_event`
- API change: Rename `convert_to_decimal` -> `convert_balances_to_decimal`
- Fix: `fetch_erc20_balances`: User friendly error message when trying to grab a too big chunk of transfers once
- Fix: Use `london` hard fork by default for `fork_network`

# 0.4

- Feature: [eth_defi.ganache module](https://smart-contracts-for-testing.readthedocs.io/en/latest/_autosummary/eth_defi.ganache.html#module-eth_defi.ganache)
  to support ganache-cli mainnet forks
- Feature: `HotWallet.get_native_currency_balance` to easier management of hot wallet accounts
- Feature: `HotWallet.from_private_key` to easier management of hot wallet accounts

# 0.3

- Rename module: `eth_defi.portfolio` -> `eth_defi.balances`
- Fix: Documentation now builds correctly with body text for functions
- Fix: ERC-20 balances when there exist debit transactions

# 0.2.0

- Feature: ERC-20 token deployments with custom decimals
- Feature: Wallet ERC-20 token holdings analysis
- Feature: Scaleable Solidity event fetcher
- Feature: Uniswap v2 price impact and fee estimator
- Feature: Fetch Uniswap deployment from on-chain data
- Feature: ERC-20 detail fetcher
- Feature: London hard fork compatible gas estimator
- Feature: Hot wallet with nonce management and batch sending
- Feature: Sending and confirming transactions in batches
- Renamed package to `eth-hentai`

# 0.1

- Initial release
