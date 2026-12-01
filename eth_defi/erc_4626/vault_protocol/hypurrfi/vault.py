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

#: The verified HyperEVM Fraxlend pair deployed for HypurrFi.
_REVIEWED_PAIR = HexAddress("0x8001e1e7b05990d22dd8cdb9737f9fe6589827ce")

#: First block containing the reviewed pair.
_REVIEWED_PAIR_BLOCK = 2_361_770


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
        """Report the absence of a minimum on the reviewed HyperEVM Fraxlend pair.

        The explorer identifies the `verified deployment <https://hyperevmscan.io/address/0x8001e1e7b05990d22dd8cdb9737f9fe6589827ce#code>`__
        as a directly deployed FraxlendPair. Its
        `deposit path <https://github.com/FraxFinance/fraxlend/blob/2bed49d4dcc6702d92dede825c3424893517d841/src/contracts/FraxlendPairCore.sol#L547-L588>`__
        checks the deposit cap before transferring the assets and minting
        shares. It imposes no lower amount or nonzero-share check.

        :param block_identifier: State block for the reviewed deployment.
        :return: Zero denomination-token units, or None outside the verified scope.
        """
        if self.chain_id != 999 or self.vault_address.lower() != _REVIEWED_PAIR:
            return None
        if block_identifier == "earliest" or (isinstance(block_identifier, int) and block_identifier < _REVIEWED_PAIR_BLOCK):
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
