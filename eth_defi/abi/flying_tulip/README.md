# Flying Tulip ABIs

The minimum deposit reader checks the active ERC-1967 implementation at the
requested block. The verified sftUSD implementations on Ethereum, BNB Chain
and Sonic expose the same ABI and relevant deposit rules. The reader uses
the non-proxy ftYieldWrapperV2 contracts to read the configurable amount floor.

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `EpochRewardsVault.json` | [Sourcify: Ethereum implementation](https://sourcify.dev/server/v2/contract/1/0xea95e4636badc00881f8f73a0623b0fe8627b6da?fields=abi,sources), [Sourcify: Sonic implementation](https://sourcify.dev/server/v2/contract/146/0x5aee4b34df62790581e2f2c31468ddfd7020e841?fields=abi,sources), [BscScan: BNB implementation](https://bscscan.com/address/0x1a5531176cb0055104bb3802eaa5087452d311cf#code). Proxies on [Ethereum](https://etherscan.io/address/0xeb48218a4c35c814c7678cbcae88c6ee037f7625#code), [Sonic](https://sonicscan.org/address/0xd1e5a86f1005f6356bd022c587de0f430cd2aeb1#code), [BNB](https://bscscan.com/address/0xe1716796d6bf37e4049bdb6e1150cb713800feee#code). | Sourcify 2026-12-01T23:33:38Z, BscScan 2026-12-01T23:12:20.166819+00:00 | Full ERC-4626 and `yieldWrapper()` ABI for the reviewed sftUSD proxy family. |
| `StableEpochRewardsVault.json` | [Sourcify: Ethereum implementation](https://sourcify.dev/server/v2/contract/1/0xd940d531b983557884b31fd915a1df97bebe6e09?fields=abi,sources), [Etherscan: ssftUSD proxy](https://etherscan.io/address/0x232128844e5af56fd4b3f8bf97e08ab477282ab5#code). | Sourcify ABI fetched 2026-12-01T23:33:38Z | Full implementation ABI for `MIN_SHARES`, `yieldWrapper()`, ERC-4626 conversions, and deposit-path reads. |
| `ftYieldWrapperV2.json` | [Etherscan: Ethereum wrapper](https://etherscan.io/address/0xb44a9c40efc05eb014effeac3cbed6a31f8cb87f#code), [BscScan: BNB wrapper](https://bscscan.com/address/0xbdbdee14aaa5ff7b5e58f07dfeab4af1e915aa0f#code), [SonicScan: Sonic wrapper](https://sonicscan.org/address/0x9acdce593888e52ec7cf70e3d22f0cf50682cd0b#code). | Ethereum 2026-12-01T23:14:19.863270+00:00, BNB 2026-12-01T23:14:23.281910+00:00, Sonic 2026-12-01T23:14:21.571093+00:00 | Full verified wrapper ABI for `minDepositAmount()`, `token()` and `circuitBreaker()`. |
