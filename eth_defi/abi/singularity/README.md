# Singularity ABIs

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `SingularityVault.json` | [Verified Base `PermissionedDynaVault` implementation](https://basescan.org/address/0x8bb92d108d957810fc048d8aee346336925d507e#code), chain 8453, deployed test vault clone `0xdf71487381ab5bd5a6b17eaa61fe2e6045a0e805` | Unrecorded, the ABI pre-dates this source review | Complete implementation ABI for ERC-4626 reads and the `minDepositLimit()` accessor. It matches the verified implementation ABI. |

## Reviewed deployment

The tested Base USDC vault at `0xdf71487381ab5bd5a6b17eaa61fe2e6045a0e805`
is an EIP-1167 clone of `PermissionedDynaVault` at
`0x8bb92d108d957810fc048d8aee346336925d507e`. Its manager at
`0xa2b5f4eab526f0bc2ba394345b76cc737988242f` is an EIP-1167 clone of
`DynaVaultManager` at
[`0x95cf606f7e499549d83bd3c8a1e5d97fdf36688b`](https://basescan.org/address/0x95cf606f7e499549d83bd3c8a1e5d97fdf36688b#code).
The paired clones and `minDepositLimit = 0` were observed at Base block
`64922106`. The manager source was reviewed for the delegated deposit hook. No
manager ABI is needed by the minimum-deposit reader.
