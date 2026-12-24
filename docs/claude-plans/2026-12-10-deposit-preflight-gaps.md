# Deposit preflight gaps

[Issue 1890](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1890) lists deposit refusals that `create_deposit_request()` either never raises or raises without a reason a consumer can branch on. Trade-executor's decision-time check calls the manager exactly as execution does, so an unclassified refusal is reported as unknown and an unchecked one is found only when the transaction reverts.

The ticket was audited at `e2fcd7296`. Two things have happened since:

- [PR 1891](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1891) (`05e15fbe2`) replaced the string `preflight_result` vocabulary with a typed `DepositAcceptanceStatus`, stated through `VaultDepositManager.refuse_deposit()`, and migrated every deposit manager. The legacy string survives as the free-form `detail`. That closed the "refusal without a code" half of the ticket.
- The first change under this plan, described below, resolved the three decisions the plan had left open.

What remains is the "refusal never raised" half, which needs new onchain reads and a source review for each.

## Status of each ticket item

| Ticket item | State | Where |
| --- | --- | --- |
| 1a Lagoon pause | Done: `paused` | PR 1891 |
| 1a Lagoon undeterminable policy and admission | Done: `unknown`. A marked limitation notes `unsupported` may fit an unreviewed version better | PR 1891 |
| 1b IPOR missing role | Done: raises `WhitelistingRequired`, detail `vault_permissioned` | This change |
| 1b IPOR delayed execution | Done: `admission_rejected` with `access_delay` | This change |
| 1b IPOR closed target, unexplained denial | Done: `closed`, `unavailable` | PR 1891 |
| 1c Upshift blacklist, unaccepted asset, zero shares, pause, limits | Done: `admission_rejected`, `unsupported`, `below_minimum`, `paused` or `closed`, `capacity_limited` | PR 1891 |
| 1c Upshift `checkAndRecordDeposit` raw error; per-asset limit rounding | Open | Remaining work |
| 1d `deposit_4626()` capacity | Done: `capacity_limited` with both amounts | PR 1891 |
| 2 Ember pause | Done: `paused`, detail `deposit_paused`, in both the direct and queued managers. Queued capacity refusal carries both amounts | This change |
| 3 Ostium V1.5 | Open | Remaining work |
| 4 Morpho V2 capacity | Open | Remaining work |
| 5 Yearn module or hook zero limit mislabelled closed | Done: `admission_rejected` | This change |
| 5 Yearn per-account membership | Open | Remaining work |
| 6 Minimum deposits | Atoma, Accountable and Shift state `below_minimum`; Atoma now carries the amounts. No generic check, by decision | This change |
| Atoma amounts | Done: all three refusals carry the raw amounts compared. The `deposit_capacity` detail and `capacity_limited` status are unchanged | This change |
| Pending requests | T3tris and Shift state `request_pending`. Lagoon and Ostium unverified | Remaining work |
| Accountable and cSigma positive limit stated as `closed` | Open, marked limitation: the vault-trade CLI's closure probe keys on `closed` | Needs a consumer change first |
| Generic manager never reads `paused()` | Open by design | Out of scope |

## Decisions taken

1. **Ember pause is `paused`.** The direct manager now agrees with the queued one. The cost simulation status for a paused Ember vault moves from `vault_closed` to `vault_paused`, because `classify_vault_cost_error()` reads the detail before `decoded_error`. `validate_closed_deposit_request_with_guard()` accepts both details.
2. **Atoma keeps its status and gains amounts.** `maxDeposit(owner) == 0` cannot tell a pause from a full cap, and Atoma's Guard-validation builder deliberately refuses the closed-deposit diagnostic. The refusal stays `capacity_limited`; `available_raw_amount == 0` is how a consumer tells "nothing fits" from "too large".
3. **No new status was needed; the existing ones are now documented.** Every refusal found in the audit fits a member of `DepositAcceptanceStatus`. The enum docstring in [deposit_redeem.py](../../eth_defi/vault/deposit_redeem.py) now states, per member, what it means, which protocol conditions it covers, whether another amount or account would work, and who must act before a retry. It also gives adapter authors three rules:
   - State the narrowest status the onchain evidence proves. `paused` and `closed` claim that no depositor and no amount would be accepted. A zero from an owner-specific read does not prove that when a module or hook answers per account.
   - Attach `requested_raw_amount` with `available_raw_amount` or `minimum_raw_amount` to every amount-dependent refusal.
   - Use `unavailable` only for a certain refusal that no narrower member describes, and `unknown` only when the adapter could not establish whether the vault would refuse.

   Add a member only when a refusal has a distinct consumer action that no existing member expresses. The closest candidate is a temporary protocol-side condition such as IPOR's expired external observation, today `unavailable`.

## Change delivered

- **Ember** ([manager](../../eth_defi/erc_4626/vault_protocol/ember/deposit_redeem.py)): pause stated as `paused` with both amounts; queued capacity refusal carries both amounts.
- **Atoma** ([manager](../../eth_defi/erc_4626/vault_protocol/atoma/deposit_redeem.py)): `below_minimum` carries `minimum_raw_amount`; capacity and balance refusals carry `available_raw_amount`; all carry `requested_raw_amount`. All reads use one block.
- **IPOR** ([manager](../../eth_defi/erc_4626/vault_protocol/ipor/deposit_redeem.py)): a deposit denied for a missing AccessManager role raises `WhitelistingRequired` with a message naming chain, vault and account. A redemption denied the same way keeps its plain `VaultFlowUnavailable`. A non-zero execution delay is `admission_rejected`.
- **Yearn V3** ([manager](../../eth_defi/erc_4626/vault_protocol/yearn/deposit_redeem.py)): when a deposit-limit module or hook is configured and `maxDeposit(owner)` is zero, the refusal is `admission_rejected` instead of falling through to the generic check's `closed`. Shutdown and the allow-list check keep priority. The path is skipped during Guard validation.
- **Status documentation** as in decision 3, plus a `CHANGELOG.md` line.

Tests, all passing locally: the Ember pause assertion in its existing fork module; offline tests for the queued Ember capacity boundary, the Atoma amounts, the IPOR delay and the deposit-versus-redemption role denial, and the Yearn module zero in four configurations; the existing IPOR fork test now also asserts the exception type and message contract. The cost simulation, deposit admission, Guard validation and Birch Hill fork modules were rerun unchanged.

## Remaining work

Each item starts with a source review of the deployed implementation and ships only what the source proves. Record the reviewed address and block as provenance in the docstring and the [ABI inventory](../../eth_defi/abi/README.md). A check is added only if the source shows a predictable revert; otherwise the gap is documented as residual.

- **Upshift capacity and quota.**
  - `fetch_max_deposit_for_asset()` converts a reference-unit limit with a one-token preview and integer division, so it can round to zero while reference capacity remains. Compare the request's existing `raw_reference` preview against `maxDepositAmount()` and the remaining `depositCap()` in reference units. Global closure stays with `fetch_deposit_closed_reason()`.
  - `ISendersAllocationWhitelist.json` has two functions and no errors. Fetch the verified implementation ABI, then map each custom error to `admission_rejected` or `capacity_limited`. Catch `ContractLogicError`, and `ValueError` only when it carries revert data.
  - The quota call is skipped when `fetch_deposit_cap()` returns `None`. Check whether the vault still calls the quota contract then.
  - Run the vault-wide closure check before the share preview.
- **Morpho V2 capacity.** Research first.
  - `ids(params)` names the caps that apply and `allocation(id)` the stored allocation. Neither shows that the cap-facing allocation grows by the full outer deposit, nor how accrued interest enters it. Prove the delta per reviewed adapter before treating `absoluteCap - allocation` as a bound; a wrong bound rejects valid deposits.
  - Vault adapter: bind the inner vault by its actual type. `IVaultV2.json` has no `maxDeposit`; `VaultV2.json` does. A V2 inner vault returns zero by design, which means "no information".
  - Relative cap: enforced against a transient `firstTotalAssets`. Leave it to the contract unless the source yields a bound that can never refuse an acceptable deposit.
- **Yearn V3 membership.** Implement `YearnV3Vault.is_account_whitelisted()` for the reviewed Birch Hill hook by reading its `WhitelistReceiveSharesGate`, recording provenance in the [Yearn ABI inventory](../../eth_defi/abi/yearn/README.md). An unrecognised hook keeps raising `NotImplementedError`. Leave the sender gate to the exact-call simulation unless a view reproduces its intermediary rule.
- **Ostium V1.5.** Call `check_deposit_whitelist(owner)` and add explicit positive-amount validation. Review `requestDeposit()` in the three implementations linked from `OstiumVault.fetch_minimum_deposit()`: add a `supplyCap` check only if exceeding it reverts the request rather than failing at settlement, and a pending-request check only if a second request reverts rather than accumulates.
- **Lagoon pending request.** Review `requestDeposit()` per supported `LagoonVersion`, distinguishing a pending from a claimable prior request. State `request_pending` only for versions and states the source shows revert.
- **Accountable and cSigma.** State a positive exceeded limit as `capacity_limited` once the vault-trade CLI's closure probe no longer keys on `closed`.

### Tests for the remaining work

- New onchain reads get fork tests. Read the [shared fork module docstring](../../eth_defi/testing/anvil_fork_pool.py) first. Use `anvil_fork_pool`, the chain's `*_MIDNIGHT_BLOCK`, the matching `xdist_group` marker and snapshot/revert isolation.
- Exercise both sides of the real request boundary: the largest accepted amount builds and executes, one raw unit more is refused.
- Produce the refusing state by impersonating the vault's owner or curator on the fork. Add no exceptional block for a state impersonation can produce.
- Birch Hill postdates the canonical Base block; use its existing pooled module, `test_birch_hill_deposit_permissions_fork.py`, and prove a funded, approved exact call accepts the member and rejects the non-member.
- Do not build on `test_upshift_permissions.py` (live archive RPC), `tests/ipor/test_ipor_whitelist.py` (standalone fork) or `test_morpho_v2.py` (exceptional block under another marker).
- Typing-only follow-ups use offline tests beside the ones added in this change.

## Consumer notes

For [trade-executor PR 1759](https://github.com/tradingstrategy-ai/trade-executor/pull/1759) and the vault-trade CLI:

- A paused Ember vault now reports `paused` with detail `deposit_paused`.
- An IPOR role denial on a deposit is now a `WhitelistingRequired`. Code that catches `VaultFlowUnavailable` is unaffected; code that tests the type first sees the narrower one.
- A Yearn vault with a module or hook can now report `admission_rejected` where it reported `closed`. That status is not amount-dependent, so a placeholder-amount probe may treat it as final for that owner.
- Consumers should branch on `DepositAcceptanceStatus`, not on `detail`.

## Out of scope

- A generic `paused()` read in `ERC4626DepositManager`, and capacity for the generic ERC-7540 manager.
- A generic minimum-deposit check. `get_min_deposit()` is a sizing and scanner read; many overrides are implementation-pinned previews and are not proven execution predicates.
- Redemption-side codes.
- Database migrations. No persisted accessor or exported field changes.

## Review record

Codex `gpt-6.2-sol` reviewed the first draft of this plan read-only on 2026-12-10 against `25e0f2690`, before PR 1891 landed. Its findings were spot-checked and accepted; those still relevant are carried in the remaining work above:

- A default-on generic minimum check could mask a closure and break Guard validation. Dropped.
- The Morpho cap arithmetic was unproven and the inner `maxDeposit` read named an ABI without that function.
- An Upshift per-asset zero is not global closure, and the quota ABI has no errors.
- Yearn needs separate handling for the canonical module and the Birch Hill hook. The delivered zero-limit rule covers both through `is_whitelisted_deposit()`.
- Several test modules first named were unsuitable homes.

Unsettled from the code alone: the Morpho allocation deltas, Ostium's request-versus-settlement cap semantics, and which Lagoon versions reject a second request.
