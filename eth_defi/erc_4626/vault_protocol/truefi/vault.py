"""TrueFi vault support."""

import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3.contract import Contract

from eth_defi.abi import fetch_eip1967_implementation, fetch_erc1167_implementation
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import VaultTechnicalRisk

logger = logging.getLogger(__name__)

#: Arbitrum AutomatedLineOfCredit proxy for Gravity Team LTD with a reviewed controller.
_REVIEWED_VAULT = HexAddress("0x1fe806928cf2dd6b917e10d3a8e7b631b4e4940c")

#: Verified AutomatedLineOfCredit implementation behind the reviewed proxy.
_REVIEWED_VAULT_IMPLEMENTATION = HexAddress("0x8626a4234721a605fc84bb49d55194869ae95d98")

#: Verified controller implementation used by the vault's ERC-1167 controller.
_REVIEWED_DEPOSIT_CONTROLLER_IMPLEMENTATION = HexAddress("0xb4c8bfd082a47c008ce95dd13314105f6c0fe372")


class TrueFiVault(ERC4626Vault):
    """TrueFI vaults.

    TrueFi Lines of Credit (also referred to as Automated Lines of Credit or "ALOCs”) are lending pools for a single borrower, where the interest rate paid by borrowers is determined by a configurable interest rate curve.

    - Unsecured lending protocol
    - Market makers as customers
    - See vaults here https://app.truefi.io/
    - `Docs <https://docs.truefi.io/faq/>`__
    """

    def get_risk(self) -> VaultTechnicalRisk | None:
        return VaultTechnicalRisk.elevated

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="truefi/AutomatedLineOfCredit.json",
        )

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the one-share asset floor for the reviewed active Arbitrum ALOC.

        The `verified Arbiscan vault proxy <https://arbiscan.io/address/0x1fe806928Cf2dd6B917e10d3a8E7B631b4E4940c#code>`_
        resolves to the `verified AutomatedLineOfCredit implementation <https://arbiscan.io/address/0x8626a4234721A605Fc84Bb49d55194869Ae95D98#code>`_.
        That implementation calls its configured deposit controller from
        ``deposit`` and ``mint``. Its ``_executeDeposit`` hook rejects zero
        assets, zero shares and deposits at or after ``endDate``.

        The reviewed controller clone
        `0x25d023a7F5F7CA8A7C2a598e2C2877520304C4B0 <https://arbiscan.io/address/0x25d023a7F5F7CA8A7C2a598e2C2877520304C4B0#code>`_
        is an ERC-1167 clone of the `verified DepositController implementation <https://arbiscan.io/address/0xb4c8bfd082a47c008ce95dd13314105F6C0FE372#code>`_.
        For an eligible receiver, ``onDeposit`` returns the vault's
        floor-rounded ``convertToShares(assets)`` result. ``previewMint(1)``
        calls the controller's ceiling-rounded inverse, so it is the minimum
        denomination amount that mints at least one raw share. The controller
        returns zero shares for an ineligible receiver. This amount floor is
        therefore conditional on lender eligibility.

        The vault is upgradeable and its controller can be replaced. Check the
        vault implementation and the configured controller's clone target at
        the requested block. The floor is available before expiry.

        :param block_identifier: Block for implementation, controller, expiry,
            denomination and share conversion reads.
        :return: Minimum denomination-token amount for an eligible receiver,
            or ``None`` for an expired, unreviewed or unpriceable route.
        """
        if self.chain_id != 42161 or self.address.lower() != _REVIEWED_VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if fetch_eip1967_implementation(self.web3, self.address, block) != _REVIEWED_VAULT_IMPLEMENTATION:
            return None

        functions = self.vault_contract.functions
        controller_address = functions.depositController().call(block_identifier=block)
        if fetch_erc1167_implementation(self.web3, controller_address, block) != _REVIEWED_DEPOSIT_CONTROLLER_IMPLEMENTATION:
            return None

        end_date = functions.endDate().call(block_identifier=block)
        if self.web3.eth.get_block(block)["timestamp"] >= end_date:
            return None

        denomination = self.denomination_token
        if denomination is None or functions.asset().call(block_identifier=block).lower() != denomination.address.lower():
            return None
        if denomination.decimals is None or denomination.functions.decimals().call(block_identifier=block) != denomination.decimals:
            return None

        raw_minimum = functions.previewMint(1).call(block_identifier=block)
        return denomination.convert_to_decimals(raw_minimum) if raw_minimum > 0 else None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Protocol fee.

        - Now hardcoded.
        """
        return 0.005

    def get_link(self, referral: str | None = None) -> str:
        return f"https://app.truefi.io/vault/aloc/{self.chain_id}/{self.vault_address}"
