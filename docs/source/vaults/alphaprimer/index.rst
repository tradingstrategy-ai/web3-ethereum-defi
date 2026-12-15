AlphaPrimer API
===============

See `AlphaPrimer vaults on Trading Strategy <https://tradingstrategy.ai/vaults/protocols/alphaprimer>`__ for the vault listing and performance data.

`AlphaPrimer <https://alphaprimer.com/>`__ runs DeFi Autopilot, a USDC vault on
Arbitrum. A bot lends all the deposits on one of Aave V3, Compound V3 and Fluid,
and moves them when another market pays at least two percentage points more.

The vault is a synchronous ERC-4626 vault behind an upgradeable proxy. It is the
protocol's only deployment, so the library classifies it by address. A new
AlphaPrimer vault must be added to the reviewed constants, or it will show as an
unknown protocol.

Deposits and redemptions use the standard
:py:class:`~eth_defi.erc_4626.deposit_redeem.ERC4626DepositManager`. The
minimum deposit is 1 USDC and there is no account allow-list. The adapter
reports both facts only while the proxy runs the reviewed version 3.5.2
implementation.

The management and performance fees are read onchain and are already deducted
from the share price. The share price started at about 3 USDC because of rounding
while the team tested the empty vault, not because of earlier yield.

- `Homepage <https://alphaprimer.com/>`__
- `Application <https://app.alphaprimer.com/>`__
- `Source code and documentation <https://github.com/alphaprimer-research/defi-autopilot>`__
- `Fees <https://github.com/alphaprimer-research/defi-autopilot#key-features>`__
- `Security review <https://github.com/alphaprimer-research/defi-autopilot/blob/main/security/SECURITY_REVIEW.md>`__ (the reviewer is not named)
- `Vault contract <https://arbiscan.io/address/0x87Ef5c25203886b1026ad907E7f84fBAABdF1fa9>`__
- `DefiLlama <https://defillama.com/protocol/alphaprimer>`__
- `X <https://x.com/AlphaPrimer_R>`__

.. autosummary::
   :toctree: _autosummary_alphaprimer

   eth_defi.erc_4626.vault_protocol.alphaprimer.vault
   eth_defi.erc_4626.vault_protocol.alphaprimer.constants
   eth_defi.erc_4626.vault_protocol.alphaprimer.tags
