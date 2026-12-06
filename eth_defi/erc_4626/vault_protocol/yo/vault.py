"""Yo protocol vault support.

Yo is a DeFi protocol that offers an ERC-4626 vault with asynchronous
redemption mechanism. Users can deposit assets and request redemptions
which are fulfilled by operators, enabling cross-chain asset management.

The YoVault_V2 contract implements:

- Asynchronous redeem mechanism (requestRedeem/fulfillRedeem)
- Configurable deposit and withdrawal fees
- Oracle-based total assets calculation
- Price per share tracking with percentage change limits

Key features:

- Deposit/withdrawal fees configurable by operator
- Asynchronous redemption for cross-chain operations
- No lock-up period for deposits

- Homepage: https://www.yo.xyz/
- Documentation: https://docs.yo.xyz/
- GitHub: https://github.com/yoprotocol/core
- Contract: https://etherscan.io/address/0x0000000f2eb9f69274678c76222b35eec7588a65
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault

logger = logging.getLogger(__name__)

#: The yoUSD proxy is deployed at the same address on all reviewed EVM chains.
YOUSD_VAULT_ADDRESS = HexAddress("0x0000000f2eb9f69274678c76222b35eec7588a65")

#: Chain-specific implementations whose verified deposit paths have no amount floor.
YOUSD_MINIMUM_DEPOSIT_IMPLEMENTATIONS: dict[int, frozenset[HexAddress]] = {
    1: frozenset(
        {
            HexAddress("0xf59c19eb032ff3301b6695b58303470a79098771"),
            HexAddress("0x64efce64a41274e2fe87793cc77caa62911b3b13"),
            HexAddress("0xc84a6e01bff58996540f1abc22355a9dfe0d78dc"),
        }
    ),
    8453: frozenset(
        {
            HexAddress("0x64efce64a41274e2fe87793cc77caa62911b3b13"),
            HexAddress("0xfd62e454a75357b039fed34a0c92b60ef115c713"),
            HexAddress("0x1dc538372ab2315966c2fcda745fd5681f77fceb"),
            HexAddress("0xc84a6e01bff58996540f1abc22355a9dfe0d78dc"),
        }
    ),
    42161: frozenset(
        {
            HexAddress("0x7e715d9731ee8c29e0bde2e852891e9fbef262bb"),
            HexAddress("0xc84a6e01bff58996540f1abc22355a9dfe0d78dc"),
        }
    ),
    747474: frozenset({HexAddress("0x5a11d0a95e088355ca1144c3f45c59dc872341b8")}),
}


class YoVault(ERC4626Vault):
    """Yo protocol vault support.

    YoVault_V2 is an ERC-4626 vault with asynchronous redemption mechanism.
    The vault allows users to deposit assets and earn yield, with operators
    handling cross-chain asset management.

    - Homepage: https://www.yo.xyz/
    - Documentation: https://docs.yo.xyz/
    - GitHub: https://github.com/yoprotocol/core
    - Contract: https://etherscan.io/address/0x0000000f2eb9f69274678c76222b35eec7588a65
    """

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Yo vault has configurable deposit and withdrawal fees.
        """
        return True

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return zero for reviewed Yo implementations without an amount floor.

        The reviewed deposit paths use the ERC-4626 ``asset()`` and mint
        shares after applying the deposit fee. They allow zero input assets
        and zero output shares. The oracle price must be positive.

        Check the proxy's EIP-1967 implementation slot at the requested block so
        unknown upgrades and observations before deployment remain unclassified.
        Verified deployment sources: `Ethereum YoVault V2 <https://etherscan.io/address/0xf59c19eb032ff3301b6695b58303470a79098771#code>`__,
        `Ethereum YoVaultRename <https://etherscan.io/address/0x64efce64a41274e2fe87793cc77caa62911b3b13#code>`__,
        `Ethereum YoVault <https://etherscan.io/address/0xc84a6e01bff58996540f1abc22355a9dfe0d78dc#code>`__,
        `Base YoVaultRename <https://basescan.org/address/0x64efce64a41274e2fe87793cc77caa62911b3b13#code>`__,
        `Base yoVault <https://basescan.org/address/0xfd62e454a75357b039fed34a0c92b60ef115c713#code>`__,
        `Base YoVault V2 <https://basescan.org/address/0x1dc538372ab2315966c2fcda745fd5681f77fceb#code>`__,
        `Base YoVault <https://basescan.org/address/0xc84a6e01bff58996540f1abc22355a9dfe0d78dc#code>`__,
        `Arbitrum YoVault V2 <https://arbiscan.io/address/0x7e715d9731ee8c29e0bde2e852891e9fbef262bb#code>`__,
        `Arbitrum YoVault <https://arbiscan.io/address/0xc84a6e01bff58996540f1abc22355a9dfe0d78dc#code>`__, and
        `Katana YoVault V2 <https://katanascan.com/address/0x5a11d0a95e088355ca1144c3f45c59dc872341b8#code>`__.

        :param block_identifier: Block at which the proxy implementation is checked.
        :return: Zero denomination-token units for reviewed implementations, otherwise None.
        """
        implementations = YOUSD_MINIMUM_DEPOSIT_IMPLEMENTATIONS.get(self.chain_id)
        if self.vault_address_checksumless != YOUSD_VAULT_ADDRESS or implementations is None:
            return None

        implementation = fetch_eip1967_implementation(self.web3, self.vault_address, block_identifier)
        if implementation not in implementations:
            return None

        return Decimal(0)

    def get_yo_vault_contract(self):
        """Get the YoVault contract with custom ABI."""
        return get_deployed_contract(
            self.web3,
            "yo/YoVault.json",
            self.vault_address,
        )

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Yo vault does not have a separate management fee.
        Fees are charged on deposit and withdrawal.

        :return:
            0.1 = 10%
        """
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Yo vault does not have a performance fee.

        :return:
            0.1 = 10%
        """
        return None

    def get_deposit_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current deposit fee as a percent.

        Reads from the feeOnDeposit storage variable.
        The fee is stored as basis points with DENOMINATOR = 1e18.

        :return:
            0.1 = 10%
        """
        try:
            contract = self.get_yo_vault_contract()
            fee_raw = contract.functions.feeOnDeposit().call(block_identifier=block_identifier)
            # DENOMINATOR is 1e18, so fee is fee_raw / 1e18
            return fee_raw / 1e18
        except Exception as e:
            logger.warning("Failed to read deposit fee for Yo vault %s: %s", self.vault_address, e)
            return None

    def get_withdrawal_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current withdrawal fee as a percent.

        Reads from the feeOnWithdraw storage variable.
        The fee is stored as basis points with DENOMINATOR = 1e18.

        :return:
            0.1 = 10%
        """
        try:
            contract = self.get_yo_vault_contract()
            fee_raw = contract.functions.feeOnWithdraw().call(block_identifier=block_identifier)
            # DENOMINATOR is 1e18, so fee is fee_raw / 1e18
            return fee_raw / 1e18
        except Exception as e:
            logger.warning("Failed to read withdrawal fee for Yo vault %s: %s", self.vault_address, e)
            return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Yo vault uses asynchronous redemption mechanism,
        but there is no guaranteed lock-up period. Redemptions
        are fulfilled by operators.
        """
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the Yo protocol homepage.
        """
        return "https://www.yo.xyz/"

    def can_check_deposit(self) -> bool:
        """Yo doesn't support address(0) checks for maxDeposit.

        The contract returns empty data for maxDeposit(address(0)).
        """
        return False
