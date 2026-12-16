# Excluded vaults, 2026-12-16

Vaults the investability check left out of *The best-performing stablecoin vaults, December 2026*, with data dated 2026-12-16. Written 2026-12-16 10:06 UTC by `eth_defi.vault_report.vault_checks`, see `eth_defi/vault_report/README-vault-report.md`.

The review checks collateral valuations, deposit eligibility and withdrawal liquidity. The decisions are AI-assisted and should be reviewed before publication.

The December edition uses a trailing 365-day lookback. The preview carries forward 6 exclusions from the [14 December review](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1896#issuecomment-7697771339). The exclusion table includes their earlier findings. Proposed vault flags await review.

The refreshed preview also applies the production withdrawal warning to the rankings and comparison charts. The 16 December export flagged 278 vaults, including 123 that passed the report's initial eligibility checks and seven of the editorial exclusions below. The automatic filter also covers all four 40acres pools, Harvest USDC on Base (via its 40acres allocation), and Clearstar Prime USD₮0. Market TVL includes their balances.

Re7 USD1 and MEV USDT Vault now carry the reviewed `illiquid` flag. The rerun applies both flags to market TVL and eligibility before the production metadata refresh. The editorial decisions below remain part of the review record.

## Excluded vaults

| Vault | Chain | Protocol | Suspicious item | Reason | Confidence | Blacklist status |
|---|---|---|---|---|---|---|
| [K3 Capital Cluster](https://tradingstrategy.ai/vaults/k3-capital-cluster-14) | Avalanche | Euler | No cash or recent withdrawals | The pool held no cash at 16 checks from 12 November to 14 December and recorded no withdrawals over that period, leaving lenders dependent on repayments. | high | no |
| [Steakhouse PaoTech JPYC](https://tradingstrategy.ai/vaults/steakhouse-paotech-jpyc-3) | Polygon | Morpho | JPYC balance treated as US dollars | The report values 1.57 million yen-denominated JPYC at $1.57 million while Morpho values the same balance at about $9,723. | high | no |
| [Solv-Exclusive USD1 Vault](https://tradingstrategy.ai/vaults/solv-exclusive-usd1-vault) | Binance | Euler | Reported assets overstated ninefold | The report shows $174,602 but the contract held only 19,131 USD1 near the report cut-off after a 150,098 USD1 withdrawal on 8 December. | high | no |
| [Lista USDT Vault](https://tradingstrategy.ai/vaults/lista-usdt-vault) | Binance | Euler | New deposits disabled | The vault has an empty supply queue and reports a maximum deposit of zero, preventing new investment. | high | no |
| [Re7 USD1](https://tradingstrategy.ai/vaults/re7-usd1) | Binance | Euler | Depegged USDX collateral | The Lista vault lent over 99.9% of its USD1 against depegged USDX worth less than one cent per token, leaving virtually no cash to withdraw. | high | Flagged `illiquid` |
| [MEV USDT Vault](https://tradingstrategy.ai/vaults/mev-usdt-vault) | Binance | Euler | Fully borrowed against collapsed sUSDX | Almost all 8.19 million USDT is trapped in a fully borrowed Lista market backed by collapsed sUSDX, with only 0.20 USDT idle and no withdrawals in 30 days. | high | Flagged `illiquid` |
| [Pharaoh USDC](https://tradingstrategy.ai/vaults/pharaoh-usdc) | Avalanche | 40acres | Only 0.50 USDC available and concentrated withdrawals | Only 0.50 USDC is available, the 14-day peak was below 0.001% and one account accounted for 88% of the 18,822 USDC withdrawn, so new lenders cannot count on timely repayments. | medium | no |
| [Velodrome USDC](https://tradingstrategy.ai/vaults/velodrome-usdc) | Optimism | 40acres | No free cash and concentrated withdrawals | Available cash stayed at zero at every 14-day observation and two accounts accounted for 99% of the 22,312 USDC withdrawn, leaving new lenders dependent on unpredictable repayments. | medium | no |
| [ALPHA USDC Core](https://tradingstrategy.ai/vaults/alpha-usdc-core) | Ethereum | Morpho | secUSD priced using the savUSD exchange rate | The vault lends almost all its USDC against secUSD, which has no DEX liquidity and is priced using a savUSD exchange rate with no verifiable conversion between the tokens. | high | Proposed `misleading_valuation` |
| [YieldNest Max Vaults](https://tradingstrategy.ai/vaults/yieldnest-max-vaults) | Ethereum | Euler | Fully borrowed with no withdrawals in 30 days | The fully borrowed pool has no cash, served no withdrawals in 30 days and currently accepts no new deposits. | high | no |
| [Blackhole USDC](https://tradingstrategy.ai/vaults/blackhole-usdc) | Avalanche | 40acres | Deposits closed and only 0.21% available | The vault currently accepts no deposits and has only 0.21% free after serving just 4,207 USDC of withdrawals in 30 days against 628,996 USDC of assets. | high | no |
| [InfiniFi 4w USDC](https://tradingstrategy.ai/vaults/infinifi-4w-usdc) | Ethereum | Euler | Fully borrowed with no withdrawals in 30 days | The pool had no cash available throughout the last fortnight and recorded no withdrawals in roughly 30 days, so depositors must wait for new funds or repayments. | high | no |

## Vaults under review

The editorial check left these vaults undecided. Clearstar Prime USD₮0 is excluded by the production withdrawal warning. The other vaults remain eligible for selection. The proposed `review_needed` flags await review.

| Vault | Chain | Protocol | Reason |
|---|---|---|---|
| [Edge UltraYield USDC](https://tradingstrategy.ai/vaults/edge-ultrayield-usdc-3) | Base | Morpho | About 67% is lent against uniBTC with only $25,362 of liquidity on Base, and access to deeper Ethereum markets for a liquidation of this size remains unverified. |
| [Yearn Stonk USDG](https://tradingstrategy.ai/vaults/yearn-stonk-usdg) | Robinhood | Morpho | About 96% is allocated to a USDe market whose oracle inputs could not be verified despite roughly $199,124 of available liquidity. |
| [Saturn USDT](https://tradingstrategy.ai/vaults/saturn-usdt) | Binance | Euler | The Euler listing conflicts with the Lista Moolah contract, whose PT-USDat market offers about 332,708 USDT against 1.24 million supplied. |
| [Clearstar Prime](https://tradingstrategy.ai/vaults/clearstar-prime-3) | Hyperliquid | Euler | Only 0.054 USD₮0 was available out of 44,162 and the pool paid just one withdrawal of 553 USD₮0 in the past fortnight, leaving the likely wait for another exit unclear. |
| [Alpha USDC Forex V2](https://tradingstrategy.ai/vaults/alpha-usdc-forex-v2) | Ethereum | Morpho | Recent withdrawals succeeded, but about 93% of assets were lent against Morini’s leveraged carry token and secUSD, with no exchange pairs found to verify their resale values. |

## Check run

Entries carried forward from 14 December include K3 Capital Cluster, Steakhouse PaoTech JPYC, Solv-Exclusive USD1 Vault, Lista USDT Vault, Pharaoh USDC, Velodrome USDC.

- Rounds: 4; decisions: 12 exclude, 36 keep, 115 not_in_scope, 5 uncertain
- Decision files: `vault-check-decisions-1.json`, `vault-check-decisions-2.json`, `vault-check-decisions-3.json`, `vault-check-decisions-4.json`
