RPC batches
===========

``prepare_metadata_batch()`` shares fixed-block core, paused and fee inputs,
warms token metadata and fetches eligible idle balances. Consumers validate
source identity before reusing these ephemeral observations.

Euler EVK uses standard ERC-4626 inputs. On Polygon, Enzyme Blue requires a
second batch to read each denomination from the comptroller paired with the
fund at the same block. Missing inputs fall back to the adapter's own reads.

.. automodule:: eth_defi.vault.rpc_batch
   :members:

The shared regular payload default is 100 encoded subcalls. Scanner
``MULTICALL_BATCH_SIZE`` overrides propagate through preparation, admission,
classification dispatch and token warmup; known constrained-chain caps still apply.
