"""Ember vault support.

Ember is the investment platform and infrastructure for launching, accessing,
and distributing traditional and onchain financial products through crypto capital markets.

- `Homepage <https://ember.so/>`__
- `Documentation <https://learn.ember.so/>`__
- `Example vault on Etherscan <https://etherscan.io/address/0xf3190a3ecc109f88e7947b849b281918c798a0c4>`__
- `Protocol security documentation <https://learn.ember.so/ember-protocol/security>`__
- This adapter covers Ember's EVM vaults
- Discovery identifies Ember's redemption queue with ``getPendingWithdrawalsLength()``
- Uses custom ``VaultDeposit`` event instead of standard ERC-4626 ``Deposit``
- Uses ``RequestRedeemed``/``RequestProcessed`` events instead of standard ``Withdraw``
- `Fee structure <https://learn.ember.so/ember-protocol/core-concepts>`__
- Management and performance fees are set per curator and embedded in the vault rate (internalised skimming)
- Fee parameters are available from the offchain API (see :py:mod:`~eth_defi.erc_4626.vault_protocol.ember.offchain_metadata`)
- Withdrawal requests go through a pending queue (``redeemShares`` -> ``processWithdrawalRequests``)

:class:`EmberVault` reads deposit limits in assets and redemption limits
in shares. The cost simulator uses both when sizing a round trip, then
obtains the queue-aware manager through :meth:`EmberVault.get_simulation_deposit_manager`.
The manager matches a later operator payout to the investor's ticket.
See :mod:`eth_defi.erc_4626.vault_protocol.ember.deposit_redeem` for the
distinction between the last investor transaction and the final payout.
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
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.ember.deposit_redeem import EmberDepositManager, EmberQueuedDepositManager
from eth_defi.erc_4626.vault_protocol.ember.offchain_metadata import (
    EmberVaultMetadata,
    fetch_ember_vault_metadata,
)
from eth_defi.erc_4626.vault_protocol.ember.tags import get_strategy_tags as get_ember_strategy_tags
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.vault.base import WithdrawalDelayType, WithdrawalPeriod
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag

logger = logging.getLogger(__name__)

#: Verified Ethereum EmberVault implementations enforcing nonzero shares.
_REVIEWED_MINIMUM_IMPLEMENTATIONS = frozenset(
    {
        "0xab222201c5bd8a18dc6b340ba78a709589e01781",
        "0x4ffdadba95318d5839308f03e931080ff3f54b7b",
        "0xce420b5fa18472676fe0d6452ccbad3ea1473f71",
        "0xd0ac2cd802604702df874bc45aee88e8884b896d",
    }
)

#: Ethereum vaults with a reviewed public ParkingLot deposit lifecycle.
EMBER_QUEUE_SIMULATION_VAULT_IDS = frozenset(
    {
        "1-0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26",  # Ember TulipaPRWA
        "1-0xbfda6fb6e61bdeb2a2ce3befebbd4939d0d828aa",  # Enigma ONE USD
    }
)

if TYPE_CHECKING:
    from eth_defi.vault.deposit_redeem import VaultDepositManager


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

        Only source-backed chain and address entries are classified; an unreviewed
        deployment retains the explicit missing-information result.

        :return:
            A fresh set of strategy tags, or ``None`` when information is missing.
        """
        return get_ember_strategy_tags(self.spec.chain_id, self.vault_address)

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

        The `v2.7.0 <https://sourcify.dev/server/v2/contract/1/0xd0Ac2Cd802604702DF874Bc45AEE88E8884B896D?fields=all>`__,
        `v2.3.1 <https://sourcify.dev/server/v2/contract/1/0xab222201c5bd8a18dc6b340ba78a709589e01781?fields=all>`__,
        `v2.2.0 <https://sourcify.dev/server/v2/contract/1/0x4ffDaDBa95318D5839308f03E931080Ff3f54B7B?fields=all>`__,
        and `v1.1.1 <https://sourcify.dev/server/v2/contract/1/0xcE420B5Fa18472676Fe0d6452CcBAd3ea1473f71?fields=all>`__
        implementations floor ``convertToShares(assets)`` and revert in
        ``_deposit()`` when it returns zero. Their rate conversion rounds shares
        down, while ``previewMint(1)`` uses ceiling-rounded
        ``_convertToAssets()`` and returns the smallest denomination amount that
        mints one raw share. ``_deposit()`` also requires positive assets. The
        pinned `mainnet deployment record
        <https://github.com/ember-protocol/Ember-Vaults-EVM/blob/1fe2b69ad29eb7f3c5718119caa48bdc178a3c31/deployments/mainnet-deployment.json>`__
        maps the six registered catalogue proxies to v2.7.0. The registered
        `Ember YN proxy <https://etherscan.io/address/0x821fc97196d47566b618d27515df2c5201cc4125#code>`__
        and exact-match `Pharos Alpha proxy
        <https://sourcify.dev/server/v2/contract/1/0xde88C15bbc9c4254a147a964f1FC937BAE12712e?fields=all>`__
        resolve to v2.2.0. The `Ember ETH proxy
        <https://sourcify.dev/server/v2/contract/1/0x7e1916fa3bb694d4e7a038771e8fe97222e775ca?fields=all>`__
        resolves to v1.1.1. Sourcify has no YN record, so its verified Etherscan
        proxy source is used for that mapping.

        ``deposit()`` also checks account eligibility, pause state, blacklist,
        sub-account status, and the optional parking-lot/validator route. Those
        checks depend on the caller or vault state. The validator
        ``validateDeposit(vault, depositor)`` receives the vault and depositor
        addresses. ``maxTVL`` is
        a separate upper-capacity check. The
        `versioned vault source
        <https://github.com/ember-protocol/Ember-Vaults-EVM/blob/1fe2b69ad29eb7f3c5718119caa48bdc178a3c31/contracts/EmberVault.sol>`__
        and `validator source
        <https://github.com/ember-protocol/Ember-Vaults-EVM/blob/1fe2b69ad29eb7f3c5718119caa48bdc178a3c31/contracts/EmberVaultValidator.sol>`__
        show these checks. ``asset()`` is the accepted ERC-20 denomination.
        Where configured, the `Ember deposit parking lot
        <https://github.com/ember-protocol/Ember-Vaults-EVM/blob/1fe2b69ad29eb7f3c5718119caa48bdc178a3c31/contracts/EmberDepositParkingLot.sol>`__
        queues positive amounts and forwards each amount to ``deposit()``,
        where the same vault checks apply.
        The EIP-1967 implementation and ``previewMint(1)`` are both read at
        ``block_identifier`` so an upgraded proxy is covered only when its
        active implementation is reviewed.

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
        """Return the reviewed strategy description or Ember's catalogue text."""
        if reviewed := get_handwritten_vault_metadata(self.chain_id, self.address):
            return reviewed.description
        if self.ember_metadata:
            return self.ember_metadata.get("description")
        return None

    @property
    def short_description(self) -> str | None:
        """Return the reviewed listing summary or Ember's strategy label."""
        if reviewed := get_handwritten_vault_metadata(self.chain_id, self.address):
            return reviewed.short_description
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
        return EmberDepositManager(self)

    def get_simulation_deposit_manager(self) -> "VaultDepositManager":
        """Select the public deposit path for the reviewed queue deployments.

        :return: Fork manager for the reviewed queue or the existing direct manager.
        """
        if self.spec.as_string_id() in EMBER_QUEUE_SIMULATION_VAULT_IDS:
            return EmberQueuedDepositManager(self)
        return super().get_simulation_deposit_manager()

    @staticmethod
    def should_invalidate_cost_observation(vault_id: str, direction: str, last_success: dict | None) -> bool:  # noqa: ARG004 - Both directions depend on the queue.
        # An exit simulation acquires its shares through the same deposit route.
        # Remeasure both directions when the old direct adapter supplied the result.
        return vault_id in EMBER_QUEUE_SIMULATION_VAULT_IDS and (last_success is None or last_success.get("adapter") != EmberQueuedDepositManager.__name__)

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
