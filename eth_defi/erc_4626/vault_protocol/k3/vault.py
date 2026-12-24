"""K3 asynchronous epoch-settled vault readers.

See https://github.com/K3-Capital/k3-vault-contracts/blob/main/ARCHITECTURE.md.
Direct wrappers use operator-reported post-fee NAV at settlement. Amphor-backed
MetaVaultWrapper deployments value underlying vault shares at the last settled rate. The reader
has no certified transaction manager; generic ERC-4626 execution is unsafe.
"""

# Protocol interface overrides intentionally retain constant return values.
# ruff: noqa: PLR6301

from decimal import Decimal
from functools import cached_property
from typing import TYPE_CHECKING

from eth_typing import BlockIdentifier
from web3 import Web3

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.k3.constants import K3_BASE_METAVAULT_MINIMUM_DEPOSIT_ROUTE, K3_DIRECT_MINIMUM_DEPOSIT_ROUTES
from eth_defi.erc_4626.vault_protocol.k3.offchain_metadata import K3VaultMetadata, fetch_k3_vault_metadata
from eth_defi.erc_4626.vault_protocol.k3.tags import STRATEGY_TAGS
from eth_defi.types import Percent
from eth_defi.vault.base import WithdrawalDelayType, WithdrawalPeriod, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

if TYPE_CHECKING:
    from eth_defi.vault.deposit_redeem import VaultDepositManager


#: Length of an ABI-encoded scalar.
EVM_WORD_BYTES = 32

#: ERC-1967 slot linking the direct wrapper to its beacon.
K3_BEACON_SLOT = int.from_bytes(Web3.keccak(text="eip1967.proxy.beacon"), "big") - 1


class K3Vault(ERC4626Vault):
    """Read K3's allowlisted wrappers with separate request and claim phases.

    ``maxDeposit`` and ``maxRedeem`` describe settled controller claims, not
    global request capacity. ``paused`` can block new requests; MetaVaultWrapper
    additionally enforces account blacklists and underlying-vault conditions.
    """

    @cached_property
    def k3_metadata(self) -> K3VaultMetadata | None:
        """Fetch first-party identity once per reader instance.

        :return: Validated offchain identity or ``None`` on a registry outage.
        """
        return fetch_k3_vault_metadata(self.chain_id, self.vault_address)

    @property
    def description(self) -> str | None:
        """Return researched individual-vault copy without registry boilerplate.

        Registry identity remains available through :attr:`k3_metadata`.
        Product descriptions use their own sources and do not depend on a
        successful registry request.

        :return: Normalised Markdown, or ``None`` for an unreviewed vault.
        """
        copy = get_handwritten_vault_metadata(self.chain_id, self.vault_address)
        if copy is None:
            return None
        return normalise_vault_description(copy.description)

    @property
    def short_description(self) -> str | None:
        """Return the maintained one-sentence product summary.

        :return: Plain single-line summary, or ``None`` for an unreviewed vault.
        """
        copy = get_handwritten_vault_metadata(self.chain_id, self.vault_address)
        return normalise_vault_short_description(copy.short_description) if copy else None

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return evidence-based tags, retaining unknown strategies where undisclosed.

        :return: Independent tag set or ``None``.
        """
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)

    def get_link(self, referral: str | None = None) -> str:
        """Return K3's public app.

        :param referral: Unused referral identifier.
        :return: Official application URL.
        """
        del referral
        return "https://app.k3.capital/"

    def get_management_fee(self, block_identifier: BlockIdentifier) -> Percent | None:
        """Keep unconfirmed investment-account fee rates unknown.

        The cbBTC documentation gives defaults subject to vault-specific terms,
        which do not establish a rate for a particular block or other products.

        :param block_identifier: Compatibility argument; no fee rate is exposed.
        :return: ``None``, not a zero-fee claim.
        """
        del block_identifier
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> Percent | None:
        """Keep unconfirmed performance fee rates unknown.

        Published cbBTC defaults can be overridden by vault-specific terms;
        the reader cannot verify an effective rate from contract state.

        :param block_identifier: Compatibility argument; no fee rate is exposed.
        :return: ``None``.
        """
        del block_identifier
        return None

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report zero only for K3 routes whose active implementations were reviewed.

        The direct ``SmartAccountWrapper`` deployments reject zero requested
        assets and a zero received balance delta, but impose no positive floor.
        Their ``requestDeposit()`` implementations delegate to
        ``EpochStagedERC7540Vault`` and are checked through the proxy's beacon
        and implementation at one block. The cbBTC deployment has both its
        original and current verified implementation in the allowlist because
        its beacon was upgraded. Settlement and partial claims round share
        calculations down, but zero-share results do not revert: settlement
        mints only when the calculated share amount is positive, while claim
        consumption rejects zero assets and does not reject zero shares.
        The deployment records bind these wrappers to cbBTC, USDe and cirBTC
        denomination tokens respectively.

        The Base MetaVault route is also covered when its active wrapper
        implementation, configured ``infraVault`` and target implementation
        match the reviewed deployment. The wrapper rejects only zero assets.
        Its initializer requires the underlying token to match the infra-vault
        asset. The Amphor ``AsyncVault`` checks its maximum request amount as a
        ceiling, and ``_createDepositRequest()`` records the amount without a
        lower-bound check. Pause, vault-open and account checks affect
        availability, not the amount floor. The Monad MetaVault target source
        is unavailable, so that route and all unreviewed or upgraded routes
        remain unknown.

        Source evidence:

        * `cbBTC current verified implementation <https://etherscan.io/address/0xa1e654a7d819a71f97ca1b3e717b0be5344cb4d4#code>`__
        * `cbBTC deployment record <https://github.com/K3-Capital/k3-vault-contracts/blob/main/deployments/1/0x009c02a73706a68e0ae0209235408206E4F53709/deployment.json>`__
        * `cbBTC pinned wrapper source <https://github.com/K3-Capital/erc7540-wrapper/blob/46abe4206993dc5340e092e30e78a45caaf02357/src/SmartAccountWrapper.sol>`__ and `deposit implementation <https://github.com/K3-Capital/erc7540-wrapper/blob/46abe4206993dc5340e092e30e78a45caaf02357/src/EpochStagedERC7540Vault.sol>`__
        * `USDe deployment record <https://github.com/K3-Capital/k3-vault-contracts/blob/main/deployments/1/0x333333c5DEF8368C3fCc9c378cedc0f709Fa5ECB/deployment.json>`__
        * `USDe pinned wrapper source <https://github.com/K3-Capital/k3-vault-contracts/blob/24203cb8dac7d8810e63f5846151076e9ab55c61/src/SmartAccountWrapper.sol>`__ and `deposit implementation <https://github.com/K3-Capital/k3-vault-contracts/blob/24203cb8dac7d8810e63f5846151076e9ab55c61/src/EpochStagedERC7540Vault.sol>`__
        * `cirBTC deployment record <https://github.com/K3-Capital/k3-vault-contracts/blob/main/deployments/5042/0x56fb80282BB565dE67c196924dda0138e30323BE/deployment.json>`__
        * `cirBTC pinned wrapper source <https://github.com/K3-Capital/erc7540-wrapper/blob/3a78d05b3481a09fbd696b7a0a93474f9887cfc8/src/SmartAccountWrapper.sol>`__ and `deposit implementation <https://github.com/K3-Capital/erc7540-wrapper/blob/3a78d05b3481a09fbd696b7a0a93474f9887cfc8/src/EpochStagedERC7540Vault.sol>`__
        * `Base MetaVault implementation <https://basescan.org/address/0x8c4f97ce5b2eea713728729aec08e48bce588216#code>`__ and `configured Amphor implementation <https://basescan.org/address/0x7bce9d05008458f696c94d8604a1ae9eb2ab09ca#code>`__.
        * `Base configured Amphor proxy <https://basescan.org/address/0x3e068d2d02c1fceab1fcdfdfcc1b3964de0f1f80#code>`__.

        :param block_identifier: Block used to read proxy configuration and
            implementations. ``"latest"`` is resolved to a block number first.
        :return: ``Decimal(0)`` for a reviewed active route, otherwise ``None``.
        """
        route_key = (self.chain_id, self.vault_address.lower())
        direct_route = K3_DIRECT_MINIMUM_DEPOSIT_ROUTES.get(route_key)
        base_chain, base_address, base_implementation, expected_infra, infra_implementation = K3_BASE_METAVAULT_MINIMUM_DEPOSIT_ROUTE
        if direct_route is None and route_key != (base_chain, base_address):
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if direct_route is not None:
            expected_beacon, reviewed_implementations = direct_route
            beacon_slot = self.web3.eth.get_storage_at(self.address, K3_BEACON_SLOT, block_identifier=block)
            beacon_address = Web3.to_checksum_address(beacon_slot[-20:])
            if beacon_address.lower() != expected_beacon:
                return None
            beacon = get_deployed_contract(self.web3, "lagoon/UpgradeableBeacon.json", beacon_address)
            implementation = beacon.functions.implementation().call(block_identifier=block).lower()
            return Decimal(0) if implementation in reviewed_implementations else None

        if fetch_eip1967_implementation(self.web3, self.address, block) != base_implementation:
            return None
        wrapper = get_deployed_contract(self.web3, "k3/MetaVaultWrapper.json", self.address)
        configured_infra_vault = wrapper.functions.getInfraVault().call(block_identifier=block)
        if configured_infra_vault.lower() != expected_infra:
            return None
        if fetch_eip1967_implementation(self.web3, configured_infra_vault, block) != infra_implementation:
            return None
        return Decimal(0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Describe operator-dependent settlement without promising a duration.

        :return: Asynchronous delay with unknown bounds.
        """
        return WithdrawalPeriod(None, None, WithdrawalDelayType.delay)

    def can_check_deposit(self) -> bool:
        """Disable the misleading zero-address claim-capacity probe.

        :return: ``False``; request availability uses the pause flag instead.
        """
        return False

    def can_check_redeem(self) -> bool:
        """Disable the zero-address redemption-claim probe.

        :return: ``False`` because claim balances are controller-specific.
        """
        return False

    def _fetch_request_closed_reason(self) -> str | None:
        """Read the request pause gate without conflating it with claims.

        :return: Pause reason or ``None``. RPC failures propagate as unknown.
        """
        value = self.web3.eth.call({"to": self.vault_address, "data": bytes.fromhex("5c975abb")}, block_identifier=self._get_block_identifier())
        if len(value) != EVM_WORD_BYTES or int.from_bytes(value) not in {0, 1}:
            message = "Invalid K3 paused() response"
            raise ValueError(message)
        return "New requests are paused" if int.from_bytes(value) else None

    def fetch_deposit_closed_reason(self) -> str | None:
        """Read whether new deposit requests are paused.

        :return: Request pause reason, or ``None``.
        """
        return self._fetch_request_closed_reason()

    def fetch_redemption_closed_reason(self) -> str | None:
        """Read whether new redemption requests are paused.

        :return: Request pause reason, or ``None``; account gates are separate.
        """
        return self._fetch_request_closed_reason()

    def supports_generic_deposit_manager(self) -> bool:
        """Prevent generic synchronous execution of asynchronous claim methods.

        :return: ``False`` until a dedicated lifecycle is certified.
        """
        return False

    def get_deposit_manager(self) -> "VaultDepositManager":
        """Reject execution until the complete K3 lifecycle has guarded coverage.

        :return: Never returns.
        :raises NotImplementedError: K3 execution is not certified.
        """
        message = "K3 asynchronous transaction execution is not supported"
        raise NotImplementedError(message)
