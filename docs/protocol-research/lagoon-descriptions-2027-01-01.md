# Lagoon vault descriptions, January 2027

Outcome of the description review for the 146 Lagoon vaults in the public export that had no reviewed copy, or whose copy needed checking. Checked on 1 January 2027 against the [description writing style](../../.claude/docs/description-writing-style.md). The plan is in [Lagoon API listing fixes](../claude-plans/2027-01-01-lagoon-api-listing-fixes.md).

| Outcome | Vaults |
| --- | ---: |
| Rewritten | 38 |
| New | 8 |
| Lagoon's text kept | 2 |
| No source | 71 |
| Not researched | 27 |

The copy is in [handwritten_metadata.py](../../eth_defi/vault/handwritten_metadata.py). Three ether vaults outside the stablecoin export were also restyled without changing the facts: stETH Redemption Carry, DeTrade Core ETH and wstETH Dynamic Leveraged.

- **No source** means that neither Lagoon nor a public website explains the strategy. Nothing was written for them. Two still show a vague sentence from Lagoon, see the known gaps. A name is not evidence of a strategy.
- **Not researched** means a vault below $250,000 with no text, website or named manager on Lagoon.

[Migration 162](../../migration/scripts/162-lagoon-reviewed-metadata.py) stores the copy. On the 24 December 2026 snapshot, after migration 160, it changed 124 fields on 59 vaults: 49 descriptions, 4 sets of strategy tags and 11 warnings or manual flags. Applying it again changed nothing.

## Known gaps

- Strada USDC and Delta Neutral each publish one vague sentence on Lagoon, which still shows. Hiding it would need a way to suppress Lagoon's text, which does not exist.
- Centrifuge, DefiLlama and Lend links in the copy refuse automated requests. Open them in a browser before publishing.
- Supro Vault's share price fell 4.73% on 22 December 2026 and recovered the next day, without an explanation. The description states it. See the [reviewed vaults](lagoon-reviewed-vaults-2027-01-01.md).

## Holdings that Lagoon publishes

Lagoon's `vault-composition` API reports the current holdings of many vaults, including hidden ones: `https://app.lagoon.finance/api/vault-composition?chainId=<chain>&address=<address>`. Eight drafts said that the venues were not disclosed. They were corrected from this data and now describe holdings in January 2027: UEB3, Hub Capital USDC, both MSA portfolios, Gami D1, TID Capital Plasma Yield, Turtle Avalanche USDC and Excellion USDC.

The data has limits. Some vaults are disabled, and some values are wrong: it values Excellion USDC's position at $23.6 million, against a TVL of $14,364. Only the venues were used, not the amounts. Where the tracked value is a few dollars, as for Moon Digital AM USDC and GUSDC, the copy still says that the venues are not disclosed.

Holdings show where the money is, not what the strategy is, so they were not turned into descriptions for the vaults below. They are leads for asking the managers. The table lists vaults without copy that have at least $10,000, a tracked value within half of the TVL and an identified outside venue.

| Vault | Chain | TVL | Holdings on 1 January 2027 |
| --- | ---: | ---: | --- |
| Syntropia USDC #2 | 1 | $1,720,197 | Lyra v2 100% |
| Odyssey Stablecoins Discretionary | 1 | $938,628 | Pendle v2 41%, Morpho 34%, wallet 7%, Stratamoney 6%, Upshift 6%, Midas 6% |
| Muchacho USDC | 1 | $577,715 | Hyperliquid 36%, f(x) Protocol 30%, Aave4 23%, Rysk 11% |
| Working USDC | 42161 | $273,980 | Goldstein 100% |
| Block4Block | 1 | $261,187 | Lagoon 78%, Upshift 22% |
| CARRY EUR73 | 1 | $206,714 | Morpho 97% |
| pyUSDC | 1 | $169,268 | Morpho 43%, Noon 30%, Fluid 26% |
| Odyssey Stablecoins Systematic | 1 | $166,774 | Fluid 48%, Benqi 17%, Pendle v2 14%, Lagoon 14%, Aave v3 6% |
| TID Capital Perp Market Maker | 42161 | $105,981 | Morpho 35%, GMX v2 33%, Gtrade 31% |
| Kamui Gearbox PoC | 1 | $80,000 | Gearbox 100% |
| Sentinel Flagship | 999 | $68,060 | Hyperliquid 100% |
| FLEXIBLE CRYPTO FUND | 1 | $46,400 | wallet 58%, Morpho 42% |
| Systematic Vault | 999 | $26,751 | Hyperliquid 100% |
| CHF FX funding USD yield spread | 1 | $26,062 | Pendle v2 57%, Lendcurve 43% |
| Systematic - Neutral USDC | 999 | $24,628 | Hyperliquid 100% |
| Lighter strategy portfolio | 1 | $18,294 | Lighter 100% |
| ATTRIUS CAP USD | 1 | $17,781 | wallet 79%, Convex 14%, Mainstreet 7% |
| Lighter AI multistrategy | 1 | $13,560 | Lighter 100% |

## Vaults with copy

| Vault | Chain | Address | Outcome | Sources and notes |
| --- | ---: | --- | --- | --- |
| Supro Vault | 56 | `0x2795f40bf9a20575125a8f42daa6461b4c0e5615` | Rewritten | [1](https://suprofinance.xyz/whitepaper.pdf) [2](https://app.suprofinance.xyz/transparency) [3](https://app.lagoon.finance/vault/56/0x2795f40bf9a20575125a8f42daa6461b4c0e5615) The Lagoon text is accurate but omits the subsidy and the lack of a junior tranche. Exact address on the transparency page. Settled NAV fell from 1.0223 to 0.974 and returned to 1.0227 around 22 December 2026, which the copy states. |
| Stable Vault | 1 | `0xcda323c2df692d989b24ba51d0acca924cf9a344` | New | [1](https://app.kamui.finance/vaults/stable-vault) [2](https://docs.kamui.finance/transparency) [3](https://docs.kamui.finance/risk-management) Exact address on the product page. |
| Cross-chain USDC Lending | 1 | `0xf02030ab0d7385ce4cc2f7f64b7b44430fb44c89` | Rewritten | [1](https://www.sigmalabs.fi/vault/0xf02030ab0d7385ce4cc2f7f64b7b44430fb44c89) [2](https://www.sigmalabs.fi/papers/cross-chain-usdc-lending-governance.pdf) Existing facts are still correct; rewritten for style. Seven networks confirmed on the current product page. Left out: a July 2026 share-price valuation incident (corrected, no depositor loss reported) in https://www.sigmalabs.fi/blog/sigmausd-incident-postmortem. |
| Balanced Vault | 1 | `0xa5ae405242f42c47996a0c6857ff10a77f9bdee6` | New | [1](https://app.kamui.finance/vaults/balanced-vault) [2](https://docs.kamui.finance/transparency) [3](https://docs.kamui.finance/risk-management) [4](https://hastra.io/) [5](https://centrifuge.io/blog/nylim-centrifuge) [6](https://onre.finance/) Exact address on the product page. The stated target is investment-grade credit, yet HYB is a high-yield bond fund and PRIME and ONyc are unrated on the pages read; the copy states both facts without comment. centrifuge.io returned 403 to automated requests. |
| UEB3 | 1 | `0x23b27310451f2754de34d9c04aa24e8be367124a` | Rewritten | [1](https://app.lagoon.finance/vault/1/0x23b27310451f2754de34d9c04aa24e8be367124a) Lagoon text is promotional: it states a target multiple of Treasury yields and calls the product low-risk. Both removed. No manager or website was found, so the evidence is thin. Without our copy, the promotional text would show. The contract is paused. |
| Moon Digital AM USDC | 1 | `0xa00f63e85b3d242568a9edecb48f5e2cf879b07b` | New | [1](https://www.odysseydigitalam.com/) The site links this exact contract as "Stablecoin Yield". Venues undisclosed. The contract is currently paused. |
| Hub Capital USDC vault | 1 | `0xca790385506b790554571cbc9da73f0130cdcfd5` | Rewritten | [1](https://app.lagoon.finance/vault/1/0xca790385506b790554571cbc9da73f0130cdcfd5) No manager website found. The venues come from Lagoon's holdings data. The target multiple of the Aave rate is not quoted. |
| Boosted Vault | 1 | `0x9e0db8f43bb91e2148b0db920e21370525cf3aab` | New | [1](https://app.kamui.finance/vaults/boosted-vault) [2](https://docs.kamui.finance/transparency) [3](https://docs.kamui.finance/risk-management) [4](https://sivo.xyz/) [5](https://onre.finance/) Exact address on the product page. No delta-neutral crypto position was visible in the January 2027 composition. |
| DeTrade Core USDC | 8453 | `0x8092ca384d44260ea4feaf7457b629b8dc6f88f0` | Rewritten | [1](https://detrade.fund/) [2](https://app.detrade.fund/vault/8453/0x8092ca384d44260ea4feaf7457b629b8dc6f88f0) New fact: selective Ethereum deployments. At 1 January 2027 all three main positions were on Ethereum (Murmurr USDC One, Sentora Protected RWA, Aave Sentora RLUSD); the first and last are kept out of the copy as a changing snapshot. Sentora Protected RWA is named, because it held 22.6% to 32.2% of NAV in every oracle snapshot from 9 September to 17 December 2026 ([source](https://api.detrade.fund/oracle/detrade-core-usdc/snapshots?limit=180)). On 1 January 2027 [Upshift](https://app.upshift.finance/pools/1/0xd000E6BcAd5457E8F4de67eDdeFe50BCC4B3d743) listed PRIME ($5.8m) and PST ($5.0m) supplied on Morpho against $8.6m of borrowed PYUSD. PRIME is explained in `handwritten_metadata.py`, and PST in Sentora's curator profile. Pendle and Aave are described by the manager as optional venues. |
| Stablecoin Market Making | 1 | `0x8595f5ee036e1f7c4f3ca66327ba5f38c21cb7fb` | Rewritten | [1](https://www.sigmalabs.fi/vault/0x8595f5ee036e1f7c4f3ca66327ba5f38c21cb7fb) [2](https://www.sigmalabs.fi/papers/stablecoin-market-making-governance.pdf) Existing facts remain correct. Peg risk is kept because the strategy trades the peg. |
| DeTrade Morpho X-Chain USDC | 1 | `0x7d2c2f54792ad72cb834d298f542145b06b703cb` | Rewritten | [1](https://docs.murmurr.xyz/how-it-works/allocator) [2](https://docs.murmurr.xyz/how-it-works/hard-rules) [3](https://transparency.murmurr.xyz/) [4](https://defillama.com/rwa/asset/aHYPER) [5](https://app.lagoon.finance/vault/1/0x7d2c2f54792ad72cb834d298f542145b06b703cb) The vault is now named "Murmurr USDC One"; the exported name "DeTrade Morpho X-Chain USDC" is stale. Dropped the sentence about an undisclosed management handover. Limits on the docs page (v0.3.4) are behind the transparency page (v0.3.5, in force since 8 November 2026), so no limit values are quoted. The aHYPER definition comes from DefiLlama, not from Murmurr. |
| TruMarket | 8453 | `0xbe7db44f4ce20dac83b578b94fd35087f66e9754` | Rewritten | [1](https://www.trumarket.tech/) [2](https://app.lagoon.finance/vault/8453/0xbe7db44f4ce20dac83b578b94fd35087f66e9754) New fact: Coface trade credit insurance and its limit. Target APY range and the "100% payment success" figure on the site are not repeated. |
| MSA - Portefeuille Dynamique | 8453 | `0xf56bfe07b8d6e6d74258cdb6969a633629b06b08` | Rewritten | [1](https://app.lagoon.finance/vault/8453/0xf56bfe07b8d6e6d74258cdb6969a633629b06b08) Only the French manager text on Lagoon was readable; the MySeedAdvisor site blocks automated access. "Bi-mensuelle" is rendered as twice a month, its dictionary meaning; the old copy called it unclear. Venues come from Lagoon's holdings data. |
| Gami D1 | 1 | `0x16b85563902556d205f5c2b4485df3d26b153f96` | Rewritten | [1](https://app.lagoon.finance/vault/1/0x16b85563902556d205f5c2b4485df3d26b153f96) Translated and condensed from French. Return target and "institutional-grade" wording removed. Not described on the Gami Labs site, which keeps private vaults on a separate page. |
| Rho X Liquidity Provider | 1 | `0x4cb280e63251b9ab24a54def74bf5995d82ff398` | Rewritten | [1](https://x.rho.trading/vault) [2](https://docs.rho.trading/) [3](https://app.lagoon.finance/vault/1/0x4cb280e63251b9ab24a54def74bf5995d82ff398) Old wording spoke generically of "assets"; the instruments are interest rate derivatives. Deposits are closed per the operator page, which the closed badge already shows. The markets listed are the exchange markets; which of them this vault quotes is not stated. |
| Cassa Yen Carry & Divergence Trade | 9745 | `0xff5ef6464896516c6ccf60da9e199680929fb01c` | Rewritten | [1](https://app.lagoon.finance/vault/9745/0xff5ef6464896516c6ccf60da9e199680929fb01c) Technically sound Lagoon text; removed operator promotion, the corporate entity and the promise of future attestations. The Cassa site does not describe this vault. |
| GUSDC | 8453 | `0xd5c22fa3f7ee979ed7c28e36669b29797ab277e4` | Rewritten | [1](https://app.lagoon.finance/vault/8453/0xd5c22fa3f7ee979ed7c28e36669b29797ab277e4) Only source is the manager text on Lagoon; no Nara Capital website found. Dropped the promotional claim of outperforming DeFi benchmarks. |
| DeTrade Core EURC | 8453 | `0xd4401d8bea82e4e6c40bb26ae3a04d2fb7ca4550` | Rewritten | [1](https://app.detrade.fund/vault/8453/0xd4401d8bea82e4e6c40bb26ae3a04d2fb7ca4550) [2](https://detrade.fund/) AppleFarm USDC, still named in the Lagoon text, is stale: it is on neither the current strategy page nor the composition (73% Core USDC, 27% Aave at 1 January 2027). GHO also dropped; only the Lagoon text names it. "Dollar liabilities offset dollar assets" is a direct consequence of the documented structure, not a quoted hedge policy. |
| HyperAI Vault | 999 | `0xc723add84ee4646044ff28e552808e0a3ac48b54` | New | [1](https://tradingstrategy.ai/strategies/hyper-ai/description) [2](https://tradingstrategy.ai/strategies/hyper-ai/tech-details) Trading Strategy's own vault; address confirmed on its technical details page. The sources do not say what the underlying vaults trade, so the copy does not either. |
| TID Capital Plasma Yield | 9745 | `0x0c1c83c9c203f6920726a0045ff1ea95e9698d0a` | Rewritten | [1](https://app.lagoon.finance/vault/9745/0x0c1c83c9c203f6920726a0045ff1ea95e9698d0a) Promotional wording ("superior risk-adjusted returns") and disclaimers removed. |
| MSA - Portefeuille Défensif | 8453 | `0xb725f2277f3f62ad017a6dc418433b326a9f6334` | Rewritten | [1](https://app.lagoon.finance/vault/8453/0xb725f2277f3f62ad017a6dc418433b326a9f6334) Same source limits as the Dynamique portfolio. |
| BTC DCA - Regime Vault | 8453 | `0x87b433543660001cf64ad50afc51cc2a27e73e1d` | Rewritten | [1](https://regimevault.com/strategy) [2](https://docs.regimevault.com/) Facts current. Management fee differs between the site (1%) and the Lagoon text (0.5%); not stated in the copy. Simulation figures not copied. |
| 722Capital-USDC | 8453 | `0xb09f761cb13baca8ec087ac476647361b6314f98` | Rewritten | [1](https://722.capital/) [2](https://app.lagoon.finance/vault/8453/0xb09f761cb13baca8ec087ac476647361b6314f98) Partly stale: venues were described as undisclosed, but the site now names Morpho and Pendle for its core rotation strategy and lists a USDC yield vault on Base. The site does not print the contract address, so the match rests on product name and network. |
| Jarvis FX Neutral | 8453 | `0x06e8b5fde792d74fd2112ece0c2c3f1e5b42f394` | Rewritten | [1](https://app.lagoon.finance/vault/8453/0x06e8b5fde792d74fd2112ece0c2c3f1e5b42f394) Lagoon text is clear but terse. It does not say what generates the return, and the copy does not guess. |
| Turtle Avalanche USDC | 43114 | `0x3048925b3ea5a8c12eecccb8810f5f7544db54af` | New | [1](https://gov.silo.finance/t/vault-proposal-turtle-avalanche-usdc/586) [2](https://www.turtle.xyz/blog/case-studies/avalanche-84m-concentrated-liquidity) The Silo governance post links this exact contract. The incentive campaign has ended and TVL is about $17k; Lagoon's holdings data shows a 9Summits USDC vault on Euler. |
| VOLTA90 MULTI ASSET STRATEGY | 1 | `0x401550bc1ce4fb0ffdd86015f49142bbaad29ad8` | Rewritten | [1](https://docs.volta90.trade/overview/trading-universe) [2](https://docs.volta90.trade/economics/fees) [3](https://volta90.trade/blog/volta90-ethereum-migration) [4](https://app.lagoon.finance/vault/1/0x401550bc1ce4fb0ffdd86015f49142bbaad29ad8) Leverage multiples removed. Removed the 2% redemption charge: the fee documentation says there is no entry or exit charge, while the Lagoon text mentions one refunded after three months; unresolved. FX added. The documentation still describes an Arbitrum settlement account, so parts of it predate the migration. The gap-risk sentence is a market inference, not a manager statement. |
| Excellion USDC Vault | 43114 | `0xb8a14b03900828f863aedd9dd905363863bc31f4` | Rewritten | [1](https://app.lagoon.finance/vault/43114/0xb8a14b03900828f863aedd9dd905363863bc31f4) Promotional claims ("maximum returns", "international grade security") removed. The page also carries our illiquidity warning. |
| Cross-Sectional Statistical Arbitrage | 42161 | `0x0f30d4cc24024e51bee5e7805bc7f3e6a88ea59f` | Rewritten | [1](https://www.sigmalabs.fi/vault/0x0f30d4cc24024e51bee5e7805bc7f3e6a88ea59f) The old copy described version 1 (daily ranking of the most liquid crypto perpetuals, long the top fifth, short the bottom fifth). Version 2 trades real-world assets weekly. All version 1 rules were removed. The source does not state how version 2 is hedged, so the copy does not describe long and short legs. |
| Master Vault | 42161 | `0x92e07d29b9982d719dc0b38d1a096b52e089d97c` | New | [1](https://tradingstrategy.ai/strategies/master-vault/description) [2](https://tradingstrategy.ai/strategies/master-vault/tech-details) Trading Strategy's own vault; address confirmed on its technical details page. The source ranks by 32-day returns. |
| Dark Jedi Quant Night Stinger Vault | 999 | `0x706741d8b6934e3fa7195a55efd97305f9d9d0ef` | Rewritten | [1](https://darkjedi.us/) [2](https://app.lagoon.finance/vault/999/0x706741d8b6934e3fa7195a55efd97305f9d9d0ef) The manager site confirms the product and links this contract. Its separate scanner product covers Hyperliquid perpetual futures, but the site does not say the vault trades them, so no venue is named. The site also says deposit acceptance and the next trading period are not confirmed. |
| Nutria | 42161 | `0x7c43710b240d1810d9799001ec0964512ffdb077` | Rewritten | [1](https://app.lagoon.finance/vault/42161/0x7c43710b240d1810d9799001ec0964512ffdb077) Casual wording ("degen", "play around") replaced. A DeBank portfolio link exists but was not used to infer venues. |
| Etesia Multistrat | 999 | `0xb718bdaa857d5ab82c09c7f0c75bfba2f831090a` | New | [1](https://tf.etesiar.com/) [2](https://docs.etesiar.com/addresses) [3](https://www.etesiar.com/) [4](https://www.etesiar.com/multistrat) The onchain name is "Etesia Multistrat", but the Etesia address list identifies this contract as "Etesia Trend Following". The five-strategy Etesia Multistrat is a different contract, 0xf38760cf03b1271746bdc4628e811d8e9c4eb09e. |
| Gami Stake DAO USDC | 1 | `0x33e1339567c183fbadcb43f72d11c47229d468ab` | Rewritten | [1](https://app.lagoon.finance/vault/1/0x33e1339567c183fbadcb43f72d11c47229d468ab) [2](https://www.stakedao.org/curated-vaults) Promotional wording ("maximizes", "highest possible") removed. Stake DAO lists a Gami USDC vault on Lagoon of matching size. |
| Gami Capital lvlUSD | 1 | `0x59b7942f7d2afd085691ce65c152e0d38d4eff22` | Rewritten | [1](https://app.lagoon.finance/vault/1/0x59b7942f7d2afd085691ce65c152e0d38d4eff22) Lagoon now names it "Gami lvlUSD". The old copy implied lvlUSD deposits; the denomination is USDC. Venues unverified; TVL is about $1.6k. |
| Plasma fxSAVE | 9745 | `0x5f264836ce02496ccf55d7f9aa5cb34e34319db5` | Rewritten | [1](https://app.lagoon.finance/vault/9745/0x5f264836ce02496ccf55d7f9aa5cb34e34319db5) [2](https://tidresearch.com/reports/fxsave) Factual Lagoon text; removed custody and integration details. The stability pool basis of fxSAVE is confirmed by an independent TID Research report. |
| Vetro USD | 1 | `0xe6189108823025af329e1d23c8898a7db144bd8e` | Rewritten | [1](https://app.lagoon.finance/vault/1/0xe6189108823025af329e1d23c8898a7db144bd8e) Lagoon text is factual; light rewrite drops "institutional-grade" and the settlement mechanics. Closed to outside depositors by design. |
| Hub Capital crvUSD Vault | 1 | `0x9a458370556a68bdc130a80c35b294d0ad947a6a` | Rewritten | [1](https://app.lagoon.finance/vault/1/0x9a458370556a68bdc130a80c35b294d0ad947a6a) Only source is the manager text on Lagoon; no manager website found. The target multiple of the Aave rate is deliberately not quoted. Venues and instruments could not be verified. The mandate text is the same as for the Hub Capital USDC vault, whose copy also names its holdings. |
| Mt Pelerin – USD Senior Strategies | 1 | `0x2927c6d7f89b5ffdf5ad293b4aa6519d495cb341` | Lagoon's text kept | [1](https://app.lagoon.finance/vault/1/0x2927c6d7f89b5ffdf5ad293b4aa6519d495cb341) Lagoon text is specific: names tranche issuers (Royco, Strata, Avant savUSD), venues (Pendle, Morpho) and risks. |
| BOLD friendly forks Earn | 1 | `0x68c2243619760abe0982378197c8fef2f651bd31` | Rewritten | [1](https://app.lagoon.finance/vault/1/0x68c2243619760abe0982378197c8fef2f651bd31) Corrects a typo ("depoy") and explains Liquity. BOLD is the Liquity stablecoin; the Lagoon text does not say how it is used here. |
| DeTrade Applefarm USDC | 8453 | `0x0a63471da694fc822f5a0a0b65978dda8c8edbe5` | Rewritten | [1](https://app.lagoon.finance/vault/8453/0x0a63471da694fc822f5a0a0b65978dda8c8edbe5) Not on the current DeTrade site, which lists only the three Core vaults; TVL is $22. Source is the Lagoon text only. |
| DeTrade Core AUSD | 143 | `0xe95074a86fead8647edff36af2f3f1dd7e8f7adb` | Rewritten | [1](https://app.lagoon.finance/vault/143/0xe95074a86fead8647edff36af2f3f1dd7e8f7adb) Not on the current DeTrade site; TVL is about $1. Source is the Lagoon text only. |
| Zharta RWA Prime USDC | 1 | `0xb4a4c9a736f91e2694c6b921445eef3e3585a591` | Lagoon's text kept | [1](https://app.lagoon.finance/vault/1/0xb4a4c9a736f91e2694c6b921445eef3e3585a591) [2](https://www.zharta.io) Lagoon text is specific: collateral types, Aave Horizon for idle liquidity, tenor and redemption queue. "Prime" and "institutional" are mildly promotional. TVL is zero. |
| MoneyFi FlowForge Vault | 8453 | `0x4efc07dca8697792119484af33549f33ab11bf3c` | Rewritten | [1](https://app.lagoon.finance/vault/8453/0x4efc07dca8697792119484af33549f33ab11bf3c) [2](https://moneyfi.fund/) The current MoneyFi site does not list this product (it lists an Alpha Trading Vault on BNB Chain and a Stable LP Vault on Aptos) and TVL is zero, hence the past tense. Venues named for the newer Aptos product were not carried over. |
| TID Capital Arbitrum Yield | 42161 | `0x647b5ad322c9173a8d3bdf8041b8bddfc456ddc4` | Rewritten | [1](https://app.lagoon.finance/vault/42161/0x647b5ad322c9173a8d3bdf8041b8bddfc456ddc4) Promotional wording and disclaimers removed. TVL is zero. |
| Noon tacUSN | 1 | `0x7895a046b26cc07272b022a0c9bafc046e6f6396` | Rewritten | [1](https://app.lagoon.finance/vault/1/0x7895a046b26cc07272b022a0c9bafc046e6f6396) [2](https://noon.capital/) Lagoon text is heavily promotional, with yield comparisons and airdrop percentages that are out of date; all removed and put in the past tense. TVL is zero. |
| Flint USD | 1 | `0x7f35dea44a192764aa50d50e5f0ece1d5a8b0e45` | Rewritten | [1](https://flint-rwa.gitbook.io/flintrwa-docs/vaults/overview) [2](https://app.lagoon.finance/vault/1/0x7f35dea44a192764aa50d50e5f0ece1d5a8b0e45) Lagoon text is stale: the vault was paused on 14 October 2026 and its positions moved to flEUR (0x5f9efcc0...). It also advertises a target return and does not mention the currency exposure. |
| Volta90 Multi-asset trading strategy | 42161 | `0x9e6de1f581d63129af453fe1ea7253b280b4dca8` | Rewritten | [1](https://volta90.trade/blog/volta90-ethereum-migration) [2](https://volta90.trade/) Re-confirmed: the migration post calls the legacy shares valueless and the vault closed on 7 September 2026. |
| Fixed-Rate USDC Lending | 8453 | `0x79238962903c62865f319f660177e75652ee4780` | Rewritten | [1](https://www.sigmalabs.fi/vault/0xd1373084d7c99d8c20c11371e2ea968a7b90e5d6) [2](https://docs.morpho.org/learn/concepts/midnight/) Product page now shows zero assets, so past tense. The Sigma Labs page uses a different contract address (0xd137...) in its URL from ours; it is the link already in the repository. |

## Vaults without copy

| Vault | Chain | Address | Outcome | Notes |
| --- | ---: | --- | --- | --- |
| TowerBridge | 1 | `0x22f99228f3ba7cfc7189ddf14366970fe0cef0cb` | No source | Web search by name and ticker (tbUSDC) found nothing. No curator or transparency link on Lagoon. |
| Der base USDC | 1 | `0xba6cfe8a9d199cd7f3e50114c4e4ec66f2d52c87` | No source | Web search by name and ticker found nothing. |
| Dynamic Alpha Fundamental 2X | 42161 | `0xc047d64dafe9e6ac76508835c17c6719f9278c1c` | No source | Only a third-party directory blurb (stakingrewards.com: leveraged, allocations driven by fundamental analysis); no primary source or manager site. |
| Angmar Capital | 42161 | `0x1723cb57af58efb35a013870c90fcc3d60174a4e` | No source | Third-party directory names Angmar Capital but gives no strategy; no manager site found. |
| Der USDC | 1 | `0xf10801bcc3deaf467fb8b3dbb7430111822e6dab` | No source | Web search by name and ticker found nothing. |
| Syntropia USDC #2 | 1 | `0x8e58388e11edda9a4ae40181f44763c1cfdd5355` | No source | Reviewed candidate. The Syntropia app lists this exact address as synUSD-2, which confirms the operator, but gives no strategy for it. The infrastructure documentation describes other Syntropia products by name and omits this one. |
| DAMM Stablecoin Fund | 42161 | `0xc55c9be465a44717062669d9ebef4a7785cfc2a3` | No source | ADDRESS MISMATCH: the official DAMMstable on Arbitrum is a different contract starting 0xe5d6eb448ac5, with a different owner and Safe. This one is not mentioned on any DAMM page, so the DAMM description must not be reused. |
| Odyssey Stablecoins Discretionary | 1 | `0xfd104766499a3ff60ea85b5c6015ba9e32b8c891` | No source | Shares owner, fee and valuation roles with Moon Digital AM USDC (Odyssey Digital AM), but the Odyssey site neither links nor describes it. |
| Trinity Trust | 1 | `0x71652d4898de9a7dd35e472a5fe4577ec69d82f2` | No source | The 722 Capital site does not identify it. |
| Odyssey USDC | 1 | `0xd167e1362d97f5ca0cb87b2e08c1fb231f574c52` | No source | Shares roles with Moon Digital AM USDC; not on the Odyssey site. |
| Delta Neutral | 1 | `0xf02bdac59ca77e9899ad68ef5a5f2af8bff49fd8` | No source | The whole Lagoon text is "Market neutral crypto". Not a usable description. Needs explicit suppression, since an empty override lets it through. |
| Flint EUR | 1 | `0xe5185818dc3c7deb3327fa7f594026e66cfbaae7` | No source | ADDRESS MISMATCH: Flint documents flEUR at 0x5f9efcc03b95609346798596494cf9dbaf176312 and does not list this contract, although it shares an owner role with it and a fee role with the first Flint USD vault. Probably an earlier or unused deployment. |
| Muchacho USDC | 1 | `0xef39d77c7fb6224ac974c5fa4e3151a6c6ce9594` | No source | Web search by name and ticker found nothing. |
| Evergreen.001 | 1 | `0xb1e65871a38a483eee9436791ac016ddce3ae4ad` | No source | Web search by name and ticker (edf001) found nothing. |
| Odyssey EURC | 1 | `0xbc61b1398d2eefa0bc5c3e34511d67606551a6bf` | No source | Odyssey name; not on the Odyssey site. |
| USDC Yield | 42161 | `0x307139c61d3f884def18c8dc1676eb88e1ed7839` | No source | Web search by address found nothing. Shares all roles with TRX staking. |
| Ultimatum | 42161 | `0xfc47d601f205ef6b73ed5e03d5fef69617b085ba` | No source | Web search by name and address found nothing. |
| gsmartDCA | 1 | `0xa65bb6b69427fc3bc00d3479e358efd9c60cdc4b` | No source | smartDCA family. Web search found nothing. Shares a role address with the Flint vaults, which does not establish a strategy. |
| Der EURC | 1 | `0xec5dfbb37bf296980d15086b6edfbd12d2836e50` | No source | Web search by name and ticker found nothing. |
| Dynamic Alpha Sentiment 2X | 42161 | `0x57587aee66d70d99024b02919901cfe552f5a0d4` | No source | Only a third-party directory blurb (stakingrewards.com: leveraged, allocations driven by market sentiment); no primary source. |
| fsmartDCA | 1 | `0xeee210457620c065a23ead4ade27d54234d2d43e` | No source | smartDCA family. Web search found nothing. |
| Working USDC | 42161 | `0x28d6ca1fb1559ebe3023d668979aad1d477f0777` | No source | Web search by address found nothing. A single address holds every role. |
| Strada USDC | 1 | `0xcb58582b0d52ce5feecb06ba9ce66598b0d57886` | No source | Lagoon text ("Public track record for Strada Digital") is not a strategy; recommend withdrawing it, which needs explicit suppression. The manager site describes a separate, larger Strada Yield Fund; nothing ties that strategy to this contract. |
| ffsmartDCA | 1 | `0xbe4e5fc9f717ab9d235dd10704350ff42b1c2f71` | No source | smartDCA family. Web search found nothing. |
| Block4Block | 1 | `0x9fdbaaa76194d56e49cade12c1f216f47d2b865e` | No source | Web search found nothing. |
| AlphaBerry USDT | 1 | `0x391c3b697d0a41934fcb311bf050eb372ab5c9fd` | No source | Web search found nothing. |
| Unity Trust | 1 | `0x66dcb62da5430d800a1c807822c25be17138fda8` | No source | The 722 Capital site does not identify it. |
| CARRY EUR73 | 1 | `0x2735a2b75261a52e5bae866c16f843d049f96906` | No source | Web search found nothing. Shares a fee address with UEB3 and Jarvis FX Neutral, which does not establish a strategy. |
| Noon STS USDC | 1 | `0xb993c32f578e5156369330787cf8c8fe033bf40e` | No source | Noon documentation index and web search have no page for an STS vault. |
| pyUSDC | 1 | `0x175ea882b492c9b7a6d5852fe9da560dc7af1c72` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Excellion Plasma Vault | 9745 | `0x3b9846b9341c16e334b2bb83897fb53eca74922b` | No source | The Excellion site describes its off-chain programmes, not this vault. |
| Odyssey Stablecoins Systematic | 1 | `0x06940f2a8db4d579eebbc03f8dfa2abf46d64a41` | No source | Odyssey name; not on the Odyssey site. |
| RB Capital Yield | 8453 | `0x63b04d3ce2c14f6d308657ab73ac92fc1a0b1075` | No source | Web search found only third-party directories without a strategy. |
| esmartBTC | 1 | `0x6c8dc1bf9b5945543bcb046b1e6ab258e57b33d2` | No source | smartDCA family. Web search found nothing. |
| AltaETF | 1 | `0x3be67ba2d3fec744d1d2b5d564c83f57372578e4` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| ismartDCA | 1 | `0x29bac08f328f03d7ab36b8ba7aed48153d3afe5c` | No source | smartDCA family. Web search found nothing. |
| Mt Pelerin x Montaigne - Strategy pool | 1 | `0x14b8de97d078cabf38ba3d0b7e067618f0e8ab7d` | No source | The Mt Pelerin site has no vault page. Lagoon text on other Mt Pelerin pools does not cover this one. |
| Syntropia <> Resupply | 1 | `0xa96bc6e084aad6976d25df9431525ed2c4d3cae4` | No source | Not in the Syntropia app or documentation. |
| USDC High Yield | 1 | `0x47491305479635357df29fe0cb6f1af10e51d4da` | No source | NAVI is described elsewhere as bridging a USDC vault on Ethereum to NAVI lending on Sui, but that page names "USDC Prime" and not this "High Yield" contract. |
| TID Capital Perp Market Maker | 42161 | `0x7f14715bc12214f1ff26a6863334e7c8b644f4f7` | No source | TID Capital; no manager page describes this market-making vault. |
| EUR Carry 73 | 8453 | `0xa8f97f17f963daba45ae1244eb5089bf02be1284` | No source | Web search found nothing. Same family as CARRY EUR73. |
| Kamui Gearbox PoC | 1 | `0xe9fc51df9168361c9cf00383c644ae9dcf2ad6b0` | No source | Not in the Kamui app or documentation; the name indicates a proof of concept. |
| Sentinel Flagship | 999 | `0xe686caaa4dc0cffa5156420dae04bb1773adace1` | No source | The Sentinel site describes automation technology, not this vault. |
| Bayalis EUR | 8453 | `0x5f79a4d8400e95399f868b5966d68881568684e5` | No source | The Bayalis site is a one-line placeholder; web search found nothing. |
| FLEXIBLE CRYPTO FUND | 1 | `0x06973fbca7c589d10dfbe45d694dce634bff6165` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| TRX staking | 42161 | `0x433d416cb1437ea5712d82db57ce4221b01c4b39` | No source | Shares all roles with USDC Yield. Web search by that address found nothing; the name alone is not a source. |
| LongUSDshortEURO x10 | 1 | `0x2fb692ab4bb91ec5e3d2153d102220b19b7effdb` | No source | The Flint documentation links this exact contract, but only for pending-deposit operations. The name implies a leveraged long USD, short EUR position; no page explains it. |
| Bayalis EUR | 1 | `0x09857dd84fde6cf5fec2849d703461157ad7f562` | No source | As the other Bayalis EUR vault. |
| mUSDCx | 1 | `0x8a52dc763a89cab9ab0aad4044e6b089af053323` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Systematic Vault | 999 | `0xec89fd990ace8b6a451df3e241a065f17fbbdc23` | No source | Web search found nothing. |
| BCMUSDC | 42161 | `0xae82fdac3397751e099516c9a7220922b651dcbe` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| CHF FX funding USD yield spread | 1 | `0x258da7ac38bcf663b0c1266a32ee2b751825003c` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Systematic - Neutral USDC | 999 | `0xa0efb43ab9de61475f33c993b5a8834e211f80bb` | No source | Web search found nothing. |
| R3USDC | 1 | `0xd07f2b0db0152f420ce142381f4f43e1c6945d3c` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| MVP_HOPPER_USDC | 42161 | `0x49e09ec55a2d278adc841151a4bc07f34947072a` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Odyssey Altcoins | 1 | `0x128272086dde4bd54b5a85110f97f07559bf7331` | No source | The Odyssey site mentions "a curated vault of Altcoins" without an address or a strategy, which is not enough to tie it to this contract. |
| TetLAg | 42161 | `0x4bffc9c90bd68b60886bbab59d9bfad89f426776` | No source | Web search found nothing. |
| Septim USD | 1 | `0x122c6032d6ab8c133f553e84d2433d6137302d5c` | No source | Web search found nothing. |
| Lighter strategy portfolio | 1 | `0xbdea51cbc78fd7df7992452aa66ff01a7f8ac783` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| ATTRIUS CAP USD | 1 | `0x8fa232a3d471cb2a3426b16dec1482f90e79e126` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Smart Beta Fundamental 2X | 42161 | `0x96eeac5402e5ceda9dc8c0b2c34354408430145e` | No source | Dynamic Alpha / Smart Beta family. No primary source found. |
| Lighter AI multistrategy | 1 | `0xaadc62356890f6c581d88bd06d310beb2a90f1b5` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| F(X)N | 1 | `0x040604bb6f9a909c4eefc65f0e2565f34e0b1389` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| AB Nexus USD Vault | 42161 | `0x14f2a9ebbd7b4d60b925053c6cc7900b48f96400` | No source | Web search found nothing. |
| Test | 8453 | `0xe1dd29a45e930059f39dd5b77620d811012d2a41` | Not researched | Test deployment by name; leave empty. |
| TiD Capital Avalanche Yield | 43114 | `0xe33e36aac3d791b55d8bd3f1fc8fc84dc5515b5b` | No source | TiD Capital; no page for this contract. |
| Smart Beta Sentiment 2X | 42161 | `0xb414a1f53b987e6b5a33546a165757d3f948b434` | No source | Dynamic Alpha / Smart Beta family. No primary source found. |
| DeTrade Applefarm USDC | 8453 | `0x551490f2379d4d814fb222bc877c0dbdf9d8fd6a` | No source | Duplicate name of the described Applefarm vault; not on the DeTrade site. |
| Risk-Adjusted Yield Vault | 42161 | `0x9b96f5e55d55d38187dedaa68bebbf6983a479ff` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Dynamic Alpha Sentiment | 42161 | `0xa1c2c6eaee2999f04286c134e7fe3781f95fc0ea` | No source | Dynamic Alpha family. No primary source found. |
| USDC liquid strategy | 1 | `0x39a73fd616f705dc4bd2e6f7dbe42b51dae570f0` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Resolved-USR | 1 | `0x58126ea908ee01caaa2c9e52ca67a69220fe4089` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| AI SMART-Mix Beta | 42161 | `0x6a8f28da57d471fe9401728cbe815f34d5eb34ad` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Dynamic Alpha Fundamental | 42161 | `0x17cb7a2056f0b9048d247cd16466d722bbe42e4e` | No source | Dynamic Alpha family. No primary source found. |
| All-time high (Base) | 8453 | `0x7d8fab3e65e6c81ea2a940c050a7c70195d1504f` | No source | Probably a former Trading Strategy vault; its strategy page is no longer published (404). |
| aiUSDT | 999 | `0x69c96a82b8534aae25b43644d5964c6b8f215676` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Memex memecoin index strategy (Base) | 8453 | `0xdc3c7b473fb67739074e3d5483a9e381d3337ac5` | No source | Probably a former Trading Strategy vault; its strategy page is no longer published (404). |
| Scyther USD | 1 | `0xb9516ba4687a170fbd8d24fb2f7f4b30e7ab42f8` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Turtle Linea USDC | 59144 | `0x7df7e45ab573ace8f872b5d5a1689af7ff1a07f7` | No source | Listed. Checked the Turtle documentation and blog, the 9Summits site and web search. Nothing describes this contract; the Avalanche campaign text does not transfer. |
| Tulipa TAC USR | 1 | `0x33c12e0183a3f0c63db925a333da3ec27831624a` | No source | LEAD: Resolv announced a USR vault for TAC curated by Tulipa Capital in April 2025 on Upshift, an earlier product. Nothing read ties it to this contract. |
| Test SCR | 1 | `0x2f6396db30eeaea8248cd5547da6bed8a13479c9` | Not researched | Test deployment by name; leave empty. |
| Yield Algo Trading | 42161 | `0x99cd0b8b32b15922f0754fddc21323b5278c5261` | No source | The 722 Capital site does not identify it. |
| Hyper Futures Vault | 42161 | `0x8c9e5487bbb195a4d34245cf88cf71e7e9eb7472` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Lagoon DeFi Vault | 42161 | `0x13b9f3709b40fc282b6b4def56b0aa1e877cd81a` | Not researched | Test deployment by name; leave empty. |
| Based Autonomous Liquidity USD | 8453 | `0xb523eee5d77fa3e5a03e4fcd45cdd2b2c762be58` | No source | Name matches the Almanak "Autonomous Liquidity" family, but no page identifies this Base contract. |
| STABLE RECURRING REVENUES | 1 | `0xca76fd338ecf8d7b152bd6e9914ffbf155cbe5c6` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Bayalis USD | 1 | `0x5029db6c80de46b6fea2835cfbfe49b9d97c46eb` | No source | As the Bayalis EUR vaults. |
| For Yield v2 | 8453 | `0x2bff679b1a9fbcc202316c1402172747ba2fbf56` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| LiquidityLand Yield Strategy Vault | 1 | `0xb68890e973439c01db9d9cd4d8acd64d7844b829` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| Test Plupen Stable Compounder | 8453 | `0xd2685507978190f4a49048732d0039c924c2451f` | Not researched | Test deployment by name; leave empty. |
| Yield-ETH Algo Trading | 42161 | `0xc0335a0f2f19d9e578be4e031490d0c14ad36735` | No source | Companion to Yield Algo Trading; not identified on the 722 Capital site. |
| Noon STS USDC | 1 | `0xcf0abd5c22f0beac4dcbce0eda04a7e01251bb53` | No source | As the other Noon STS USDC vault. |
| Coco Vault USDC Core | 1 | `0x51ad629843790388505220f8f2c4817efede4f9b` | No source | Web search found nothing. |
| ForYield USDFY | 8453 | `0x075f4d545fda11cd0750ff5c6d2859858d2dfd18` | Not researched | Below $250k and no text, website or named manager on Lagoon; not researched. |
| DeTrade AUSD-MON Uni v4 Delta-Neutral | 143 | `0x73758f23fa72d85438a27a9df6220244550e020d` | No source | Not on the DeTrade site. |
| 722 Capital USDC | 1 | `0x7d798ce99ee2adc183a865d76b112810d5395ea2` | No source | Zero TVL. The 722 Capital site lists only the USDC vault on Base. |
| DeTrade Curve LST Delta-Neutral | 143 | `0x2b7c3d4f7066ae24c483a361e7778632c24f95ae` | No source | Not on the DeTrade site. |
| Odyssey Stablecoins Discretionary | 1 | `0xea5e87d05c883fb51c2437466e003811001a2e25` | No source | Empty duplicate of 0xfd104766; same Safe and roles. Not on the Odyssey site. |
