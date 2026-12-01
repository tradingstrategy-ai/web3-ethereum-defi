"""Spark protocol vault support.

Spark is a decentralised non-custodial liquidity protocol where users can
participate as suppliers or borrowers. It is built on top of the MakerDAO/Sky
infrastructure and allows users to earn yield on their stablecoins through
the Sky Savings Rate (SSR).

The sUSDC vault is an ERC-4626 compliant tokenised vault that allows users
to deposit USDC and earn the Sky Savings Rate. The vault handles USDC deposits
by converting USDC to USDS using the dss-lite-psm (Peg Stability Module) and
then depositing into sUSDS to earn yield.

Key features:

- No deposit/withdrawal fees at the smart contract level
- Yield accrues through the Sky Savings Rate (SSR)
- Instant deposits and withdrawals (subject to PSM liquidity)
- Fully backed by sUSDS (savings USDS)

- Homepage: https://spark.fi/
- Savings page: https://app.spark.fi/savings/mainnet/spusdc
- Documentation: https://docs.spark.fi/
- GitHub: https://github.com/sparkdotfi/spark-vaults
- Contract: https://etherscan.io/address/0xbc65ad17c5c0a2a4d159fa5a503f4992c7b545fe
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Ethereum Spark Savings V2 deployment addresses with the reviewed deposit route.
SPARK_SAVINGS_V2_VAULTS = frozenset(
    {
        "0x28b3a8fb53b741a8fd78c0fb9a6b2393d896a43d",
        "0xe2e7a17dff93280dec073c995595155283e3c372",
        "0x80128dbb9f07b93dde62a6daeadb69ed14a7d354",
    }
)

#: Verified SparkVault implementation behind the reviewed V2 proxies.
SPARK_SAVINGS_V2_IMPLEMENTATION = "0x1b992302652a92611dcd5090d1cb388c6377f455"


class SparkVault(ERC4626Vault):
    """Spark protocol vault support.

    Spark sUSDC vault allows users to deposit USDC and earn the Sky Savings Rate.
    The vault converts USDC to USDS via the Peg Stability Module (PSM) and deposits
    into sUSDS to earn yield.

    - Homepage: https://spark.fi/
    - Savings page: https://app.spark.fi/savings/mainnet/spusdc
    - Documentation: https://docs.spark.fi/
    - GitHub: https://github.com/sparkdotfi/spark-vaults
    - Contract: https://etherscan.io/address/0xbc65ad17c5c0a2a4d159fa5a503f4992c7b545fe
    """

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Spark sUSDC vault does not charge deposit/withdrawal fees at the smart
        contract level. However, the underlying PSM may have small fees (tin/tout).
        """
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report the absence of an amount floor for reviewed Spark V2 vaults.

        In the verified
        `Ethereum SparkVault <https://sourcify.dev/server/v2/contract/1/0x1b992302652a92611dcd5090d1cb388c6377f455?fields=sources>`__,
        ``deposit()`` computes shares and calls ``_mint()``. The mint path
        checks receiver validity, the taker role and the deposit cap before
        directly transferring assets and minting shares. It imposes no
        minimum asset or share amount. See
        `Spark's deployment guide <https://docs.spark.finance/integrators/spark-vaults-v2>`__.

        :param block_identifier: Block at which the proxy implementation is checked.
        :return: Zero for a reviewed V2 deposit path, otherwise ``None``.
        """
        if self.chain_id != 1 or self.vault_address.lower() not in SPARK_SAVINGS_V2_VAULTS:
            return None
        if fetch_eip1967_implementation(self.web3, self.address, block_identifier) != SPARK_SAVINGS_V2_IMPLEMENTATION:
            return None
        return Decimal(0)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Spark does not charge management fees. Yield comes directly from the
        Sky Savings Rate.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Spark does not charge performance fees on the sUSDC vault.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Spark sUSDC vault has no lock-up period. Withdrawals are instant
        subject to PSM liquidity.
        """
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the Spark savings page.
        """
        return "https://app.spark.fi/savings/mainnet/spusdc"
