# Lighter Core pool execution and satellite deployment

The [existing guard integration](../eth_defi/lighter/README-lighter-guard.md) restricts Ethereum custody calls to native USDC and the Safe recipient. Pool mint/burn and secure-withdrawal requests use the strategy's Lighter API key. Dynamic pool selection is a software policy; the Ethereum guard cannot enforce it. The strategy key therefore retains broader Lighter trading authority, as described in [Lighter's API-key documentation](https://apidocs.lighter.xyz/docs/api-keys).

## Deployment

Pass `LagoonLighterActivation()` as `lighter_activation` to `deploy_multichain_lagoon_vault()`. Its default hub is `hyperliquid`, satellite is `ethereum`, bridge fee ceiling is 0.01 USDC and API-key slot is 4. The deployer must have 20 native USDC on the hub before any worker starts, plus gas on every chain. Native-balance preflight rejects empty wallets; it does not estimate the full deployment gas bill. Keep enough gas for the later relay, activation and owner transactions as well as contract deployment. Configure native USDC explicitly (`any_asset=False`), CCTP destinations and Lighter's canonical Ethereum deployment. Each satellite needs a CCTP route to the hub and the hub needs a route to each satellite. Direct routes between satellites are optional. Other chain configurations retain their Hypercore and ERC-4626 permissions.

The single-chain helper subscribes and deposits 1 USDC to activate the Lighter account. The multichain coordinator starts with a 20-USDC hub subscription and bridges the activation deposit to Ethereum.

The opt-in coordinator keeps each worker's wallet/nonce state, joins all contract deployments, subscribes the accounted bootstrap capital, bridges 1 USDC plus the fee allowance to Ethereum, waits for receipt (including a message already relayed by a third party), activates Lighter and verifies the backed-up key. It then finalises Safe owners and reads back every owner set and threshold. The existing helper retains the deployer. A failed activation prevents owner finalisation; partial finalisation is visible in the protected report.

The manual example uses the deployer as sole owner and asset manager, following the earlier multichain tutorial. After loading credentials and selected RPCs from a private environment:

```shell
PREFLIGHT_ONLY=true poetry run python scripts/lagoon/deploy-lagoon-lighter-multichain.py
poetry run python scripts/lagoon/deploy-lagoon-lighter-multichain.py
```

Scripts require environment inputs only for values that cannot safely be defaulted or inferred: credentials, user RPCs and deliberately selected financial targets. Amounts, fees, chain selections, timeouts, report paths and logging use sane defaults with optional overrides. Only the deployer key and selected RPCs are required for deployment. `CHAINS=base,hyperliquid,ethereum` selects a Base hub to exercise Fast Transfer. HyperEVM uses its already-fast standard finality; this follows [Circle's source-chain support](https://developers.circle.com/cctp/concepts/supported-chains-and-domains). Fresh quotes and Fast Transfer allowance are checked before funds move and before burn. A quote exceeding the configured ceiling aborts; the helper never raises the ceiling or silently selects a slower route.

## Pool execution

`eth_defi.lighter.execution` exposes strict account and investor-holding reads, current pool observations, sizing, signing, submission and receipt reconciliation. Use the pinned optional SDK installation instructions in `scripts/lagoon/lagoon-lighter-trade-example.py`. Inject its synchronous signer methods into `LighterPoolExecutor`; the library adds no mandatory SDK dependency or signing cryptography.

Use one submitting process and executor per account/API-key pair. Supply a durable `persist(operation)` callback. `prepare_pool_deposit()` and `prepare_pool_redemption()` fetch current data, validate capacity/holdings and save the signed hash, payload and nonce before submission. `submit()` retries identical signed bytes only after an explicit HTTP 405 or 429 rate limit and within the submission deadline. An accepted transaction moves to `submitted`. Call `reconcile()` for execution confirmation and verify actual holdings with `wait_for_pool_shares()`. An uncertain submission blocks subsequent preparation. After restart, load `LighterOperation.from_dict()` and reconcile the original hash before doing anything else.

Share amounts are raw integers passed directly to `sign_mint_shares` and `sign_burn_shares`. Current monetary sizing divides pool equity by raw share supply; it never uses USDC decimals or daily chart prices for shares. Operator fees are estimated separately on positive investor profit. The API reports both operator fees and minimum operator share rates in percentage points; the execution model converts both to decimal fractions. Signed share transactions have no enforceable USDC slippage field, so estimates are not atomic spending or redemption guarantees. Public-pool capacity and LLP cooldown/staking constraints follow [Lighter's pool rules](https://docs.lighter.xyz/trading/public-pools). LLP entry reads authenticated `accountLimits`; automatic LIT staking is excluded.

Missing required equity or holdings fields raise an error on this execution path. Historical readers retain their existing permissive behaviour. Keep account equity and pool holdings valuations separate until real mint/burn observations establish whether equity includes pool shares.

## Ethereum priority request contract upgrade

From Ethereum block 26,370,475, send onchain withdrawal requests and API-key
registrations to L1CoreMessaging. ZkLighter still accepts deposits and claims
and serves the pending balance. Check the [upgrade announcement](https://t.me/s/lighter_api_updates)
and the [contract addresses](../eth_defi/lighter/README-lighter-guard.md#lighter-l1-contracts-on-ethereum-mainnet).

Fresh deployments install the updated guard permissions automatically. For an
existing standalone guard or trading module, prepare the governance Safe call
with the Ethereum RPC supplied in `JSON_RPC_ETHEREUM`:

```shell
PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" \
  GUARD_ADDRESS=0xYourGuardOrModule SAFE_ADDRESS=0xYourGovernanceSafe \
  poetry run python scripts/lighter/prepare-lighter-guard-upgrade.py
```

Run from the checkout under test. The script pins a local Anvil fork and
checks the guard's owner and withdrawal permissions. It prints a payload for
the old-only policy after simulating the atomic update as the guard owner. It
reports a verified new-only policy as already migrated. If both targets have
the same permission, review the guard policy manually. Safe signatures and
the Safe's own transaction guard are checked during real execution.

In Safe Transaction Builder on Ethereum, select the governance Safe, choose
custom data, and enter the printed `to` and `data` with zero ETH and operation
`CALL`. [Verify the Safe transaction fields](https://help.safe.global/articles/2485383995-how-to-perform-basic-transactions-checks-on-safewallet),
including the printed nonce. Review the decoded operations, fork block and
preserved permissions. Before the final signature, rerun the script and
compare the nonce and calldata with the proposed transaction. Rebuild the
proposal if either has changed. After the owners execute the call, check that
the guard allows withdrawal requests only on L1CoreMessaging and that the
existing custody and USDC permissions are preserved.

## Secure withdrawal

After confirmed pool redemption, wait for available collateral. `prepare_secure_withdrawal()` validates the available monetary amount and signs the secure USDC request. Submit/reconcile it separately. Fetch authenticated withdrawal history and identify the matching history ID from execution evidence; do not select a withdrawal merely because its amount or timestamp looks similar. `wait_for_claimable_withdrawal()` uses the exact ID, bounded logged polling and a refreshable read-only token callback. Claim the returned actual `amount` through `claim_usdc_to_lagoon_safe_from_lighter()`; fees/precision may make it differ from the request.

Lighter's relayer can claim a withdrawal before we do, so a history row may go to `completed` without being seen as `claimable`, and our claim can revert. See [the guard guide](../eth_defi/lighter/README-lighter-guard.md#lighters-relayer-may-claim-for-you).

`request_usdc_withdrawal_from_lighter_account()` sends a guarded L1 recovery request to L1CoreMessaging. After settlement, `fetch_lighter_pending_balance()` reads the amount claimable on ZkLighter. Neither route uses fast withdrawals, which require an L1 EOA key unavailable to a Safe. The delay estimate is dynamic, as described in [Lighter's withdrawal documentation](https://apidocs.lighter.xyz/docs/deposits-transfers-and-withdrawals).

## Protected progress and manual recovery

The coordinator creates an exclusive mode-0600 JSONL report before deployment. The generated API key is saved there before registration. Default JSON serialisation of deployment results omits private keys; explicit secret export must remain protected. Reports also contain completed chain addresses, initial worker nonces, signed bridge/deposit/registration hashes and confirmed funding. A partial contract deployment can require recovering additional addresses from transaction logs using those initial nonces. Signed Ethereum transactions for bridge/deposit/key registration are recorded before broadcast.

On interruption, read the last stage and reconcile receipts. Relay an already-burned CCTP message; do not burn again. Confirm an existing Lighter deposit or key before any further action. Finish owner setup using each Safe's current threshold. There is no automatic rollback or replay. No further Lagoon settlement is performed after the initial subscription until downstream multichain NAV is ready.

## Trade-executor hand-off

- Route `lighter-pool-<index>` through the Ethereum satellite, preserving API deployment identity, custody chain 1, signing chain 304 and synthetic dataset chain 9998 separately.
- Load the API private key from protected configuration and persist operation records in existing strategy state.
- Treat bridging, pool transactions and withdrawals as separate executions. Reconcile each original operation after a restart.
- Include satellite USDC, Lighter assets and unsettled receivables once in global Lagoon NAV. Remove a bridge receivable when its destination receipt is counted. Expose account equity and pool values separately until their inclusion relationship is verified.
- Keep Hypercore and ERC-4626 routing independent. Universe construction, routing and portfolio-state changes belong to trade-executor.

For bootstrap with no pool exposure, conservation is `subscription = all Safe USDC + Lighter collateral + net unsettled receivables + actual fees`, within the existing API rounding tolerance. `reconcile_bootstrap()` checks this equality and rejects missing values or double counting. This is not an aggregate trading NAV implementation.

## Protocol assumptions to verify

A funded mainnet pool round trip on 2026-11-03 (5.999515 USDC, pmalt, account 766589) showed that `entry_timestamp` is in Unix milliseconds and that withdrawal history ends with an empty page repeating an end cursor; the secure withdrawal took 44 minutes. Before production use, confirm fee estimates and the supported transaction-status mapping on a profitable exit. LLP sizing currently treats `accountLimits.max_llp_amount` as a total monetary allocation cap and subtracts current holdings; confirm that interpretation and any percentage limit against a funded account. Unknown transaction statuses retain the original pending operation and never authorise a replay. These checks are not replaced by fixture-only tests.

The manual round trip uses `systemConfig.liquidity_pool_cooldown_period` as a conservative wait before burning shares in any pool. The shared redemption helper checks that cooldown for LLP holdings. Live enforcement for other pools is still an open question. The earlier pmalt run established the withdrawal timing and left the minimum holding time open.

## Real lifecycle verification

Run from the checkout under test. Set `PYTHONPATH` to that checkout so the shared Poetry environment imports its code.

```shell
PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" poetry run python scripts/lagoon/lagoon-lighter-pool-roundtrip.py
```

Supply the protected deployment report, selected pool index, Ethereum RPC and claim wallet through the private environment described in the script. Use an idle Safe-owned Lighter account with at least 10 USDC of accounted collateral by default. The script confirms the minted shares, waits for the configured cooldown, burns the shares and requests a withdrawal of all available collateral, including any unused bootstrap collateral. It waits for the withdrawal to settle and claims it to the Safe when a manual claim is needed.

The script requires exclusive use of the account. It scans every page of withdrawal history, rejects existing pending withdrawals and tracks exactly one new secure USDC withdrawal by its history ID. The history does not expose a transaction hash, so shared accounts need stronger evidence to identify a withdrawal. The protected report records equity, holdings and transaction evidence at each stage.

On 2026-12-25, the sequencer rejected an immediate pmalt burn with code 21234. The rerun waited for the five minutes reported by system configuration and minted and burned 15,870 raw shares. The secure withdrawal returned 11.002436 USDC to the Safe in about 21 minutes. Redeeming the Lagoon shares refunded 20.001921 USDC to the test wallet from a 20 USDC subscription. The test Safe retained 0.000515 USDC backing fee shares. A guarded L1CoreMessaging withdrawal also succeeded in an Ethereum `eth_call`.

For read-only provider decoding, run `source .local-test.env && poetry run pytest tests/lighter/test_execution_live.py -q`. A fork can exercise guarded Ethereum calls. Lighter sequencer execution requires a live run. The funded result covers an Ethereum-only vault. Production readiness still requires a funded multichain deployment, CCTP relay verification and demonstrated aggregate NAV conservation.
