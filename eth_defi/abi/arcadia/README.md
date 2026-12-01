# Arcadia ABIs

| Filename | Source | Fetched at (UTC) | Reason to fetch |
|---|---|---|---|
| `Tranche.json` | [Verified Base WETH tranche](https://sourcify.dev/server/v2/contract/8453/0x393893caeB06B5C16728bb1E354b6c36942b1382?fields=all), directly deployed | 2026-12-01T21:17:05Z | Read `previewMintAndSync()` to account for interest at the deposit block. |
| `TrancheWrapper.json` | [Verified Base WETH tranche wrapper](https://sourcify.dev/server/v2/contract/8453/0xD82BFa27D49e5a394ba371B293DaE65E9B7a8C60?fields=all), directly deployed | 2026-12-01T21:17:05Z | Read the immutable `TRANCHE()` address for wrapped deposits. |

Both files contain the full ABI. The Base deployment scope comes from the
[Arcadia creditor registry](https://docs.arcadia.finance/developers/contract-addresses/creditors).
