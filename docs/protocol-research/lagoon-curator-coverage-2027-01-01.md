# Lagoon curator coverage, January 2027

Checked on 1 January 2027 against the 179 Lagoon vaults in the public export. The plan is in [Lagoon API listing fixes](../claude-plans/2027-01-01-lagoon-api-listing-fixes.md).

"Roles" means the owner, Safe, fee receiver, valuation manager and whitelist manager in Lagoon's vault API. Safe signers were read onchain with `getOwners()`. A role address shared with a vault whose curator is published counts as evidence. A shared name alone does not.

**Outcome:** Etesia Research was the only curator name without a profile, and now has one. Three wrong attributions are fixed. 15 vaults without a published curator are now mapped by address, 14 of them to existing profiles.

## Open questions

1. **Live Flint vaults may have the wrong curator.** Lagoon publishes 9Summits for Flint EUR (`0x5f9efcc0…`, $899k) and Flint USD (`0xd2386d84…`, $374k). [Flint's documentation](https://flint-rwa.gitbook.io/flintrwa-docs/about/team) says Ellen Capital curates both and supplies valuations. Onchain, their valuation manager is the Safe that owns the five smartDCA vaults on Ellen Capital's site. Not changed: confirm with Lagoon or Flint first.
2. **Operators without a profile.** Trading Strategy runs HyperAI, Master Vault, All-time high (Base) and the two Lighter vaults, and very probably Memex. SUPRO Finance, Dark Jedi Quant and ATTRIUS CAPITAL are also proven operators.
3. **Dynamic Alpha and Smart Beta (8 vaults, $3.8M) probably belong to 722 Capital**, but this is not proven.

## Coverage of Lagoon's 31 curator names

30 of 31 already mapped to a profile. Only Etesia Research was missing. Counts are vaults in our 179 rows that publish the name; a co-curated vault counts once for each name. Alchemix and Hemi have none in these rows. Source: [curator registry](https://app.lagoon.finance/api/curators) and the vault API.

| Lagoon name | Lagoon slug | Our profile | Vaults |
| --- | --- | --- | ---: |
| 1212 Capital | `1212-capital` | `1212-capital` | 2 |
| 722 Capital | `722-capital` | `722-capital` | 5 |
| 9Summits | `9summits` | `9summits` | 13 |
| Alchemix | `alchemix` | `alchemix` | 0 |
| Ammalgam | `ammalgam` | `ammalgam` | 1 |
| DACM | `dacm` | `dacm` | 1 |
| DAMM Capital | `damm-capital` | `damm-capital` | 1 |
| DeTrade | `detrade` | `detrade` | 4 |
| Ellen Capital | `ellen-capital` | `ellen-capital` | 2 |
| Etesia Research | `etesia-research` | `etesia-research` (new) | 1 |
| Everything | `everything` | `everything` | 1 |
| Excellion Finance | `excellion-finance` | `excellion-finance` | 1 |
| Gami | `gami-capital` | `gami` | 10 |
| Hub Capital | `hub-capital` | `hub-capital` | 2 |
| Kamui | `kamui` | `kamui` | 3 |
| MoneyFi | `money-fi` | `money-fi` | 1 |
| Mt Pelerin | `mt-pelerin` | `mt-pelerin` | 5 |
| Murmurr | `murmurr` | `murmurr` | 1 |
| NAVI Protocol | `navi` | `navi` | 1 |
| Odyssey Digital AM | `odyssey-digital-am` | `odyssey-digital-am` | 1 |
| Rho X | `rho-labs` | `rho-labs` | 1 |
| σ-Labs | `sigma-labs` | `sigma-labs` | 2 |
| Syntropia | `syntropia` | `syntropia` | 3 |
| TruMarket | `trumarket` | `trumarket` | 1 |
| Tulipa Capital | `tulipa-capital` | `tulipa-capital` | 4 |
| VOLTA90 | `volta90` | `volta90` | 1 |
| Zharta Finance | `zharta-finance` | `zharta-finance` | 1 |
| Hemi | not in registry | `hemi` | 0 |
| MSA | not in registry | `my-seed-advisor` | 2 |
| Nara Capital | not in registry | `nara-capital` | 1 |
| Stake Capital | not in registry | `stake-capital` | 1 |

Slugs differ only for Gami (`gami-capital` there, `gami` here).

### Co-curated vaults

An export row holds one curator. The resolver takes the first published name that matches, unless an address override applies.

| Vault | Chain | Address | Lagoon publishes | We export | TVL |
| --- | ---: | --- | --- | --- | ---: |
| Cross-chain USDC Lending | 1 | `0xf02030ab0d7385ce4cc2f7f64b7b44430fb44c89` | σ-Labs, Ellen Capital | `sigma-labs` | $1,882,362 |
| Stablecoin Market Making | 1 | `0x8595f5ee036e1f7c4f3ca66327ba5f38c21cb7fb` | σ-Labs, Ellen Capital | `sigma-labs` | $492,344 |
| MSA - Portefeuille Dynamique | 8453 | `0xf56bfe07b8d6e6d74258cdb6969a633629b06b08` | MSA, Gami | `gami` | $175,236 |
| MSA - Portefeuille Défensif | 8453 | `0xb725f2277f3f62ad017a6dc418433b326a9f6334` | MSA, Gami | `my-seed-advisor` | $27,857 |
| Turtle Avalanche USDC | 43114 | `0x3048925b3ea5a8c12eecccb8810f5f7544db54af` | Tulipa Capital, 9Summits | `tulipa-capital` | $16,705 |
| Gami Capital lvlUSD | 1 | `0x59b7942f7d2afd085691ce65c152e0d38d4eff22` | Gami, Stake Capital | `gami` | $1,604 |

The two MSA vaults publish the same pair but export different curators. An address override sends Portefeuille Dynamique to `gami`, while Portefeuille Défensif takes the first name, `my-seed-advisor`. This was left as it is.

## Etesia Research

| Item | Value | Source |
| --- | --- | --- |
| Website | https://www.etesiar.com | [Lagoon registry](https://app.lagoon.finance/api/curators) |
| X | `etesiaresearch` | Footer link and `twitter:site` tag on [etesiar.com](https://www.etesiar.com) |
| LinkedIn | Not found | Not linked from the site, docs or GitHub. Guessed LinkedIn URLs were blocked, so this is not proof that none exists |
| RSS | Not found | The [blog](https://www.etesiar.com/blog) declares no feed; `/rss.xml`, `/feed.xml` and `/blog/rss.xml` return 404 |
| Entity | Etesia Research Inc. Not a regulated asset manager. Place of incorporation not stated | [Regional availability](https://docs.etesiar.com/regional-availability) |
| Team | Two senior systematic portfolio managers and one blockchain engineer, unnamed | [Lagoon registry](https://app.lagoon.finance/api/curators) |
| Founder background | Former systematic portfolio manager at a FINMA-regulated CTA; self-reported. This page gives a team size of 2 | [Stellar Community Fund](https://communityfund.stellar.org/project/etesia-rgj) |
| Business | Systematic strategies through vaults, separately managed accounts, and copy trading on OKX and Binance | [etesiar.com](https://www.etesiar.com) |
| GitHub | `Etesia-Research` | [GitHub](https://github.com/Etesia-Research) |
| Logo, recommended | https://www.etesiar.com/icon-512.png (white and teal Σα on a dark tile) | [Web manifest](https://www.etesiar.com/site.webmanifest) |
| Logo, alternatives | [Reversed wordmark SVG](https://www.etesiar.com/logos/etesia-wordmark-reversed.svg), [Lagoon copy, JPEG](https://cdn.lagoon.finance/curators/etesia) | |

### Its vaults

| Contract | What Etesia calls it | Note |
| --- | --- | --- |
| HyperEVM `0xf38760cf03b1271746bdc4628e811d8e9c4eb09e` | Etesia Multistrat, current | In our data, $93k. Resolves through `lagoon-curator`. Its page is [etesia-multistrat-4](https://tradingstrategy.ai/vaults/etesia-multistrat-4); Etesia Trend Following is at [etesia-multistrat-2](https://tradingstrategy.ai/vaults/etesia-multistrat-2). Both were checked against the contract addresses |
| HyperEVM `0xb718bdaa857d5ab82c09c7f0c75bfba2f831090a` | **Etesia Trend Following** | In our data, $5k. Hidden, no published curator, and its onchain name is Etesia Multistrat. Mapped by address, with its own description |
| HyperEVM `0xe6b30da13c2c97aacd8ba3df4e97977725847fca` | Previous Multistrat, retired | Not in our 179 rows |
| Hyperliquid native `0x4b891614af47c62fe740c72811893b0a5ae6d7a6` | Hyperliquid Native Vault, named "Etesia CTA Tide" there | Its leader is the admin wallet in Etesia's docs. Optional override under chain 9999 |

Sources: [contract addresses](https://docs.etesiar.com/addresses) and [other deployments](https://docs.etesiar.com/other-deployments).

The profile is [etesia-research.yaml](../../eth_defi/data/feeds/curators/etesia-research.yaml). Performance figures on Etesia's site are its own and unaudited, so they are left out.

## Wrong Lighter and Cap matches

### Cause

Lagoon publishes no curator for these three vaults, and they have no address override or declared slug. `identify_curator()` therefore reaches step 8, the vault-name match. `_build_matching_patterns()` turns every profile's `name` into a case-insensitive whole-word pattern unless the slug is in `METADATA_ONLY_CURATOR_SLUGS`.

| Vault | Pattern | From | Real operator |
| --- | --- | --- | --- |
| Lighter strategy portfolio `0xbdea51cbc78fd7df7992452aa66ff01a7f8ac783` | `\bLighter\b` | `name` in `lighter.yaml` | Trading Strategy: [metadata with this contract](https://lix.tradingstrategy.ai/metadata) |
| Lighter AI multistrategy `0xaadc62356890f6c581d88bd06d310beb2a90f1b5` | `\bLighter\b` | Same | Trading Strategy: [metadata with this contract](https://lighter-ai.tradingstrategy.ai/metadata) |
| ATTRIUS CAP USD `0x8fa232a3d471cb2a3426b16dec1482f90e79e126` | `\bCAP\b` | `name` in `cap.yaml` | ATTRIUS CAPITAL: [its site](https://attrius.capital) carries this contract in its code and links [X](https://x.com/ATTRIUS_). "CAP" is short for Capital |

The address check for Lighter's own pools (step 5) does not help: it runs only when the protocol is `lighter`.

### Fix

`LAGOON_NAME_EXCLUDED_CURATOR_SLUGS` in [curator.py](../../eth_defi/vault/curator.py) stops a Lagoon vault name from crediting Cap or any protocol that runs its own vaults. Exact addresses and the names Lagoon publishes still match.

Checked against all 68,257 stored vaults in the 24 December 2026 snapshot:

- In the public export, exactly the three wrong matches change, each to no curator.
- Among smaller Lagoon vaults it also clears Lighter test vaults, a second ATTRIUS vault, and vaults named after Hyperliquid and GRVT, such as "S&P500 Hyperliquid Synth". None is a protocol system vault.
- No other protocol changes. Excluding `cap` everywhere would also have stopped "Cap USDC" matching on Morpho.

`sky` is a similar risk ("v2 sky vault", "Sky USDC Vault" in the inventory). It is not excluded because those vaults were not investigated.

The fix leaves the three vaults with no curator. Naming the right one needs Trading Strategy and ATTRIUS CAPITAL profiles plus address overrides.

### All 24 attributions that come only from a vault name

The other 73 attributions come from Lagoon's published name (56) or an address override (17). 21 of these 24 must survive the fix, and do.

| Vault | Chain | Address | TVL | Curator today | Independent check |
| --- | ---: | --- | ---: | --- | --- |
| Der base USDC | 1 | `0xba6cfe8a9d199cd7f3e50114c4e4ec66f2d52c87` | $3,521,286 | `der` | Shares owner and valuation manager with the other two Der vaults. No public identity |
| Der USDC | 1 | `0xf10801bcc3deaf467fb8b3dbb7430111822e6dab` | $1,994,968 | `der` | Same |
| Syntropia USDC #2 | 1 | `0x8e58388e11edda9a4ae40181f44763c1cfdd5355` | $1,720,197 | `syntropia` | Corroborated: [Syntropia's API](https://syntropia.ai/api/transparency) lists it. See the [reviewed vaults](lagoon-reviewed-vaults-2027-01-01.md) |
| DAMM Stablecoin Fund | 42161 | `0xc55c9be465a44717062669d9ebef4a7785cfc2a3` | $1,090,955 | `damm-capital` | Corroborated: Safe signers shared with the listed DAMM fund |
| Der EURC | 1 | `0xec5dfbb37bf296980d15086b6edfbd12d2836e50` | $290,811 | `der` | Same |
| Noon STS USDC | 1 | `0xb993c32f578e5156369330787cf8c8fe033bf40e` | $199,999 | `noon` | Not corroborated: no shared role address, not in Noon docs |
| Gami D1 | 1 | `0x16b85563902556d205f5c2b4485df3d26b153f96` | $162,605 | `gami` | Corroborated: Lagoon's text says it is actively managed by Gami Labs |
| Mt Pelerin x Montaigne - Strategy pool | 1 | `0x14b8de97d078cabf38ba3d0b7e067618f0e8ab7d` | $129,437 | `mt-pelerin` | Corroborated: signers and security council shared with listed Mt Pelerin vaults |
| Syntropia <> Resupply | 1 | `0xa96bc6e084aad6976d25df9431525ed2c4d3cae4` | $128,093 | `syntropia` | Not corroborated by role address |
| Cassa Yen Carry & Divergence Trade | 9745 | `0xff5ef6464896516c6ccf60da9e199680929fb01c` | $118,947 | `cassa` | Not corroborated; not on cassa.fyi or its data room |
| TID Capital Perp Market Maker | 42161 | `0x7f14715bc12214f1ff26a6863334e7c8b644f4f7` | $105,981 | `tid-capital` | Shares owner with the other three TiD vaults |
| Kamui Gearbox PoC | 1 | `0xe9fc51df9168361c9cf00383c644ae9dcf2ad6b0` | $80,000 | `kamui` | Corroborated: five role addresses shared with listed Kamui vaults |
| Sentinel Flagship | 999 | `0xe686caaa4dc0cffa5156420dae04bb1773adace1` | $68,060 | `sentinel` | Not corroborated; address absent from sentinel.codes and its docs. Generic word, so the weakest of the 21 |
| TID Capital Plasma Yield | 9745 | `0x0c1c83c9c203f6920726a0045ff1ea95e9698d0a` | $33,501 | `tid-capital` | Shares owner with the other TiD vaults |
| Lighter strategy portfolio | 1 | `0xbdea51cbc78fd7df7992452aa66ff01a7f8ac783` | $18,294 | `lighter` | **Wrong**: Trading Strategy vault |
| ATTRIUS CAP USD | 1 | `0x8fa232a3d471cb2a3426b16dec1482f90e79e126` | $17,781 | `cap` | **Wrong**: ATTRIUS CAPITAL vault |
| Lighter AI multistrategy | 1 | `0xaadc62356890f6c581d88bd06d310beb2a90f1b5` | $13,560 | `lighter` | **Wrong**: Trading Strategy vault |
| TiD Capital Avalanche Yield | 43114 | `0xe33e36aac3d791b55d8bd3f1fc8fc84dc5515b5b` | $10,150 | `tid-capital` | Shares owner with the other TiD vaults |
| DeTrade Applefarm USDC | 8453 | `0x551490f2379d4d814fb222bc877c0dbdf9d8fd6a` | $10,000 | `detrade` | Corroborated: fee receiver and valuation manager shared with listed DeTrade vaults |
| Tulipa TAC USR | 1 | `0x33c12e0183a3f0c63db925a333da3ec27831624a` | $1,805 | `tulipa-capital` | Corroborated: fee receiver and valuation manager shared with listed Tulipa vaults |
| Noon STS USDC | 1 | `0xcf0abd5c22f0beac4dcbce0eda04a7e01251bb53` | $13 | `noon` | Not corroborated; no role shared with the other Noon vault either |
| DeTrade AUSD-MON Uni v4 Delta-Neutral | 143 | `0x73758f23fa72d85438a27a9df6220244550e020d` | $1 | `detrade` | Corroborated, as above for DeTrade |
| DeTrade Curve LST Delta-Neutral | 143 | `0x2b7c3d4f7066ae24c483a361e7778632c24f95ae` | $0 | `detrade` | Corroborated, as above for DeTrade |
| TID Capital Arbitrum Yield | 42161 | `0x647b5ad322c9173a8d3bdf8041b8bddfc456ddc4` | $0 | `tid-capital` | Shares owner with the other TiD vaults |

"Not corroborated" means no second source was found, not that the match is wrong.

## Vaults without a curator

All 82 have an outcome: 23 attributed ($6,499,785), 15 deferred ($5,411,298), 44 no evidence ($11,608,174).

"Attributed" with "no profile" means the operator is proven but needs a new curator profile before we can export it. Profiles that already existed cover 15 of the attributed vaults. `curator.py` maps 14 of them by address; the other, Test SCR, is a test vault. It also maps Etesia Trend Following to the new profile.

### $250,000 or more (21 vaults)

| Vault | Chain | Address | TVL | Outcome | Curator | Evidence or gap |
| --- | ---: | --- | ---: | --- | --- | --- |
| TowerBridge | 1 | `0x22f99228f3ba7cfc7189ddf14366970fe0cef0cb` | $4,560,925 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x22f99228f3ba7cfc7189ddf14366970fe0cef0cb). Web search found no operator |
| Dynamic Alpha Fundamental 2X | 42161 | `0xc047d64dafe9e6ac76508835c17c6719f9278c1c` | $3,429,545 | deferred | - | Strong lead to 722 Capital: seven of the signers, including all four on its Safe, also control [Yield Algo Trading](https://app.lagoon.finance/api/vault?chainId=42161&address=0x99cd0b8b32b15922f0754fddc21323b5278c5261), which Lagoon publishes as 722 Capital. No role contract is identical, no other 722 vault shares a signer, and neither party states the link |
| Angmar Capital | 42161 | `0x1723cb57af58efb35a013870c90fcc3d60174a4e` | $2,651,813 | no evidence | - | [angmarcapital.com](https://angmarcapital.com) is a stock research tool owned by Arkenstone Holding and does not mention a vault. Shared name only. Aggregators just repeat the vault name |
| Supro Vault | 56 | `0x2795f40bf9a20575125a8f42daa6461b4c0e5615` | $2,108,289 | attributed | SUPRO Finance (no profile) | [Operator site](https://suprofinance.xyz) and [transparency page](https://app.suprofinance.xyz/transparency) publish this contract. This proves the operator, not the maritime credit claims |
| UEB3 | 1 | `0x23b27310451f2754de34d9c04aa24e8be367124a` | $1,120,146 | deferred | - | Same fee-receiver Safe as the other three in this group: [roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x23b27310451f2754de34d9c04aa24e8be367124a). The name "Jarvis" is the only identity lead; [jarvis.network](https://jarvis.network) does not mention the vaults |
| Odyssey Stablecoins Discretionary | 1 | `0xfd104766499a3ff60ea85b5c6015ba9e32b8c891` | $938,628 | attributed | odyssey-digital-am | Same owner, fee receiver and valuation manager as Moon Digital AM USDC, which Lagoon publishes as Odyssey Digital AM: [this vault](https://app.lagoon.finance/api/vault?chainId=1&address=0xfd104766499a3ff60ea85b5c6015ba9e32b8c891), [Moon Digital](https://app.lagoon.finance/api/vault?chainId=1&address=0xa00f63e85b3d242568a9edecb48f5e2cf879b07b) |
| Odyssey USDC | 1 | `0xd167e1362d97f5ca0cb87b2e08c1fb231f574c52` | $847,704 | attributed | odyssey-digital-am | Same owner, fee receiver and valuation manager as Moon Digital AM USDC, which Lagoon publishes as Odyssey Digital AM: [this vault](https://app.lagoon.finance/api/vault?chainId=1&address=0xd167e1362d97f5ca0cb87b2e08c1fb231f574c52), [Moon Digital](https://app.lagoon.finance/api/vault?chainId=1&address=0xa00f63e85b3d242568a9edecb48f5e2cf879b07b) |
| Delta Neutral | 1 | `0xf02bdac59ca77e9899ad68ef5a5f2af8bff49fd8` | $837,517 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0xf02bdac59ca77e9899ad68ef5a5f2af8bff49fd8). Web search found no operator |
| Flint EUR | 1 | `0xe5185818dc3c7deb3327fa7f594026e66cfbaae7` | $698,154 | attributed | 9summits | Fee receiver is the one used by eight vaults Lagoon publishes as 9Summits, and the valuation manager by four of them: [roles](https://app.lagoon.finance/api/vault?chainId=1&address=0xe5185818dc3c7deb3327fa7f594026e66cfbaae7). See the Flint conflict below |
| Muchacho USDC | 1 | `0xef39d77c7fb6224ac974c5fa4e3151a6c6ce9594` | $577,715 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0xef39d77c7fb6224ac974c5fa4e3151a6c6ce9594). Web search found no operator |
| Evergreen.001 | 1 | `0xb1e65871a38a483eee9436791ac016ddce3ae4ad` | $550,920 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0xb1e65871a38a483eee9436791ac016ddce3ae4ad). Web search found no operator |
| Odyssey EURC | 1 | `0xbc61b1398d2eefa0bc5c3e34511d67606551a6bf` | $403,581 | attributed | odyssey-digital-am | Same owner, fee receiver and valuation manager as Moon Digital AM USDC, which Lagoon publishes as Odyssey Digital AM: [this vault](https://app.lagoon.finance/api/vault?chainId=1&address=0xbc61b1398d2eefa0bc5c3e34511d67606551a6bf), [Moon Digital](https://app.lagoon.finance/api/vault?chainId=1&address=0xa00f63e85b3d242568a9edecb48f5e2cf879b07b) |
| USDC Yield | 42161 | `0x307139c61d3f884def18c8dc1676eb88e1ed7839` | $368,118 | no evidence | - | USDC Yield and TRX staking are run by one account ([roles](https://app.lagoon.finance/api/vault?chainId=42161&address=0x307139c61d3f884def18c8dc1676eb88e1ed7839)); operator not found |
| Ultimatum | 42161 | `0xfc47d601f205ef6b73ed5e03d5fef69617b085ba` | $334,237 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=42161&address=0xfc47d601f205ef6b73ed5e03d5fef69617b085ba). Web search found no operator |
| gsmartDCA | 1 | `0xa65bb6b69427fc3bc00d3479e358efd9c60cdc4b` | $301,309 | attributed | ellen-capital | [Ellen Capital's site bundle](https://www.ellen.capital/assets/index-Co8rWiqX.js) lists its Smart DCA programmes as `gsmartDCA · Lagoon`; the investor address it gives holds shares in this contract. [Roles](https://app.lagoon.finance/api/vault?chainId=1&address=0xa65bb6b69427fc3bc00d3479e358efd9c60cdc4b) |
| Dynamic Alpha Sentiment 2X | 42161 | `0x57587aee66d70d99024b02919901cfe552f5a0d4` | $290,257 | deferred | - | Strong lead to 722 Capital: seven of the signers, including all four on its Safe, also control [Yield Algo Trading](https://app.lagoon.finance/api/vault?chainId=42161&address=0x99cd0b8b32b15922f0754fddc21323b5278c5261), which Lagoon publishes as 722 Capital. No role contract is identical, no other 722 vault shares a signer, and neither party states the link |
| fsmartDCA | 1 | `0xeee210457620c065a23ead4ade27d54234d2d43e` | $277,309 | attributed | ellen-capital | [Ellen Capital's site bundle](https://www.ellen.capital/assets/index-Co8rWiqX.js) lists its Smart DCA programmes as `fsmartDCA · Lagoon`; the investor address it gives holds shares in this contract. [Roles](https://app.lagoon.finance/api/vault?chainId=1&address=0xeee210457620c065a23ead4ade27d54234d2d43e) |
| Working USDC | 42161 | `0x28d6ca1fb1559ebe3023d668979aad1d477f0777` | $273,980 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=42161&address=0x28d6ca1fb1559ebe3023d668979aad1d477f0777). Web search found no operator |
| ffsmartDCA | 1 | `0xbe4e5fc9f717ab9d235dd10704350ff42b1c2f71` | $262,606 | attributed | ellen-capital | [Ellen Capital's site bundle](https://www.ellen.capital/assets/index-Co8rWiqX.js) lists its Smart DCA programmes as `ffsmartDCA · Lagoon`; the investor address it gives holds shares in this contract. [Roles](https://app.lagoon.finance/api/vault?chainId=1&address=0xbe4e5fc9f717ab9d235dd10704350ff42b1c2f71) |
| Block4Block | 1 | `0x9fdbaaa76194d56e49cade12c1f216f47d2b865e` | $261,187 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x9fdbaaa76194d56e49cade12c1f216f47d2b865e). Web search found no operator |
| AlphaBerry USDT | 1 | `0x391c3b697d0a41934fcb311bf050eb372ab5c9fd` | $251,526 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x391c3b697d0a41934fcb311bf050eb372ab5c9fd). Web search found no operator |

### Below $250,000 (61 vaults)

| Vault | Chain | Address | TVL | Outcome | Curator | Evidence or gap |
| --- | ---: | --- | ---: | --- | --- | --- |
| CARRY EUR73 | 1 | `0x2735a2b75261a52e5bae866c16f843d049f96906` | $206,714 | deferred | - | Same fee-receiver Safe as the other three in this group: [roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x2735a2b75261a52e5bae866c16f843d049f96906). The name "Jarvis" is the only identity lead; [jarvis.network](https://jarvis.network) does not mention the vaults |
| pyUSDC | 1 | `0x175ea882b492c9b7a6d5852fe9da560dc7af1c72` | $169,268 | no evidence | - | pyUSDC and mUSDCx share two Safe signers ([roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x175ea882b492c9b7a6d5852fe9da560dc7af1c72)); operator not found |
| Excellion Plasma Vault | 9745 | `0x3b9846b9341c16e334b2bb83897fb53eca74922b` | $166,905 | deferred | - | Name and symbol (`exUSDT0`) match Excellion Finance, but no role address is shared with its listed Avalanche vault ([roles](https://app.lagoon.finance/api/vault?chainId=9745&address=0x3b9846b9341c16e334b2bb83897fb53eca74922b)) and [excellion.finance](https://excellion.finance) does not list the contract |
| Odyssey Stablecoins Systematic | 1 | `0x06940f2a8db4d579eebbc03f8dfa2abf46d64a41` | $166,774 | attributed | odyssey-digital-am | Same owner, fee receiver and valuation manager as Moon Digital AM USDC, which Lagoon publishes as Odyssey Digital AM: [this vault](https://app.lagoon.finance/api/vault?chainId=1&address=0x06940f2a8db4d579eebbc03f8dfa2abf46d64a41), [Moon Digital](https://app.lagoon.finance/api/vault?chainId=1&address=0xa00f63e85b3d242568a9edecb48f5e2cf879b07b) |
| RB Capital Yield | 8453 | `0x63b04d3ce2c14f6d308657ab73ac92fc1a0b1075` | $156,350 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=8453&address=0x63b04d3ce2c14f6d308657ab73ac92fc1a0b1075). Web search found no operator |
| esmartBTC | 1 | `0x6c8dc1bf9b5945543bcb046b1e6ab258e57b33d2` | $151,628 | attributed | ellen-capital | [Ellen Capital's site bundle](https://www.ellen.capital/assets/index-Co8rWiqX.js) lists its Smart DCA programmes as `esmartBTC · Lagoon`; the investor address it gives holds shares in this contract. [Roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x6c8dc1bf9b5945543bcb046b1e6ab258e57b33d2) |
| AltaETF | 1 | `0x3be67ba2d3fec744d1d2b5d564c83f57372578e4` | $134,455 | no evidence | - | Flexible Crypto Fund, Stable Recurring Revenues and AltaETF share a signer ([roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x3be67ba2d3fec744d1d2b5d564c83f57372578e4)); operator not found |
| ismartDCA | 1 | `0x29bac08f328f03d7ab36b8ba7aed48153d3afe5c` | $132,935 | attributed | ellen-capital | [Ellen Capital's site bundle](https://www.ellen.capital/assets/index-Co8rWiqX.js) lists its Smart DCA programmes as `ismartDCA · Lagoon`; the investor address it gives holds shares in this contract. [Roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x29bac08f328f03d7ab36b8ba7aed48153d3afe5c) |
| EUR Carry 73 | 8453 | `0xa8f97f17f963daba45ae1244eb5089bf02be1284` | $97,010 | deferred | - | Same fee-receiver Safe as the other three in this group: [roles](https://app.lagoon.finance/api/vault?chainId=8453&address=0xa8f97f17f963daba45ae1244eb5089bf02be1284). The name "Jarvis" is the only identity lead; [jarvis.network](https://jarvis.network) does not mention the vaults |
| Etesia Multistrat | 999 | `0xf38760cf03b1271746bdc4628e811d8e9c4eb09e` | $92,704 | attributed | etesia-research (new) | Published by Lagoon: [record](https://app.lagoon.finance/api/vault?chainId=999&address=0xf38760cf03b1271746bdc4628e811d8e9c4eb09e); listed in [Etesia addresses](https://docs.etesiar.com/addresses) |
| Bayalis EUR | 8453 | `0x5f79a4d8400e95399f868b5966d68881568684e5` | $57,746 | no evidence | - | The three Bayalis vaults share an owner ([roles](https://app.lagoon.finance/api/vault?chainId=8453&address=0x5f79a4d8400e95399f868b5966d68881568684e5)). [bayalis.com](https://bayalis.com) is an information security firm with no link shown |
| HyperAI Vault | 999 | `0xc723add84ee4646044ff28e552808e0a3ac48b54` | $49,125 | attributed | Trading Strategy (no profile) | Published as its own vault with this contract address: [metadata](https://hyper-ai.tradingstrategy.ai/metadata), [strategies page](https://tradingstrategy.ai/strategies) |
| FLEXIBLE CRYPTO FUND | 1 | `0x06973fbca7c589d10dfbe45d694dce634bff6165` | $46,400 | no evidence | - | Flexible Crypto Fund, Stable Recurring Revenues and AltaETF share a signer ([roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x06973fbca7c589d10dfbe45d694dce634bff6165)); operator not found |
| TRX staking | 42161 | `0x433d416cb1437ea5712d82db57ce4221b01c4b39` | $42,098 | no evidence | - | USDC Yield and TRX staking are run by one account ([roles](https://app.lagoon.finance/api/vault?chainId=42161&address=0x433d416cb1437ea5712d82db57ce4221b01c4b39)); operator not found |
| LongUSDshortEURO x10 | 1 | `0x2fb692ab4bb91ec5e3d2153d102220b19b7effdb` | $36,530 | deferred | - | [Flint docs](https://flint-rwa.gitbook.io/flintrwa-docs/llms-full.txt) document this exact contract and its Safe, and say the Flint team runs the EUR/USD hedge, but do not say who manages this vault |
| Bayalis EUR | 1 | `0x09857dd84fde6cf5fec2849d703461157ad7f562` | $34,673 | no evidence | - | The three Bayalis vaults share an owner ([roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x09857dd84fde6cf5fec2849d703461157ad7f562)). [bayalis.com](https://bayalis.com) is an information security firm with no link shown |
| mUSDCx | 1 | `0x8a52dc763a89cab9ab0aad4044e6b089af053323` | $31,815 | no evidence | - | pyUSDC and mUSDCx share two Safe signers ([roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x8a52dc763a89cab9ab0aad4044e6b089af053323)); operator not found |
| Systematic Vault | 999 | `0xec89fd990ace8b6a451df3e241a065f17fbbdc23` | $26,751 | no evidence | - | The two Systematic vaults share a fee receiver ([roles](https://app.lagoon.finance/api/vault?chainId=999&address=0xec89fd990ace8b6a451df3e241a065f17fbbdc23)); operator not found |
| BCMUSDC | 42161 | `0xae82fdac3397751e099516c9a7220922b651dcbe` | $26,192 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=42161&address=0xae82fdac3397751e099516c9a7220922b651dcbe). Web search found no operator |
| CHF FX funding USD yield spread | 1 | `0x258da7ac38bcf663b0c1266a32ee2b751825003c` | $26,062 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x258da7ac38bcf663b0c1266a32ee2b751825003c). Record and role check only; no web search made |
| Systematic - Neutral USDC | 999 | `0xa0efb43ab9de61475f33c993b5a8834e211f80bb` | $24,628 | no evidence | - | The two Systematic vaults share a fee receiver ([roles](https://app.lagoon.finance/api/vault?chainId=999&address=0xa0efb43ab9de61475f33c993b5a8834e211f80bb)); operator not found |
| R3USDC | 1 | `0xd07f2b0db0152f420ce142381f4f43e1c6945d3c` | $24,203 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0xd07f2b0db0152f420ce142381f4f43e1c6945d3c). Web search found no operator |
| MVP_HOPPER_USDC | 42161 | `0x49e09ec55a2d278adc841151a4bc07f34947072a` | $22,549 | no evidence | - | Lagoon returns not found, so there are no roles to compare: [response](https://app.lagoon.finance/api/vault?chainId=42161&address=0x49e09ec55a2d278adc841151a4bc07f34947072a) |
| Odyssey Altcoins | 1 | `0x128272086dde4bd54b5a85110f97f07559bf7331` | $22,459 | attributed | odyssey-digital-am | Same owner, fee receiver and valuation manager as Moon Digital AM USDC, which Lagoon publishes as Odyssey Digital AM: [this vault](https://app.lagoon.finance/api/vault?chainId=1&address=0x128272086dde4bd54b5a85110f97f07559bf7331), [Moon Digital](https://app.lagoon.finance/api/vault?chainId=1&address=0xa00f63e85b3d242568a9edecb48f5e2cf879b07b) |
| TetLAg | 42161 | `0x4bffc9c90bd68b60886bbab59d9bfad89f426776` | $20,010 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=42161&address=0x4bffc9c90bd68b60886bbab59d9bfad89f426776). Record and role check only; no web search made |
| Septim USD | 1 | `0x122c6032d6ab8c133f553e84d2433d6137302d5c` | $18,315 | no evidence | - | Lagoon returns not found, so there are no roles to compare: [response](https://app.lagoon.finance/api/vault?chainId=1&address=0x122c6032d6ab8c133f553e84d2433d6137302d5c) |
| Jarvis FX Neutral | 8453 | `0x06e8b5fde792d74fd2112ece0c2c3f1e5b42f394` | $17,062 | deferred | - | Same fee-receiver Safe as the other three in this group: [roles](https://app.lagoon.finance/api/vault?chainId=8453&address=0x06e8b5fde792d74fd2112ece0c2c3f1e5b42f394). The name "Jarvis" is the only identity lead; [jarvis.network](https://jarvis.network) does not mention the vaults |
| Smart Beta Fundamental 2X | 42161 | `0x96eeac5402e5ceda9dc8c0b2c34354408430145e` | $14,314 | deferred | - | Strong lead to 722 Capital: seven of the signers, including all four on its Safe, also control [Yield Algo Trading](https://app.lagoon.finance/api/vault?chainId=42161&address=0x99cd0b8b32b15922f0754fddc21323b5278c5261), which Lagoon publishes as 722 Capital. No role contract is identical, no other 722 vault shares a signer, and neither party states the link |
| F(X)N | 1 | `0x040604bb6f9a909c4eefc65f0e2565f34e0b1389` | $12,359 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x040604bb6f9a909c4eefc65f0e2565f34e0b1389). Record and role check only; no web search made |
| AB Nexus USD Vault | 42161 | `0x14f2a9ebbd7b4d60b925053c6cc7900b48f96400` | $12,293 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=42161&address=0x14f2a9ebbd7b4d60b925053c6cc7900b48f96400). Web search found no operator |
| Master Vault | 42161 | `0x92e07d29b9982d719dc0b38d1a096b52e089d97c` | $11,378 | attributed | Trading Strategy (no profile) | Published as its own vault with this contract address: [metadata](https://master-vault.tradingstrategy.ai/metadata), [strategies page](https://tradingstrategy.ai/strategies) |
| Test | 8453 | `0xe1dd29a45e930059f39dd5b77620d811012d2a41` | $11,000 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=8453&address=0xe1dd29a45e930059f39dd5b77620d811012d2a41). Record and role check only; no web search made |
| Smart Beta Sentiment 2X | 42161 | `0xb414a1f53b987e6b5a33546a165757d3f948b434` | $10,090 | deferred | - | Strong lead to 722 Capital: seven of the signers, including all four on its Safe, also control [Yield Algo Trading](https://app.lagoon.finance/api/vault?chainId=42161&address=0x99cd0b8b32b15922f0754fddc21323b5278c5261), which Lagoon publishes as 722 Capital. No role contract is identical, no other 722 vault shares a signer, and neither party states the link |
| Autonomous Liquidity Plus | 1 | `0x5a97b0b97197299456af841f8605543b13b12ee3` | $10,044 | attributed | almanak | Lagoon's own text says it is built with Almanak's AI Swarm, and it shares its owner with Autonomous Liquidity USD, already mapped to Almanak: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x5a97b0b97197299456af841f8605543b13b12ee3) |
| Risk-Adjusted Yield Vault | 42161 | `0x9b96f5e55d55d38187dedaa68bebbf6983a479ff` | $9,642 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=42161&address=0x9b96f5e55d55d38187dedaa68bebbf6983a479ff). Record and role check only; no web search made |
| Dark Jedi Quant Night Stinger Vault | 999 | `0x706741d8b6934e3fa7195a55efd97305f9d9d0ef` | $9,373 | attributed | Dark Jedi Quant (no profile) | [Operator site](https://darkjedi.us) links this contract and describes the vault |
| Dynamic Alpha Sentiment | 42161 | `0xa1c2c6eaee2999f04286c134e7fe3781f95fc0ea` | $9,117 | deferred | - | Strong lead to 722 Capital: seven of the signers, including all four on its Safe, also control [Yield Algo Trading](https://app.lagoon.finance/api/vault?chainId=42161&address=0x99cd0b8b32b15922f0754fddc21323b5278c5261), which Lagoon publishes as 722 Capital. No role contract is identical, no other 722 vault shares a signer, and neither party states the link |
| USDC liquid strategy | 1 | `0x39a73fd616f705dc4bd2e6f7dbe42b51dae570f0` | $7,536 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x39a73fd616f705dc4bd2e6f7dbe42b51dae570f0). Record and role check only; no web search made |
| Resolved-USR | 1 | `0x58126ea908ee01caaa2c9e52ca67a69220fe4089` | $7,484 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x58126ea908ee01caaa2c9e52ca67a69220fe4089). Record and role check only; no web search made |
| Nutria | 42161 | `0x7c43710b240d1810d9799001ec0964512ffdb077` | $7,421 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=42161&address=0x7c43710b240d1810d9799001ec0964512ffdb077). Record and role check only; no web search made |
| AI SMART-Mix Beta | 42161 | `0x6a8f28da57d471fe9401728cbe815f34d5eb34ad` | $7,132 | deferred | - | Strong lead to 722 Capital: seven of the signers, including all four on its Safe, also control [Yield Algo Trading](https://app.lagoon.finance/api/vault?chainId=42161&address=0x99cd0b8b32b15922f0754fddc21323b5278c5261), which Lagoon publishes as 722 Capital. No role contract is identical, no other 722 vault shares a signer, and neither party states the link |
| Dynamic Alpha Fundamental | 42161 | `0x17cb7a2056f0b9048d247cd16466d722bbe42e4e` | $6,298 | deferred | - | Strong lead to 722 Capital: seven of the signers, including all four on its Safe, also control [Yield Algo Trading](https://app.lagoon.finance/api/vault?chainId=42161&address=0x99cd0b8b32b15922f0754fddc21323b5278c5261), which Lagoon publishes as 722 Capital. No role contract is identical, no other 722 vault shares a signer, and neither party states the link |
| Etesia Multistrat | 999 | `0xb718bdaa857d5ab82c09c7f0c75bfba2f831090a` | $5,337 | attributed | etesia-research (new) | [Etesia addresses](https://docs.etesiar.com/addresses) lists this contract as **Etesia Trend Following**, although its onchain name is Etesia Multistrat |
| All-time high (Base) | 8453 | `0x7d8fab3e65e6c81ea2a940c050a7c70195d1504f` | $5,300 | attributed | Trading Strategy (no profile) | Published as its own vault with this contract address: [metadata](https://base-ath.tradingstrategy.ai/metadata). Lagoon returns not found |
| aiUSDT | 999 | `0x69c96a82b8534aae25b43644d5964c6b8f215676` | $4,855 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=999&address=0x69c96a82b8534aae25b43644d5964c6b8f215676). Web search found no operator |
| Memex memecoin index strategy (Base) | 8453 | `0xdc3c7b473fb67739074e3d5483a9e381d3337ac5` | $2,425 | attributed | Trading Strategy (no profile) | Safe signers shared with Master Vault ([roles](https://app.lagoon.finance/api/vault?chainId=8453&address=0xdc3c7b473fb67739074e3d5483a9e381d3337ac5)) and an archived [Trading Strategy memecoin index on Base](https://tradingstrategy.ai/strategies/base-memex/performance). The contract address itself was not found on that site, so confirm internally |
| Scyther USD | 1 | `0xb9516ba4687a170fbd8d24fb2f7f4b30e7ab42f8` | $2,130 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0xb9516ba4687a170fbd8d24fb2f7f4b30e7ab42f8). Web search found no operator |
| Test SCR | 1 | `0x2f6396db30eeaea8248cd5547da6bed8a13479c9` | $1,664 | attributed | almanak | Test vault. Same owner and whitelist manager as Autonomous Liquidity USD: [roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x2f6396db30eeaea8248cd5547da6bed8a13479c9). Mapping it is optional |
| Hyper Futures Vault | 42161 | `0x8c9e5487bbb195a4d34245cf88cf71e7e9eb7472` | $1,066 | no evidence | - | Hyper Futures and Lagoon DeFi Vault share an owner ([roles](https://app.lagoon.finance/api/vault?chainId=42161&address=0x8c9e5487bbb195a4d34245cf88cf71e7e9eb7472)). The second uses the name Lagoon, which is not evidence that Lagoon runs it |
| Lagoon DeFi Vault | 42161 | `0x13b9f3709b40fc282b6b4def56b0aa1e877cd81a` | $1,061 | no evidence | - | Hyper Futures and Lagoon DeFi Vault share an owner ([roles](https://app.lagoon.finance/api/vault?chainId=42161&address=0x13b9f3709b40fc282b6b4def56b0aa1e877cd81a)). The second uses the name Lagoon, which is not evidence that Lagoon runs it |
| Based Autonomous Liquidity USD | 8453 | `0xb523eee5d77fa3e5a03e4fcd45cdd2b2c762be58` | $1,060 | attributed | almanak | Same owner and whitelist manager as Autonomous Liquidity USD and Plus, and the same product name: [roles](https://app.lagoon.finance/api/vault?chainId=8453&address=0xb523eee5d77fa3e5a03e4fcd45cdd2b2c762be58) |
| STABLE RECURRING REVENUES | 1 | `0xca76fd338ecf8d7b152bd6e9914ffbf155cbe5c6` | $987 | no evidence | - | Flexible Crypto Fund, Stable Recurring Revenues and AltaETF share a signer ([roles](https://app.lagoon.finance/api/vault?chainId=1&address=0xca76fd338ecf8d7b152bd6e9914ffbf155cbe5c6)); operator not found |
| Bayalis USD | 1 | `0x5029db6c80de46b6fea2835cfbfe49b9d97c46eb` | $424 | no evidence | - | The three Bayalis vaults share an owner ([roles](https://app.lagoon.finance/api/vault?chainId=1&address=0x5029db6c80de46b6fea2835cfbfe49b9d97c46eb)). [bayalis.com](https://bayalis.com) is an information security firm with no link shown |
| For Yield v2 | 8453 | `0x2bff679b1a9fbcc202316c1402172747ba2fbf56` | $316 | no evidence | - | The two ForYield vaults share a fee receiver ([roles](https://app.lagoon.finance/api/vault?chainId=8453&address=0x2bff679b1a9fbcc202316c1402172747ba2fbf56)); operator not found |
| LiquidityLand Yield Strategy Vault | 1 | `0xb68890e973439c01db9d9cd4d8acd64d7844b829` | $162 | deferred | - | Name matches [liquidity.land](https://liquidity.land), which does not mention the vault or Lagoon |
| Test Plupen Stable Compounder | 8453 | `0xd2685507978190f4a49048732d0039c924c2451f` | $80 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=8453&address=0xd2685507978190f4a49048732d0039c924c2451f). Record and role check only; no web search made |
| BOLD friendly forks Earn | 1 | `0x68c2243619760abe0982378197c8fef2f651bd31` | $56 | no evidence | - | Curator empty and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x68c2243619760abe0982378197c8fef2f651bd31). Record and role check only; no web search made |
| Yield-ETH Algo Trading | 42161 | `0xc0335a0f2f19d9e578be4e031490d0c14ad36735` | $15 | deferred | - | Strong lead to 722 Capital: seven of the signers, including all four on its Safe, also control [Yield Algo Trading](https://app.lagoon.finance/api/vault?chainId=42161&address=0x99cd0b8b32b15922f0754fddc21323b5278c5261), which Lagoon publishes as 722 Capital. No role contract is identical, no other 722 vault shares a signer, and neither party states the link |
| Coco Vault USDC Core | 1 | `0x51ad629843790388505220f8f2c4817efede4f9b` | $7 | no evidence | - | Curator and links empty, and no role address shared with a known vault: [record](https://app.lagoon.finance/api/vault?chainId=1&address=0x51ad629843790388505220f8f2c4817efede4f9b). Web search found no operator |
| ForYield USDFY | 8453 | `0x075f4d545fda11cd0750ff5c6d2859858d2dfd18` | $4 | no evidence | - | The two ForYield vaults share a fee receiver ([roles](https://app.lagoon.finance/api/vault?chainId=8453&address=0x075f4d545fda11cd0750ff5c6d2859858d2dfd18)); operator not found |
| Odyssey Stablecoins Discretionary | 1 | `0xea5e87d05c883fb51c2437466e003811001a2e25` | $0 | attributed | odyssey-digital-am | Same owner, fee receiver and valuation manager as Moon Digital AM USDC, which Lagoon publishes as Odyssey Digital AM: [this vault](https://app.lagoon.finance/api/vault?chainId=1&address=0xea5e87d05c883fb51c2437466e003811001a2e25), [Moon Digital](https://app.lagoon.finance/api/vault?chainId=1&address=0xa00f63e85b3d242568a9edecb48f5e2cf879b07b) |

### Vault families

- **Odyssey: confirmed.** All six are Odyssey Digital AM.
- **Flint EUR (`0xe5185818…`): 9Summits**, from its roles. The live Flint vaults are the open question above.
- **smartDCA: confirmed as Ellen Capital**, not 9Summits. All five names are in Ellen Capital's site code, and each listed investor address holds 40% to 92% of that vault's shares.
- **Dynamic Alpha: not confirmed.** One signer group runs all eight, including AI SMART-Mix Beta and Yield-ETH Algo Trading.

## Limits

- Role addresses and signers are as of 1 January 2027 and can change.
- Operator evidence shows who runs a vault. It does not verify strategy, assets or returns.
- Site code from Ellen Capital and ATTRIUS can change with the next release.
