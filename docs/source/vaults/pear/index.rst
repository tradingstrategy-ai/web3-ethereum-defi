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

Fees and period returns
~~~~~~~~~~~~~~~~~~~~~~~

The adapter reads the performance and withdrawal rates onchain. The public
vault terms specify zero entry and management fees. Pear's performance fee
crystallises at withdrawal settlement based on the investor's deposit cost.
Vault JSON identifies this as ``fee_mode: externalised`` and
``high_water_mark: investor_level``. See
:py:class:`~eth_defi.vault.fee.HighWaterMark` for how Lagoon's shared
high-water mark differs.

All periods follow one investor who deposits 10,000 USDC at the first
available share price and holds the same shares. The first observation
can postdate launch if the price history is incomplete. When a net estimate
is available, the export records the deposit in ``other_data.pear.example_deposit``.

Gross returns measure the change in share price. Net returns measure the
change in what the investor could withdraw. A period starting at the first
observation uses the original deposit as its opening value. Later periods
compare full redemption proceeds at both endpoints. A flat month therefore
has a zero net return for an existing holder. A flat period starting at
the first observation includes the withdrawal charge. This distinction
matters when comparing Pear with vaults that model a new deposit in each
period. When a gain shrinks, the performance fee falls with it, so the
holder's net loss for that period can be smaller than the gross loss.

Both valuations use the latest scanned fee terms. The performance fee
applies to gains above the original deposit. The withdrawal charge is the
larger of the percentage of gross proceeds and the minimum fee.

The estimate requires a HyperEVM USDC vault with zero deposit and management
fees, known performance and withdrawal rates and a known minimum charge.
A zero opening value leaves the period's net return undefined. The usual
history requirements apply to annualised figures. Sharpe ratios use daily
share-price returns, so the export leaves ``three_months_sharpe_net`` unset.

Vault JSON fields
~~~~~~~~~~~~~~~~~

The export publishes the configured rates in ``gross_fees``.
The net schedule retains ``externalised`` in ``net_fees.fee_mode`` unless
the estimate is unavailable or only a gross monthly APY is available.
This prevents the protocol page from labelling a gross APY as fees-inclusive.
The net performance and withdrawal rates are null because applying those
charges requires the investor's deposit cost and redemption amount.

Vault JSON also includes the HyperCore trading account in
``other_data.pear.hypercore_address`` and the
comptroller's minimum withdrawal charge in
``other_data.pear.minimum_withdrawal_fee``, measured in denomination tokens.
The minimum can apply even if the percentage rate is zero.

References
~~~~~~~~~~

- `Vault app <https://vaults.pear.garden/>`__
- `Protocol documentation <https://docs.pear.garden/vaults>`__
- `Social updates <https://x.com/pear_protocol>`__
- `Shieldify vault audit <https://github.com/shieldify-security/audits-portfolio/blob/main/reports/PearProtocol-Vault-V2-Upgrade-Security-Review.pdf>`__
- `HyperEVM historical RPC support <https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/hyperevm/json-rpc>`__

Execution support
~~~~~~~~~~~~~~~~~

Trading Strategy rates Pear's protocol technical risk as **Dangerous**.
Pear's deployed vault source code is unpublished, and we could not tie
Agent Pear's running code to the version reviewed in the public audit.
See `Pear's public repositories <https://github.com/orgs/pear-protocol/repositories>`__
and the verification results below.

The adapter marks Pear deposits and withdrawals as unsupported because we
could not obtain verified source or a complete transaction ABI for the
deployed implementation. Pear can settle a withdrawal immediately or queue it
until capital returns from HyperCore. The verified interface is needed to
identify the transaction calls and reconcile the final payout.

The catalogue reports ``deposit_permission = unsupported_protocol`` and
``pear_unverified_contract_source`` as the execution reason. This status
describes the integration. Pear's onchain valuations and fee reads remain
available.

At HyperEVM block 53,301,038, the
`Agent Pear proxy <https://hyperevmscan.io/address/0x65c9f4665c7d9ce96f53aafc67796dcad46f4096#code>`__
resolved through beacon ``0xE20bfB553AFf60c0af5bd2ae1edc72E8a860FEC6`` to
implementation ``0x190e7556039EB3746A6BbB4055bfad2D51425B69``.
The 7 December 2026 verification checks returned the following results.

.. list-table::
   :header-rows: 1
   :widths: 32 68

   * - ABI source
     - Result
   * - `HyperEVMScan via the Etherscan API <https://hyperevmscan.io/address/0x190e7556039eb3746a6bbb4055bfad2d51425b69#code>`__
     - Reported that the proxy, beacon, active implementation and earlier implementation had no verified source.
   * - `Sourcify <https://sourcify.dev/server/v2/contract/999/0x190e7556039eb3746a6bbb4055bfad2d51425b69?fields=abi>`__
     - Returned no verification match for those addresses.
   * - `HypurrScan verified-contract API <https://trace.hypurrscan.io/docs/>`__
     - Returned “Contract not verified” for the proxy and active implementation.
   * - `Hyperscan <https://hyperscan.com/address/0x190e7556039eb3746a6bbb4055bfad2d51425b69>`__ and
       `Purrsec <https://purrsec.com/address/0x190e7556039eb3746a6bbb4055bfad2d51425b69>`__
     - Access returned HTTP 403, including a retry in Chromium. Verification status could not be determined.
   * - `Pear vault app <https://vaults.pear.garden/>`__ and
       `Shieldify Vault V2 review <https://github.com/shieldify-security/audits-portfolio/blob/main/reports/PearProtocol-Vault-V2-Upgrade-Security-Review.pdf>`__
     - Describe or use parts of the transaction interface. The available material could not be matched to the deployed implementation.
   * - `Solidity metadata on IPFS <https://ipfs.io/ipfs/QmbR6pkURbRSmx41rdeBeNs1GKS3kTU3a5rwjmbQT15Bcn>`__
     - The metadata CID was present in the implementation bytecode. Gateway requests were blocked, rate-limited or timed out.
   * - `Owlscan <https://owlscan.org/address/0x190e7556039eb3746a6bbb4055bfad2d51425b69>`__ and
       `Routescan <https://docs.routescan.io/api/etherscan/contracts>`__
     - Owlscan did not return a contract record at the tested API path. Routescan reported that it did not support HyperEVM.

After merging the change, run migration 129 through the
`production migration runbook <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/.claude/docs/migration-scripts.md#production-runbook>`__
to refresh the execution fields on existing HyperEVM Pear records.

Price units
~~~~~~~~~~~

For the four reviewed deployments, one share contains one million raw share
units. The NAV endpoint returns assets and supply in raw units and share price
scaled by 10\ :sup:`18`. On 20 November 2026 the four API prices at block
51,765,275 agreed with their reported assets divided by supply to within
0.000001 USDC per share. Onchain reads 29–30 blocks later were within
0.00005 USDC per share of those API observations. These checks compare units
across the two sources. Trading can change the valuation between blocks.
