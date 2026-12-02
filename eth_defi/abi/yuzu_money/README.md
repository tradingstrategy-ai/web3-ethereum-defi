# Yuzu Money contract interfaces

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `YuzuILPV3.json` | Complete ABI from the verified [Plasmascan YuzuILPV3 implementation](https://plasmascan.to/address/0x9a818df301a3d48f3b7bdb4ab769c8633662ab2e#code) on Plasma (chain ID 9745), used by yzPP proxy `0xebfc8c2fe73c431ef2a371aea9132110aab50dca`, whose constructor-bound facet is [YuzuILPV3Facet](https://plasmascan.to/address/0x6bec60d216b6dbd9f0305aad1fcaff725d647036#code). Verified settings: solc `v0.8.36+commit.8a079791`, 15 optimiser runs, Cancun EVM. | 2026-12-02T04:45:22.991112+00:00 | ABI-backed `minDeposit()` call for the verified V3 implementation |

The ABI is the complete `verification.ABI` from the cached Etherscan V2
`getsourcecode` record for the implementation, not a locally assembled
interface. The source matches the protocol-maintained
[`ouroboros-contracts` commit `c1c03802bc32c2c21247a3f179272804f11a7ed1](https://github.com/Telos-Consilium/ouroboros-contracts/tree/c1c03802bc32c2c21247a3f179272804f11a7ed1)
and its verified compiler settings. The contract is bound at the yzPP proxy
address only after the requested block's ERC-1967 implementation slot matches
this V3 implementation.
