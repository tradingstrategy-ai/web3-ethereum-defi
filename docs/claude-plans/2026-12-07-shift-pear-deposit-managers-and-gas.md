# Shift and Pear deposit managers and vault gas estimates

[Vault-notebooks issue 35](https://github.com/tradingstrategy-ai/vault-notebooks/issues/35) tracks four NB13 research candidates that ECO cannot yet trade. Deliver an upstream transaction manager for each verified flow, measure the gas ECO needs to execute it, then prove settlement and Guard permissions on the executor release ECO runs. Keep each candidate historical until its entry and exit paths pass the rehearsal.

## Establish the execution contract

Start with the [Shift deployment registry](../../eth_defi/erc_4626/vault_protocol/shift/constants.py) and the [reviewed Agent Pear address](../../eth_defi/erc_4626/vault_protocol/pear/tags.py). Track evidence by chain and vault address.

| Chain | Candidate | Vault |
| --- | --- | --- |
| Base (8453) | Extended Basis USD | `0x4ce3ec1b7b4ffb33a0b70c64a0560a3f341aa2e1` |
| Base (8453) | Paradex Liquid Token | `0xaf69bf9ea9e0166498c0502af5b5945980ed1e0e` |
| Arbitrum One (42161) | Lighter LLP Wrapper | `0x956bdd9c18b786b082fd50c52722d254f0cb6964` |
| HyperEVM (999) | Agent Pear | `0x65c9f4665c7d9ce96f53aafc67796dcad46f4096` |

For each row, record the observation block, proxy and implementation, manager or router, approval spender, denomination, shares and actual payout token with decimals. Trace a successful deposit and exit from request to final transfer. Identify who pays, owns the shares or request, supplies oracle evidence, settles, can claim and receives proceeds. Map these roles to the deployed ECO Safe, signer and Guard. Follow the [ABI provenance rules](../../eth_defi/abi/README.md). Pear's adapter documents an unpublished implementation ABI. If a write interface or custody path cannot be verified, record the missing evidence and leave that direction unsupported.

Record admission for the actual custody owner, pause state, minimum amounts, available liquidity, fees and settlement delay by direction. Shift's allow-list has no public membership getter. Require owner-specific evidence when enabled. Preserve the labelled 7 December catalogue snapshot and its missing-fee policy. Shift's missing entry and exit rates remain unknown. Agent Pear's recorded zero rates still require a live check of its withdrawal fee floor and investor-level performance fee.

## Implement requests and settlement

1. Build on the [vault integration guide](../../.claude/docs/vault-integration.md) and [deposit manager interfaces](../../eth_defi/vault/deposit_redeem.py). Expose managers through the classified adapter's capability and `get_deposit_manager()` methods. Scope capabilities to verified deployments and directions. Keep existing valuation and historical readers working.
2. In [ShiftVault](../../eth_defi/erc_4626/vault_protocol/shift/vault.py), model the initial deposit request, oracle validation and share delivery as distinct steps. Verify who obtains the oracle payload, its freshness, binding and expiry, and whether ECO can complete its part. For exits, persist the withdrawal request, observe its timelock and batch resolution, then claim or reconcile an external payout as the deployed contract requires. Keep operator-only actions outside ECO's transaction list.
3. In [PearVault](../../eth_defi/erc_4626/vault_protocol/pear/vault.py), reuse ERC-4626 deposit and receipt analysis where verified. Handle immediate and queued exits using the mined outcome, including a change in liquidity between preflight and execution. For a queued exit persist the entitlement, read its status, and reconcile the net payout to the Safe. Verify whether fulfilment pushes assets or needs a separate claim.
4. Exercise [executor vault routing at the issue pin](https://github.com/tradingstrategy-ai/trade-executor/blob/7c43a1300/tradeexecutor/ethereum/vault/vault_routing.py) and compare the release actually deployed. Reuse its request builders, ticket serialisation, recovery and settlement resolver. Test restarts after mining and repeated polling after payment. Debit committed deposits once, recognise minted shares or settled cash once, and exclude pending redemptions from allocation cash. Temporary refusal defers the action and its dependent buys while independent exits proceed. Halt reconciliation on ambiguous ticket ownership or payout.

### Fit with existing managers and routing

| Implementation precedent | Application to Shift and Pear |
| --- | --- |
| [Lagoon deposit manager](../../eth_defi/erc_4626/vault_protocol/lagoon/deposit_redeem.py) | Use the request, ticket, status, finish and receipt-analysis interfaces for delayed deposits and exits. Shift uses custom contracts. Bind its verified calls in a protocol manager and reuse ERC-7540 logic only where its ABI and lifecycle match. |
| [Upshift redemption manager](../../eth_defi/erc_4626/vault_protocol/upshift/deposit_redeem.py) | Upshift chooses an immediate or queued request before signing. Establish whether Pear offers distinct calls or one call with a liquidity-dependent outcome. The pinned router sets its asynchronous flag before broadcast. If the mined outcome can differ, add receipt-based dispatch in the shared settlement path and test both outcomes on the same calldata before advertising support. Check for partial fills. Keep that route unsupported if the executor cannot represent both paid and outstanding amounts. |
| [Atoma redemption manager](../../eth_defi/erc_4626/vault_protocol/atoma/deposit_redeem.py) | Rebuild a mined request with the analysis-only builder, round-trip the ticket through the manager's serialiser and deserialiser, value it with `fetch_pending_redemption_value()` and use `fetch_completed_redemption_tx_hash()` for an externally paid exit. Bind payout evidence to the specific request, owner, token and amount. Handle `VaultRequestInvariantViolation` before its parent `VaultFlowUnavailable` so an attribution failure cannot become a retry. |

Exercise the public factory-to-router path in both directions. The pinned executor's `_get_contract_for_vault_function()` reads `vault.vault_contract`; Shift derives from `VaultBase` and exposes `shift_contract`. Update the executor resolver to support a manager-returned bound function from a VaultBase adapter that lacks the ERC-4626-specific attribute. Retain the existing resolution for ERC-4626 vaults and test both vault and helper calls. Preserve the order of `request.funcs` and the stored transaction roles and ordinals so a restart can distinguish the approval from the mined request.

Use the block-aware `fetch_minimum_deposit()` in denomination tokens and `fetch_minimum_redemption()` in shares where a verified getter exists. Expose account admission separately from `get_deposit_manager_capability()`. Exercise `check_deposit_whitelist(owner)` and the typed preflight failures before broadcast. If the change affects persisted capability or admission fields, add a numbered metadata refresh migration and verify the exported records for the affected deployments. [Protocol support contract](../../eth_defi/erc_4626/README-vault-protocol-support.md)

For each ticket state, assert both NAV and spendable cash. Value the outstanding entitlement once when cash has left or shares have been escrowed or burnt. Record when the exchange rate becomes binding, any minimum payout enforceable onchain, and which price changes the investor bears. Compare actual net token and share deltas with the settlement price and fee schedule. Preserve unknown fees where the evidence cannot isolate them.

Trace expiry, cancellation, rejection and refund wherever the contracts support them. Identify the authorised actor and gas payer, test recovery after restart and credit a refund only on receipt. Document the escalation path for a stuck request. For offchain oracle inputs, verify the production source, authentication requirements, signer and freshness checks and which checks the Guard or target enforces. Defer on temporary service failure. Record any unbounded price exposure for the admission decision.

## Estimate gas on the guarded route

The pinned executor budgets 500,000 gas for approval and 15,000,000 for vault interaction. These are transaction limits. Keep the existing manager contract of ordered bound functions in `request.funcs` and a declared spender from `get_deposit_approval_target()`. Estimate the final wrapped transaction in the executor's transaction builder using the real sender and value. The pinned router adds a separate approval when the request lacks a matching approval and uses the vault-interaction limit for approvals inside the request. Count the sequence actually built, including approval even when allowance already exists if the router emits it. Include deposit request or completion, immediate exit, queued request and owner-paid claim as applicable.

- Use state from the intended transaction sequence. On a fork, apply prerequisite approvals and requests before estimating the next step. For delayed fulfilment record a conditional estimate from a representative claimable state, then estimate again when the live ticket becomes claimable. Label keeper-paid steps separately.
- Record chain, block, vault, action, amount, payer, raw gas units, buffered limit, observed receipt gas and effective price. For these routes, pass the buffered estimate as the signing limit in place of the fixed default. Test the headroom rule against the applicable transaction cap. Surface a revert, unavailable estimate or limit above the cap to routing before signing. Preserve existing behaviour for unrelated managers.
- Quote the native-token cost using the chain's fee estimate and account for rollup data fees according to the provider's fee breakdown, avoiding double counting. On live HyperEVM use the sender's intended block type with [estimate_gas_price()](../../eth_defi/gas.py). Anvil has one fee market. Check the applicable gas cap for that sender's block type on each Pear step before signing. Flag a required change of fee market as an operational prerequisite. On Arbitrum identify the L1 posting component already included in the estimate and receipt gas. On Base include separately charged data fees when reconciling total cost. Publish per-step gas and a total by immediate or queued route with the payer and fee assumptions. Distinguish forecast cost from what the receipt charged.

## Verification and release

- Add focused adapter and executor tests for both Shift deposit legs, timelock and batch settlement, both Pear exit outcomes, insufficient allowance, floors, stale oracle data, unavailable actions, fee deductions and recovery after restart. Assert exact token and share deltas, owner, ticket state and spendable cash. Include two outstanding requests where the protocol permits them.
- First prove library support through `SimpleVaultV0.performCall()` and `GuardV0` with an asset manager distinct from governance. Follow the [cSigma synchronous test](../../tests/guard/test_guard_simple_vault_csigma.py), [Lagoon request/settle/claim test](../../tests/guard/test_guard_simple_vault_lagoon.py) and [T3tris Safe-module coverage](../../tests/guard/test_guard_simple_vault_t3tris.py). Configure any new delegated policy in the existing `setup_guard()` path and resolve required policies before broadcasting configuration. Test owner, controller, recipient and approval-spender substitutions for the actual ABI. Regenerate changed Guard and Safe artefacts with `make guard safe-integration`.
- Use `force_settle(ticket)` for a supported asynchronous fork driver. If external settlement cannot be advanced safely, publish `supports_anvil_settlement=False` with its reason and use a protocol-shaped fixture for receipt and claim tests. Record which phases ran on a fork. Keep the generated deposit probe separate from full lifecycle evidence.
- Use the shared Anvil fork pool at documented blocks. For each of the four identities with a complete candidate route, rehearse through ECO's deployed Safe and Guard on forks using the candidate executor image. If any possible Pear exit outcome cannot be accounted for, keep Agent Pear historical and record that blocker. Check exact spender, selector, target, owner and receiver restrictions, including rejection of an unapproved vault and redirected proceeds. Record any missing Guard policy as a separate deployment prerequisite. If governance changes are needed, rehearse the proposed calldata separately and repeat the check against the deployed policy before admission. Preserve the Safe's actual allow-list state. A privileged keeper fixture may advance protocol state on the fork only if its role and the equivalent production settlement evidence are documented.
- Identify external state a fork cannot advance, including HyperCore liquidity or offchain batch execution where applicable. For those legs require attributable production request and payout evidence on the same deployment alongside the guarded fork rehearsal. If either is missing, keep the candidate historical pending a separately authorised, capped live rehearsal with a documented amount, owner and recovery procedure.
- Compare each guarded estimate with receipt gas on the same state and capture separate evidence for approval required or already granted, immediate or delayed settlement, estimation failure and cap handling. Verify the fee-price selection separately from HyperEVM fork gas measurements.
- Land library support and its API documentation first, then pin it in trade-executor, land the required routing and gas changes and test the full cycle on the candidate image. Roll out the tested image with new admissions disabled and repeat the rehearsal with the exact image revision and deployed permissions before enabling a candidate. Record the deployed image revision, addresses, block numbers, transaction evidence, gas table and upstream PRs against issue 35. Enable each candidate only after its custody, fees, round trip and permissions are evidenced under the [ECO live-execution checklist](https://github.com/tradingstrategy-ai/vault-notebooks/issues/34). Retain historical-only status for unresolved candidates and preserve the frozen notebook replay.

## Implementation evidence

The Shift manager binds the verified direct contracts. The live reads below
use USDC for entry and payout. Shares and outstanding requests belong to the
calling custody contract. The vault spends the approved USDC allowance and
sends the deposit to its configured executor. The executor funds the later
withdrawal batch. The TVL feed approves the deposit onchain, and the customer
supplies no oracle payload to either investor call. The initial intent moves
no cash. The 40-second window at these blocks requires the executor to
observe approval and submit the funded leg promptly. An expired intent
requires no token refund.

| Candidate | Observed block | Minimum deposit, USDC | Withdrawal lock | Deposit expiry | Paused or restricted |
| --- | ---: | ---: | --- | --- | --- |
| extUSD | 67442830 | 150 | 7 days | 40 seconds | Open |
| ltPARA | 67442832 | 10 | 7 days | 40 seconds | Open, with an expired price quote |
| ltLLP | 531225865 | 100 | 4 days | 40 seconds | Open |

The Base extUSD test uses canonical block 49030926 and proves the custody
requests, ticket round trips, wrapped gas estimates and exact position
changes. It drives the oracle callback with the last historical publication
and funds a shortfall for the external batch on Anvil. Live oracle turnaround,
funding and configured ECO permissions still require evidence. The guarded
gas helper consumes the actual wrapped unsigned transaction and a
sender-specific cap. The existing vault fee estimator prices native execution
and rollup posting.

The extUSD rehearsal deposited 150 USDC and redeemed 149.999960 USDC.
These are the custody gas observations on the Base fork. The limit includes
20% headroom. The operator transactions and Base posting fees are outside
these gas-unit totals.

| Custody call | Estimate | Buffered limit | Receipt gas |
| --- | ---: | ---: | ---: |
| Approve USDC | 80,122 | 96,147 | 79,357 |
| Request deposit | 89,533 | 107,440 | 83,997 |
| Deposit | 178,951 | 214,742 | 148,024 |
| Request withdrawal | 172,735 | 207,282 | 161,107 |
| Claim withdrawal | 160,874 | 193,049 | 135,024 |

At Arbitrum block 531228121 the [deployed ECO module](https://arbiscan.io/address/0x0b2A3996102AD318b1B9d0877ae9711De7382980)
reported GuardV0 version 7 with Safe `0x79836398110da85D0459199B4699d353e14dCC77`.
All four ltLLP call sites returned false. The Shift policy requires version 8
and a rehearsal with the updated module.


Agent Pear has an unverified proxy and unverified implementation at
`0x190e7556039eb3746a6bbb4055bfad2d51425b69`. Both Sourcify and Etherscan lacked
a verified transaction ABI for both addresses. At HyperEVM block 53296181,
the existing read adapter reported 0% entry and withdrawal rates, a 0.001 USDC
withdrawal fee floor and a 20% fee on realised gains. Pear entry and exit automation
remain disabled. [Proxy verification](https://hyperevmscan.io/address/0x65c9f4665c7d9ce96f53aafc67796dcad46f4096#code) · [Implementation verification](https://hyperevmscan.io/address/0x190e7556039eb3746a6bbb4055bfad2d51425b69#code)

The executor still needs short-window Shift approval handling and accounting
for unfunded intents. The library exposes the manager for explicit callers.
The public automated capability remains disabled until the executor lifecycle
and ECO rehearsal are complete.

The follow-up review aligned Shift's registration with the linked-validator
requirement, moved account membership into the vault accessor and kept
open-batch cancellation with custody governance. The Base fork exercises
deposit attribution within and across blocks sharing a timestamp. The Base
ltPARA and Arbitrum ltLLP fork tests verify their deposit mapping layouts.

After merge, run migration 128 on the scanner image built from the merged
commit. Follow the [migration runbook](../../.claude/docs/migration-scripts.md#production-runbook)
to stop writers and preview the changes. The migration refreshes the published
allow-list notes for the three reviewed deployments and needs no price backfill.
