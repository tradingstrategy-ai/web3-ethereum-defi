"""Summer finance vault support."""

import datetime
import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier
from web3.contract import Contract

from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.token import TokenDetails, fetch_erc20_details
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, VaultTechnicalRisk, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Reviewed direct Arbitrum FleetCommander and its deployment block.
_VERIFIED_ZERO_MINIMUM_DEPLOYMENT = (42161, "0x4f63cfea7458221cb3a0eee2f31f7424ad34bb58")
_VERIFIED_ZERO_MINIMUM_DEPLOYMENT_BLOCK = 312_942_348


class SummerVault(ERC4626Vault):
    """Summer Earn protocol.

    So-called "Lazy vault", also called "Fleets".

    - Ex Oasis.app, or OasisDEX

    - `About Lazy vaults <https://docs.summer.fi/lazy-summer-protocol/lazy-summer-protocol>`__
    - `Docs <https://docs.summer.fi/>`__
    - `Github repo <https://github.com/OasisDEX/summer-earn-protocol>`__
    - `Github contract source code <https://github.com/OasisDEX/summer-earn-protocol/blob/8a0eaa6e0ff420f4e574042855514590e0cc610e/packages/core-contracts/src/contracts/FleetCommander.sol>`__
    - `Share minting fee process <https://docs.summer.fi/lazy-summer-protocol/governance/tip-streams>`__
    """

    @cached_property
    def name(self) -> str:
        """Get vault name."""
        return f"Summer.fi {self.denomination_token.symbol}"

    def get_risk(self) -> VaultTechnicalRisk | None:
        return VaultTechnicalRisk.low

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="summer/FleetCommander.json",
        )

    def has_custom_fees(self) -> bool:
        """Deposit/withdrawal fees."""
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the proven amount floor for the reviewed Arbitrum FleetCommander.

        The exact-match, non-proxy deployment rejects only zero assets and
        deposits above ``maxDeposit``. It rounds ``previewDeposit`` down, then
        calls OpenZeppelin's ``_deposit`` and ``_mint`` without rejecting zero
        shares for a valid receiver. Its constructor-created BufferArk has no
        extra board amount validation. See the `Sourcify-verified deployment
        and complete source bundle <https://sourcify.dev/server/v2/contract/42161/0x4f63cfea7458221cb3a0eee2f31f7424ad34bb58?fields=all>`_
        and Summer's matching `FleetCommander source at the verified commit
        <https://github.com/OasisDEX/summer-earn-protocol/blob/8a0eaa6e0ff420f4e574042855514590e0cc610e/packages/core-contracts/src/contracts/FleetCommander.sol>`_.

        :param block_identifier: Observation block for the reviewed deployment.
        :return: Zero in denomination-token units from deployment onward, or
            ``None`` outside the reviewed scope.
        """
        if (self.chain_id, self.address.lower()) != _VERIFIED_ZERO_MINIMUM_DEPLOYMENT:
            return None
        if block_identifier == "earliest" or (isinstance(block_identifier, int) and block_identifier < _VERIFIED_ZERO_MINIMUM_DEPLOYMENT_BLOCK):
            return None
        return Decimal(0)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Fees are taken from AUM.

        https://docs.summer.fi/lazy-summer-protocol/governance/tip-streams
        """
        return self.fetch_tip_rate(block_identifier)

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """No performance fee."""
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta:
        """Buffered withdraws?"""
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def fetch_tip_rate(self, block_identifier: BlockIdentifier) -> float:
        return self.vault_contract.functions.tipRate().call(block_identifier=block_identifier) / 10**20
