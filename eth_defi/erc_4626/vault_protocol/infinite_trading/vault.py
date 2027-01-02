"""Read Infinite Trading's Chamber pool NAV, fees and deposit admission.

See the Chamber accounting docs at https://docs.chamberfi.com/concepts/nav-accounting
and the verified contract inventory in eth_defi/abi/dhedge/README.md.
"""

import datetime
import logging
from collections.abc import Callable, Iterable
from decimal import Decimal
from functools import cached_property, lru_cache

import eth_abi
from eth_abi.exceptions import DecodingError
from eth_typing import HexAddress
from eth_utils.abi import get_abi_output_types
from web3.contract.contract import Contract, ContractFunction
from web3.exceptions import BadFunctionCallOutput, ContractLogicError
from web3.types import BlockIdentifier

from eth_defi.abi import get_abi_by_filename, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626HistoricalReader, ERC4626Vault
from eth_defi.erc_4626.vault_protocol.infinite_trading.constants import ACCOUNTING_SCALE, FACTORIES, FACTORY_ABI, MANAGER_ABI, MANAGERS, POOL_ABI
from eth_defi.erc_4626.vault_protocol.infinite_trading.offchain_metadata import InfiniteTradingMetadata, fetch_infinite_trading_metadata
from eth_defi.erc_4626.vault_protocol.infinite_trading.tags import STRATEGY_TAGS
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.types import Percent
from eth_defi.vault.base import VaultHistoricalRead
from eth_defi.vault.fee import FeeData, HighWaterMark, VaultFeeMode
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

logger = logging.getLogger(__name__)

SUMMARY_ABIS = (POOL_ABI, "dhedge/PoolLogic.json")
ABI_WORD_BYTES = 32


@lru_cache(maxsize=len(SUMMARY_ABIS))
def _get_summary_output_types(abi_path: str) -> list[str]:
    """Get the deployed PoolLogic generation's complete ABI return types."""
    abi = get_abi_by_filename(abi_path)
    return get_abi_output_types(next(item for item in abi if item.get("name") == "getFundSummary"))


def decode_fund_totals(data: bytes) -> tuple[int, int]:
    """Decode raw share supply and USD NAV across Chamber upgrades.

    Chamber appended an entry fee to the FundSummary tuple after the
    earliest Infinite Trading pools were deployed. Use the complete
    stored signatures and require an exact encoding match.

    :param data: Raw getFundSummary return data at one block.
    :return: Share supply and NAV, both scaled by 10**18.
    :raises ValueError: If no supported generation decodes the response.
    """
    for abi_path in SUMMARY_ABIS:
        types = _get_summary_output_types(abi_path)
        try:
            values = eth_abi.decode(types, data)
        except DecodingError:
            continue
        if eth_abi.encode(types, values) == data:
            (summary,) = values
            return summary[1], summary[2]
    message = "Unrecognised Chamber fund summary"
    raise ValueError(message)


class InfiniteTradingHistoricalReader(ERC4626HistoricalReader):
    """Sample Chamber NAV, share price and supply through shared multicalls."""

    include_historical_end_sample = True

    def _valuation_calls(self) -> tuple[ContractFunction, ContractFunction]:
        """Get pool-local valuation calls that survive a manager replacement."""
        functions = self.vault.vault_contract.functions
        return functions.tokenPrice(), functions.getFundSummary()

    def get_warmup_calls(self) -> Iterable[tuple[str, Callable, ContractFunction]]:
        for call in self._valuation_calls():
            yield call.fn_name, call.call, call

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        for call in self._valuation_calls():
            yield EncodedCall.from_contract_call(
                call,
                extra_data={"function": call.fn_name, "vault": self.vault.address},
                first_block_number=self.first_block,
            )

    def process_result(self, block_number: int, timestamp: datetime.datetime, call_results: list[EncodedCallResult]) -> VaultHistoricalRead:
        """Decode same-block valuation and keep failed samples unavailable.

        Chamber returns the price after accruing fees and reports gross NAV
        separately. With zero shares there is no investor share price.

        :param block_number: Observation block.
        :param timestamp: Naive UTC observation time.
        :param call_results: Multicall results for the pool at this block.
        :return: USD accounting, or an error without advancing reader state.
        """
        results = self.dictify_multicall_results(block_number, call_results)
        price = results.get("tokenPrice")
        summary = results.get("getFundSummary")
        try:
            if price is None or summary is None or not price.success or not summary.success or len(price.result) != ABI_WORD_BYTES:
                message = "Incomplete Chamber valuation calls"
                raise ValueError(message)
            if price.block_identifier != block_number or summary.block_identifier != block_number:
                message = "Chamber valuation calls use different blocks"
                raise ValueError(message)
            raw_supply, raw_assets = decode_fund_totals(summary.result)
        except ValueError as error:
            return VaultHistoricalRead(
                vault=self.vault,
                block_number=block_number,
                timestamp=timestamp,
                share_price=None,
                total_assets=None,
                total_supply=None,
                performance_fee=None,
                management_fee=None,
                errors=[str(error)],
            )

        assets = Decimal(raw_assets) / ACCOUNTING_SCALE
        supply = Decimal(raw_supply) / ACCOUNTING_SCALE
        price_usd = Decimal(int.from_bytes(price.result, "big")) / ACCOUNTING_SCALE
        if self.reader_state is not None:
            self.reader_state.on_called(price, total_assets=assets, share_price=price_usd)
        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=price_usd if supply else None,
            total_assets=assets,
            total_supply=supply,
            performance_fee=None,
            management_fee=None,
            errors=None,
        )


class InfiniteTradingVault(ERC4626Vault):  # noqa: PLR0904 - Implements the shared vault interface.
    """Index a Chamber portfolio with USD accounting and multiple deposit assets.

    The pool issues ERC-20 shares and redeems in kind after an account-specific
    cooldown. The ERC-4626 base supplies common share and scanner machinery.
    """

    synthetic_usd_denomination = True
    preserve_unavailable_price_history = True
    high_water_mark = HighWaterMark.vault_shared

    @cached_property
    def vault_contract(self) -> Contract:
        return get_deployed_contract(self.web3, POOL_ABI, self.address)

    @cached_property
    def factory_contract(self) -> Contract:
        """Bind the verified Chamber factory ABI at the chain's registry."""
        return get_deployed_contract(self.web3, FACTORY_ABI, FACTORIES[self.chain_id])

    def _fetch_manager_contract(self, block_identifier: BlockIdentifier) -> Contract:
        """Resolve the current manager proxy at the requested block."""
        address = self.vault_contract.functions.poolManagerLogic().call(block_identifier=block_identifier)
        return get_deployed_contract(self.web3, MANAGER_ABI, address)

    def is_valid(self) -> bool:
        block = self._get_block_identifier()
        if not self.factory_contract.functions.isPool(self.address).call(block_identifier=block):
            return False
        return self._fetch_manager_contract(block).functions.manager().call(block_identifier=block) in MANAGERS

    def fetch_share_token_address(self, block_identifier: BlockIdentifier = "latest") -> HexAddress:
        """Chamber issues ERC-20 shares directly from the pool contract."""
        del block_identifier
        return self.address

    def fetch_denomination_token_address(self) -> None:  # noqa: PLR6301 - Vault interface override.
        """Chamber denomination is a USD accounting unit."""
        return None

    def fetch_denomination_token(self) -> None:  # noqa: PLR6301 - Vault interface override.
        return None

    def fetch_nav(self, block_identifier: BlockIdentifier | None = None) -> Decimal:
        block = self._get_block_identifier() if block_identifier is None else block_identifier
        return self.fetch_total_assets(block)

    def fetch_total_assets(self, block_identifier: BlockIdentifier) -> Decimal:
        """Read gross NAV in USD from the block's manager proxy."""
        manager = self._fetch_manager_contract(block_identifier)
        value = manager.functions.totalFundValue().call(block_identifier=block_identifier)
        return Decimal(value) / ACCOUNTING_SCALE

    def fetch_share_price(self, block_identifier: BlockIdentifier) -> Decimal:
        """Read USD per share after dilution from as-yet unminted manager fees."""
        return Decimal(self.vault_contract.functions.tokenPrice().call(block_identifier=block_identifier)) / ACCOUNTING_SCALE

    def get_historical_reader(self, stateful: bool) -> InfiniteTradingHistoricalReader:  # noqa: FBT001 - Keep the shared method signature.
        return InfiniteTradingHistoricalReader(self, stateful=stateful)

    def get_deposit_manager(self) -> None:  # noqa: PLR6301 - Vault interface override.
        """Expose valuation and metadata for this read-only integration."""
        return None

    def supports_generic_deposit_manager(self) -> bool:  # noqa: PLR6301 - Vault interface override.
        return False

    def can_check_deposit(self) -> bool:  # noqa: PLR6301 - Vault interface override.
        return False

    def can_check_redeem(self) -> bool:  # noqa: PLR6301 - Vault interface override.
        return False

    def _fetch_paused(self) -> bool | None:
        """Read Chamber's factory-wide or pool-specific share freeze."""
        block = self._get_block_identifier()
        factory = self.factory_contract.functions
        try:
            return factory.isPaused().call(block_identifier=block) or factory.pausedPools(self.address).call(block_identifier=block)
        except (BadFunctionCallOutput, ContractLogicError):
            return None

    def fetch_deposit_open(self) -> bool | None:
        """Read whether share activity is enabled and a deposit asset exists."""
        block = self._get_block_identifier()
        paused = self._fetch_paused()
        if paused is not False:
            return None if paused is None else False
        return any(is_deposit for _, is_deposit in self._fetch_manager_contract(block).functions.getSupportedAssets().call(block_identifier=block))

    def is_whitelisted_deposit(self) -> bool:
        """Read the receiver gate configured on this pool.

        Public pools skip the membership check. Private pools restrict the
        recipient to the manager, a member, or a qualifying membership NFT
        holder. An unreadable flag propagates to the scanner's unknown state.
        """
        return self.vault_contract.functions.privatePool().call(block_identifier=self._get_block_identifier())

    def get_estimated_lock_up(self) -> datetime.timedelta:
        """Return the standard deposit cooldown from the factory configuration."""
        cooldown = self.factory_contract.functions.getExitCooldown().call(block_identifier=self._get_block_identifier())
        return datetime.timedelta(seconds=cooldown)

    def get_fee_mode(self) -> VaultFeeMode:  # noqa: PLR6301 - Vault interface override.
        return VaultFeeMode.internalised_minting

    def get_fee_data(self, block_identifier: BlockIdentifier | None = None) -> FeeData:
        """Read manager fee fractions with the configured onchain denominator.

        Chamber's share price already reflects management and performance
        fees. Entry and exit rates apply separately to a user's cash flows.
        """
        block = self._get_block_identifier() if block_identifier is None else block_identifier
        manager = self._fetch_manager_contract(block)
        try:
            performance, management, entry, exit_rate, denominator = manager.functions.getFee().call(block_identifier=block)
        except (BadFunctionCallOutput, ContractLogicError) as error:
            logger.debug("Chamber fee schedule unavailable for %s at %s: %s", self.address, block, error)
            return FeeData(self.get_fee_mode(), None, None, None, None)
        if denominator <= 0 or any(rate > denominator for rate in (performance, management, entry, exit_rate)):
            message = "Invalid Chamber fee rates"
            raise ValueError(message)
        return FeeData(self.get_fee_mode(), management / denominator, performance / denominator, entry / denominator, exit_rate / denominator)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> Percent | None:
        return self.get_fee_data(block_identifier).management

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> Percent | None:
        return self.get_fee_data(block_identifier).performance

    def get_deposit_fee(self, block_identifier: BlockIdentifier) -> Percent | None:
        return self.get_fee_data(block_identifier).deposit

    def get_withdraw_fee(self, block_identifier: BlockIdentifier) -> Percent | None:
        return self.get_fee_data(block_identifier).withdraw

    @cached_property
    def offchain_metadata(self) -> InfiniteTradingMetadata:
        """Fetch optional descriptions once per catalogue read."""
        try:
            return fetch_infinite_trading_metadata(self.chain_id, self.address)
        except (OSError, ValueError, TypeError, KeyError) as error:
            logger.warning("Chamber metadata cache unavailable for %s: %s", self.address, error)
            return InfiniteTradingMetadata(None, None, available=False)

    @property
    def description(self) -> str | None:
        manual = get_handwritten_vault_metadata(self.chain_id, self.address)
        return (manual.description if manual else None) or self.offchain_metadata.description

    @property
    def short_description(self) -> str | None:
        manual = get_handwritten_vault_metadata(self.chain_id, self.address)
        return (manual.short_description if manual else None) or self.offchain_metadata.short_description

    @property
    def manager_name(self) -> str:
        return "Infinite Trading DAO"

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        return lookup_strategy_tags(STRATEGY_TAGS.get(self.chain_id, {}), self.address)

    def get_link(self, referral: str | None = None) -> str:  # noqa: PLR6301 - Vault interface override.
        del referral
        return "https://www.infinitetrading.io/app"

    def fetch_scan_record_extra_data(self) -> dict[str, object]:
        """Export USD accounting without inventing a denomination token address."""
        return {
            "Denomination": "USD",
            "_denomination_token": {
                "address": None,
                "chain": self.chain_id,
                "name": "United States Dollar",
                "symbol": "USD",
                "decimals": None,
                "total_supply": None,
                "extra_data": {"synthetic": True},
            },
            "_synthetic_usd_denomination": True,
            "_infinite_trading_metadata_available": self.offchain_metadata.available,
        }
