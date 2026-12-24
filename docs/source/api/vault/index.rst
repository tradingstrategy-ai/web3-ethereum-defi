Vault framework
---------------

A generic high-level Python framework to integrate different vault providers.

- Provide an abstract base class and toolkit to interact with Ethereum vault providers from Python applications

- The main use case is automated trading with vault-managed capital

- For more details see :py:class:`eth_defi.vault.base.VaultBase`

- See also ERC-4626 specific implementation :py:mod:`eth_defi.vault.erc_4626`.

Strategy-tag mapping modules keep EVM address keys as plain lowercase strings
instead of ``HexAddress(...)`` constructor calls. The shared lookup helper
normalises addresses supplied by adapters before reading these mappings.

The `vault scan manifest contract <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/docs/README-vault-scan-manifest.md>`__
describes private R2 keys, freshness timestamps and cache policy for live
strategy readiness polling.

:class:`eth_defi.vault.deposit_redeem.VaultRequestInvariantViolation` identifies
unsafe request attribution. Settlement consumers must halt on this error;
ordinary :class:`eth_defi.vault.deposit_redeem.VaultFlowUnavailable` conditions
can defer execution until the vault is ready.

:meth:`eth_defi.vault.base.VaultBase.get_fee_data` accepts an optional source
block. Reviewed metadata adapters use it to keep prepared fees and valuations
at the same numeric block while no-argument callers retain latest-state reads.

The scanner can reuse native prices and cleaned histories when their committed
inputs match. See the `scanner settings and recovery procedure
<https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/scripts/erc-4626/README-vault-scripts.md#incremental-vault-price-publication>`__
for the rollout modes and checkpoint behaviour.

Minimum deposits
~~~~~~~~~~~~~~~~

:meth:`~eth_defi.vault.base.VaultBase.fetch_minimum_deposit` is the
block-aware source for scanner metadata. Adapters should override it when
the verified deposit path establishes a vault-wide minimum. Read the
configuration and any share conversion at the supplied block. Convert the
raw amount using the denomination token's decimals. Return a ``Decimal`` in
token units, ``None`` if unknown, or zero when the only lower bound on
amount is positivity or the deposit path has no lower bound.

The scanner stores minimum deposits in its 30-day metadata tier. Each live
metadata rebuild checks the age of the last successful observation. A read
failure at expiry keeps the previous value and its observation date so the
next rebuild can retry. A failed forced refresh keeps the value and clears
its date. A change to the vault classification or denomination token also
requires a fresh read. Use a numbered migration or a forced refresh when a
change to an adapter's minimum-deposit logic needs to reach saved rows
before the tier expires.

Vault JSON exposes the scanned amount as ``minimum_deposit`` and, when a
manager is published, as ``deposit_manager.min_deposit``. These JSON numbers
use denomination-token units and may round during serialisation.
Use ``minimum_deposit_raw`` or ``deposit_manager.min_deposit_raw`` for the
exact cached observation. These fields contain the amount in the denomination
token's smallest units as a decimal integer string, for example
``"100000000"`` for 100 USDC with six decimals. A value of ``"0"`` means the
vault has no minimum, even when token decimals are unavailable. A value of
``null`` means the exact minimum is unavailable. A positive amount requires
recorded token decimals.

A ``null`` manager means the row has no published manager capability. The
reported floor applies across accounts. An account-specific rule can require
a higher amount. Account admission and available deposit capacity are separate
checks.

:meth:`~eth_defi.vault.deposit_redeem.VaultDepositManager.get_min_deposit`
uses the vault accessor to read the current minimum directly for transaction
sizing. See
:ref:`atoma-minimum-deposit` for an implementation backed by an onchain
getter. A generic `ERC-4626 <https://eips.ethereum.org/EIPS/eip-4626>`__
or `ERC-7540 <https://eips.ethereum.org/EIPS/eip-7540>`__ interface alone
leaves the minimum unknown because individual vault implementations may
add deposit rules.

.. toctree::
   :maxdepth: 1

   cost_simulation
   cost_status
   cost_report
   cost_worker
   monad_native

.. autosummary::
   :toctree: _autosummary_vault
   :recursive:

   eth_defi.vault.base
   eth_defi.vault.flow_events
   eth_defi.vault.risk
   eth_defi.vault.price_source
   eth_defi.vault.strategy_tag
   eth_defi.vault.fee
   eth_defi.vault.withdrawal_capacity
   eth_defi.vault.withdrawal_capacity_readers
   eth_defi.vault.withdrawal_capacity_refresh
   eth_defi.vault.deposit_redeem
   eth_defi.vault.deposit_admission
   eth_defi.vault.vaultdb
   eth_defi.vault.valuation
   eth_defi.vault.historical
   eth_defi.vault.incremental_cleaning
   eth_defi.vault.publication_state
   eth_defi.vault.lower_case_dict
   eth_defi.vault.mass_buyer
   eth_defi.vault.flag
   eth_defi.vault.handwritten_metadata
   eth_defi.vault.protocol_metadata
   eth_defi.vault.curator
   eth_defi.vault.curator_export
   eth_defi.vault.settlement_data
   eth_defi.vault.data_file_export
   eth_defi.vault.scan_manifest
   eth_defi.vault.top_vaults_json
   eth_defi.vault.export_post_processing
   eth_defi.vault.denomination
   eth_defi.vault.crypto_vaults
   eth_defi.vault.crypto_vault_export
   eth_defi.vault.rpc_batch
   eth_defi.vault.rpc_scan_state
   eth_defi.vault.exception
   eth_defi.vault.backup
   eth_defi.vault.duckdb_backup
