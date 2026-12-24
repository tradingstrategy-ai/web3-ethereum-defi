Monad native vault price publication
====================================

The scanner resolves the ERC-7528 denomination marker to MON with 18
decimals. It records share prices and total assets in MON and uses an hourly
cadence while a MON/USD conversion is unavailable. The reviewed repair holds
the affected vaults by chain and address while other Monad readers advance.

See the `rollout and numbered migration notes
<https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/docs/claude-plans/2026-12-24-monad-native-vault-denomination.md#implementation-and-rollout>`__
for the hold and release conditions.

.. automodule:: eth_defi.vault.monad_native
   :members:
