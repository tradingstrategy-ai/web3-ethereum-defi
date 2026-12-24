# Vault Street ABI sources

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `ExternalRequestsManager.json` | [Sourcify verified Ethereum deployment](https://sourcify.dev/server/v2/contract/1/0x8c14b6e8ec9968cd9c69eedea4a1295aec5e5d6e?fields=sources,abi,compilation) | 2026-12-02T07:50Z | Read `minMintRequestAmount()` at the observation block. |

The verified `ExternalRequestsManager` is deployed directly, with immutable
USDC and primeUSD token addresses. Its `requestMint()` method checks
`minMintRequestAmount()` before transferring USDC from the approved provider.
