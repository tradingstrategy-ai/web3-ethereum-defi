# Shift DeFi Institutional Private contract identification

Shift DeFi's [product feed](https://api.shiftdefi.com/vault-service/vaults)
lists Institutional Private as a KYC product on Ethereum. Its published
product address is the zero address. The [DeFiLlama accounting adapter](https://raw.githubusercontent.com/DefiLlama/DefiLlama-Adapters/master/projects/shift-defi/index.js)
identifies the portfolio by an Ethereum factory and account pair.

| Role | Ethereum address |
| --- | --- |
| [SelfManagedFactory](https://etherscan.io/address/0x3FaD5aFBA6e3169C9c688aaC3Ba77200c5168378#code) | `0x3FaD5aFBA6e3169C9c688aaC3Ba77200c5168378` |
| [Portfolio account](https://etherscan.io/address/0x8FcC3aAc6b16dC821B7E4A2841b2Db3a9c999B4C) | `0x8FcC3aAc6b16dC821B7E4A2841b2Db3a9c999B4C` |

[Sourcify's verified factory source](https://sourcify.dev/server/v2/contract/1/0x3FaD5aFBA6e3169C9c688aaC3Ba77200c5168378?fields=compilation.name,proxyResolution,deployment)
identifies a standalone contract deployed at block 26,297,667 by
`0x26B58b75F6888CaD3aAC349DEC0bd639bF4c77c4`.
At Ethereum block 26,535,144 the portfolio account had no deployed bytecode.
The verified factory interface returned six strategy contracts from
`getDefiisFor(account)` and two operations accounts from `getOpsFor(account)`.
DeFiLlama sums the underlying strategy balances and the factory's whitelisted
token balances at the portfolio and operations accounts.

A product-level share token, public deposit contract and fee schedule were
not identified. Shift DeFi publishes [platform documentation](https://docs.shiftdefi.com/),
[contract repositories](https://github.com/ShiftDeFi) and
[platform audits](https://docs.shiftdefi.com/security/audits).
Those sources did not establish the factory's original developer or audit
coverage for this deployment. The documented Liquid USDC fee schedule should
not be applied to Institutional Private without product-specific evidence.
