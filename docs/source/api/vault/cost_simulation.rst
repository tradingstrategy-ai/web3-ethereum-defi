Vault transaction cost simulation
=================================

Each direction publishes a :class:`~eth_defi.vault.cost_simulation.VaultCostStatus`
and a readable reason when measurement cannot complete. An exit that depends
on a failed setup deposit also sets ``blocked_by_entry``. The publisher keeps
fork receipt gas, chargeable gas and complete native fees in separate fields.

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
