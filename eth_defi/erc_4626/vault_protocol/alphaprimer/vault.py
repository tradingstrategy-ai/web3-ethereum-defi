"""AlphaPrimer DeFi Autopilot vault support.

`AlphaPrimer <https://alphaprimer.com/>`__ runs one USDC vault on Arbitrum. A
bot places all the deposits on whichever of Aave V3, Compound V3 and Fluid
pays the best lending rate.

The vault is a UUPS proxy, meaning its owner can replace the implementation
code. It has one deployment, so it is classified by address in
:data:`eth_defi.erc_4626.classification.HARDCODED_PROTOCOLS` instead of adding
a probe call to every scanned vault.

.. note::

    The share price starts at about 3 USDC, not 1 USDC. The team emptied the
    vault several times while testing it on 2026-10-13. Each full exit left a
    few raw units of rounding dust, which repriced the next first deposit and
    moved the share price between 1, 2 and 3 USDC without any yield. The last
    restart was at block 514,347,159. Ignore earlier prices in any backfill.

- `App <https://app.alphaprimer.com/>`__
- `Source code <https://github.com/alphaprimer-research/defi-autopilot>`__
- `Vault proxy <https://arbiscan.io/address/0x87Ef5c25203886b1026ad907E7f84fBAABdF1fa9>`__
- `Reviewed implementation <https://arbiscan.io/address/0x4e2DC401A2c825bDE8e8352De7b068d6fa7758c2#code>`__
"""

import datetime
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier
from web3.contract import Contract

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.alphaprimer.constants import ALPHAPRIMER_REVIEWED_IMPLEMENTATION
from eth_defi.erc_4626.vault_protocol.alphaprimer.tags import STRATEGY_TAGS
from eth_defi.types import Percent
from eth_defi.vault.base import DEPOSIT_CLOSED_PAUSED, INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.fee import HighWaterMark
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

#: The contract's ``BPS`` constant: fees are stored in basis points.
ALPHAPRIMER_FEE_BPS_DENOMINATOR = 10_000


class AlphaPrimerVault(ERC4626Vault):
    """AlphaPrimer USDC lending optimiser vault.

    Deposits and redemptions are ordinary synchronous ERC-4626 calls, so the
    inherited :py:class:`~eth_defi.erc_4626.deposit_redeem.ERC4626DepositManager`
    handles them. A redemption withdraws from the active lending market in the
    same transaction and fails if that market has no available cash.

    Both fees are deducted from ``totalAssets()`` and so from the share price:

    - The performance fee is a share of the asset gain above ``highWaterMark()``.
      This mark is the vault's total assets, scaled on every deposit and
      withdrawal, and is shared by all holders.
    - The management fee is an annual rate on the same mark, accrued by the
      second over a 365-day year.

    See `_pendingFees() and _settleFees()
    <https://github.com/alphaprimer-research/defi-autopilot/blob/main/src/AlphaPrimerVault.sol>`__.
    """

    #: One high-water mark covers the whole vault.
    high_water_mark = HighWaterMark.vault_shared

    @cached_property
    def vault_contract(self) -> Contract:
        """Bind the verified implementation interface to the proxy.

        :return: ERC-4626 methods and AlphaPrimer fee and pause accessors.
        """
        return get_deployed_contract(self.web3, "alphaprimer/AlphaPrimerVault.json", self.address)

    @property
    def description(self) -> str | None:
        """Return the maintained Markdown description of this vault."""
        metadata = get_handwritten_vault_metadata(self.chain_id, self.address)
        return normalise_vault_description(metadata.description) if metadata else None

    @property
    def short_description(self) -> str | None:
        """Return the maintained one-sentence summary of this vault."""
        metadata = get_handwritten_vault_metadata(self.chain_id, self.address)
        return normalise_vault_short_description(metadata.short_description) if metadata else None

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return maintained strategy tags for this vault."""
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)

    def _is_reviewed_implementation(self, block_identifier: BlockIdentifier) -> bool:
        """Check that the proxy still runs the source we reviewed.

        :param block_identifier: Block at which to read the proxy slot.
        :return: ``True`` for the reviewed version 3.5.2 implementation.
        """
        return fetch_eip1967_implementation(self.web3, self.address, block_identifier) == ALPHAPRIMER_REVIEWED_IMPLEMENTATION

    def is_whitelisted_deposit(self) -> bool:
        """Classify account admission for the reviewed implementation.

        ``deposit()`` and ``mint()`` check only the pause flag and the minimum
        amount, never the sender or receiver. An upgrade could add an account
        check, so other implementations stay unknown.

        :return: ``False``, as anyone can deposit.
        :raise NotImplementedError: If the proxy runs an unreviewed implementation.
        """
        if not self._is_reviewed_implementation(self.default_block_identifier):
            raise NotImplementedError(f"Unreviewed AlphaPrimer implementation at {self.address}")
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the fixed ``MIN_DEPOSIT()`` floor.

        The `reviewed implementation <https://arbiscan.io/address/0x4e2DC401A2c825bDE8e8352De7b068d6fa7758c2#code>`__
        rejects smaller amounts in both ``deposit()`` and ``mint()``.

        :param block_identifier: Block for the implementation and minimum reads.
        :return: Minimum in USDC, or ``None`` for an unreviewed implementation.
        """
        # Pin "latest" so both reads describe the same state.
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if not self._is_reviewed_implementation(block):
            return None
        raw_minimum = self.vault_contract.functions.MIN_DEPOSIT().call(block_identifier=block)
        return self.denomination_token.convert_to_decimals(raw_minimum)

    def fetch_deposit_closed_reason(self) -> str | None:
        """Report a deposit pause as a pause.

        ``maxDeposit()`` is zero only when ``depositsPaused()`` is set, so the
        inherited reader would wrongly describe the pause as a reached cap.

        :return: :py:data:`~eth_defi.vault.base.DEPOSIT_CLOSED_PAUSED`, or ``None`` when deposits are open.
        """
        return DEPOSIT_CLOSED_PAUSED if super().fetch_deposit_closed_reason() else None

    def get_management_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Read the annual management fee from ``mgmtFeeBps()``.

        :param block_identifier: Block at which the fee is read.
        :return: Annual fee as a fraction, capped at 0.02 by the contract.
        """
        return self.vault_contract.functions.mgmtFeeBps().call(block_identifier=block_identifier) / ALPHAPRIMER_FEE_BPS_DENOMINATOR

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Read the performance fee from ``perfFeeBps()``.

        :param block_identifier: Block at which the fee is read.
        :return: Share of gains as a fraction, capped at 0.2 by the contract.
        """
        return self.vault_contract.functions.perfFeeBps().call(block_identifier=block_identifier) / ALPHAPRIMER_FEE_BPS_DENOMINATOR

    def get_estimated_lock_up(self) -> datetime.timedelta:  # noqa: PLR6301
        """Return zero, as shares can be redeemed at any time."""
        return datetime.timedelta(0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:  # noqa: PLR6301
        """Return the immediate redemption period."""
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:  # noqa: PLR6301
        """Return the AlphaPrimer app, which serves only this vault.

        :param referral: Unused, as AlphaPrimer has no referral links.
        :return: Public application URL.
        """
        del referral
        return "https://app.alphaprimer.com/"
