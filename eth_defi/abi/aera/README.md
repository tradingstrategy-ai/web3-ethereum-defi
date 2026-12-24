# Aera ABI sources

Aera ABI files used by the ERC-4626 vault protocol adapter. The older
`AeraStrategy.json` and `AeraVaultV2.json` files are retained for existing
metadata readers. Minimum-deposit reads use the complete verified ABIs listed
below.

## ABI inventory

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `AeraStrategyComplete.json` | [Etherscan verified AeraStrategy source](https://etherscan.io/address/0x8041ba598f0e656ebe80c67289efb42c09e86ae3#code), Ethereum chain 1, wrapper `0x8041ba598f0e656ebe80c67289efb42c09e86ae3`, Etherscan resolves TokenizedStrategy implementation `0x975304c676eb3dc86cd336138328e107a95eaa50` | 2026-12-02T02:04:47.352291+00:00 | Full verified wrapper ABI for `vaultYearn()`, `vaultAera()` route checks. |
| `TokenizedStrategy.json` | [Etherscan verified TokenizedStrategy implementation](https://etherscan.io/address/0x975304c676eb3dc86cd336138328e107a95eaa50#code), Ethereum chain 1, implementation `0x975304c676eb3dc86cd336138328e107a95eaa50` | 2026-12-02T02:04:48.648279+00:00 | Full ABI for block-pinned `asset()`, `maxDeposit()` and `previewMint(1)` reads through the strategy wrapper. |
| `AeraVaultV2Complete.json` | [Etherscan verified AeraVaultV2 source](https://etherscan.io/address/0x14c79c24b2a82ce36e3f3d693aeea17e268f5a98#code), Ethereum chain 1, direct deployment `0x14c79c24b2a82ce36e3f3d693aeea17e268f5a98` | 2026-12-02T02:09:28.150720+00:00 | Full ABI for block-pinned owner, hooks, finalisation and registered-asset (`holdings()`) reads. |
| `AeraStrategy.json` | Legacy combined fragment, source pages include [Aera Strategy USDC](https://etherscan.io/address/0x6593bb7272237f36444dee44df46ab3b0233a9a0#code) and the [TokenizedStrategy implementation](https://etherscan.io/address/0xbb51273d6c746910c7c06fe718f30c936170fed0#code) | Unrecorded | Existing `vaultAera()` and delegated `performanceFee()` metadata reads. |
| `AeraVaultV2.json` | Legacy fee fragment, [Aera V2 vault source](https://etherscan.io/address/0x14c79c24b2a82ce36e3f3d693aeea17e268f5a98#code) | Unrecorded | Existing `fee()` metadata read. |

The three complete ABI arrays come from Etherscan V2 verified-source receipts.
The reader binds TokenizedStrategy to the reviewed wrapper and AeraVaultV2 to
the underlying vault.

## Example deployments

- Aera Strategy USDC: https://etherscan.io/address/0x6593bb7272237f36444dee44df46ab3b0233a9a0
- Aera Strategy WBTC: https://etherscan.io/address/0x8041ba598f0e656ebe80c67289efb42c09e86ae3
- Aera V2 vault: https://etherscan.io/address/0xfa60e843a52eff94901f43ac08232b59351192cc
- Aera V2 vault: https://etherscan.io/address/0x14c79c24b2a82ce36e3f3d693aeea17e268f5a98

