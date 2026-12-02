"""Sky protocol vault support.

Sky (formerly MakerDAO) is one of the oldest and most established DeFi protocols.
The protocol provides the USDS stablecoin and allows users to earn yield through
staking USDS in Sky savings vaults.

Sky offers ERC-4626 compliant tokenised vaults:

- **stUSDS** (Staked USDS): USDS lending against staked SKY collateral
- **sUSDS** (Savings USDS): The Sky Savings Rate vault for USDS
- **sDAI** (Savings DAI): The original MakerDAO DAI Savings Rate vault

The vaults accumulate yield through the ``drip()`` mechanism. Staked USDS
withdrawals depend on USDS available after outstanding loans and auctions.

The sDAI vault allows users to deposit DAI and earn the DAI Savings Rate (DSR)
through MakerDAO's Pot contract.

Key features:

- No deposit/withdrawal fees at the smart contract level
- No scheduled withdrawal lock-up
- Fully decentralised and battle-tested infrastructure

- Homepage: https://sky.money/
- Documentation: https://developers.sky.money/
- GitHub: https://github.com/sky-ecosystem/stusds
- Twitter: https://x.com/SkyEcosystem
- stUSDS Contract: https://etherscan.io/address/0x99cd4ec3f88a45940936f469e4bb72a2a701eeb9
- sUSDS Contract: https://etherscan.io/address/0xa3931d71877c0e7a3148cb7eb4463524fec27fbd
- sDAI Contract: https://etherscan.io/address/0x83f20f44975d03b1b09e64809b757c47f942beea
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod
from eth_defi.vault.withdrawal_capacity_readers import STAKED_USDS_ADDRESS, fetch_staked_usds_observation

logger = logging.getLogger(__name__)

#: Directly deployed Ethereum Savings DAI vault and its creation block.
SAVINGS_DAI_ADDRESS = "0x83f20f44975d03b1b09e64809b757c47f942beea"
SAVINGS_DAI_DEPLOYMENT_BLOCK = 16_428_133
#: Ethereum DAI denomination token for the reviewed Savings DAI deployment.
DAI_ADDRESS = "0x6b175474e89094c44da98b954eedeac495271d0f"

#: Reviewed Ethereum Staked USDS and Savings USDS implementations.
SKY_SAVINGS_MINIMUM_DEPOSIT_IMPLEMENTATIONS = {
    STAKED_USDS_ADDRESS: "0x7a61b7adcfd493f7cf0f86dfcecb94b72c227f22",
    "0xa3931d71877c0e7a3148cb7eb4463524fec27fbd": "0x4e7991e5c547ce825bdeb665ee14a3274f9f61e0",
}

#: Reviewed Ethereum USDS denomination token and implementation.
USDS_ADDRESS = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
USDS_IMPLEMENTATION = "0x1923dfee706a8e78157416c29cbccfde7cdf4102"


class SkyVault(ERC4626Vault):
    """Sky protocol vault support.

    stUSDS earns yield from SKY-backed lending, sUSDS earns the Sky Savings
    Rate and sDAI earns the DAI Savings Rate.

    - Homepage: https://sky.money/
    - Documentation: https://developers.sky.money/
    - GitHub: https://github.com/sky-ecosystem/stusds
    - Twitter: https://x.com/SkyEcosystem
    - stUSDS Contract: https://etherscan.io/address/0x99cd4ec3f88a45940936f469e4bb72a2a701eeb9
    - sUSDS Contract: https://etherscan.io/address/0xa3931d71877c0e7a3148cb7eb4463524fec27fbd
    - sDAI Contract: https://etherscan.io/address/0x83f20f44975d03b1b09e64809b757c47f942beea
    """

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Sky stUSDS vault does not charge deposit/withdrawal fees.
        """
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report the absence of an amount floor for reviewed Sky deposit routes.

        `SavingsDai.deposit() <https://sourcify.dev/server/v2/contract/1/0x83f20f44975d03b1b09e64809b757c47f942beea?fields=sources>`__
        accepts DAI, rounds shares down and permits zero-share mints. Its
        `deployment transaction <https://eth.blockscout.com/tx/0xa2f51048265f2fe9ffaf69b94cb5a2a4113be49bdecd2040d530dd6f68facc42>`__
        supplies the reviewed
        `DaiJoin.join() <https://sourcify.dev/server/v2/contract/1/0x9759a6ac90977b93b58547b4a71c78317f391a28?fields=sources>`__
        and `Pot.join() <https://sourcify.dev/server/v2/contract/1/0x197e90f9fad81970ba7976f33cbd77088e5d7cf7?fields=sources>`__.
        Both accept zero or small amounts. The direct
        `DAI token <https://sourcify.dev/server/v2/contract/1/0x6b175474e89094c44da98b954eedeac495271d0f?fields=sources>`__
        checks balance and allowance on ``transferFrom()``.

        Sourcify resolves the
        `sUSDS proxy <https://sourcify.dev/server/v2/contract/1/0xa3931d71877c0e7a3148cb7eb4463524fec27fbd?fields=proxyResolution>`__
        and `stUSDS proxy <https://sourcify.dev/server/v2/contract/1/0x99cd4ec3f88a45940936f469e4bb72a2a701eeb9?fields=proxyResolution>`__
        to the reviewed
        `SUsds <https://sourcify.dev/server/v2/contract/1/0x4e7991e5c547ce825bdeb665ee14a3274f9f61e0?fields=sources>`__
        and `StUsds <https://sourcify.dev/server/v2/contract/1/0x7A61B7adCFD493f7CF0F86dFCECB94b72c227F22?fields=sources>`__
        implementations. Their ``deposit()`` functions round shares down and
        accept zero-share outputs. Their ``asset()`` returns USDS, which each
        transfers via ``transferFrom()``. The
        `USDS proxy <https://sourcify.dev/server/v2/contract/1/0xdc035d45d973e3ec169d2276ddab16f1e407384f?fields=proxyResolution>`__
        is upgradeable. Its reviewed
        `Usds.transferFrom() <https://sourcify.dev/server/v2/contract/1/0x1923dfee706a8e78157416c29cbccfde7cdf4102?fields=sources>`__
        checks the receiver, balance and allowance. Staked USDS also checks
        an upper supply cap.

        :param block_identifier: Block at which the implementation is checked.
        :return:
            Zero for a reviewed Ethereum deposit route and dependencies,
            otherwise ``None``.
        """
        if self.chain_id != 1 or block_identifier == "earliest":
            return None

        address = self.vault_address.lower()
        implementation = SKY_SAVINGS_MINIMUM_DEPOSIT_IMPLEMENTATIONS.get(address)
        if address != SAVINGS_DAI_ADDRESS and implementation is None:
            return None

        # Pin the proxy, denomination and token-implementation reads to one
        # concrete state when callers request the latest observation.
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if address == SAVINGS_DAI_ADDRESS:
            if isinstance(block, int) and block < SAVINGS_DAI_DEPLOYMENT_BLOCK:
                return None
            denomination_address = self.vault_contract.functions.asset().call(block_identifier=block)
            return Decimal(0) if denomination_address.lower() == DAI_ADDRESS else None

        if fetch_eip1967_implementation(self.web3, self.address, block) != implementation:
            return None
        denomination_address = self.vault_contract.functions.asset().call(block_identifier=block)
        if denomination_address.lower() != USDS_ADDRESS:
            return None
        return Decimal(0) if fetch_eip1967_implementation(self.web3, denomination_address, block) == USDS_IMPLEMENTATION else None

    def fetch_withdrawal_capacity_observation(self, block_identifier: BlockIdentifier) -> dict:
        """Read the capacity of the reviewed Ethereum Staked USDS deployment.

        The Sky adapter serves several products. Only stUSDS uses the
        SKY-backed lending and auction accounting in this reader.

        :param block_identifier: Numeric observation block or block tag.
        :return: The measured USDS capacity observation, or an unknown result.
        """
        if self.chain_id == 1 and self.address.lower() == STAKED_USDS_ADDRESS:
            block = block_identifier if isinstance(block_identifier, int) else self.web3.eth.get_block(block_identifier)["number"]
            return fetch_staked_usds_observation(self, block)
        return super().fetch_withdrawal_capacity_observation(block_identifier)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Sky does not charge management fees. Yield comes directly from the
        Sky Savings Rate.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Sky does not charge performance fees on the stUSDS vault.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Sky vaults have no scheduled lock-up. stUSDS exits still depend on
        available USDS liquidity.
        """
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the Sky savings page.
        """
        return "https://sky.money/"
