"""HypurrFi vault support.

HypurrFi is a lending market built on Hyperliquid's HyperEVM that enables users
to deposit and borrow native Hyperliquid assets for leveraged yield.

- Homepage: https://www.hypurr.fi/
- App: https://app.hypurr.fi/
- Documentation: https://docs.hypurr.fi/
- Twitter: https://twitter.com/hypurrfi
- GitHub: https://github.com/lastdotnet
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Direct HyperEVM Fraxlend pairs verified against their own deployed source.
_REVIEWED_PAIRS: frozenset[HexAddress] = frozenset(
    {
        HexAddress("0x1c5164a764844356d57654ea83f9f1b72cd10db5"),
        HexAddress("0x26672d3ef84b53ddbcd3732e9bc96c3712ad758d"),
        HexAddress("0x2c910f67dbf81099e6f8e126e7265d7595dc20ad"),
        HexAddress("0x34e3d3834b79d77d8558307535cdf4871b64bc65"),
        HexAddress("0x543dbf5c74c6fb7c14f62b1ae010a3696e22e3a0"),
        HexAddress("0x6ecbc0fbe25664c9a1f55aa773f91b77b60e860c"),
        HexAddress("0x6f344db6b76be7e110d8ad37d14d5a9f03e2db03"),
        HexAddress("0x8001e1e7b05990d22dd8cdb9737f9fe6589827ce"),
        HexAddress("0x9136199c9002af633e4d24e4d1c8cca5192d3daf"),
        HexAddress("0xaeedd5b6d42e0f077ccf3e7a78ff70b8cb217329"),
        HexAddress("0xbc3fd25d4f88d8fa4c6cc54b2eb5f623ddf5ec22"),
        HexAddress("0xcda6d421d5edb4267d99b4b66dd423ca1b8d4410"),
        HexAddress("0xdc87120ddfc236db5e48e8e0fee0c4b8c323b64b"),
    }
)


class HypurrFiVault(ERC4626Vault):
    """HypurrFi lending vault support.

    HypurrFi is a lending market on HyperEVM (Hyperliquid) that enables:

    - Deposit and borrow native Hyperliquid assets
    - Leveraged yield strategies
    - Pooled and isolated lending markets

    - `Homepage <https://www.hypurr.fi/>`__
    - `App <https://app.hypurr.fi/>`__
    - `Documentation <https://docs.hypurr.fi/>`__
    - `Example vault on HyperEVMScan <https://hyperevmscan.io/address/0x8001e1e7b05990d22dd8cdb9737f9fe6589827ce>`__

    Vault naming pattern: Names start with "hy" and end with a hyphen followed by a digit (e.g. "hyUSDXL (Purr) - 2").
    """

    def has_custom_fees(self) -> bool:
        """HypurrFi fees are internalised into the share price."""
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report zero for the reviewed HyperEVM Fraxlend pairs.

        The thirteen direct deployments share the same verified deposit
        path, as shown by the `USDXL Purr pair
        <https://hyperevmscan.io/address/0x8001e1e7b05990d22dd8cdb9737f9fe6589827ce#code>`__
        and `USDT0 Wrapped HLP pair
        <https://hyperevmscan.io/address/0x6f344db6b76be7e110d8ad37d14d5a9f03e2db03#code>`__.
        ``deposit()`` checks the receiver and upper deposit cap, rounds shares
        down, and permits a zero-share output. Each direct pair holds its
        own fixed denomination asset. Code presence at the requested block
        excludes blocks before that pair was deployed.

        :param block_identifier: State block for the reviewed deployment.
        :return: Zero denomination-token units, or ``None`` outside the
            verified deployment scope.
        """
        if self.chain_id != 999 or self.vault_address.lower() not in _REVIEWED_PAIRS:
            return None
        if block_identifier == "earliest" or not self.web3.eth.get_code(self.address, block_identifier=block_identifier):
            return None
        return Decimal(0)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """HypurrFi fees are internalised.

        Fee information not publicly documented.
        """
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """HypurrFi fees are internalised.

        Fee information not publicly documented.
        """
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """No lock-up period for HypurrFi vaults."""
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Return link to HypurrFi app.

        HypurrFi uses pooled and isolated market views.
        """
        return "https://app.hypurr.fi/markets/pooled"
