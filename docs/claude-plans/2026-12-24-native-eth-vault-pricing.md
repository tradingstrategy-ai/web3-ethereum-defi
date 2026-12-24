# Recover native ETH prices for reviewed Mellow vaults

[Issue #1921](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1921) covers 44 Ethereum and 20 Arbitrum readers. An [ERC-7528](https://eips.ethereum.org/EIPS/eip-7528) native marker is an asset identifier with no ERC-20 methods. A zero scale made the scanner store wei as ETH. The newer scale check prevents writes but leaves a gap.

## Scope and evidence

Compare first and last saved blocks and Ethereum 26,700,045 or Arbitrum 536,276,136. For all 29 Mellow vaults assetAt(0) is the marker and the separate ShareManager has 18 decimals. Read supply, report timestamp, suspicion flag and priceD18 at each block. Check asset, decimals, supply, total assets and convertToAssets for each of the other 35. Keep low-value, empty, anomalous and stale deployments deferred pending individual review. List each decision below.

Start with these three funded Mellow deployments on Ethereum only. From block 25,453,361 through 26,639,171 their 1,565 finite observations have price and assets scaled by 10^18. All agree with supply times price to floating-point precision. Another 30 rows have missing valuations. The endpoint reports confirm that ETH per whole share equals 10^18 divided by priceD18.

| Vault | Address | Finite rows |
| --- | --- | ---: |
| Mellow stRATEGY | 0x277c6a642564a91ff78b008022d65683cee5ccc5 | 530 |
| Lido Earn ETH | 0x6a37725ca7f4ce81c004c955f7280d5c704a249e | 618 |
| Theoriq AlphaVault ETH | 0xdbc81b33a23375a90c8ba4039d5738cb6f56fe8d | 417 |

## Changes

1. Scope native ETH metadata to the reviewed chain, deployment and denomination role. Use identical cold Mellow and restored historical token details without ERC-20 probes to the marker. Keep independent share validation, other chains, zero addresses and existing MON/HYPE behaviour. Unreviewed ETH markers stay deferred. Check stateful and cold paths.
2. Numbered migration 151 validates catalogue, share manager, original denomination, NAV, reader state and staged hourly Parquet. Rescale only the two erroneous finite fields for these deployments in the reviewed interval. Preserve missing pairs, supply, fees, unrelated rows, schema and all cursors. Reject unrecognised values and mixed units. Use atomic staged writes with backups and safe retry, including an already corrected file. Leave the observed empty reader price state untouched. Refresh downstream cached histories before publication.
3. Migration 152 uses the ordinary fixed-scope price backfill from 26,639,172 up to the committed Ethereum cursor. Require new valid observations for each vault and validate the staged range before publication. Keep the existing Mellow report checks. Never replace earlier rows. Check the existing ETH conversion independently and keep publication stopped until units and cache refresh are verified.
4. Test cold and restored readers, wrong role, unreviewed deployment, failure and retry, missing values, preservation, runner discovery and combined batch. Preview and rehearse against isolated copies with seeded dense timestamps. Confirm packaged inventory and unchanged reader-state checksum. Measure actual marker calls.

## Rollout

Check counters against the journal and review the scripts. With writers stopped, use the [production runbook](../../.claude/docs/migration-scripts.md#production-runbook) and git-stamped image to preview and apply both scripts in order before starting the new scanner. Keep writers stopped on error. After restart, verify ETH-denominated source values, USD conversion, fresh samples and provider counts. The repair validates historic row counts and the saved target reader states. If those have changed before rollout, audit the new snapshot before proceeding. No live writes as part of this PR.

## Deferred deployments

The operator chose to release only the three funded Mellow vaults with recent reports. The following observations come from the chain-specific December blocks above. The 1 ETH comparison describes the scope of this repair only.

| Chain ID | Address | Assets in ETH | Reason for review |
| --- | --- | ---: | --- |
| 1 | `0x03d0e76fdae41cda3f478b0ee9db64c48c903c2e` | 1e-09 | Mellow report from 2026-03-20 |
| 1 | `0x04d4aaa51cffb03f8bb6ce13b2bf13574f7fe10e` | 0.00057513 | Less than 1 ETH, review deployment |
| 1 | `0x13acf63100dab1935f698b7b08eaa311ce1dcaea` | 0.00089943 | Less than 1 ETH, review deployment |
| 1 | `0x16377f4609c37685518de1edf3cd36d1833a1a89` | 0 | Zero supply |
| 1 | `0x1dda0c028555e846371655cab6adf0e3307c29f6` | 0 | Mellow report from 2025-12-29 |
| 1 | `0x2669a8b27b6f957ddb92dc0ebdec1f112e6079e4` | 0.036179 | Mellow report from 2026-02-27 |
| 1 | `0x2c2f0ffbfa1b8b9c85400f1726e1bc0892e63d9f` | 0.00026914 | Conversion of 3.9269e-05 ETH per share |
| 1 | `0x2ece4e4579f573df571849f033fa856fd0d57acd` | 0 | Zero supply |
| 1 | `0x3a06b0838fbe48ea54fdb94f9d2e5576e67377d1` | 0 | Mellow report from 2025-12-03 |
| 1 | `0x42320b19d8b073c7877aa6deddedde400dcc4b4e` | 0 | Mellow report from 2026-03-11 |
| 1 | `0x46c9690085281a7a0de404e9fcc0f7082aed2336` | 0.006108 | Mellow report from 2026-09-27 |
| 1 | `0x5035ff4b92213316ff0ff553c8a75960f6dda7f8` | 0 | Zero supply |
| 1 | `0x515e3cd72b6dd7c67d3bc624d98ddd3deb71f7e3` | 0.0005 | Mellow report from 2026-01-28 |
| 1 | `0x54b94cfd52f4eed446bfbb2fed1a6cd51ce995f6` | 1e-05 | Mellow report from 2025-09-10 |
| 1 | `0x576cf925b2f58328a4bd5a95a74541a90976e1b4` | 1e-09 | Mellow report from 2025-11-04 |
| 1 | `0x582a83df26d8deddbffa4052a56cfa0335f0682b` | 0 | Mellow report from 2026-01-09 |
| 1 | `0x5e77d4497f34e5cb51150a7cc4abfc84f1f145da` | 0 | Mellow report from 2025-11-24 |
| 1 | `0x6ef41dea92e3be6a5f3d5303f5ea0ef62382d2a6` | 0 | Zero supply |
| 1 | `0x7431a0598caee6e64bc907602d67ba9e0a7f7110` | 0.00068354 | Mellow report from 2026-03-06 |
| 1 | `0x7feee40bf19f82e5af6032f6e152782ed15ea1a0` | 0 | Mellow report from 2026-01-23 |
| 1 | `0x833225309da2267d637cc05788ad5e3b113e698e` | 0.0063463 | Less than 1 ETH, review deployment |
| 1 | `0x84ee2c1f8b714db9bd6891d447f229555b632dc7` | 0 | Zero supply |
| 1 | `0x915f99eaece27fe1e05eaa1bfaa2fc4b62e99071` | 0 | Zero supply |
| 1 | `0x9e065540891bc246f5ea961b6d91b2df661913ba` | 0 | Mellow report from 2026-01-06 |
| 1 | `0xa3a586506006421547b0469a0d48ac026ad112f3` | 0 | Mellow report from 2025-12-15 |
| 1 | `0xbbfff0044990271c2588ee6b9472e547a0111e4e` | 0 | Mellow report from 2025-10-20 |
| 1 | `0xc01da2cb5f6e2b9fb9bc446e2d108dd0896efc32` | 0.0018913 | Less than 1 ETH, review deployment |
| 1 | `0xc07983ad842aad331d49a7fcca837eddd24fd085` | 1e-09 | Mellow report from 2025-12-12 |
| 1 | `0xc0942e9a00927ebdf7daa951ae0d7cd6e05f28f3` | 0 | Mellow report from 2025-12-17 |
| 1 | `0xc7b9af3cdb0cc6e50a298037d2fd6789760eb587` | 0 | Mellow report from 2025-12-17 |
| 1 | `0xc8b7753b1e6307caec24938b319b3b03f2804579` | 0 | Zero supply |
| 1 | `0xc92332fa9350b372ffbfdfd5eedb4e1e2c20bcd3` | 0 | Mellow report from 2025-12-05 |
| 1 | `0xc9bebd41fa68af65b865cc163f3e81ca8314398b` | 1e-09 | Mellow report from 2026-03-06 |
| 1 | `0xd41f177ec448476d287635cd3ae21457f94c2307` | 0 | Mellow report from 2025-12-29 |
| 1 | `0xde062f280a73c2ee35da37200ed9b552ff261abf` | 0.00089943 | Less than 1 ETH, review deployment |
| 1 | `0xdfec1c89ff3b45361d9ffbec4e45f0ebb2098698` | 0.00055 | Mellow report from 2026-01-28 |
| 1 | `0xe2b6c54c251f74459955c50bc1b5fde8b07542ce` | 0.0011963 | Less than 1 ETH, review deployment |
| 1 | `0xe971ffee5db08984e1a2f73223a71392bae769a4` | 0 | Mellow report from 2026-06-11 |
| 1 | `0xf328463fb20d9265c612155f4d023f8cd79916c7` | 0.0011026 | Mellow report from 2025-09-19 |
| 1 | `0xf47b181df1f416f811ad4760fa7b96001154673f` | 0 | Mellow report from 2025-12-05 |
| 1 | `0xf5fc4052f16e9d346b8daf3e8e1b8c1148e2bc0f` | 0.0026836 | Less than 1 ETH, review deployment |
| 42161 | `0x0b1ed8308c9ade48b0bcb0c176b62126ba79886a` | 0.54114 | Less than 1 ETH, review deployment |
| 42161 | `0x0eca3aa20cd8179968ed259d579241aa7d56f153` | 1.0017e-05 | Less than 1 ETH, review deployment |
| 42161 | `0x2989e49999d60c0a3fe8802f7084832fcf664dc7` | 0.035352 | Less than 1 ETH, review deployment |
| 42161 | `0x2ece4e4579f573df571849f033fa856fd0d57acd` | 0.007433 | Less than 1 ETH, review deployment |
| 42161 | `0x3c176fa18700104e01b162b57671807cd25ee4a2` | 0.0004 | Zero supply |
| 42161 | `0x4708a022e484e271684a64ee9e1a1616a6d69e9a` | 0 | Zero supply |
| 42161 | `0x531c86fb8c6685dc3f136f6143f99ae83dc4847f` | 0.0089584 | Less than 1 ETH, review deployment |
| 42161 | `0x645c2712fda24a41ed61064054429e00cb4293bb` | 0.55466 | Less than 1 ETH, review deployment |
| 42161 | `0x6461e1052e5b675cf0ff62313965ca062e0ce87d` | 0.00010057 | Conversion of 10.057 ETH per share |
| 42161 | `0x77755bd5ac1c96ae5e3c705ebbaf63880a16a86f` | 1.0017e-05 | Less than 1 ETH, review deployment |
| 42161 | `0x78b01ff3bc9d2393dbfc880e3e50ec6e39c5fd56` | 0.0001538 | Zero supply |
| 42161 | `0x79817231c0d215ce99a896ce695572bad5c505dd` | 0.0051439 | Less than 1 ETH, review deployment |
| 42161 | `0x9510eb1572f8273a226a368e3af6bbde18090ee1` | 0.00012856 | Conversion of 4.6954e+05 ETH per share |
| 42161 | `0x9af66699bbd0478beb5dd9b3f94f4f0579106973` | 0.0013761 | Conversion of 0.30489 ETH per share |
| 42161 | `0xc508618bdd81b315d15f38c9eba154ccb6f4f779` | 0.0002 | Zero supply |
| 42161 | `0xc8b7753b1e6307caec24938b319b3b03f2804579` | 0.035352 | Less than 1 ETH, review deployment |
| 42161 | `0xd77e220612f92f493172e23654b502d7f1f6b5c6` | 0.0089584 | Less than 1 ETH, review deployment |
| 42161 | `0xe4804cbcda3048c53fc1302018f83e57372c5676` | 0.0004 | Zero supply |
| 42161 | `0xf0b8904b2c1c122e47a5ccd6898fed7301282beb` | 0.0001538 | Zero supply |
| 42161 | `0xfccfce712e1e22b255a0f91a34143c42e0c65ad0` | 0.00087882 | Conversion of 8.7882 ETH per share |

## Fable 5.2 review

Repair the persisted denomination and NAV in 151 before refreshing any derived data. Validate old and already repaired states. Independently compared each first and last saved price and asset amount with the oracle and ShareManager supply at that block. All three cover the same endpoints. Require 531, 620 and 444 rows respectively, with 1, 2 and 27 missing pairs. Fail closed on unexpected ancillary amounts, wrong price bands or partial conversions. Use bounded range replacement for idempotent backfill on retry, including the last committed block. Keep [#1921](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1921) open for the 61 decisions above and include Arbitrum deferral in regression coverage.

## Reader rehearsal

With the three approved vaults and the deferred 0x03d0e7… Mellow vault in one Ethereum batch, fresh token caches and three workers, preparation admitted exactly the three reviewed readers both times. Cold preparation issued 22 eth_call requests and restored preparation issued one. Neither sent a direct token request or Multicall payload to the marker. These counts exclude sampling, and the sample does not estimate full-cycle savings.

Reader qualification uses a fixed estimate of USD 3,000 per ETH. The crypto export converts observed ETH using its own daily rates. The conversion check uses the export’s observed daily rate.

## Migration rehearsal

On a disposable copy of the 24 December production snapshot the runner found only 151 and 152 pending. Preview preserved all four input file digests. Apply repaired three catalogue rows and 1,565 valuation pairs. All 30 incomplete valuations stayed incomplete. The backfill sampled through the committed Ethereum range ending at block 26,697,673 and retained 6, 11 and 2 additional valuations respectively. An immediate second preview found no pending scripts. All 33,107 saved reader states were byte-identical. Counts and two aggregate row hashes agreed for 25,917,501 unrelated observations. On 16 December the export conversion matched the inverse of the 17 December ETH quote, about USD 1,398.65 per ETH.

Check that the three histories have no rows outside the reviewed interval before 151. A mismatch requires a fresh audit. After applying 152, let normal incremental cleaning rebuild the ETH histories. Check the latest report timestamps separately because a scanner sample can repeat an older oracle value.

In the live scanner, `Mellow native denomination ready` identifies each approved Ethereum vault after its denomination and share scales have passed reader preparation. Check the subsequent price publication separately. The migration journal reports `price_rows_changed_by_vault` for 151 and `price_backfill_published` with per-vault outcomes for 152.
