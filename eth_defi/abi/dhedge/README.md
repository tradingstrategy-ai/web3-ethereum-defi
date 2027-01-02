# Chamber (dHEDGE) contract ABIs

Chamber's pool and manager proxies delegate via the factory's shared logic
registry. Use the complete implementation ABI for calls against a proxy.

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `PoolFactoryCurrent.json` | [Verified Base implementation 0x7256070a6340e0a8d8a2b4ec3969bb4c5977ec3c](https://sourcify.dev/server/v2/contract/8453/0x7256070a6340e0a8d8a2b4ec3969bb4c5977ec3c?fields=abi), proxy [0x49Afe3abCf66CF09Fab86cb1139D8811C8afe56F](https://basescan.org/address/0x49Afe3abCf66CF09Fab86cb1139D8811C8afe56F) | 2027-01-02T10:43:10Z | Manager registry, creation events, pauses and deposit cooldown |
| `PoolLogicCurrent.json` | [Verified Base implementation 0xb49E133D3eb5374c50661648d4E515DdCb01b5Cb](https://sourcify.dev/server/v2/contract/8453/0xb49E133D3eb5374c50661648d4E515DdCb01b5Cb?fields=abi), pool proxy [0xB1569Ec05aBa57fD9256bA3816Ae9221F23306Ee](https://basescan.org/address/0xB1569Ec05aBa57fD9256bA3816Ae9221F23306Ee) | 2027-01-02T10:43:10Z | Historical USD/share, pool summary, receiver policy and flow topics |
| `PoolManagerLogicCurrent.json` | [Verified Base implementation 0x7eeC14F8BE39896D3a7b12F2c04713F93DA85E8a](https://sourcify.dev/server/v2/contract/8453/0x7eeC14F8BE39896D3a7b12F2c04713F93DA85E8a?fields=abi), proxy [0xbF92E1217e26810b3AfE0FBe55656156c32e5E0d](https://basescan.org/address/0xbF92E1217e26810b3AfE0FBe55656156c32e5E0d) | 2027-01-02T10:43:10Z | USD NAV, deposit assets and the five-value fee schedule |
| `PoolFactoryV24.json` | Legacy bundled ABI, provenance unrecorded | Unrecorded | Older creation event signature |
| `PoolLogic.json` | Legacy bundled ABI, provenance unrecorded | Unrecorded | Historical tuple before entry fees |
| `PoolLogicV24.json` | Legacy bundled ABI, provenance unrecorded | Unrecorded | Older flat summary predating the reviewed pools, unused by this adapter |

The other pre-existing ABIs in this directory have unrecorded fetch
provenance. Their files were retained in place.

## Reviewed implementation addresses

The verified ABI arrays for the three latest implementations are identical
across the following five chains. The pool-manager proxy and the share-token
proxy both use the same factory's logic registry.

| Chain | Factory proxy | Factory implementation | Manager implementation | Pool implementation |
| --- | --- | --- | --- | --- |
| Ethereum | `0x96D33bCF84DdE326014248E2896F79bbb9c13D6d` | `0x5ee204c28217e30b45784ecd9e9afde029334a5f` | `0x03de240cBA1ab8D3Eb0Cff60368feaDA371a0feA` | `0xad3384d295B35F12F698Ae923c864b8729A06b0f` |
| Optimism | `0x5e61a079A178f0E5784107a4963baAe0c5a680c6` | `0xc25bf381b2580211ee48813cd7c2119d5b015b62` | `0x5Aac9E11d2DF3C24D1F2900b8698dec88244d960` | `0x692E5Fb516D24724884ca1719bcc379BB5C51b66` |
| Polygon | `0xfdc7b8bFe0DD3513Cc669bB8d601Cb83e2F69cB0` | `0x63e35730474109168a6f3e5244cfadccee62c7e0` | `0x2930DB9B43a0797c073152085474Ae2c552a02a1` | `0x2DC437488E02995d774c204F585bc7DF89C7Ad9c` |
| Base | `0x49Afe3abCf66CF09Fab86cb1139D8811C8afe56F` | `0x7256070a6340e0a8d8a2b4ec3969bb4c5977ec3c` | `0x7eeC14F8BE39896D3a7b12F2c04713F93DA85E8a` | `0xb49E133D3eb5374c50661648d4E515DdCb01b5Cb` |
| Arbitrum | `0xffFb5fB14606EB3a548C113026355020dDF27535` | `0xd0eae0fba24fa2817bba16fe5030a9a5b63946a3` | `0xFA5d5e16f837Ae9D2358ee10E32783C99a7a7106` | `0x3e0208316d82beC06b5E6c829bdF93f530C4Ba1c` |
