Ember API
---------

`Ember <https://ember.so/>`__ integration.

Ember is the investment platform and infrastructure for launching, accessing,
and distributing traditional and onchain financial products through crypto capital markets.
The protocol enables issuers to tokenise and distribute products while providing investors
access to yield-bearing vaults through a unified interface.

Ember's EVM vaults follow ERC-4626 principles and use custom events:
``VaultDeposit`` instead of the standard ``Deposit`` event, and ``RequestRedeemed``/``RequestProcessed``
instead of the standard ``Withdraw`` event. Platform fees are embedded in the vault rate updates.
Deposits are synchronous, while withdrawals call ``redeemShares`` to enter a
pending queue. The Ember operator later processes the request and transfers
assets directly to its chosen receiver: there is no depositor claim transaction.
The displayed T+4 period is an offchain operator service estimate, not an
onchain settlement deadline.

Discovery and catalogue metadata
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The EVM scanner identifies Ember leads using
``getPendingWithdrawalsLength()`` and checks the standard ERC-4626 share
conversion response. Contract detection runs on every scanned EVM chain.
The legacy address list remains a chain-specific fallback for reviewed vaults.

The adapter reads the Ember catalogue for Ethereum, BNB Smart Chain, Monad,
Pharos, Base and Arbitrum using separate cache entries per chain. A deployment
on another EVM chain can still be detected onchain.

Migrations 114–116 refresh the seven reviewed catalogue rows, backfill their
initial funded price gaps where RPC state is readable, and add reviewed
strategy tags. Apply the pending migrations using the repository's numbered
migration runner before restarting the scanner.

Withdrawal timing metadata
~~~~~~~~~~~~~~~~~~~~~~~~~~

The scanner reads Ember's per-vault offchain ``withdrawalPeriodDays`` metadata
and exports it as ``estimated_settlement`` (in seconds) for backtesting. This
field is a historical or operational estimate of the queue's redemption wait,
not a promise that a request is claimable at that time. Ember does not expose
a binding contract timing bound for this lifecycle, so
``min_withdrawal_period`` and ``max_withdrawal_period`` are ``null`` and
``withdrawal_delay_type`` is ``delay``. See :doc:`../withdrawal-period-audit`
for the public export contract.

Links
~~~~~

- `Listing <https://tradingstrategy.ai/vaults/protocols/ember>`__
- `Homepage <https://ember.so/>`__
- `App <https://ember.so/earn>`__
- `Documentation <https://learn.ember.so/>`__
- `Twitter <https://x.com/EmberProtocol>`__
- `Protocol security documentation <https://learn.ember.so/ember-protocol/security>`__
- `OtterSec audit register <https://osec.io/audits/>`__ (includes Ember EVM reports)
- `DefiLlama <https://defillama.com/protocol/ember>`__
- `Example vault on Etherscan <https://etherscan.io/address/0xf3190a3ecc109f88e7947b849b281918c798a0c4>`__

.. autosummary::
   :toctree: _autosummary_ember
   :recursive:

   eth_defi.erc_4626.vault_protocol.ember.vault
   eth_defi.erc_4626.vault_protocol.ember.deposit_redeem
   eth_defi.erc_4626.vault_protocol.ember.settlement
   eth_defi.erc_4626.vault_protocol.ember.offchain_metadata
   eth_defi.erc_4626.vault_protocol.ember.tags
