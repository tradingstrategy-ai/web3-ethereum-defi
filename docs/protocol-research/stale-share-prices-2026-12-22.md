# Stale share prices on 22 December 2026

The annual vault chart review identified two deployments with unreliable returns.
The [manual blacklist](../../eth_defi/vault/flag.py) uses `stale_share_price` for both.
[Migration 145](../../migration/scripts/145-stale-share-prices.py) refreshes their stored
flags and notes. All times below are UTC.

## Ember Third Eye

[Ember Third Eye](https://tradingstrategy.ai/vaults/ember-third-eye) is
[Third Eye's eTHIRD vault](https://trade.bluefin.io/ember/eTHIRD) on Ethereum.
A search for `VaultRateUpdated` events from blocks 25,840,000 to 26,684,415
found updates on 28 August, 1 September and
[4 September at 23:58:35](https://etherscan.io/tx/0x10b4d540ae9ccfc482267d2297340255b474d8c7c7230bf941a66ffb9410a96e).
The last event was in block 25,907,393.

At block 26,684,415 on 22 December, the
[vault contract](https://etherscan.io/address/0xf3190a3ecc109f88e7947b849b281918c798a0c4#readProxyContract)
still returned `1788566315000` for `rate().lastUpdatedAt` in milliseconds.
The stored rate of `946543329400000000` translates to about 1.05647567 USDC
per share. Share supply changed during the interval and the scanner continued
to record observations. All three pause indicators were false at the checked block.

Before restoring rankings, check for new rate events, match the stored timestamp
to the event and establish which valuations cover the gap.

## Mantle Index Four

[Mantle Index Four](https://tradingstrategy.ai/vaults/mantle-index-four) is a
[Securitize fund](https://investors.securitize.io/news/news-details/2025/Securitize-and-Mantle-Launch-Institutional-Crypto-Fund-Mantle-Index-Four-MI4-04-24-2025/default.aspx)
managed by [Mantle Guard](https://mantleguard.com/). The
[Blockworks Q3 report](https://blockworks.com/api/investor-report/mantle-token-holder-report-q3-2026/pdf#page=9)
lists BTC, mETH and bbSOL as at 30 September. That report predates the last
price change. The review found no public explanation for the unchanged price
or confirmation of closure, loss or suspended redemptions.

The [MI4 token](https://explorer.mantle.xyz/address/0x671642ac281c760e34251d51bc9eef27026f3b7a)
uses the [RedStone fundamental feed](https://explorer.mantle.xyz/address/0x24c8964338deb5204b096039147b8e8c3aea42cc#readContract)
for share valuations in the scanner. Historical reads of `latestRoundData()`
showed the same answer across successive publications.

| Mantle block | Feed update in 2026 | USD per share |
| ---: | --- | ---: |
| 102,184,499 | 19 October | 128.66449093 |
| 102,227,699 | 20 October | 131.10248201 |
| 103,307,699 | 15 November | 131.10248201 |
| 104,603,699 | 15 December | 131.10248201 |
| 104,896,785 | 21 December, 11:38:40 | 131.10248201 |

All 62 daily scanner observations from 21 October to 21 December repeated
the same price. A recent publication time alone cannot establish a fresh
valuation of the underlying assets. Before restoring rankings, compare new
feed values and the intervening history with dated fund valuations.

## Janus Henderson Anemoy AAA CLO Fund

Two Ethereum USDC vaults issue the same [JAAA share token](https://etherscan.io/address/0x5a0f93d040de44e78f251b03c43be9cf317dcf64).
[Centrifuge's vault documentation](https://docs.centrifuge.io/user/concepts/vaults/)
describes how multiple vault contracts can issue the same shares from one
balance sheet.

The 17 December 2026 report snapshot records 249 distinct share prices for
[0x4880…780b](https://etherscan.io/address/0x4880799ee5200fc58da299e965df644fbf46780b)
and a constant 1.00306 USDC for
[0xe9d1…1d01](https://etherscan.io/address/0xe9d1f733f406d4bbbdfac6d4cfcd2e13a6ee1d01)
from 15 December 2025 to 16 December 2026. Dividing each route's TVL by
its recorded share price gives implied supplies that agree within 0.74 parts
per million across 883 shared blocks. The differing valuations produced
separate TVL declines of $437.0M and $444.2M for the same fund.

Flag the constant-price route with `stale_share_price`. Verify renewed prices
against the fund's NAV before reinstatement. Count each Centrifuge share token
once per chain in the report's TVL and rankings. Migration 147 refreshes the
stored flag and note for the affected Ethereum vault.
