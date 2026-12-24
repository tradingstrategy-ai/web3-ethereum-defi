# Reconcile overdue vault prices

[Issue #1920](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1920) covers 77 addresses from production price cycles 1807, 1808 and 1810 on 24 December UTC.

## Evidence and scope

The historical writer initialises retained source times from vaults selected for reading, then audits the larger expected set. A vault whose adapter could not be instantiated can therefore appear overdue even with a retained finite observation. Check the actual writer replacement mask before changing the audit. The existing reader baseline can use a prior row with a finite price and missing assets. The audit for absent readers requires both values to be finite. Source freshness uses the earlier of the sample and underlying NAV times.

## Implementation

- Reconcile each recorded address on a read-only snapshot of raw prices against the scan horizon and the 14-day rule. Group by chain and audit reason. Record the dispositions, dates and remaining investigations here. Cover 45 GMX event readers, two Antarctic pools, Infinit, ten wrappers with missing share prices, two Shift NAVs and 17 absent readers. Use the existing source collection evidence and distinguish upstream inactivity from a proven gap.
- In the historical writer, include retained observations for expected but absent readers. Limit prior rows to those surviving the rewrite, by chain and normalised address. Require finite assets and prices and use the original effective time. Keep availability warnings separate from the overdue decision. Preserve contextual, latest and protected history paths, reader state and sampling.
- Trace the wrappers at their recorded blocks and the missing reader paths. Fix proven defects within this scope. Do not synthesise prices, assume fresh upstream data, remove overdue alerts for inactive products or advance missing readers. A numbered backfill requires a verified source and bounded missing range. A change to audit accounting alone requires no migration.

## Verification

Exercise the public writer twice with recent and stale missing readers, mixed-case addresses, same addresses on other chains, stale NAV times, non-finite rows and replacement-window rows. Verify retained rows and cursors. Compare replay results for the 77 addresses and recheck the next available scheduled outcomes without mutating production. Document any remaining source or rollout checks.

## Fable 5.2 review

The review raised the replacement mask, asset validity, snapshot availability and acceptance. The range mask can select rows for absent expected readers. Protect those rows in routine live scans and test an overlap. Verify actual loss before proposing a numbered recovery. Use the existing rule for ordinary reader history until the effect of tightening it is measured. For new evidence about missing readers require finite price and assets, using the sample timestamp when NAV time is missing.

Reconcile against a current read-only snapshot cut off at each recorded horizon. Original pre-scan checkpoints are unavailable. Expect Ammalgam to clear only with a valid retained row, and keep the remaining absences overdue when their data is old. Keep event gaps, invalid wrappers and stale Shift and Infinit valuations visible. Record follow-up evidence before any adapter-specific price reconstruction.

## Reconciliation on 24 December

Two read-only passes over the raw hourly Parquet gave the same result. Join the three cycles' `overdue_vaults` keys by chain and lower-case address. Exclude samples later than the respective 04:46:35, 05:47:36 and 09:48:37 UTC horizons. Take the maximum of the earlier of sample and NAV time for finite prices and assets. Use sample time when NAV time is missing. Compare against the inclusive 14-day window.

| Group | Addresses | Evidence and disposition |
|---|---:|---|
| GMX on Arbitrum | 45 | The latest cached value and supply event across these products was on 9 December at 04:11:32 UTC. A targeted Hypersync replay of blocks 532006292 through 536247486 inclusive found zero qualifying events for the 45 products. Keep overdue. |
| Antarctic on Arbitrum | 2 | The same Hypersync range yielded zero settlements for either pool. Keep overdue. |
| Infinit on Arbitrum | 1 | The API series ended on 28 October. Replaying the same series retains its source dates. Keep overdue. |
| Shift on Base | 2 | The 23 December samples carried NAV timestamps of 24 June and 9 December. Keep overdue. |
| Wrappers on Ethereum and Arbitrum | 10 | See the verification list below. Keep overdue. |
| Missing readers on Ethereum and Base | 17 | All 17 stored classifications were `broken`, so the adapter factory returns no reader. All 17 had a previous reader state. Twelve Ethereum and four Base vaults lacked a recent finite observation and stay overdue. One Ethereum alert was stale accounting. |

[Ammalgam Deposited ammVWETH](https://etherscan.io/address/0x8c1ba07c9f6278438ecc102dc14104fb16126c00) had a price of 1 and 17.4043 assets on 16 December at 01:03:59 UTC in block 26639471. The saved reader last ran at 08:04:35 UTC that day. Its missing reader still warrants investigation. Its retained observation was within the deadline, so the expected overdue count for this cohort falls from 77 to 76.

The scheduled caller scopes replacement to supplied addresses. Its absent readers already retained their history. The public writer also supports a chain-wide replacement, where overlapping absent-reader rows need explicit protection. These checks identified no historical deletion requiring a migration. Compare the next deployed run with its own horizon and any intervening source observations.

## Wrappers requiring adapter-specific verification

At each block below, direct archive calls using the ERC-4626 interface returned `totalAssets()` and `previewRedeem()` for a whole share. Every `convertToAssets()` call failed. The corresponding raw rows have finite assets and a non-finite share price. Keep the existing price basis. Check each implementation's conversion method, fees and effective block range before any price reconstruction. A redemption quote can include fees.

| Chain | Wrapper | Probe block | Last finite price and assets (UTC) |
|---|---|---:|---|
| Ethereum | `0x03928473f25bb2da6bc880b07ecbadc636822264` | 26697673 | 2023-08-11 |
| Ethereum | `0x098256c06ab24f5655c5506a6488781bd711c14b` | 26697673 | 2023-08-19 |
| Ethereum | `0x57d20c946a7a3812a7225b881cdcd8431d23431c` | 26697673 | 2023-08-19 |
| Ethereum | `0x59463bb67ddd04fe58ed291ba36c26d99a39fbc6` | 26697673 | 2023-08-18 |
| Ethereum | `0xa7e0e66f38b8ad8343cff67118c1f33e827d1455` | 26697673 | 2023-08-17 |
| Arbitrum | `0x18468b6eba332285c6d9bb03fe7fb52e108c4596` | 536243488 | 2023-08-07 |
| Arbitrum | `0x18c100415988bef4354effad1188d1c22041b046` | 536243488 | 2023-08-19 |
| Arbitrum | `0x345a864ac644c82c2d649491c905c71f240700b2` | 536243488 | 2023-08-22 |
| Arbitrum | `0x3c7680dfe7f732ca0279c39ff30fe2eafdae49db` | 536243488 | 2023-08-22 |
| Arbitrum | `0xe719aef17468c7e10c0c205be62c990754dff7e5` | 536243488 | 2023-08-22 |

The live `Vault price freshness` summary reports the audit horizon, `missing_readers`, `fresh_without_reader` and `overdue_without_reader`. A non-zero `fresh_without_reader` confirms the audit used a valid retained source observation for a vault without a reader.
