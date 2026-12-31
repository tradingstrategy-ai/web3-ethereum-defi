# Diagnose unavailable vault token scales

[Issue #1922](https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1922) identifies 192 deferrals after excluding ERC-7528 markers. All 20 exported entries have deployed share contracts, the saved share equals the vault, and asset() matches the saved denomination. At the final block in each scan, direct decimals() failed on all 20 and Multicall returned failure. None supports a verified scale correction from these reads. Do not invent a scale, change valuation, blacklist a deployment or rewrite any saved history.

## Implementation

- Keep the existing per-vault unavailable_price_tokens role and token contract intact. Add a separate per-vault token scale reason to the price result and scheduled outcome. Distinguish zero address, contract execution failure, undecodable return data, out-of-range token scale and share overflow. Use bounded reason codes and never store exception text. The RPC classifier must still surface transient errors. Data from a failed batch alone cannot establish a deterministic failure.
- Skip zero addresses in stateful token warmup and direct retries. A zero address cannot provide ERC-20 metadata. Do not assign a native denomination to it. Preserve legitimate verified zero decimals on real contracts, independently verified share scales, strict callers and Monad behaviour. Keep the existing successful direct recovery of ambiguous cached scales and memoise shared failures once per preparation pass. Do not add code probes in normal scanning.
- Keep existing rows, reader progress and healthy neighbours intact. No migration because no persisted unit error was confirmed. Add targeted restored-state and failure coverage including shared broken tokens, transient provider errors and journal preservation. Avoid changing native-marker pricing handled in [#1929](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1929).
- Record each reviewed address, evidence at blocks 26,697,941 (Ethereum), 74,504,405 (Base), and 536,247,486 (Arbitrum), and prior cycle overlap. Reconcile the next two completed scans per chain using chain, vault, token and role. A deferral disappearing is insufficient evidence of a restored price. Require a finite new sample with verified scale and original history intact. Escalate interface-specific cases for protocol review.

## Fable 5.2 review

We probed all 192 failing inputs. We will also inspect the first finite stored observations for earlier scale evidence. No reader is safe to resume from a historical scale alone. The 20 published cases all failed on shares and all direct failures matched the scanner's contract execution classifier. The 29 zero addresses must still appear in the deferred mapping. Record only the direct retry’s observed failure and distinguish execution errors from undecodable data. Avoid inferring absent contract code from a decoding failure. Retain the existing retry block semantics and identify the scan range separately.

Only add an in-memory result field and an optional outcome JSON key in the existing RPC metrics. No pickle, Parquet, database schema or stored valuation changes. Compare vault_rpc_operation_calls using chain, cycle, scan interval, deployment, token, role and reason. Keep the issue open until the scheduled comparison and individual adapter reviews are complete.

## Contract evidence on 24 December

The 192 vaults share 137 unique chain and token pairs. At the final included block of each scan, the failing input's decimals call returned no usable scale in every case. The scanner can avoid even attempting the three distinct zero-address lookups. The other failures require a direct confirmation during routine preparation because a batched call can run out of gas.

| Failing input | Ethereum | Base | Arbitrum | Observation |
| --- | ---: | ---: | ---: | --- |
| Share | 62 | 43 | 17 | Deployed code, failed subcall |
| Non-zero asset | 26 | 0 | 0 | Seven addresses without deployed code, empty result |
| Non-zero asset | 0 | 1 | 14 | Deployed code, failed subcall |
| Zero asset | 9 | 10 | 10 | Empty result |

All 20 published cases have the vault itself as saved share and a matching asset() read. Each direct decimals() call raised a contract execution error. The same scale probe failed at the first stored finite price and asset observation for all 20. Prior finite values alone cannot establish the unit of a share. Across all 192 histories, 100 first observations had failed scale probes and 29 returned empty data. Another 63 had no finite price and asset pair to compare.

Ethereum cycles 1802 and 1807 shared 53 deferrals with identical role and token. Base cycles 1803 and 1808 shared 53, and Arbitrum cycles 1806 and 1810 shared 38. These comparisons predate the change. The new JSON key is additive in the [RPC outcome writer](../../eth_defi/provider/rpcdb.py). No reader or price file schema changes.

## Deployment register

Published means present in the issue's 24 December export. Each group uses the block specified in the implementation section. A dash means no earlier finite observation. Check the protocol interface for a separate share token before considering any scale override. For a missing asset contract, confirm the protocol's denomination and deployment status first.

### Chain 1

| Vault | Failing token | Published | First finite block | Also deferred last cycle |
| --- | --- | --- | ---: | --- |
| `0x3c2f8c81c24c1c2acd330290431863a90f092e91` | Share at vault | Yes | 21690167 | Yes |
| `0x4f95c5ba0c7c69fb2f9340e190ccee890b3bd87c` | Share at vault | Yes | 22223567 | Yes |
| `0x537bed9200fc5a14ab56e554016753676eff12b0` | Share at vault | Yes | 25973565 | Yes |
| `0x54e14489646fd9693ea5071cb5dfeb1f5afa8f03` | Share at vault | Yes | 24585301 | Yes |
| `0x5573b8db24043bee020c36ee0df32694dffef04c` | Share at vault | Yes | 23395667 | Yes |
| `0x5fe86b1adee4b18f6a8c55ea0bdbb55e2e445159` | Share at vault | Yes | 25123801 | Yes |
| `0x7e88ac6a9c2dad21fea4de6b54c764ca4d99c05d` | Share at vault | Yes | 24028667 | Yes |
| `0xb6df89360a0bfcebde4392429e0c88d793ab676d` | Share at vault | Yes | 26182687 | Yes |
| `0x00214cd976cf180273942a21d5e12ab264c89250` | Asset `0xaaa1707a8caa8633e3cbf5c9cfdecd2d8cd0a125` | No | – | No |
| `0x0139c689b77389c22fe0d5f5f3d2cf0c18e52a36` | Asset `0x68816539b0f2b8798782808b1eba236175e8bb37` | No | – | No |
| `0x074cbe5f10d286b3d9fd6d221717d9abcad00e6e` | Asset `0x5005b8d8f3e51696b36a2b09f9b8382e38e0b6d4` | No | – | No |
| `0x0bc06d544bde62254189c3f90c1330adf0e54a1b` | Asset `0x51b479159d62fd2c0d09acd5b67bd784ebc3ea83` | No | – | No |
| `0x0e5599797d55e05a68e015eac09c44c4a483779e` | Asset `0x042540825c4cbb60fdd565d7ec5c76f43a0d3f14` | No | – | No |
| `0x1bee0072ee248a7740aabfe269eaa56765f9b466` | Asset `0x68816539b0f2b8798782808b1eba236175e8bb37` | No | – | No |
| `0x1e46b0289b7e0f710e2db8ab87800dd782d624f7` | Asset at zero address | No | 25302901 | Yes |
| `0x25d2c450078bb12d858cc86e057974fde5de55e2` | Asset at zero address | No | 21917567 | Yes |
| `0x269f7267b575cd540b7110fe28beec94ba5409da` | Asset `0x51b479159d62fd2c0d09acd5b67bd784ebc3ea83` | No | – | No |
| `0x270b7748cdf8243bfe68face7230ef0fce695389` | Asset at zero address | No | 20762567 | Yes |
| `0x32294d0268978085ace59118caaa353b0d045a3d` | Asset `0xf6a629b508a66d78afaa485eea11a2469865411b` | No | – | No |
| `0x333e3feed944e71913b34dbf5949a3b4d0f49b5c` | Asset `0x51b479159d62fd2c0d09acd5b67bd784ebc3ea83` | No | – | No |
| `0x36db039ea0d95c7c075dae630697286b619b5004` | Asset `0xaaa1707a8caa8633e3cbf5c9cfdecd2d8cd0a125` | No | – | No |
| `0x4498df397ba30494e93683c55a95f876a328287c` | Asset `0x51b479159d62fd2c0d09acd5b67bd784ebc3ea83` | No | – | No |
| `0x4ae279f0d55a7efef2f1e0d23a3c4f314b84f81c` | Asset `0x51b479159d62fd2c0d09acd5b67bd784ebc3ea83` | No | – | No |
| `0x5510e0e5dfd54984344266275e1727a5fc7cfa7e` | Asset at zero address | No | 20485067 | No |
| `0x6cd0186fb4c32b6fd23279bbe0022506958216f9` | Asset at zero address | No | 24844201 | Yes |
| `0x712baddb9e27afeb17cd2d375092c3c8ceee47ec` | Asset `0xf6a629b508a66d78afaa485eea11a2469865411b` | No | – | No |
| `0x8610b3f046b9a80dc461400bacc66d621987db5c` | Asset `0x68816539b0f2b8798782808b1eba236175e8bb37` | No | – | No |
| `0x8de966b473da55f76a7c2141ece9806acdc83fdd` | Asset `0xa820cbe6021a4c84a4b48c07aaa821566f8b64cd` | No | – | No |
| `0x924760c108dc8845e45c1738142c4af23a5592d5` | Asset `0x5005b8d8f3e51696b36a2b09f9b8382e38e0b6d4` | No | – | No |
| `0x9d259aa1ec7324c7433b89d2935b08c30f3154cb` | Asset at zero address | No | 26028465 | No |
| `0xa5a67d59d4404144b230419caaf870f3392efaac` | Asset `0x5005b8d8f3e51696b36a2b09f9b8382e38e0b6d4` | No | – | No |
| `0xab6eaeaaa53e5366a8ec4d58dfcd7a0ea546590a` | Asset `0x51b479159d62fd2c0d09acd5b67bd784ebc3ea83` | No | – | No |
| `0xc21b5a51be52a86b71a7cea5e5257d5053f5b845` | Asset `0xaaa1707a8caa8633e3cbf5c9cfdecd2d8cd0a125` | No | – | No |
| `0xcb22e1556394d28b012bd2e081a3601123e9f78a` | Asset `0x5005b8d8f3e51696b36a2b09f9b8382e38e0b6d4` | No | – | No |
| `0xcc32a50b06cadf3bc2d423f77a8b722ef464020c` | Asset at zero address | No | 16615367 | No |
| `0xd314667208680a0e83437727900756345e49121f` | Asset `0xaaa1707a8caa8633e3cbf5c9cfdecd2d8cd0a125` | No | – | No |
| `0xd9eaa3e4444709183d6c99c229ac443b02722a70` | Asset `0xf6a629b508a66d78afaa485eea11a2469865411b` | No | – | No |
| `0xda35193e40ac1ddfbaff808059241dc84de705fb` | Asset at zero address | No | 17140667 | No |
| `0xdd76fe03d4650cd6e0fd0092dc883c22559c39dc` | Asset `0x51b479159d62fd2c0d09acd5b67bd784ebc3ea83` | No | – | No |
| `0xe71392a1649d6531a96608d2aebb3bffc6042153` | Asset at zero address | No | 17484467 | No |
| `0xebfc1f3444a05bd0aad6f519abac41d745e8dacb` | Asset `0xaaa1707a8caa8633e3cbf5c9cfdecd2d8cd0a125` | No | – | No |
| `0xef6f8efaf53be32c29c7db9ee1ca01cfc20b4c2d` | Asset `0xf6a629b508a66d78afaa485eea11a2469865411b` | No | – | No |
| `0xfe93868fe9677ed407fc4f5db3b39089c2529898` | Asset `0x5005b8d8f3e51696b36a2b09f9b8382e38e0b6d4` | No | – | No |
| `0x016e074ca7304b815e29a9b9d8cf7a5603da2a5f` | Share at vault | No | 20934167 | Yes |
| `0x01a81a95aed018385e419d973937a5b997ce7f77` | Share `0x79592ee7190f105ee50d0ac6e2a0860ee96ec563` | No | – | Yes |
| `0x02c16f03e779fa9757e5c634c21e6c3c48784e92` | Share `0x3edcc2dbb06bc6df4cc3fb053d0bf197ad3f0cef` | No | – | Yes |
| `0x0447d0ad7fd6a3409b48ecbb9ddb075c1e11d735` | Share at vault | No | – | Yes |
| `0x0caeff5f43d54a2e9a43fc29a12fdc14efa24d04` | Share at vault | No | 26104665 | No |
| `0x1aa53bc4beb82adf7f5edee9e3bbf3434ad59f12` | Share at vault | No | 18990767 | Yes |
| `0x295234b7e370a5db2d2447aca83bc7448f151161` | Share at vault | No | 19119767 | Yes |
| `0x29c4bb7b1ebcc53e8cbd16480b5bae52c69806d3` | Share at vault | No | – | Yes |
| `0x36b429439ab227fab170a4dfb3321741c8815e55` | Share at vault | No | 19110767 | Yes |
| `0x3a452c7eba99bee42f8418987d2b00fc648fe717` | Share at vault | No | 24186467 | Yes |
| `0x3e63347c224e2d77458bcf2cb16a38b204c09099` | Share `0xb1b28bd283205342f7bcdcd5b5660f63ca6818d2` | No | – | Yes |
| `0x40496c4f39158da4eb32b20d86029d5ccffb5d0d` | Share at vault | No | – | Yes |
| `0x42149f0a945952f80e462ca113fbdb8ca71756c8` | Share at vault | No | – | No |
| `0x444f2fd17048b4ae220a1a47d073fb453248e7ec` | Share at vault | No | – | No |
| `0x4878f636a9aa314b776ac51a25021c44caf86bed` | Share at vault | No | 19113467 | Yes |
| `0x4d3a449e3a14addcd8ff49ff3e5e6c80760fb68c` | Share at vault | No | – | No |
| `0x5406223174100f833500b43002df77516c27177b` | Share at vault | No | 24745501 | Yes |
| `0x5c4688e5271d4dfad4e91f13b4804452aa8d326f` | Share at vault | No | 20183867 | Yes |
| `0x5f2796fb1d1485150e58a6fcdbb8dfe6c93a052a` | Share at vault | No | 26056665 | Yes |
| `0x5fbaa3a3b489199338fbd85f7e3d444dc0504f33` | Share at vault | No | 22297367 | No |
| `0x65202c541a19d903c53c985ff2ae6f3f87dad24c` | Share `0x57a20d545f3f22642850858bec70f0e90ccd3d52` | No | – | Yes |
| `0x66d53a249cdb124bc388b0f2c7e30dab56bcef01` | Share at vault | No | – | No |
| `0x6b006870c83b1cd49e766ac9209f8d68763df721` | Share at vault | No | – | Yes |
| `0x6e17a8b5d33e6dbdb9fc61d758bf554b6ad93322` | Share at vault | No | 19125767 | Yes |
| `0x6e9f8519888b9ef10393c05cc55de5c91c035b3c` | Share `0x131723c12f6e137b65125a5628cb68f030ee7ec3` | No | – | Yes |
| `0x7374d20dd9ee046f03fd67188f7d97cd9500716c` | Share at vault | No | – | Yes |
| `0x814cc6b8fd2555845541fb843f37418b05977d8d` | Share at vault | No | 18990767 | Yes |
| `0x860cc723935fc9a15ff8b1a94237a711dfef7857` | Share at vault | No | 25718564 | Yes |
| `0x8cf42b82fffa3e7714d62a2ca223acbec1eef095` | Share at vault | No | – | Yes |
| `0x8e468d8e521c485c80b3529be285f584cc220349` | Share at vault | No | – | Yes |
| `0x90e80e25abdb6205b08deba29a87f7eb039023c2` | Share at vault | No | 19113767 | Yes |
| `0x98eaf2efc9e99dd191b96fbcf6f6830309759649` | Share at vault | No | 26087865 | Yes |
| `0x9ce7de5cbbea646e1c7884162cb33224710b6e66` | Share at vault | No | – | No |
| `0xa9f8c770661bee8df2d026edb1cb6ff763c780ff` | Share at vault | No | 19113767 | Yes |
| `0xb7cefe4cb483be80c2963d3d9edb991e69ff39cf` | Share at vault | No | – | Yes |
| `0xb9caa7a6e1014eb2eb7cef6ce67e148699ea830e` | Share at vault | No | 24964501 | Yes |
| `0xc0660932c5dcad4a1409b7975d147203b1e9a2b6` | Share at vault | No | 19112867 | Yes |
| `0xc4181dc7bb31453c4a48689ce0cbe975e495321c` | Share at vault | No | 19113767 | Yes |
| `0xc6cc133477f63d9c0c53d1ef7da83fa250778db4` | Share at vault | No | 20913167 | Yes |
| `0xc8e9223cf09012c0e1920ad59618e35c84ad99f4` | Share `0xea663a469792f0e4e9cd42f1645e894c1f72d56d` | No | – | Yes |
| `0xcba428fb052b365557daf52b744dfff20d5fbedd` | Share at vault | No | – | No |
| `0xcf5ea1b38380f6af39068375516daf40ed70d299` | Share at vault | No | – | Yes |
| `0xd0ee89d82183d7ddaef14c6b4fc0aa742f426355` | Share at vault | No | 19120367 | Yes |
| `0xe192824f42ae3d643ac867774b45e8d233d86c72` | Share at vault | No | – | Yes |
| `0xe51638dad0ebaff103de9262f0c32796daa26d3d` | Share at vault | No | – | No |
| `0xe776485b4a12d50503af40dbea519671318472ed` | Share at vault | No | – | Yes |
| `0xebc80dc35a23a76a6d43fdd99578d3bbd60766d9` | Share at vault | No | 24950101 | Yes |
| `0xefaf124849b11b513c35350cd8643d29de49c2ba` | Share at vault | No | 20920667 | No |
| `0xf08943f817e1f902debc884c7b19ea5764594ac9` | Share at vault | No | – | No |
| `0xf105d659489d3b540bc2bc8a0abb9e4d398c64a8` | Share at vault | No | 26508017 | No |
| `0xf5847c47bd5cedcba797c9267f50634ceb3511a2` | Share at vault | No | – | No |
| `0xfcbe132452b6caa32addd4768db8fa02af73d841` | Share at vault | No | – | Yes |
| `0xfe2ea8de262d956e852f12de108fda57171a0a29` | Share at vault | No | 23286167 | Yes |
| `0xfe715358368416e01d3a961d3a037b7359735d5e` | Share at vault | No | 19111667 | Yes |

### Chain 8453

| Vault | Failing token | Published | First finite block | Also deferred last cycle |
| --- | --- | --- | ---: | --- |
| `0x5e72a692b7f106931dca714494c38a8f04970a6a` | Share at vault | Yes | 46879210 | Yes |
| `0x72dbaa8a09d71d09c6de0de439968e1e7c122020` | Share at vault | Yes | 47012410 | Yes |
| `0x80b8795d0f7e7a5ed5ec3d28a1026e905b99f9fe` | Share at vault | Yes | 50472807 | Yes |
| `0xa593a9bbbc65be342ff610a01e96da2eb8539ff2` | Share at vault | Yes | 28054810 | Yes |
| `0xbb05bac43017357c7ec1c3db18f34bc093962416` | Share at vault | Yes | 46171810 | Yes |
| `0xcd0772d68666055a7b8c0237ad9dcb07b37bad04` | Share at vault | Yes | 49749207 | Yes |
| `0xcf90b26f40654c7acb6a1b7c448b74e52a64062b` | Share at vault | Yes | 50053407 | Yes |
| `0xd41b62ef61bacca70c07a308523e1768cac953ef` | Share at vault | Yes | 46170010 | Yes |
| `0xd774eb74d35b231c7660c81dc87f4ac96d550cb9` | Share at vault | Yes | 45482410 | Yes |
| `0xeb3c1f6936bb4f29a40baa0fd0fe8fd70eaf651e` | Share at vault | Yes | 44789410 | Yes |
| `0xffb47dfbe36cdc33deb7d87ed2ed7165e715f987` | Share at vault | Yes | 46674010 | Yes |
| `0x0d82b189c96ebb1f44a7207e6a9cfb1e490f2869` | Asset at zero address | No | 46256410 | Yes |
| `0x365bee934c925c362e6608b28fc9ffa120dd00d2` | Asset at zero address | No | 20984410 | Yes |
| `0x636aee6946bbd338334504d01aa15b3bc4ad8c19` | Asset at zero address | No | 29579410 | Yes |
| `0x710f289199498d096078ecb3a061b24626b7992d` | Asset at zero address | No | 20984410 | Yes |
| `0x8ae7477a90c7942cc9e366649bb2b0813289111d` | Asset `0x4c36388be6f416a29c8d8eee81c771ce6be14b18` | No | 4231810 | Yes |
| `0x964c70fb3e2b0531904ac1f094d798495121235c` | Asset at zero address | No | 19080010 | Yes |
| `0xa7ef1f51012dc543e945ec3b8e05b8bc41389152` | Asset at zero address | No | 17787610 | Yes |
| `0xc3df6e91c65d17dee6dca81a71b9af339467cad8` | Asset at zero address | No | 71063211 | No |
| `0xcce7e0298011f6114ee4010024ad02d77066c4c3` | Asset at zero address | No | 17739010 | Yes |
| `0xd0d2fe7c4ad674c32ad2d103eee78b571c4e13dc` | Asset at zero address | No | 20984410 | Yes |
| `0xf1763fedb47cd26357d48037aed648c3c944c609` | Asset at zero address | No | 18050410 | Yes |
| `0x156372ca28701171e3a093c0e2b87c0a86fb90a3` | Share at vault | No | 50364807 | Yes |
| `0x15be57dfdf5c99b83ed520e95df3c52ee668b9b8` | Share at vault | No | 19974610 | Yes |
| `0x19ba57ba620a94d57b0d408d5eadb94bcdb8c69c` | Share at vault | No | 59899543 | Yes |
| `0x2cbc31d2af935663ca4df91fdf2f048ffa651e24` | Share at vault | No | 47536210 | Yes |
| `0x31c074ce1df380786388ff6637585336ce4907c7` | Share at vault | No | 63045959 | Yes |
| `0x3983c05168079ae83446464ffc1a7a8bdb2b3ce9` | Share at vault | No | 51988408 | Yes |
| `0x39b606b761a17800b322c43c2b751dbfd649ebc4` | Share at vault | No | 51300808 | Yes |
| `0x3a0c31eaaff7747119fda93799e23fb592c9c1fd` | Share at vault | No | 51619408 | Yes |
| `0x3a452c7eba99bee42f8418987d2b00fc648fe717` | Share at vault | No | 40716010 | Yes |
| `0x3fbf9ad37580ca3917f3138650a205136f5abad8` | Share at vault | No | 46213210 | Yes |
| `0x51938ecf7763906d13a53d7a7d7eeb1cd298ded3` | Share at vault | No | 44964010 | Yes |
| `0x51b80cc4ba6bc834248f290c3087df7cac83a420` | Share at vault | No | 46299610 | Yes |
| `0x54990e06b1e063253c25176b194b27471b910e67` | Share at vault | No | 44713810 | Yes |
| `0x54e14489646fd9693ea5071cb5dfeb1f5afa8f03` | Share at vault | No | 43200010 | Yes |
| `0x5cf120b13086277f83f901ea4df4fa8a45d577b0` | Share at vault | No | – | Yes |
| `0x5d84bb226a39d67d7b7a01ad0c77223a03735494` | Share at vault | No | 14713210 | Yes |
| `0x6035a4885afb603e0afe40eee28ed6ae3dc28071` | Share at vault | No | 44958610 | Yes |
| `0x6f6850a67253b606a4569614fc4ba5ef3df90a39` | Share at vault | No | 14981410 | Yes |
| `0x6fd4142be84134c5a6d45d454529a6c3c9573b61` | Share at vault | No | 35654410 | Yes |
| `0x79941ce6aec6480fb90fab878d526debb189a0df` | Share at vault | No | 42910210 | Yes |
| `0x7c04ad4188cd5cafc08609a4f42ae6d24f645941` | Share at vault | No | – | Yes |
| `0x87075e34ec1fa63f9a8c1db7546207d2f630b77e` | Share at vault | No | 44168410 | Yes |
| `0x8a160027557ed6859058997531f179fb3c20e5ac` | Share at vault | No | 46256410 | Yes |
| `0xa7d0974d9057718ac0e32c967a37b58943884699` | Share at vault | No | – | Yes |
| `0xc5a4b5531613231ea1a4f60e4df526276d82f22c` | Share at vault | No | 52537430 | Yes |
| `0xcf650cbedb8c0d4e6e7d91d55c945ac08c083877` | Share at vault | No | 46969210 | Yes |
| `0xd7d0fcdfa85d5627679d8248fd74a7556877b622` | Share at vault | No | 15967810 | Yes |
| `0xd9005cf54e7273d304ae95fb80c98dab60ce1b7e` | Share at vault | No | 51619408 | Yes |
| `0xda9aef4415fdabf592a38ec960f4d465b3619a10` | Share at vault | No | – | Yes |
| `0xdb7869ffb1e46dd86746ea7403fa2bb5caf7fa46` | Share at vault | No | 14709610 | Yes |
| `0xdc2617b3e92c84c5e7523d821addd7813d0699b1` | Share at vault | No | 44964010 | Yes |
| `0xf2952edaf6c43022e122e41c39e9d36131b74db3` | Share at vault | No | 45525610 | Yes |

### Chain 42161

| Vault | Failing token | Published | First finite block | Also deferred last cycle |
| --- | --- | --- | ---: | --- |
| `0xf3785f49a97320d90a91c6c1d9bca21c5fd5f18f` | Share at vault | Yes | 474048001 | Yes |
| `0x1d99daa92608eb3f794ed75eadde1aa4a9d74bd6` | Asset `0xc6f780497a95e246eb9449f5e4770916dcd6396a` | No | 77417921 | Yes |
| `0x25d6e2fec539e3622fb5a57c083073ae37813b93` | Asset at zero address | No | 252781121 | Yes |
| `0x4476f65a870c96621c3a67b83c8b1ec9609f251a` | Asset `0xc31e54c7a869b9fcbecc14363cf510d1c41fa443` | No | 77417921 | Yes |
| `0x56a3496ac7c361ef0f7ecaa016dc842c146208f1` | Asset at zero address | No | 252838721 | Yes |
| `0x599d459dafa5f8058de9d1bc280672a64e921191` | Asset at zero address | No | 314672321 | Yes |
| `0x5fbac70c2787fe0b1b96e9a3f9172143a4a8788a` | Asset `0x2f5e87c9312fa29aed5c179e456625d79015299c` | No | 77417921 | Yes |
| `0x6b14effec7878ab8fee89c5334b13341a92c5573` | Asset at zero address | No | 252824321 | Yes |
| `0x6f550294c28d15878a0f30e68dbb4ab92bdcf4ec` | Asset at zero address | No | 252824321 | Yes |
| `0x781e3088f63b937c130579e3130dc08440755c94` | Asset `0xc31e54c7a869b9fcbecc14363cf510d1c41fa443` | No | 63349121 | Yes |
| `0x7866d10e63fd15a43ee78c1050ad829dc303f010` | Asset `0xc31e54c7a869b9fcbecc14363cf510d1c41fa443` | No | 88909121 | Yes |
| `0x9c551ff974297ebf60ab0bac32738052ac678289` | Asset `0xc31e54c7a869b9fcbecc14363cf510d1c41fa443` | No | 77374721 | Yes |
| `0xad55d3877fab9eb3e4fa0f2275f31d5860de4033` | Asset `0x8e295789c9465487074a65b1ae9ce0351172393f` | No | 125600321 | Yes |
| `0xafcdfd2da024d9e96901450e269beddea6644bac` | Asset `0xc31e54c7a869b9fcbecc14363cf510d1c41fa443` | No | 122417921 | Yes |
| `0xb58cd9d1c2ab44853c56c52e3131c9f51066f860` | Asset `0xc31e54c7a869b9fcbecc14363cf510d1c41fa443` | No | 65739521 | Yes |
| `0xbb648be67d909a70e81f1fb608ce673aa812f071` | Asset at zero address | No | 252824321 | Yes |
| `0xc8f7a5c2d1ff75721a8ec574b618379b8b74e3e6` | Asset at zero address | No | 252809921 | Yes |
| `0xca7194e450cbd5b75e45c2af061acc06f0027f05` | Asset `0xc31e54c7a869b9fcbecc14363cf510d1c41fa443` | No | 74609921 | Yes |
| `0xd2dd51f0a1f22836e3d94c2ed0f2d04ee74ec577` | Asset `0x2f5e87c9312fa29aed5c179e456625d79015299c` | No | 89038721 | Yes |
| `0xd8f885e2b8fc2cb590c83bd729e24e1b3bf0cfec` | Asset `0xc6f780497a95e246eb9449f5e4770916dcd6396a` | No | 89053121 | Yes |
| `0xdc6d4872390e38e7c9577a64eaafd15af724e1ec` | Asset at zero address | No | 252838721 | Yes |
| `0xe08dbba9d0b9c8ed9bbbf9396976df91dbb62586` | Asset `0x2f5e87c9312fa29aed5c179e456625d79015299c` | No | 124736321 | Yes |
| `0xe2567901559fc75903cfead2f147ba65940c06b7` | Asset at zero address | No | 252809921 | Yes |
| `0xf1359b027fe3df7bfdfd47d8ddb41de19d783957` | Asset `0xc6f780497a95e246eb9449f5e4770916dcd6396a` | No | 124750721 | Yes |
| `0xfc2916484b6515f4d6944ac32d313d3da42a99a7` | Asset at zero address | No | 252853121 | Yes |
| `0x0ca9b00561df774f1de7c9134676cd30600aeb46` | Share at vault | No | 478411201 | Yes |
| `0x1b7c47643f02b4d1a80a5144cf7e2ff79972a33b` | Share at vault | No | – | Yes |
| `0x2b05f8e1cacc6974fd79a673a341fe1f58d27266` | Share at vault | No | – | No |
| `0x3a452c7eba99bee42f8418987d2b00fc648fe717` | Share at vault | No | 434941121 | Yes |
| `0x4dd2a5e8b1e250e455024a90eefd92d6976556ce` | Share at vault | No | – | Yes |
| `0x54e14489646fd9693ea5071cb5dfeb1f5afa8f03` | Share at vault | No | 482473660 | Yes |
| `0x5c077cc797b2b0c2ea99c0583e096c243cea9db0` | Share at vault | No | – | No |
| `0x68ab23493c687196bd1c6be00e7f17b50a07df6b` | Share at vault | No | – | Yes |
| `0x7d3a88d5db5263bff1169b308f310b2713c9d779` | Share at vault | No | 382625921 | Yes |
| `0xa1a4d80a97ab0554171eda5466fa45f1f8e4025f` | Share at vault | No | 365288321 | Yes |
| `0xb47cd57eb0597a1aabb72418163d6d6d71b580c7` | Share at vault | No | 488132860 | Yes |
| `0xca544adbdf17dd10a428b7cd80e87cd2bc455357` | Share at vault | No | 382611521 | Yes |
| `0xd2a285b75ba15fc9269acc2f4f51a4fe97099887` | Share at vault | No | – | No |
| `0xd5c426c7d465a7ea22dbf2ad1e1a604dc028dee4` | Share at vault | No | 464187521 | Yes |
| `0xdb83a6a7b2912259eeaa3a3cae9582f6658a38d7` | Share at vault | No | 469342721 | Yes |
| `0xebc80dc35a23a76a6d43fdd99578d3bbd60766d9` | Share at vault | No | 469472321 | Yes |

## Integration check

After a local merge with #1929, all 77 reader batching and freshness cases passed. The optional reason key can be absent, including for a native marker awaiting deployment review. Use the existing role and address mapping as the complete deferred set. Historical scans construct a new multicaller per invocation.

## Reading the scheduled outcome

Join `unavailable_price_token_reasons` to `unavailable_price_tokens` by normalised vault address within the same chain result. `undecodable_return_data` describes a failed read and does not establish whether the contract has code. `unsupported_native_denomination` applies when the native asset policy cannot resolve the marker for that deployment, including deployments deferred in #1921. A missing reason in an older outcome means it was unrecorded. The scale limits are 0–99 for denomination tokens and 0–77 for shares. The share limit keeps one whole share representable in a uint256.

`Skipped zero-address token probes` appears once per preparation pass that omits a zero-address input. The deferral warning contains the token role and reason for each affected vault.
