Pallas
------

`Pallas <https://pallas.fund/>`__ operates algorithmic perpetual futures
vaults on Arbitrum and HyperEVM. The current Arbitrum vaults, Basis & Funding
and Alpha Factor, accept USDC. The earlier HyperEVM vaults, Basis Trading HIP-3
and Directional Volatility, accept USDT0, trade Hyperliquid HIP-3 perpetual
markets and are closed to new deposits.

Pallas has no public deployment registry, so each reviewed deployment is
listed by chain and address in
:py:mod:`eth_defi.erc_4626.vault_protocol.pallas.constants`. A new Pallas
deployment shows as an unknown protocol until it is added there.

The reviewed deployments are ERC-1967 upgradeable proxies over verified
``ERC7540NonCustodialTradingVaultUpgradeable`` implementations. The Arbitrum
implementation is a newer build with the same fee getters. Their public
ABI uses custom one-argument request and claim methods rather than the standard
ERC-7540 signatures. The integration therefore supports read-only vault data
and does not advertise a deposit manager.

Technical risk
~~~~~~~~~~~~~~

Trading Strategy rates Pallas's protocol technical risk as **Severe**.
The deployed vault source code is verified, but Pallas names no operating
company or team, and its `documentation <https://pallas.fund/docs/>`__ lists
internal security audits only. We found no public source repository or
development history. Each Arbitrum vault passes its capital to a Safe multisig
that needs two of five signers, read onchain in December 2026. Pallas does not
identify the signers. Authorised accounts set the share price used for deposits
and redemptions and can upgrade the vault proxies.

Fees
~~~~

The contracts expose annual management and profit-based performance fees in
basis points. Both are accrued by minting shares to the fee recipient when the
operator updates the share price or fulfils requests. The management fee is
charged pro rata by the second. The performance fee applies only to gains above
one high-water mark per share that all holders share, so the adapter reports a
``vault_shared`` high-water mark. Deposits and redemptions carry no separate
fees. Pallas can pay rebates out of its collected fee shares, which are not
reflected in the configured contract fee rates.

Links
~~~~~

- `Listing <https://tradingstrategy.ai/vaults/protocols/pallas>`__
- `Basis Trading HIP-3 vault <https://hyperevmscan.io/address/0x9b3aa83BD833123437d4efa656E7121B7F317899>`__
- `Directional Volatility vault <https://hyperevmscan.io/address/0xa642188e1345AEe1809f6db5431464b079978c68>`__
- `Basis Trading implementation <https://hyperevmscan.io/address/0xe324e4a5C9f8ea9Db2F957702d4Bb164DE3caF17#code>`__
- `Directional Volatility implementation <https://hyperevmscan.io/address/0x14FBcFD4279e326ADa2A0c682e77E9D686Bc310B#code>`__
- `Basis & Funding vault <https://arbiscan.io/address/0xc1D4534BF9520C4A8383B6103CB35113cfdFA3c1>`__
- `Alpha Factor vault <https://arbiscan.io/address/0x800d3d4094932D8A9357B311A364769668Ecf35C>`__
- `Basis & Funding implementation <https://arbiscan.io/address/0x53d11d0bfe5eb274619f01b111bdbc93c2a2b88b#code>`__
- `Twitter <https://x.com/pallas_vault>`__

.. autosummary::
   :toctree: _autosummary_pallas
   :recursive:

   eth_defi.erc_4626.vault_protocol.pallas.constants
   eth_defi.erc_4626.vault_protocol.pallas.vault
