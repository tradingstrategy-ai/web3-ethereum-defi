# AlphaPrimer ABI inventory

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `AlphaPrimerVault.json` | [Sourcify exact match](https://sourcify.dev/server/v2/contract/42161/0x4e2DC401A2c825bDE8e8352De7b068d6fa7758c2?fields=abi,sources) for the Arbitrum (42161) implementation `0x4e2DC401A2c825bDE8e8352De7b068d6fa7758c2`, version 3.5.2 | 2026-12-15T09:05:25Z | Complete implementation ABI for the `perfFeeBps()`, `mgmtFeeBps()`, `MIN_DEPOSIT()` and `depositsPaused()` readers. |

The implementation is used by the ERC-1967 proxy
[`0x87Ef5c25203886b1026ad907E7f84fBAABdF1fa9`](https://arbiscan.io/address/0x87Ef5c25203886b1026ad907E7f84fBAABdF1fa9).
Its verified source matches the
[public repository](https://github.com/alphaprimer-research/defi-autopilot/blob/main/src/AlphaPrimerVault.sol)
apart from one corrected comment.
