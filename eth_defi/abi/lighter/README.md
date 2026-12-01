# Lighter ABI sources

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `ZkLighter.json` | [Ethereum custody proxy](https://etherscan.io/address/0x3b4d794a66304f130a4db8f2551b0070dfcf5ca7) and [earlier verified implementation](https://sourcify.dev/server/v2/contract/1/0x831ef69bab8af8b1037a4961b8d0674b124e7008?fields=abi) | Legacy retrieval timestamp unrecorded | Custody and account lookups, deposits and claims, and historical priority calls. |
| `L1CoreMessaging.json` | [Ethereum proxy](https://etherscan.io/address/0x183ef7195d443a3dA7EC1d7003BaCa1ff490757D) and [verified implementation ABI](https://etherscan.io/address/0x15c3FEA3F0A18BfC308F5c9cE7996E44062aD1Bb#code) | 2026-12-01T15:14:51Z | Encode current `changePubKey` and `withdraw` calls and decode their errors and events. |

## ZkLighter

`ZkLighter.json` is a hand-maintained fragment of the Lighter L1 custody
contract interface. It holds only the functions used by `eth_defi.lighter`
and the guard tests: `USDC_ASSET_INDEX`, `addressToAccountIndex`,
`changePubKey`, `deposit`, `withdraw`, `withdrawPendingBalance` and
`getPendingBalance`.

| Item | Value |
|------|-------|
| Chain | Ethereum mainnet (chain id 1) |
| Proxy | [`0x3b4d794a66304f130a4db8f2551b0070dfcf5ca7`](https://etherscan.io/address/0x3b4d794a66304f130a4db8f2551b0070dfcf5ca7) |
| Implementation (`getTarget()` on 2026-10-26, block 26278601) | [`0xe16c893252616dd49913969f145e733b96a3e5a7`](https://etherscan.io/address/0xe16c893252616dd49913969f145e733b96a3e5a7) |
| Earlier implementation | [`0x831ef69bab8af8b1037a4961b8d0674b124e7008`](https://etherscan.io/address/0x831ef69bab8af8b1037a4961b8d0674b124e7008) |

`getPendingBalance(address,uint16) returns (uint128)` (selector `0xd1cbc64f`)
was added on 2026-10-26. The entry is copied unchanged from the
[Sourcify exact-match ABI](https://sourcify.dev/server/v2/contract/1/0x831ef69bab8af8b1037a4961b8d0674b124e7008?fields=abi)
of the earlier implementation. The current implementation is not verified on
Sourcify, but the selector is present in its bytecode and a call through the
proxy on mainnet decodes with this entry.
