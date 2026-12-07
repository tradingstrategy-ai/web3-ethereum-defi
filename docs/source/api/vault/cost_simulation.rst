Vault transaction cost simulation
=================================

Each direction publishes a :class:`~eth_defi.vault.cost_status.VaultCostStatus`
and a readable reason when measurement cannot complete. An exit that depends
on a failed setup deposit also sets ``blocked_by_entry``. The publisher keeps
fork receipt gas, chargeable gas and complete native fees in separate fields.

A successful direction can also publish ``fee_estimate``. This reference
records the source block, how the fee was estimated and the all-in integer
total for each fee asset. Consumers convert that integer using the supplied
precision. A null estimate records incomplete pricing. Legacy ``totals``
retain the original fork-receipt interpretation for older readers. The
existing observation database works with either format. Avalanche fees that
can be recovered from saved receipts are computed on read, so this change
requires no database migration.

The simulator prices captured calls after the fork execution deadline has
cleared. It tries ``eth_estimateGas`` on the source node at the fork block.
An upstream Arbitrum estimate includes posting. If the sender needs
fork-created state, the simulator can use fork execution gas with a
posting-only quote for the same calldata. OP Stack chains need the source
oracle's data and operator fees in addition to execution. A successful fork
route with a missing fee component remains visible with its reason. The
worker keeps a previously complete measurement when a compatible refresh
loses its fee quote. Some fee models require source estimates for every
call. For example, Monad's opcode costs differ from those on Anvil. If
fork funding or settlement makes an upstream call impossible, its fee
remains unpriced.

Reference fees describe the recorded route. Live estimates on rollups need
the current investor transaction and current fee market.

Adapters can select a fork-specific manager through
:meth:`~eth_defi.vault.base.VaultBase.get_simulation_deposit_manager` and specify
a minimum delay before the exit through
:meth:`~eth_defi.vault.deposit_redeem.VaultDepositManager.get_simulation_exit_delay_seconds`.
The delay advances the fork clock and adds no gas to the investor's transaction
costs. Queued settlement receipts are recorded separately from investor gas.

The catalogue dispatches protocol-specific interpretation of these observations
through :meth:`~eth_defi.vault.base.VaultBase.apply_cost_observations_to_export`.
The hook uses the existing export row and sticky state without making RPC calls.
Migrations can also ask the adapter whether an observation needs remeasurement
through :meth:`~eth_defi.vault.base.VaultBase.should_invalidate_cost_observation`.

.. automodule:: eth_defi.vault.cost_simulation
   :members:

.. automodule:: eth_defi.vault.cost_fee
   :members:


Guarded signing limit
---------------------

Estimate the full unsigned custody transaction with its actual sender,
value and calldata. Supply the transaction cap for the chain and sender's
fee market. Estimate each leg after its prerequisites have executed.

Use :func:`~eth_defi.vault.cost_fee.fetch_vault_gas_estimate` to obtain the
node estimate and buffered signing limit.
