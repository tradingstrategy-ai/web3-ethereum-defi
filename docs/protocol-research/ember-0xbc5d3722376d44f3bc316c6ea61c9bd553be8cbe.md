# Bitwise Premium+

- Chain Ethereum (1)
- Vault address [`0xbc5d3722376d44f3bc316c6ea61c9bd553be8cbe`](https://etherscan.io/address/0xbc5d3722376d44f3bc316c6ea61c9bd553be8cbe#code)
- Protocol [Ember](https://ember.so/)
- Sources [EVM contracts](https://github.com/ember-protocol/Ember-Vaults-EVM), [protocol documentation](https://learn.ember.so/), [security documentation](https://learn.ember.so/ember-protocol/security), [DefiLlama](https://defillama.com/protocol/ember)

## Attribution checked on 2 December 2026

Ember's [unfiltered multichain vault catalogue](https://vaults.api.prod.ember.so/api/v2/vaults) lists this address as Bitwise Premium+ RWA. The [deployment manifest](https://github.com/ember-protocol/Ember-Vaults-EVM/blob/main/deployments/mainnet-deployment.json) records the proxy and its configuration.

An onchain read at block 26,543,260 resolved the proxy to `0xd0Ac2Cd802604702DF874Bc45AEE88E8884B896D` and returned `0x1Dc4836E5A0A95105BeE1899e3b6bbB1714480fB` from `protocolConfig()`. Before the classifier change, the [onchain checker](../../scripts/erc-4626/check-vault-onchain.py) returned an empty feature set at block 26,543,257. The legacy classifier then in use depended on an address list that omitted this proxy. The [Trading Strategy page](https://tradingstrategy.ai/vaults/bitwise-premium) also showed an unknown protocol during the check.

## Notes

[OtterSec lists separate Ember EVM audits](https://osec.io/audits/). Audit coverage for this specific deployed implementation was not verified.

## Fees

Ember's catalogue reported `weeklyPerformanceFeeBpsE9=150000000`, `managementFeePercentE18=0`, `redemptionFeePercentageE18=1000000000000000`. Ember describes how management and performance fees are reflected in the share price. [Ember fee documentation](https://learn.ember.so/ember-protocol/core-concepts)
