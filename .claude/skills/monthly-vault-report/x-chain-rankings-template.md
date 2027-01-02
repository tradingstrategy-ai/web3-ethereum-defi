# Annual chain rankings on X

Use the format below for annual chain rankings. Attach the chain's performance chart, with cumulative returns on the axis and annualised returns in the legend. Keep the snapshot date, canonical vault URLs and evidence for the ranking in the PR and CSV.

For HyperEVM, Base, BNB Chain, Morpho, IPOR, Euler, Lagoon and Lighter 2026, use the X draft generated alongside the chart and CSV by [the chain renderer](../../../scripts/erc-4626/plot-chain-vault-returns-2026.py). Set `EDITION` to `hyperevm`, `base`, `bnb`, `morpho`, `ipor`, `euler`, `lagoon` or `lighter`. For other editions, fill in the chain, year and ranked vaults below.

Use up to eight eligible vaults in CSV order, even when rounded returns tie. Display signed annualised percentages to one decimal place. Verify each X handle, use the same handle once per row when curator and protocol are the same, and use the organisation name if the handle cannot be verified. For duplicate vault names, add the deposit token in brackets, or a short contract identifier if the token is also the same, as shown in the chart.

Vaults with closed deposit or redemption windows remain eligible when they meet the TVL, freshness, price history and other ranking criteria. Record the snapshot's closure reasons in the CSV where available.

Count listings of the same portfolio once, for example a wrapper and the vault it holds. Record the omitted listing and the reason in the renderer.

For a protocol ranking such as Morpho, rank the protocol's vaults across all chains and write `on {chain}` instead of `on @{protocol}`. Check candidates with [check-top-list-vaults](../check-top-list-vaults/SKILL.md) and record each vault left out, with the reason, in the renderer. The chart heading shows the protocol logo, or the chain logo for a chain ranking. If the snapshot lists a vault under the wrong protocol, set `protocol_corrections` for the edition. If its name differs from the protocol's own listing, set `name_corrections`.

New editions rank public vaults with at least $50k, count returns from the point a vault first holds $50k, and do not screen for exit liquidity. Lighter ranks pools with at least $10k and counts returns from $5k, because few of its pools are large. Set `screen_exit_liquidity=True` to drop vaults with a withdrawal warning and say so in the post. The review below can keep a warned vault. Editions published before these defaults keep their own rules.

## Collateral and exit review

Accept a lending vault whose collateral is little known, has no DEX market or was issued by the vault's own curator, if the evidence shows that the collateral is good. Do not leave a vault out for those reasons alone. Read the collateral that current borrowers posted, because Euler pools list every asset they accept. A vault passes when all four checks pass:

1. **Value:** the price the pool uses matches a market price or what redemptions actually paid.
2. **Conversion:** the collateral can be turned into cash. Either it has enough DEX liquidity on some chain, or completed redemptions are visible onchain and none are stuck. Read the transactions, not only the issuer's documentation.
3. **Margin:** no significant loan is open to liquidation. If the collateral has no DEX market on the pool's chain, loans must also average at most 75% of its value, weighted by debt, because selling it takes days or weeks.
4. **Exit:** at least 10% of the vault can be withdrawn at once, or at least 25% of it was withdrawn in the past 30 days.

A withdrawal warning means that less than 15% of the vault was withdrawable at once. It does not mean that the vault is illiquid. If a warned vault passes the review, add it to `accepted_warnings` with the evidence. If a vault fails, add it to `excluded_vaults` with the check it failed. A `review_needed` entry in `flag.py` is a question to answer with these checks, not a reason to exclude.

Vaults with queued redemptions, such as Lagoon, have no instant capacity to measure. Check onchain that the manager settles redemption requests, how long they wait, and whether ranked vaults share one portfolio.

Leave out a vault with no loans outstanding, because it has stopped earning. Say in the short description when the collateral comes from the vault's own curator. Record borrower concentration and unverified backing in the PR.

## Fees and losses

Rank by what depositors keep. Most protocols take fees out before they reach the share price. Where the operator charges on withdrawal instead, as on Lighter, set `deduct_performance_fee=True`. The post then says that returns are after operator fees.

Leave out vaults that lost money or stopped trading, even if fewer than eight remain. For leveraged trading vaults, give the largest fall in share price during the year in the short description.

## Price history and copy

Check the first days of each vault's price history. If share prices still swing after a vault holds $50k, raise `min_opening_tvl` for the edition.

Put each vault's short description on the line below its ranked entry. Use a concise, source-backed description if the snapshot has no short description.

Keep the introduction to the TVL and price history minimums. Explain the rules on closed windows and repeated portfolios in the PR, not in the post. The closing line refers to a thread, so post the other charts as replies.

```text
BEST VAULTS ON {CHAIN IN UPPERCASE} {YEAR}

Stablecoin vaults ranked by annualised return, with at least $50k TVL and 180 days of observed price history.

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
