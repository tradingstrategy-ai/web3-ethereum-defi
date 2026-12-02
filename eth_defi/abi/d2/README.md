# D2 Finance ABI sources

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `VaultV1Whitelisted.json` | [Sourcify exact-match source](https://sourcify.dev/server/v2/contract/42161/0x75288264FDFEA8ce68e6D852696aB1cE2f3E5004?fields=all), chain 42161, direct deployment `0x75288264FDFEA8ce68e6D852696aB1cE2f3E5004` (not a proxy) | Unrecorded for the existing file, verified against the exact-match ABI on 2026-12-02 | D2 adapter's VaultV1 calls and events |

The contract naming does not indicate a KYC or manual identity gate. Its
mapping and token-balance checks are D2 eligibility conditions, so the public
``deposit_permission`` status is ``permissionless``. Epoch timing, open dates,
lock-ups and deposit caps likewise do not alter this KYC classification.

The former Arbiscan citation for
[0x350856A672e7bF7D7327c8a5e72Ac49833DBfB75](https://sourcify.dev/server/v2/contract/42161/0x350856A672e7bF7D7327c8a5e72Ac49833DBfB75?fields=all)
resolves to a separate, direct ``VaultV2`` contract and is not the provenance
for this ABI. The Base ``VaultV3`` deployment uses a different, larger ABI and
is not covered by this file.
