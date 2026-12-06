Shift DeFi
==========

See `Shift DeFi vaults on Trading Strategy <https://tradingstrategy.ai/vaults/protocols/shift-defi>`__ for the vault listing and performance data.

`Shift DeFi <https://shiftdefi.com/>`__ manages stablecoin strategies across
Ethereum and Base. The scanner registers its
`Liquid USDC Vault V1 proxy <https://etherscan.io/address/0x1d71c888961c4600cf0e31f6196b4da7fe72e4b3>`__
as ``shift-defi``. The separate :doc:`Shift Protocol integration <../shift/index>`
uses the ``shift`` slug.

The audited `Vault V1 contracts <https://docs.shiftdefi.com/dev-docs/shift-vault-v1/contract-references/vault/vault>`__
use custom ERC-20 shares and operator-settled deposit and withdrawal batches.
The reviewed implementation permits public deposit requests subject to pause
and size limits. An unreviewed proxy upgrade makes its admission status unknown.
The scanner provides read-only support for this deployment.

Valuation history
-----------------

Hypersync indexes the vault's ``DepositBatchProcessingFinished`` events.
For each priced settlement, the scanner divides the increase in reported NAV
by the shares minted for the batch, using the contract's 18-decimal NAV scale
and the share token's decimals. It keeps the final priced settlement per block
and dates it with the exact Ethereum block timestamp from the shared cache.
Rows include reported post-allocation NAV. Historical share supply and fees
are unknown from the event.

These observations measure issuance prices. They are sparse, and the reported
NAV can lag changes to the portfolio between batches. The catalogue keeps the
latest priced deposit settlement's timestamp. The vault name and descriptions
come from local first-stage metadata.

Routine scans resume from the last saved settlement so a delay in Hypersync
does not hold up the other Ethereum vaults.

Production onboarding
---------------------

With the looped scanner and other writers stopped, run the numbered
migration preview and apply using the stamped image and production procedure.
Use the configured Ethereum RPC, Hypersync credentials and the existing dense
Ethereum timestamp cache. Preview uses an isolated cache and supports
``MIGRATION_BACKFILL_BLOCKS`` for a short rehearsal.
Migration 111 seeds one catalogue row and imports missing settlements up to
the safe indexed head. It preserves any saved price at the same block. Resume
the scanner and regenerate the exports after applying.

See the :doc:`API reference <../../api/shift_defi/index>` and the
`Shift DeFi audit reports <https://docs.shiftdefi.com/security/audits>`__.

Fees and technical risk
-----------------------

The Ethereum and Base strategy containers charge a
`fee on harvested rewards <https://docs.shiftdefi.com/user-docs/invest-with-confidence/the-platform/fees>`__.
The fee reduces the amount reinvested and is already reflected in strategy
NAV. The catalogue reports the live rate when both reviewed containers agree.
It uses the configured Base RPC in addition to the Ethereum RPC. Historical
settlement rows leave the fee rate empty.

Liquid USDC has a high technical risk rating in the scanner. Its
`multisigs and one-day timelock <https://docs.shiftdefi.com/security/multisig-and-timelock>`__
govern upgrades, and users depend on operators to settle batches and on
cross-chain bridges, messaging and price oracles.
