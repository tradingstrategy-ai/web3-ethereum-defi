"""Curvance lending protocol vault support.

Curvance is a next-generation DeFi lending protocol offering capital-efficient
money markets with advanced risk management across multiple blockchains including
Monad, Ethereum, Arbitrum, Base, and more.

- Homepage: https://www.curvance.com/
- Documentation: https://docs.curvance.com/
- GitHub: https://github.com/curvance/curvance-contracts
- Twitter: https://twitter.com/cuabordelasal

Key features:

- Risk-isolated, intent-based lending markets
- Auto-compounding vaults and optimised DeFi strategies
- One-click looping for maximised capital efficiency
- Dual oracle protection for accurate pricing
- Non-custodial architecture

The protocol uses cToken contracts (BorrowableCToken, SimpleCToken, etc.) that
implement ERC-4626 for deposits and withdrawals. The ``interestFee`` on borrowable
tokens represents the protocol's share of borrower interest. Minting protocol
shares for this fee reduces lenders' interest income. See the `lending fee
documentation <https://docs.curvance.com/app/developer-docs/lending-protocol/borrowablectoken>`__.
"""

import datetime
import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3.contract import Contract

from eth_defi.abi import decode_function_output, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.event_reader.multicall_batcher import EncodedCall, get_multicall_contract
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: The verified non-proxy Monad cAUSD BorrowableCToken deployment.
_CURVANCE_MONAD_CAUSD = HexAddress("0xad4aa2a713fb86fbb6b60de2af9e32a11db6abf2")


class CurvanceVault(ERC4626Vault):
    """Curvance lending protocol vault.

    Curvance cToken vaults allow users to deposit assets to earn yield from
    lending activities. The protocol supports multiple vault types:

    - BorrowableCToken: Assets can be borrowed against collateral
    - SimpleCToken: Basic deposit/withdrawal functionality
    - StrategyCToken: Yield-generating strategy vaults

    Fee structure:

    - Interest fee: Protocol takes a percentage of borrower interest (up to 60%)
    - Flashloan fee: 0.04% (4 basis points)
    - Borrower-interest fees reduce lenders' income; this adapter does not
      express them as a flat performance fee on all returns

    Example contracts:

    - Monad BorrowableCToken: https://monadscan.com/address/0xad4aa2a713fb86fbb6b60de2af9e32a11db6abf2
    """

    def has_custom_fees(self) -> bool:
        """Curvance uses interest-based fees rather than deposit/withdrawal fees."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Return the adapter's zero annual management charge.

        The separate share of borrower interest reduces lenders' income;
        it is not an annual charge on deposited principal.

        :param block_identifier: Block retained for the common fee interface.
        :return: Zero annual management fee as a fraction.
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Leave a flat performance-fee percentage unspecified.

        Interest fees reduce lenders' income through newly minted protocol
        shares. They apply to borrower interest, rather than every source of
        return, and this adapter does not map them to a general percentage.

        :param block_identifier: Block retained for the common fee interface.
        :return: ``None`` for the unsupported flat fee, not a zero interest fee.
        """
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """No lock-up period for Curvance deposits.

        Users can withdraw at any time, subject to available liquidity.
        """
        return None

    @cached_property
    def _borrowable_ctoken_contract(self) -> Contract:
        """Bind the complete verified BorrowableCToken interface."""
        return get_deployed_contract(self.web3, "curvance/BorrowableCToken.json", self.address)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the one-share asset floor for the reviewed Monad cAUSD market.

        The verified, non-proxy `BorrowableCToken source
        <https://monadscan.com/address/0xAd4AA2a713fB86FBb6b60DE2aF9E32a11DB6Abf2#code>`__
        shows that ``deposit()`` accrues first, converts assets to shares with
        floor rounding, and reverts when the result is zero. ``previewMint(1)``
        is the matching ceiling-rounded inverse. Simulate
        ``accrueIfNeeded()`` followed by ``previewMint(1)`` in one Multicall3
        ``eth_call`` so the preview includes interest, fee-share minting, and
        vesting updates without persisting state.

        The reviewed route uses ``asset()`` as its denomination. The returned
        floor is converted with that token's decimals. Other Curvance
        deployments remain unknown until their deposit implementation is
        reviewed. The market manager's mint admission check and ordinary
        balance or allowance failures are separate from this amount floor.

        :param block_identifier: Block for both simulated calls. ``latest`` is
            resolved to its current block number before the Multicall3 read.
        :return: Minimum denomination-token amount for one raw share, or
            ``None`` for an unreviewed deployment, unavailable denomination,
            or a state that cannot establish a positive raw-asset floor.
        """
        if self.chain_id != 143 or self.address.lower() != _CURVANCE_MONAD_CAUSD:
            return None

        denomination = self.denomination_token
        if denomination is None:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        contract = self._borrowable_ctoken_contract
        accrue_call = EncodedCall.from_contract_call(contract.functions.accrueIfNeeded())
        preview_mint_function = contract.functions.previewMint(1)
        preview_mint_call = EncodedCall.from_contract_call(preview_mint_function)

        multicall = get_multicall_contract(self.web3, block_identifier=block)
        calls = [
            (accrue_call.address, False, accrue_call.data),
            (preview_mint_call.address, False, preview_mint_call.data),
        ]
        results = multicall.functions.aggregate3(calls).call(block_identifier=block)

        # Multicall3 reverts when a required subcall fails because allowFailure
        # is false. Retain assertions for the returned ABI invariant as well.
        assert len(results) == len(calls)
        assert all(success for success, _ in results)
        (raw_minimum,) = decode_function_output(preview_mint_function, results[1][1])
        if raw_minimum == 0:
            # With an insolvent non-empty share supply, mint previews can quote
            # zero although the deposit conversion cannot establish a valid floor.
            return None
        return denomination.convert_to_decimals(raw_minimum)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Report Curvance's direct ERC-4626 redemption timing.

        Curvance cTokens have no withdrawal request, cooldown, or epoch. A
        redemption can nevertheless be limited by lending-market liquidity;
        this does not create a protocol timing gate. See the `Curvance
        documentation <https://docs.curvance.com/>`__.

        :return:
            A zero-length ``instant`` period.
        """
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Return link to Curvance app."""
        # Curvance uses chain-specific URLs
        return "https://www.curvance.com/"
