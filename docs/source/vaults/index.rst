Vault protocols
===============

This section documents integrations with ERC-4626 and other tokenised EVM vault protocols.

About ERC-4626
--------------

`ERC-4626 <https://eips.ethereum.org/EIPS/eip-4626>`__ is a tokenised vault standard
that provides a common interface for yield-bearing vaults. The standard defines
a consistent API for deposit, withdrawal, and share accounting operations,
making it easier to integrate with different vault implementations.

Vault integrations
------------------

This Python package provides integrations with various tokenised vault protocols,
enabling you to:

- **Discover vaults**: Find vaults and query their features across multiple chains
- **Deposit and redeem**: Automate deposits into vaults and redemptions from your application
- **Query positions**: Check your vault positions and share balances
- **Historical data**: Read share price history, TVL, deposits, and redemptions
- **Protocol-specific features**: Handle unique characteristics like redemption delays, fees, and settlement mechanics

For the core ERC-4626 functionality shared across all vault protocols, see
:py:mod:`eth_defi.erc_4626`.

Fee metadata
------------

Every vault adapter must export the complete investor-facing fee schedule that
its authoritative onchain or documented protocol configuration makes
available: management, performance, deposit and withdrawal fees. A confirmed
disabled fee is recorded as ``0.0``; ``null`` is reserved for a fee class that
cannot be established safely. This distinction is required for meaningful net
return calculations: the metrics pipeline withholds a net result whenever a
fee that can affect an investor's return is unknown, rather than silently
treating it as zero.

Deposit manager capability metadata
-----------------------------------

Each newly scanned vault record in the public metrics JSON contains a nullable
``deposit_manager`` object. A non-null value means this library has an explicit
two-way deposit and redemption manager for that vault shape; its
``deposit_flow`` and ``redemption_flow`` values are either ``synchronous`` or
``asynchronous``. Asynchronous flows require callers to persist the returned
ticket and submit the later claim operation.

This is adapter metadata, not live availability. Before submitting a request,
consumers must use current chain state and handle a live preflight or
transaction revert, then handle the declared flow type. The field does not
assert that an account is permissioned, funded, within a vault cap, or able to
obtain redemption liquidity.

Withdrawal-period metadata
--------------------------

Public lifetime-metrics JSON records expose withdrawal timing separately from
the legacy ``lockup`` field. When a binding maximum is available, ``lockup``
is an alias of ``max_withdrawal_period``. ``min_withdrawal_period`` and
``max_withdrawal_period`` are seconds from a valid withdrawal request until
normal redemption availability, derived from smart-contract timing rules.
``withdrawal_delay_type`` is ``instant`` for a direct ERC-4626 redemption
without a protocol timing gate, ``delay`` for a request-and-claim cooldown or
an asynchronous settlement lifecycle
(for example `Gains gUSDC <https://gains.trade/vaults/gUSDC>`__ or Upshift's
`NEMO USDC Yield <https://app.upshift.finance/pools/1/0x955256B31097dDf47a9E47A95aDfDFB4460D8522>`__)
or ``epoch`` for a protocol withdrawal window (for example D2's `Texas Hedge
strategy vault <https://d2.finance/strategies/0x208f63a7f60c319597c05fa5ec67fde41839bad6>`__).
These are the values of :py:class:`eth_defi.vault.base.WithdrawalDelayType`.

``estimated_settlement`` is a separate optional backtesting field, also in
seconds. It records a curator's or operator's historical or operational
estimate of settlement cadence or a liquidity-dependent redemption wait; it is
not a contractual deadline. For example, `Lagoon's app <https://app.lagoon.finance/>`__
provides its per-vault ``averageSettlement`` metadata. Curators can settle
earlier, later, or not at all, so this value must never be used to decide
whether a request is claimable. Unlike ``estimated_settlement``, populated
``min_withdrawal_period`` and ``max_withdrawal_period`` are binding
smart-contract timing rules; neither field promises liquidity or keeper
execution. Unavailable values are ``null``.

Deposit permission metadata
---------------------------

Each vault metrics JSON record also contains the authoritative top-level
``deposit_permission`` field. Its value is normally ``whitelisted`` when the
deployed adapter has source-proven KYC, manual identity-approval or
recipient-allowlist policy, ``permissionless`` when no such account approval
is required, and ``unknown`` when the contract generation cannot be classified
safely. For EVM vault adapters, it
does not describe an open date, lock-up, pause, capacity, epoch, allowance,
token-holding requirement or liquidity state. Consumers must inspect
``whitelist.notes`` before treating a classification as source-proven.

Native perp DEX vaults have a documented compatibility exception because their
source APIs expose public deposit availability rather than KYC mechanisms. For
these synthetic vaults, ``whitelisted`` means the adapter has source-status
evidence that public participation is unavailable under its documented
protocol mapping. It does not prove that approved accounts can deposit. The
mandatory ``whitelist.notes`` qualification identifies this mapping, while
``deposit_closed_reason`` remains the availability detail.

The ``whitelist`` object is the structured form of the same status. Its
``status`` field mirrors ``deposit_permission`` and its optional ``notes``
field records a protocol-specific qualification. For the current Morpho and
Euler operating assumption, it states ``No permissioned hook checks were
performed``.

The legacy ``deposit_manager.deposit_permission`` copy remains available only
for compatibility when ``deposit_manager`` is non-null. New consumers must use
the top-level field. Sticky fallback records are always exported as
``unknown`` because their permission observation is not current.

Vault settlement event scanning
-------------------------------

The production vault scanner stores sparse asynchronous settlement events in
``vault-settlements.duckdb``. Supported Lagoon and D2 Finance vaults are scanned
as part of each successful EVM chain cycle, not as a separate all-vault
post-processing pass. The event reader queries all supported vault addresses on
the chain as one batch, chunked by block range for the JSON-RPC fallback, and
then filters the returned logs back to each vault's incremental block range.
The production chain loop uses the just-completed chain scan's end block and
cached vault metadata to select settlement ranges, avoiding an extra raw price
parquet read for each chain.
The DuckDB database also stores per-vault scan watermarks, so successful empty
event scans do not cause the same historical block range to be queried again.
During price post-processing, the cleaner reads ``vault-settlements.duckdb``
and annotates the cleaned price DataFrame with ``vault_settlement_at``. The
raw price parquet remains settlement-free; settlement markers are derived from
the sparse event database after row-level cleaning has reduced the price frame.
A failed settlement read is logged and shown in
the scanner dashboard, but it does not abort the rest of the scanner cycle or
price cleaning. If one vault cannot be prepared or decoded, the scanner skips
that vault and still stores settlement events for the other vaults in the same
chain batch.

Supported protocols
-------------------

.. toctree::
   :maxdepth: 1

   perp-dex-account-metrics
   withdrawal-period-audit

.. toctree::
   :maxdepth: 1

   aave/index
   arcus/index
   asseto/index
   axis/index
   k3/index
   flying_tulip/index
   ondo/index
   wisdomtree/index
   libeara/index
   spiko/index
   sygnum/index
   forty_acres/index
   aarna/index
   aera/index
   accountable/index
   alphaprimer/index
   altura/index
   atoma/index
   avant/index
   auto_finance/index
   basevol/index
   brink/index
   bulla/index
   cap/index
   centrifuge/index
   crystalclear/index
   csigma/index
   curvance/index
   d2_finance/index
   deltr/index
   dolomite/index
   domination/index
   ember/index
   enzyme/index
   ethena/index
   euler/index
   eth_strategy/index
   fluid/index
   forgeyields/index
   foxify/index
   franklin/index
   frankencoin/index
   frax/index
   gains/index
   nova_markets/index
   gearbox/index
   goat/index
   harvest/index
   hyperdrive_hl/index
   hyperlend/index
   hyperliquid/index
   hypurrfi/index
   infinifi/index
   inverse_finance/index
   ipor/index
   kiln/index
   veranta/index
   kiloex/index
   kinexys/index
   barker/index
   lagoon/index
   liquid_royalty/index
   llama-lend/index
   mainstreet/index
   maple/index
   mellow/index
   wstgbp/index
   midas/index
   vault_street/index
   yield_basis/index
   usyc/index
   morpho/index
   vault_morpho/index
   nashpoint/index
   nara/index
   nest/index
   pallas/index
   pear/index
   plutus/index
   renalta/index
   resolv/index
   royco/index
   antarctic/index
   infinit/index
   rysk/index
   wildcat/index
   sbold/index
   secured_finance/index
   securitize/index
   shift/index
   shift_defi/index
   superstate/index
   sentiment/index
   silo/index
   singularity/index
   sky/index
   spark/index
   spectra/index
   summer/index
   superform/index
   symbiotic/index
   t3tris/index
   theo/index
   teller/index
   term_finance/index
   threejane/index
   buoy/index
   infinite_trading/index
   tori/index
   truefi/index
   umami/index
   untangle/index
   upshift/index
   usdai/index
   usdd/index
   usdx_money/index
   yearn/index
   yieldfi/index
   yieldnest/index
   yo/index
   yuzu_money/index
   zerolend/index
