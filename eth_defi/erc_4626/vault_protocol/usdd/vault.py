"""Decentralized USD (USDD) protocol vault support.

USDD is a decentralized stablecoin protocol that provides the USDD stablecoin
and allows users to earn yield through staking USDD in sUSDD savings vaults.

USDD offers ERC-4626 compliant tokenised vaults on multiple chains:

- **sUSDD** (Savings USDD) on Ethereum
- **sUSDD** (Savings USDD) on BNB Chain

Key features:

- No deposit/withdrawal fees at the smart contract level
- Instant deposits and withdrawals
- Cross-chain deployment on Ethereum and BNB Chain

- Homepage: https://usdd.io/
- Documentation: https://docs.usdd.io/
- sUSDD Contract (Ethereum): https://etherscan.io/address/0xC5d6A7B61d18AfA11435a889557b068BB9f29930
- sUSDD Contract (BNB Chain): https://bscscan.com/address/0x8bA9dA757d1D66c58b1ae7e2ED6c04087348A82d
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)


#: Verified SavingsUsdd runtimes, including their immutable deposit dependencies.
_USDD_SAVINGS_CODE_HASHES: dict[tuple[int, HexAddress], bytes] = {
    (1, HexAddress("0xc5d6a7b61d18afa11435a889557b068bb9f29930")): bytes.fromhex("dbe06e06c41bb904f8516c1a2e9fdcf65d494f68fcf56656c0ee90613a9da235"),
    (1, HexAddress("0xf94f97677914d298844ec8fa590fab09ccc324d0")): bytes.fromhex("9ac97c97843c475b539e5c53801f72ef1295c8448d0bb87aa6586893276b5b34"),
    (56, HexAddress("0x8ba9da757d1d66c58b1ae7e2ed6c04087348a82d")): bytes.fromhex("0d8ff161c9a0e0b9cd4c29fef7f7308e485469d4079b7fa088fd1423a59a2917"),
}


class USSDVault(ERC4626Vault):
    """Decentralized USD (USDD) protocol vault support.

    USDD savings vaults (sUSDD) allow users to stake USDD and earn yield.
    The vaults are deployed on both Ethereum and BNB Chain.

    - Homepage: https://usdd.io/
    - Documentation: https://docs.usdd.io/
    - sUSDD Contract (Ethereum): https://etherscan.io/address/0xC5d6A7B61d18AfA11435a889557b068BB9f29930
    - sUSDD Contract (BNB Chain): https://bscscan.com/address/0x8bA9dA757d1D66c58b1ae7e2ED6c04087348A82d
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report zero for the three reviewed USDD savings contracts.

        The verified `Ethereum sUSDD <https://sourcify.dev/server/v2/contract/1/0xc5d6a7b61d18afa11435a889557b068bb9f29930?fields=sources>`__,
        `Ethereum SavingsUsdd <https://sourcify.dev/server/v2/contract/1/0xf94f97677914d298844ec8fa590fab09ccc324d0?fields=sources>`__
        and `BNB Chain sUSDD <https://bscscan.com/address/0x8ba9da757d1d66c58b1ae7e2ed6c04087348a82d#code>`__
        round down the savings-rate conversion and allow zero-share deposits.
        The immutable `UsddJoin <https://sourcify.dev/server/v2/contract/1/0x983dfef6d71862d809e239845da5a959492f63b8?fields=sources>`__
        burns the input amount, and `Pot <https://sourcify.dev/server/v2/contract/1/0xe789578252cc026ffb3413a1104ba223fdeca500?fields=sources>`__
        checks that its rate state is current. The reviewed dependencies impose
        no minimum amount.

        :param block_identifier: Block for checking the direct vault bytecode.
        :return: Zero USDD, or ``None`` for an unresolved deployment.
        """
        expected_hash = _USDD_SAVINGS_CODE_HASHES.get((self.chain_id, self.vault_address_checksumless))
        if expected_hash is None:
            return None
        code = self.web3.eth.get_code(self.address, block_identifier=block_identifier)
        return Decimal(0) if Web3.keccak(code) == expected_hash else None

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        USDD sUSDD vault does not charge deposit/withdrawal fees.
        """
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        USDD does not charge management fees.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        USDD does not charge performance fees on the sUSDD vault.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        USDD sUSDD vault has no lock-up period. Withdrawals are instant.
        """
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the USDD homepage.
        """
        return "https://usdd.io/"

    def can_check_deposit(self) -> bool:
        """USDD doesn't support address(0) checks for maxDeposit.

        The contract returns empty data for maxDeposit(address(0)).
        """
        return False
