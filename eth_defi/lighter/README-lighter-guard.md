# Lighter guard integration architecture

Security architecture for depositing into and withdrawing from
[Lighter](https://lighter.xyz) (a non-custodial perpetuals and spot DEX
built as a zk-rollup on Ethereum L1) through an asset-managed Gnosis **Safe**
controlled by `TradingStrategyModuleV0` / `GuardV0`.

This document describes how the onchain guard whitelisting works. It mirrors
the GMX (`eth_defi/gmx/README-GMX-Lagoon.md`) and Hypercore
(`docs/README-Hypercore-guard.md`) guard integrations.

> Deployment scope: this guard integration supports only the original
> **Ethereum-settled Lighter deployment** and its USDC `ZkLighter` custody
> contract. The Robinhood work currently covers native-pool discovery,
> metrics and export only. Do not use `LighterDeployment.create_ethereum()`,
> the whitelisting helpers or public-key helpers for
> Robinhood. Robinhood documents USDG deposits into a Lighter Relayer smart
> contract on Robinhood Chain (chain id 4663), but this repository has not
> configured or verified that contract's address and ABI for guard use.
>
> Guard scope: **deposit / withdraw only** (the onchain L1 custody flow).
> Lighter account creation happens when the Safe receives its first credited
> deposit. On-book trading (`createOrder`) is signed with the Lighter API key,
> and trading-key rotation (`changePubKey`) is a Safe-owner setup action outside
> the asset-manager guard.
>
> Pool ``mint_shares`` / ``burn_shares`` and API secure-withdrawal requests also
> bypass the Ethereum guard. A compromised strategy API key can cause losses
> through trading and pool investment. The guard restricts the L1 custody route;
> it does not enforce pool selection or protect the Lighter account's value.

## Why a Safe can use Lighter

Lighter holds all user funds in an L1 smart contract (`ZkLighter`) and keys
accounts by the **Ethereum address** that controls them. That address can be a
smart-contract wallet, so a Safe multisig can custody funds on Lighter:

- **Deposits / withdrawals** are ordinary L1 contract calls the Safe can make
  through the module.
- **Account creation** is deposit-driven: crediting the Safe address on Lighter
  creates a master account index after the deposit is processed. The day-to-day
  L2 trading key is delegated separately; its on-L1 rotation (`changePubKey`)
  is out of scope for this guard whitelist.
- **Funds stay in the L1 contract** until withdrawn with a valid zk-proof +
  the controlling address, so withdrawals remain Safe-gated.

## Architecture

```
Asset Manager ──▶ TradingStrategyModuleV0 (GuardV0) ──▶ Gnosis Safe (vault funds)
                          │ validateCall()
                          ▼
                  LighterLib.validateCall()  (external lib, DELEGATECALL)
                          │
                          ▼
                  ZkLighter (deposit and claim), L1CoreMessaging (withdrawal requests)
```

- **`GuardV0Base.sol`** holds the generic call-site / token / receiver allow
  lists and the `validateCall()` dispatch. `whitelistLighter()` registers the
  Lighter call sites, the USDC approval destination and the USDC token.
- **`LighterLib.sol`** is an external Forge library (same pattern as `GmxLib` /
  `HypercoreVaultLib`): diamond storage at `keccak256("eth_defi.lighter.v1")`,
  invoked via `DELEGATECALL` so its bytecode does not count against the guard's
  EIP-170 24 KB limit. It keeps protocol-specific allow-sets — allowed
  Lighter contracts and allowed asset indices (USDC) — in its own storage
  (analogous to `GmxLib`'s `allowedRouters` / `allowedMarkets`), and uses
  `IGuardChecks(address(this)).isAllowedReceiver(...)` callbacks for receiver
  checks, exactly like `GmxLib`.
- **Safe** is the fund holder and the only valid recipient of deposits/credits
  and withdrawals — enforced by the guard's `isAllowedReceiver` (set via
  `allowReceiver(safe)`).

## Lighter L1 contracts on Ethereum mainnet

See [Lighter's Environments page](https://docs.lighter.xyz/developers/getting-started/environments) for the published contract addresses and roles.

| Item | Value |
|------|-------|
| Custody proxy (`ZkLighter`) | `0x3b4d794a66304f130a4db8f2551b0070dfcf5ca7` |
| Implementation (`ZkLighter`) | `0xe16c893252616dd49913969f145e733b96a3e5a7` (`getTarget()` on 2026-10-26; earlier `0x831ef69bab8af8b1037a4961b8d0674b124e7008`) |
| Priority request proxy (`L1CoreMessaging`) | `0x183ef7195d443a3dA7EC1d7003BaCa1ff490757D` |
| Chain | Ethereum mainnet (chain id 1) |
| Deposit asset | USDC (keyed by `uint16` asset index, see `USDC_ASSET_INDEX()`) |

Lighter keys deposits by **asset index**, not token address. Helpers on the
contract: `USDC_ASSET_INDEX()`, `tokenToAssetIndex(address)`,
`addressToAccountIndex(address)`, `getPendingBalance(address,uint16)`.

## Whitelisted activities

`setup_lighter_whitelisting()` configures both Lighter contracts through a
single guard multicall on current Ethereum. It registers both contracts in
the library, then removes the call sites and approval destination that are
unused after the upgrade. The canonical Ethereum configuration requires
block 26,370,475 or later. The Safe must also be an allowed receiver. For an
existing guard, follow the [Safe migration instructions](../../docs/README-lighter-core-execution.md#ethereum-priority-request-contract-upgrade).

| Selector | Function | Guard validation |
|----------|----------|------------------|
| `0x095ea7b3` | `approve(ZkLighter, amount)` on USDC | Approval destination whitelisted |
| `0x8a857083` | ZkLighter `deposit(address _to, uint16 _assetIndex, uint8, uint256)` | `isAllowedReceiver(_to)` (Safe) **and** `_assetIndex` ∈ allowed assets (USDC) |
| `0xd20191bd` | L1CoreMessaging `withdraw(uint48 _accountIndex, uint16 _assetIndex, uint8, uint64)` | `_assetIndex` ∈ allowed assets; moves balance to *pending* (no external recipient) |
| `0x2f25807e` | ZkLighter `withdrawPendingBalance(address _owner, uint16 _assetIndex, uint128)` | `isAllowedReceiver(_owner)` (Safe) **and** `_assetIndex` ∈ allowed assets |

`changePubKey(uint48,uint8,bytes)` (`0x17010c68`) is **not** whitelisted — it is
trading-key rotation and must be executed as an explicit Safe-owner setup
transaction, not by the asset-manager hot wallet.

## Fund-flow security model

The L1 custody whitelist restricts where an asset manager can send Safe funds.
Following the `GmxLib` pattern, receiver checks go through the guard's
`isAllowedReceiver` (set by `allowReceiver(safe)`); `LighterLib` adds an
`allowedAssetIndices` (USDC) check from its own storage. The fund-egress vectors
and their checks:

1. **`deposit(_to, _assetIndex, …)`** — `_to` is credited on Lighter. Without a
   check an attacker could credit *their own* account with the Safe's USDC.
   → `require(isAllowedReceiver(_to))` and `require(allowedAssetIndices[_assetIndex])`.
2. **`withdrawPendingBalance(_owner, _assetIndex, …)`** — `_owner` receives the
   released L1 funds. → same two checks on `_owner` and `_assetIndex`.
3. **`withdraw(_accountIndex, _assetIndex, …)`** — **not a fund-egress vector.**
   It only moves an account's balance into that account's *pending balance*; no
   tokens leave `ZkLighter` and there is no recipient parameter. The only L1
   egress is `withdrawPendingBalance` (item 2), receiver-checked to the Safe, so
   funds can only ever be claimed out to a whitelisted Safe. →
   `require(allowedAssetIndices[_assetIndex])` only. `_accountIndex` is not bound
   to the Safe (validateCall has no Safe address). The `L1CoreMessaging` contract
   binds the withdrawal to `msg.sender`, not the supplied `_accountIndex` —
   `withdraw()` sets `masterAccountIndex = validateAndGetAccountIndexFromAddress(msg.sender)`
   (reverting `AdditionalZkLighter_AccountIsNotRegistered()` for an unregistered
   caller). So a compromised asset manager cannot withdraw a foreign account
   through the guard — verified end-to-end by
   `tests/guard/test_guard_lighter_lagoon.py::test_guard_lighter_withdraw_account_index_bound_by_protocol`,
   which asserts the guard permits the call but the protocol reverts with that
   exact error. `approve` is bounded by the approval destination + USDC token.

**`anyAsset` joker.** When the guard runs in "allow all assets" mode
(`anyAsset == true`), the asset-index check is skipped — receiver checks still
run. Same semantics as `GmxLib.isAllowedMarket(market, anyAsset)`. An
`anyAsset` vault may deposit any Lighter asset to the Safe but still cannot
credit/withdraw to a non-Safe receiver. The guard passes its `anyAsset` state
into `LighterLib.validateCall(selector, target, callData, anyAsset)`.

## Deposit flow (one-time approval + deposit)

```
1. approve:  performCall(USDC, approve(ZkLighter, amount), 0)
2. deposit:  performCall(ZkLighter, deposit(safe, USDC_ASSET_INDEX, routeType, amount), 0)
```

Inner effect: the Safe approves USDC to `ZkLighter`, then `ZkLighter` pulls the
USDC and credits the Safe's Lighter account.

## Withdraw flow (request + claim)

```
1. request:  performCall(L1CoreMessaging, withdraw(accountIndex, USDC_ASSET_INDEX, routeType, amount), 0)
   ... wait for the zk-proof to settle on L1 ...
2. claim:    performCall(ZkLighter, withdrawPendingBalance(safe, USDC_ASSET_INDEX, amount), 0)
```

Funds are released onchain directly to the Safe address.

### Lighter's relayer may claim for you

`withdrawPendingBalance(owner, ...)` is permissionless and always pays `owner`.
Lighter runs a relayer that claims for many owners in one transaction, so step 2
may happen without us. On 2026-11-05 two mainnet withdrawals reached a Safe about
26 and 31 minutes after their requests, in relayer transactions, while another that
day waited for our claim. We don't know when the relayer chooses to act. Three
things follow:

- **The pending balance may never be seen.** Waiting for it alone can time out with
  the money already in the Safe.
- **Our claim can revert.** If the relayer goes first, `withdrawPendingBalance`
  reverts with `ZkLighter_InvalidWithdrawAmount`. That is not a lost withdrawal.
- **A withdrawal history row can go straight to `completed`.** It may never be seen
  as `claimable`.

The reliable evidence is the `WithdrawPending(owner, assetIndex, amount)` event,
which every claim emits. The Safe's USDC balance is not, because Lagoon settlement
moves it too. Record the pending balance and the block just before the request, then
use `wait_for_lighter_withdrawal()`, which returns `True` if the money has already
been paid and `False` if it is waiting for a claim. After a reverted claim, check
`is_lighter_withdrawal_paid()`. Supply `hypersync_api_key` to these helpers to
read indexed events with HyperSync and the unindexed tail with RPC. Missing
credentials, disabled use, unsupported chains, Anvil and indexer failures use
the existing chunked RPC reader. A failed or incomplete indexer stream is
discarded before a full-range RPC retry, so claims are never counted twice.
`use_hypersync=False` forces RPC; `hypersync_timeout` bounds the indexer attempt.
RPC errors still propagate rather than becoming a zero payout.

The event names the owner, not the withdrawal, so this assumes one withdrawal at a
time per owner. The executor runs them sequentially, but a sub-account trader
withdrawing with their own key at the same moment could be mistaken for ours.

### Secure withdrawal delay and Safe limitation

The secure-withdrawal delay is dynamic. Query
`eth_defi.lighter.api.fetch_lighter_withdrawal_delay()` immediately before
requesting a withdrawal to obtain Lighter's current value in seconds. It is an
operator estimate, not a settlement guarantee: a claim is valid only once the
matching `withdraw_history` entry reports `claimable`, and it can then still lose
the race with Lighter's relayer.

Lighter also offers a fast USDC withdrawal. It requires the L1 account's
Ethereum EOA private key. A Lagoon owner is a Safe contract, not an EOA, and
has no private key; therefore the guarded Safe flow supports secure withdrawal
and its later `withdrawPendingBalance` claim only. Do not replace this flow
with a deployer or asset-manager key: that key does not own the Lighter
account and would break Safe custody.

## Account valuation (off-chain)

Ethereum Lighter account NAV is read off-chain from the public account API, not
through the guard. Use
`eth_defi.lighter.valuation.fetch_lighter_total_equity()` with the Safe's
Lighter account index and an explicit `LighterSession` to fetch
`LighterEquity`. This section's Safe and USDC flow uses an Ethereum session;
reading another deployment through its session does not configure its custody
contracts or Guard support.

`LighterEquity.get_total()` returns Lighter's canonical `total_asset_value`
field in USDC. The helper also exposes collateral, unrealised PnL, available
balance and margin requirements so downstream systems, such as trade-executor,
can report account state and size withdrawals without duplicating Lighter API
parsing.

The minimal deployment check is
`scripts/lagoon/lagoon-lighter-example.py`. The API-key trading tutorial is
`scripts/lagoon/lagoon-lighter-trade-example.py`: it deploys and activates a
Lagoon vault, adds enough accounted collateral for a conservative small ETH
position, opens and closes an ETH-USD long using the deployment-created API
key, and then reads account NAV. It conservatively sizes the IOC order using
the base and quote minimum fields, although Lighter documents those fields as
maker-order constraints. The trading tutorial uses the official Lighter SDK
for order signing and nonce management. The SDK is intentionally not an
``eth-defi`` dependency. Follow the pinned, reproducible installation commands
in the tutorial module docstring. Its Git revision, dependency workaround and
compatibility warning are kept there as the single source of truth.

For the multichain deployment check, use
[`scripts/lagoon/deploy-lagoon-lighter-multichain.py`](../../scripts/lagoon/deploy-lagoon-lighter-multichain.py).
It checks the deployer's 20-USDC hub balance before deployment, deploys all
contracts, then subscribes on the hub, bridges to the Ethereum satellite and
activates its Lighter account. The default hub is HyperEVM; a Base or Arbitrum
hub exercises CCTP Fast Transfer. The fee ceiling defaults to 0.01 USDC; start
with `PREFLIGHT_ONLY=true` for read-only checks. The module docstring lists
the remaining environment variables and exact commands. The protected JSONL
report contains the generated API private key and partial progress for manual
recovery. This rehearsal keeps the deployer as sole Safe owner; it does not
exercise pool mint/burn/withdrawal or production ownership handover.

The guard still only authorises the L1 custody calls described above;
valuation and trading are off-chain reads and signatures.

Authenticated SDK reads should use
`eth_defi.lighter.sdk.LighterAuthTokenManager`: provide a callback around the
SDK's `create_auth_token_with_expiry()` method and pass the resulting token to
the read operation. The manager refreshes tokens before expiry and retries one
HTTP 401 without logging token or SDK error contents. Keep withdrawal and order
submission outside the retry wrapper unless the operation is known to be safe
to replay.

## Account creation (deposit-driven — not a guard call)

### Lagoon bootstrap reserve

A Lighter-enabled Lagoon deployment subscribes an initial 1 USDC through the
normal Lagoon lifecycle, then transfers it from the Safe to Lighter for
account activation. This is the minimum direct Ethereum deposit, so the Safe
holds no USDC after deployment; add operating capital with a normal Lagoon
subscription.

The settlement budget applies equally to every automated Lagoon settlement,
including the initial subscription. With a 5,000-USDC budget, the bootstrap
subscription and a following 20-USDC investor settlement use 21 USDC together.
Account activation remains an ordinary direct Safe transfer.

Lighter's
[Create accounts programmatically](https://apidocs.lighter.xyz/docs/create-accounts-programmatically)
documentation says an account can be created by depositing assets to Lighter.
After mainnet crediting completes, a master account index is generated for the
credited L1 address; the index can be checked through `addressToAccountIndex`,
`account` or `accountsByL1Address`. For a Lagoon vault, the credited L1 address
is the Safe, so the Safe becomes the account owner. No separate guard call is
involved.

Day-to-day trading is then done off-chain via a delegated L2 trading key. On
L1, that key is rotated with `changePubKey` — which is **out of scope** for
this guard whitelist. Do not confuse `changePubKey` (trading-key rotation) with
account creation.

## Creating an API key for the vault (changePubKey)

Day-to-day trading uses an off-chain L2 API key. Creating one is two steps:

1. **Generate** the API keypair off-chain with
   `generate_lighter_api_key` (no L1 key needed). Use indices 4–254 for
   automated keys: Lighter's dedicated
   [API keys](https://apidocs.lighter.xyz/docs/api-keys) page reserves
   `{0,1,2,3}` for desktop and mobile interfaces. This integration follows
   that dedicated page instead of the conflicting 2–254 range currently shown
   on Lighter's introductory page.
2. **Register** its public key on L1 via
   `L1CoreMessaging.changePubKey(accountIndex, apiKeyIndex, pubKey)` — for a Safe this
   is a **Safe transaction** (Lighter recommends the onchain ChangePubKey for
   multisigs). `changePubKey` binds to `msg.sender`'s registered account
   (`masterAccountIndex = validateAndGetAccountIndexFromAddress(msg.sender)`), so
   the Safe must already be a registered Lighter account.

This is a **privileged governance/setup action by the Safe owners** — it is
deliberately **not** in the asset-manager guard whitelist, so it goes directly
through the Safe, not the module's restricted `performCall`. The CLI
`scripts/lighter/lagoon-lighter-change-pubkey.py` **prints the transaction**
(To / value / Data + ABI) to paste into the Safe{Wallet} **Transaction
Builder**, where the owners co-sign. The `eth_defi.lighter.pubkey` helpers
(`validate_lighter_pubkey`, `encode_change_pubkey`,
`build_change_pubkey_safe_tx`, and `execute_change_pubkey` for a single-owner
Safe) back it.

## Sub-accounts

### Limits

Limits for Lighter on Ethereum, from the
[account types page](https://docs.lighter.xyz/developers/reference/account-types.md)
and
[Lighter's frontend](https://github.com/elliottech/lighter-ts/blob/main/src/utils/getMaxSubAccountCount.ts),
read on 2026-11-05:

| Tier | Sub-accounts |
|------|--------------|
| Standard, the default | 4 |
| Plus | 16 |
| Premium and Advanced | 64 |

- Sub-accounts and public pools both count towards the limit. The master does not.
  Only the frontend states this, in a comment saying it mirrors the backend config.
- Sub-accounts share the tier of the owner's L1 address.
- Lighter documents no way to delete a sub-account, so assume a slot stays used.
- Creation is limited to 2 `L2CreateSubAccount` requests per minute per L1 address,
  and a rejected request counts too.
- Lighter on Robinhood Chain has different limits.

**A master holding no funds was refused with slots free.** Lighter returned
`21129 too many sub accounts` for a third sub-account, and doesn't document this.
Measured on one Safe-owned Standard master on 2026-11-05, with empty sub-accounts:

| Master balance | Existing sub-accounts | Result |
|----------------|-----------------------|--------|
| 0 USDC | 2 | `21129` |
| 10 USDC | 2 | Accepted |
| 1 USDC | 3 | Accepted |
| 1 USDC | 4 | `21129` |

So `21129` can mean the account is full or that the master holds no funds. The
sub-accounts themselves need no funds or API keys. Three things were not measured:
the smallest balance that works, whether an empty master can create any sub-account,
and whether this applies to every owner type. A Lagoon deployment keeps its
activation deposit on the master while it creates sub-accounts, so it isn't affected.
Fund the master before adding a sub-account later.

### Creating and funding

A Safe-owned master account can own sub-accounts, each with its own
balances, positions and API-key slots. This lets one vault give each external
trading strategy its own isolated account and key. No guard change is needed.
The number of sub-accounts depends on the master account's
[account type](https://docs.lighter.xyz/developers/reference/account-types.md).

| Step | Mechanism | Signer |
|------|-----------|--------|
| Create a sub-account | L2 `CreateSubAccount` (`tx_type = 9`) | Master API key |
| Register its API key | L1 `changePubKey(subAccountIndex, apiKeyIndex, pubKey)` from the Safe | Safe owners |
| Fund it | L1 `deposit` to the Safe's master, then L2 `Transfer` master to sub-account | Asset manager, then master API key |
| Drain it to the Safe | L1 `withdraw(subAccountIndex, ...)` through the guard, then `withdrawPendingBalance` | Asset manager only |

The verified `L1CoreMessaging` source sends `changePubKey` and `withdraw` requests with
`masterAccountIndex = validateAndGetAccountIndexFromAddress(msg.sender)` and
only range-checks the supplied account index. The sequencer accepts the
request when the index is the caller's master or one of its sub-accounts.
The proceeds of every account's withdrawal join one pending balance keyed by
the master, which the existing receiver-checked claim releases to the Safe.
An L1 deposit always credits the master; a sub-account is funded by an L2
transfer afterwards.

The L1 `withdraw` path needs no API key, so the vault can drain a
sub-account whose key is held only by the external trader. It goes through
the same secure-withdrawal delay as an API-key withdrawal.

Before the contract split, this flow was verified on Ethereum mainnet on 2026-10-26 with a full multi-sub-account
run: sub-account creation, sub-account `changePubKey`, a master to
sub-account transfer, the key-free L1 `withdraw(subAccountIndex)`, a master
secure withdrawal and a full Lagoon redemption all succeeded. Observations
from that run:

- Lighter charged 0 USDC for same-owner transfers (master to sub-account and
  between sub-accounts). The authenticated `transferFeeInfo` endpoint quotes
  0 USDC for a same-owner destination and 1 USDC to a different owner; the
  public unauthenticated endpoint quotes 1 USDC regardless, so always read
  the fee with the source account's auth token.
- [Minimums](https://apidocs.lighter.xyz/docs/deposits-transfers-and-withdrawals):
  1 USDC for a transfer, a secure withdrawal and a direct Ethereum deposit;
  4 USDC for a fast withdrawal, which a Safe cannot use.
- The L1 `withdraw` from a sub-account became claimable after about 29
  minutes.

Helpers:

- `eth_defi.lighter.api.fetch_lighter_accounts()` and
  `eth_defi.lighter.valuation.fetch_lighter_accounts_equity()` read the
  account tree and one consistent equity snapshot for the Safe
- `eth_defi.lighter.sub_account.create_lighter_sub_accounts()` creates
  sub-accounts with the master key
- `eth_defi.lighter.transfer` quotes, submits and confirms same-owner
  transfers
- `eth_defi.lighter.lagoon.request_usdc_withdrawal_from_lighter_account()`
  and `wait_for_lighter_withdrawal()` run the key-free withdrawal
- `deploy_automated_lagoon_vault(..., lighter_sub_account_count=N)` creates
  and keys N sub-accounts during activation; the sub-account private keys are
  never written to deployment reports, see
  `LighterSubAccountSetup.as_handover_dict()`
- `scripts/lighter/lagoon-lighter-create-subaccounts.py` creates
  sub-accounts for an existing deployment
- `eth_defi.safe.sweep.sweep_safe_to_owner()` returns the remaining assets of
  a single-owner test Safe to its owner after the final redemption

Sub-account creation and transfers sign L2 transactions with the official
Lighter SDK, which stays an optional dependency imported on use. Its
`SignerClient` opens an `aiohttp` session when constructed, so create it
inside a running asyncio event loop
(`eth_defi.lighter.sdk.create_lighter_signer_client()`).

Lighter allows 2 `L2CreateSubAccount` requests per minute per L1 address, so
sub-account creation waits for the limit rather than failing. Four sub-accounts
take at least a minute. A mainnet deployment stopped on the third creation on
2026-11-04, before this backoff existed. The function is still not idempotent,
so check `fetch_lighter_accounts()` before retrying after a failure.

The deployment returns the generated master and sub-account API private keys in
its result object, and the caller writes them out after the whole deployment
returns. Pass `lighter_api_key_callback` to save each key before it is registered.
Without it, a failure after Lighter activation loses the generated keys; recover
by registering new keys with a Safe-owner `changePubKey`.

On an Anvil fork, `eth_defi.lighter.testing.credit_lighter_pending_balance_on_anvil()`
forges the proof-backed pending balance so the real claim can be exercised.

## API sessions and rate limits

Every Lighter API call needs exponential backoff, because
[Lighter's limits](https://docs.lighter.xyz/developers/reference/rate-limits.md)
are low and executors on one host share an IP budget. As read on 2026-11-05:

| Limit | Value |
|-------|-------|
| `L2CreateSubAccount`, `L2CreatePublicPool` | 2 requests per minute |
| `L2Withdraw` | 2 per minute and 3 per 2 hours, per L1 address |
| Standard accounts | 60 requests per rolling minute, per IP and L1 address |
| Firewall cooldown | 60 seconds, static |

Lighter answers with HTTP 429 or HTTP 405. It documents no `Retry-After` header, and
the 429 for the sub-account limit carried none on 2026-11-04. The sessions honour
the header if another layer sends one, within their deadlines.
Use the classes in `eth_defi/lighter/session.py`:

| Call | Use | Retried on |
|------|-----|------------|
| `requests` reads | `create_lighter_session()` | 405, 429, 500, 502, 503, 504 |
| SDK reads | `create_lighter_api_client()` or `create_lighter_signer_client()` | The same, plus connection, timeout and body-read errors |
| SDK `sendTx` | `create_lighter_signer_client()` | 405 and 429 only, for up to 30 seconds |
| Persisted pre-signed `sendTx` | `create_lighter_submission_session()` | 405 and 429 only, with no attempt after 15 seconds |
| Any other SDK mutation | `create_lighter_signer_client()` | Never |

A 5xx or a timeout on a transaction leaves its outcome unknown, so it is never
replayed. Rate-limit retries resend the same signed bytes, which keeps the nonce
and hash. Deadlines stay short for transactions because a signed transaction may
be sized from market data; only sub-account creation has a longer one.

Do not construct `SignerClient` or `ApiClient` directly. Do not pass
`api_key_index` to an SDK transaction method or call `check_client()`: both use the
native signer's own HTTP client, which has no backoff. The client holds one key,
so its nonce manager picks that key without being told.

## Operator setup (Python)

```python
from eth_defi.lighter.deployment import (
    LighterDeployment,
    setup_lighter_whitelisting,
)

setup_lighter_whitelisting(
    web3=web3,
    module=module,                      # TradingStrategyModuleV0 / GuardV0
    owner=safe_address,
    deployment=LighterDeployment.create_ethereum(),
    safe_address=safe_address,          # allowReceiver(safe)
)
```

`setup_lighter_whitelisting()` reads the USDC asset index from the ZkLighter
contract (`USDC_ASSET_INDEX()`) and calls `whitelistLighter(zkLighter, usdc,
usdcAssetIndex, notes)` + `allowReceiver(safe)` (preferably batched via
`multicall`). It lives in
`eth_defi/lighter/deployment.py` (the production module) and is also called by
the Lagoon vault deployment flow (`eth_defi/erc_4626/vault_protocol/lagoon/
deployment.py`) when a `lighter_deployment` is configured. The Anvil-fork
tests reuse the same function.

## Limitations (current scope)

- **Ethereum deployment only.** The configured `ZkLighter` proxy, USDC token,
  Safe whitelisting, API-key rotation and example flows all target Ethereum
  mainnet. The deployment-aware native-pool metrics pipeline does not make
  these custody helpers multi-chain.
- **USDC-only.** A single deposit asset (USDC) is whitelisted; its asset index
  is read from `ZkLighter.USDC_ASSET_INDEX()`. Additional assets are not
  supported yet — `whitelistLighter` takes one `assetIndex` per call (each call
  adds to `LighterLib.allowedAssetIndices`), and there is no multi-asset
  convenience helper or multicall batching like
  `setup_hypercore_whitelisting`.
- **Deposit / withdraw only.** On-book trading (`createOrder`) and trading-key
  rotation (`changePubKey`) are out of guard scope; trading happens off-chain
  via the Lighter L2 API. See
  `scripts/lagoon/lagoon-lighter-trade-example.py` for the deployment and
  API-key trade flow. The off-chain trading steps cannot be simulated on an
  Ethereum fork.

## Deployment note (library linking)

`LighterLib` is an external library: it must be **deployed and linked** into the
guard/module at deployment time, exactly like `GmxLib` and `HypercoreVaultLib`
(passed via `deploy_contract(..., libraries={"LighterLib": <addr>, ...})`).

## Manual test recipe

On an Anvil **Ethereum mainnet fork** (this guard integration targets Lighter's
Ethereum L1 custody contract):

1. Deploy the guard with `LighterLib` linked; run `setup_lighter_whitelisting`
   (`whitelistLighter(zkLighter, usdc, usdcAssetIndex, notes)` + `allowReceiver(safe)`).
2. Assert `validateCall` accepts `approve`, `deposit(safe, USDC_ASSET_INDEX, …)`,
   `withdraw(accountIndex, USDC_ASSET_INDEX, …)`,
   `withdrawPendingBalance(safe, USDC_ASSET_INDEX, …)`.
3. Assert `validateCall` reverts on `deposit(attacker, …)`,
   `deposit(safe, WRONG_ASSET_INDEX, …)`, `withdrawPendingBalance(attacker, …)`,
   `changePubKey(…)` (not in scope), and any non-whitelisted selector.

## References

- Lighter deposits and withdrawals: <https://apidocs.lighter.xyz/docs/deposits-transfers-and-withdrawals>
- Lighter docs: <https://docs.lighter.xyz>
- Robinhood Wallet perpetual futures: <https://robinhood.com/us/en/support/articles/robinhood-wallet-perpetual-futures/>
- `ZkLighter` on Etherscan: <https://etherscan.io/address/0xe16c893252616dd49913969f145e733b96a3e5a7>
- ABI source notes: `eth_defi/abi/lighter/README.md`
- Guard core: `contracts/guard/src/GuardV0Base.sol`
- Lighter library: `contracts/guard/src/lib/LighterLib.sol`
- Reference integrations: `eth_defi/gmx/README-GMX-Lagoon.md`,
  `docs/README-Hypercore-guard.md`

## Pool execution and multichain deployment

See the [Lighter Core execution guide](../../docs/README-lighter-core-execution.md) for the coordinated satellite deployment, synchronous mint/burn helpers, secure-withdrawal lifecycle, protected recovery evidence and trade-executor hand-off. The funded lifecycle script is `scripts/lagoon/lagoon-lighter-pool-roundtrip.py`. Account equity and pool values remain separate until their inclusion relationship is demonstrated by real transactions.
