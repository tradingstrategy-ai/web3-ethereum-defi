# IPOR Fusion curator review, 14 December 2026

The stablecoin and crypto exports contained 97 distinct IPOR vaults. Of these,
69 had a curator and 28 had none. The new mappings identify managers for 23 of
those 28 vaults, bringing coverage to 92 of 97. They also correct two existing
assignments. Ensuro manages the [Ensuro IPOR Vault](https://tradingstrategy.ai/vaults/ensuro-ipor-vault),
and Tesseract manages the [TESS USDC Ethena Loop Vault](https://tradingstrategy.ai/vaults/tess-usdc-ethena-loop-vault).

The [IPOR catalogue](https://api.ipor.io/fusion/vaults) contained 863 vaults.
The review also identified 12 contracts outside the two IPOR exports.
The scanner treats AlphaYields avKAT on Katana as a generic ERC-4626 vault.
Neither export included a Trading Strategy page for that contract or RHAS OCV-01.

## Attribution evidence

IPOR calls the strategy manager an **atomist**. The [IPOR app](https://app.ipor.io/fusion)
names Ensuro, BTCD Labs and AlphaYields as atomists. The old parser missed
Ensuro and BTCD Labs on two vaults where the manager appeared before the
address. It also assigned Ensuro to the preceding test vault. The corrected
parser matched all 101 address and manager pairs in the JavaScript object tree
of the [reviewed bundle](https://app.ipor.io/assets/index-Cid1m1Ak.js).

- [Ensuro’s investment policy](https://lp.ensuro.co/#asset-management-multi-strategy-vault)
  describes how the insurer invests reserves through IPOR.
- [AlphaYields](https://alphayields.ai/trustcenter) describes how it runs strategies on IPOR Fusion.
- The [IPOR manager profile](https://api.ipor.io/fusion/vaults-customization-list)
  names RHAS as the manager of RWA hub Vault 1. The contract address matches
  the [RHAS OCV-01 fund information](https://rhasocv01.vercel.app/).
  The listed manager address holds the atomist role.
- [TAU’s announcement](https://x.com/628Labs/status/2132464844926230656) covers
  [Tokenized Stocks Yield](https://tradingstrategy.ai/vaults/tokenized-stocks-yield).
  IPOR describes how the restricted [USDC Lending Optimizer](https://tradingstrategy.ai/vaults/usdc-lending-optimizer)
  lends the USDC borrowed against the shares. Both contracts have the same owner and atomist.
- [Sentinel’s launch announcement](https://x.com/Sentinel_codes/status/2130335267399872745)
  covers the [newer HYPE Basis USDC vault](https://tradingstrategy.ai/vaults/hype-basis-usdc-2).
  The [original role grants](https://etherscan.io/tx/0x646ebc15cf7508d159505d1f3bc49deb18058e15f7fe04583391c06e0da2363b)
  and [grants for the newer vault](https://etherscan.io/tx/0xb72f9c2062cfccb7b7721d6f2b1392c61ef84def592bbafc4b7f0c5983612adb)
  identify the same owner and atomist. The [earlier vault](https://tradingstrategy.ai/vaults/hype-basis-usdc)
  lacks a separate strategy description.
- [Tesseract](https://tesseract.fi/vaults/) operates [dedicated client vaults](https://www.ipor.io/institutional-vaults/).
  Of the 27 TESS deployments in the [curator registry](../../eth_defi/vault/curator.py),
  24 grant the atomist role to one of two Tesseract wallets. For the three unfunded
  deployments, the link to Tesseract rests on the owner role alone. IPOR provides
  no individual strategy descriptions for these 27 contracts.

## Harvest strategies behind two Base wrappers

The verified [moUSD contract](https://base.blockscout.com/address/0x1b75f2074a2c07415e148d26f3618d8f44b3a0e9?tab=contract)
deposits into [Harvest USDC Autopilot](https://harvest.finance/usdc-autopilot-base).
The [moETH contract](https://base.blockscout.com/address/0xcba0fe5a871b197191a0201358d39a2a842ec74e?tab=contract)
deposits into [Harvest WETH Autopilot](https://harvest.finance/weth-autopilot-base).
At Base block 70,397,149, each wrapper’s `PLASMA_VAULT()` returned the address
published by Harvest. The owner can change the wrapper fees. The underlying
vault address is permanent.

IPOR identifies Harvest as the atomist for both underlying vaults. Harvest
uses IPOR’s software to move deposits between lending and yield markets based
on interest rates, gas costs and available liquidity. The curator mapping
identifies who manages the investments. It does not imply that Harvest owns
either wrapper.

## Marco’s Private Vault

[Marco](https://x.com/Marco_112358) [published a wallet address](https://x.com/Marco_112358/status/1869846707963605362)
in December 2024. [Marco’s Private Vault](https://tradingstrategy.ai/vaults/marco-s-private-vault)
later granted that wallet both the [owner](https://basescan.org/tx/0xfe163dad5c0d41643cee0a0aac1e9c841f7060d4ad95b94611c88991ab65797e)
and [atomist](https://basescan.org/tx/0x28049ebe7e20e9741c672775b465c56e319f4501244a98f0d491c97261e26cef)
roles. The attribution rests on the matching wallet and vault name. The post
predates the vault and makes no claim to manage it.

The export assigns Marco only to this Base contract. The mapping requires no
migration. IPOR lists USDC as the deposit asset but gives no investment
strategy, so the strategy tags remain unset.

## Five exported vaults with unresolved managers

The review covered 81,110 records in the post database, including 255 from
IPOR, as well as 63 articles from [IPOR’s website](https://ipor.io/sitemap.xml).
Searches on X included vault names, symbols, contract addresses and the accounts
that received management roles.

- [Leveraged syrupUSDC](https://tradingstrategy.ai/vaults/leveraged-syrupusdc) has a
  [vault owner](https://etherscan.io/tx/0xb9ba71cdf8b21332b3d53680459ad4f62ff8501af870178037cd556923f5f384)
  linked to [MEV Capital](https://forum.morpho.org/t/mev-capital-weth-vault-updates/723).
  That account [manages](https://etherscan.io/tx/0xf54b98fbce765b46bbb6ac2e6dc2e78cc3a629310bbcd00524001b8c00927027)
  [MEV Capital’s Strata-Money vault](https://x.com/ipor_io/status/1966122046091362443).
  For syrupUSDC it [granted the atomist role to a different account](https://etherscan.io/tx/0x87560a3ba8aa335a03a2324fe76e90a2c531673b4fa6f7b9621a1c9752a7f75f).
  [K3 Capital’s announcement](https://x.com/k3_capital/status/2028820599678685544)
  covers the separate syrupUSDT vault.
- [Bellaman USDC Core](https://tradingstrategy.ai/vaults/bellaman-usdc-core),
  [BL USDC WSR Loop](https://tradingstrategy.ai/vaults/bl-usdc-wsr-loop) and
  [Proventus sUSDe USDe Loop Vault](https://tradingstrategy.ai/vaults/proventus-susde-usde-loop-vault)
  share one atomist. The role grants for
  [Bellaman](https://etherscan.io/tx/0xb8a793d63b7539080133ee0724f57d1637450553c90384889924d20d52d31484),
  [BL](https://etherscan.io/tx/0xc98f2e26ade363bd353f921458a1394d1a876489dab781ce22abc0b45b0465f4)
  and [Proventus](https://etherscan.io/tx/0x25fa48c09921e2f1a087912c204dd48b60a9072ff1df043d1d816085ddf1634d)
  identify the same wallet. [Bellaman Labs](https://find-and-update.company-information.service.gov.uk/company/15857273/officers)
  lists Adam Haeems as a director. [IPOR](https://x.com/ipor_io/status/2109906278210236782)
  identifies him as Tesseract’s head of asset management. Neither source
  connects the wallet to either organisation.
- [AlphaPK](https://tradingstrategy.ai/vaults/alphapk) gave the
  [owner](https://etherscan.io/tx/0x1e3a1ee2d6b426f0113a4f5d4d15644d0f8b6ec94567b77a231d0fd6c330349c)
  and [atomist](https://etherscan.io/tx/0xb3000302df7408ba07bf5214469bfed9eac4b6d7d4e17dfd1e2db2e209216cde)
  roles to one wallet. The review found no public attribution for it.

## Other catalogue entries

IPOR’s app hides three Base vaults labelled BNY. Each held zero assets at the
time of the review. The label alone does not establish that BNY Investments
manages them. The review also found no verified manager for AlphaYields KAT
or the second, unfunded contract named Ensuro IPOR Vault.

## Reviewed deployments and price history

The table shows the block at which the scanner first detected each vault and
the block of its first hourly price record in the 14 December snapshots. Chain IDs are 1 for Ethereum,
8453 for Base and 747474 for Katana. A dash indicates missing data. Strategy tags
come from the maintained adapter mappings. Names alone do not establish strategy mechanics.

For a separate [price backfill](../../.claude/docs/migration-scripts.md#historical-price-backfills),
prioritise Ensuro, Tokenized Stocks Yield and the two TESS vaults with the longest
Ethereum gaps, USDC SyrupUSDT USDT Loop and USDC Pendle PT. For each, use the
first-seen block up to, but excluding, the first raw price below. Check for early
test deposits and recheck the first stored block before freezing the scope.
For Marco’s Private Vault, check whether deposits during the eight days
between detection and the first price warrant a Base backfill from block
52,685,268 up to, but excluding, block 53,046,865.

The scanner detected four vaults without recording prices. Five more had no detection record.
Migration 134 only updates metadata.

| Curator | Chain | Vault | Address | First block seen | First price block | Strategy tags added |
| --- | ---: | --- | --- | ---: | ---: | --- |
| alphayields | 747474 | AlphaYields avKAT | `0x94ff40197900a6ea5d9d63c691d89e70ac1343d6` | 41793017 | 42150448 | carry_trade, lending, lending_looping |
| btcd-labs | 1 | POL Prime | `0x5f304564bd957a28c4a4472ded30c91ffeb05fb4` | 25640928 | 25665164 | carry_trade |
| ensuro | 1 | Ensuro IPOR Vault | `0xdcd8cb1e2ba62faef6c4c258508d7d959e5f3408` | 25691052 | 25973565 | lending, lending_optimisation |
| harvest | 8453 | moETH | `0xcba0fe5a871b197191a0201358d39a2a842ec74e` | 36198380 | 36199810 | algorithmic_trading, lending, lending_optimisation |
| harvest | 8453 | moUSD | `0x1b75f2074a2c07415e148d26f3618d8f44b3a0e9` | 32673102 | 32673610 | algorithmic_trading, lending, lending_optimisation |
| marco | 8453 | Marco's_Private_Vault | `0x0e0a94f5649340dcfb970c72e0eb11d029903242` | 52685268 | 53046865 | — |
| rhas | 8453 | RWA hub Vault 1 | `0x50ccb7301c14e484019a0f2de0732ed5c9557cbf` | 51789824 | 51790408 | discretionary_trading, lending, multistrategy, rwa |
| sentinel | 1 | HYPE Basis USDC | `0xb7e559c5215cd093e284e6788bd7d145e11264ff` | 26261332 | 26276625 | — |
| tau | 8453 | Tokenized Stocks Yield | `0xb05aab0b437a2776f84fae6ead990420be6fe98d` | 63418627 | 68138192 | algorithmic_trading, carry_trade, delta_neutral, lending, perpetual_futures, rwa |
| tau | 8453 | USDC Lending Optimizer | `0x45a21fe911b2aea2696c74fdb437205dfa7c0dcb` | 63656080 | 64651570 | algorithmic_trading, discretionary_trading, lending, lending_optimisation |
| tesseract | 1 | TESS PYUSD PRIME Loop Vault | `0x77f9ac74112d44ba69b20e3bb9dfd1a4972df8e1` | — | — | — |
| tesseract | 1 | TESS USDC Ethena Loop Vault | `0x888e1d3c509c80e24cab8a4872e164b7e5a6eb10` | 24849149 | 25293001 | — |
| tesseract | 1 | TESS USDC Lending Optimiser | `0x2cd8ddfc61f4e1d97e60e8be55dcb6071913b984` | — | — | — |
| tesseract | 1 | TESS USDC Lending Optimiser | `0xc825779c89120eeef746c51130b362478e181d39` | 24772298 | 24845401 | — |
| tesseract | 1 | TESS USDC NAVI (SUI) Lending Vault | `0xa5a5a6c279cc3206762b016b5515b5b02f3ef9da` | 26348141 | 26384068 | — |
| tesseract | 1 | TESS USDC PRIME Loop Vault | `0x29a897202d8391754821a7f04c480898ccb2df87` | 25580267 | — | — |
| tesseract | 1 | TESS USDC Pendle PT Vault | `0xbbee68d775ba77822f0d7a7e51b0ae829e4266ad` | 25329664 | 26028465 | — |
| tesseract | 1 | TESS USDC SyrupUSDT USDT Loop | `0xeef16982403a89bcbf16dff050a5ba5b86a02c8a` | 24999220 | 26028465 | — |
| tesseract | 1 | TESS USDC wsrUSD Loop | `0x4c5a611694c426cae9335d53e95b885090cf8c31` | 25036436 | 25123801 | — |
| tesseract | 1 | TESS USDT sUSDs Loop Vault | `0x9fec8a63a6c6ef9eadddfbd79daba5918965794e` | 25447342 | 25507361 | — |
| tesseract | 1 | TESS USDe sUSDe Loop Vault | `0xea1776733cc969df4ff004a9e1a2d87f5b60add4` | 25597668 | 25603364 | — |
| tesseract | 1 | TESS WBTC Debt PT Vault | `0x603cce86027aea55e53b3faf1b3efe61a6871d4f` | 26278179 | 26279026 | — |
| tesseract | 1 | TESS WBTC Lending Vault | `0x5c51fa43608a140e4510f676d36188ba1cd1fcae` | 24942018 | 25123801 | — |
| tesseract | 1 | TESS WBTC PRIME Loop | `0x78a8a5bb845f74003ffabbf5c8475d862fc8d925` | — | — | — |
| tesseract | 1 | TESS WBTC WSR LOOP | `0xa9555b1036a090b69bad3006ac44c45147c8ec56` | 25086515 | 25123801 | — |
| tesseract | 1 | TESS WETH Lending Vault | `0xc19892e2f9403c2b89c9084ecba0a63eea1b6771` | 24772249 | — | — |
| tesseract | 1 | TESS sUSDe PYUSD (USDC) Loop Vault | `0x32f07401eb177f2c0fc4f95f3928050d88dae7ed` | 24850288 | 24978901 | — |
| tesseract | 1 | TESS syrupUSDG USDG (USDC) Loop | `0xafb798990ec0137ca4b79c0d1f3c4f7e09658a43` | — | — | — |
| tesseract | 1 | TESS wBTC Debt Vault USDe sUSDe Loop | `0x460efc3b2f08f7aac064a0bd5f59610f4765fcd3` | 25681120 | 25718564 | — |
| tesseract | 1 | TESS wstETH Debt Vault Ethena USDT Loop | `0x7b28187556ca7220345b1b772d9c140239c62f06` | 25372211 | — | — |
| tesseract | 1 | TESS wstETH Debt Vault LO | `0x378d18ecd80430895df2c034327edac16b3f1372` | 25034945 | 25123801 | — |
| tesseract | 1 | Tess USDe USDT Loop Strat | `0x5baae685ce47976005da02caa39b32adaeb415d1` | 25976063 | — | — |
| tesseract | 1 | wBTC Debt Vault AaveEthena USDT Loop | `0xe309690039d139ff75ae1154eaa858537137931d` | 25230319 | 25336801 | — |
| tesseract | 1 | wBTC Debt Vault Loop sUSDe PYUSD | `0x61b1eb620613890daa2763a4f59df38e46832ef4` | 24978050 | 25123801 | — |
| tesseract | 8453 | TESS cbBTC Debt Vault cbETH Loop | `0xe3432699550f08aef04beab363b740e6f8d946b2` | 48751060 | 48882611 | — |
| tesseract | 8453 | TESS cbETH (Base) Loop Vault | `0x3e212f136244465d8e524fb658e6daa1fb0593bf` | 47755541 | 47970010 | — |
| tesseract | 8453 | TESS cbETH (Base) Loop Vault | `0x459f4a28852c63e521ec7b911f1917e0b62a414c` | — | — | — |
