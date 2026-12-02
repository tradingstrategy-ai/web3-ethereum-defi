"""Yearn vault support."""

import datetime
import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3.contract import Contract
from web3.exceptions import ABIFunctionNotFound, BadFunctionCallOutput, ContractLogicError

from eth_defi.abi import ZERO_ADDRESS_STR, fetch_erc1167_implementation, get_deployed_contract
from eth_defi.erc_4626.core import ERC4626Feature, get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.yearn.deposit_redeem import YearnV3DepositManager
from eth_defi.erc_4626.vault_protocol.yearn.notes import YEARN_VAULT_NOTES
from eth_defi.erc_4626.vault_protocol.yearn.offchain_metadata import (
    YearnDetectedVaultCatalogue,
    YearnDetectedVaultMetadata,
    extract_yearn_short_description,
    fetch_yearn_detected_vaults,
    fetch_yearn_vault_endorsement,
    resolve_yearn_vault_endorsement,
)
from eth_defi.erc_4626.vault_protocol.yearn.tags import get_strategy_tags
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, VaultSpec, WithdrawalPeriod
from eth_defi.vault.flag import NOT_IN_YEARN_FRONTEND, VaultFlag
from eth_defi.vault.handwritten_metadata import BIRCH_HILL_VAULT_METADATA
from eth_defi.vault.strategy_tag import StrategyTag

logger = logging.getLogger(__name__)

#: Verified Yearn V3 implementation targets with source-proven one-share deposits.
YEARN_V3_MINIMUM_DEPOSIT_CLONE_IMPLEMENTATIONS = frozenset(
    {
        (1, "0x1ab62413e0cf2ebeb73da7d40c70e7202ae14467"),
        (100, "0x1ab62413e0cf2ebeb73da7d40c70e7202ae14467"),
        (137, "0x1ab62413e0cf2ebeb73da7d40c70e7202ae14467"),
        # Preserve the reviewed Base implementation pair even though it has
        # no clone in the current catalogue snapshot.
        (8453, "0x1ab62413e0cf2ebeb73da7d40c70e7202ae14467"),
        (42161, "0x1ab62413e0cf2ebeb73da7d40c70e7202ae14467"),
        (42161, "0x2e417e8cd5cdc38565c5c65ae00bf4332b84799d"),
        (56, "0xf51c84c5d4eb01cfc9883297f1324171848fc324"),
        (8453, "0xeb75af12cf3683bc52525279a3642fdf0862de16"),
        (1, "0xca78af7443f3f8fa0148b746cb18ff67383cdf3f"),
        (143, "0xdd3fa86409658d207a9be0141ee560c8db557824"),
        (1, "0xd8063123bba3b480569244ae66bfe72b6c84b00d"),
        (137, "0xd8063123bba3b480569244ae66bfe72b6c84b00d"),
        (43114, "0xd8063123bba3b480569244ae66bfe72b6c84b00d"),
        (747474, "0xd8063123bba3b480569244ae66bfe72b6c84b00d"),
        (8453, "0xd8063123bba3b480569244ae66bfe72b6c84b00d"),
        (9745, "0xd8063123bba3b480569244ae66bfe72b6c84b00d"),
    }
)

#: Directly deployed verified Yearn V3 contracts with no post-deposit hook.
YEARN_V3_MINIMUM_DEPOSIT_DIRECT_DEPLOYMENTS = frozenset(
    {
        (1, "0xe206656cd31d971b0ec6d2bf5d17d59e784cc310"),
        (137, "0x90b2f54c6addad41b8f6c4fccd555197bc0f773b"),
        (137, "0xa013fbd4b711f9ded6fb09c1c0d358e2fbc2eaa0"),
        (137, "0xbb287e6017d3deb0e2e65061e8684eab21060123"),
        (137, "0xf54a15f6da443041bb075959ea66ee47655ddfca"),
        (42161, "0x6faf8b7ffee3306efcfc2ba9fec912b4d49834c1"),
        (42161, "0xc0ba9bfed28ab46da48d2b69316a3838698ef3f5"),
    }
)

#: Verified release ABIs for stateful deposit-route checks.
YEARN_V3_MINIMUM_DEPOSIT_ROUTE_ABIS = {
    "0xca78af7443f3f8fa0148b746cb18ff67383cdf3f": "yearn/YearnV3Vault303.json",
    # The existing hook ABI has identical signatures for the three getters
    # used here on the verified 3.1.0 Monad implementation.
    "0xdd3fa86409658d207a9be0141ee560c8db557824": "yearn/BirchHillV3Vault.json",
    "0xd8063123bba3b480569244ae66bfe72b6c84b00d": "yearn/YearnV3Vault304.json",
}

#: Birch Hill's hook-enabled Yearn V3 deployment on Base, source-reviewed 2026-11-06.
#: https://basescan.org/address/0xa5afd3a598ef000a5edd96ed65929ac7a6feea39#code
BIRCH_HILL_RWA_USDC = VaultSpec(8453, HexAddress("0xa5afd3a598ef000a5edd96ed65929ac7a6feea39"))

#: Immutable hook whose immutable receiver gate enforces a positive account whitelist.
#: https://basescan.org/address/0x486aaf6bb111a837664331db65b811d5d707533e#code
#: https://basescan.org/address/0x985b68740ab9aae2863d002ca208725c76e42fd5#code
BIRCH_HILL_DEPOSIT_HOOK = HexAddress("0x486aaf6bb111a837664331db65b811d5d707533e")


def create_yearn_vault_link(chain_id: int, vault_address: HexAddress) -> str:
    """Create the current Yearn frontend URL for a vault.

    :param chain_id:
        EVM chain ID where the vault is deployed.
    :param vault_address:
        Yearn vault or TokenizedStrategy contract address.
    :return:
        Current Yearn vault page URL for this chain/address pair.
    """

    return f"https://yearn.fi/vaults/{chain_id}/{vault_address.lower()}"


class YearnDetectedVaultMetadataMixin:
    """Expose positive Yearn website metadata for supported Yearn adapters.

    The public detected-vault endpoint is not an exhaustive adapter registry.
    It may confirm a page and provide its description, but its absence must
    never mark a vault as unofficial.
    """

    @cached_property
    def yearn_detected_vaults(self) -> YearnDetectedVaultCatalogue | None:
        """Fetch the public Yearn catalogue while preserving outage state.

        :return:
            Fetched catalogue, or ``None`` when temporarily unavailable.
        """

        return fetch_yearn_detected_vaults()

    @cached_property
    def yearn_detected_metadata(self) -> YearnDetectedVaultMetadata | None:
        """Get positive public Yearn metadata for this vault when it is listed.

        :return:
            Public-page metadata, or ``None`` when the vault is absent or the
            catalogue is temporarily unavailable.
        """

        if self.get_protocol_name() != "Yearn" or self.yearn_detected_vaults is None:
            return None
        return self.yearn_detected_vaults.get(self.chain_id, self.vault_address)

    @property
    def description(self) -> str | None:
        """Prefer reviewed deployment copy before consulting Yearn website metadata.

        :return:
            Reviewed copy or Yearn-authored description, otherwise ``None``.
        """

        reviewed = BIRCH_HILL_VAULT_METADATA.get((self.chain_id, self.vault_address.lower()))
        if reviewed:
            return reviewed.description
        metadata = self.yearn_detected_metadata
        return metadata.description if metadata else None

    @property
    def short_description(self) -> str | None:
        """Prefer a reviewed summary before extracting one from the website description.

        :return:
            Reviewed summary or compact Yearn-authored description, otherwise ``None``.
        """

        reviewed = BIRCH_HILL_VAULT_METADATA.get((self.chain_id, self.vault_address.lower()))
        if reviewed:
            return reviewed.short_description
        return extract_yearn_short_description(self.description)

    def get_link(self, referral: str | None = None) -> str:
        """Return a Yearn link unless attribution is explicitly excluded.

        :param referral:
            Ignored legacy referral parameter retained for compatibility.
        :return:
            Canonical Yearn vault-page or generic explorer URL.
        """

        features = getattr(self, "features", None)
        if features and ERC4626Feature.yearn_registry_excluded in features:
            return super().get_link(referral)
        return create_yearn_vault_link(self.chain_id, self.vault_address)


class YearnV3Vault(YearnDetectedVaultMetadataMixin, ERC4626Vault):
    """Yearn V3 vaults.

    - Yearn V3 vaults are ERC-4626-compliant vaults with multiple strategies, built with Vyper (not Solidity)
    - Yearn vault can have multiple strategies, identified by calling `get_default_queue()`.
    - Withdraw happens in the order of this strategy queue
    - The queue strategies can be `SiloStrategy` and other Yearn vault contracts
    - Fees are internalised and built into the share price: strategies take profit by minting more shares to themselves.
      This is why external fees are set to zero.

    More information:

    - Example `Yearn v3 vault <https://arbiscan.io/address/0x9fa306b1f4a6a83fec98d8ebbabedff78c407f6b>`__ (Vyper)
    - `Vault contract on Github <https://github.com/yearn/yearn-vaults-v3/blob/master/contracts/VaultV3.vy>`__
    - Example `SiloStrategy contract <https://arbiscan.io/address/0xA4B8873B4629c20f2167c0A2bC33B6AF8699dDc1#code>`__
    - `Yearn yDaemon metadata repository <https://github.com/yearn/ydaemon/tree/main/data/meta/vaults>`__ records frontend endorsement and inclusion; its data distinguishes third-party V3-compatible contracts from Yearn products.
    - Use `Yearn Powerglove to explore exposure and allocation of Yearn vaults <https://yearn-powerglove.vercel.app/vaults/42161/0xb739AE19620f7ECB4fb84727f205453aa5bc1AD2>`__

    Max withdrawl:

    .. code-block:: none

        def _max_withdraw(
            owner: address,
            max_loss: uint256,
            strategies: DynArray[address, MAX_QUEUE]
        ) -> uint256:
            '''
            @dev Returns the max amount of `asset` an `owner` can withdraw.

            This will do a full simulation of the withdraw in order to determine
            how much is currently liquid and if the `max_loss` would allow for the
            tx to not revert.

            This will track any expected loss to check if the tx will revert, but
            not account for it in the amount returned since it is unrealised and
            therefore will not be accounted for in the conversion rates.

            i.e. If we have 100 debt and 10 of unrealised loss, the max we can get
            out is 90, but a user of the vault will need to call withdraw with 100
            in order to get the full 90 out.
            '''

    Withdrawal:

    .. code-block:: none

        @internal
        def _withdraw_from_strategy(strategy: address, assets_to_withdraw: uint256):
            '''
            This takes the amount denominated in asset and performs a {redeem}
            with the corresponding amount of shares.

            We use {redeem} to natively take on losses without additional non-4626 standard parameters.
            '''
            # Need to get shares since we use redeem to be able to take on losses.
            shares_to_redeem: uint256 = min(
                # Use previewWithdraw since it should round up.
                IStrategy(strategy).previewWithdraw(assets_to_withdraw),
                # And check against our actual balance.
                IStrategy(strategy).balanceOf(self)
            )
            # Redeem the shares.
            IStrategy(strategy).redeem(shares_to_redeem, self, self)

    Taking profit:

    .. code-block:: none

        def _process_report(strategy: address) -> (uint256, uint256):
            ```
            Processing a report means comparing the debt that the strategy has taken
            with the current amount of funds it is reporting. If the strategy owes
            less than it currently has, it means it has had a profit, else (assets < debt)
            it has had a loss.

            Different strategies might choose different reporting strategies: pessimistic,
            only realised P&L, ... The best way to report depends on the strategy.

            The profit will be distributed following a smooth curve over the vaults
            profit_max_unlock_time seconds. Losses will be taken immediately, first from the
            profit buffer (avoiding an impact in pps), then will reduce pps.

            Any applicable fees are charged and distributed during the report as well
            to the specified recipients.

            Can update the vaults `totalIdle` to account for any airdropped tokens by
            passing the vaults address in as the parameter.
            ```
    """

    whitelist_notes = "Legacy Yearn deployments without deposit_limit_module() use the adapter's permissionless compatibility default; an explicit custom module remains unknown."

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Resolve reviewed Yearn deployments before inherited wrapper metadata.

        Keep the existing fallback for vaults outside the reviewed mapping.

        :return: Maintained strategy tags, or ``None`` when unclassified.
        """
        return get_strategy_tags(self.chain_id, self.vault_address) or super().get_strategy_tags()

    @cached_property
    def vault_contract(self) -> Contract:
        """Bind the deployment-specific Yearn vault interface.

        Birch Hill's verified hook variant has a separate ABI; canonical
        Yearn deployments retain their existing interface. Provenance is
        recorded in ``eth_defi/abi/yearn/README.md``.

        :return: Contract bound to this vault's deployment address.
        """

        # TODO: Detect SiloStrategy, use different ABI if needed

        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="yearn/BirchHillV3Vault.json" if self.spec == BIRCH_HILL_RWA_USDC else "yearn/YearnV3Vault.json",
        )

    def get_default_queue(self) -> list[HexAddress]:
        return self.vault_contract.functions.get_default_queue().call()

    def get_deposit_manager(self) -> YearnV3DepositManager:
        """Create the Yearn-aware ERC-4626 deposit manager.

        :return:
            Manager that distinguishes a global Yearn deposit cap from an
            account-specific deposit-limit module.
        """
        return YearnV3DepositManager(self)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the source-proven one-raw-share boundary for reviewed Yearn V3 routes.

        The pinned `Yearn release registry <https://github.com/yearn/yearn-devdocs/blob/622dd935f431d144a2dbe6306cabb9cc9e56b875/src/ethereum/constants.ts>`__
        maps the canonical 3.0.2, 3.0.3 and 3.0.4 originals to their factories.
        Each reviewed clone must match the chain and implementation in the
        source inventory.
        Verified V3 source targets include the `3.0.2 implementation on Arbitrum <https://arbiscan.io/address/0x1ab62413e0cf2ebeb73da7d40c70e7202ae14467#code>`__,
        its `second Arbitrum implementation <https://arbiscan.io/address/0x2e417e8cd5cdc38565c5c65ae00bf4332b84799d#code>`__,
        `BNB Chain implementation <https://bscscan.com/address/0xf51c84c5d4eb01cfc9883297f1324171848fc324#code>`__,
        `Base implementation <https://basescan.org/address/0xeb75af12cf3683bc52525279a3642fdf0862de16#code>`__,
        `3.0.3 Ethereum implementation <https://etherscan.io/address/0xca78af7443f3f8fa0148b746cb18ff67383cdf3f#code>`__
        and `3.0.4 Ethereum implementation <https://etherscan.io/address/0xd8063123bba3b480569244ae66bfe72b6c84b00d#code>`__.
        Their ``deposit()`` paths round share conversion down and reject zero
        shares. ``previewMint(1)`` inverts the same conversion and rounds up.
        The 3.0.2 deposit-limit module receives only the receiver and supplies
        an upper capacity bound. Releases 3.0.3 and 3.0.4 can allocate into a
        strategy after minting, so this reader reports a floor only when the
        block-pinned ``auto_allocate()`` value is false.

        The separate `3.1.0 Monad implementation <https://sourcify.dev/server/v2/contract/143/0xdd3fa86409658d207a9be0141ee560c8db557824?fields=sources>`__
        invokes ``post_deposit(sender, receiver, assets, shares)``. The reader
        uses the existing complete Birch Hill hook ABI, whose ``deposit_hook``,
        ``auto_allocate`` and ``previewMint`` signatures match this verified
        source, and returns a floor only with the hook unset and allocation
        disabled. Birch Hill's `3.1.1 implementation <https://basescan.org/address/0xc1f484dee9a586c122d658b8afe3436c2f4290be#code>`__
        may also call an amount-aware, sender-specific
        `deposit hook <https://basescan.org/address/0x486aaf6bb111a837664331db65b811d5d707533e#code>`__,
        so that route returns ``None``. It uses a different, complete ABI
        recorded in ``eth_defi/abi/yearn/README.md``.

        Seven old vaults are direct deployments on `Ethereum (3.0.0) <https://etherscan.io/address/0xe206656cd31d971b0ec6d2bf5d17d59e784cc310#code>`__,
        `3.0.1 Polygon <https://polygonscan.com/address/0x90b2f54c6addad41b8f6c4fccd555197bc0f773b#code>`__,
        `Polygon <https://polygonscan.com/address/0xa013fbd4b711f9ded6fb09c1c0d358e2fbc2eaa0#code>`__,
        `Polygon <https://polygonscan.com/address/0xbb287e6017d3deb0e2e65061e8684eab21060123#code>`__,
        `Polygon <https://polygonscan.com/address/0xf54a15f6da443041bb075959ea66ee47655ddfca#code>`__,
        `Arbitrum <https://arbiscan.io/address/0x6faf8b7ffee3306efcfc2ba9fec912b4d49834c1#code>`__
        and `Arbitrum <https://arbiscan.io/address/0xc0ba9bfed28ab46da48d2b69316a3838698ef3f5#code>`__.
        Their exact chain/address pairs are allow-listed below and code presence
        is checked at the requested block. The ``YearnV3Vault`` ABI is used for
        ``previewMint``; complete verified 3.0.3/3.0.4 ABIs provide the
        additional allocation-state read.

        :param block_identifier:
            Common block for implementation, allocation, code and preview reads.
        :return:
            Decimal denomination-token amount, or ``None`` for an unreviewed
            implementation, active delegated route, or unprovable hook.
        """
        if self.spec == BIRCH_HILL_RWA_USDC:
            # Its post_deposit hook receives sender and amount, so the shared
            # account-free scalar accessor cannot model the accepted route.
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        implementation = fetch_erc1167_implementation(self.web3, self.address, block)
        if implementation is not None:
            implementation = implementation.lower()
            deployment = (self.chain_id, implementation)
            if deployment not in YEARN_V3_MINIMUM_DEPOSIT_CLONE_IMPLEMENTATIONS:
                return None
            abi_fname = YEARN_V3_MINIMUM_DEPOSIT_ROUTE_ABIS.get(implementation)
            if abi_fname is not None:
                preview_contract = get_deployed_contract(self.web3, abi_fname, self.address)
                if implementation == "0xdd3fa86409658d207a9be0141ee560c8db557824":
                    deposit_hook = preview_contract.functions.deposit_hook().call(block_identifier=block)
                    if deposit_hook.lower() != ZERO_ADDRESS_STR.lower():
                        return None
                if preview_contract.functions.auto_allocate().call(block_identifier=block):
                    return None
            else:
                preview_contract = self.vault_contract
        else:
            deployment = (self.chain_id, self.address.lower())
            if deployment not in YEARN_V3_MINIMUM_DEPOSIT_DIRECT_DEPLOYMENTS:
                return None
            if not self.web3.eth.get_code(self.address, block_identifier=block):
                return None
            preview_contract = self.vault_contract

        raw_minimum = preview_contract.functions.previewMint(1).call(block_identifier=block)
        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_minimum) if denomination and raw_minimum > 0 else None

    def can_check_deposit(self) -> bool:  # noqa: PLR6301
        """Disable generic zero-address closure detection for Yearn V3.

        :return:
            ``False`` because Yearn returns zero for ``maxDeposit(address(0))``
            even while deposits are open.
        """
        return False

    def is_whitelisted_deposit(self) -> bool:
        """Classify the configured Yearn V3 deposit-limit mechanism.

        A canonical Yearn V3 vault with no deposit-limit module uses only its
        vault-wide limit and shutdown state, so deposits are permissionless.
        Older Yearn deployments that predate the module getter use the
        adapter's permissionless compatibility default because no module can
        be inspected through this interface.
        A custom module can inspect the receiver and its semantics cannot be
        inferred from the Yearn vault itself; keep that case explicitly
        unknown instead of assuming either public or allow-listed access.

        Birch Hill's source-verified variant exposes ``deposit_hook()`` instead
        of ``deposit_limit_module()``. Its reviewed immutable hook enforces a
        receiver whitelist and a sender gate. Read the configured hook at the
        requested block; an unrecognised replacement remains unknown.
        See the verified ABI provenance in ``eth_defi/abi/yearn/README.md``.

        :return:
            ``True`` for Birch Hill's reviewed whitelist hook, or ``False``
            when no account-specific deposit control is configured.
        :raise NotImplementedError:
            If an unreviewed module or hook controls account admission.
        """
        if self.spec == BIRCH_HILL_RWA_USDC:
            hook = self.vault_contract.functions.deposit_hook().call(block_identifier=self._get_block_identifier()).lower()
            if hook == ZERO_ADDRESS_STR:
                return False
            if hook == BIRCH_HILL_DEPOSIT_HOOK:
                return True
            raise NotImplementedError(f"Birch Hill deposit hook {hook} requires implementation-specific permission inspection")

        try:
            deposit_limit_module = self.vault_contract.functions.deposit_limit_module().call(
                block_identifier=self._get_block_identifier(),
            )
        except (ABIFunctionNotFound, BadFunctionCallOutput, ContractLogicError):
            return False
        except ValueError as error:
            # Some providers return an old deployment's unknown-selector
            # revert as ValueError instead of ContractLogicError. Do not turn
            # unrelated RPC and transport failures into permissionless status.
            if "revert" not in str(error).lower():
                raise
            return False
        if deposit_limit_module.lower() == ZERO_ADDRESS_STR.lower():
            return False
        raise NotImplementedError(f"Yearn V3 deposit-limit module {deposit_limit_module} requires module-specific permission inspection")

    def get_whitelist_notes(self) -> str | None:
        """Omit the legacy compatibility caveat for the source-verified hook variant.

        Birch Hill policy is read directly, rather than inferred from the
        absence of the canonical Yearn module selector.

        :return: Legacy caveat for other deployments, otherwise ``None``.
        """
        if self.spec == BIRCH_HILL_RWA_USDC:
            return None
        return super().get_whitelist_notes()

    def fetch_strategies(self) -> list[Contract]:
        return self.vault_contract.functions.getStrategies().call()

    def has_custom_fees(self) -> bool:  # noqa: PLR6301
        """Deposit/withdrawal fees."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:  # noqa: PLR6301
        """Return the absent Yearn V3 management fee.

        :param block_identifier:
            Block number or ``"latest"``. Ignored because the fee is absent.
        :return:
            Always ``0.0``.
        """

        del block_identifier
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:  # noqa: PLR6301
        """Return the absent Yearn V3 performance fee.

        :param block_identifier:
            Block number or ``"latest"``. Ignored because fees are internalised.
        :return:
            Always ``0.0``.
        """

        del block_identifier
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta:  # noqa: PLR6301
        return datetime.timedelta(0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:  # noqa: PLR6301
        return INSTANT_WITHDRAWAL_PERIOD

    def get_flags(self) -> set[VaultFlag]:
        """Add an exclusion flag to unendorsed Yearn V3-compatible contracts.

        CAP reuses this adapter's V3 implementation but is not a Yearn product,
        so protocol classification remains the guard before consulting Yearn's
        endorsement catalogue.

        :return:
            Existing flags plus :attr:`VaultFlag.unofficial` only
            when Yearn explicitly does not endorse the vault.
        """

        flags = super().get_flags()
        if self._is_dynamically_unofficial():
            flags = set(flags)
            flags.add(VaultFlag.unofficial)
        return flags

    def _is_dynamically_unofficial(self) -> bool:
        """Check whether both Yearn sources support an unofficial decision.

        The public catalogue is a positive override for a lagging static
        record. A catalogue outage remains unknown rather than allowing the
        static miss to flag a recently launched public vault.

        :return:
            ``True`` only for a direct Yearn V3 vault with a complete public
            catalogue, no public-page entry, and static non-endorsement.
        """

        if not self.supports_yearn_unofficial_classification() or self.get_protocol_name() != "Yearn":
            return False
        detected_vaults = self.yearn_detected_vaults
        if detected_vaults is None or self.yearn_detected_metadata is not None:
            return False
        return (
            resolve_yearn_vault_endorsement(
                self.chain_id,
                self.vault_address,
                static_endorsement=fetch_yearn_vault_endorsement(self.chain_id, self.vault_address),
                detected_vaults=detected_vaults,
            )
            is False
        )

    def supports_yearn_unofficial_classification(self) -> bool:  # noqa: PLR6301
        """State whether the static V3 registry can safely classify this adapter.

        :return:
            ``True`` for direct Yearn V3 vaults; strategy-derived adapters
            override this to retain an unknown result for a registry miss.
        """

        return True

    def get_notes(self) -> str | None:
        """Return Yearn-specific notes for manually maintained vaults.

        Shared manual notes retain precedence over Yearn-specific notes. This
        allows an address to carry an operational warning without losing the
        standard shared-vault override behaviour.

        :return:
            Markdown note for vault exports, when configured.
        """

        manual_notes = super().get_notes()
        if manual_notes:
            return manual_notes

        yearn_note = YEARN_VAULT_NOTES.get(self.address.lower())
        if yearn_note:
            return yearn_note

        if self._is_dynamically_unofficial():
            return NOT_IN_YEARN_FRONTEND
        return None
