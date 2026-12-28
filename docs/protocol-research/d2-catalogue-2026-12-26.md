# D2 Finance catalogue reconciliation, 26 December 2026

See the [source review](d2-vault-descriptions.md) for snapshot dates and limitations.
The reviewed catalogue combines the November API with the December listings for CLAV++ and d2Earn.
The scanner and export columns show names **before** migration. A dash means no matching row.
Price counts are raw observations from the 24 December snapshot, checked for catalogue matches only.
An absent public row does not by itself establish a discovery gap.

## Reviewed deployments

| Chain | Address | Catalogue | Scanner | Public | Asset | Prices | Coverage | Copy |
| --- | --- | --- | --- | --- | --- | ---: | --- | --- |
| 1 | `0x07dff4087b43c4a759f4fc69511c26d51929daf4` | DRV++ | DRV++ | DRV++ | sUSDe | 71 | Exported | Reviewed |
| 1 | `0x09dfcf4731149582d163a763e7dd553ebc18852d` | ftUSDC | ftUSDC | — | USDC | 0 | No price rows | Reviewed |
| 1 | `0x1f7bae0549f9f0baf15d0d637900056bb9434c36` | Debasement++ | Debasement++ | — | XAUt | 22 | Non-stablecoin denomination | Reviewed |
| 1 | `0x2406aacbdf8463176deb285adaa81768415b6c7e` | HYPE++ Ethena | HYPE++ Ethena | — | USDe | 10 | Below default peak NAV threshold | Reviewed |
| 1 | `0x90a23c5cf9dd0897ced19de6a77a856c228b57c3` | d2Earn | d2Earn | d2Earn | USDC | 174 | Exported | Reviewed |
| 1 | `0xbedec0b5228f3f1b105dc0e2d309b10dc7803ba6` | CLAV++ | CLAV++ | CLAV++ | USDC | 32 | Exported | Reviewed |
| 10 | `0x20833f2e96ab236d66d18a0064e1e8171b70e22e` | Kimchi Corridor | Kimchi Corridor Vault | Kimchi Corridor Vault | USDC | 91 | Exported | Reviewed |
| 10 | `0xafd240a8e564ad34663b6c42475027ed083088a2` | Kimchi Premium | Kimchi Premium Vault | Kimchi Premium Vault | USDC | 89 | Exported | Reviewed |
| 999 | `0x0f00008223b4d4c2c466b4456df1d483743cbd60` | HGB | — | — | — | — | Epoch only, added by migration 155 | Reviewed |
| 999 | `0x140e81f8c033c0705036e55be2f2fbce43e4595c` | dgnHYPE++ | dgnHYPE++ | — | WHYPE | 13 | Non-stablecoin denomination | Reviewed |
| 999 | `0x195eb4d088f222c982282b5dd495e76dba4bc7d1` | Alpha Strategies | HYPE++ Hyperliquid | HYPE++ Hyperliquid | USD₮0 | 639 | Exported | Reviewed |
| 999 | `0x208f63a7f60c319597c05fa5ec67fde41839bad6` | texasHedge | texasHedge | texasHedge | USDC | 363 | Exported | Reviewed |
| 999 | `0x3ebb11ba6a5b61c04d1a703ea10728d519945440` | d2HYPE | d2HYPE | — | WHYPE | 853 | Non-stablecoin denomination | Reviewed |
| 999 | `0x4de611ed46aaf54a6850f97542ce7a58e7c8d0fe` | hKRAKEN | Hyperliquid KRAKEN | — | dgnUpside | 13 | Non-stablecoin denomination | Reviewed |
| 999 | `0x6bf9345b5d6b27b5cbf2e463dc5e0b2afcedc21c` | dgnVengeance | dgnUpside | — | UETH | 838 | Non-stablecoin denomination | Reviewed |
| 999 | `0x7410e69958a8ece2a51c231c8528513d4d668c7a` | USDT0 hRWA | USDT0 Hyperliquid-RWA Strategies | USDT0 Hyperliquid-RWA Strategies | USD₮0 | 562 | Exported | Reviewed |
| 999 | `0x7da637df83778704464208f092dbdbf9f386df96` | Hype EVM++ | Hype EVM++ | — | WHYPE | 13 | Non-stablecoin denomination | No supported mandate |
| 999 | `0x8ef30c5ce9a460bfae82f1f039f7c5e5427d7018` | hSOL | Hyperliquid Solana | — | USOL | 223 | Non-stablecoin denomination | Reviewed |
| 999 | `0xade27c7dec9211973278876f3819aedc28cd50ca` | USDT0 Hyperliquid-RWA Strategies | USDT0 Hyperliquid-RWA Strategies | — | USD₮0 | 0 | No price rows | Reviewed |
| 999 | `0xf44f49e6577b3934f981c6f0629d15154d2606e6` | hXXI BTC | HyperliquidTwentyOne | — | UBTC | 804 | Non-stablecoin denomination | Reviewed |
| 1116 | `0xa6c99234ebcda225ef32cefb8472363e09a51aea` | CoreSolvBTC Covered Call | — | — | — | — | Core unsupported | Reviewed |
| 4663 | `0x3a87f340c7aa52694c3dd806ba13d1b2ebf48dd8` | Global Macro | GlobalMacro | GlobalMacro | USDG | 115 | Exported | Reviewed |
| 8453 | `0x2406aacbdf8463176deb285adaa81768415b6c7e` | Alpha Strategies | HYPE++ Base | HYPE++ Base | USDC | 887 | Exported | Reviewed |
| 8453 | `0x6c05a7d2c24b48fc3c615d294fec2eb068548897` | dgnBTC v2 | dgnBTC v2 | dgnBTC v2 | USDC | 63 | Exported | Reviewed |
| 8453 | `0xafd240a8e564ad34663b6c42475027ed083088a2` | Hot7 | Hot7 | Hot7 | USDC | 216 | Exported | Reviewed |
| 42161 | `0x0178b56fea3d7b5b9f9e0cdad486522de948730f` | HyperBera.weETH | HyperBera.weETH | — | weETH | 102 | Non-stablecoin denomination | Reviewed |
| 42161 | `0x0f76de33a3679a6065d14780618b54584a3907d4` | dgnETH v2 | DegenETH | — | WETH | 107 | Non-stablecoin denomination | Reviewed |
| 42161 | `0x1176c3760af6a1dbaa5bbd0cc6cda8a2ed6b785e` | GTxD2 | GTxD2 | GTxD2 | USDC | 747 | Exported | Reviewed |
| 42161 | `0x183424d5ae5ec9fd486634bc566d0f75ad9c9109` | LYRA++ | LYRA++ | LYRA++ | USDC.e | 50 | Exported | No supported mandate |
| 42161 | `0x195a9e0f29f96d4ab2139ee1272380a4aa352890` | d2ETH | d2ETH | — | WETH | 73 | Non-stablecoin denomination | Reviewed |
| 42161 | `0x23f556f4df7a263ce68ee29659aa4ea632a6a5bc` | VERTEXMOBY++ | VERTEXMOBY++ | VERTEXMOBY++ | USDC | 50 | Exported | No supported mandate |
| 42161 | `0x27d22eb71f00495eccc89bb02c2b68e6988c6a42` | ETH++ | ETH++ | ETH++ | USDC | 134 | Exported | Reviewed |
| 42161 | `0x291344fbaac4fe14632061e4c336fe3b94c52320` | ARB++ | ARB++ | — | ARB | 158 | Non-stablecoin denomination | Reviewed |
| 42161 | `0x34f0fdd80a51dfd8ba42343c20f89217280d760e` | Dewhales v2 | DEWHALES++ v2 | DEWHALES++ v2 | USDC | 52 | Exported | No supported mandate |
| 42161 | `0x36b1939adf539a4ac94b57dbad32faecd5bcf4d0` | PlsDAO++ v2 | PlutusDaoBespokeStrategies V2 | — | ARB | 52 | Non-stablecoin denomination | No supported mandate |
| 42161 | `0x5b49d7fae00de64779ddcd6b067c8eb046bd9a0b` | GEARPENDLE++ | GEARPENDLE++ | GEARPENDLE++ | USDC | 52 | Exported | No supported mandate |
| 42161 | `0x75288264fdfea8ce68e6d852696ab1ce2f3e5004` | Alpha Strategies | HYPE++ | HYPE++ | USDC | 1001 | Exported | Reviewed |
| 42161 | `0x80c403807b1032d7cb19b6d612ce23f05a213d36` | renzoSilo++ | RENZOSILO++ | — | ezETH | 739 | Non-stablecoin denomination | No supported mandate |
| 42161 | `0x907a9f69061736ad82811cccd6add9dc4a2352a9` | wHLP | wHLP | wHLP | USDC | 55 | Exported | Reviewed |
| 42161 | `0x999a57ae7694298126a5db2e44f778ca486b14fc` | xD2e | xD2e | — | xD2 | 766 | Non-stablecoin denomination | Reviewed |
| 42161 | `0x9aa9bd7b032e527b0820c85cee89093dc33df8bd` | dgnLYRA | dgnLYRA | dgnLYRA | USDC | 57 | Exported | No supported mandate |
| 42161 | `0xab2743a3a2e06d457368e901f5f927f271fa1374` | GMX++ | GMX++ | — | GMX | 57 | Non-stablecoin denomination | Reviewed |
| 42161 | `0xac75f0c46723432a2303f2a7c7769535a179ed56` | wHYPE | wHYPE | wHYPE | USDC | 55 | Exported | Reviewed |
| 42161 | `0xb0730aa7d6e880f901b5d71a971096db56895a0f` | iARB | ARB++ v2 | — | ARB | 83 | Non-stablecoin denomination | Reviewed |
| 42161 | `0xc027ec28f76d92d4124fcbffcf6b25137a84968c` | HyperBera | HyperBera | — | SolvBTC | 187 | Non-stablecoin denomination | Reviewed |
| 42161 | `0xd1d64daeed7504ef3eb056aa2d973bd064843a84` | d2USDC v2 | d2USDC | d2USDC | USDC | 74 | Exported | Reviewed |
| 42161 | `0xeb3194d69201b04729f1a618d95519cdae24d6c0` | Test | SOSC test | — | USDC | 51 | Below default peak NAV threshold | No supported mandate |
| 42161 | `0xfddd73ecd0d0d75e902a567811a70e167a262fab` | HyperTRUMP | HyperTRUMP | HyperTRUMP | USDC | 58 | Exported | Reviewed |
| 80094 | `0x2b8d0420996a2753ef21c25c94eae9fc0c0aed1e` | Kodiak++ | Kodiak++ | — | USDC.e | 78 | Below default peak NAV threshold | Reviewed |
| 80094 | `0x36b933554782b108bb9962ac00c498acbceb706d` | HyperBERA.USDC | HyperBERA.USDC | HyperBERA.USDC | USDC.e | 3201 | Exported | Reviewed |
| 80094 | `0xace42f7e3f4672607897bf1951468031f0214359` | hBERA | hBERA | — | WBERA | 2748 | Non-stablecoin denomination | Reviewed |
| 80094 | `0xbe75c8a7e58c7901d2e128dc8d3b6de2481f1f79` | dgnBeraland | dgnBeraland | dgnBeraland | USDC.e | 3701 | Exported | Reviewed |
| 80094 | `0xbf075980792f8cc89dfb74b553acf6750a7e941b` | dgnUpside | dgnUpside | — | WETH | 912 | Non-stablecoin denomination | Reviewed |
| 80094 | `0xc4fee8c68293a63241b64e5a2ef07fcf89005dd3` | dgnOOGA | dgnOOGA | — | WBERA | 1889 | Non-stablecoin denomination | Reviewed |
| 80094 | `0xcd18006cc69c6d5fa4fd4eaf99910b58464fa3ae` | 2xBERA | 2xBERA | — | iBGT | 2108 | Non-stablecoin denomination | Reviewed |
| 80094 | `0xf650ba4303ce164e1f6b215d4cbb5e212d307056` | HyperEuler | HyperEuler | — | WBERA | 2740 | Non-stablecoin denomination | Reviewed |

## Deployments without a verified catalogue entry

The scanner classified these as D2. Preserve their existing names. Neither a similar
name nor a matching address on another chain establishes a strategy or a rename.
The public column identifies entries also present in the stablecoin export.

| Chain | Address | Scanner | Public |
| --- | --- | --- | --- |
| 1 | `0x2feb8553fe70fc99dc9417ecb096eba766ff9071` | dgnDRV TEST | — |
| 1 | `0xa20d9de40b685fc74bb34dcbf467e5687d6da6af` | CLAV++_sub | — |
| 1 | `0xc030f6fa60c2eb90643b97331c576a32518351cc` | d2Earn_sub | — |
| 1 | `0xc51971f0676c58c1156e3e08e5e66367f2aa3d1e` | dgnDRV | dgnDRV |
| 1 | `0xd6b5b7989f546b550cab11b4802a0729a13b152e` | DRV++ TEST | — |
| 1 | `0xef462ad6bbc136f23c108a5e1ca167009d1a2dae` | Debasement_sub | — |
| 10 | `0x60fdfadfef3df6d07b2d60da0c323a53273597e0` | OPtestV3-1 | — |
| 10 | `0xa20d9de40b685fc74bb34dcbf467e5687d6da6af` | Korea_sub | — |
| 10 | `0xc0ecf20da6d185589104f9e4bd00ce411ff65de2` | OPtest1 | — |
| 999 | `0x0b2833878b2e0270e29c29a3e4b14f4c749e7d14` | dgnUpside_sub | — |
| 999 | `0x1f7bae0549f9f0baf15d0d637900056bb9434c36` | HYPE++HL_sub2 | HYPE++HL_sub2 |
| 999 | `0x33ee7c4fc3afa3dc5f98201d09915a96e54ad83d` | d2HHYPE_sub2 | — |
| 999 | `0x4abfd796ae875dce0ff718395385fef474373b3a` | d2HYPE_sub | — |
| 999 | `0x4c0dc1f668169b01042789295183507a8bd74429` | HypeGoldBitcoin | — |
| 999 | `0x5326671fe77788e44c98a57298633a9b97142056` | FHL_test0904 | — |
| 999 | `0x6a798ae978a51f976ec667bdd94a9dcf81d940ed` | hUSDT0_sub | hUSDT0_sub |
| 999 | `0x6c0d05c2ca6180d525c2864b12c71cdc6c6bff95` | BTC2HYPE_sub | — |
| 999 | `0x8b8773f88816387f8aba5bef5cfc2d5e329600cb` | HYPE++_sub | HYPE++_sub |
| 999 | `0xa18fdd2ec2bacaa73634e69a74044af1c89d7355` | hSOL_sub | — |
| 999 | `0xa20d9de40b685fc74bb34dcbf467e5687d6da6af` | Global Macro PAN | Global Macro PAN |
| 999 | `0xa6c99234ebcda225ef32cefb8472363e09a51aea` | hXXI_sub | — |
| 999 | `0xae99759f7d646e827c1ee09c992542957b8331da` | FrankTestCoreBLP | — |
| 999 | `0xaf78cc817e5d485efdce8ffc4549713c7c96e144` | FHL_Test0904 | — |
| 999 | `0xbcaf82152631b2de9ed44e58eb5afef2f41418a4` | hXXI_sub2 | — |
| 999 | `0xbf4c9009069787260d0dcf9fa3fab365123060f0` | flowdesk_sub | — |
| 999 | `0xc0ecf20da6d185589104f9e4bd00ce411ff65de2` | dgnUpside_sub2 | — |
| 999 | `0xcd58314b1c87e779062769a80a85548c3b2a5b56` | Test-HB-full flow | — |
| 4663 | `0x1f7bae0549f9f0baf15d0d637900056bb9434c36` | RHtest | — |
| 4663 | `0x825216a661e05baf68c8bc8b936a135de3f149d3` | GlobalMacro_sub | GlobalMacro_sub |
| 4663 | `0xef462ad6bbc136f23c108a5e1ca167009d1a2dae` | RHtest_sub | — |
| 8453 | `0x112efa0a8e67ae4ced42040ea3674ed7b16a7695` | HYPE++BASE_sub2 | HYPE++BASE_sub2 |
| 8453 | `0x2f28d96bcbfdab0821d07d816ab1fc8660c89554` | Hot7_sub2 | — |
| 8453 | `0x3b565eccb9c3efd124d57d66b9b2aa7177803675` | base_hype++_sub | — |
| 8453 | `0x41590d06581a8ac0412978a60ceb6eaca652a685` | derbit_hype++_sub | — |
| 8453 | `0xb0af6a5dddec0112ca0994a7b36d0712962facf1` | superDegenDRV | — |
| 8453 | `0xc96009b5db3731e4024d19abfd70ff5f1e4b1e3f` | Hot7_sub | — |
| 8453 | `0xe2593fc4f0a9a89582e7d2afa6b2f0eccce7b194` | USDC | — |
| 8453 | `0xf731824690cc70c31742bdb5e5312fa2769c0c8b` | Frank v2app test | — |
| 8453 | `0xfc04f83c85e564ce3dc3a1a5adafbc4144548553` | Polyquant1 | — |
| 42161 | `0x0215edeecdabe3dfc5ec8d59337ec9b26d359088` | DEGENGRAIL | — |
| 42161 | `0x043e34fc6bc93dd75884ccda5c9918bb1e8e8e2d` | Testing | — |
| 42161 | `0x04c98977c5d5c4e98ca61bed2f7396d9269e7c0a` | Test Vault 4 | — |
| 42161 | `0x0acd08f907a96c86aeb8392f8793739c164ef874` | Samuel Vault 4 | — |
| 42161 | `0x0b2f9d2f434843b168f6c0be57008d8028ab1ee6` | renzor 2 | — |
| 42161 | `0x111e641c10fd53bb5b45acbcd8197e3cc76ec108` | Testing | — |
| 42161 | `0x17fd8c3d1e0379cf6b1dace21750e624eb9573c2` | Test | — |
| 42161 | `0x1894c9bd3e255e4f627e98c039e94c7ec6310816` | Test | — |
| 42161 | `0x1c17a39b156189bf40905425170a3ff62fb650da` | xD2 | — |
| 42161 | `0x1f1fc659e69318a5f3aab5d69aaad9c9a6245c9a` | arb-g-apex-eth | — |
| 42161 | `0x21219173ff017cd333364612764fb2579fd9b0c1` | TheDegenFund_test | TheDegenFund_test |
| 42161 | `0x2166a1a3b0f3f1defd4babc4e5e74fa18bab0032` | Testing | — |
| 42161 | `0x27be12caebc77ea5d24ede3a6b8c52557eb0dd98` | The Degen Fund | — |
| 42161 | `0x376a228d9c4a2fdcaf25c422b5eafdb41e6a0501` | Samuel Vault 4 | — |
| 42161 | `0x37823768780d98452e112e6d99b5f8d55d9ff923` | 0x Samuel Test 1 | — |
| 42161 | `0x3a89ab3af8de88839e188160a1fa5d9d442621d8` | RUGD2 | — |
| 42161 | `0x3b565eccb9c3efd124d57d66b9b2aa7177803675` | D2earnIBRK_sub | — |
| 42161 | `0x3d493db0d3d616937a930b29c57b3f654f9b41d9` | Ultra Degenerate | Ultra Degenerate |
| 42161 | `0x4052c35dc87235d11c733f3c001b57ae98de37d2` | ETH++ | — |
| 42161 | `0x41ac1a6c1389fb8e093b5d5d5a0e8d38b0a993e2` | GRAIL++ | — |
| 42161 | `0x4ada76cc8755f62508a2df65d7fafa4fd26e76c6` | d2USDC | d2USDC |
| 42161 | `0x4c0d05df344fc37f1b9e2e859e9078056770d17f` | ETH++ | — |
| 42161 | `0x4c5c987b53300f061ae5164214db0dc1c1d9a850` | Test | — |
| 42161 | `0x4d823951a8b3a614667e9cabf6948d7d0e73911d` | USDC++ | USDC++ |
| 42161 | `0x4d90bf1343844e727809b63debcf7c52d38235fd` | Test | — |
| 42161 | `0x575224c6b1fa1d26977cd651974b6d7694f30d52` | USDC++ | USDC++ |
| 42161 | `0x57bbb08395905acb6fdea1edd3533b36da3aeef7` | TV10 | — |
| 42161 | `0x57f467c9c4639b066f5a4d676cd8ed7d87c1791b` | G-TWAP_0.59_XD2 | G-TWAP_0.59_XD2 |
| 42161 | `0x5ae560bf114f474955dc14531882116e58c253d1` | Testing | — |
| 42161 | `0x5f44a7dd0a016a5ec9682df36899a781442caa43` | dgnARB | — |
| 42161 | `0x64167cd42859f64cff2aa4b63c3175ccef9659dd` | dgnHYPE | dgnHYPE |
| 42161 | `0x66a11f9ec46615ce6407b5ebdd4dd5df262c7e56` | Beraland Lotto | — |
| 42161 | `0x71ddb07aa4bd5e1b6af35c083f166326a1a32563` | Test Vault | — |
| 42161 | `0x7348925d3c63e4e61e9f5308eeec0f06eaa3bb7b` | dewhales++ | dewhales++ |
| 42161 | `0x7f737508ebc83dd336ebf4e079c967e013195758` | D2earnIBRK | D2earnIBRK |
| 42161 | `0x8324e4f05795fa5bc9172f17108146399b50a333` | Testing | — |
| 42161 | `0x864f2414a99f56e28fcc4deac520169f6e81f4ae` | DRL vault 1 | DRL vault 1 |
| 42161 | `0x88ada389375bb2d087a9fa1cabe5d0f79d1becf9` | 0xSamuel7 | — |
| 42161 | `0x893e28de8cd6f9eaf7f56adacd18ca5952e3c908` | wTRUMP | — |
| 42161 | `0x8ad1c6be844e113931c4d45cca4f4b84cfbf1ad9` | SolvBoyco | — |
| 42161 | `0x8c1ec758dd437e0b655b9160479078d1cc49cd20` | Testing | — |
| 42161 | `0x91acd32da9bea6da3751dc12ee0fbe47169349c1` | G-TWAP_0.69_XD2 | G-TWAP_0.69_XD2 |
| 42161 | `0x982b4a42f18e6cc7d007ab6a30338a6d490f1acd` | ETH++ | — |
| 42161 | `0x9ed3796cc2b0540d8967226546910db96d405315` | Beraland Lotto | — |
| 42161 | `0xa511c0486231624d1a505ee4ab7d50b741dfff2c` | SolvDRV | — |
| 42161 | `0xa520272bf782870ce0ab987fc23eb6f883c5e3ec` | x2D2 | — |
| 42161 | `0xa54c23de4481e6ae7a6c8eaef469e41b7d6af424` | ETH++ | — |
| 42161 | `0xa704b4d319c53819371b7821e79994aafe5aedf5` | Test 20 (V3 OFT A) | — |
| 42161 | `0xa76129fa50858d1d8731df0147c4961078f6b532` | Long Alts | — |
| 42161 | `0xaa499d4791d15a14413683befc15bd51f2faa0f6` | Test Vault 3 | — |
| 42161 | `0xb1898849eea2d7dd51b0ba09f2445607427e6c24` | ETH Giga Bull | — |
| 42161 | `0xb3a1c47aa1027b497189e1451365eb4fee2cd584` | Samuel Vault 3 | — |
| 42161 | `0xbb566f2218bba01a268e4b1fa1b70848eedd67b5` | OFT test luca | — |
| 42161 | `0xbe68c8b9fce054fedcf605b5c0f2c373505f407a` | GLP++ | — |
| 42161 | `0xbee7a85e28a79ad4e8fc9ae7b5d0cf2b529b62fe` | Test V0 OFT | — |
| 42161 | `0xc4647b18cd254c823314eeb88e59d08009fcd17b` | degenerate | — |
| 42161 | `0xc57c2845c7c965f8ed135af41338e42c7b1cad28` | ETH++ | — |
| 42161 | `0xc5baffd6d9b3755ea680e6c630c44a120154dc58` | ARB++ | ARB++ |
| 42161 | `0xc9a631d740822608a556ba5006cc24e349b62f44` | plsOptionsMarketMaking | — |
| 42161 | `0xcb5ca1084c4e1c2c5a62af79f379c7daf6b42482` | Testing | — |
| 42161 | `0xcfbbea43fd99126e4c0ef53e2344609d513f72b3` | PlutusDaoBespokeStrategies | — |
| 42161 | `0xd0db54d54e227584563226206e0f74a7e4ef54af` | ETH++ | ETH++ |
| 42161 | `0xdb59eed19e87b0d29b8ffd055e3807c380300777` | Test | — |
| 42161 | `0xdd196c74bc362482d6287b640dd132479df9973a` | weETHDRV | — |
| 42161 | `0xdf62acd808813f117b6869396df930c767216c9b` | WETH-vault | — |
| 42161 | `0xe618cf02793f39627e6caf05e60cdd3f1c5c7450` | Test123 | — |
| 42161 | `0xe758c6b6054c2e697032188dd78c7b8931f053c6` | 0xSamuel 2 | — |
| 42161 | `0xed80c858d43a1d043e86cf1f20384e189cf23bda` | DEGENETH | — |
| 42161 | `0xee8bbccaa590a4c087d9d2e48b92f60813ed2b43` | weETHBoyco | weETHBoyco |
| 42161 | `0xeee6e115cb08ac280fc55642a61d8adfba85dfed` | RODEO++ | RODEO++ |
| 42161 | `0xf04aecaacc79ef8fe27216a988398ac1ed87a864` | ETH++ | — |
| 42161 | `0xf41504374edb350fac08c75be277ee77c6729f44` | ETH++ | — |
| 42161 | `0xfaa03c5099be84aa8c40b9a13241995bcf215407` | 0xSamuel Test | — |
| 42161 | `0xffe8d17df0c2688974aa1866ee19d53471f65a7a` | Test Vault 1 | — |
| 43114 | `0x17fd8c3d1e0379cf6b1dace21750e624eb9573c2` | DEGENTBTC | DEGENTBTC |
| 43114 | `0x1f1fc659e69318a5f3aab5d69aaad9c9a6245c9a` | avax-glp++ | avax-glp++ |
| 43114 | `0x6387ea1a2bcc5f0715fe3737ca5277004ab07562` | DEGENBTC | — |
| 43114 | `0x7575870a62c986e139dde5c99eeb734d126d529f` | USDC++ | — |
| 43114 | `0xa0820f0934e47d6c191450f47ec6430483d1394e` | avax-glp++ | avax-glp++ |
| 43114 | `0xb501d0e58d6e6790ac1a533108c732f65886a8f4` | USDC++ | USDC++ |
| 80094 | `0x26eca524d0eb6ce02603850424c56bc42f53e54b` | Kodiak++_boyco | Kodiak++_boyco |
| 80094 | `0x6a4d2462c5f9cf21f05e441911d88d38754a1137` | dgnBeraland_boyco | dgnBeraland_boyco |
| 80094 | `0x6fc38631e72f7707fd717fb841ecad4f66749289` | dgnUpside_hyperliquid | — |
| 80094 | `0x7efe92efb73e95fe6481e9bf81bbbe8c03fe2d61` | HyperBERA.USDC_boyco | HyperBERA.USDC_boyco |
| 80094 | `0xa1e6eeabac9ffc9e73e755d9977ee5a26b7571e5` | hBERA_hyperliquid1 | — |
| 80094 | `0xb02aea359e47f25cc6fc69ba4d912ae1bf0331d9` | test recursive | — |
| 80094 | `0xc9ebd0975e7d207c2f8ca2c82007cbbafb262c8c` | HyperEuler_hyperliquid | HyperEuler_hyperliquid |
| 80094 | `0xccf785e52c3ac24af27ef3a56d9ae5923d01cbee` | 2xBERA_hyperliquid | — |
