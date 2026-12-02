"""Read-only adapter for Rysk Premium option-writing pools.

Rysk Premium pools issue ERC-20 LP shares but are not ERC-4626 vaults or
legally structured funds. Deposits and withdrawals settle asynchronously by
epoch. Final historical prices are reconstructed from ``EpochPriceSet``,
``EpochPriceDisputed`` and ``epochExecuted`` logs::

    share_price_equivalent = final withdrawal price / 10**collateral decimals

Verified Ethereum implementation:
https://etherscan.io/address/0x6ca8d390c37acc6883e96fa5283246fc39239741#code
"""

# ruff: noqa: ARG002, FBT001, FBT002, PLR0904, PLR0917, PLR6301

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3
from web3.contract import Contract

from eth_defi.abi import fetch_eip1967_implementation, get_abi_by_filename, get_deployed_contract
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.rysk.historical import RyskPremiumHistoricalReader
from eth_defi.erc_4626.vault_protocol.rysk.historical_context import get_rysk_historical_context_path
from eth_defi.token import TokenDetails, fetch_erc20_details
from eth_defi.types import Percent
from eth_defi.vault.base import TradingUniverse, VaultBase, VaultFlowManager, VaultHistoricalReader, VaultInfo, VaultPortfolio, VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositManager
from eth_defi.vault.fee import FeeData
from eth_defi.vault.lower_case_dict import LowercaseDict
from eth_defi.vault.price_source import PriceSource

RYSK_PREMIUM_BLOCKED_FLOW_REASON = "Rysk Premium subscriptions and redemptions settle asynchronously by epoch and are not supported by the generic vault transaction adapter"

#: Complete verified interface used by the Rysk read-only adapter.
RYSK_POOL_ABI = get_abi_by_filename("rysk/LiquidityPool.json")


@dataclass(slots=True, frozen=True)
class RyskVerifiedMinimumDepositRoute:
    """Record one deployed pool's verified delegate route."""

    #: Expected LiquidityPool implementation in the pool's ERC-1967 slot.
    pool_implementation: HexAddress
    #: Protocol proxy selected by the pool implementation's ``protocol()`` getter.
    protocol: HexAddress
    #: Expected Protocol implementation in the Protocol proxy's ERC-1967 slot.
    protocol_implementation: HexAddress
    #: Accounting proxy selected by the Protocol proxy's ``accounting()`` getter.
    accounting: HexAddress
    #: Expected Accounting implementation in the Accounting proxy's ERC-1967 slot.
    accounting_implementation: HexAddress


#: Eight reviewed Rysk Premium deployments and their same-block proxy routes.
#: Route observations were resolved at Ethereum block 26,540,675 and HyperEVM
#: block 52,801,901. The two tested pool routes also match their pinned records.
#: Unknown pools and changed module routes remain unreported until verified.
RYSK_VERIFIED_MINIMUM_DEPOSIT_ROUTES: dict[tuple[int, str], RyskVerifiedMinimumDepositRoute] = {
    (1, "0x7b258f15a5b981f97eca4794bdeedd3aa24ea423"): RyskVerifiedMinimumDepositRoute(
        HexAddress("0x01b47f96296996248f3cddffdf306faa485ce941"),
        HexAddress("0x4e4129F49478Ebc07dd8565C2CEAB2555DFb278C"),
        HexAddress("0x8b24363c40661f11eb9a3c6e9962e4fef87eac43"),
        HexAddress("0x15A26909127b2708A82b91760F1d95b425111Fc2"),
        HexAddress("0x694ecaa73e9333630ad04eac03931e96ad636be6"),
    ),
    (1, "0x06e6bc81c15a5d73fc35b79ff67ff57d258d77c8"): RyskVerifiedMinimumDepositRoute(
        HexAddress("0x65f923c857822964047914886326dea2af386569"),
        HexAddress("0x467F7BaFEBF84bf4FC43A0E0191662e473499DBB"),
        HexAddress("0xe9b66fad8b75a40b8f3cb2aaabb00cec742c02fb"),
        HexAddress("0x6E1Fc76b448306039773708bc06d07eF7b051017"),
        HexAddress("0x5b9989cb0e9e5ca79398b135c8b544add9192bd0"),
    ),
    (1, "0x1195826418541cb3e80a22ef5736a6794393c91a"): RyskVerifiedMinimumDepositRoute(
        HexAddress("0x6ca8d390c37acc6883e96fa5283246fc39239741"),
        HexAddress("0x26d7f190f43983c7387acdA9c01842DC654d2D02"),
        HexAddress("0x953fed60ecb9af43163f53877ab653253ee7c57d"),
        HexAddress("0x1b400F5a4771e046a1310e5C521D2c3C60d3579b"),
        HexAddress("0x81c54447018b12993460bc603d19087f49d5e27c"),
    ),
    (1, "0xce930ac025cc5675ec49cba71cc5ed0c7518c19a"): RyskVerifiedMinimumDepositRoute(
        HexAddress("0x874252df84a31f76d5840fda772b0c1ba56a1e3d"),
        HexAddress("0x7f8D5B9fb6671D07Bea5B76e3CC5Be16bDD37925"),
        HexAddress("0xd1ee594e67ef8e09903961d735ab7ad3009522f9"),
        HexAddress("0x44C67882553532B20DF9A6A77507586dc073dA39"),
        HexAddress("0x284ed022dfdf0eea23be02de9b163e8ba5ecf4d1"),
    ),
    (999, "0x0fe45639d2d4f8c3c999946a44c287fcff5fa541"): RyskVerifiedMinimumDepositRoute(
        HexAddress("0xe5c6fbfe8c97c115e1863ce11ebede827cdb9955"),
        HexAddress("0x529b3611f113b3F36907E007fb4b4a07d1ad5abf"),
        HexAddress("0x2702a4b84e7c52301e4690c50f0113a989e90cd8"),
        HexAddress("0x480a40995D17e89f5a49d81bE7c833B7F8714548"),
        HexAddress("0x2743b5935fe26b7709e75789ab5000cc9842e5ca"),
    ),
    (999, "0xd1ee594e67ef8e09903961d735ab7ad3009522f9"): RyskVerifiedMinimumDepositRoute(
        HexAddress("0xd94cac1d3320cfdc0e63987aa87678444200ac08"),
        HexAddress("0x25bb8a5a39Be139ECb7e05F4116F36b89Dd2BC80"),
        HexAddress("0xcdcccbc02fbfa2fa2062881136e3aa4e625d9d8c"),
        HexAddress("0x874252DF84a31F76D5840fda772b0C1ba56a1E3d"),
        HexAddress("0x7f8d5b9fb6671d07bea5b76e3cc5be16bdd37925"),
    ),
    (999, "0xa26801f689fbdf0ff96eff52077b958d1062ba85"): RyskVerifiedMinimumDepositRoute(
        HexAddress("0x7de4a33fc267bac823ac1b47b39d37f423d7850e"),
        HexAddress("0x70BDd67b038024cC76c3849120cB641880A7ee8f"),
        HexAddress("0x38afa293acd99b502bdcaed76c4f22656d8f22ae"),
        HexAddress("0xFFd187aC0A5B8DDe67Ac19D0cA976C9F41277672"),
        HexAddress("0xf968e2dd9b830afdda981762a4a2ac37ae94988e"),
    ),
    (999, "0xca5b1d5d204c6a69f91d643332f4d3a0cfb2bc50"): RyskVerifiedMinimumDepositRoute(
        HexAddress("0x3326805ac261c693ab541aa022d7592d52b3caf4"),
        HexAddress("0x3F241131445c829e5eF0527AD30a6480581e5617"),
        HexAddress("0xf953ea2ab010cd27aee0dc2a4c24d3c759195f45"),
        HexAddress("0xaFd4e57A8A0Cc1f9BFE1b1EE3D23A58fB563429C"),
        HexAddress("0x271e8ba67fc4b4b1ab75e0054ea707da0f5b8034"),
    ),
}


class RyskVault(VaultBase):
    """Expose onchain identity and final epoch history for a Rysk pool.

    Generic transaction and investor-flow adapters remain disabled until the
    complete queued lifecycle has guarded transaction coverage.
    """

    def __init__(self, web3: Web3, spec: VaultSpec, token_cache: dict | None = None, features: set[ERC4626Feature] | None = None, default_block_identifier: BlockIdentifier | None = None, require_denomination_token: bool = False) -> None:
        """Create an adapter for an event-discovered Rysk pool.

        The adapter has no mutable application-catalogue dependency. Contract
        identity comes from ``spec`` and collateral metadata comes from the
        verified LiquidityPool interface.

        :param web3:
            Pool-chain Web3 connection.
        :param spec:
            Chain and pool share-token address.
        :param token_cache:
            Optional shared token metadata cache.
        :param features:
            Persisted scanner features.
        :param default_block_identifier:
            Default block for metadata reads.
        :param require_denomination_token:
            Whether collateral-token read failure is fatal.
        :return:
            None.
        """

        super().__init__(token_cache=token_cache, require_denomination_token=require_denomination_token)
        self.web3 = web3
        self.spec = spec
        self.features = set(features or {ERC4626Feature.rysk_premium_like}) | {ERC4626Feature.share_price_equivalence}
        self.default_block_identifier = default_block_identifier or "latest"
        self.pool_contract: Contract = web3.eth.contract(address=Web3.to_checksum_address(spec.vault_address), abi=RYSK_POOL_ABI)
        self.historical_context_path: Path = get_rysk_historical_context_path()

    @property
    def chain_id(self) -> int:
        """Return the pool deployment chain.

        :return:
            EVM chain identifier from the scanner specification.
        """

        return self.spec.chain_id

    @property
    def address(self) -> HexAddress:
        """Return the pool and LP share-token address.

        :return:
            Checksum EVM address.
        """

        return HexAddress(Web3.to_checksum_address(self.spec.vault_address))

    @property
    def vault_address(self) -> HexAddress:
        """Return the scanner-compatible pool identity.

        :return:
            Pool and LP share-token address.
        """

        return self.address

    @property
    def name(self) -> str:
        """Return the onchain ERC-20 share-token name.

        :return:
            Pool name stored by the deployed contract.
        """

        return self.share_token.name

    @property
    def symbol(self) -> str:
        """Return the onchain ERC-20 share-token symbol.

        :return:
            LP token symbol.
        """

        return self.share_token.symbol

    @property
    def short_description(self) -> str:
        """Return a conservative product description.

        :return:
            Description that does not infer a strategy from token naming.
        """

        return "Rysk Premium epoch-settled option-writing pool"

    def fetch_share_token(self) -> TokenDetails:
        """Fetch ERC-20 metadata for the pool's LP shares.

        :return:
            Share-token details from the pool contract.
        """

        return fetch_erc20_details(self.web3, self.address, chain_id=self.chain_id, cache=self.token_cache, raise_on_error=False, cause_diagnostics_message=f"Rysk Premium share token for pool {self.address}")

    def fetch_share_token_address(self, block_identifier: BlockIdentifier = "latest") -> HexAddress:
        """Return the pool itself as its share-token address.

        :param block_identifier:
            Ignored because the identity is immutable for the adapter.
        :return:
            Pool address.
        """

        return self.address

    def fetch_denomination_token_address(self) -> HexAddress:
        """Read the pool collateral token from ``collateralAsset()``.

        :return:
            Checksum collateral-token address.
        """

        address = self.pool_contract.functions.collateralAsset().call(block_identifier=self.default_block_identifier)
        return HexAddress(Web3.to_checksum_address(address))

    def fetch_denomination_token(self) -> TokenDetails | None:
        """Fetch collateral-token metadata used to scale epoch prices.

        :return:
            Collateral ERC-20 details, or ``None`` after a recoverable metadata
            failure.
        """

        return fetch_erc20_details(self.web3, self.fetch_denomination_token_address(), chain_id=self.chain_id, cache=self.token_cache, raise_on_error=False, cause_diagnostics_message=f"Rysk Premium collateral for pool {self.address}")

    def fetch_total_supply(self, block_identifier: BlockIdentifier = "latest") -> Decimal:
        """Fetch the human-readable ERC-20 LP share supply.

        :param block_identifier:
            Requested EVM state block.
        :return:
            Outstanding LP shares.
        """

        raw_supply = self.share_token.contract.functions.totalSupply().call(block_identifier=block_identifier)
        return self.share_token.convert_to_decimals(raw_supply)

    def fetch_reported_tvl(self, block_identifier: BlockIdentifier = "latest") -> Decimal:
        """Fetch Rysk's collateral-only ``getTVL()`` value.

        This value is useful for pool-size reporting but is not marked option-
        book NAV and must not be used as ``total_assets`` or a share price.

        :param block_identifier:
            Requested EVM state block.
        :return:
            Free plus allocated collateral in denomination-token units.
        """

        raw_tvl = self.pool_contract.functions.getTVL().call(block_identifier=block_identifier)
        denomination = self.denomination_token
        if denomination is None:
            raise RuntimeError(f"Cannot scale Rysk Premium TVL without collateral metadata: {self.address}")
        return denomination.convert_to_decimals(raw_tvl)

    def fetch_share_price(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Reject a point-in-time price read before epoch finalisation.

        :param block_identifier:
            Requested EVM state block.
        :return:
            Never returns.
        :raise NotImplementedError:
            Always; use the contextual historical reader.
        """

        message = "Rysk Premium share price is final only after epochExecuted"
        raise NotImplementedError(message)

    def fetch_total_assets(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Reject collateral-only TVL as full marked option-book NAV.

        :param block_identifier:
            Requested EVM state block.
        :return:
            Never returns.
        :raise NotImplementedError:
            Always; the contract's ``getTVL()`` omits option liabilities.
        """

        message = "Rysk Premium getTVL() is collateral-only and is not full marked option-book NAV"
        raise NotImplementedError(message)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report zero for the reviewed Rysk Premium deposit routes.

        The verified pool implementations for `Ethereum
        <https://etherscan.io/address/0x6ca8d390c37acc6883e96fa5283246fc39239741#code>`__
        and `HyperEVM
        <https://hyperevmscan.io/address/0xe5c6fbfe8c97c115e1863ce11ebede827cdb9955#code>`__
        reject zero amounts and record positive collateral amounts for later
        epoch settlement. Their `Protocol
        <https://etherscan.io/address/0x953fed60ecb9af43163f53877ab653253ee7c57d#code>`__
        can change the active `Accounting module
        <https://etherscan.io/address/0x81c54447018b12993460bc603d19087f49d5e27c#code>`__,
        whose reviewed deposit code checks the upper collateral cap. Small
        receipts can round to zero shares at settlement. Caller admission is
        checked separately by the pool.

        :param block_identifier: Block for checking the three deployed implementations and their route.
        :return: Zero for a reviewed pool route, or ``None`` for an unresolved route.
        """
        route = RYSK_VERIFIED_MINIMUM_DEPOSIT_ROUTES.get((self.chain_id, self.address.lower()))
        if route is None or block_identifier == "pending":
            return None

        block = block_identifier
        if block == "latest":
            block = self.web3.eth.block_number
        elif block in {"safe", "finalized"}:
            block = self.web3.eth.get_block(block)["number"]
        if fetch_eip1967_implementation(self.web3, self.address, block) != route.pool_implementation:
            return None

        protocol_address = self.pool_contract.functions.protocol().call(block_identifier=block)
        if protocol_address.lower() != route.protocol.lower():
            return None
        if fetch_eip1967_implementation(self.web3, protocol_address, block) != route.protocol_implementation:
            return None

        protocol = get_deployed_contract(self.web3, "rysk/Protocol.json", protocol_address)
        accounting_address = protocol.functions.accounting().call(block_identifier=block)
        if accounting_address.lower() != route.accounting.lower():
            return None
        implementation = fetch_eip1967_implementation(self.web3, accounting_address, block)
        return Decimal(0) if implementation == route.accounting_implementation else None

    def fetch_nav(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Reject an isolated NAV read outside final epoch accounting.

        :param block_identifier:
            Requested EVM state block.
        :return:
            Never returns.
        """

        return self.fetch_total_assets(block_identifier)

    def fetch_info(self) -> VaultInfo:
        """Return the onchain pool identity and accounting source.

        :return:
            Pool, collateral and final-price source fields.
        """

        return {
            "token": self.address,
            "chain_id": self.chain_id,
            "asset": self.fetch_denomination_token_address(),
            "nav_source": "rysk_premium_finalised_epoch_events",
        }

    def fetch_scan_record_extra_data(self) -> dict[str, object]:
        """Export Rysk-specific valuation and flow caveats.

        :return:
            Private metadata fields for common scanner rows.
        """

        return {
            "_notes": RYSK_PREMIUM_BLOCKED_FLOW_REASON,
            "_nav_source": "rysk_premium_finalised_epoch_events",
            "_nav_estimated": False,
        }

    def fetch_portfolio(self, universe: TradingUniverse, block_identifier: BlockIdentifier | None = None) -> VaultPortfolio:
        """Return no fabricated spot portfolio for the option book.

        Open option liabilities need protocol-specific position accounting;
        collateral balances alone are incomplete.

        :param universe:
            Ignored common trading universe.
        :param block_identifier:
            Ignored EVM state block.
        :return:
            Empty common spot portfolio.
        """

        return VaultPortfolio(spot_erc20=LowercaseDict())

    def get_historical_reader(self, stateful: bool) -> VaultHistoricalReader:
        """Create the finalised-epoch contextual reader.

        :param stateful:
            Ignored because the shared event context owns incrementality.
        :return:
            Rysk historical reader.
        """

        return RyskPremiumHistoricalReader(self)

    def get_flow_manager(self) -> VaultFlowManager:
        """Reject incomplete generic investor-flow accounting.

        Rysk does emit pool-local deposit, redemption and withdrawal events,
        but their queued lifecycle needs a protocol-specific flow manager.

        :return:
            Never returns.
        :raise NotImplementedError:
            Always until the full lifecycle is implemented.
        """

        raise NotImplementedError(RYSK_PREMIUM_BLOCKED_FLOW_REASON)

    def get_deposit_manager(self) -> VaultDepositManager:
        """Reject generic transaction construction for queued flows.

        :return:
            Never returns.
        :raise NotImplementedError:
            Always until both subscription and redemption are implemented.
        """

        raise NotImplementedError(RYSK_PREMIUM_BLOCKED_FLOW_REASON)

    def has_block_range_event_support(self) -> bool:
        """Return whether a common investor-flow manager is implemented.

        Rysk event logs are used for discovery and pricing, but generic
        investor-flow replay is not yet implemented.

        :return:
            Always ``False``.
        """

        return False

    def has_deposit_distribution_to_all_positions(self) -> bool:
        """Return that deposits do not map to generic spot positions.

        :return:
            Always ``False``.
        """

        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> Percent | None:
        """Return no mapped recurring LP management fee.

        :param block_identifier:
            Ignored.
        :return:
            ``None`` because option-premium fees are a different fee model.
        """

        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> Percent | None:
        """Return no mapped generic LP performance fee.

        :param block_identifier:
            Ignored.
        :return:
            ``None`` because option-premium fees are a different fee model.
        """

        return None

    def get_fee_data(self) -> FeeData:
        """Return unspecified common LP fee fields.

        :return:
            Common fee payload without misclassified option-sale fees.
        """

        return FeeData(fee_mode=None, management=None, performance=None, deposit=None, withdraw=None)

    def get_share_price_source(self) -> PriceSource:
        """Classify final epoch values as authoritative smart-contract data.

        :return:
            Smart-contract source classification.
        """

        return PriceSource.smart_contract_event

    def get_link(self, referral: str | None = None) -> str:
        """Return the canonical Rysk Premium application.

        Rysk does not publish a stable per-pool URL pattern.

        :param referral:
            Ignored because no generic referral URL exists.
        :return:
            Official Premium application entry point.
        """

        return "https://app.rysk.finance/premium/"
