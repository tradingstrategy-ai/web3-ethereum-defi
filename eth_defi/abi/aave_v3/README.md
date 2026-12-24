# Aave V3 ABI inventory

| File | Verified source | Retrieved at (UTC) | Use |
| --- | --- | --- | --- |
| `AaveV3PoolInstance.json` | [Verified Ethereum PoolInstance](https://etherscan.io/address/0x4295fe69b3e978eb511e4558b4407ad871612fcb#code), retrieved through Etherscan v2 | 2026-12-02T02:18:20Z | Complete ABI for `getReserveAToken()` and `getReserveNormalizedIncome()`, with matching signatures in the earlier reviewed PoolInstance. |

The Arbitrum static aToken reader uses the same `getReserveAToken(address)` signature. It was checked against the exact [earlier](https://arbiscan.io/address/0xf05fd3cc911b4c5e36e53c00354f645e22922c9a#code) and [later](https://arbiscan.io/address/0xa6e7d235a5b2fc7811d10669bbe20fa14b658a1e#code) Arbitrum Pool implementations.
