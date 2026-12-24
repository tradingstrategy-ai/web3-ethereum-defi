# Resolv ABI inventory

| Filename | Source | Fetched at (UTC) | Reason to fetch |
|---|---|---|---|
| `StUSR.json` | [Sourcify exact-match metadata for Ethereum implementation `0xba1600735a039e2b3bf1d1d2f1a7f80f45973da7`](https://sourcify.dev/server/v2/contract/1/0xba1600735a039e2b3bf1d1d2f1a7f80f45973da7?fields=sources,metadata), behind stUSR proxy `0x6c8984bc7dbbedaf4f6b2fd766f16ebb7d10aab4` | 2026-12-02 06:21 | Complete verified implementation ABI used to read `totalSupply()` and `totalShares()` at the observation block and reproduce the delegated StUSR deposit acceptance boundary. |
| `WstUSR.json` | Existing ABI committed in `5e80c595b` (`Add Resolv vault protocol support`), its original source URL and retrieval time were not recorded and are not inferred here. | Not recorded | Reused for `stUSRAddress()` on the registered wstUSR proxy. |
