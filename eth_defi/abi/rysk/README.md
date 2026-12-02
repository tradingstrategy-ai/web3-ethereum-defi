# Rysk contract ABIs

Externally verified implementation ABIs used for block-pinned reads of the
Rysk Premium proxy route. The JSON files are complete ABI arrays copied from
the Etherscan V2 verified records. No functions or tuple components were
selected or edited.

The `LiquidityPool` ABI array (126 entries) was compared with all eight
LiquidityPool implementations in the reviewed Ethereum and HyperEVM routes.
The arrays match. The `Protocol` ABI array (21 entries) likewise matches all
eight reviewed Protocol implementations. `RyskVault.fetch_minimum_deposit()`
uses `protocol()` and `accounting()` from these interfaces and checks each
proxy's ERC-1967 implementation slot at the requested block. Accounting
implementations are source-verified in the evidence bundle but do not need a
contract ABI for the slot check.

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `LiquidityPool.json` | [Etherscan V2 verified LiquidityPool, chain 1, implementation `0x6ca8d390c37acc6883e96fa5283246fc39239741`](https://etherscan.io/address/0x6ca8d390c37acc6883e96fa5283246fc39239741#code) | 2026-12-02T06:25:41.631844+00:00 | Complete deployed implementation ABI for the verified Rysk proxy route reader. |
| `Protocol.json` | [Etherscan V2 verified Protocol, chain 1, implementation `0x953fed60ecb9af43163f53877ab653253ee7c57d`](https://etherscan.io/address/0x953fed60ecb9af43163f53877ab653253ee7c57d#code) | 2026-12-02T06:26:51.703541+00:00 | Complete deployed implementation ABI for the verified Rysk proxy route reader. |

## Verified deposit routes

| Chain | Pool proxy | Pool implementation | Protocol implementation | Accounting implementation |
| --- | --- | --- | --- | --- | --- |
| Ethereum | [`0x7b258f15a5b981f97eca4794bdeedd3aa24ea423`](https://etherscan.io/address/0x7b258f15a5b981f97eca4794bdeedd3aa24ea423#code) | [`0x01b47f96296996248f3cddffdf306faa485ce941`](https://etherscan.io/address/0x01b47f96296996248f3cddffdf306faa485ce941#code) | [`0x8b24363c40661f11eb9a3c6e9962e4fef87eac43`](https://etherscan.io/address/0x8b24363c40661f11eb9a3c6e9962e4fef87eac43#code) | [`0x694ecaa73e9333630ad04eac03931e96ad636be6`](https://etherscan.io/address/0x694ecaa73e9333630ad04eac03931e96ad636be6#code) |
| Ethereum | [`0x06e6bc81c15a5d73fc35b79ff67ff57d258d77c8`](https://etherscan.io/address/0x06e6bc81c15a5d73fc35b79ff67ff57d258d77c8#code) | [`0x65f923c857822964047914886326dea2af386569`](https://etherscan.io/address/0x65f923c857822964047914886326dea2af386569#code) | [`0xe9b66fad8b75a40b8f3cb2aaabb00cec742c02fb`](https://etherscan.io/address/0xe9b66fad8b75a40b8f3cb2aaabb00cec742c02fb#code) | [`0x5b9989cb0e9e5ca79398b135c8b544add9192bd0`](https://etherscan.io/address/0x5b9989cb0e9e5ca79398b135c8b544add9192bd0#code) |
| Ethereum | [`0x1195826418541cb3e80a22ef5736a6794393c91a`](https://etherscan.io/address/0x1195826418541cb3e80a22ef5736a6794393c91a#code) | [`0x6ca8d390c37acc6883e96fa5283246fc39239741`](https://etherscan.io/address/0x6ca8d390c37acc6883e96fa5283246fc39239741#code) | [`0x953fed60ecb9af43163f53877ab653253ee7c57d`](https://etherscan.io/address/0x953fed60ecb9af43163f53877ab653253ee7c57d#code) | [`0x81c54447018b12993460bc603d19087f49d5e27c`](https://etherscan.io/address/0x81c54447018b12993460bc603d19087f49d5e27c#code) |
| Ethereum | [`0xce930ac025cc5675ec49cba71cc5ed0c7518c19a`](https://etherscan.io/address/0xce930ac025cc5675ec49cba71cc5ed0c7518c19a#code) | [`0x874252df84a31f76d5840fda772b0c1ba56a1e3d`](https://etherscan.io/address/0x874252df84a31f76d5840fda772b0c1ba56a1e3d#code) | [`0xd1ee594e67ef8e09903961d735ab7ad3009522f9`](https://etherscan.io/address/0xd1ee594e67ef8e09903961d735ab7ad3009522f9#code) | [`0x284ed022dfdf0eea23be02de9b163e8ba5ecf4d1`](https://etherscan.io/address/0x284ed022dfdf0eea23be02de9b163e8ba5ecf4d1#code) |
| HyperEVM | [`0x0fe45639d2d4f8c3c999946a44c287fcff5fa541`](https://hyperevmscan.io/address/0x0fe45639d2d4f8c3c999946a44c287fcff5fa541#code) | [`0xe5c6fbfe8c97c115e1863ce11ebede827cdb9955`](https://hyperevmscan.io/address/0xe5c6fbfe8c97c115e1863ce11ebede827cdb9955#code) | [`0x2702a4b84e7c52301e4690c50f0113a989e90cd8`](https://hyperevmscan.io/address/0x2702a4b84e7c52301e4690c50f0113a989e90cd8#code) | [`0x2743b5935fe26b7709e75789ab5000cc9842e5ca`](https://hyperevmscan.io/address/0x2743b5935fe26b7709e75789ab5000cc9842e5ca#code) |
| HyperEVM | [`0xd1ee594e67ef8e09903961d735ab7ad3009522f9`](https://hyperevmscan.io/address/0xd1ee594e67ef8e09903961d735ab7ad3009522f9#code) | [`0xd94cac1d3320cfdc0e63987aa87678444200ac08`](https://hyperevmscan.io/address/0xd94cac1d3320cfdc0e63987aa87678444200ac08#code) | [`0xcdcccbc02fbfa2fa2062881136e3aa4e625d9d8c`](https://hyperevmscan.io/address/0xcdcccbc02fbfa2fa2062881136e3aa4e625d9d8c#code) | [`0x7f8d5b9fb6671d07bea5b76e3cc5be16bdd37925`](https://hyperevmscan.io/address/0x7f8d5b9fb6671d07bea5b76e3cc5be16bdd37925#code) |
| HyperEVM | [`0xa26801f689fbdf0ff96eff52077b958d1062ba85`](https://hyperevmscan.io/address/0xa26801f689fbdf0ff96eff52077b958d1062ba85#code) | [`0x7de4a33fc267bac823ac1b47b39d37f423d7850e`](https://hyperevmscan.io/address/0x7de4a33fc267bac823ac1b47b39d37f423d7850e#code) | [`0x38afa293acd99b502bdcaed76c4f22656d8f22ae`](https://hyperevmscan.io/address/0x38afa293acd99b502bdcaed76c4f22656d8f22ae#code) | [`0xf968e2dd9b830afdda981762a4a2ac37ae94988e`](https://hyperevmscan.io/address/0xf968e2dd9b830afdda981762a4a2ac37ae94988e#code) |
| HyperEVM | [`0xca5b1d5d204c6a69f91d643332f4d3a0cfb2bc50`](https://hyperevmscan.io/address/0xca5b1d5d204c6a69f91d643332f4d3a0cfb2bc50#code) | [`0x3326805ac261c693ab541aa022d7592d52b3caf4`](https://hyperevmscan.io/address/0x3326805ac261c693ab541aa022d7592d52b3caf4#code) | [`0xf953ea2ab010cd27aee0dc2a4c24d3c759195f45`](https://hyperevmscan.io/address/0xf953ea2ab010cd27aee0dc2a4c24d3c759195f45#code) | [`0x271e8ba67fc4b4b1ab75e0054ea707da0f5b8034`](https://hyperevmscan.io/address/0x271e8ba67fc4b4b1ab75e0054ea707da0f5b8034#code) |
