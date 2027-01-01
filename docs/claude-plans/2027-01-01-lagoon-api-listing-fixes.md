# Lagoon listing, status and description fixes

Status: PR 1 is implemented on `fix/lagoon-listing-status`, and PR 2 on `feat/lagoon-curators-descriptions`, stacked on it. Neither has reached production. Reviewed with Codex CLI (`gpt-6.3-astra`) in four rounds on 1 January 2027. The last verdict was "ready with changes", and those changes are included but were not reviewed again.

The early-history check in PR 1 found 39 newly visible vaults with a gap, so [migration 161](../../migration/scripts/161-lagoon-early-price-history.py) backfills them. PR 2 therefore uses [migration 162](../../migration/scripts/162-lagoon-reviewed-metadata.py).

PR 2 recorded its findings in three documents: [reviewed vaults and manual flags](../protocol-research/lagoon-reviewed-vaults-2027-01-01.md), [curator coverage](../protocol-research/lagoon-curator-coverage-2027-01-01.md) and [descriptions](../protocol-research/lagoon-descriptions-2027-01-01.md). Stored curator names needed no repair: one of them differed from Lagoon, and the next scan refreshes it.

[Lagoon](https://app.lagoon.finance/) lets a curator hide a vault from its public app. We treat a hidden vault as `unofficial`, which blacklists it. This plan stops that, reports closed and paused vaults correctly, keeps the blacklist for manual decisions, and refreshes the hand-reviewed list, descriptions and curators.

## Goals

1. A hidden Lagoon vault is not blacklisted. It carries a visible warning.
2. Closed and paused are reported as what they are, with the right note.
3. Only a manual entry blacklists a Lagoon vault. Listing, status and data-quality checks warn.
4. The hand-reviewed list, short and long descriptions, and curator attribution are current and follow the [description writing style guide](../../.claude/docs/description-writing-style.md).
5. An operator can rescan the Lagoon vaults by hand and see each one's descriptions and status before and after.

## Owner decisions, 1 January 2027

- Hidden vaults we have not reviewed are ranked like any other vault.
- Data-quality checks do not blacklist Lagoon vaults automatically.
- Pauses keep blacklisting on every other protocol. Only Lagoon changes.

## Findings

Measured on 1 January 2027: live Lagoon API responses for the 179 Lagoon vaults in the 24 December 2026 export, which hold $102.9M.

### The API works; our reading of it does not

- All 179 detail requests resolved: 176 found, 3 not found. The catalogue returned the same 59 vaults on every chain and page size. It ignores `chainId`, and our code already filters by chain.
- `isVisible` and `state.state` are in the detail response. `_parse_vault_detail()` in [offchain_metadata.py](../../eth_defi/erc_4626/vault_protocol/lagoon/offchain_metadata.py) discards both.
- `state.state` matched the contract's stored state on all 176 vaults. The stored `paused` flag matched `paused()` on all 179.

| Lagoon says | Vaults | Today | Problem |
| --- | ---: | --- | --- |
| Hidden | 133 ($40.4M) | 118 `unofficial`; 3 `paused`; 1 `illiquid`; 11 unflagged through the reviewed list or a verified operator site | Hidden is treated as fake |
| Visible, closed | 3 | `unofficial`, "missing in the protocol's primary website" | The catalogue drops closed vaults. They are closed, not missing |
| Visible, open | 40 | Not `unofficial` | Correct |
| Not found | 3 ($46k) | `unofficial` | Needs a different message from hidden |

The code causes are in [vault.py](../../eth_defi/erc_4626/vault_protocol/lagoon/vault.py):

- After manual flags, pauses and reviewed addresses, `get_flags()` decides on catalogue membership alone. Hidden, closed, unknown and "API never reached" all become `unofficial`.
- `get_flags()` returns early when any flag exists, while `get_notes()` does not check flags. Moon Digital AM USDC and Fixed-Rate USDC Lending are blacklisted for being paused but say they are missing from the website.
- The metadata scan does not report closure. `_deposits_open` is `None` for closed and paused vaults. Only the deposit path detects `Closed()`, by simulating a valuation.

### What closed and paused mean

From the [Lagoon contracts](https://github.com/hopperlabsxyz/lagoon-v0) at `eaf5681d`, v0.5.1 to v0.6.0:

- **Paused** blocks deposit requests, redemption requests, claims and share transfers. Holders cannot leave until the owner unpauses.
- **Closing** blocks new requests. v0.5.2 can return to open.
- **Closed** is permanent. Deposits end, the final assets move into the vault, and holders withdraw at the final price.

Confirm the same rules for v0.5.0 and earlier, and v1.0.0, before relying on them for those versions.

### Descriptions and curators

- All 157 vaults without handwritten copy match the current API text exactly, so the refresh pipeline works.
- 104 vaults ($35.2M) have neither a short nor a long description, here or at Lagoon: 99 hidden, 3 not found and 2 listed.
- 22 vaults have handwritten copy. All 22 short descriptions start with "The vault" and end in a full stop. The guide now requires a noun phrase without either. Their long descriptions also use the vault as a subject.
- Lagoon's [curator registry](https://app.lagoon.finance/api/curators) has 27 curators and we map 26. **Etesia Research** is missing (Etesia Multistrat, HyperEVM, $93k, listed). Four more names appear only on vaults (Hemi, MSA, Nara Capital, Stake Capital) and all are mapped.
- 82 vaults ($23.5M) resolve to no curator. Lagoon names one for only one of them, Etesia.
- Three attributions look wrong because a name pattern matched a product or asset: `Lighter strategy portfolio` and `Lighter AI multistrategy` resolve to Lighter, and `ATTRIUS CAP USD` resolves to Cap.

### Effect on rankings

With hidden vaults ranked and paused ones left out, the 2026 Lagoon ranking grows from 19 to 27 vaults, using the 24 December data. Gami D1 enters fifth, GUSDC 13th and Mt Pelerin x Montaigne 15th. The other five have zero or negative returns. Lagoon describes Gami D1 as a private vault for the NVST community, but its contract accepts anyone. The annual charts still leave out vaults whose contract restricts deposits.

## Decisions

### 1. Add an `unlisted` flag that does not blacklist

Add `VaultFlag.unlisted` to [flag.py](../../eth_defi/vault/flag.py): the protocol does not show this vault in its public app. Keep it out of `BAD_FLAGS`, next to the existing non-blacklisting warnings `withdrawal_restrictions` and `review_needed`.

`review_needed` is not reused. It means a person has a concern to settle, and would put 118 vaults in a review queue.

Also append `unlisted` (yellow), `deposits_closed` (yellow) and `paused` (red) to `other_data["vault_display_flags"]` with `make_vault_display_flags()`. This is the existing warning list for user interfaces, used today by Morpho and depegged stablecoins. It keeps the warning visible when a manual note replaces the automatic one.

`unofficial` stays in `BAD_FLAGS` for manual entries and for other protocols. The Lagoon adapter stops adding it.

### 2. Resolve visibility from the exact-address response

| Evidence, in order | Automatic result |
| --- | --- |
| Reviewed list or verified operator site | No listing flag |
| Detail found, `isVisible` true | No listing flag, even if the catalogue omits it |
| Detail found, `isVisible` false | `unlisted`, hidden note |
| Detail not found | `unlisted`, unknown-to-Lagoon note |
| Request failed, earlier definite answer cached (visible, hidden or not found) | Use the most recent definite answer |
| Request failed, no earlier answer, catalogue membership known | Use the membership |
| No observation at all | Keep the stored listing flag and note. Add none for a new row. Log a warning |

An API outage must neither blacklist a vault nor clear its warning.

### 3. Report status through the status fields

| State | Flag | `deposits_open` | Reason fields |
| --- | --- | --- | --- |
| Closing or closed | `deposits_closed` | `False` | Deposit reason only |
| Paused | `paused` | `False` | Deposit and redemption reasons |
| Cap reached | None | Unchanged | Existing cap reason |
| Open | None | `None`, as today | None |

- Use the API's state. It matched onchain everywhere, and reading storage would add an RPC request per vault to each scan.
- Keep `None` for open vaults. An open contract can still refuse an account.
- Keep unknown separate from open. A failed request or unrecognised state keeps the stored closure and its reason; only an observed open state clears them.
- Keep a failed `paused()` read separate from unpaused. The base `get_flags()` turns some failures into "not paused", which would now lift a warning. For Lagoon, keep a stored pause until a successful read returns false. Use one observation for flags, notes and status.
- Flags combine. A paused, hidden vault shows both.

### 4. Only manual entries blacklist a Lagoon vault

Resolve Lagoon's risk once, near the end of the metrics calculation in [vault_metrics.py](../../eth_defi/research/vault_metrics.py): after every automatic check has added its flag and note, and before the numeric risk and rankings are set. Use `get_vault_risk()`, which reads the manual flag and risk tables, and ignore any stored `_risk`. Correcting the result in one place is safer than exempting Lagoon from each check, because several set the blacklist themselves: scanned bad flags, abnormal TVL, price and volatility, depegged tokens, and leftover Morpho flags or data.

Identify Lagoon the same way everywhere. Older rows can say `Lagoon` instead of `Lagoon Finance`, and the export already accepts both.

The automatic checks still add their flag, plus a red entry in `vault_display_flags`. Their note must not replace a manual one, as the price, TVL and volatility checks do today. For Lagoon, keep the manual note first and use the automatic note only when there is none. Other protocols do not change; 39 of their vaults ($19.6M) are blacklisted by a pause alone.

Two Lagoon vaults become visible with a broken-price warning: DAMM Stablecoin Fund's abandoned first deployment (`0xc55c9be4…`, $1.1M) and TetLAg (`0x4bffc9c9…`, $20k). Two stay blacklisted by hand: Tulipa USDC and Excellion USDC Vault.

### 5. Hidden vaults are ranked; paused and broken ones are not

A vault carrying any flag in `BAD_FLAGS` is not ranked, whether or not it is blacklisted. This keeps vaults nobody can leave, and returns from broken prices, out of the rankings. `unlisted` and `deposits_closed` are not in `BAD_FLAGS`, so they do not affect ranking.

Put the rule in one shared function in `flag.py` and use it in the three places that choose ranked vaults separately:

- `calculate_vault_rankings()` in [vault_metrics.py](../../eth_defi/research/vault_metrics.py), which fills the chain, protocol, curator and overall ranks in the public JSON.
- `filter_eligible_vaults()` in [sections.py](../../eth_defi/vault_report/sections.py), used by the monthly report and the annual ranking charts.
- The protocol profitability candidates in [plot-vault-strategy-growth.py](../../scripts/erc-4626/plot-vault-strategy-growth.py), which already apply this rule.

Other protocols' flags and risk do not change, but their chain and overall ranks can move as Lagoon vaults join.

TVL totals grow by up to $18.5M. Two calculations rely on the blacklist to keep out broken figures, so they need the rule directly:

- `select_tvl_history_vaults()` in [sections.py](../../eth_defi/vault_report/sections.py) and similar totals leave out `abnormal_tvl`. Hidden and paused vaults with a valid TVL stay in.
- The strategy category averages in [top_vaults_json.py](../../eth_defi/vault/top_vaults_json.py) leave any vault that is not ranked out of the average return, but still count its valid TVL.

### 6. The reviewed list confirms who runs a hidden vault

`LAGOON_PRIVATE_VAULT_ALLOWLIST` no longer decides visibility or ranking. Membership means we have evidence of who runs the vault and its figures are plausible, so it does not need the `unlisted` warning. Rename it to `LAGOON_REVIEWED_HIDDEN_VAULTS` and update its importers, including the monkeypatches in `test_lagoon_metadata_cache.py`. Kamui's separate exemption from the price-scan activity filter does not change.

## Work

Two pull requests. The first corrects behaviour and can ship alone. The second is research and copy.

### PR 1: listing and status

1. **Parse and cache.** Add `is_visible: bool | None` and `state: str | None` to `LagoonVaultMetadata`. Validate types, and treat an unrecognised state as `None` with a warning. Store the latest definite listing answer, including "not found", separately from the last good description. The cache keeps old descriptions after a 404, so reading visibility from them would bring back an outdated "visible". Cached successes without the new keys are due immediately, subject to the existing failure and rate-limit deadlines. Otherwise closed vaults keep the wrong answer for up to seven days.
2. **Flags.** Rewrite `LagoonVault.get_flags()` to combine manual flags, the base class's `paused`, closure and listing. Return a new set and never mutate the shared one.
3. **Unknown observations.** Carry the listing, state and pause outcomes through `fetch_scan_record_extra_data()`. Merge them in [vaultdb.py](../../eth_defi/vault/vaultdb.py), beside the existing rules that keep Lagoon descriptions and Morpho warnings when a provider fails. The merge must not restore an automatic `unofficial`.
4. **Status.** Override `fetch_deposit_open()`, `fetch_deposit_closed_reason()` and `fetch_redemption_closed_reason()`. Reuse the `paused()` result already read for the scan. Reason fields are still read only above 5,000 units of the deposit token; `deposits_open` is set for every vault. Update the `deposits_closed` docstring, which says only Lighter interprets it.
5. **Notes.** Order: manual note, pause, listing, description. Join pause and listing when both apply. Proposed public text, to be checked against the guide:
   - Hidden: "Not shown in the [Lagoon app](https://app.lagoon.finance/). Confirm who manages the vault and who it is intended for before depositing."
   - Unknown to Lagoon: "Uses Lagoon's contracts, but the [Lagoon app](https://app.lagoon.finance/) has no record of it. Confirm who manages the vault before depositing."
   - Paused: "**Deposits, withdrawals and share transfers are paused.**"
   - Closed: no note. The page already shows the status.
   - Reviewed without a description: no note. This removes `PRIVATE_LAGOON_VAULT_NOTE`, which mentions an allowlist and fills a gap with a placeholder.
6. **Export and ranking.** Implement decisions 1, 4 and 5. Test ranking and blacklist status separately.
   - Low-TVL vaults are recalculated only periodically, and the sticky export state replays their last record. That would republish old blacklists after the repair.
   - Extend `_find_stale_post_processed_vault_ids()` in [top_vaults_json.py](../../eth_defi/vault/top_vaults_json.py) to check every Lagoon row. Force a recalculation when the exported descriptions or listing and status flags differ from the stored ones. Ignore flags that only the export adds, or those rows would be recalculated every time.
   - Force every Lagoon ID through the first export after each migration with the existing `force_vault_ids` argument. No production command passes it today, so add an environment setting to the export entry points that forces every vault of a named protocol, and log how many were forced. The comparison above cannot see a changed curator mapping, manual note or manual blacklist.
   - Forcing works only for vaults with current price rows. The others are republished from their last exported record, including its old risk, flags and notes. For Lagoon fallback records, refresh the risk, flags, notes, descriptions, status and curator from the repaired database. Keep the historical metrics, stale markers and data-quality warnings.
7. **Migration.** Add the next free number (160 at the time of writing) under [migration/scripts](../../migration/scripts), following the [migration guide](../../.claude/docs/migration-scripts.md).
   - Scope: existing Lagoon Finance rows; only `_flags`, `_notes`, `_deposits_open` and the two closed-reason fields.
   - Remove `unofficial` only where no manual entry sets it. Generate a new note where the stored one is empty, repeats the description or equals an old generated text. Keep custom notes and all other flags.
   - Read Lagoon into a temporary cache, one request per second with progress output, and fail before commit as migration 059 does. That migration does not retry, so add up to three attempts per vault that respect Lagoon's `Retry-After`. Retry below the cached lookup, which defers a failed address for an hour. "Not found" is a valid answer. Abort if a vault still fails or Lagoon asks for a wait of more than one minute. A successful migration is never run again, so a partial one would leave old blacklists in place.
   - Preserve prices, leads, reader state and timestamp caches.
   - Check for missing early history before deciding on a backfill. Every `unofficial` vault in the export has cleaned price rows, but that does not prove the early ones are complete. Compare each newly visible vault's first raw price row with its first eligible activity. Add a fixed-scope backfill only where there is a gap.
   - Keep the retired note strings as constants for matching, because migration 117 imports the two catalogue notes, and the legacy `migrate-lagoon-private-vaults.py` imports the private note and the allowlist. Both must still import.
   - Before pushing, list the packaged migrations, preview through the runner on a disposable copy of the production database, and get a human review.
8. **Manual rescan script.** Add `scripts/lagoon/rescan-lagoon-vaults.py`, described [below](#manual-rescan).
9. **Documentation.** Document the rescan in [README-vault-scripts.md](../../scripts/erc-4626/README-vault-scripts.md). Update [vault-notes.md](../../.claude/docs/vault-notes.md) and add a `CHANGELOG.md` line. The PR description needs the migration reminder and a request to check that the website shows `unlisted`, `deposits_closed` and `paused` as warnings. The website is a separate repository and has not been checked.

#### Manual rescan

`scripts/lagoon/rescan-lagoon-vaults.py` asks Lagoon about every stored Lagoon vault again and shows whether our descriptions and status are right. Use it after each migration, and whenever a vault page looks wrong.

It is a targeted run of the normal metadata scan, not a repair script. The numbered migrations still fix production data, as the [migration guide](../../.claude/docs/migration-scripts.md#legacy-standalone-scripts) requires. If a migration missed or wrongly changed a row, add a corrected migration instead of applying a rescan.

**How it works**

1. Read the metadata database once. Select the Lagoon rows, using each row's stored detection data. Report a row without it as not checked.
2. Ask Lagoon about each address directly. The existing bulk refresh covers only listed and reviewed vaults, so add a forced exact-address refresh to `offchain_metadata.py`. It ignores fresh cached answers but respects rate limits.
3. Scan each vault with `fetch_vault_scan_record_in_worker()`, passing in the Lagoon answer from step 2 so the scan does not read an older cached one. Pass `current_state=True` and the existing row as `slow_metadata_cache`, as the scanner does. Otherwise a failed read could clear the stored minimum deposit. The scan also reads `paused()`.
4. Merge each successful row into an in-memory copy of the database with `VaultDatabase.update_leads_and_rows()`. Pass no leads and the chain's existing block, so discovery progress does not move. Leave a vault that was not fully checked out of the merge, so its stored row stays exactly as it was. Merging a failed scan can clear the manager name or deposit details.
5. Print the table and checks.
6. Save only when `DRY_RUN=false`.

Preview and apply therefore run the same code. Neither uses the scanner's metadata queue, which tracks discovery state and does not report a result per vault.

**Output**

One row per vault, with changed and failing ones first:

| Column | Content |
| --- | --- |
| Vault | Name, chain, address, TVL |
| Result | Scanned, or not checked with the reason |
| Listing | Visible, hidden or not found, and whether reviewed |
| Status | Open, closing or closed, and paused |
| Blacklisted | Yes or no, with the manual entry responsible |
| Warnings | Flags before and after |
| Short and long description | Unchanged, updated, added or missing, and the source: handwritten, Lagoon, or kept from an earlier scan |

Save the full old and new descriptions and notes to a Markdown file, and the table to a CSV. Print totals, then every failed check.

**Checks.** Exit with an error and list the vaults when:

- Lagoon, the pause read or the scan gave no fresh answer. Never count a kept old row as success;
- an automatic `unofficial` flag remains;
- the closed, paused or listing status differs from Lagoon or the contract;
- a stored description differs from its source: our handwritten text, or Lagoon's text where we have none.

Missing descriptions, and old text kept after Lagoon removed it, are reported but are not errors.

The database does not hold the final blacklist status or the price and depeg warnings; the export works those out. Without the published file, the blacklist column shows what the manual tables say. With `TOP_VAULTS_JSON`, compare the published risk with the manual tables, and the published descriptions and listing and status flags with the database. Report flags and note text that only the export adds, without failing on them.

**Saving safely (`DRY_RUN=false`)**

- Take the scanner lifetime guard, then the writer lock, before reading the database. Stop if the looped scanner is running.
- Back up the database, then write it once at the end.
- Do not touch prices, reader state, timestamp caches or the scanner's queue files.
- When working on a copy, require its own directory and keep the lock and Lagoon and token caches there. Refuse another file name inside the production directory.

A preview reads one complete database file, so it is safe while the scanner runs. Every preview uses temporary Lagoon and token caches and writes only its report files. The scan worker always opens the default token cache today, so let the caller choose its location.

**Settings**

| Variable | Default | Purpose |
| --- | --- | --- |
| `DRY_RUN` | `true` | Preview only |
| `CHAIN_ID`, `VAULT_IDS` | All Lagoon vaults | Limit the run |
| `VAULT_DB_PATH` | Production path | Use a copy of the database |
| `TOP_VAULTS_JSON` | None | Also check the published file |
| `OUTPUT_DIR` | Temporary directory | Where the report goes |
| `MAX_WORKERS` | `4` | Parallel reads |

Show progress at least once a minute.

```shell
# Preview
source .local-test.env && poetry run python scripts/lagoon/rescan-lagoon-vaults.py

# Save, with the scanner stopped
source .local-test.env && DRY_RUN=false poetry run python scripts/lagoon/rescan-lagoon-vaults.py

# After an export, check what the website receives
source .local-test.env && TOP_VAULTS_JSON=top_vaults_by_chain.json poetry run python scripts/lagoon/rescan-lagoon-vaults.py
```

In production, run it as a one-shot with the scanner's own image, mounts and `HOME`.

### PR 2: reviewed list, descriptions and curators

1. **Reviewed list.** Re-check every entry and record name, TVL, review date, manager evidence and result in `docs/protocol-research/`. Criteria: evidence of who runs the vault, a plausible share-price history and no unexplained valuation jumps. Use TVL to order the work, not as a criterion. An entry without that evidence gets the `unlisted` warning and stays visible and ranked.

   | Vault | TVL | Action |
   | --- | ---: | --- |
   | Der base USDC, TowerBridge, Der USDC, Angmar Capital, Dynamic Alpha Fundamental 2X, Kamui Stable Vault | $2.0M to $4.6M | Re-check |
   | Odyssey Stablecoins Discretionary, Muchacho USDC, Kamui Balanced and Boosted | Below $1M | Re-check |
   | UEB3 | $1.1M | Re-check. Stays out of rankings while paused |
   | Supro Vault (BNB Chain, `0x2795f40b…`) | $2.1M | Candidate. Verify the maritime credit claims and manager |
   | Syntropia USDC #2 (Ethereum, `0x8e58388e…`) | $1.7M | Candidate. Confirm with Syntropia's own documents that it is theirs, and whether it repeats an existing portfolio |

2. **Manual Lagoon entries.** Review each against the comment rules at the top of `flag.py`. Tulipa USDC (`0xce0b790a…`, $9.0M, listed and open) is blacklisted as `misleading_valuation` with no evidence recorded. Check its price history, then document the figures or propose lifting it. Also document Excellion USDC Vault if its evidence is missing. Lifting needs the user's approval. Review the three vaults unknown to Lagoon (Septim USD, MVP_HOPPER_USDC, All-time high on Base) and the two with broken prices. Blacklist by hand only with recorded evidence.
3. **Existing handwritten copy.** Recheck all 22 against current sources and rewrite to the guide: noun-phrase short descriptions, no vault or strategy as the subject, trading terms, named venues, no narration of charts. Remove statements that have gone stale. Fill the empty `link` fields where a Trading Strategy page exists.
4. **Missing copy.** All 104 vaults get a recorded outcome: written, no usable source, or deferred. Research in TVL order, starting with: the two listed vaults (Turtle Avalanche USDC, Turtle Linea USDC), the 28 hidden vaults of $250k or more, then the reviewed list. The remaining 74, including 71 hidden vaults worth $3.1M, get a source check and may be deferred. Publish only where a source describes that exact vault. Otherwise leave both fields empty and record the gap in the research note.
5. **Provider copy that becomes visible.** Hidden vaults' own Lagoon text will now be public. Check the 20 that have some. Write reviewed English copy for Gami D1, which is in French, and for any that is promotional, unclear or unsupported, such as Strada USDC's "Public track record".
6. **Curators.** Use the [add-curator](../../.claude/skills/add-curator/SKILL.md) skill.
   - Add Etesia Research with verified sources and a logo.
   - Correct the two Lighter matches and the Cap match. Prefer an exclusion of product and asset names in Lagoon vault-name matching over three address overrides. Check that no correct Lagoon match is lost.
   - Record an outcome for all 82 vaults without a curator: attributed, no evidence, or deferred. Start with the 21 hidden vaults of $250k or more. Map a family only with evidence: Odyssey (Odyssey Digital AM), Flint EUR, Dynamic Alpha and smartDCA. A shared name is a lead, not proof.
   - Save a coverage table of all 31 names Lagoon publishes and the profile each maps to. Record co-curators, since an export row holds only one.
7. **Persisted changes.** Add a second numbered migration, with the same failure rules and pre-push checks.
   - Descriptions, notes and strategy tags that changed. Clear withdrawn descriptions explicitly: the scanner keeps stored Lagoon text when a scan returns none.
   - `_flags` and generated notes for vaults added to or removed from the reviewed list, and for approved changes to manual entries.
   - `_manager_name` where the stored value is missing or out of date. The curator is resolved at export, but from this stored name.

## Tests

Update the existing modules. Use fixed API payloads and no live requests.

- Each row of the visibility table, including a closed vault missing from the catalogue and an outage that keeps the previous flag.
- Flag combinations: paused and hidden; manual `illiquid` and hidden; manual `unofficial` and visible.
- `deposits_open` and both reasons for open, closing, closed and paused.
- An old cache record without the new keys is refreshed once and still respects a rate limit.
- Through JSON export: a hidden vault keeps Lagoon's normal risk, an automatic Lagoon pause, broken price or depegged token warns without blacklisting, a manual entry blacklists, and the same automatic checks on another protocol still blacklist. Include a stored `Blacklisted` rating, a row labelled `Lagoon`, and a manual warning combined with a broken price, which keeps the manual note.
- Totals leave out an abnormal TVL. A broken-price vault counts towards category TVL but not its average return.
- All three ranking paths keep an unreviewed hidden vault and drop a paused or broken-price one. Excluded vaults have no rank, and tied returns still share one.
- `vault_display_flags` carries the warnings, including when a manual note exists and when another warning is present.
- A stored closure survives an unknown state and clears on an observed reopening. A stored pause survives a failed read and clears on a successful one.
- Visible, then not found, then a failed request: the vault stays `unlisted`.
- A Lagoon vault without current price rows is exported with its repaired risk, flags, notes and curator, and keeps its old metrics and stale marker.
- A curator-only change reaches the JSON on a forced export.
- A low-TVL row replayed from sticky state is recalculated after its stored flags change, and not again on the next export.
- The migration, resolved through `discover_migrations()`: changes only its fields, preserves manual entries and custom notes, commits nothing when a request fails, and changes nothing when applied to its own output. It also adds the pause note to a reviewed, paused vault with an empty note. For the second migration, test both adding and removing a reviewed vault.
- The rescan script: a preview writes nothing; applying updates a changed description and a closed, a paused and a hidden vault; an unlisted, unreviewed vault with a fresh cached answer is still fetched again; each check fails on a bad row; in a mixed batch, a vault with a failed read is reported as not checked and its row is unchanged; a preview leaves the shared token cache unchanged; other protocols' rows and the scanner's queue files are unchanged.
- Curators: the corrected Lighter and Cap names, plus one Etesia example.

`test_lagoon_private_vault_allowlist.py` and `test_lagoon_descriptions.py` assert the old `unofficial` result and must change. Do not add tests for list size or description text.

## Acceptance checks

Run on a copy of the production metadata, before and after:

- No Lagoon row is blacklisted without a manual entry. List every one that is, with its entry. Check the published JSON too, including low-TVL rows and any served from fallback records.
- The 118 hidden vaults flagged `unofficial` become `unlisted`. The 3 visible closed vaults show closed deposits and no listing warning.
- With the 24 December data, the public Lagoon ranking has 27 vaults after PR 1. The original 19 keep their relative order and returns.
- No other protocol's flags, risk or notes change. Their ranks may.
- No paused or broken-price Lagoon vault has a rank in the JSON.
- The rescan script passes all its checks against the database and the published JSON.
- After PR 2, every curator name Lagoon publishes resolves to the right profile, and every vault without a description or curator has a recorded outcome.

## Rollout

1. Merge PR 1. Stop the scanner, then preview and apply the migration, following the [production runbook](../../.claude/docs/migration-scripts.md#production-runbook).
2. With the scanner still stopped, preview the manual rescan and read the table. If the migration missed or broke a row, stop and correct it with a new migration. If Lagoon or a contract changed since, save the rescan.
3. Run the first export with every Lagoon vault forced, while the scanner is stopped. Use the `FORCE_EXPORT_PROTOCOLS` command in [the script guide](../../scripts/erc-4626/README-vault-scripts.md#vault-analysis-jsonpy). Check the forced count in the log.
4. Before restarting the scanner, run the rescan preview with `TOP_VAULTS_JSON` pointing at that export, so both describe the same data. Restart the scanner once it passes.
5. Look at one hidden, one closed and one paused vault page.
6. Merge PR 2 and repeat for its migration. This time read the full old and new descriptions in the report.

Do not treat the code deployment as the fix. Until the migration runs, old `unofficial` flags still show the wrong warning and keep vaults out of rankings, and old exported records can still say "Blacklisted".

## Out of scope

- Automatic `unofficial` in IPOR, Morpho, Euler, Yearn and Wildcat, and automatic `paused` blacklisting elsewhere. The same principle may apply; review them separately.
- More than one curator per exported vault.
- The 19 catalogue vaults missing from our export. None is in a major US dollar or euro stablecoin.
