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

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Verified Spark Savings V2 proxy deployments and their direct implementations.
SPARK_SAVINGS_V2_IMPLEMENTATIONS: dict[tuple[int, str], str] = {
    # Ethereum Spark Savings USDC, USDT and PYUSD.
    (1, "0x28b3a8fb53b741a8fd78c0fb9a6b2393d896a43d"): "0x1b992302652a92611dcd5090d1cb388c6377f455",
    (1, "0xe2e7a17dff93280dec073c995595155283e3c372"): "0x1b992302652a92611dcd5090d1cb388c6377f455",
    (1, "0x80128dbb9f07b93dde62a6daeadb69ed14a7d354"): "0x1b992302652a92611dcd5090d1cb388c6377f455",
    # Avalanche reuses the Ethereum spUSDC address with a chain-specific implementation.
    (43114, "0x28b3a8fb53b741a8fd78c0fb9a6b2393d896a43d"): "0xc2c0582d1cce30449cf561c7b9c4d6d527547f12",
    # Spark Savings USDG on Robinhood Chain.
    (4663, "0xde770c84fe66e063336b31737cfe9790f18c4087"): "0x797c58c9779d46a437d8f57908d6d56371a55f02",
}

#: Legacy Ethereum sUSDC proxy and its verified implementation and route dependencies.
SPARK_LEGACY_USDC_PROXY = "0xbc65ad17c5c0a2a4d159fa5a503f4992c7b545fe"
SPARK_LEGACY_USDC_IMPLEMENTATION = "0xf943cb8d5f06f2bbf352878ebef3ec5c537a20ba"
SPARK_LEGACY_PSM_WRAPPER = "0xa188eec8f81263234da3622a406892f3d630f98c"
SPARK_LEGACY_SUSDS_PROXY = "0xa3931d71877c0e7a3148cb7eb4463524fec27fbd"
SPARK_LEGACY_SUSDS_IMPLEMENTATION = "0x4e7991e5c547ce825bdeb665ee14a3274f9f61e0"
SPARK_LEGACY_USDC_ASSET = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
SPARK_LEGACY_USDS_PROXY = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
SPARK_LEGACY_USDS_IMPLEMENTATION = "0x1923dfee706a8e78157416c29cbccfde7cdf4102"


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
        """Report the source-proven amount floor for reviewed Spark routes.

        Spark's `V2 deployment table <https://docs.spark.finance/dev/savings/spark-vaults-v2>`__
        lists the supported vaults. Ethereum spUSDC, spUSDT and
        spPYUSD proxies resolve to the verified
        `Ethereum SparkVault implementation <https://sourcify.dev/server/v2/contract/1/0x1b992302652a92611dcd5090d1cb388c6377f455?fields=sources>`__.
        Avalanche spUSDC resolves to the verified
        `Avalanche SparkVault implementation <https://sourcify.dev/server/v2/contract/43114/0xc2c0582d1cce30449cf561c7b9c4d6d527547f12?fields=sources>`__.
        The registered Robinhood spUSDG proxy is at
        `0xde770c84…c4087 <https://docs.spark.finance/dev/savings/spark-vaults-v2>`__
        and resolves to the verified
        `Robinhood SparkVault implementation <https://robinhoodchain.blockscout.com/address/0x797c58c9779d46a437d8f57908d6d56371a55f02#code>`__.
        Each V2 implementation rounds ``assets * RAY / drip()`` down and
        reaches ``_mint()``. That method checks the receiver, taker role and
        total-assets cap, and permits zero output shares.

        The legacy Ethereum sUSDC proxy
        (`0xbc65ad17…45fe <https://etherscan.io/address/0xbc65ad17c5c0a2a4d159fa5a503f4992c7b545fe#code>`__)
        resolves to the verified
        `UsdcVault implementation <https://etherscan.io/address/0xf943cb8d5f06f2bbf352878ebef3ec5c537a20ba#code>`__.
        The immutable
        `PSM wrapper <https://etherscan.io/address/0xa188eec8f81263234da3622a406892f3d630f98c#code>`__
        exchanges USDC through
        `DssLitePsm <https://etherscan.io/address/0xf6e72db5454dd049d0788e411b06cfaf16853042#code>`__
        and the
        `USDS join <https://etherscan.io/address/0x3c0f895007ca717aa01c8693e59df1e8c3777feb#code>`__.
        The vault deposits the resulting USDS into the verified
        `sUSDS implementation <https://etherscan.io/address/0x4e7991e5c547ce825bdeb665ee14a3274f9f61e0#code>`__,
        which permits zero shares. The join calls the verified
        `USDS implementation <https://etherscan.io/address/0x1923dfee706a8e78157416c29cbccfde7cdf4102#code>`__
        which permits a zero-amount mint. The standard two-argument
        ``deposit()`` passes ``minShares=0``. The reader verifies both upgradeable
        dependencies and the PSM's ``tin`` deposit flag at the observation block.

        :param block_identifier: Block at which to check each proxy implementation and PSM state.
        :return: Zero for a reviewed active route, otherwise ``None``.
        """
        deployment = (self.chain_id, self.vault_address.lower())
        is_legacy = deployment == (1, SPARK_LEGACY_USDC_PROXY)
        expected_implementation = SPARK_LEGACY_USDC_IMPLEMENTATION if is_legacy else SPARK_SAVINGS_V2_IMPLEMENTATIONS.get(deployment)
        if expected_implementation is None or block_identifier == "earliest":
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        implementation = fetch_eip1967_implementation(self.web3, self.address, block)
        if implementation != expected_implementation:
            return None
        if not is_legacy:
            return Decimal(0)

        legacy_vault = get_deployed_contract(self.web3, "spark/UsdcVault.json", self.address)
        if legacy_vault.functions.asset().call(block_identifier=block).lower() != SPARK_LEGACY_USDC_ASSET:
            return None
        if legacy_vault.functions.psm().call(block_identifier=block).lower() != SPARK_LEGACY_PSM_WRAPPER:
            return None
        if legacy_vault.functions.susds().call(block_identifier=block).lower() != SPARK_LEGACY_SUSDS_PROXY:
            return None

        # UsdcVault checks tin < WAD before delegating the deposit to the PSM.
        if legacy_vault.functions.tin().call(block_identifier=block) >= 10**18:
            return None

        if fetch_eip1967_implementation(self.web3, SPARK_LEGACY_SUSDS_PROXY, block).lower() != SPARK_LEGACY_SUSDS_IMPLEMENTATION:
            return None
        if fetch_eip1967_implementation(self.web3, SPARK_LEGACY_USDS_PROXY, block).lower() != SPARK_LEGACY_USDS_IMPLEMENTATION:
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
