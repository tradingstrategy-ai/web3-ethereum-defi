"""Read-only adapter for Shift DeFi's Ethereum Liquid USDC vault."""

# The public vault interface requires these method signatures.
# ruff: noqa: ARG002, FBT001, PLR6301

import logging
from decimal import Decimal
from functools import cached_property
from pathlib import Path

from eth_typing import BlockIdentifier, HexAddress
from requests import RequestException
from web3 import Web3
from web3.contract import Contract
from web3.exceptions import Web3Exception

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.compat import native_datetime_utc_fromtimestamp
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.shift_defi.constants import SHIFT_DEFI_APP_URL, SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_DEPLOYMENT_BLOCK, SHIFT_DEFI_IMPLEMENTATION, SHIFT_DEFI_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.shift_defi.historical import ShiftDeFiHistoricalReader, ShiftDeFiSettlement, fetch_shift_defi_settlements
from eth_defi.erc_4626.vault_protocol.shift_defi.offchain_metadata import LIQUID_USDC_METADATA
from eth_defi.erc_4626.vault_protocol.shift_defi.tags import SHIFT_DEFI_STRATEGY_TAGS
from eth_defi.event_reader.timestamp_cache import DEFAULT_TIMESTAMP_CACHE_FOLDER
from eth_defi.hypersync.session import ThrottledHypersyncClient
from eth_defi.hypersync.utils import configure_hypersync_from_env
from eth_defi.provider.env import read_json_rpc_url
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.token import TokenDetails, fetch_erc20_details
from eth_defi.types import Percent
from eth_defi.vault.base import TradingUniverse, VaultBase, VaultFlowManager, VaultHistoricalReader, VaultInfo, VaultPortfolio, VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositManager, VaultDepositManagerCapability, VaultFlowUnavailable
from eth_defi.vault.price_source import PriceSource
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

logger = logging.getLogger(__name__)

# Reviewed Liquid USDC topology from the published Vault V1 deployments.
_LOCAL_CONTAINER = "0xaba01d24e219f1b15c2207bd316bd3850eaf9850"
_PRINCIPAL_CONTAINER = "0x291eb8ed7d75c43d584d4fefb5f61ef06c32276c"
_BASE_AGENT = "0x0f3da7758e87d22533ad369d3ab86fbe2ac5954f"
_BASE_CHAIN_ID = 8453
_FEE_SCALE = 10**18


class ShiftDeFiVault(VaultBase):  # noqa: PLR0904 - VaultBase interface.
    """Read the Vault V1 share token, batch configuration and onchain settlements.

    The reviewed deployment has a custom request, operator settlement and
    claim lifecycle. Its ABI and catalogue identity are distinct from Shift
    Protocol's oracle-settled share vaults.

    See the `Vault V1 contract reference <https://docs.shiftdefi.com/dev-docs/shift-vault-v1/contract-references/vault/vault>`__.
    """

    preserve_unavailable_price_history = True
    historical_timestamp_cache: Path = DEFAULT_TIMESTAMP_CACHE_FOLDER
    historical_hypersync_client: ThrottledHypersyncClient | None = None
    historical_settlements: tuple[ShiftDeFiSettlement, ...] | None = None

    def __init__(
        self,
        web3: Web3,
        spec: VaultSpec,
        *,
        token_cache: dict | None = None,
        features: set[ERC4626Feature] | None = None,
        default_block_identifier: BlockIdentifier | None = None,
        require_denomination_token: bool = False,
    ) -> None:
        """Bind the reviewed Liquid USDC deployment.

        :param web3: Ethereum connection for contract metadata.
        :param spec: Reviewed chain and share-token address.
        :param token_cache: Optional shared ERC-20 metadata cache.
        :param features: Classification flags supplied by the scanner.
        :param default_block_identifier: Block for onchain metadata reads.
        :param require_denomination_token: Require readable denomination metadata.
        :raises ValueError: If the chain and address do not match Liquid USDC.
        """
        super().__init__(token_cache=token_cache, require_denomination_token=require_denomination_token)
        if (spec.chain_id, spec.vault_address) != (SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_VAULT_ADDRESS):
            raise ValueError(f"Unreviewed Shift DeFi deployment: {spec}")
        self.web3 = web3
        self.spec = spec
        self.features = features or {ERC4626Feature.shift_defi_like}
        self.default_block_identifier = default_block_identifier if default_block_identifier is not None else "latest"

    @property
    def chain_id(self) -> int:
        return self.spec.chain_id

    @cached_property
    def address(self) -> HexAddress:
        return Web3.to_checksum_address(self.spec.vault_address)

    @property
    def vault_address(self) -> HexAddress:
        """Return the Vault V1 proxy address used by the price scanner."""
        return self.address

    @property
    def name(self) -> str:
        return LIQUID_USDC_METADATA.name

    @property
    def symbol(self) -> str:
        return self.share_token.symbol

    @property
    def manager_name(self) -> str:
        return "Shift DeFi"

    @property
    def description(self) -> str:
        return LIQUID_USDC_METADATA.description

    @property
    def short_description(self) -> str:
        return LIQUID_USDC_METADATA.short_description

    @cached_property
    def vault_contract(self) -> Contract:
        """Bind the verified Vault implementation ABI to the Liquid USDC proxy."""
        return get_deployed_contract(self.web3, "shift_defi/Vault.json", self.address)

    @cached_property
    def implementation(self) -> HexAddress:
        """Read the proxy implementation at the metadata block.

        Account admission was reviewed for a specific implementation. Read the
        EIP-1967 slot because the proxy does not expose a public getter for it.

        :return: Lowercase address stored in the implementation slot.
        """
        return self._fetch_implementation(self.default_block_identifier)

    def _fetch_implementation(self, block_identifier: BlockIdentifier) -> HexAddress:
        """Read the EIP-1967 implementation at the caller's state block.

        :param block_identifier: Source block number or RPC block tag.
        :return: Lowercase implementation address from the proxy slot.
        """
        return fetch_eip1967_implementation(self.web3, self.address, block_identifier)

    @cached_property
    def _valuation_cache(self) -> dict[int, ShiftDeFiSettlement | None]:
        """Memoise settled blocks during one catalogue pass."""
        return {}

    def fetch_valuation(self, block_identifier: BlockIdentifier = "latest") -> ShiftDeFiSettlement | None:
        """Locate the last resolved deposit batch at the requested chain state.

        :param block_identifier: Ethereum block number or RPC block tag.
        :return: Onchain batch observation, if a priced batch was indexed.
        """
        if isinstance(block_identifier, int) and block_identifier < SHIFT_DEFI_DEPLOYMENT_BLOCK:
            return None
        functions = self.vault_contract.functions
        # resolveDepositBatch records block.number and emits the event in the
        # same transaction. A completed block can still have no funded batch.
        # https://github.com/ShiftDeFi/shift-defi-platform/blob/30f27218e890a5c69b53b93d64c5fce52fbe8294/contracts/Vault.sol#L645-L683
        settlement_block = functions.lastResolvedDepositBatchBlock().call(block_identifier=block_identifier)
        while settlement_block >= SHIFT_DEFI_DEPLOYMENT_BLOCK:
            if settlement_block not in self._valuation_cache:
                try:
                    client = self.historical_hypersync_client or configure_hypersync_from_env(self.chain_id).hypersync_client
                    if client is None:
                        return None
                    settlements = fetch_shift_defi_settlements(client, settlement_block, settlement_block + 1)
                except (AssertionError, OSError, RuntimeError, TimeoutError, ValueError):
                    logger.exception("Could not read Shift DeFi settlement at block %s", settlement_block)
                    return None
                self._valuation_cache[settlement_block] = settlements[-1] if settlements else None

            if valuation := self._valuation_cache[settlement_block]:
                return valuation
            # Find the prior settlement without scanning a large interval.
            prior_block = functions.lastResolvedDepositBatchBlock().call(block_identifier=settlement_block - 1)
            if prior_block >= settlement_block:
                raise ValueError(f"Shift DeFi settlement block did not move backwards from {settlement_block}")
            settlement_block = prior_block
        return None

    def fetch_share_token_address(self, block_identifier: BlockIdentifier = "latest") -> HexAddress:
        """Return the immutable share-token address for token cache warmup."""
        return self.address

    def fetch_share_token(self) -> TokenDetails:
        return fetch_erc20_details(self.web3, self.address, chain_id=self.chain_id, cache=self.token_cache)

    def fetch_denomination_token_address(self) -> HexAddress:
        return Web3.to_checksum_address(self.vault_contract.functions.notion().call(block_identifier=self.default_block_identifier))

    def fetch_denomination_token(self) -> TokenDetails:
        return fetch_erc20_details(self.web3, self.fetch_denomination_token_address(), chain_id=self.chain_id, cache=self.token_cache)

    def fetch_nav(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the latest deposit batch's reported strategy NAV in USDC."""
        valuation = self.fetch_valuation(block_identifier)
        return valuation.total_assets if valuation else None

    def fetch_share_price(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the latest deposit batch's onchain USDC issuance price."""
        valuation = self.fetch_valuation(block_identifier)
        return valuation.share_price(self.share_token.decimals) if valuation else None

    def fetch_total_supply(self, block_identifier: BlockIdentifier = "latest") -> Decimal:
        """Return issued ERC-20 shares, including shares pending burn."""
        raw = self.vault_contract.functions.totalSupply().call(block_identifier=block_identifier)
        return self.share_token.convert_to_decimals(raw)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Return the reviewed vault's zero recurring management fee."""
        return 0.0

    @cached_property
    def base_web3(self) -> Web3:
        """Connect to the configured Base RPC for the remote harvest fee."""
        return create_multi_provider_web3(read_json_rpc_url(_BASE_CHAIN_ID))

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> Percent | None:
        """Read a uniform fee fraction from the active strategy containers.

        Each container charges its configured fraction on harvested rewards.
        A single vault-level fraction is meaningful only if both reviewed
        containers report the same rate. An Ethereum block number cannot
        identify the corresponding historical Base state.

        :param block_identifier: Use latest for the live cross-chain rate.
        :return: Shared fee fraction, or None for unknown or mixed rates.
        """
        if block_identifier != "latest":
            return None

        try:
            block = self.web3.eth.block_number
            containers, weights = self.vault_contract.functions.getContainers().call(block_identifier=block)
            active = {address.lower() for address, weight in zip(containers, weights, strict=True) if weight}
            if active != {_LOCAL_CONTAINER, _PRINCIPAL_CONTAINER}:
                return None

            principal = get_deployed_contract(self.web3, "shift_defi/ContainerPrincipal.json", _PRINCIPAL_CONTAINER).functions
            if (principal.remoteChainId().call(block_identifier=block), principal.peerContainer().call(block_identifier=block).lower()) != (_BASE_CHAIN_ID, _BASE_AGENT):
                return None

            local = get_deployed_contract(self.web3, "shift_defi/ContainerLocal.json", _LOCAL_CONTAINER)
            agent = get_deployed_contract(self.base_web3, "shift_defi/ContainerAgent.json", _BASE_AGENT)
            local_fee = local.functions.feePct().call(block_identifier=block)
            base_fee = agent.functions.feePct().call()
        except (OSError, RequestException, ValueError, Web3Exception):
            logger.warning("Could not verify the Shift DeFi harvest fee for %s", self.address, exc_info=True)
            return None
        return local_fee / _FEE_SCALE if local_fee == base_fee and 0 <= local_fee <= _FEE_SCALE else None

    def fetch_scan_record_extra_data(self) -> dict[str, object]:
        valuation = self.fetch_valuation(self.default_block_identifier)
        risk = self.get_risk()
        if valuation is None:
            return {"_risk": risk}
        timestamp = native_datetime_utc_fromtimestamp(self.web3.eth.get_block(valuation.block_number)["timestamp"])
        return {"_risk": risk, "_nav_timestamp": timestamp, "_nav_source": PriceSource.smart_contract_event.value, "_nav_estimated": False}

    def is_whitelisted_deposit(self) -> bool:
        """Classify admission from the verified implementation's deposit path.

        The reviewed deposit function checks pause, amount and batch capacity
        without applying a sender or receiver allow-list.

        :return: False for the reviewed public deposit path.
        :raises NotImplementedError: If the proxy implementation is unreviewed.
        """
        if self.implementation != SHIFT_DEFI_IMPLEMENTATION:
            raise NotImplementedError(f"Unreviewed Shift DeFi deposit policy at {self.implementation}")
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the reviewed implementation's configurable per-transaction deposit floor.

        In the deployed Vault V1 source, both ``deposit`` and
        ``depositWithPermit`` call ``_deposit``, which enforces
        ``amount >= minDepositAmount`` before separately checking the open
        batch cap. ``setMinDepositAmount`` lets the configurator update this
        vault-wide floor; ``minDepositBatchSize`` is a separate batch-start
        threshold. The deployment registry ties the Ethereum Liquid USDC proxy
        to the reviewed implementation and source commit.

        See `the deployed Vault's deposit entry points and _deposit <https://github.com/ShiftDeFi/shift-defi-platform/blob/30f27218e890a5c69b53b93d64c5fce52fbe8294/contracts/Vault.sol#L416-L449>`__,
        `the configurator setter <https://github.com/ShiftDeFi/shift-defi-platform/blob/30f27218e890a5c69b53b93d64c5fce52fbe8294/contracts/Vault.sol#L212-L214>`__,
        `its minimum validation and state update <https://github.com/ShiftDeFi/shift-defi-platform/blob/30f27218e890a5c69b53b93d64c5fce52fbe8294/contracts/Vault.sol#L255-L258>`__,
        the paired `SwapRouter's swap entry point <https://github.com/ShiftDeFi/shift-defi-platform/blob/30f27218e890a5c69b53b93d64c5fce52fbe8294/contracts/SwapRouter.sol#L125-L151>`__,
        and `the Shift deployment registry <https://docs.shiftdefi.com/security/deployments>`__.

        :param block_identifier: Block at which both implementation and floor are read.
        :return: Denomination-token floor, or None if the proxy uses an unreviewed implementation.
        """
        # Pin "latest" once so an upgrade cannot occur between the implementation
        # check and the ABI-backed read of the getter.
        read_block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if self._fetch_implementation(read_block) != SHIFT_DEFI_IMPLEMENTATION:
            return None

        raw = self.vault_contract.functions.minDepositAmount().call(block_identifier=read_block)
        return self.denomination_token.convert_to_decimals(raw)

    def fetch_deposit_open(self) -> bool:
        return self.fetch_deposit_closed_reason() is None

    def fetch_deposit_closed_reason(self) -> str | None:
        functions = self.vault_contract.functions
        block = self.default_block_identifier
        if functions.paused().call(block_identifier=block):
            return "Shift DeFi deposits are paused"
        remaining = functions.maxDepositBatchSize().call(block_identifier=block) - functions.bufferedDeposits().call(block_identifier=block)
        if remaining < functions.minDepositAmount().call(block_identifier=block):
            return "Shift DeFi deposit batch is full"
        return None

    def fetch_redemption_closed_reason(self) -> str | None:
        functions = self.vault_contract.functions
        block = self.default_block_identifier
        if functions.paused().call(block_identifier=block):
            return "Shift DeFi withdrawals are paused"
        if functions.isReshuffling().call(block_identifier=block):
            return "Shift DeFi withdrawals are suspended during portfolio rebalancing"
        return None

    def get_link(self, referral: str | None = None) -> str:
        return SHIFT_DEFI_APP_URL

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        return lookup_strategy_tags(SHIFT_DEFI_STRATEGY_TAGS, self.address)

    def get_share_price_source(self) -> PriceSource:
        return PriceSource.smart_contract_event

    def get_historical_reader(self, stateful: bool) -> VaultHistoricalReader:
        return ShiftDeFiHistoricalReader(self, client=self.historical_hypersync_client, cache_path=self.historical_timestamp_cache, settlements=self.historical_settlements)

    def fetch_info(self) -> VaultInfo:
        return {"denomination_token": self.fetch_denomination_token_address()}

    def fetch_portfolio(self, universe: TradingUniverse, block_identifier: BlockIdentifier = "latest") -> VaultPortfolio:
        message = "Shift DeFi portfolio balances span multiple strategy contracts and chains"
        raise NotImplementedError(message)

    def get_flow_manager(self) -> VaultFlowManager:
        message = "Shift DeFi batch event accounting is unavailable"
        raise NotImplementedError(message)

    def get_deposit_manager_capability(self) -> VaultDepositManagerCapability:
        return VaultDepositManagerCapability(can_deposit=False, can_redeem=False)

    def get_deposit_manager(self) -> VaultDepositManager:
        message = "Shift DeFi batch settlement automation is unavailable"
        # Known limitation: stated without a DepositAcceptance, so a deposit check
        # reads it as unavailable rather than unsupported. To be tackled in the future if necessary.
        raise VaultFlowUnavailable(
            message,
            protocol="Shift DeFi",
            vault_address=self.address,
        )

    def has_block_range_event_support(self) -> bool:
        return False

    def has_deposit_distribution_to_all_positions(self) -> bool:
        return False
