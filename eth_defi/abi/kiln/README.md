# Kiln OmniVault ABIs

Complete verified ABIs fetched through the Etherscan V2 API. Ethereum vault proxy
`0xf4918ef824a242602e0d3e5db07ffd4dac4ad3ea` and Arbitrum proxy
`0x19a0f016ac3989e754ab8216810bed8503bda37e` use the reviewed Vault implementations below.

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `Vault.json` | [1 Vault](https://etherscan.io/address/0x0193ba8d74e8c7f51522a25f89c405691406ef20#code), [42161 Vault](https://arbiscan.io/address/0x55a6538ec982abf790e6fe39483a5e19de367324#code) | 2026-12-02T05:07:11.958680+00:00, 2026-12-02T04:14:12.655715+00:00 | Read the asset, decimals, supply, deposit fee, connector configuration and rounded previews for the Bitnovo DAI and USDC proxies. |
| `ConnectorRegistry.json` | [1 ConnectorRegistry](https://etherscan.io/address/0xde63817c82e93499357ae198518f90ac1be93a72#code), [42161 ConnectorRegistry](https://arbiscan.io/address/0xdcef4a9535becd16c4ec149980445a4dea976d89#code) | 2026-12-02T05:07:55.862723+00:00, 2026-12-02T05:07:54.177932+00:00 | Verify the active sDAI or Compound V3 connector for the reviewed vault. |
| `MarketRegistry.json` | [42161 MarketRegistry](https://arbiscan.io/address/0xf26dc6992959ee9285994d77efae2bd7aa97f66c#code) | 2026-12-02T05:11:38.278299+00:00 | Verify which Compound V3 market accepts the Arbitrum vault’s USDC. |
