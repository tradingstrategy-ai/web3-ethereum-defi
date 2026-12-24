"""Hyperlend Wrapped HLP vault support.

Wrapped HyperLiquidity Provider (WHLP) is a tokenised version of HyperLiquidity Provider (HLP).
By minting WHLP, users earn trading fees from Hyperliquid while retaining full liquidity and
DeFi composability on HyperEVM.

Key features:

- WHLP token appreciates over time as HLP yields accrue
- Users deposit USDT0 to mint WHLP
- 10% performance fee on yield
- No management fees or deposit/withdrawal fees
- Managed by Paxos Labs
- Integrated with HyperLend and Looping Collective

- Homepage: https://app.hyperlend.finance/hlp
- Documentation: https://docs.loopingcollective.org/products/wrapped-hlp
- Contract: https://hyperevmscan.io/address/0x06fd9d03b3d0f18e4919919b72d30c582f0a97e5
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: The reviewed HyperlendPair deployment on HyperEVM.
_REVIEWED_HYPERLEND_PAIR = HexAddress("0x06fd9d03b3d0f18e4919919b72d30c582f0a97e5")

#: Runtime hash of the direct HyperlendPair deployment.
_REVIEWED_HYPERLEND_PAIR_CODE_HASH = "08135a964b49f15d1743b399530594c2d84929d0aa368138902f6f998ca61651"


class WrappedHLPVault(ERC4626Vault):
    """Hyperlend Wrapped HLP vault support.

    Wrapped HyperLiquidity Provider (WHLP) is a tokenised version of HyperLiquidity Provider (HLP).
    By minting WHLP, users earn trading fees from Hyperliquid while retaining full liquidity and
    DeFi composability on HyperEVM.

    The token appreciates over time as HLP yields accrue to it. Users deposit USDT0 to mint WHLP,
    which represents a claim on the underlying HLP vault's earnings.

    - Homepage: https://app.hyperlend.finance/hlp
    - Documentation: https://docs.loopingcollective.org/products/wrapped-hlp
    - Fee documentation: https://docs.loopingcollective.org/products/wrapped-hlp
    - Contract: https://hyperevmscan.io/address/0x06fd9d03b3d0f18e4919919b72d30c582f0a97e5
    """

    @property
    def name(self) -> str:
        """Override the vault name.

        The on-chain name is generic, so we provide a more descriptive name.
        """
        return "Wrapped HLP"

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        WHLP does not charge deposit/withdrawal fees. The only fee is a 10%
        performance fee on yield.
        """
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report that the reviewed HyperlendPair has no asset amount floor.

        The `verified deployment source <https://hyperevmscan.io/address/0x06fd9d03b3d0f18e4919919b72d30c582f0a97e5#code>`__
        identifies this direct deployment as ``HyperlendPair``. Its
        `creation transaction <https://hyperevmscan.io/tx/0x85a3e7567e47ad92dddc26bdb7b6b6c5e8da24d6bb5befd3d1bb75b1b4743b86>`__
        configures USDT0 as the asset and WHLP as collateral. The concrete
        `HyperlendPair source <https://github.com/hyperlendx/hyperlend-isolated/blob/f79c79aa9787bdaee973b3f134d1345fc79e1656/contracts/HyperlendPair.sol#L17-L24>`__
        inherits its `deposit path <https://github.com/hyperlendx/hyperlend-isolated/blob/f79c79aa9787bdaee973b3f134d1345fc79e1656/contracts/HyperlendPairCore.sol#L558-L580>`__
        from ``HyperlendPairCore``. It checks the receiver and upper deposit
        limit, accrues interest, then rounds the share conversion down and
        calls `_deposit() <https://github.com/hyperlendx/hyperlend-isolated/blob/f79c79aa9787bdaee973b3f134d1345fc79e1656/contracts/HyperlendPairCore.sol#L529-L546>`__,
        which mints the result and transfers the raw asset amount without
        requiring nonzero assets or shares. The `accounting conversion
        <https://github.com/hyperlendx/hyperlend-isolated/blob/f79c79aa9787bdaee973b3f134d1345fc79e1656/contracts/libraries/VaultAccount.sol#L13-L31>`__
        has no first-deposit burn or minimum supply. The deposit path
        checks capacity and receiver eligibility separately.

        :param block_identifier: State block for the reviewed deployment.
        :return: Zero in USDT0 units, or ``None`` outside the verified scope.
        """
        if self.chain_id != 999 or self.vault_address.lower() != _REVIEWED_HYPERLEND_PAIR:
            return None
        code = self.web3.eth.get_code(self.address, block_identifier=block_identifier)
        if self.web3.keccak(code).hex() != _REVIEWED_HYPERLEND_PAIR_CODE_HASH:
            return None
        return Decimal(0)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        WHLP does not charge management fees.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        WHLP charges a 10% performance fee on yield.

        :return:
            0.1 = 10%
        """
        return 0.10

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        WHLP has no lock-up period.
        """
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the Hyperlend WHLP page.
        """
        return "https://app.hyperlend.finance/hlp"
