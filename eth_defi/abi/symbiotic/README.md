# Symbiotic ABI inventory

| Filename | Source | Fetched at (UTC) | Reason to fetch |
| --- | --- | --- | --- |
| `VaultV2.json` | [Ethereum VaultV2 implementation `0x41069a712facc421fe194caa59667456863a780e`](https://etherscan.io/address/0x41069a712facc421fe194caa59667456863a780e#code), used behind vault proxy `0x007e0B8E99c6134E81A1eAAE754460E3202cB671` | 2026-12-02T00:12:08.274799+00:00 | Read `asset()` and `delegator()` through the verified vault implementation ABI. |
| `UniversalDelegator.json` | [Ethereum UniversalDelegator implementation `0xa74f3107c29d514084ba37bc0e7650cc55fc39e4`](https://etherscan.io/address/0xa74f3107c29d514084ba37bc0e7650cc55fc39e4#code), used behind delegator proxy `0xc6017834f5838176800c6c4db8cdeb6463f33d78` | 2026-12-02T00:12:55.397130+00:00 | Read the registered adapter count and addresses at the observation block. |
