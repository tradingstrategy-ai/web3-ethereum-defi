# Upshift ABI files

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `TokenizedAccount.json` | Complete verified ABI of Ethereum implementation [`0xf2cd14f02b4fdc0d26681fbc7f60a11b8378f96d`](https://etherscan.io/address/0xf2cd14f02b4fdc0d26681fbc7f60a11b8378f96d#code) behind Core USDC proxy `0xE9B725010A9E419412ed67d0fA5f3A5f40159D32`, from the Etherscan v2 `getabi` API. Sourcify returned 404. | 2026-12-08T22:09:27+00:00 | Legacy deposit, redemption, claim and fee reads, including `managementFeePercent()` |
| `MultiAssetVault.json` | Reduced from the shared multi-asset implementation, see below | Unrecorded | Multi-asset accounting, deposits and redemptions |
| `EnableOnlyAssetsWhitelist.json` | Reduced from the shared multi-asset implementation, see below | Unrecorded | Denomination-token whitelist |
| `ISendersAllocationWhitelist.json` | Exported from the shared multi-asset source, see below | Unrecorded | Sender admission and quota checks |
| `IMultiAssetVaultEvents.json` | Event-only interface from the shared multi-asset implementation, see below | Unrecorded | Multi-asset vault discovery |

`TokenizedAccount.json` includes the verified legacy deposit, dated request,
claim and native events. Its three-argument `requestRedeem` pays immediately at
zero lag; standard `redeem` reverts. Until 2026-12-08 the file held a 40-entry
subset of this ABI; the refresh added the remaining entries without changing
existing ones.

## TokenizedAccount and LendingPool management fee

`UpshiftVault` reads `managementFeePercent()` through `TokenizedAccount.json`
for every non-multi-asset implementation, including LendingPoolv2/v3, which
expose the same getter. The verified sources were read on 2026-12-08. The
implementation links are in `UpshiftVault.fetch_minimum_deposit()`.

| Implementation | Contract | Fee unit | `totalAssets()` net of accrued fees |
| --- | --- | --- | --- |
| Ethereum `0x0bf8…`, `0x2b8f…`, `0x54d7…`, `0x5724…`, `0x83af…`, `0x8e91…`, `0xa47e…`, `0xf2cd…`; BNB `0xc689…`; Monad `0xfd2f…` | TokenizedAccount | Basis points | Yes |
| Ethereum `0x1175…` | TokenizedAccount | Basis points | No, deducted on `collectFees()` |
| Ethereum `0xc002…` | LendingPoolv3 | Basis points | Yes |
| Avalanche `0x237f…` | LendingPoolv2 | Whole percent (`/ 100`) | No, deducted on `collectFees()` |

`chargeManagementFee()` adds
`totalAssets * managementFeePercent * elapsed / year / unit` to
`totalCollectableFees`, and `collectFees()` transfers that amount of the
underlying token to the fee collector. None of these sources contains a
performance fee, and `performanceFeeRate()` reverts on all of them.
LendingPoolv2's NatSpec calls the value "a percentage with 2 decimal places",
but its formula divides by 100. On 2026-12-08 Upshift Avalanche AUSD returned
`2`, which is a 2% annual fee.

`MultiAssetVault.json` is the narrow runtime interface used by the Upshift
multi-asset adapter. It was reduced from the shared verified implementation ABI
to the methods needed by vault classification, historical pricing, deposits and
redemptions:

- `deposit(address,uint256,address)`
- `asset()`
- `assetsWhitelistAddress()`
- `lpTokenAddress()`
- `getSharePrice()`
- `previewDeposit(address,uint256)`
- `getTotalAssets()`
- `depositCap()`
- `depositsPaused()`
- `withdrawalsPaused()`
- `maxDepositAmount()`
- `maxWithdrawalAmount()`
- `globalLiabilityShares()`
- `previewRedemption(uint256,bool)`
- `instantRedeem(uint256,address)`
- `requestRedeem(uint256,address)`
- `getWithdrawalEpoch()`
- `processAllClaimsByDate(uint256,uint256,uint256,uint256)`
- `getBurnableAmountByReceiver(uint256,uint256,uint256,address)`
- `claim(uint256,uint256,uint256,address)`

The redemption functions and standard `Withdraw` event were verified against
the shared implementation at
[`0xEB5f80aCEa6060764E91c185bE93752Ab40F01c2`](https://etherscan.io/address/0xEB5f80aCEa6060764E91c185bE93752Ab40F01c2#code)
on 2026-07-27, with the complete verified interface refreshed on 2026-10-30.
`getWithdrawalEpoch()` returns **year, month, day, epoch**. The multi-asset
request event omits the date, so the manager reads it at the request receipt's
block. The legacy event includes date and fixed net entitlement inputs.
`processAllClaimsByDate` is public after maturity and directly pays and clears
claims; it does not unlock a later user claim. GuardV0 grants the asset manager
only deposit, request, claim and the supported multi-asset instant surface.

`asset()` returns `_referenceAsset`. Both dated payouts and `instantRedeem`
transfer that reference token to the receiver, so it is the withdrawal payout
and denomination token. `assetsWhitelistAddress()` describes extra deposit
inputs; receiving USDC on deposit does not change the vault's payout token.
Keep token identity and decimals tied to `asset()` for accounting and receipt
analysis, rather than choosing an accepted input as the denomination.

The normal manager methods deposit and estimate in that denomination. The
optional `accepted_asset` and `estimate_deposit_for_asset()` APIs preserve
multi-token deposits for explicit library callers. For stablecoin vaults,
alternative inputs are a vault-side conversion convenience, valued in
reference-asset units by `previewDeposit`; they do not provide a different
withdrawal token. Trade-executor does not use this feature. Eth-defi's shared
guard setup registers the denomination token rather than every alternative
input. A library caller using an alternative input through guarded custody
must separately allow that token with the existing guard configuration calls.

`ISendersAllocationWhitelist.json` exports the exact two runtime methods from
`ISendersWhitelist` and `ISendersAllocationWhitelist` in that same verified
multi-asset source. Quota validation uses `checkAndRecordDeposit` through a
read-only `eth_call` from the configured vault; it does not persist a quota
change or require a funding transaction.

Account admission is separate from the accepted-token list. A non-zero
`sendersWhitelistAddress()` configures sender approval; membership is read with
`isWhitelisted(address)`. `assetsWhitelistAddress()` only restricts input
tokens. Never infer public account admission from that asset list, an enabled
deposit method or the absence of restrictions on another Upshift deployment.

At Ethereum block 26,309,233, USPC Custody Vault
[`0x0A152C5b8D48C26619FF3ae85Ef1B54A79e20870`](https://etherscan.io/address/0x0A152C5b8D48C26619FF3ae85Ef1B54A79e20870#readProxyContract)
configured sender policy `0x86b525d64047f0a23269Fcef0212691B09453f26` and
rejected account `0x1111111111111111111111111111111111111111`. The
fixed-state regression in `test_upshift_permissions.py` covers it alongside
public multi-asset and legacy controls. These are dated policy observations,
not claims that a deployment's configuration cannot change.

The protocol's claimability getter is keyed by the scheduled date and receiver,
not an individual request id. Multiple requests for the same receiver and date
are consequently processed and claimed as one receiver/date aggregate; the
manager ticket preserves that aggregate identity and must not present it as an
individually segregated claim.

`EnableOnlyAssetsWhitelist.json` is the narrow runtime interface used to
resolve the ordered denomination-token whitelist of an Upshift multi-asset
vault. It contains only `getWhitelistedAssets()` and was reduced from the
shared verified implementation ABI below.

`IMultiAssetVaultEvents.json` is an event-only interface for Upshift
`multiAssetVault` discovery. It contains the custom multi-asset deposit event
and the matching withdrawal request/processed events:

```solidity
event Deposit(address assetIn, uint256 amountIn, uint256 shares, address indexed senderAddr, address indexed receiverAddr);
event WithdrawalRequested(uint256 shares, address indexed holderAddr, address indexed receiverAddr);
event WithdrawalProcessed(uint256 assetsAmount, address indexed receiverAddr);
```

The deposit event topic is
`0xc436f473cd90c9b4dd731856a14b80f713d384a1688a506d4230140c5b36d5cd`.
This topic has been observed in Tori and Earn ctUSD proxy logs. The withdrawal
event topics are included from the fetched shared implementation ABI so vaults
that later emit Upshift-native withdrawal events get accurate redemption
counters.

Relevant sources:

- Upshift API docs: <https://docs.upshift.finance/developer-docs/api-reference>
- Tori Ecosystem Vault: <https://api.upshift.finance/v1/tokenized_vaults/0xcd69123b3FBBfC666E1f6a501da27B564C00De54>
- Earn ctUSD: <https://api.upshift.finance/v1/tokenized_vaults/0xc87DBBB8C67e4F19fCD2E297c05937567b2572Ce>
- Tori proxy ABI on Sourcify: <https://repo.sourcify.dev/contracts/partial_match/1/0xcd69123b3FBBfC666E1f6a501da27B564C00De54/metadata.json>
- Earn ctUSD proxy ABI on Sourcify: <https://repo.sourcify.dev/contracts/partial_match/1/0xc87DBBB8C67e4F19fCD2E297c05937567b2572Ce/metadata.json>
- Shared implementation on Etherscan: <https://etherscan.io/address/0xEB5f80aCEa6060764E91c185bE93752Ab40F01c2#code>
- Shared implementation ABI via Routescan API: <https://api.routescan.io/v2/network/mainnet/evm/1/etherscan/api?module=contract&action=getabi&address=0xEB5f80aCEa6060764E91c185bE93752Ab40F01c2>

The public explorer/Sourcify ABI for Tori and Earn ctUSD is the
`TransparentUpgradeableProxy` ABI, so it exposes only proxy administration
events. Routescan reports both proxies use the shared implementation
`0xEB5f80aCEa6060764E91c185bE93752Ab40F01c2`. Discovery needs an
implementation-level event interface because logs are emitted at the proxy
address but decoded with the implementation event ABI.


Wildcat variant
---------------

Wildcat proxy `0x18EE038C114a07f4B08b420fb1E4149a4F357249` used verified
implementation [`0xaacc687cea8cd706bd7a56be0f7ad85d420767dc`](https://etherscan.io/address/0xaacc687cea8cd706bd7a56be0f7ad85d420767dc#code)
on 2026-10-30. Its deposit function enforces `maxDepositAmount` but has no
`depositCap` getter or global-cap check. The adapter recognises that exact
ERC-1967 implementation when the optional getter reverts; it never treats an
unknown implementation's unreadable cap as unlimited. Its older sender list
has no receiver-allocation call in the deposit path. Shared deposit/request/
claim signatures remain in the runtime multi-asset ABI.

Its `processAllClaimsByDate` pays receivers without emitting
`WithdrawalProcessed`; only `claim()` emits it. The shared implementation emits
the event from both. The verified sources were compared on 2026-12-24, after
batch [`0xca9f7c23…`](https://etherscan.io/tx/0xca9f7c2311492a4b2fc294e876a1c80458e0e39d777cac8a1599ccd66855b0c7)
paid a queued withdrawal that the adapter could not recognise. Payout discovery
for multi-asset vaults therefore searches for reference-token transfers from
the vault to the receiver. Legacy vaults keep the event search, because only
their event shows a payout redirected from a blacklisted receiver. For a batch without the event, `analyse_redemption()` takes the amount
from that transfer and checks the share burn against the obligations of every
paid receiver. Do not make the event a requirement for multi-asset payouts.
