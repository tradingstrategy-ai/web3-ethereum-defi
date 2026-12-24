Shift investor requests
=======================

.. automodule:: eth_defi.erc_4626.vault_protocol.shift.deposit_redeem
   :members:

GuardV0 version 8 registers four caller-bound investor selectors and the
denomination token approval. The guard requires the linked ERC4626Lib
validator. Custody governance can cancel an open-batch withdrawal request.
The Guard and Safe module artefacts are built from
``contracts/guard/src/GuardV0Base.sol`` and
``contracts/guard/src/lib/ERC4626Lib.sol`` with
``make guard safe-integration``.

The guarded Base fork test uses the last published oracle snapshot and funds
a shortfall for the external batch on Anvil. It verifies the custody calls
and final asset transfers for extUSD. Production oracle turnaround and batch
liquidity still require rehearsal.

Deposit reconciliation uses ordered receipts to distinguish requests with
the same owner and expiry. It checks consecutive blocks that share the
request timestamp. It compares the configured request duration at the
request block and the block used to read the pending state. A difference
raises an attribution error. This comparison can miss intermediate changes
that governance reverses before the second read.
