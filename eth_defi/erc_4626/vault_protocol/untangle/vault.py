"""Untangle Finance vault support."""

import logging
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property

from web3.contract import Contract
from eth_typing import BlockIdentifier, HexAddress

from eth_defi.erc_4626.core import get_deployed_erc_4626_contract

from eth_defi.erc_7540.vault import ERC7540Vault

logger = logging.getLogger(__name__)

#: Exact Untangle vault deployments whose direct deposit implementations are verified.
UNTANGLE_VERIFIED_VAULT_DEPLOYMENTS: frozenset[tuple[int, str]] = frozenset(
    {
        (137, "0x3f48e00cfeba3e713db8bc3e28d634578c553e32"),
        (42161, "0x4a3f7dd63077cde8d7eff3c958eb69a3dd7d31a9"),
    }
)


@dataclass(slots=True)
class ModuleAddressMap:
    """See Vault.sol"""

    withdrawModule: HexAddress
    valuationModule: HexAddress
    authModule: HexAddress
    feeModule: HexAddress
    crosschainModule: HexAddress


class UntangleVault(ERC7540Vault):
    """Untangle Finance vaults.

    - ERC-7540 custom asynchronous redemption
    - There is a fee module, but currently fees are not exposed through the smart contract API or the web interface

    More information:

    - `Github <https://github.com/untangledfinance/untangled-vault/blob/dev/contracts/Vault.sol>`__
    - `Example vault <https://arbiscan.io/address/0x4a3f7dd63077cde8d7eff3c958eb69a3dd7d31a9#code>`__
    - `Web app vault <https://app.untangled.finance/vault/arbitrum/0x4a3F7Dd63077cDe8D7eFf3C958EB69A3dD7d31a9>`__
    """

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="untangle/Vault.json",
        )

    def fetch_modules(self) -> ModuleAddressMap:
        addresses = self.vault_contract.functions.getModules().call()
        return ModuleAddressMap(*addresses)

    def has_custom_fees(self) -> bool:
        """Deposit/withdrawal fees."""
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return zero for the two reviewed Untangle deployments.

        The verified `Arbitrum vault
        <https://sourcify.dev/server/v2/contract/42161/0x4a3f7dd63077cde8d7eff3c958eb69a3dd7d31a9?fields=sources>`__
        and `Polygon vault
        <https://polygonscan.com/address/0x3f48e00cfeba3e713db8bc3e28d634578c553e32#code>`__
        inherit OpenZeppelin ERC-4626. Their direct ``_deposit()`` hooks
        check the deposit lock and receiver eligibility, accrue fees, transfer
        the denomination token to the treasury and mint the rounded shares.
        Both allow zero share output. Fee accrual and valuation use the
        fixed asset and apply independently of the deposit amount.

        :param block_identifier:
            Block at which to check that the reviewed deployment has code.
        :return:
            ``Decimal(0)`` for either reviewed deployment when it exists at
            the requested block, or ``None`` for other addresses and blocks
            before deployment. An RPC failure reading historical code
            propagates to the caller.
        """
        deployment = (self.chain_id, self.vault_address.lower())
        if deployment not in UNTANGLE_VERIFIED_VAULT_DEPLOYMENTS:
            return None

        if block_identifier == "earliest" or not self.web3.eth.get_code(self.address, block_identifier=block_identifier):
            return None

        return Decimal(0)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        return 0.0

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the Untangle Finance app.
        """
        return "https://app.untangled.finance/"
