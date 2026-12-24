"""Flying Tulip staking adapters with separate FT and ftUSD reward accounting.

sftUSD is an ERC-4626 vault with separately claimable FT rewards. The
contextual reader emits a non-redeemable, reinvested
``share_price_equivalence`` history while ordinary live ERC-4626 calls retain
the contract-reported principal accounting.

Only the reviewed chain/address pairs in the deployment registry instantiate
this adapter. The scanner does not use contract selectors to discover or map
Flying Tulip vault equivalents.
"""

import datetime
from collections.abc import Iterable
from decimal import Decimal
from functools import cached_property
from pathlib import Path
from typing import Any

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3

from eth_defi.abi import ZERO_ADDRESS, fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault import ERC4626HistoricalReader, ERC4626Vault
from eth_defi.erc_4626.vault_protocol.flying_tulip.constants import FLYING_TULIP_CIRCUIT_BREAKER_BY_CHAIN, FLYING_TULIP_CIRCUIT_BREAKER_IMPLEMENTATION_BY_CHAIN, FLYING_TULIP_DESCRIPTION, FLYING_TULIP_FT_BY_CHAIN, FLYING_TULIP_FTUSD, FLYING_TULIP_NOTES, FLYING_TULIP_SFTUSD_BY_CHAIN, FLYING_TULIP_SFTUSD_IMPLEMENTATION_BY_CHAIN, FLYING_TULIP_SHORT_DESCRIPTION, FLYING_TULIP_SSFTUSD_BY_CHAIN, FLYING_TULIP_SSFTUSD_DESCRIPTION, FLYING_TULIP_SSFTUSD_IMPLEMENTATION_BY_CHAIN, FLYING_TULIP_SSFTUSD_SHORT_DESCRIPTION, FLYING_TULIP_USDC_MINT_REDEEM_FEE_BY_CHAIN, FLYING_TULIP_YIELD_WRAPPER_BY_CHAIN
from eth_defi.erc_4626.vault_protocol.flying_tulip.historical_context import FlyingTulipHistoricalContextStore, FlyingTulipSharePriceObservation
from eth_defi.erc_4626.vault_protocol.flying_tulip.tags import STRATEGY_TAGS
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.token import TokenDetails, fetch_erc20_details
from eth_defi.types import Percent
from eth_defi.vault.base import VaultHistoricalRead, VaultHistoricalReader, VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositManager, VaultDepositManagerCapability
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags
from eth_defi.vault.vaultdb import get_pipeline_data_dir

#: Stable explanation returned until the circuit-breaker queue transaction
#: lifecycle is implemented and verified on a shared Anvil fork.
FLYING_TULIP_UNSUPPORTED_FLOW_REASON = "Flying Tulip redemption may return a circuit-breaker queue ID; generic ERC-4626 transactions are unsupported until the queued lifecycle is implemented"


def get_flying_tulip_historical_context_path() -> Path:
    """Return the shared Flying Tulip contextual-cache path.

    :return:
        Common protocol-owned DuckDB cache filename.
    """

    return get_pipeline_data_dir() / "vault-historical-context.duckdb"


class FlyingTulipHistoricalReader(VaultHistoricalReader):
    """Read replayed FT distribution-adjusted share-price equivalents."""

    @property
    def uses_contextual_history(self) -> bool:
        """Select the source-event history path rather than static multicalls.

        :return:
            Always ``True``.
        """

        return True

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        """Return no static calls because the price series is epoch sourced.

        :return:
            Empty iterable.
        """

        return ()

    def process_result(
        self,
        block_number: int,
        timestamp: datetime.datetime,
        call_results: list[EncodedCallResult],
    ) -> VaultHistoricalRead:
        """Reject the generic fixed-block history path.

        :param block_number:
            Unused static-call block.
        :param timestamp:
            Unused static-call timestamp.
        :param call_results:
            Unused static-call results.
        :return:
            Never returns.
        :raises RuntimeError:
            Always, because contextual replay owns this history.
        """

        del block_number, timestamp, call_results
        raise RuntimeError("Flying Tulip historical prices come from cached EpochSettled rewards and FT/ftUSD prices")

    def _create_share_price_read(self, observation: FlyingTulipSharePriceObservation) -> VaultHistoricalRead:
        """Convert one deterministic replay result to the common row type.

        :param observation:
            Reward-adjusted source replay result.
        :return:
            Synthetic performance-value row, explicitly not a redemption quote.
        """

        timestamp = datetime.datetime.fromtimestamp(observation.block_timestamp, tz=datetime.UTC).replace(tzinfo=None)
        return VaultHistoricalRead(
            vault=self.vault,
            block_number=observation.block_number,
            timestamp=timestamp,
            share_price=observation.share_price,
            total_assets=observation.total_assets,
            total_supply=observation.total_supply,
            performance_fee=None,
            management_fee=None,
            errors=None,
            deposits_open=None,
            redemption_open=None,
        )

    def fetch_contextual_historical_reads(
        self,
        start_block: int,
        end_block: int,
        step: int,
    ) -> Iterable[VaultHistoricalRead]:
        """Yield stored price-equivalence rows for the common Parquet writer.

        :param start_block:
            Inclusive caller block boundary.
        :param end_block:
            Exclusive caller block boundary.
        :param step:
            Common scanner's approximate block bucket width.
        :return:
            Sparse, reward-adjusted historical rows.
        """

        with FlyingTulipHistoricalContextStore(self.vault.historical_context_path) as store:
            observations = store.iter_share_price_observations(
                chain_id=self.vault.chain_id,
                vault_address=self.vault.vault_address,
                asset_decimals=self.vault.denomination_token.decimals,
                reward_decimals=self.vault.reward_token.decimals,
                start_block=start_block,
                end_block=end_block,
                step=step,
            )
            yield from (self._create_share_price_read(observation) for observation in observations)


class _FlyingTulipVaultBase(ERC4626Vault):
    """Share staking metadata and the reviewed USDC conversion-fee convention.

    The two products use the same fees, application and strategy-tag lookup.
    Reward accounting and transaction capabilities remain in the concrete
    adapters so ssftUSD cannot inherit sftUSD's synthetic FT reward history.
    """

    def _fetch_verified_minimum_deposit(
        self,
        block_identifier: BlockIdentifier,
        implementation_by_chain: dict[int, HexAddress],
        vault_abi_filename: str,
        require_seed: bool,
    ) -> Decimal | None:
        """Read the reviewed ftUSD amount floor through the deployed wrapper.

        The vault passes the full ftUSD deposit to ``ftYieldWrapperV2.deposit()``,
        which rejects amounts below its configurable ``minDepositAmount``.
        An ssftUSD deposit also needs to mint positive shares after seeding.
        The verified circuit breakers record inflows and can pause the route.
        They add no amount floor.
        All deployment, route and amount reads use the same block.

        The exact reviewed sources are the Ethereum, BNB and Sonic sftUSD
        implementations at `0xEa95e4636BaDc00881f8f73A0623B0fe8627B6da <https://sourcify.dev/server/v2/contract/1/0xea95e4636badc00881f8f73a0623b0fe8627b6da?fields=sources>`_,
        `0x1a5531176cb0055104bb3802eaa5087452d311cf <https://bscscan.com/address/0x1a5531176cb0055104bb3802eaa5087452d311cf#code>`_ and
        `0x5AEe4b34Df62790581e2f2C31468DDFd7020e841 <https://sourcify.dev/server/v2/contract/146/0x5aee4b34df62790581e2f2c31468ddfd7020e841?fields=sources>`_. The Ethereum ssftUSD implementation is
        `0xD940d531b983557884B31fD915A1Df97bebe6e09 <https://sourcify.dev/server/v2/contract/1/0xd940d531b983557884b31fd915a1df97bebe6e09?fields=sources>`_.
        The Ethereum, BNB and Sonic non-proxy wrapper source is verified at
        `0xB44a9C40EFc05Eb014EfFEac3CBed6A31F8cB87f <https://etherscan.io/address/0xb44a9c40efc05eb014effeac3cbed6a31f8cb87f#code>`_,
        `0xbDBdeE14aaa5ff7b5E58F07DfEab4af1e915aa0F <https://bscscan.com/address/0xbdbdee14aaa5ff7b5e58f07dfeab4af1e915aa0f#code>`_ and
        `0x9acdCE593888E52EC7CF70e3D22F0CF50682CD0b <https://sonicscan.org/address/0x9acdce593888e52ec7cf70e3d22f0cf50682cd0b#code>`_. Their ``deposit()`` calls ``_recordInflow``. The matching chain-specific circuit-breaker sources are
        `Ethereum <https://sourcify.dev/server/v2/contract/1/0x70312a3e8b94a8023b2e0afe193b1939978cde3d?fields=sources>`_,
        `BNB <https://bscscan.com/address/0x8e0fa0076e67b105ad4645522d73ecd801beff12#code>`_ and
        `Sonic <https://sonicscan.org/address/0x8e0fa0076e67b105ad4645522d73ecd801beff12#code>`_. ``recordInflow()`` rejects an unprotected wrapper or paused state. Its verified limiter path records inflows without a lower amount threshold.

        :param block_identifier:
            Block at which vault, wrapper, circuit-breaker and floor reads are made.
        :param implementation_by_chain:
            Source-reviewed ERC-1967 implementation addresses for this product.
        :param vault_abi_filename:
            Complete verified implementation ABI used to read the wrapper and
            optional seed configuration.
        :param require_seed:
            Whether the reviewed deposit route is closed until its share seed
            has been established.
        :return:
            Minimum in denomination-token units, or ``None`` for an
            unreviewed implementation, wrapper or circuit-breaker code,
            denomination asset, or an unseeded ssftUSD deployment.
        """
        expected_implementation = implementation_by_chain.get(self.chain_id)
        expected_wrapper = FLYING_TULIP_YIELD_WRAPPER_BY_CHAIN.get(self.chain_id)
        denomination = self.denomination_token
        if expected_implementation is None or expected_wrapper is None or denomination is None:
            return None

        # Pin "latest" once so proxy, route and threshold reads use one state.
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if fetch_eip1967_implementation(self.web3, self.address, block) != expected_implementation.lower():
            return None

        vault_abi = get_deployed_contract(self.web3, vault_abi_filename, self.address)
        wrapper_address = vault_abi.functions.yieldWrapper().call(block_identifier=block)
        if wrapper_address.lower() != expected_wrapper.lower():
            return None

        wrapper = get_deployed_contract(self.web3, "flying_tulip/ftYieldWrapperV2.json", wrapper_address)
        asset_address = vault_abi.functions.asset().call(block_identifier=block)
        if asset_address.lower() != FLYING_TULIP_FTUSD.lower() or denomination.address.lower() != asset_address.lower() or wrapper.functions.token().call(block_identifier=block).lower() != asset_address.lower():
            return None

        circuit_breaker = wrapper.functions.circuitBreaker().call(block_identifier=block)
        if circuit_breaker.lower() != ZERO_ADDRESS:
            if circuit_breaker.lower() != FLYING_TULIP_CIRCUIT_BREAKER_BY_CHAIN[self.chain_id].lower():
                return None
            expected_breaker_implementation = FLYING_TULIP_CIRCUIT_BREAKER_IMPLEMENTATION_BY_CHAIN[self.chain_id]
            if fetch_eip1967_implementation(self.web3, circuit_breaker, block) != expected_breaker_implementation.lower():
                return None

        raw_minimum = wrapper.functions.minDepositAmount().call(block_identifier=block)
        if require_seed:
            if vault_abi.functions.MIN_SHARES().call(block_identifier=block) == 0:
                return None
            raw_minimum = max(1, raw_minimum, vault_abi.functions.previewMint(1).call(block_identifier=block))

        return denomination.convert_to_decimals(raw_minimum)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Return Flying Tulip's zero direct management fee.

        See https://docs.flyingtulip.com/product-suite/ft-usd/ for the
        staking products and their separate stablecoin conversion route.

        :param block_identifier:
            Retained common interface argument; fees are reviewed snapshots.
        :return:
            ``0.0``.
        """

        del block_identifier
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Return Flying Tulip's zero direct performance fee.

        The products' different treasury reward allocations are not vault
        performance fees.

        See https://docs.flyingtulip.com/product-suite/ft-usd/ for the
        staking products and their separate stablecoin conversion route.

        :param block_identifier:
            Retained common interface argument; fees are reviewed snapshots.
        :return:
            ``0.0``.
        """

        del block_identifier
        return 0.0

    def get_deposit_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Return the USDC-funded Flying Tulip vault-equivalent entry fee.

        Direct ftUSD staking into either product is fee-free. For consistent
        comparison with USDC-denominated vaults, the common fee field models
        the preceding USDC-to-ftUSD mint fee instead.

        See https://docs.flyingtulip.com/product-suite/ft-usd/ for the
        staking products and their separate stablecoin conversion route.

        :param block_identifier:
            Retained common interface argument; fees are reviewed snapshots.
        :return:
            Chain-specific externalised USDC entry fee.
        """

        del block_identifier
        return FLYING_TULIP_USDC_MINT_REDEEM_FEE_BY_CHAIN[self.chain_id]

    def get_withdraw_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Return the USDC-funded Flying Tulip vault-equivalent exit fee.

        Direct withdrawals from either product incur no staking fee. For
        comparison with USDC-denominated vaults, the common fee field models
        the separate ftUSD-to-USDC redemption fee instead. Withdrawal
        settlement remains subject to each product's circuit-breaker flow.

        See https://docs.flyingtulip.com/product-suite/ft-usd/ for the
        staking products and their separate stablecoin conversion route.

        :param block_identifier:
            Retained common interface argument; fees are reviewed snapshots.
        :return:
            Chain-specific externalised USDC exit fee.
        """

        del block_identifier
        return FLYING_TULIP_USDC_MINT_REDEEM_FEE_BY_CHAIN[self.chain_id]

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return conservative, address-reviewed Flying Tulip strategy tags.

        :return:
            Tag copy, or ``None`` for an unclassified reviewed deployment.
        """

        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)

    def get_link(self, referral: str | None = None) -> str:
        """Return Flying Tulip's ftUSD application page.

        :param referral:
            Unsupported referral code.
        :return:
            Public staking application URL.
        """

        del referral
        return "https://flyingtulip.com/ftusd/"


class FlyingTulipVault(_FlyingTulipVaultBase):
    """Read-only Flying Tulip sftUSD adapter.

    The adapter retains regular ERC-4626 principal methods. It deliberately
    refuses generic deposits/redemptions, because a redemption can transfer
    value to Flying Tulip's circuit breaker and return a queue ID instead of
    immediately delivering ftUSD.
    """

    def __init__(self, web3: Web3, spec: VaultSpec, **kwargs: Any) -> None:
        """Create an adapter only for a reviewed sftUSD proxy.

        :param web3:
            Web3 connection for a reviewed deployment chain.
        :param spec:
            Chain and sftUSD proxy specification.
        :param kwargs:
            Common ERC-4626 adapter keyword arguments.
        """

        expected_address = FLYING_TULIP_SFTUSD_BY_CHAIN.get(spec.chain_id)
        if expected_address is None or spec.vault_address.lower() != expected_address.lower():
            raise ValueError(f"Unsupported Flying Tulip sftUSD deployment: {spec.chain_id}:{spec.vault_address}")
        features = set(kwargs.pop("features", set()) or ()) | {ERC4626Feature.flying_tulip_like, ERC4626Feature.share_price_equivalence}
        super().__init__(web3, spec, features=features, **kwargs)
        self.historical_context_path = get_flying_tulip_historical_context_path()

    @property
    def short_description(self) -> str:
        """Return the maintained sftUSD scanner summary.

        The summary is plain text; Markdown is not allowed in a short
        description. Documentation links belong in :py:meth:`get_notes`.

        :return:
            Concise plain-text description explaining the external reward model.
        """

        return FLYING_TULIP_SHORT_DESCRIPTION

    @property
    def description(self) -> str:
        return FLYING_TULIP_DESCRIPTION

    def fetch_reward_token_address(self, block_identifier: BlockIdentifier = "latest") -> HexAddress:
        """Return the reviewed FT reward-token address for this deployment.

        The finite sftUSD deployment registry supplies this address directly,
        so vault identification and reward-token mapping require no ABI
        selectors. ``block_identifier`` remains accepted to preserve the
        common vault-adapter interface.

        :param block_identifier:
            Ignored historical or current state block.
        :return:
            Checksum FT token address.
        """

        del block_identifier
        return FLYING_TULIP_FT_BY_CHAIN[self.chain_id]

    @cached_property
    def reward_token(self) -> TokenDetails:
        """Fetch FT metadata on the active deployment chain.

        :return:
            Cached FT token details.
        """

        return fetch_erc20_details(self.web3, self.fetch_reward_token_address(), chain_id=self.chain_id, cache=self.token_cache, cause_diagnostics_message=f"Flying Tulip FT reward token for {self.vault_address}")

    def get_historical_reader(self, stateful: bool) -> VaultHistoricalReader:
        """Return the contextual external-reward history reader.

        :param stateful:
            Retained common-reader compatibility argument.
        :return:
            Flying Tulip's source-event reader.
        """

        del stateful
        return FlyingTulipHistoricalReader(self)

    def get_deposit_manager(self) -> VaultDepositManager:
        """Refuse unsafe generic ERC-4626 request construction.

        :return:
            Never returns.
        :raises NotImplementedError:
            Queue-aware lifecycle support is pending.
        """

        raise NotImplementedError(FLYING_TULIP_UNSUPPORTED_FLOW_REASON)

    def get_deposit_manager_capability(self) -> VaultDepositManagerCapability | None:
        """Hide transaction capability until both redemption outcomes are safe.

        :return:
            ``None`` so public metadata does not imply synchronous redemption.
        """

        return None

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the reviewed sftUSD wrapper floor in ftUSD units.

        The source-proven sftUSD conversion is one-to-one and accepts every
        positive raw asset amount unless the configured wrapper minimum is
        higher. Source and route checks are documented in
        :meth:`_fetch_verified_minimum_deposit`.

        :param block_identifier:
            Common block for implementation, wrapper and threshold reads.
        :return:
            Minimum ftUSD amount, or ``None`` for unreviewed code or routing.
        """
        return self._fetch_verified_minimum_deposit(
            block_identifier,
            FLYING_TULIP_SFTUSD_IMPLEMENTATION_BY_CHAIN,
            "flying_tulip/EpochRewardsVault.json",
            require_seed=False,
        )

    def get_notes(self) -> str:
        """Explain the backing strategies, reward model and exit conditions.

        The source-linked Markdown explains lending and hedged staking before
        distinguishing separately claimable FT from the performance curve's
        reinvestment assumption and the USDC conversion costs.

        :return:
            Public strategy notes, reward valuation and withdrawal limitations.
        """

        return FLYING_TULIP_NOTES

    def fetch_scan_record_extra_data(self) -> dict[str, object]:
        """Mark the historical curve as non-redeemable in scanner exports.

        :return:
            Common metadata plus explicit live and synthetic semantics.
        """

        return {
            **super().fetch_scan_record_extra_data(),
            "_historical_share_price_type": "share_price_equivalence",
            "_historical_share_price_redeemable": False,
            "_historical_total_assets_type": "share_price_equivalence",
            "_historical_total_assets_redeemable": False,
            "_external_reward_token": self.reward_token.address,
            "_protocol_notes": self.get_notes(),
        }


class FlyingTulipStableHistoricalReader(ERC4626HistoricalReader):
    """Read redeemable ssftUSD prices without a misleading capacity probe.

    The vault rejects the zero-address receiver even when eligible users can
    deposit. Price, supply and NAV use the standard ERC-4626 reader unchanged.
    """

    def should_skip_call(self, function_name: str) -> bool:
        """Omit zero-address capacity reads alongside normal reader exclusions.

        This exclusion is local to ssftUSD; other adapters retain their own
        capacity and reader-state policies.

        :param function_name:
            Historical multicall name.
        :return:
            Whether the call must be omitted for this vault.
        """
        return function_name == "maxDeposit" or super().should_skip_call(function_name)


class FlyingTulipStableVault(_FlyingTulipVaultBase):
    """Read Flying Tulip's auto-compounding ftUSD staking vault.

    ssftUSD rewards vest into the redeemable ERC-4626 share price. It has no
    external FT reward curve. Standard withdrawals revert if the underlying
    circuit breaker cannot settle synchronously.

    See https://docs.flyingtulip.com/product-suite/ft-usd/ and the reviewed
    implementation https://etherscan.io/address/0xD940d531b983557884B31fD915A1Df97bebe6e09#code.
    """

    def __init__(self, web3: Web3, spec: VaultSpec, **kwargs: Any) -> None:
        """Create a reader for a reviewed ssftUSD chain/address pair.

        The finite deployment registry prevents external-reward accounting
        from being attached to a similarly named or unrelated contract.

        :param web3:
            Connection to the deployment chain.
        :param spec:
            Reviewed vault specification.
        :param kwargs:
            Common ERC-4626 adapter options.
        :return:
            ``None``.
        """
        expected = FLYING_TULIP_SSFTUSD_BY_CHAIN.get(spec.chain_id)
        if expected is None or spec.vault_address.lower() != expected.lower():
            raise ValueError(f"Unsupported Flying Tulip ssftUSD deployment: {spec}")
        features = set(kwargs.pop("features", ()) or ())
        if features & {ERC4626Feature.flying_tulip_like, ERC4626Feature.share_price_equivalence}:
            raise ValueError("ssftUSD cannot use the external FT reward-equivalence features")
        features.add(ERC4626Feature.flying_tulip_stable_like)
        super().__init__(web3, spec, features=features, **kwargs)

    @property
    def short_description(self) -> str:
        return FLYING_TULIP_SSFTUSD_SHORT_DESCRIPTION

    @property
    def description(self) -> str:
        return FLYING_TULIP_SSFTUSD_DESCRIPTION

    def can_check_deposit(self) -> bool:
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the reviewed ssftUSD wrapper and one-share asset floor.

        Public deposits stay closed until ``seed()`` sets ``MIN_SHARES``.
        Once seeded, ``_depositAssets()`` also rejects a zero share result, so
        ``previewMint(1)`` supplies the ceiling-rounded raw ftUSD amount needed
        for one share. See :meth:`_fetch_verified_minimum_deposit` for the
        wrapper floor and verified sources.

        :param block_identifier:
            Common block for implementation, seed, wrapper and rate reads.
        :return:
            Minimum ftUSD amount, or ``None`` for unreviewed code, routing, or
            a vault that has not been seeded.
        """
        return self._fetch_verified_minimum_deposit(
            block_identifier,
            FLYING_TULIP_SSFTUSD_IMPLEMENTATION_BY_CHAIN,
            "flying_tulip/StableEpochRewardsVault.json",
            require_seed=True,
        )

    def get_historical_reader(self, stateful: bool) -> FlyingTulipStableHistoricalReader:
        """Use ordinary share-price accounting without zero-address capacity.

        :param stateful:
            Enable persistent historical reader scheduling.
        :return:
            Standard ERC-4626 price reader with the ssftUSD capacity exclusion.
        """
        return FlyingTulipStableHistoricalReader(self, stateful=stateful)
