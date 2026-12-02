"""Morpho Vault V1 (MetaMorpho) support.

Morpho V1 vaults directly integrate with Morpho markets and are identified
by the ``MORPHO()`` function call.

- `Morpho documentation <https://docs.morpho.org/>`__
- `Example vault on Base <https://basescan.org/address/0x6b13c060F13Af1fdB319F52315BbbF3fb1D88844>`__
- `Example on Gauntlet <https://app.gauntlet.xyz/vaults/eth:0x4881ef0bf6d2365d3dd6499ccd7532bcdbce0658>`__
"""

import datetime
import logging
from decimal import Decimal
from functools import cached_property
from typing import Iterable

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput

from eth_defi.abi import get_deployed_contract
from eth_defi.chain import get_chain_name
from eth_defi.erc_4626.vault import ERC4626HistoricalReader, ERC4626Vault
from eth_defi.erc_4626.vault_protocol.morpho.deposit_redeem import MorphoV1DepositManager
from eth_defi.erc_4626.vault_protocol.morpho.flag_analytics import analyze_morpho_flags
from eth_defi.erc_4626.vault_protocol.morpho.offchain_metadata import (
    MorphoVaultAPIResult,
    MorphoVaultAPIStatus,
    MorphoVaultData,
    fetch_morpho_vault_api_result,
    is_morpho_api_not_found_flag_bypassed,
)
from eth_defi.erc_4626.vault_protocol.morpho.tags import get_strategy_tags as get_morpho_strategy_tags
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.types import Percent
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, VaultHistoricalRead, VaultHistoricalReader, WithdrawalPeriod
from eth_defi.vault.flag import NOT_IN_MORPHO_API, VaultFlag
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.withdrawal_capacity_readers import morpho_v1_observation

logger = logging.getLogger(__name__)

#: Verified Morpho factories covered by the minimum-deposit reader, grouped by chain.
METAMORPHO_MINIMUM_DEPOSIT_FACTORIES: dict[int, tuple[HexAddress, ...]] = {
    1: (
        HexAddress("0x1897A8997241C1cD4bD0698647e4EB7213535c24"),
        HexAddress("0xA9c3D3a366466Fa809d1Ae982Fb2c46E5fC41101"),
    ),
    10: (HexAddress("0x3Bb6A6A0Bc85b367EFE0A5bAc81c5E52C892839a"),),
    56: (HexAddress("0x92983687e672cA6d96530f9Dbe11a196cE905d72"),),
    137: (HexAddress("0xa9c87daB340631C34BB738625C70499e29ddDC98"),),
    143: (HexAddress("0x33f20973275B2F574488b18929cd7DCBf1AbF275"),),
    999: (HexAddress("0xec051b19d654C48c357dC974376DeB6272f24e53"),),
    8453: (
        HexAddress("0xFf62A7c278C62eD665133147129245053Bbf5918"),
        HexAddress("0xA9c3D3a366466Fa809d1Ae982Fb2c46E5fC41101"),
    ),
    42161: (HexAddress("0x878988f5f561081deEa117717052164ea1Ef0c82"),),
    747474: (HexAddress("0x1c8De6889acee12257899BFeAa2b7e534de32E16"),),
}


class MorphoV1VaultHistoricalReader(ERC4626HistoricalReader):
    """Read Morpho V1 vault core data + fees + utilisation."""

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        yield from self.construct_core_erc_4626_multicall()
        yield from self.construct_fee_calls()
        yield from self.construct_utilisation_calls()

    def construct_fee_calls(self) -> Iterable[EncodedCall]:
        # Morpho V1 has single fee variable
        # https://basescan.org/address/0x6b13c060F13Af1fdB319F52315BbbF3fb1D88844#readContract
        fee_call = EncodedCall.from_keccak_signature(
            address=self.vault.address,
            signature=Web3.keccak(text="fee()")[0:4],
            function="fee",
            data=b"",
            extra_data={
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
            state=self.reader_state,
        )
        yield fee_call

    def construct_utilisation_calls(self) -> Iterable[EncodedCall]:
        """Add idle assets call for utilisation calculation.

        Morpho V1 uses idle assets pattern: asset().balanceOf(vault)
        """
        denomination_token = self.vault.denomination_token
        if denomination_token is None:
            return

        idle_call = EncodedCall.from_contract_call(
            denomination_token.contract.functions.balanceOf(self.vault.address),
            extra_data={
                "function": "idle_assets",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield idle_call

    def process_morpho_fee_result(self, call_by_name: dict[str, EncodedCallResult]) -> float:
        """Decode Morpho V1 fee data."""

        # https://app.gauntlet.xyz/vaults/eth:0x4881ef0bf6d2365d3dd6499ccd7532bcdbce0658
        # 100000000000000000
        data = call_by_name["fee"].result
        performance_fee = int.from_bytes(data[0:32], byteorder="big") / (10**18)
        return performance_fee

    def process_utilisation_result(
        self,
        call_by_name: dict[str, EncodedCallResult],
        total_assets: Decimal | None,
    ) -> tuple[Decimal | None, Percent | None]:
        """Decode Morpho V1 utilisation data.

        Utilisation = (totalAssets - idle) / totalAssets
        """
        idle_result = call_by_name.get("idle_assets")

        if idle_result is None or total_assets is None:
            return None, None

        denomination_token = self.vault.denomination_token
        if denomination_token is None:
            return None, None

        idle_raw = int.from_bytes(idle_result.result[0:32], byteorder="big")
        available_liquidity = denomination_token.convert_to_decimals(idle_raw)

        if total_assets == 0:
            utilisation = 0.0
        else:
            total_assets_raw = denomination_token.convert_to_raw(total_assets)
            utilisation = (total_assets_raw - idle_raw) / total_assets_raw

        return available_liquidity, utilisation

    def process_result(
        self,
        block_number: int,
        timestamp: datetime.datetime,
        call_results: list[EncodedCallResult],
    ) -> VaultHistoricalRead:
        call_by_name = self.dictify_multicall_results(block_number, call_results)
        assert all(c.block_identifier == block_number for c in call_by_name.values()), "Sanity check for call block numbering"

        # Decode common variables
        share_price, total_supply, total_assets, errors, max_deposit = self.process_core_erc_4626_result(call_by_name)
        performance_fee = self.process_morpho_fee_result(call_by_name)
        available_liquidity, utilisation = self.process_utilisation_result(call_by_name, total_assets)

        # Subclass
        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=share_price,
            total_assets=total_assets,
            total_supply=total_supply,
            performance_fee=performance_fee,
            management_fee=0,
            errors=errors,
            max_deposit=max_deposit,
            available_liquidity=available_liquidity,
            utilisation=utilisation,
        )


class MorphoV1Vault(ERC4626Vault):
    """Morpho Vault V1 (MetaMorpho) support.

    Morpho V1 vaults directly integrate with Morpho markets. They are identified
    by the ``MORPHO()`` function call which returns the address of the Morpho
    protocol contract.

    - `Morpho documentation <https://docs.morpho.org/>`__
    - `Example vault on Base <https://basescan.org/address/0x6b13c060F13Af1fdB319F52315BbbF3fb1D88844>`__
    - `Example on Gauntlet <https://app.gauntlet.xyz/vaults/eth:0x4881ef0bf6d2365d3dd6499ccd7532bcdbce0658>`__

    See also :py:class:`eth_defi.erc_4626.vault_protocol.morpho.vault_v2.MorphoV2Vault`
    for the newer adapter-based architecture.
    """

    def fetch_withdrawal_capacity_observation(self, block_identifier: BlockIdentifier) -> dict:
        """Read same-block withdrawal facts through the verified protocol path.

        :param block_identifier: Resolved numeric source block.
        :return: Primitive capacity, TVL and directional pause observation.
        """
        data = morpho_v1_observation(self, block_identifier)
        return data

    def get_deposit_manager(self) -> MorphoV1DepositManager:
        """Use MetaMorpho's bounded redemption rounding preflight."""
        return MorphoV1DepositManager(self)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Check the minimum for a vault from a reviewed MetaMorpho factory.

        Morpho's `deployment registry <https://docs.morpho.org/developers/contracts/addresses/#morpho-vault-v1>`__
        lists the factory routes reviewed here. The verified V1.0 factories
        are on `Ethereum <https://etherscan.io/address/0xA9c3D3a366466Fa809d1Ae982Fb2c46E5fC41101#code>`__
        and `Base <https://basescan.org/address/0xA9c3D3a366466Fa809d1Ae982Fb2c46E5fC41101#code>`__.
        Verified V1.1 factories are on `Ethereum <https://etherscan.io/address/0x1897A8997241C1cD4bD0698647e4EB7213535c24#code>`__,
        `Optimism <https://optimistic.etherscan.io/address/0x3Bb6A6A0Bc85b367EFE0A5bAc81C5E52C892839a#code>`__,
        `BNB Chain <https://bscscan.com/address/0x92983687e672cA6d96530f9Dbe11a196cE905d72#code>`__,
        `Polygon <https://polygonscan.com/address/0xa9c87daB340631C34BB738625C70499e29ddDC98#code>`__,
        `Monad <https://monadscan.com/address/0x33f20973275B2F574488b18929cd7DCBf1AbF275#code>`__,
        `HyperEVM <https://hyperevmscan.io/address/0xec051b19d654C48c357dC974376DeB6272f24e53#code>`__,
        `Base <https://basescan.org/address/0xFf62A7c278C62eD665133147129245053Bbf5918#code>`__,
        `Arbitrum <https://arbiscan.io/address/0x878988f5f561081deEa117717052164ea1Ef0c82#code>`__
        and `Katana <https://katanascan.com/address/0x1c8De6889acee12257899BFeAa2b7e534de32E16#code>`__.
        Their verified source families correspond to the protocol-maintained
        `MetaMorpho V1.0 source <https://github.com/morpho-org/metamorpho/tree/c5e758da97d210ede921bf228d37d31e744bd5bf>`__
        and `V1.1 source <https://github.com/morpho-org/metamorpho/tree/100244d55cff5084d1ca343c12abb03bae23299a/src/v1.1>`__.
        Factories create direct vault contracts, not proxies.

        ``deposit()`` accepts the vault's ERC-4626 asset, converts assets to
        shares rounded down, then uses inherited ``_deposit()`` to transfer
        the assets and mint the result. Neither path rejects zero shares.
        The V1 hook supplies assets along the configured market queue. Cap
        exhaustion can revert a transaction as a capacity condition, but
        defines no lower deposit floor. The verified Ethereum
        `Morpho Blue singleton source <https://sourcify.dev/server/v2/contract/1/0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb?fields=sources>`__,
        protocol-maintained `Morpho Blue source <https://github.com/morpho-org/morpho-blue/tree/v1.0.0>`__
        and `official deployments <https://docs.morpho.org/developers/contracts/addresses/#morpho-blue>`__
        show supply-share conversion rounded down without a positive-share
        requirement.

        The ABI-backed ``isMetaMorpho()`` check pins factory membership to the
        requested block. This excludes compatible MetaMorpho implementations
        outside the listed, verified routes. Morpho labels on Soneium and Hemi
        are not listed factory deployments and remain unresolved.

        :param block_identifier: Block at which factory membership is read.
        :return: Zero for a vault from a reviewed factory, otherwise ``None``.
        """
        addresses = METAMORPHO_MINIMUM_DEPOSIT_FACTORIES.get(self.chain_id)
        if not addresses:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        for address in addresses:
            factory = get_deployed_contract(self.web3, "morpho/MetaMorphoV1_1Factory.json", address)
            try:
                recognised = factory.functions.isMetaMorpho(self.address).call(block_identifier=block)
            except BadFunctionCallOutput:
                # The requested block may predate this factory.
                continue
            if recognised:
                return Decimal(0)
        return None

    def get_strategy_tags(self) -> set[StrategyTag]:
        """Return automatic lending plus any maintained Morpho tags.

        MetaMorpho vaults supply assets to Morpho lending markets. Address-
        and chain-specific classifications are merged in by the Morpho tag registry.

        :return:
            Strategy tags including :attr:`StrategyTag.lending`.
        """
        return get_morpho_strategy_tags(self.vault_address, self.chain_id)

    def is_whitelisted_deposit(self) -> bool:
        """Report canonical MetaMorpho deposits as permissionless.

        :return:
            Always ``False`` because MetaMorpho has no depositor identity gate.
        """
        return False

    @cached_property
    def morpho_api_result(self) -> MorphoVaultAPIResult:
        """Vault lookup result from the Morpho GraphQL API.

        Unlike :py:attr:`morpho_offchain_data`, this property preserves the
        difference between ``NOT_FOUND`` and transient API failures.

        :return:
            Three-way Morpho API lookup result.
        """
        return fetch_morpho_vault_api_result(self.web3, self.vault_address, api_version="v1")

    @cached_property
    def morpho_offchain_data(self) -> MorphoVaultData | None:
        """Vault and market warnings from the Morpho GraphQL API (24h cached).

        Fetches vault-level governance warnings (e.g. ``short_timelock``) and
        market-level risk warnings (e.g. ``bad_debt_unrealized``) for this vault
        and its underlying market allocations.

        - Results are cached in-process and on disk for 24 hours.
        - Returns ``None`` if the vault is not indexed by the Morpho API or if
          a transient network error occurred.

        :return:
            :py:class:`~eth_defi.erc_4626.vault_protocol.morpho.offchain_metadata.MorphoVaultData`
            or ``None``.
        """
        return self.morpho_api_result.data if self.morpho_api_result.status == MorphoVaultAPIStatus.found else None

    @property
    def manager_name(self) -> str | None:
        """Morpho curator name from the offchain GraphQL API."""
        return (self.morpho_offchain_data or {}).get("manager_name")

    @property
    def description(self) -> str | None:
        """Return reviewed strategy copy for an address-scoped deployment.

        The base ERC-4626 adapter has no description source. Reviewed entries
        supply strategy explanations and source links, keyed by chain and
        address so they remain available after an onchain rename.

        :return: Reviewed description, or the base adapter's default.
        """
        metadata = get_handwritten_vault_metadata(self.chain_id, self.address)
        return metadata.description if metadata else super().description

    @property
    def short_description(self) -> str | None:
        """Return a reviewed one-sentence strategy summary.

        The chain and address identify the product even after a rename.

        :return: Reviewed summary, or the base adapter's default.
        """
        metadata = get_handwritten_vault_metadata(self.chain_id, self.address)
        return metadata.short_description if metadata else super().short_description

    def get_morpho_vault_flags(self) -> set[str]:
        """Return warning type strings from vault-level Morpho API warnings.

        Vault-level warnings cover governance risk: ``short_timelock``,
        ``deposit_disabled``, ``not_whitelisted``, ``unrecognized_deposit_asset``,
        ``invalid_name``, ``invalid_symbol``, ``custom``.

        :return:
            Set of warning type strings, e.g. ``{"short_timelock", "not_whitelisted"}``.
            Empty set if no data available.
        """
        data = self.morpho_offchain_data
        if not data:
            return set()
        return {w["type"] for w in data.get("vault_warnings", [])}

    def get_morpho_market_flags(self) -> set[str]:
        """Return warning type strings from Morpho API warnings on underlying markets.

        Market-level warnings cover financial risk in the vault's market allocations:
        ``bad_debt_unrealized`` (RED), ``bad_debt_realized`` (YELLOW),
        ``oracle_price_derivation``, ``not_whitelisted``.

        :return:
            Set of warning type strings, e.g. ``{"bad_debt_unrealized"}``.
            Empty set if no data available.
        """
        data = self.morpho_offchain_data
        if not data:
            return set()
        return {w["type"] for w in data.get("market_warnings", [])}

    def get_notes(self) -> str | None:
        """Return a human-readable note about RED-level Morpho warnings, if any.

        Checks the hardcoded flag table first (via the base class), then falls back
        to a dynamically generated note from the Morpho GraphQL API when RED
        warnings are present.

        The generated text follows the form::

            "Morpho has flagged this vault with the following issues: bad_debt_unrealized, short_timelock"

        :return:
            Note string, or ``None`` if no hardcoded note and no RED warnings.
        """
        note = super().get_notes()
        if note:
            return note
        if self.morpho_api_result.is_not_found and not is_morpho_api_not_found_flag_bypassed(self.chain_id):
            return NOT_IN_MORPHO_API
        data = self.morpho_offchain_data
        if data is not None:
            return analyze_morpho_flags(data).note
        return None

    def get_flags(self) -> set[VaultFlag]:
        """Get vault flags, adding ``morpho_issues`` when RED warnings are detected.

        Calls the Morpho GraphQL API (24h cached) to check for RED-level
        vault or market warnings. If any are found, adds
        :py:attr:`~eth_defi.vault.flag.VaultFlag.morpho_issues` to the flag set.

        :return:
            Set of :py:class:`~eth_defi.vault.flag.VaultFlag` values.
        """
        flags = super().get_flags()
        if self.morpho_api_result.is_not_found and not is_morpho_api_not_found_flag_bypassed(self.chain_id):
            flags = set(flags)
            flags.add(VaultFlag.not_in_morpho_api)
            return flags
        data = self.morpho_offchain_data
        if data:
            has_red = any(w.get("level") == "RED" for w in data.get("vault_warnings", []) + data.get("market_warnings", []))
            if has_red:
                flags = set(flags)
                flags.add(VaultFlag.morpho_issues)
        return flags

    def get_historical_reader(self, stateful) -> VaultHistoricalReader:
        return MorphoV1VaultHistoricalReader(self, stateful)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Morpho V1 vaults have no management fee."""
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get Morpho V1 performance fee.

        :return:
            Performance fee as a decimal, or None if fee reading is broken
        """
        fee_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=Web3.keccak(text="fee()")[0:4],
            function="fee",
            data=b"",
            extra_data={
                "vault": self.address,
            },
        )
        try:
            data = self._get_metadata_input("fee", block_identifier)
            if data is None:
                data = fee_call.call(self.web3, block_identifier)
        except ValueError as e:
            logger.info(
                "Performance read reverted on Morpho V1 vault %s: %s",
                self,
                str(e),
            )
            return None

        performance_fee = int.from_bytes(data[0:32], byteorder="big") / (10**18)
        return performance_fee

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        chain_name = get_chain_name(self.chain_id).lower()
        return f"https://app.morpho.org/{chain_name}/vault/{self.vault_address}"

    def fetch_lending_snapshot(self, total_assets: Decimal, block_identifier: BlockIdentifier) -> tuple[Decimal | None, Percent | None]:
        """Reuse TVL and one idle-balance read for Morpho v1 metadata.

        This preserves the adapter's idle-assets liquidity definition.

        :param total_assets: TVL already read at the supplied source block.
        :param block_identifier: Common source block for both metrics.
        :return: Idle liquidity and utilisation fraction.
        """
        return self.fetch_idle_lending_snapshot(total_assets, block_identifier)

    def fetch_available_liquidity(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Get the amount of denomination token available for immediate withdrawal.

        Uses the idle assets pattern: asset().balanceOf(vault) returns unallocated assets.

        :param block_identifier:
            Block to query. Defaults to "latest".

        :return:
            Amount in denomination token units (human-readable Decimal).
        """
        try:
            denomination_token = self.denomination_token
            if denomination_token is None:
                return None
            idle_raw = denomination_token.contract.functions.balanceOf(self.address).call(block_identifier=block_identifier)
            return denomination_token.convert_to_decimals(idle_raw)
        except Exception:
            return None

    def fetch_utilisation_percent(self, block_identifier: BlockIdentifier = "latest") -> Percent | None:
        """Get the percentage of assets currently allocated to strategies.

        Utilisation = (totalAssets - idle) / totalAssets

        :param block_identifier:
            Block to query. Defaults to "latest".

        :return:
            Utilisation as float between 0.0 and 1.0 (0% to 100%).
        """
        try:
            denomination_token = self.denomination_token
            if denomination_token is None:
                return None

            total_assets = self.vault_contract.functions.totalAssets().call(block_identifier=block_identifier)
            idle = denomination_token.contract.functions.balanceOf(self.address).call(block_identifier=block_identifier)

            if total_assets == 0:
                return 0.0
            return (total_assets - idle) / total_assets
        except Exception:
            return None


# Backwards compatibility aliases
MorphoVaultHistoricalReader = MorphoV1VaultHistoricalReader
MorphoVault = MorphoV1Vault
