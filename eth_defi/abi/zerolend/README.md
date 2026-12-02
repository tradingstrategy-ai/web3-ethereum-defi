# ZeroLend contract interfaces

These full ABI arrays were extracted from the cached Etherscan V2 verified-source responses for the exact Ethereum implementations below. The registered ZeroLend wrapper is an EIP-1167 clone at `0x887d57a509070a0843c6418eb5cffc090dcbbe95`. The StaticATokenLM target is the EIP-1967 proxy at `0x942bed98560e9b2aa0d4ec76bbda7a7e55f6b2d6`.

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| [`WrappedVault.json`](WrappedVault.json) | [Verified Ethereum WrappedVault implementation `0x3c44c20377e252567d283dc7746d1bea67eb3e66`](https://etherscan.io/address/0x3c44c20377e252567d283dc7746d1bea67eb3e66#code), used by the registered clone. | 2026-12-02T08:06:31.832320Z | Read the configured underlying vault, denomination and capacity. |
| [`StaticATokenLM.json`](StaticATokenLM.json) | [Verified Ethereum StaticATokenLM implementation `0x4ceef8393e283314a818c024a73f4e46dadcf4a7`](https://etherscan.io/address/0x4ceef8393e283314a818c024a73f4e46dadcf4a7#code), used by proxy `0x942bed98560e9b2aa0d4ec76bbda7a7e55f6b2d6`. | 2026-12-02T08:08:56.990026Z | Read the exact underlying rate quote, reserve and aToken links used by the minimum-deposit reader. |
