# Asseto ABI sources

Existing AoABT interfaces support Asseto's permissioned fund products.

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `AoABTManager.json` | [Verified HashKey Blockscout source/API](https://hsk.blockscout.com/api/v2/smart-contracts/0x6dB7eA55c94fb0F4b22D6b384C18CdAa3B33d746), HashKey Chain (177), direct `AoABTManager` at `0x6dB7eA55c94fb0F4b22D6b384C18CdAa3B33d746`, not a proxy | 2026-12-02T02:32:55Z | Complete request/claim ABI, including the configurable `minimumDepositAmount` read |
| `PreDeposit.json` | [Verified Soneium Blockscout source/API](https://soneium.blockscout.com/api/v2/smart-contracts/0x1aA37323b03964765B37a51A841F416B74558c22), Soneium (1868), implementation `0x1aA37323b03964765B37a51A841F416B74558c22` behind proxy `0xab407ce7242c08d5b876f3fafcbf94e537fe8255` | 2026-12-02T02:38:19Z | Complete asynchronous queue ABI, including the configured `minDeposit` request threshold |
| `RoyaltyVault.json` | [Verified Soneium Blockscout API](https://soneium.blockscout.com/api/v2/smart-contracts/0x8CfDe91D3a4c55b426732f17dF1745E6d0603e73), implementation `0x8CfDe91D3a4c55b426732f17dF1745E6d0603e73` behind proxy `0x2Ba3FC5BDbBE7BE2630fB71e759739625246bCd9` | 2026-10-27 (time not recorded in the existing inventory) | Valuation and asynchronous-flow inspection for the registered IP Vault proxy |

`RoyaltyVault.json` is the bare implementation ABI fetched on 2026-10-27 from
the [Soneium Blockscout API](https://soneium.blockscout.com/api/v2/smart-contracts/0x8CfDe91D3a4c55b426732f17dF1745E6d0603e73).
It is used only for the following IP Vault deployment, which is still under verification:

- Chain: Soneium (1868).
- Proxy: `0x2Ba3FC5BDbBE7BE2630fB71e759739625246bCd9`.
- Implementation: `0x8CfDe91D3a4c55b426732f17dF1745E6d0603e73`.
- Source file: `project/contracts/RoyaltyVault.sol`, Solidity `^0.8.28`,
  compiled with `0.8.36+commit.8a079791` and OpenZeppelin 5.6.1.
- Source verification: 2026-10-24 18:48:14 UTC.
- Canonical identity: [official deployment documentation](https://ipusd.gitbook.io/ipusd-docs/technical-reference/contracts-roles-and-disclosures).

`AoABTManager.json` is the complete bare ABI for the verified, directly
deployed HashKey Chain manager used by the registered AoABT token. The manager
constructor binds share token `0x80C080acd48ED66a35Ae8A24BC1198672215A9bD`
and collateral `0xF1B50eD67A9e2CC94Ad3c477779E2d4cBfFf9029`. Blockscout reports
the verified source path as `contracts/AoABT/AoABTManager.sol`, Solidity
`0.8.16`, verified at 2025-05-19 07:02:00 UTC. The manager itself has no proxy
implementation. The AoABT share token is a separate ERC-1967 proxy.

No matching public development repository was found. The valuation methods
are compatible with the shared reader, but the standard deposit and redemption
methods always revert. The library does not certify transaction support.
