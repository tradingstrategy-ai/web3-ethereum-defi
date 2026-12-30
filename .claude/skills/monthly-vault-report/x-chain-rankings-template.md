# Annual chain rankings on X

Use the format below for annual chain rankings. Attach the chain's performance chart, with cumulative returns on the axis and annualised returns in the legend. Keep the snapshot date, canonical vault URLs and evidence for the ranking in the PR and CSV.

For HyperEVM, Base, Morpho and IPOR 2026, use the X draft generated alongside the chart and CSV by [the chain renderer](../../../scripts/erc-4626/plot-chain-vault-returns-2026.py). Set `EDITION` to `hyperevm`, `base`, `morpho` or `ipor`. For other editions, fill in the chain, year and ranked vaults below.

Use up to eight eligible vaults in CSV order, even when rounded returns tie. Display signed annualised percentages to one decimal place. Verify each X handle, use the same handle once per row when curator and protocol are the same, and use the organisation name if the handle cannot be verified. For duplicate vault names, add a short contract identifier as shown in the chart.

Vaults with closed deposit or redemption windows remain eligible when they meet the TVL, freshness, price history and other ranking criteria. Record the snapshot's closure reasons in the CSV where available.

Count listings of the same portfolio once, for example a wrapper and the vault it holds. Record the omitted listing and the reason in the renderer.

For a protocol ranking such as Morpho, rank the protocol's vaults across all chains and write `on {chain}` instead of `on @{protocol}`. Check candidates with [check-top-list-vaults](../check-top-list-vaults/SKILL.md) and record each vault left out, with the reason, in the renderer. The introduction then says the vaults are screened for exit liquidity. The IPOR edition ranks public vaults with at least $50k and sets `screen_exit_liquidity=False`, which also removes that wording.

Check the first days of each vault's price history. If share prices swing while the vault holds little money, set `min_opening_tvl` for the edition so returns count from the first observation at that TVL.

Put each vault's short description on the line below its ranked entry. Use a concise, source-backed description if the snapshot has no short description.

Keep the introduction to the TVL and price history minimums. Explain the rules on closed windows and repeated portfolios in the PR, not in the post. The closing line refers to a thread, so post the other charts as replies.

```text
BEST VAULTS ON {CHAIN IN UPPERCASE} {YEAR}

Stablecoin vaults ranked by annualised return, with at least $100k TVL and 180 days of observed price history.

🥇 {Vault name} by @{curator} on @{protocol} {signed annualised return}
{Vault short description}

🥈 {Vault name} by @{curator} on @{protocol} {signed annualised return}
{Vault short description}

🥉 {Vault name} by @{curator} on @{protocol} {signed annualised return}
{Vault short description}

4️⃣ {Vault name} by @{curator} on @{protocol} {signed annualised return}
{Vault short description}

{Continue with 5️⃣ to 8️⃣ if eligible vaults remain, with one blank line between ranks.}

👇 More {YEAR} top vaults in the thread below.
```
