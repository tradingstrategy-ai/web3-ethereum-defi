Pear vaults
-----------

See `Pear vaults on Trading Strategy <https://tradingstrategy.ai/vaults/protocols/pear>`__ for the vault listing and performance data.

`Pear <https://www.pear.garden/>`__ offers USDC trading vaults on HyperEVM.
Vault managers trade long and short perpetual futures on HyperCore. Each
vault has a reserve for immediate withdrawals and a queue for exits that need
capital returned from HyperCore.

Discovery uses the standard ERC-4626 deposit event. The classifier checks
``factory()`` on HyperEVM against the factory observed in all four live
deployment receipts, ``0x038b9e0eef0f926682d3a9b1918611efec9cc741``. The
address in the `published contract list <https://docs.pear.garden/smart-contracts/smart-contract-addresses>`__
differed from the factory on those deployments when checked on 20 November 2026.

Pear's NAV depends on live HyperCore precompile state. Scheduled price scans
use the standard ERC-4626 reader at ``latest`` and store the execution block
and the UTC timestamp seen by that call. Each new head sampled by the scanner
adds a point to the series. Live contract metadata also uses ``latest``.

Migration 098 imports earlier observations for the four reviewed vaults from
the `public Pear API <https://pro-gateway.pearprotocol.io/vaults>`__. It takes
the last funded observation in each UTC hour before the first hour already
covered by a verified price. Each imported row retains the source timestamp
and block. The raw price file identifies API observations as ``pear_api``
and onchain head observations as ``latest``. Scheduled scans read NAV onchain.

Curator assignments and vault descriptions come from the reviewed mandates.
The adapter reads the performance and withdrawal rates onchain. The public
vault terms specify zero entry and management fees. Pear's performance fee
crystallises at withdrawal settlement based on the investor's deposit cost.
Vault JSON identifies this as ``fee_mode: externalised`` and
``high_water_mark: investor_level``. See
:py:class:`~eth_defi.vault.fee.HighWaterMark` for how Lagoon's shared
high-water mark differs. The generic return calculator leaves Pear's net
figures unset. Applying the performance fee requires the investor's cost
basis, and applying the minimum withdrawal charge requires a redemption amount.

Vault JSON also includes the
HyperCore trading account in ``other_data.pear.hypercore_address`` and the
comptroller's minimum withdrawal charge in
``other_data.pear.minimum_withdrawal_fee``, measured in denomination tokens.
The minimum can apply even if the percentage rate is zero.
The adapter supports read-only access. Withdrawals can
require queued settlement, and account admission is recorded as unknown.

- `Vault app <https://vaults.pear.garden/>`__
- `Protocol documentation <https://docs.pear.garden/vaults>`__
- `Social updates <https://x.com/pear_protocol>`__
- `Shieldify vault audit <https://github.com/shieldify-security/audits-portfolio/blob/main/reports/PearProtocol-Vault-V2-Upgrade-Security-Review.pdf>`__
- `HyperEVM historical RPC support <https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/hyperevm/json-rpc>`__

Price units
~~~~~~~~~~~

For the four reviewed deployments, one share contains one million raw share
units. The NAV endpoint returns assets and supply in raw units and share price
scaled by 10\ :sup:`18`. On 20 November 2026 the four API prices at block
51,765,275 agreed with their reported assets divided by supply to within
0.000001 USDC per share. Onchain reads 29–30 blocks later were within
0.00005 USDC per share of those API observations. These checks compare units
across the two sources. Trading can change the valuation between blocks.
