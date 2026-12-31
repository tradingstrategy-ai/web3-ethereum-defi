D2 Finance API
-------------------

`D2 Finance <https://d2.finance/>`__ vault integration.

Vault names and descriptions
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``D2Vault.name`` returns the primary name from the reviewed
`D2 catalogue <https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc>`__.
The lookup uses the chain ID and contract address because different strategies
can share an address across chains. The scanner uses a local copy of the
catalogue and does not contact D2 during a scan.

``share_token.name`` retains the onchain name used for existing public URLs.
It also supplies the display name for deployments outside the catalogue.
For example, the Arbitrum vault named ``Alpha Strategies`` has the share
token name ``HYPE++``. Both descriptions are empty when there is no
verified strategy information.

Withdrawals
~~~~~~~~~~~

D2 withdrawals are epoch-based rather than cooldown-based. Public lifetime
metrics therefore export ``withdrawal_delay_type: "epoch"``, with a zero
minimum wait when the withdrawal phase is open and the current epoch duration
as the maximum normal wait.

Links
~~~~~

- `Listing <https://tradingstrategy.ai/vaults/protocols/d2-finance>`__
- `Homepage <https://d2.finance/>`__
- `Twitter <https://x.com/D2_Finance>`__
- `DefiLlama <https://defillama.com/protocol/d2-finance>`__

.. autosummary::
   :toctree: _autosummary_d2
   :recursive:

   eth_defi.erc_4626.vault_protocol.d2.vault
