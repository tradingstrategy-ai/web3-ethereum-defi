"""Ember vault support.

Ember is the investment platform and infrastructure for launching, accessing,
and distributing traditional and onchain financial products through crypto capital markets.

- `Homepage <https://ember.so/>`__
- `Documentation <https://learn.ember.so/>`__
- `Example vault on Etherscan <https://etherscan.io/address/0xf3190a3ecc109f88e7947b849b281918c798a0c4>`__
- `Audit report <https://ember.so/documents/ember_protocol_audit.pdf>`__
- Operates on Ethereum and Sui
- Uses ``protocolConfig()`` returning ``IEmberProtocolConfig`` for protocol identification
- Uses custom ``VaultDeposit`` event instead of standard ERC-4626 ``Deposit``
- Uses ``RequestRedeemed``/``RequestProcessed`` events instead of standard ``Withdraw``
- `Fee structure <https://learn.ember.so/ember-protocol/core-concepts>`__
- Management and performance fees are set per curator and embedded in the vault rate (internalised skimming)
- Fee parameters are available from the offchain API (see :py:mod:`~eth_defi.erc_4626.vault_protocol.ember.offchain_metadata`)
- Withdrawal requests go through a pending queue (``redeemShares`` -> ``processWithdrawalRequests``)
"""

import datetime
import logging
from decimal import Decimal
from functools import cached_property
from typing import TYPE_CHECKING

from eth_typing import BlockIdentifier
from web3 import Web3
from web3.contract import Contract
from web3.exceptions import ContractLogicError
from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.provider.fallback import ExtraValueError

from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.ember.offchain_metadata import (
    EmberVaultMetadata,
    fetch_ember_vault_metadata,
)
from eth_defi.erc_4626.vault_protocol.ember.tags import STRATEGY_TAGS
from eth_defi.vault.base import WithdrawalDelayType, WithdrawalPeriod
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

logger = logging.getLogger(__name__)

#: Verified Ethereum EmberVault implementations enforcing nonzero shares.
_REVIEWED_MINIMUM_IMPLEMENTATIONS = frozenset(
    {
        "0xab222201c5bd8a18dc6b340ba78a709589e01781",
        "0xd0ac2cd802604702df874bc45aee88e8884b896d",
    }
)

if TYPE_CHECKING:
    from eth_defi.erc_4626.vault_protocol.ember.deposit_redeem import EmberDepositManager


class EmberVault(ERC4626Vault):
    """Ember protocol vaults.

    - `Homepage <https://ember.so/>`__
    - `Documentation <https://learn.ember.so/>`__
    - `Fee structure <https://learn.ember.so/ember-protocol/core-concepts>`__
    - `Example vault <https://etherscan.io/address/0xf3190a3ecc109f88e7947b849b281918c798a0c4>`__
    - Ember uses a vault rate mechanism following ERC-4626 principles
    - Management fee: annualised % of AUM, accrued continuously and reflected in the vault share price
    - Performance fee: weekly % of positive performance, embedded in share price
    - Both fees are set per curator and internalised in the vault rate
    - Fee parameters available from the offchain API via :py:attr:`ember_metadata`
    - Withdrawals go through a pending queue with ``redeemShares`` -> ``processWithdrawalRequests``
    """

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the maintained classifications for this reviewed deployment.

        Only source-backed address entries are classified; an unreviewed
        deployment retains the explicit missing-information result.

        :return:
            A fresh set of strategy tags, or ``None`` when information is missing.
        """
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="ember/EmberVault.json",
        )

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the smallest amount that can mint a nonzero Ember share.

        The `current reviewed implementation <https://sourcify.dev/server/v2/contract/1/0xd0Ac2Cd802604702DF874Bc45AEE88E8884B896D?fields=all>`__
        and `earlier reviewed implementation <https://sourcify.dev/server/v2/contract/1/0xab222201c5bd8a18dc6b340ba78a709589e01781?fields=all>`__
        reject deposits in ``_deposit()`` if ``convertToShares(assets)``
        rounds to zero. ``previewMint(1)`` uses the ceiling conversion in
        ``_convertToAssets()``, yielding the assets needed for one raw share.
        The `deployment records <https://github.com/ember-protocol/Ember-Vaults-EVM/blob/1fe2b69ad29eb7f3c5718119caa48bdc178a3c31/deployments/mainnet-deployment.json>`__
        tie this implementation to the Ethereum vault proxies.

        :param block_identifier: Block at which both implementation and rate are read.
        :return: Decimal denomination-token amount, or None for an unreviewed deployment
            or a rate that has no positive preview.
        """
        if self.chain_id != 1:
            return None
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if fetch_eip1967_implementation(self.web3, self.address, block) not in _REVIEWED_MINIMUM_IMPLEMENTATIONS:
            return None
        raw_minimum = self.vault_contract.functions.previewMint(1).call(block_identifier=block)
        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_minimum) if denomination and raw_minimum > 0 else None

    @cached_property
    def ember_metadata(self) -> EmberVaultMetadata | None:
        """Offchain metadata from Ember's Bluefin API.

        Fetched from ``vaults.api.sui-prod.bluefin.io/api/v2/vaults``.
        Cached on disk and in-process to avoid repeated API calls.
        """
        return fetch_ember_vault_metadata(self.web3, self.spec.vault_address)

    @property
    def description(self) -> str | None:
        """Full vault strategy description from Ember's offchain metadata."""
        if self.ember_metadata:
            return self.ember_metadata.get("description")
        return None

    @property
    def short_description(self) -> str | None:
        """Strategy type from Ember's offchain metadata (e.g. "Stablecoin Strategy")."""
        if self.ember_metadata:
            return self.ember_metadata.get("strategy")
        return None

    def has_custom_fees(self) -> bool:
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Management fee from Ember's offchain API.

        Ember curators set their own management fee (annualised % of AUM),
        which is accrued continuously and embedded in the vault share price.
        The fee is not readable on-chain but is available from the offchain API.

        See `fee documentation <https://learn.ember.so/ember-protocol/core-concepts>`__.
        """
        if self.ember_metadata:
            return self.ember_metadata.get("management_fee")
        return None

    @cached_property
    def deposit_validator(self) -> Contract | None:
        """Resolve the validator used by the reviewed Ember deposit entry point.

        :return: Allowlist reader, or ``None`` when the validator is disabled.
        """
        try:
            data = self.web3.eth.call({"to": self.address, "data": Web3.keccak(text="vaultValidator()")[:4]})
        except (ContractLogicError, ExtraValueError) as error:
            raise NotImplementedError(f"Unreadable Ember validator for {self.address}") from error
        if len(data) != 32:
            raise NotImplementedError(f"Unreadable Ember validator for {self.address}")
        if int.from_bytes(data, "big") == 0:
            return None
        abi = [
            {"type": "function", "name": "depositAllowListCount", "inputs": [{"type": "address", "name": "vault"}], "outputs": [{"type": "uint256"}], "stateMutability": "view"},
            {"type": "function", "name": "depositAllowList", "inputs": [{"type": "address", "name": "vault"}, {"type": "address", "name": "depositor"}], "outputs": [{"type": "bool"}], "stateMutability": "view"},
        ]
        return self.web3.eth.contract(address=Web3.to_checksum_address(data[-20:]), abi=abi)

    def is_whitelisted_deposit(self) -> bool:
        """Read the validator's per-vault list; an empty list permits everyone.

        :return: Whether the deposit allowlist contains any accounts.
        """
        validator = self.deposit_validator
        return validator is not None and validator.functions.depositAllowListCount(self.address).call() > 0

    def is_account_whitelisted(self, address: str) -> bool:
        """Read the same depositor entry checked by validateDeposit.

        :param address: Account funding the Ember deposit.
        :return: Whether the current deposit list admits this account.
        """
        if not self.is_whitelisted_deposit():
            return True
        return self.deposit_validator.functions.depositAllowList(self.address, Web3.to_checksum_address(address)).call()

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Weekly performance fee from Ember's offchain API.

        Ember curators set their own performance fee (weekly % of positive performance),
        which is embedded in the vault share price.
        The fee is not readable on-chain but is available from the offchain API.

        .. note::

            This is a **weekly** rate, not annualised.

        See `fee documentation <https://learn.ember.so/ember-protocol/core-concepts>`__.
        """
        if self.ember_metadata:
            return self.ember_metadata.get("weekly_performance_fee")
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Ember withdrawals go through a pending queue.

        Uses the ``withdrawalPeriodDays`` from the offchain API if available,
        otherwise defaults to 4 days.
        """
        withdrawal_period = self.get_withdrawal_period()
        if withdrawal_period:
            return withdrawal_period.estimated_settlement
        return datetime.timedelta(days=4)

    def get_withdrawal_period(self) -> WithdrawalPeriod | None:
        """Return Ember's non-binding operator settlement estimate.

        Ember's offchain API publishes the per-vault ``withdrawalPeriodDays``
        service estimate for its operator-driven redemption queue. The contract
        has no corresponding deadline: an operator can process a request
        earlier, later, or not at all. The value is therefore exported only as
        ``estimated_settlement`` for backtesting and does not produce binding
        ``min_period`` or ``max_period`` values.

        :return:
            Asynchronous withdrawal metadata with an offchain settlement
            estimate, or ``None`` when the API has no valid per-vault value.
        """
        metadata = self.ember_metadata
        withdrawal_period_days = metadata.get("withdrawal_period_days") if metadata else None
        if not isinstance(withdrawal_period_days, int) or withdrawal_period_days <= 0:
            return None
        return WithdrawalPeriod(
            min_period=None,
            max_period=None,
            delay_type=WithdrawalDelayType.delay,
            estimated_settlement=datetime.timedelta(days=withdrawal_period_days),
        )

    def fetch_minimum_redemption(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Fetch Ember's minimum queued redemption in decimal share units.

        Ember's ``minWithdrawableShares()`` is checked by its
        ``redeemShares`` request path, so it is a redemption minimum rather
        than a withdrawal-capacity value.

        :param block_identifier:
            Block at which to read the configured minimum.
        :return:
            Decimal share minimum.
        """
        minimum_raw = int(
            self.vault_contract.functions.minWithdrawableShares().call(
                block_identifier=block_identifier,
            )
        )
        return self.share_token.convert_to_decimals(minimum_raw)

    def get_deposit_manager(self) -> "EmberDepositManager":
        """Create Ember's synchronous-deposit, asynchronous-redemption manager.

        Ember's custom ``redeemShares`` queue cannot use the generic ERC-4626
        redemption implementation, because final assets are paid by an operator
        transaction rather than a depositor-owned claim.

        :return:
            Protocol-specific Ember deposit manager.
        """
        from eth_defi.erc_4626.vault_protocol.ember.deposit_redeem import EmberDepositManager

        return EmberDepositManager(self)

    def get_deposit_manager_capability(self):
        """Declare Ember's complete mixed synchronous/asynchronous lifecycle.

        This static capability states adapter implementation coverage only. It
        does not promise current deposits, withdrawal capacity or operator
        processing timing.

        :return:
            Ember's public deposit-manager capability metadata.
        """
        from eth_defi.vault.deposit_redeem import VaultDepositManagerCapability

        return VaultDepositManagerCapability(
            can_deposit=True,
            can_redeem=True,
            deposit_flow="synchronous",
            redemption_flow="asynchronous",
            # Ember redemption is terminal only after force_settle validates a
            # request-specific operator event and positive direct payout.
            supports_anvil_settlement=True,
        )

    def get_notes(self) -> str | None:
        """Get notes for this vault.

        - Returns manual notes from the vault flags if set
        - Otherwise falls back to the full description from Ember's offchain metadata
        """
        manual_notes = super().get_notes()
        if manual_notes:
            return manual_notes
        return self.description

    def get_link(self, referral: str | None = None) -> str:
        return "https://ember.so/earn"
