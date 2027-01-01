# Lagoon reviewed vaults and manual flags, January 2027

Evidence for `LAGOON_REVIEWED_HIDDEN_VAULTS` in [offchain_metadata.py](../../eth_defi/erc_4626/vault_protocol/lagoon/offchain_metadata.py) and for the Lagoon entries in [flag.py](../../eth_defi/vault/flag.py). Checked on 1 January 2027. The plan is in [Lagoon API listing fixes](../claude-plans/2027-01-01-lagoon-api-listing-fixes.md).

Lagoon hides some vaults from its app. A hidden vault carries the `unlisted` warning unless it is on the reviewed list. It stays published and ranked either way. An entry needs all three of:

1. Evidence of who runs the vault.
2. No unexplained jumps in the share price.
3. TVL and returns that make sense for the strategy.

**Outcome:** the list now holds the three Kamui vaults, Odyssey Stablecoins Discretionary and Syntropia USDC #2. Seven vaults were removed and now carry the warning. Three vaults got a manual flag.

How to read the figures:

- Prices come from the 24 December 2026 production snapshot, with last rows from 21 to 23 December. "Live" means Lagoon's API or a public RPC on 1 January 2027.
- **First price** is the first row in our data, often later than the vault's creation. Returns start there, not at launch.
- **Steps** are changes between two different reported share prices. They were checked in both `share_price` and `raw_share_price`.
- **Manager evidence** counts only if the manager's own site or Lagoon names the exact vault, or if its contract roles match a vault the manager does claim. Safe owners and names are leads only.

## Summary

| Vault | TVL (24 Dec) | Return / max drawdown | Manager evidence | Verdict |
| --- | ---: | --- | --- | --- |
| Kamui Stable | $2.11M | +0.96% / 0% | Confirmed | **Keep** |
| Kamui Balanced | $1.45M | +1.74% / 0% | Confirmed | **Keep** |
| Kamui Boosted | $0.70M | +2.49% / 0% | Confirmed | **Keep** |
| Odyssey Stablecoins Discretionary | $0.94M | +0.77% / -4.30% | Strong, via contract roles | **Keep**, one judgement call |
| Syntropia USDC #2 | $1.72M | +0.98% / 0% | Confirmed | **Add** |
| Supro Vault | $2.11M | +1.76% / -4.73% | Confirmed | **Cannot confirm**: unexplained NAV drop |
| Der base USDC | $3.52M | +7.55% / -0.02% | Not found | **Drop** |
| Der USDC | $1.99M | +5.90% / -0.16% | Not found | **Drop** |
| TowerBridge | $4.56M | 0% / 0% | Not found | **Drop** |
| Angmar Capital | $2.65M | +6.49% / -5.94% | Not found | **Drop** |
| Dynamic Alpha Fundamental 2X | $3.43M | -21.64% / -28.26% | Not found | **Drop** |
| UEB3 | $1.12M | +1.83% / -18.93% | Lead only | **Drop** |
| Muchacho USDC | $0.58M | -31.80% / -40.34% | Not found | **Drop** |

"Drop" means the entry does not meet the criteria and should carry the `unlisted` warning. It is not a finding of wrongdoing and not a case for blacklisting.


## Reviewed entries and candidates

### Kamui Stable, Balanced and Boosted Vaults (Ethereum)

| | Stable `0xcda323c2df692d989b24ba51d0acca924cf9a344` | Balanced `0xa5ae405242f42c47996a0c6857ff10a77f9bdee6` | Boosted `0x9e0db8f43bb91e2148b0db920e21370525cf3aab` |
| --- | --- | --- | --- |
| First price | 17 Sep 2026 | 17 Sep 2026 | 17 Sep 2026 |
| Largest step | +0.074%, 23 Dec | +0.130%, 23 Sep | +0.166%, 29 Sep |
| Negative steps | None | None | None |

- The largest steps follow gaps of several days without an update, so they look like ordinary accrual.
- Kamui's app lists all three exact addresses: <https://app.kamui.finance/>. Its homepage describes the products and tickers USDst, USDbl and USDbt: <https://www.kamui.finance/>.
- The operator is Kamui Finance DAO LLC, Marshall Islands: <https://docs.kamui.finance/>.
- Lagoon's API names Kamui as curator of all three.

**Verdict: keep all three.** The history is only about three months long.

### Odyssey Stablecoins Discretionary (Ethereum)

`0xfd104766499a3ff60ea85b5c6015ba9e32b8c891`. First price 7 July 2026.

| Date | Step | Reading |
| --- | ---: | --- |
| 27 Jul, 12:12 | +3.69% (1.0000 to 1.0369) | Reversed within about an hour on an unchanged share count. Looks like a valuation error that was corrected; no statement found |
| 27 Jul, 13:12 | -3.56% (back to 1.0000) | As above |
| 8 Oct | -2.06% (1.0132 to 0.9923) | Moon Digital AM USDC, which Odyssey publicly claims, fell 1.73% in the same hourly reading. Points to a loss in a shared strategy. Cause not found |

- Odyssey's homepage links Moon Digital AM USDC (`0xa00f63e85b3d242568a9edecb48f5e2cf879b07b`): <https://www.odysseydigitalam.com/>. It does not link this vault.
- This vault has the same owner (`0xa940753e…`), fee receiver (`0x55fe9e1f…`) and valuation manager (`0x21e8840b…`) as that one. Sources: [this vault](https://app.lagoon.finance/api/vault?chainId=1&address=0xfd104766499a3ff60ea85b5c6015ba9e32b8c891), [Moon Digital AM USDC](https://app.lagoon.finance/api/vault?chainId=1&address=0xa00f63e85b3d242568a9edecb48f5e2cf879b07b).
- Lagoon names Odyssey Digital AM as curator of Moon Digital AM USDC, but names no curator here.
- The same three role addresses also cover Odyssey USDC, EURC, Altcoins, Stablecoins Systematic and an empty earlier deployment of this vault (`0xea5e87d0…`). All are mapped to Odyssey in [curator.py](../../eth_defi/vault/curator.py).

**Verdict: keep.** The manager evidence is strong. This is a judgement call: the October loss has a plausible source but no published cause, so a strict reading of "no unexplained jumps" would drop it.

### Syntropia USDC #2 (Ethereum, candidate)

`0x8e58388e11edda9a4ae40181f44763c1cfdd5355`, symbol synUSD-2. Created 13 November 2026, first price 1 December 2026.

- **It is Syntropia's.** Their transparency endpoint lists `synUSD-2` ($1,723,583) among their vaults: <https://syntropia.ai/api/transparency>. Their site code maps `synUSD-2` to this exact address (the `144-4907990452c527f7.js` file loaded by <https://syntropia.ai/security>).
- **They do not advertise it.** It is absent from the Earn page (<https://syntropia.ai/discover>) and from the product list in the docs (<https://docs.syntropia.ai/>).
- **Steps:** four, all positive. Largest +0.38% on 8 December.
- **Not a copy of another vault's share price.** From 1 to 23 December:

  | Vault | Growth | Daily return correlation with #2 |
  | --- | ---: | ---: |
  | Syntropia USDC #2 | +0.98% | |
  | Syntropia USDC (synUSD+) | +0.38% | 0.07 |
  | Syntropia USDC Core (synUSD) | +0.53% | -0.19 |
  | Syntropia Boosted (synUSDx) | +0.81% | -0.21 |

  This is weak evidence, with only four price changes for #2. Price levels correlate at about 0.9, which only shows that all of them rise.
- **Whether the portfolio is separate is not settled.** Syntropia reports one pooled treasury against all its vaults. The same endpoint shows a $2.29M Derive account under `0xb4c3d8269d2591ef999d6934700b6b2792f6225e`, which is this vault's Safe address. That suggests its own book on Derive, but Syntropia does not say so.
- All roles sit with that single address, which is an ordinary wallet rather than a multisig. Syntropia USDC has the same set-up.

**Verdict: add.** It meets all three criteria. The price history is only three weeks long, so record that in the entry.

### Supro Vault (BNB Chain, candidate)

`0x2795f40bf9a20575125a8f42daa6461b4c0e5615`, symbol supUSDT. Launched 10 October 2026, first price 22 October 2026.

**Manager: confirmed.** Supro's own site names this exact contract: <https://suprofinance.xyz/>. The whitepaper names the operator as Supro Global Holdings Limited, British Virgin Islands: <https://suprofinance.xyz/whitepaper.pdf>. It mentions founders but names none. Independent confirmation of the company: not found.

**Maritime credit: stated by Supro, not independently verified.**

- Supro reports $1,501,292 of deployed principal, $208,553 onchain and $399,934 of offchain assets: <https://api.suprofinance.xyz/api/public/overview>.
- The public loan list returned an empty array: <https://api.suprofinance.xyz/api/public/assets>.
- The whitepaper leaves out facility counts, amounts and pipeline, citing borrower confidentiality. No borrower, vessel or charterer is named.
- The BlockSec audit does not verify loans, collateral, custody balances or NAV: <https://suprofinance.xyz/audit-report>.
- Returns include a temporary subsidy paid by Supro, so they do not measure loan income. Source: the whitepaper.

**Share price: one unexplained event.**

| Date | Step |
| --- | ---: |
| 22 Dec | -4.73% (1.02235 to 0.97400) |
| 23 Dec | +5.00% (0.97400 to 1.02265) |

- Every other step in our data is below 0.08%. Supro's own NAV series shows the same drop and rebound: <https://api.suprofinance.xyz/api/public/nav-series?days=90>.
- About 9,753 shares were issued at 0.974 before the rebound, for about 9,499 USDT. At the next price they were worth about 475 USDT more, at other holders' expense.
- The whitepaper edition dated 25 December does not mention it. An explanation elsewhere: not found.

**Verdict: cannot confirm, do not add yet.** Ask Supro (info@suprofinance.xyz) what happened on 22 December and whether it can show any loan evidence. A credible answer on the NAV drop would be enough for the three criteria.

### Der base USDC (Ethereum)

`0xba6cfe8a9d199cd7f3e50114c4e4ec66f2d52c87`. Created 9 April 2026, first price 27 May 2026.

- Largest steps: +2.34% on 14 September after 20 days without a price change, +1.20% on 7 October, +0.88% on 21 September. Der USDC and Der EURC also rose in September, which fits a shared strategy. No explanation is published.
- It shares its owner and valuation manager with Der USDC and Der EURC, so the three belong together. Each Safe checked needs one of the same two signers.
- Who runs them: not found. Lagoon names no curator, and our own profile (`der.yaml`) already calls the curator anonymous, based only on the name prefix.
- Source: [Lagoon API](https://app.lagoon.finance/api/vault?chainId=1&address=0xba6cfe8a9d199cd7f3e50114c4e4ec66f2d52c87).

**Verdict: drop.** No evidence of who runs it. The price history itself is plausible.

### Der USDC (Ethereum)

`0xf10801bcc3deaf467fb8b3dbb7430111822e6dab`. First price 27 April 2026.

- Largest steps: +0.95% on 21 September, +0.80% on 4 September, +0.72% on 30 September. Nothing abrupt.
- Manager evidence is the same as for Der base USDC: not found. Source: [Lagoon API](https://app.lagoon.finance/api/vault?chainId=1&address=0xf10801bcc3deaf467fb8b3dbb7430111822e6dab).

**Verdict: drop**, for the same reason.

### TowerBridge (Ethereum)

`0x22f99228f3ba7cfc7189ddf14366970fe0cef0cb`, symbol tbUSDC. Created 5 June 2026, first price 25 June 2026.

- The share price has been exactly 1.000000 in every reading, and still is. TVL has not changed since 15 July. There is no performance to assess.
- The owner, Safe, valuation manager and whitelist manager are one Safe with a single signer.
- Manager: not found. Source: [Lagoon API](https://app.lagoon.finance/api/vault?chainId=1&address=0x22f99228f3ba7cfc7189ddf14366970fe0cef0cb).

**Verdict: drop.** No manager evidence and no usable price history.

### Angmar Capital (Arbitrum)

`0x1723cb57af58efb35a013870c90fcc3d60174a4e`. First price 26 October 2025.

- 16 December 2025: -5.94%. 17 December 2025: +6.34%, back to the earlier level. It looks like a wrong valuation corrected a day later, but no explanation was found.
- **The price has not changed since 26 February 2026.** It was still 1.071741 live on 1 January, ten months later. The 6.49% return was all earned before then.
- Manager: no primary source found. StakingRewards says it is "managed by Angmar Capital", which only repeats the vault name: <https://www.stakingrewards.com/defi/0x1723cb57af58efb35a013870c90fcc3d60174a4e> (read through a search extract). A single wallet is owner and valuation manager ([Lagoon API](https://app.lagoon.finance/api/vault?chainId=42161&address=0x1723cb57af58efb35a013870c90fcc3d60174a4e)).

**Verdict: drop.** It fails all three criteria. The stale price would also fit the `stale_share_price` flag. That flag blacklists the vault and was not added.

### Dynamic Alpha Fundamental 2X (Arbitrum)

`0xc047d64dafe9e6ac76508835c17c6719f9278c1c`. Created 5 November 2025, first price 21 September 2026.

| Date | Step |
| --- | ---: |
| 29 Oct | -20.36% (1.4090 to 1.1221) |
| 13 Nov | -9.92% |
| 17 Nov | +6.47% |
| 23 Nov | +2.60%, last change |

- The name implies 2x leverage, which could produce moves like these. That is an inference: no published strategy or statement was found. The previous recorded settlement was 2 April 2026, so the October step may cover almost seven months.
- It shares its owner and fee receiver with Dynamic Alpha Sentiment 2X, Smart Beta Fundamental 2X and Smart Beta Sentiment 2X. That links the family but does not identify who runs it.
- Manager: not found. StakingRewards names only "Dynamic Alpha": <https://www.stakingrewards.com/defi/0xc047d64dafe9e6ac76508835c17c6719f9278c1c> (search extract).

**Verdict: drop.** No manager evidence, and a 20% loss with no explanation.

### UEB3 (Ethereum)

`0x23b27310451f2754de34d9c04aa24e8be367124a`. First price 16 August 2026. Still paused onchain on 1 January.

- 19 August: -18.93%. 20 August: +23.35%, back to 1.00. **Partly explained by the operator.** Lagoon's API carries a note titled "Valuation mistakes", dated 18 August. It says shares were distributed to existing investors when their fund was tokenised. The text is cut off mid-sentence. Share counts agree: 1,160,513 at the low, then 1,098,018 after the correction.
- Since then the largest step is +1.12% on 7 October.
- Manager: not found. Lead only: UEB3 and Jarvis FX Neutral (Base, `0x06e8b5fd…`) share a fee receiver, and their owner Safes share two signers. No Jarvis document mentioning UEB3 was found.
- Source: [Lagoon API](https://app.lagoon.finance/api/vault?chainId=1&address=0x23b27310451f2754de34d9c04aa24e8be367124a).

**Verdict: drop** until the manager is identified. The Jarvis link is worth one question to Jarvis.

### Muchacho USDC (Ethereum)

`0xef39d77c7fb6224ac974c5fa4e3151a6c6ce9594`, symbol mfUSDC. Created 14 March 2026, first price 5 July 2026.

| Date | Step |
| --- | ---: |
| 13 Aug | +9.46% |
| 29 Sep | +4.44% |
| 23 Dec | **-40.34%** (0.8368 to 0.4993) |

- It was already at 0.732 when our data starts. Lagoon records a high-water mark of 1.016750, so the live price of 0.511 is about 50% below the peak.
- No explanation was found. There are four different prices in almost six months.
- A single wallet is owner, valuation manager and whitelist manager. Manager: not found.
- Source: [Lagoon API](https://app.lagoon.finance/api/vault?chainId=1&address=0xef39d77c7fb6224ac974c5fa4e3151a6c6ce9594).

**Verdict: drop.** No manager evidence, and a 40% loss with no explanation.


## Manual blacklist entries

### Tulipa USDC (Ethereum)

`0xce0b790ae0d8cf91e01f3fb69025e14569b574f3`, flag `misleading_valuation`. TVL $8.95M.

**When and why.** Added 7 August 2026 in commit `70bf12c31`, [PR #1455](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1455). The PR says the share price was misreported but gives no figures.

**Recorded evidence.** It is an incident in `eth_defi/data/feeds/curators/tulipa-capital.yaml`, added the same day (`80632377f`). It cites Trading Strategy's post of 7 August 2026: <https://x.com/TradingProtocol/status/2085637521942208534>. X refused a direct fetch, so the text was read through the mirror <https://api.fxtwitter.com/status/2085637521942208534>. The post says:

- the PMUSD position was marked at 40 cents on the dollar, a mid-price that ignores price impact;
- the main pools could not absorb even half of the position;
- the position was about 2% of the portfolio, and the vault would still be profitable if it were written to zero;
- NAV was not updated daily, and the valuation manager was not identified.

**What the price history shows (18 April to 23 December 2026):**

- No negative steps in 63 changes, and a maximum drawdown of 0%. Largest step +0.234%, on 31 July.
- The price changed every 3.9 days on average, with a longest gap of 7.3 days. This supports the "not daily" point.
- Annualised growth was 10.1% before 7 August and 9.4% after.
- There is no downward step after 7 August. Writing a 2% position to zero in one go would normally show as one. A gradual write-down, or a sale, cannot be ruled out.

**What the evidence supports.** One position of about 2% was valued too generously on 7 August 2026, according to our own review. It does not show a false price jump, a large misstatement or a loss. The price history neither proves nor disproves the claim. Whether the valuation has since been fixed: not found. Tulipa's transparency page (<https://tulipa-usdc.tulipa.capital/>) blocked automated access.

**Outcome: flag kept.** The figures and the post are now cited in `flag.py`. The public note, "incorrectly reported its share price in the past", reads as broader than the evidence. Before lifting the flag, open the transparency page in a browser and check how PMUSD is marked now.

### Excellion USDC Vault (Avalanche)

`0xb8a14b03900828f863aedd9dd905363863bc31f4`, flag `illiquid` with the Stream xUSD note until this review. TVL $14,364.

**When and why.** Added 13 January 2026 in commit `7548338ec`, [PR #622](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/622). That PR is about a different vault, Euler MEV Capital USDC. Neither its description nor its commit message mentions Excellion or any xUSD evidence.

**What the price history shows:**

| Period | Observation |
| --- | --- |
| 6 Nov to 23 Dec 2025 | No price change for 47 days. Starts just after Stream's loss became public in early November ([The Defiant](https://thedefiant.io/contagion-fears-loom-as-stream-finance-discloses-usd93-million-loss), search extract) |
| 23 Dec 2025 | +1.85% when updates resumed. No write-down |
| 22 Jan 2026 | About 51,600 shares redeemed, roughly $54,000 |
| 17 Feb 2026 | About 101,800 shares redeemed, roughly $108,000 |
| 1 Jun 2026 | -5.44% (1.0714 to 1.0131), as about 13,800 shares left. Last change |

**What the evidence supports.** The gap in updates fits a liquidity problem, but does not prove one. Redemptions worth about $163,000 then went through in January and February, after the flag was added. No source linking this vault to xUSD was found. TVL fell from a peak of $263,583 to $14,364, and the price has been stale for seven months. The June loss is unexplained.

On 1 January 2027 Lagoon reported nearly all holdings in one AUSD market on Silo ([holdings](https://app.lagoon.finance/api/vault-composition?chainId=43114&address=0xb8a14b03900828f863aedd9dd905363863bc31f4)). Whether that market had xUSD exposure was not checked.

**Outcome: flag kept.** `flag.py` now records these figures. The public note no longer blames xUSD and describes the stale price and the unexplained loss instead. The vault looks abandoned, and its current liquidity was not tested.


## Vaults unknown to Lagoon, and broken prices

### MVP_HOPPER_USDC (Arbitrum)

`0x49e09ec55a2d278adc841151a4bc07f34947072a`. Lagoon returns "Vault not found". First price 8 October 2024.

- **It holds a fake USDC.** Its asset is `0xe03253a01f4d23805a7589b5c72a7f56412c5309`. The verified source names the contract `FakeUSDCoin`, in a deployment script: <https://sourcify.dev/server/v2/contract/42161/0xe03253a01f4d23805a7589b5c72a7f56412c5309?fields=compilation>.
- It has 18 decimals, while real USDC on Arbitrum has 6. In a simulated call, an arbitrary address could mint it. Supply is about 10 trillion.
- The $22,549 TVL, and the peak of $1.06M, are therefore not real money.
- The price jumped 52.24% on 8 November 2024 and has not changed since.
- The name matches Hopper Labs, Lagoon's developer (<https://github.com/hopperlabsxyz>). That it is their test vault is an inference.

**Outcome: flagged `abnormal_tvl`.** The export treats this token as USDC because of its symbol, so other vaults with imitation tokens could be affected. That was not investigated.

### Septim USD (Ethereum)

`0x122c6032d6ab8c133f553e84d2433d6137302d5c`, symbol sepUSD. Lagoon returns "Vault not found". First price 29 October 2026.

- The price has always been 1.000000. TVL has grown from $10,098 to $18,315, with the share count rising to match.
- The asset is real USDC. The vault's Safe has one signer, which is itself a contract with no verified source on Sourcify.
- Who runs it: not found.

**Outcome: no manual flag.** It is unidentified, which is what `unlisted` is for.

### All-time high (Base)

`0x7d8fab3e65e6c81ea2a940c050a7c70195d1504f`, symbol ATH1. Lagoon returns "Vault not found". First price 25 February 2025.

- **This appears to be Trading Strategy's own vault.** The [company blog](https://tradingstrategy.ai/blog/cryptocurrency-trading-strategy-buying-all-time-high-tokens) says its all-time-high strategy is deployed as a Lagoon vault on Base, and this address is the default in `scripts/lagoon/redemption-status.py` and `read-depositors.py`. Vault page: <https://tradingstrategy.ai/trading-view/vaults/all-time-high-base-2>.
- Return +3.23%, maximum drawdown -84.4%. There are 53 steps above 5%.
- Several are valuation errors by appearance, because they reverse within hours on an unchanged share count:

  | Date | Drop | Recovery |
  | --- | ---: | ---: |
  | 14 Jun 2025 | -66% | +212%, 7 hours later |
  | 28 Jun 2025 | -79% | +378%, 5 hours later |

- On 2 February 2026 TVL fell from $59,057 to $5,450 as most shares were redeemed. The last change was on 21 February 2026.

**Outcome: no manual flag.** The volatility and drawdown figures are distorted and the vault looks retired.

### DAMM Stablecoin Fund, abandoned first deployment (Arbitrum)

`0xc55c9be465a44717062669d9ebef4a7785cfc2a3`. Hidden on Lagoon. First price 12 August 2025.

- **It looks like an abandoned first attempt at DAMM Capital's public vault.** It was created on 11 August 2025 at 23:06. The public vault, `0xe5d6eb448ac5a762c1ebe8cd1692b9cd08025176`, followed on 12 August at 14:13 with the same name and symbol. Their Safes share three of four signers.
- **The price is a set-up fault.** Total assets were set to $1,090,955 while only 0.000001 shares existed, giving 545 billion per share. Lagoon's formula adds 0.000001 virtual shares to the supply, which halves the plain ratio. Nothing has changed since.
- **The TVL is not backed.** The Safe and the vault hold no USD₮0, and Lagoon reports a Safe balance of 0. Assets held elsewhere cannot be ruled out.
- Sources: [this vault](https://app.lagoon.finance/api/vault?chainId=42161&address=0xc55c9be465a44717062669d9ebef4a7785cfc2a3), [public vault](https://app.lagoon.finance/api/vault?chainId=42161&address=0xe5d6eb448ac5a762c1ebe8cd1692b9cd08025176).

**Outcome: flagged `broken`.** It is not evidence against DAMM Capital. Without an entry, $1.09M that appears not to exist becomes visible and could count towards totals.

### TetLAg (Arbitrum)

`0x4bffc9c90bd68b60886bbab59d9bfad89f426776`, symbol TL. Hidden on Lagoon. Created 22 December 2025, first price 20 September 2026.

- Same fault: $20,010 of assets against 0.0000048 shares, or about 3.4 billion per share with the 0.000001 virtual shares included. It has never changed.
- The Safe holds $11.50 of USD₮0. It has one signer, and two events are recorded.
- The name and activity suggest a test. Who runs it: not found.
- Source: [Lagoon API](https://app.lagoon.finance/api/vault?chainId=42161&address=0x4bffc9c90bd68b60886bbab59d9bfad89f426776).

**Outcome: flagged `broken`**, as with DAMM.


## Not checked

- Whether a vault's assets exist offchain or on other chains, for any vault.
- Transaction-level history. Explorer APIs blocked automated access, so deployers and the callers of individual valuation updates are not identified.
- X accounts and Telegram groups, apart from the Tulipa post.
- The September 2026 review left no evidence to compare against. [PR #1605](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1605) lists eight of the vaults with TVL only, and no manager evidence for any of them.
