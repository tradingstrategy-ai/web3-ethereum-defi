# Ember Zodiac Treasury Plus

- Chain Monad (143)
- Vault address [`0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a`](https://monadscan.com/address/0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a#code)
- Protocol [Ember](https://ember.so/)
- Sources [EVM contracts](https://github.com/ember-protocol/Ember-Vaults-EVM), [protocol documentation](https://learn.ember.so/), [security documentation](https://learn.ember.so/ember-protocol/security), [DefiLlama](https://defillama.com/protocol/ember)

## Attribution checked on 2 December 2026

Ember's [unfiltered multichain vault catalogue](https://vaults.api.prod.ember.so/api/v2/vaults) lists this address as Zodiac Treasury Plus. The [deployment manifest](https://github.com/ember-protocol/Ember-Vaults-EVM/blob/main/deployments/monad-deployment.json) records the proxy and its configuration.

An onchain read at block 127,324,806 resolved the proxy to `0xa7bE89F2c31529eF265331Be317B41ff96E5016E` and returned `0xF93A8e3a5DC9ffEf0d091c3539B0CFc753947637` from `protocolConfig()`. Before the classifier change, the [onchain checker](../../scripts/erc-4626/check-vault-onchain.py) returned an empty feature set at block 127,324,695. The legacy classifier then in use depended on an address list that omitted this proxy. The [Trading Strategy page](https://tradingstrategy.ai/vaults/ember-zodiac-treasury-plus-2) also showed an unknown protocol during the check.

The same address is a validator on Arbitrum One. Use the chain ID when matching this vault. [Arbitrum deployment manifest](https://github.com/ember-protocol/Ember-Vaults-EVM/blob/main/deployments/arbitrum-deployment.json)

The old metadata reader only queried the Ethereum catalogue, where Zodiac's entry points to `0x518d3Fb6804B2BE9641f5712cff8C0F2b5F86afc`. The updated adapter fetches the Monad catalogue for this deployment.

## Notes

[OtterSec lists separate Ember EVM audits](https://osec.io/audits/). Audit coverage for this specific deployed implementation was not verified.

## Fees

Ember's catalogue reported `weeklyPerformanceFeeBpsE9=0`, `managementFeePercentE18=2500000000000000`, `redemptionFeePercentageE18=500000000000000`. Ember describes how management and performance fees are reflected in the share price. [Ember fee documentation](https://learn.ember.so/ember-protocol/core-concepts)
