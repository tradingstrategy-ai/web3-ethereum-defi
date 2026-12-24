# Bitget Bitwise Basis Arbitrage

- Chain Arbitrum One (42161)
- Vault address [`0x18e2e2de82de517a14d48d6da8ed3fc5ffc06227`](https://arbiscan.io/address/0x18e2e2de82de517a14d48d6da8ed3fc5ffc06227#code)
- Protocol [Ember](https://ember.so/)
- Sources [EVM contracts](https://github.com/ember-protocol/Ember-Vaults-EVM), [protocol documentation](https://learn.ember.so/), [security documentation](https://learn.ember.so/ember-protocol/security), [DefiLlama](https://defillama.com/protocol/ember)

## Attribution checked on 2 December 2026

Ember's [unfiltered multichain vault catalogue](https://vaults.api.prod.ember.so/api/v2/vaults) lists this address as Bitget Bitwise Basis Arbitrage. The [deployment manifest](https://github.com/ember-protocol/Ember-Vaults-EVM/blob/main/deployments/arbitrum-deployment.json) records the proxy and its configuration.

An onchain read at block 529,489,507 resolved the proxy to `0x1a2d55829E2dC590dcd759560b09D2DD7d409dd2` and returned `0xF93A8e3a5DC9ffEf0d091c3539B0CFc753947637` from `protocolConfig()`. Before the classifier change, the [onchain checker](../../scripts/erc-4626/check-vault-onchain.py) returned an empty feature set at block 529,489,384. The legacy classifier then in use depended on an address list that omitted this proxy. The [Trading Strategy page](https://tradingstrategy.ai/vaults/bitget-bitwise-basis-arbitrage) also showed an unknown protocol during the check.

The old metadata reader also looked only at the Ethereum catalogue. The updated adapter fetches the Arbitrum catalogue for this deployment.

## Notes

[OtterSec lists separate Ember EVM audits](https://osec.io/audits/). Audit coverage for this specific deployed implementation was not verified.

## Fees

Ember's catalogue reported `weeklyPerformanceFeeBpsE9=200000000`, `managementFeePercentE18=0`, `redemptionFeePercentageE18=500000000000000`. Ember describes how management and performance fees are reflected in the share price. [Ember fee documentation](https://learn.ember.so/ember-protocol/core-concepts)
