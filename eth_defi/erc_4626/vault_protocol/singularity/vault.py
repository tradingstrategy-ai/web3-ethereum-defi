"""Singularity Finance DynaVault support.

Singularity Finance (SFI) is the on-chain infrastructure powering the AI economy.
The DynaVaults framework implements the ERC4626 vault standard with EIP-5143 slippage protection.

- Homepage: https://singularityfinance.ai/
- Documentation: https://docs.singularityfinance.ai/
- Twitter: https://x.com/singularity_fi
- DynaVaults architecture: https://docs.singularityfinance.ai/sfi-value-proposition/core-pillars-of-the-sfi-l2/sfi-vaults/architecture
- DefiLlama: https://defillama.com/protocol/singularity-finance
- Example vault: https://basescan.org/address/0xdf71487381Ab5bD5a6B17eAa61FE2E6045A0e805

The DynaVaults framework uses:
- ERC4626 vault standard
- EIP-5143 for slippage protection
- EIP-1167 minimal proxy pattern for gas-efficient deployment
- OpenZeppelin AccessControl for RBAC
- Custom IAM contract for fine-grained access control

Fees are internalised in the share price. No explicit fee getter functions are exposed on-chain.
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import fetch_erc1167_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Reviewed Base USDC vault and the two implementations used during deposits.
_BASE_USDC_VAULT = HexAddress("0xdf71487381ab5bd5a6b17eaa61fe2e6045a0e805")
_VAULT_IMPLEMENTATION = HexAddress("0x8bb92d108d957810fc048d8aee346336925d507e")
_MANAGER_IMPLEMENTATION = HexAddress("0x95cf606f7e499549d83bd3c8a1e5d97fdf36688b")

#: Largest deposit amount representable in the vault ABI.
_UINT256_MAX = (1 << 256) - 1


class SingularityVault(ERC4626Vault):
    """Singularity Finance DynaVault.

    DynaVaults are ERC4626-compliant yield-bearing vaults powered by AI-driven strategies.
    They implement EIP-5143 slippage protection to prevent value extraction during vault operations.

    - Homepage: https://singularityfinance.ai/
    - Documentation: https://docs.singularityfinance.ai/
    - Twitter: https://x.com/singularity_fi
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the configured Base USDC DynaVault deposit threshold.

        The `reviewed Base vault <https://basescan.org/address/0xdf71487381ab5bd5a6b17eaa61fe2e6045a0e805#code>`__
        clones `PermissionedDynaVault <https://basescan.org/address/0x8bb92d108d957810fc048d8aee346336925d507e#code>`__.
        ``DynaVaultLib.checkMinDeposit()`` requires the deposit amount,
        including any fee, to exceed ``minDepositLimit()`` in raw asset
        units. A positive threshold therefore requires one additional raw
        unit. The verified share mint allows zero shares and the reviewed
        `DynaVaultManager <https://basescan.org/address/0x95cf606f7e499549d83bd3c8a1e5d97fdf36688b#code>`__
        adds no further amount threshold. Account admission and available
        capacity are checked separately.

        :param block_identifier: Common block for the clone and threshold reads.
        :return: Decimal denomination-token amount, including zero when only
            a positive raw amount is required, or ``None`` for an unreviewed
            route or a threshold with no representable larger input.
        """
        if self.chain_id != 8453 or self.address.lower() != _BASE_USDC_VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if fetch_erc1167_implementation(self.web3, self.address, block) != _VAULT_IMPLEMENTATION:
            return None

        vault = get_deployed_contract(self.web3, "singularity/SingularityVault.json", self.address)
        manager = vault.functions.manager().call(block_identifier=block)
        if fetch_erc1167_implementation(self.web3, manager, block) != _MANAGER_IMPLEMENTATION:
            return None

        raw_limit = vault.functions.minDepositLimit().call(block_identifier=block)
        if raw_limit == _UINT256_MAX:
            return None
        if raw_limit == 0:
            return Decimal(0)

        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_limit + 1) if denomination else None

    def has_custom_fees(self) -> bool:
        """DynaVaults do not expose explicit fee getters on-chain."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get management fee.

        Fees are internalised in the share price. No explicit fee getter available on-chain.
        """
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get performance fee.

        Fees are internalised in the share price. No explicit fee getter available on-chain.
        """
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period.

        DynaVaults support instant redemption with EIP-5143 slippage protection.
        """
        return None

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Report DynaVault's direct EIP-5143 redemption timing.

        EIP-5143 adds slippage protection to the direct ERC-4626 path; it does
        not introduce a withdrawal request, cooldown, or epoch. See the
        `DynaVault architecture
        <https://docs.singularityfinance.ai/sfi-value-proposition/core-pillars-of-the-sfi-l2/sfi-vaults/architecture>`__.

        :return:
            A zero-length ``instant`` period.
        """
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get link to the vault page.

        Returns a link to the Singularity Finance app with the vault address.
        """
        # Singularity uses chain_id and vault address in URL pattern
        return f"https://singularityfinance.ai/"
