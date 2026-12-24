"""Renalta vault support for the verified Base StableYieldVault deployment."""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault

logger = logging.getLogger(__name__)

#: Verified, directly deployed Base vault.
_RENALTA_VAULT_ADDRESS = HexAddress("0x0ff79b6d6c0fb5faf54bd26db5ce97062a105f81")

#: Keccak-256 of the verified StableYieldVault runtime bytecode.
_RENALTA_VAULT_CODE_HASH = bytes.fromhex("afab2ae95aea12544e27f7eb09ca61030036be93944aff86ba06f33a06968e52")

#: Configured MetaMorpho V1.1 child covered by the reviewed deposit route.
_RENALTA_METAMORPHO_CHILD = HexAddress("0x3ac2bbd41d7a92326da602f072d40255dd8d23a2")


class RenaltaVault(ERC4626Vault):
    """Renalta vaults.

    - Homepage: https://renalta.com/
    - `Sourcify verified source <https://sourcify.dev/server/v2/contract/8453/0x0FF79b6D6c0FB5faf54BD26db5Ce97062A105f81?fields=sources,compilation,proxyResolution>`__

    .. warning::

        Review the underlying strategy and owner controls with caution.

    """

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Management fee is not classified by this adapter."""
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Performance fee is not classified by this adapter."""
        return None

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the amount floor for Renalta's reviewed StableYieldVault route.

        The verified `StableYieldVault
        <https://sourcify.dev/server/v2/contract/8453/0x0ff79b6d6c0fb5faf54bd26db5ce97062a105f81?fields=sources>`__
        accrues the stable rate, mints floor-rounded shares and forwards the
        full USDC deposit to its child. The reviewed `MetaMorpho V1.1 child
        <https://basescan.org/address/0x3ac2bbd41d7a92326da602f072d40255dd8d23a2#code>`__
        accepts any amount up to the available allocation capacity. Both
        allow zero-share deposits. The active route is checked at the
        observation block because the owner can change it after a timelock.

        :param block_identifier: Block at which the active child route is read.
        :return: ``Decimal(0)`` in denomination-token units for the reviewed
            route, or ``None`` for another deployment, chain or child route.
        """
        if self.chain_id != 8453 or self.vault_address_checksumless != _RENALTA_VAULT_ADDRESS:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        code = self.web3.eth.get_code(self.address, block_identifier=block)
        if self.web3.keccak(code) != _RENALTA_VAULT_CODE_HASH:
            return None
        contract = get_deployed_contract(self.web3, "renalta/StableYieldVault.json", self.address)
        child = contract.functions.underlyingVault().call(block_identifier=block)
        return Decimal(0) if child.lower() == _RENALTA_METAMORPHO_CHILD else None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Lock-up unknown."""
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get link to the Renalta homepage."""
        return "https://renalta.com/"
