# Accountable ABI sources

`AccountableAsyncRedeemVault.json` is the Accountable vault interface used by
the adapter (synchronous deposits, operator-finalised async redemptions).

Its ``fulfillRedeemRequest(address controller, uint256 shares)`` function is
restricted to ``strategy()`` and checks actual free vault liquidity. The Anvil
driver impersonates that strategy to advance one exact self-controlled ticket;
it never grants this permission to the executor's asset manager or injects
denomination tokens. A successful forced settlement validates the vault claim
path, not the strategy's investment unwind or external approval policy. Direct
fulfilment can serve this request ahead of earlier queued requests; it does not
validate FIFO liquidity availability.
Verified sources inspected on 14 November 2026:

- https://etherscan.io/address/0x05ed3da1deeaaa57c8e09986e95ac271572dcf89#code
- https://monadscan.com/address/0x1a5b77cef5e4b6f806aeac6f6ea9213a617dc7e3#code
- https://monadscan.com/address/0x23b148d8f389c5821739381f1ff87bb7e1162566#code

## Deposit permissions

The verified vault source exposes an explicit `PermissionLevel` enum:

- `None = 0`: permissionless; `onlyAuth` accepts every account
- `KYC = 1`: Accountable-signed authorisation is appended to each call
- `Whitelist = 2`: persistent account admission is read with
  `allowed(address)` and managed through `setAllowed(address[], bool[])`

The strategy's `setLenders` function is only a relay to the vault's
`setAllowed` method and the latter reverts unless the vault is in whitelist
mode. It is not a second strategy-level permission policy. The Hyperithm Delta
Neutral deployment was constructed with `permissionLevel_ = 0` and is thus
permissionless; its `loan().minDeposit`, loan state, and capacity checks are
economic/lifecycle conditions rather than KYC.

Verified sources:

- https://monadscan.com/address/0x7Cd231120a60F500887444a9bAF5e1BD753A5e59#code
- https://monadscan.com/address/0x647c9584072a4f1c96d5f82a7133af5642f39402#code
- https://monadscan.com/address/0x24457b1d9d457c24d9c239fff8bdc68f89e1aa1c#code

`OpenTermCompoundV1.json` is the verified implementation ABI of the Accountable
strategy contract that the vault delegates deposits to via `strategy()`. It
exposes the per-loan terms (`loan()` with `minDeposit` / `minRedeem`) and the
custom errors reverted during `onDeposit` — notably `InsufficientAmount()`
`0x5945ea56` (raised when a deposit is below the loan's `minDeposit`, distinct
from the vault-level `MIN_AMOUNT_WEI`) and `DepositNotAllowed()` `0x3d90e2a0`.

Fetched on 2026-07-25 from the Etherscan v2 (Monad, chain id 143) verified
implementation `0x647c9584072a4f1c96d5f82a7133af5642f39402`
(`ContractName=OpenTermCompoundV1`) behind the ERC-1967 proxy strategy
`0xD0943c76ee287793559c1dF82E5B2B858Dd01Ef3`, referenced by the Hyperithm Delta
Neutral vault `0x7cd231120a60f500887444a9baf5e1bd753a5e59`. Monad retains only a
moving recent historical-state window, so the Accountable fork test uses
current-head / state-relative assertions rather than a fixed historical block.

At Monad block 127247435, the strategy proxy resolved to the verified
[`OpenTermCompoundV1` implementation `0x24457b1d9d457c24d9c239fff8bdc68f89e1aa1c`](https://monadscan.com/address/0x24457b1d9d457c24d9c239fff8bdc68f89e1aa1c#code).
Its `onDeposit` hook still checks `loan().minDeposit`, and the tuple's deposit
minimum field is compatible with the existing read interface.

## Vectis UltraX redemption threshold

At Ethereum block 26567252 the vault's strategy proxy
`0x1Bf9863234168844A14D9dC3Df5cfae104A34262` used the verified
[AccountableYield implementation](https://eth.blockscout.com/address/0xC1671cAac96a342D518c615606391015870F576C?tab=contract).
Its `onRequestRedeem()` compares raw shares with `loan().minRedeem`. The
complete getter tuple matches the existing `AccountableStrategy.json`
reader. At that block the strategy required 100 shares and the vault's own
dust floor was 0.01 shares.

## Fee-manager interfaces

The interfaces cover only the read functions used by the Accountable vault
adapter. They were extracted from verified MonadScan contracts:

- `AccountableStrategy.json`: the fee-manager, fee-recipient and loan-term
  functions from the verified Hyperithm strategy proxy interface at
  https://monadscan.com/address/0xD0943c76ee287793559c1dF82E5B2B858Dd01Ef3#code
- `AccountableFeeManagerV1.json`: the legacy verified fee manager at
  https://monadscan.com/address/0x4DE9B4d7b70d1680cD8E3A2C60717cBbe6014991#code
- `AccountableFeeManagerV2.json`: the current verified fee-manager
  implementation at
  https://monadscan.com/address/0x13f12a4F960FaEC311dB695C6Bb891ce28d668aE#code

The current interface adds an annualised management fee and separate
management/performance manager splits. The adapter probes `managementFee()` to
select the correct deployed interface.
