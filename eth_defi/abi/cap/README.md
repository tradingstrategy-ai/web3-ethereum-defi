# CAP ABI provenance

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `CAPYearnV3Vault.json` | [Etherscan verified Yearn V3 implementation](https://etherscan.io/address/0xd8063123bba3b480569244ae66bfe72b6c84b00d#code), Ethereum chain 1, cloned by CAP vault `0x3ed6aa32c930253fc990de58ff882b9186cd0072` | 2026-12-02 01:57:31 UTC | Complete verified ABI for CAP's `auto_allocate`, queue, debt and idle accessors, the shared Yearn ABI does not include this implementation's full surface. |
| `AaveV3Lender.json` | [Etherscan verified AaveV3Lender source](https://etherscan.io/address/0x7d7f72d393f242da6e22d3b970491c06742984ff#code), Ethereum chain 1, strategy address delegates ERC-4626 methods through EIP-1967 to TokenizedStrategy `0x254a93feff3beef9ca004e913bb5443754e8ab19` | 2026-12-02 01:57:33 UTC | Complete verified strategy ABI for the lending-pool, aToken, parent-vault, loose-balance and receiver-limit accessors. Standard ERC-4626 calls use the existing shared ABI. |
| `LimitModule.json` | [Etherscan verified LimitModule](https://etherscan.io/address/0x1e44d0c6792a7eccfaf1a759202ff80f7d3dfbef#code), Ethereum chain 1, constructor binds receiver `0xcccc62962d17b8914c62d74ffb843d73b2a3cccc` | 2026-12-02 02:14:16 UTC | Complete verified ABI for reading the immutable admitted receiver and confirming its zero-or-maximum admission result at the observation block. |

The CAP Yearn clone and Aave strategy address and their implementation relationships
were read from Etherscan V2 `getsourcecode` receipts. The ABI arrays above are the
complete decoded verified arrays. No locally authored or reduced ABI is used.

The Aave lender also uses the shared [Aave V3 Pool ABI](../aave_v3/README.md).
