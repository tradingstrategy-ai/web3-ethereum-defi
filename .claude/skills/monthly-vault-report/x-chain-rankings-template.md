# Annual chain rankings on X

Use the format below for annual chain rankings. Attach the chain's performance chart, with cumulative returns on the axis and annualised returns in the legend. Keep the snapshot date, canonical vault URLs and evidence for the ranking in the PR and CSV.

For HyperEVM 2026, use the X draft generated alongside the chart and CSV by [the HyperEVM renderer](../../../scripts/erc-4626/plot-hyperevm-vault-returns-2026.py). For other editions, fill in the chain, year, ranked vaults and annual statistics thread below.

Use up to eight eligible vaults in CSV order, even when rounded returns tie. Display signed annualised percentages to one decimal place. Verify each X handle, use the same handle once per row when curator and protocol are the same, and use the organisation name if the handle cannot be verified. For duplicate vault names, add a short contract identifier as shown in the chart.

Vaults with closed deposit or redemption windows remain eligible when they meet the TVL, freshness, price history and other ranking criteria. Record the snapshot's closure reasons in the CSV where available.

Put each vault's short description on the line below its ranked entry. Use a concise, source-backed description if the snapshot has no short description.

```text
BEST VAULTS ON {CHAIN IN UPPERCASE} {YEAR}

Stablecoin vaults ranked by annualised return, with at least $100k TVL and 180 days of observed price history. Vaults with closed deposit or redemption windows were eligible.

🥇 {Vault name} by @{curator} on @{protocol} {signed annualised return}
{Vault short description}

🥈 {Vault name} by @{curator} on @{protocol} {signed annualised return}
{Vault short description}

🥉 {Vault name} by @{curator} on @{protocol} {signed annualised return}
{Vault short description}

4. {Vault name} by @{curator} on @{protocol} {signed annualised return}
{Vault short description}

{Continue through rank 8 if eligible vaults remain, with one blank line between ranks.}

More {YEAR} vault statistics here: {annual statistics thread URL}
```
