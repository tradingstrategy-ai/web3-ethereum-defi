"""Term Finance vault support.

Term Finance is a noncustodial fixed-rate liquidity protocol modelled on tri-party
repo arrangements common in traditional finance (TradFi). Liquidity suppliers and
takers are matched through a unique weekly auction process where liquidity takers
submit bids and suppliers submit offers to the protocol.

The protocol determines a "market clearing rate" that matches supply and demand.
Bidders who bid more than the clearing rate receive loans and lenders asking less
than the clearing rate supply liquidity.

Key features:

- Fixed-rate DeFi lending and borrowing via auctions
- Scalable transactions with no spread, no slippage, and low fees
- Collateral sits in isolated noncustodial smart contracts (repoLocker)
- No rehypothecation - collateral cannot be lent to other borrowers
- Audited by Sigma Prime with DeFi Safety score of 93%

Term Finance vaults use the Yearn V3 tokenised strategy pattern as a base,
with performance fees internalised in the share price when profits are reported.
See the `strategy-vault fee documentation
<https://developers.term.finance/periphery-contracts/curated-vaults/administration/yearn-roles-and-governance>`__.
Borrower auction charges are a separate layer.

- Homepage: https://www.term.finance/
- App: https://app.term.finance/
- Documentation: https://developers.term.finance
- GitHub: https://github.com/term-finance/term-finance-contracts
- Twitter: https://x.com/term_labs

Example vault contracts:

- Ethereum: https://etherscan.io/address/0xa10c40f9e318b0ed67ecc3499d702d8db9437228
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)


class TermFinanceVault(ERC4626Vault):
    """Term Finance vault.

    Term Finance provides fixed-rate DeFi lending via auction-based matching
    of liquidity suppliers and takers. Vaults use the Yearn V3 tokenised
    strategy pattern with fees internalised in the share price.

    - Homepage: https://www.term.finance/
    - App: https://app.term.finance/
    - Documentation: https://developers.term.finance
    - GitHub: https://github.com/term-finance/term-finance-contracts
    - Twitter: https://x.com/term_labs
    """

    def has_custom_fees(self) -> bool:
        """Term Finance vaults use internalised fee structure."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Leave the numerical management rate unknown in this reader.

        Internalised accounting does not establish a zero charge. This
        adapter does not currently read the vault's configured fee rates.

        :param block_identifier: Block retained for the common fee interface.
        :return: ``None`` for an unsupported numerical rate.
        """
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Leave the configured performance percentage unknown in this reader.

        Strategy vaults can charge reported profits through the Yearn V3
        mechanism. The absence of a numerical getter here does not make
        that charge zero or undisclosed by the vault itself.

        :param block_identifier: Block retained for the common fee interface.
        :return: ``None`` for an unsupported numerical rate.
        """
        return None

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Leave the complete Term Finance deposit floor unknown.

        Sourcify reports an exact creation and runtime match for the Ethereum
        vault at ``0xa10c40f9e318b0ed67ecc3499d702d8db9437228``. Its verified
        `src/Strategy.sol source <https://sourcify.dev/server/v2/contract/1/0xa10c40f9e318b0ed67ecc3499d702d8db9437228?fields=all>`__
        resolves to implementation ``0xbb51273d6c746910c7c06fe718f30c936170fed0``
        (the `verified TokenizedStrategy source <https://sourcify.dev/server/v2/contract/1/0xbb51273d6c746910c7c06fe718f30c936170fed0?fields=all>`__,
        ``TokenizedStrategy.sol``). That implementation rejects deposits whose
        shares round down to zero. The Term source passes ``_asset`` as the
        denomination and delegates the deposit hook to ``_deployFunds()``.
        The hook rejects all deposits while paused or deposit-locked. It then processes completed offers and matured repo tokens, then deposits
        the resulting idle asset balance into the constructor-selected
        ``YEARN_VAULT``. The nested vault can impose its own rate-dependent
        nonzero-share boundary. A read of the Term vault's ``previewMint(1)``
        alone would omit part of the actual entry path, and cleanup can change
        the amount passed to the nested deposit. The verified
        ``lib/tokenized-strategy/src/BaseStrategy.sol`` source stores the
        implementation address in the EIP-1967 slot and states that it is
        never updated. This adapter does not reproduce those state transitions,
        so it cannot report a complete scalar floor for the reviewed Ethereum
        deployment. Other chain variants need their own verified source review.

        :param block_identifier: Requested observation block.
        :return: ``None`` while the delegated deposit route has no complete
            scalar reader.
        """
        del block_identifier
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Term Finance vaults have no lock-up period."""
        return None

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Report Term Finance's direct ERC-4626 redemption timing.

        Term vaults expose the Yearn V3 redemption path without a withdrawal
        request, cooldown, or epoch. Liquidity remains dependent on the vault
        strategy. See the `Term Finance developer documentation
        <https://developers.term.finance/>`__.

        :return:
            A zero-length ``instant`` period.
        """
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get link to the Term Finance vault page.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the vault on Term Finance app.
        """
        chain_id = self.spec.chain_id
        address = self.vault_address.lower()
        return f"https://app.term.finance/vaults/{address}/{chain_id}"
