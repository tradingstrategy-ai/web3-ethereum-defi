# Restore Monad vault pricing for native MON denominations

The affected vaults, incident TVLs and repair acceptance criteria are tracked in
[issue #1915](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1915).

## Production evidence

The running scanner at `3cf0e2af1` aborted four Monad price phases after
[PR #1913](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1913)
was deployed. At 07:47 UTC on 24 December the scanner loaded 1,440 saved
states for 1,498 selected readers. Reader preparation failed on
[aPriori's aprMON vault](https://monadscan.com/address/0x0c65a0bc65a5d819235b71f554d210d3f80e0852)
(`0x0c65a0bc65a5d819235b71f554d210d3f80e0852`), whose saved denomination
address is the [ERC-7528 native-asset marker](https://eips.ethereum.org/EIPS/eip-7528).
The scanner resumed from block 133,079,209, then failed before sampling.
The dashboard still showed 22 December 17:55 UTC as the last Monad price.
The preceding build failed first on the same address during a symbol read.

Read-only ABI checks at block 133,540,280 confirmed that the aprMON vault's
`asset()` returns the marker, the marker has no code, and the share token
is the vault with 18 decimals. `convertToAssets(10**18)` returned
1,111,516,736,946,096,892 base units, or 1.111516736946096892 MON per share.
Its independently reported `totalAssets()` was about 10.51 million MON.
Use `convertToAssets` for share price and `totalAssets` for NAV. The two
endpoints are distinct economic inputs.

[Historical reader preparation](../../eth_defi/vault/historical.py) skips
Multicall metadata for the marker only on HyperEVM. On Monad it warms and
then validates the marker as an ERC-20. The decimals call has no usable
response and Monad's fail-closed policy aborts the chain. The permissive
[direct metadata path](../../eth_defi/token.py) also previously mistook
the marker for a contract and could cache zero decimals. This produced
raw Parquet prices and NAV values expressed in base units under fields
that expect human-readable MON. Fixing reader preparation alone would
leave stale metadata and historical values.

Read-only snapshots identified these Monad catalogue entries and saved
reader states with that marker. Latest figures below are pre-fix raw
observations. The second and third addresses share a catalogue label.

| Vault | Address | Existing raw rows | Latest stored share price | Recent read evidence |
| --- | --- | ---: | ---: | --- |
| aPriori Monad LST | `0x0c65a0bc65a5d819235b71f554d210d3f80e0852` | 4,057 | 1.1111e18 | Native MON asset and 18-decimal shares |
| [Official shMON](https://docs.shmonad.xyz/addresses/) | `0x1b68626dca36c7fe922fd2d55e4f631d962de19c` | 1,644 | 1.6693e18 | Native MON asset and 18-decimal shares |
| ShMonad-labelled catalogue entry | `0x1ce060d47a0fd08b0869748fd7eccf151f4ec5d1` | 281 | 1.7102e36 | Zero supply with an implausible conversion even after correcting decimals |

At block 133,540,473, official shMON returned 1.669998552305250595 MON per
share, about 378.56 million MON in `totalAssets()` and 226.67 million
shares in `totalSupply()`. aprMON reported about 11.89 million shares at
the aprMON sample above. Do not recalculate reported share price from
NAV divided by supply. Verify protocol accounting if those endpoint
values differ materially. The two ShMonad-labelled proxies returned
different ERC-1967 implementation addresses at block 133,540,779.
The unverified address remains excluded until there is positive
deployment evidence and coherent source valuations.

## Restore live coverage first

1. Replay preparation on isolated copies of the live catalogue, token cache
   and reader state. Account for all 1,498 selected readers in the incident
   snapshot. A diagnostic mode or test harness may collect per-reader
   failures after the first one, without changing production fail-closed
   behaviour. Report every deterministic failure or transport problem that
   would block the eligible batch before release.
2. Deploy the runtime fix and initially withhold the three exact
   `(chain_id, vault_address)` specs above from historical sampling and
   price exports. Reuse the scanner's address-scoped selection and
   publication rules. Ensure price replacement receives only eligible
   addresses, preserved reader states are merged back and suppression
   invalidates the affected published price and metrics caches. Retain
   the raw rows for audit. Verify that other Monad readers advance and
   that excluding specs does not move the chain cursor backwards.
3. Re-enable only aprMON and official shMON after the reviewed repair and
   bounded backfill below are verified. Advance the other readers while
   this repair is prepared. Keep the third address excluded by default.
   Capture any other deterministic scale failures as evidence for a
   separate review of Monad's existing fail-closed policy.

## Reader and metadata fix

1. Reuse the valuation-only native token contract established for HYPE.
   Centralise the predicate and descriptor so the exact marker on Monad
   mainnet resolves to MON and 18 decimals, while the existing HyperEVM
   marker resolves to HYPE and 18 decimals. Require explicit denomination
   context. Keep share tokens, wrapped assets, unsupported chains and the
   zero address on their existing paths. A descriptor supplies identity
   and units and must never be treated as an ERC-20 for balances, approvals
   or transfers. Verify all scanner call sites that use its contract
   property or feed the denomination address into an ERC-20 batch.
2. Use that predicate in [metadata batch warmup](../../eth_defi/vault/rpc_batch.py)
   for the asset field only and in historical warmup and hydration.
   Resolve the descriptor before consulting legacy ERC-20 token cache
   entries. The direct ERC-4626 denomination accessor, low-activity
   admission, stateless repair and restored state should see the same
   denomination. Do not fetch `symbol()`, `name()`, `decimals()` or
   `totalSupply()` against the marker. Keep normal share warmup, legacy
   true-zero ERC-20 scales, strict token validation, the HyperEVM live
   path and the Monad fail-closed policy for genuinely unavailable units.
3. Preserve the unknown USD result for MON and use the hourly
   `unverified_tvl` cadence while no supported USD rate is available.
   Scope the change to native MON. The current general unknown-rate
   sentinel is a heuristic used by `on_called()`. For MON, record a
   genuine price and source progress without applying its raw native
   NAV to USD TVL thresholds, peaked/faded logic or freshness
   qualification. Other denominations keep their current behaviour.

## Repair existing data

- Add a numbered migration under the [migration runbook](../../.claude/docs/migration-scripts.md)
  for aprMON and official shMON. Leave the third address's raw files and
  saved state intact. Use the fixed vault inventory and block intervals
  supported by source and legacy decoding evidence. Establish provenance
  per row from the old denomination scale and a reviewed, asset-specific
  price band, with bounded comparisons to raw endpoint values where the
  provider can still serve them. NAV divided by supply cannot distinguish
  scales because both NAV and stored price may be off by the same factor.
- Freeze a manifest of exact keys and old and expected values on the
  locked production snapshot. Canonicalise case for address matching
  without changing stored case. Convert rows matching original values,
  skip rows equal to expected values and abort on anything ambiguous.
  Correct the confirmed base-unit fields `share_price`, `total_assets`
  and `max_deposit` where present. Correct `available_liquidity` only if
  the original adapter stored it in base units. Preserve `total_supply`
  and `max_redeem` in share units, fees, ratios and source timestamps.
  Preserve zero and null semantics. Map any proven unlimited
  `uint256` cap using the same interpretation as the new live writer.
- Correct persisted metadata through the migration. Refresh the
  denomination identity and confirmed derived amounts through the new
  resolver. Preserve share metadata and the vault-to-denomination
  relationship keys. The new native denomination paths resolve MON before
  consulting the ERC-20 cache. The legacy marker entry stays in place
  alongside the rest of the cache.
- Preserve all three readers' historical cursors and identity. For the two
  repaired specs, carry forward `last_block`, `last_call_at`,
  `first_block`, `first_seen_at_block`, `first_read_at`, token
  addresses, diagnostics and valid share-scale and call status fields.
  Convert `last_share_price` only with confirmed old unit provenance
  and preserve failure sentinels. Otherwise initialise it from a proven
  corrected observation or clear the stale comparison to its initial
  value. With no verified USD price, initialise `last_tvl` to `None`
  and `max_tvl` to `Decimal(0)`. Clear `peaked_at`, `peaked_tvl`
  and `faded_at` to `None`. Reset the derived frequency to
  `unverified_tvl`, set the denomination symbol to `MON` and mark
  USD conversion unsupported. Verify the next scheduled read after load.
- Preview on production-sized copies and validate all prior rows outside
  the declared scope, the Parquet schema and valuation seam. Stage and
  verify the affected price, metadata and reader-state files. Use atomic
  replacement for each and a durable manifest/journal tracking original
  and expected versions so a crash between replacements is recoverable.
  Confirm the new migration appears in the packaged runner inventory.
  Keep backups as one set. Once live scanning resumes, recover through
  a forward repair to preserve any newly published rows and progress.

## Rollout and retained state

- Use the existing [Monad historical state probe](https://docs.monad.xyz/developer-essentials/historical-data).
  At each stage remeasure the live provider's readable boundary and start
  at the later of the saved cursor plus one and the verified boundary with
  operational headroom. Sample oldest readable gaps first in bounded
  windows. On a state-not-available response remeasure the boundary before
  retrying. Record any evicted interval and preserve rows before it.
- Validate the stage A scanner independently of the data repair. At stage
  B, take the lifetime guard and then the writer lock under the Compose
  runbook. Freeze and verify the scoped manifest before the numbered
  migration preview and apply. Add the production run reminder to the
  implementation PR.
- Before enabling the two repaired addresses, backfill the fixed range
  between their verified last processed block and the first resumed live
  range, clipped to confirmed readable state. The backfill should be
  address scoped and stateless so it cannot change the bulk cursor or
  other vaults' rows. Verify that sparse historical samples outside the
  requested gaps stay intact. Include equivalent bounded coverage for
  any newly repaired gap. Never issue state calls below the proven
  readable window or fabricate missing observations.
- Verify and regenerate cleaned prices and exports with current source
  data after the migration and backfill. Release the two validated
  vaults for normal scanning and publication only after their corrected
  series and metadata agree.

## Acceptance checks

- Use recorded RPC words and a temp cache. Test the direct accessor, metadata
  batch and actual historical export using a poisoned zero-decimal marker,
  including cold and saved reader state and native HYPE parity. Assert
  exact MON scale, independent share scaling, hourly cadence after a
  false peak, unverified USD behaviour and zero physical marker calls,
  including Multicall payload targets. Cover both address casings,
  unsupported chains and a mixed batch where the excluded reader's raw
  rows and state survive. Keep the Monad fail-closed test for a genuinely
  unknown scale.
- Verify the fixed-scope migration's preview, idempotency, interruption
  recovery across each file replacement, metadata and prices. Use a
  small Parquet file in CI and a production-sized copy for rehearsal.
  Test mixed units, zero and null values, unchanged share columns and
  rows outside the scope, safe cursor clipping and unchanged resume
  cursors. Re-enable the two repaired readers with saved cursors behind
  the bulk cursor. Verify their merge cannot rewind the chain or delete
  the rows written by the stateless backfill.
- In the first live cycle confirm no marker token calls, actual positive
  aprMON and validated ShMonad price rows, unchanged history outside the
  repair scope, advanced Monad reader progress and no false USD qualification.
  Compare physical RPC attempts with a similarly sized successful phase
  after catch-up. Aborted attempts are a recovery baseline only.

## Plan review

Claude CLI completed a full text review with `claude-opus-5-6` on
24 December 2026. Its verdict was approval with required changes. The
revised plan separates immediate scanner recovery from data repair,
requires a full reader preparation replay, defaults the unverified
vault to exclusion, makes migration provenance and restart behaviour
explicit, and records the intended state and cadence for native MON.

A second blocking-only review of the revised plan used the same model
and reported no blocking findings. Its re-enablement check is included
in the acceptance checks above.

## Implementation and rollout

1. Deploy the stamped scanner image and allow the ordinary Monad price
   phase to advance beyond the incident resume block, 133,079,209.
   The price phase reports the three held addresses in
   `native_price_holds`. Confirm that other readers write fresh prices
   before starting maintenance. The preparation replay on a production
   snapshot prepared all 1,495 eligible readers, building 6,501 encoded
   historical calls with nine physical preparation RPC requests.
2. Follow the [production migration runbook](../../.claude/docs/migration-scripts.md#production-runbook).
   Stop the looped scanner, post-scanner and other writers. Check that the
   production dense Monad timestamp cache is mounted, then use the stamped
   image's `vault-migrate list` and preview the pending migrations.
   [Migration 145](../../migration/scripts/145-monad-native-price-units.py)
   should report 4,057 aprMON rows and 1,644 official shMON rows rescaled
   across the reviewed half-open intervals `[36,466,519, 132,791,209)`
   and `[37,114,519, 133,025,209)`, respectively, in the incident
   snapshot. A release-image metadata refresh may already have set MON
   in the catalogue. The migration keeps the reader block and time
   cursors and records backups and a per-row manifest. If the preview
   reports pending committed reader progress, let the live scanner recover
   it before retrying maintenance.
   If migration 145 is interrupted during apply, keep writers stopped
   and retry with the same files. Recovery verifies the original and staged
   file digests. A scanner restart can replace those files and block the retry.
3. Apply the pending migrations while writers are still stopped.
   [Migration 146](../../migration/scripts/146-monad-native-price-backfill.py)
   backfills from 133,070,209 through the last committed healthy Monad
   sample. Review each reported start block, written price count and
   evicted interval. The backfill clips to readable state and requires
   priced observations for both vaults before recording
   `monad-native-price-release.json`. A failed endpoint probe leaves the
   hold in place. Retry through the numbered runner with writers stopped.
   If the endpoint is stale across retries, resume healthy pricing
   to advance the committed cursor, then stop writers and preview again.
   A retry can extend the end to that later cursor while keeping the
   original gap start. The runner refuses a cursor earlier than the
   previous attempt's end block.
4. Restart the production services with the same image. Confirm new
   positive MON price observations for aprMON and official shMON and the
   continued exclusion of the unverified address. Compare physical RPC
   attempts with a similarly sized successful phase after catch-up.
