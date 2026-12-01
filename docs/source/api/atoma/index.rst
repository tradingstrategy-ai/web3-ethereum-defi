Atoma API
---------

Atoma ERC-4626 vault protocol integration.

Atoma uses the shared deposit-manager, ticket and receipt-analysis contracts.
An owner/epoch mismatch raises
:class:`eth_defi.vault.deposit_redeem.VaultRequestInvariantViolation` so an
automatic consumer cannot retry an ambiguous claim. The explicit reconciliation
methods are library tools for consumers that implement aggregate accounting;
trade-executor supports one request per trade and does not use them.

.. _atoma-minimum-deposit:

Minimum deposit
~~~~~~~~~~~~~~~

:meth:`~eth_defi.erc_4626.vault_protocol.atoma.vault.AtomaVault.fetch_minimum_deposit`
reads ``MIN_DEPOSIT()`` on the vault proxy at the requested block and
converts the raw amount using the USDC denomination token's decimals.
:meth:`~eth_defi.erc_4626.vault_protocol.atoma.deposit_redeem.AtomaDepositManager.get_min_deposit`
uses the same accessor with its default latest-state read. Deposit
requests check the minimum at the block used for execution preflight.

.. autosummary::
   :toctree: _autosummary_atoma
   :recursive:

   eth_defi.erc_4626.vault_protocol.atoma.vault
   eth_defi.erc_4626.vault_protocol.atoma.deposit_redeem
