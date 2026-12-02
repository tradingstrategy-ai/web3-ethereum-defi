"""Yearn TokenizedStrategy compounder vault support.

Yearn compounders are Solidity ERC-4626 vaults that delegate their strategy
logic to a Yearn ``TokenizedStrategy`` implementation.  Their performance fee
is configured per vault in basis points and charged when a strategy report is
processed, diluting the share price rather than charging an investor directly.

- `Yearn TokenizedStrategy source <https://github.com/yearn/tokenized-strategy>`__
- `Verified TokenizedStrategy implementation <https://etherscan.io/address/0xD377919FA87120584B21279a491F82D5265A139c#code>`__
"""

import datetime
from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.yearn.vault import YearnDetectedVaultMetadataMixin
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

#: Yearn TokenizedStrategy fee precision: 10_000 basis points is 100%.
PERFORMANCE_FEE_DENOMINATOR = 10_000

#: Minimal ABI for the Yearn TokenizedStrategy fee accessor.
_PERFORMANCE_FEE_ABI = [
    {
        "inputs": [],
        "name": "performanceFee",
        "outputs": [{"internalType": "uint16", "name": "", "type": "uint16"}],
        "stateMutability": "view",
        "type": "function",
    },
]


class YearnCompounderVault(YearnDetectedVaultMetadataMixin, ERC4626Vault):
    """Read fee data from Yearn TokenizedStrategy compounder vaults.

    These vaults expose a performance-fee percentage but no annual management,
    deposit, or standard-withdrawal fee.  The performance fee is accrued during
    strategy reporting and therefore is already reflected in the share price.
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:  # noqa: PLR6301
        """Keep the floor unknown when a strategy-specific callback accepts deposits.

        The verified `Yearn TokenizedStrategy implementation
        <https://sourcify.dev/server/v2/contract/1/0xD377919FA87120584B21279a491F82D5265A139c?fields=sources>`__
        delegates the deposit route to ``deployFunds()``. The verified
        `Base Moonwell compounder <https://basescan.org/address/0xfdb431e661372fa1146efb70bf120ecded944a78#code>`__
        and other strategy deployments can supply different callbacks, which
        are not represented by the shared adapter's ``previewMint(1)`` read.

        :param block_identifier:
            Block at which the caller requested the minimum.
        :return:
            Always ``None`` for this strategy-specific adapter family.
        """
        del block_identifier
        return None

    def is_whitelisted_deposit(self) -> bool:  # noqa: PLR6301
        """Report the TokenizedStrategy adapter family's default permission policy.

        Supported Yearn TokenizedStrategy compounders are treated as
        permissionless by default. Shutdown and deposit-limit controls remain
        independent global lifecycle conditions.

        :return:
            Always ``False``.
        """
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:  # noqa: PLR6301
        """Return the absent Yearn compounder management fee.

        Yearn's TokenizedStrategy interface has no management-fee accessor and
        the supported compounder implementations charge only the configured
        performance fee.

        :param block_identifier:
            Block number or ``"latest"``. Ignored because the fee is absent.

        :return:
            Always ``0.0``.
        """
        del block_identifier
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float:
        """Read the strategy-report performance fee as a fraction.

        ``performanceFee()`` returns a ``uint16`` basis-point value.  The fee
        is internalised when Yearn processes a strategy report.

        :param block_identifier:
            Block number or ``"latest"`` at which to read the configuration.

        :return:
            Decimal performance-fee fraction, e.g. ``0.2`` for 20%.
        """
        contract = self.web3.eth.contract(address=self.vault_address, abi=_PERFORMANCE_FEE_ABI)
        raw_bps = contract.functions.performanceFee().call(block_identifier=block_identifier)
        return raw_bps / PERFORMANCE_FEE_DENOMINATOR

    def get_estimated_lock_up(self) -> datetime.timedelta:  # noqa: PLR6301
        """Return the immediate-redemption availability of compounder vaults.

        The supported Yearn compounder contracts use synchronous ERC-4626
        redemption and do not publish a lock-up period.

        :return:
            A zero-length lock-up.
        """
        return datetime.timedelta(0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:  # noqa: PLR6301
        return INSTANT_WITHDRAWAL_PERIOD
