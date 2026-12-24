# Shift DeFi ABI inventory

| Filename | Source | Fetched at (UTC) | Reason |
| --- | --- | --- | --- |
| `Vault.json` | [Sourcify exact match](https://sourcify.dev/server/v2/contract/1/0x2ca2c32cf096c9fc4b07bf54398dbfa14258a318?fields=abi) | 2026-12-01T12:58:35Z | Complete Vault V1 implementation ABI for denomination, ERC-20 supply and public batch configuration. |

On Ethereum (chain 1), the
[Liquid USDC proxy](https://etherscan.io/address/0x1d71c888961c4600cf0e31f6196b4da7fe72e4b3#code)
resolves to implementation `0x2ca2c32cf096c9fc4b07bf54398dbfa14258a318`.
The [deployment registry](https://docs.shiftdefi.com/security/deployments)
links the deployed source commit `30f27218e890a5c69b53b93d64c5fce52fbe8294`.

The reviewed cross-chain harvest fee uses the complete implementation ABIs
below. The Ethereum principal identifies the active Base agent.

| Filename | Chain | Proxy | Implementation ABI | Fetched at (UTC) |
| --- | --- | --- | --- | --- |
| `ContainerLocal.json` | Ethereum (1) | `0xaba01d24e219f1b15c2207bd316bd3850eaf9850` | [Sourcify match](https://sourcify.dev/server/v2/contract/1/0x33c0ce59669aec8bdac94b0ad16a9bb5d7aca013?fields=abi) | 2026-12-01T12:58:35Z |
| `ContainerPrincipal.json` | Ethereum (1) | `0x291eb8ed7d75c43d584d4fefb5f61ef06c32276c` | [Sourcify match](https://sourcify.dev/server/v2/contract/1/0x10cba3eef4e2bb2e971d30b0a725edade9640482?fields=abi) | 2026-12-01T12:58:35Z |
| `ContainerAgent.json` | Base (8453) | `0x0f3da7758e87d22533ad369d3ab86fbe2ac5954f` | [Sourcify match](https://sourcify.dev/server/v2/contract/8453/0xa2da3690a1626b79309b679c26b0f3812c333eb4?fields=abi) | 2026-12-01T12:58:35Z |
