"""Hyperdrive vault support on HyperEVM.

Hyperdrive is the premier stablecoin money market on Hyperliquid and the foundational
layer for making everything on HyperCore liquid. It is an all-in-one DeFi hub offering
spot lending markets, liquid staking of HYPE, and advanced yield strategies.

Key features:

- Supply stablecoins to earn lending APY
- Borrow stablecoins against other assets
- Liquid stake HYPE to earn staking rewards whilst using it as collateral
- Use HLP as collateral or leverage HLP to maximise HLP yield
- Automated yield strategies with portfolio-focused approach

Security:

- Audited by Enigma Dark, Bail Security, and Obsidian Audits
- Backed by Binance Labs, Hack VC, Arrington Capital, and Delphi Ventures
- Protocol suffered a $782,000 exploit in 2025 (router contract vulnerability)

HyperCore read dependency and historical scans:

Some Hyperdrive vaults value themselves from live HyperCore state instead of
plain EVM storage. The liquid staking vault
`HYPED <https://purrsec.com/address/0x4d0fF6a0DD9f7316b674Fb37993A3Ce28BEA340e>`__
(implementation ``0x6CA870794cd307243FCc8711899e46C74B2D3f2f``, verified as
``StakingVaultUpgradeable``) is the clearest case: ``totalAssets()`` walks its
staking proxies and, per proxy, staticcalls the HyperCore read precompiles
``0x...0801`` (spot balance) and ``0x...0805`` (delegator summary), preceded by
``0x...0809`` (L1 block number). ``maxDeposit()`` and ``convertToAssets()``
inherit those reads, while ``totalSupply()`` stays a pure ERC-20 storage read.

Two consequences for the scanners:

- Providers disagree wildly on what those precompile reads cost. Goldsky and
  dRPC attribute tens of millions of gas to a single ``totalAssets()``, so a
  normal historical Multicall3 batch is rejected with ``-32003``
  ``out of gas: gas required exceeds: <cap>`` for any cap, whereas Alchemy
  executes the same call in about 117k gas.
- Once a node no longer holds the matching HyperCore view, the call reverts with
  ``CoreReaderLib.ReadFailure`` (``0x18c34104``). Historical NAV for these
  vaults is therefore only readable close to the head and cannot be backfilled.

These vaults are alive and correct at the head, so they are **not** blacklisted.
See ``docs/README-hyperevm-hypercore-read-gas.md`` in the repository for the
full analysis, measurements and reproduction snippet.

- Homepage: https://hyperdrive.fi/
- App: https://app.hyperdrive.fi/earn
- Documentation: https://hyperdrive-2.gitbook.io/hyperdrive/
- Twitter: https://x.com/hyperdrivedefi
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.event_reader.multicall_batcher import HYPEREVM_CHAIN_ID

logger = logging.getLogger(__name__)

#: HYPED proxy with a Sourcify-verified staking implementation.
_HYPED_VAULT_ADDRESS = HexAddress("0x4d0ff6a0dd9f7316b674fb37993a3ce28bea340e")
#: Implementation whose deposit path has no lower amount check.
_HYPED_STAKING_IMPLEMENTATION = HexAddress("0x6ca870794cd307243fcc8711899e46c74b2d3f2f")


class HyperdriveVault(ERC4626Vault):
    """Hyperdrive vault support on HyperEVM.

    Hyperdrive is Hyperliquid's yield hub and the premier stablecoin money market
    on Hyperliquid. It enables users to supply stablecoins to earn lending APY,
    borrow stablecoins against other assets, and access liquid staking and
    yield strategies.

    The protocol provides automated yield strategies through its "Earn" product,
    which aggregates deposits into various yield-generating activities on HyperEVM.

    Note: most Hyperdrive contracts are not verified on block explorers. The
    liquid staking vault HYPED is the exception - its implementation
    0x6CA870794cd307243FCc8711899e46C74B2D3f2f is verified as
    StakingVaultUpgradeable, and reading it confirmed the HyperCore precompile
    dependency documented in the module docstring above.

    - Homepage: https://hyperdrive.fi/
    - App: https://app.hyperdrive.fi/earn
    - Documentation: https://hyperdrive-2.gitbook.io/hyperdrive/
    - Twitter: https://x.com/hyperdrivedefi
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the deposit floor for the reviewed HYPED staking proxy.

        The verified
        `StakingVaultUpgradeable implementation <https://sourcify.dev/server/v2/contract/999/0x6CA870794cd307243FCc8711899e46C74B2D3f2f?fields=sources,compilation>`__
        accepts native HYPE when assets equal the transaction value. It allows
        zero-share mints. The deposit hook rounds down to HyperCore's
        eight-decimal precision and skips zero-valued staking and delegation
        actions. Pause, maximum supply and Core account readiness govern
        availability separately.

        Check the HYPED proxy's ERC-1967 slot at the observation block.
        The other registered proxies currently use
        `0xe6038946b526c017921567d7152493d1051503d8 <https://hyperevmscan.io/address/0xe6038946b526c017921567d7152493d1051503d8#code>`__,
        `0x68499909eaa69947224837ce72aefdea79cb8b7c <https://hyperevmscan.io/address/0x68499909eaa69947224837ce72aefdea79cb8b7c#code>`__
        or `0x9a778bf8ba457fc08a34d1b8169ddaf4b95ba8d1 <https://hyperevmscan.io/address/0x9a778bf8ba457fc08a34d1b8169ddaf4b95ba8d1#code>`__.
        The source for those implementations was unavailable.

        :param block_identifier: Block at which to resolve the proxy target.
        :return: Zero in HYPE units for the reviewed implementation, or
            ``None`` for other deployments and implementations.
        """
        if self.chain_id != HYPEREVM_CHAIN_ID or self.address.lower() != _HYPED_VAULT_ADDRESS:
            return None

        implementation = fetch_eip1967_implementation(self.web3, self.address, block_identifier)
        if implementation != _HYPED_STAKING_IMPLEMENTATION:
            return None

        return Decimal(0)

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Fee structure is not publicly documented.
        """
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Fee structure is not publicly documented for Hyperdrive vaults.

        :return:
            None - fee unknown
        """
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Fee structure is not publicly documented for Hyperdrive vaults.

        :return:
            None - fee unknown
        """
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Lock-up period is not documented.
        """
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the Hyperdrive Earn page.
        """
        return "https://app.hyperdrive.fi/earn"
