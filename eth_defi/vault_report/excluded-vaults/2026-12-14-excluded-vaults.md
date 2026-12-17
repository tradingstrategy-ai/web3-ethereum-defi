# Excluded vaults, 2026-12-14

Vaults the investability check left out of *The best-performing stablecoin vaults, December 2026*, with data dated 2026-12-14. Written 2026-12-14 11:48 UTC by `eth_defi.vault_report.vault_checks`, see `eth_defi/vault_report/README-vault-report.md`.

They would have ranked or been charted, but are not investable in practice: their collateral cannot be valued or sold, their depositors cannot exit, or they show signs of a scam. The check is AI-assisted and not deterministic; review each decision.

## Excluded vaults

| Vault | Chain | Protocol | Suspicious item | Reason | Confidence | Blacklisted in `flag.py` |
|---|---|---|---|---|---|---|
| [YieldNest Max Vaults](https://tradingstrategy.ai/vaults/yieldnest-max-vaults) | Ethereum | Euler | 100% utilised with no withdrawals in about a month | The pool had no free liquidity for 14 days and served no withdrawals in about a month, while YieldNest reported that claims on ynRWAx remained closed pending loan repayment. | high | no |
| [Lista USDT Vault](https://tradingstrategy.ai/vaults/lista-usdt-vault) | Binance | Euler | New deposits disabled | The vault has an empty supply queue and reports a maximum deposit of zero, preventing new investment. | high | no |
| [Steakhouse PaoTech JPYC](https://tradingstrategy.ai/vaults/steakhouse-paotech-jpyc-3) | Polygon | Morpho | JPYC balance treated as US dollars | The report values 1.57 million yen-denominated JPYC at $1.57 million while Morpho values the same balance at about $9,723. | high | no |
| [Solv-Exclusive USD1 Vault](https://tradingstrategy.ai/vaults/solv-exclusive-usd1-vault) | Binance | Euler | Reported assets overstated ninefold | The report shows $174,602 but the contract held only 19,131 USD1 near the report cut-off after a 150,098 USD1 withdrawal on 8 December. | high | no |
| [K3 Capital Cluster](https://tradingstrategy.ai/vaults/k3-capital-cluster-14) | Avalanche | Euler | No cash or recent withdrawals | The pool held no cash at 16 checks from 12 November to 14 December and recorded no withdrawals over that period, leaving lenders dependent on repayments. | high | no |
| [Velodrome USDC](https://tradingstrategy.ai/vaults/velodrome-usdc) | Optimism | 40acres | No free cash and concentrated withdrawals | Available cash stayed at zero at every 14-day observation and two accounts accounted for 99% of the 22,312 USDC withdrawn, leaving new lenders dependent on unpredictable repayments. | medium | no |
| [Pharaoh USDC](https://tradingstrategy.ai/vaults/pharaoh-usdc) | Avalanche | 40acres | Only 0.50 USDC available and concentrated withdrawals | Only 0.50 USDC is available, the 14-day peak was below 0.001% and one account accounted for 88% of the 18,822 USDC withdrawn, so new lenders cannot count on timely repayments. | medium | no |

## Vaults under review

The check could not decide on these vaults, so they stay in the report. They are recorded in `flag.py` with `VaultFlag.review_needed`.

| Vault | Chain | Protocol | Reason |
|---|---|---|---|
| [AlphaGrowth Base RWA](https://tradingstrategy.ai/vaults/alphagrowth-base-rwa) | Base | Euler | Only 2.1% is withdrawable and the pool accepts reUSD and wrapped shares with little exchange liquidity, but the amounts pledged and proceeds obtainable in liquidation remain unclear. |
| [Morini USDC Emerging Yield](https://tradingstrategy.ai/vaults/morini-usdc-emerging-yield) | Ethereum | Morpho | About 58% is withdrawable, but 83% is lent against Morini’s own leveraged lira strategy with only $2,500 in exchange liquidity and unconfirmed redemption proceeds. |
| [Alpha USDC Forex V2](https://tradingstrategy.ai/vaults/alpha-usdc-forex-v2) | Ethereum | Morpho | Forced withdrawals can access 81% of assets, but Morini’s leveraged lira token and secUSD have little exchange liquidity and their current redemption values remain unverified. |
| [InfiniFi Markets](https://tradingstrategy.ai/vaults/infinifi-markets) | Ethereum | Euler | Although 20.4% of assets were redeemable, 77.5% were in a fully borrowed pool backed by the curator’s liUSD-4w token, which had no detected DEX liquidity and no confirmed recovery at the quoted price after a four-week unwind. |

## Check run

- Rounds: 3; decisions: 7 exclude, 52 keep, 207 not_in_scope, 4 uncertain
- Decision files: `vault-check-decisions-1.json`, `vault-check-decisions-2.json`, `vault-check-decisions-3.json`
