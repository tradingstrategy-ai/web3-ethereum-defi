# Pallas ABI inventory

| Filename | Source | Fetched at (UTC) | Reason to fetch |
|---|---|---|---|
| `ERC7540NonCustodialTradingVaultUpgradeable.json` | [Basis implementation on HyperEVMScan](https://hyperevmscan.io/address/0xe324e4a5c9f8ea9db2f957702d4bb164de3caf17#code), [Directional implementation on HyperEVMScan](https://hyperevmscan.io/address/0x14fbcfd4279e326ada2a0c682e77e9d686bc310b#code) | 2026-12-02 04:42:42 UTC (Basis), 2026-12-02 04:42:45 UTC (Directional) | Complete verified implementation ABI for the identical Basis and Directional proxy implementations, needed to read the configurable `minimumDeposit()` and confirm the request denomination. Both proxy source pages identify these implementation addresses: [Basis proxy](https://hyperevmscan.io/address/0x9b3aa83bd833123437d4efa656e7121b7f317899#code), [Directional proxy](https://hyperevmscan.io/address/0xa642188e1345aee1809f6db5431464b079978c68#code). |

Both implementation ABIs are identical (205 entries). They were retrieved from the explorer's Etherscan V2 `getsourcecode` response and saved as a complete ABI array. The implementation source declares `requestDeposit(uint256)`, `minimumDeposit`, and `depositTokenAddress`. `asset()` returns `depositTokenAddress`.
