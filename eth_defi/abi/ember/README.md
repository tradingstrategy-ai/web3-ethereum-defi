# Ember contract interfaces

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `EmberVault.json` | [Original Ember integration](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/755) | Unrecorded | Bind the existing Ember vault adapter. |
| `IEmberVaultEvents.json` | [Original Ember integration](https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/755) | Unrecorded | Decode Ember-specific events during vault discovery. |
| `EmberQueuedVault.json` | [Ethereum EmberVault implementation](https://sourcify.dev/server/v2/contract/1/0xd0ac2cd802604702df874bc45aee88e8884b896d?fields=abi,compilation) | 2026-12-07T11:52:05Z | Resolve the deposit queue configured by the TulipaPRWA and Enigma ONE USD proxies. |
| `EmberDepositParkingLot.json` | [Ethereum ParkingLot implementation](https://sourcify.dev/server/v2/contract/1/0xfd00acf014df2fa91ca1e55b843c2d4d32909564?fields=abi,compilation) | 2026-12-07T11:51:56Z | Build queued deposits and verify operator processing on a disposable fork. |

Sourcify reports exact matches for both implementations. At Ethereum block
26,578,131, TulipaPRWA (`0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26`) used
ParkingLot proxy `0x7a67F97F090daC34bcC510199a61E04cd6cCDF4F`. Enigma ONE USD
(`0xbfda6fb6e61bdeb2a2ce3befebbd4939d0d828aa`) used ParkingLot proxy
`0xC0E920eF95842161eA2Bf80E411dbD9B8fCb3091`.
