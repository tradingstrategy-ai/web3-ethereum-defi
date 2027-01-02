Infinite Trading
----------------

See `Infinite Trading vaults on Trading Strategy <https://tradingstrategy.ai/vaults/protocols/infinite-trading>`__ for the vault listing and performance data.

`Infinite Trading <https://www.infinitetrading.io/>`__ operates vaults for
automated token trading, lending, liquidity provision and token indices.
Vaults issue shares in a managed portfolio on
`Chamber <https://docs.chamberfi.com/build/overview>`__, formerly dHEDGE.
See the `Infinite Trading app <https://www.infinitetrading.io/app>`__ and
`product guide <https://www.infinitetrading.io/docs>`__.

Accepted deposit assets and membership rules vary with the vault.
`Chamber's withdrawal rules <https://docs.chamberfi.com/deposit/lockup-withdrawals>`__
describe the cooldown and the distribution of underlying portfolio assets on
exit. See the `fee schedule <https://docs.chamberfi.com/deposit/fees>`__,
`Infinite Trading project code <https://github.com/InfiniteTradingProtocol/infinite-trading-protocol>`__,
`DefiLlama profile <https://defillama.com/protocol/infinite-trading-protocol>`__
and `social account <https://x.com/InfiniteTradePr>`__.

Technical risk
~~~~~~~~~~~~~~

The technical risk rating is **Low** for Infinite Trading's Chamber vaults.
The shared `Chamber V2 contracts <https://github.com/dhedge/V2-Public>`__ are
open source, and the deployed core implementations are verified across the
five supported chains. Portfolio holdings can be checked directly onchain.
The Base Bitcoin Yield vault's liquidity position, for example, is recorded
in its Aerodrome transaction. See the
`Chamber data access guide <https://docs.chamberfi.com/build/data-api#when-to-use-which>`__
and the `Aerodrome position transaction <https://basescan.org/tx/0x02bd0ac70b898c4f6f9138b1d6ee0b238e9b4a9c53229dc5756f905cfbaddd98>`__.

Independent reviews include the
`June 2024 Sherlock audit <https://github.com/sherlock-protocol/sherlock-reports/blob/main/audits/2024.06.22%20-%20Final%20-%20dHEDGE%20Audit%20Report.pdf>`__
of the V2 core contracts and selected Optimism integrations, and the
`January 2025 Santipu audit <https://github.com/santipu03/santipu03/blob/main/private-audits/dHEDGE_Aave.md#scope>`__
of the Aave withdrawal flow. The `Chamber audit inventory <https://docs.chamberfi.com/security/audits>`__
lists further reviews. Audit coverage is specific to the reviewed code and
integrations. Chamber can upgrade the shared contracts.

Onchain indexing
~~~~~~~~~~~~~~~~

The :doc:`API modules </api/infinite_trading/index>` support Chamber pools
managed by the Infinite Trading DAO, gas Safe or operations wallet on
Ethereum, Optimism, Polygon, Base and Arbitrum. The indexer attributes
factory creations and pool-local deposits and withdrawals using the current
onchain manager registry. Staking contracts, auto-compounders and third-party
vaults listed in the app use separate contracts.

When a pool joins the DAO after launch, the scanner recovers creation and
activity before the event cursor with a separate Hypersync query. A confirmed
transfer away from the DAO removes the Infinite Trading catalogue entry and
leaves historical prices intact. A failed registry call defers reconciliation
until a later scan.

Chamber reports USD NAV and outstanding shares at 18 decimals.
Historical rows use its pool summary and the fee-adjusted share price, read
together at each sample block. USD is an accounting unit. The ERC-20 share
token is the pool itself. The current fee rates, receiver membership policy
and standard cooldown are read onchain. In-kind exits and the cooldown are
part of Chamber's transaction flow. This integration provides read-only
indexing.

Optional manager descriptions come from the public
`Chamber Data API <https://docs.chamberfi.com/build/data-api>`__. The metadata
cache retains the last valid description during API errors. Reviewed
descriptions take precedence where the original text conflicts with the
documented trading rules or promises protection against losses. Onchain
discovery and valuations use the configured RPCs and Hypersync.

Historical onboarding
~~~~~~~~~~~~~~~~~~~~~

Migration 164 seeds 68 reviewed factory deployments and their indexed flow
counts. The live registry confirms which pools still belong to the DAO.
Missing or incomplete rows use onchain metadata from the reviewed blocks
on 2 January 2027.
This keeps the initial snapshot reproducible when Chamber temporarily
rejects a market price, as observed for Matic Yield on Polygon. Complete
rows are retained on retries. The scheduled scanner refreshes the catalogue.

The migration samples early USD share prices for the 12 pools with at least
$1,000 in reviewed NAV, from the first deposit up to the first existing
sample or the scheduled reader's chain cursor. Archive RPCs and dense block
timestamps are needed on all five chains.

Follow the `production migration runbook <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/.claude/docs/migration-scripts.md#production-runbook>`__.
Stop the scanner and post-processing writers, then preview and apply with
the image stamped for this change. After a successful apply, resume the
scanner and publish refreshed vault exports.
