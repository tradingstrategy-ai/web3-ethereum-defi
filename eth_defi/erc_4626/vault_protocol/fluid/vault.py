"""Fluid fToken and Lite vault support.

Fluid is a DeFi lending protocol by Instadapp featuring ERC-4626 compliant fToken vaults.
fToken deposits earn yield through the liquidity layer. Fluid Lite is a separate
ERC-4626 USDC vault on Ethereum.

- `Protocol homepage <https://fluid.io/>`__
- `Documentation <https://docs.fluid.instadapp.io/>`__
- `GitHub repository <https://github.com/Instadapp/fluid-contracts-public>`__
- `Twitter <https://x.com/0xfluid>`__
- `Example fToken on Plasma <https://plasmascan.to/address/0x1DD4b13fcAE900C60a350589BE8052959D2Ed27B>`__

Fee structure:

- Fluid fTokens have fees internalised through the exchange price mechanism
- Interest accrues to the share price over time
- No explicit deposit/withdraw fees

"""

import datetime
import logging
from decimal import Decimal
from typing import Iterable

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3
from web3.exceptions import ContractLogicError

from eth_defi.abi import get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626HistoricalReader, ERC4626Vault
from eth_defi.erc_4626.vault_protocol.fluid.tags import STRATEGY_TAGS
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.types import Percent
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, VaultHistoricalRead, VaultHistoricalReader, WithdrawalPeriod
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags
from eth_defi.vault.withdrawal_capacity_readers import erc4626_observation, fluid_observation

logger = logging.getLogger(__name__)

#: EIP-1967 proxy implementation slot.
_IMPLEMENTATION_SLOT = int.from_bytes(Web3.keccak(text="eip1967.proxy.implementation"), "big") - 1
#: Reviewed Fluid Lite implementation from the Fluid Lite integration docs.
_LITE_IMPLEMENTATION = bytes.fromhex("e16ccc91a8134d428e7b6240177f9e2b227b9743")

#: Verified, non-proxy Ethereum lending tokens with a ``minDeposit()`` getter.
_REVIEWED_MINIMUM_VAULTS = frozenset(
    {
        HexAddress("0x9fb7b4477576fe5b32be4c1843afb1e55f251b33"),
        HexAddress("0x7f47b1ced85f5d773cd68ca606ed6f0fee381046"),
    }
)


class FluidVault(ERC4626Vault):
    """Fluid fToken and Lite vault support.

    Fluid is a DeFi lending protocol by Instadapp where users can deposit assets
    to earn yield. The protocol uses ERC-4626 compliant fTokens to represent
    user deposits.

    - `Protocol homepage <https://fluid.io/>`__
    - `Documentation <https://docs.fluid.instadapp.io/>`__
    - `GitHub repository <https://github.com/Instadapp/fluid-contracts-public>`__
    - `Twitter <https://x.com/0xfluid>`__

    Key features:

    - ERC-4626 compliant fTokens for lending
    - Fees are internalised into the share price through interest accrual
    - No explicit deposit or withdrawal fees
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the reviewed Fluid lending token's minimum at the source block.

        `fToken.minDeposit() <https://sourcify.dev/server/v2/contract/1/0x9fb7b4477576fe5b32be4c1843afb1e55f251b33?fields=all>`__
        accounts for both the Liquidity layer's compressed balance granularity
        and the amount that mints one raw share.
        `iToken.minDeposit() <https://sourcify.dev/server/v2/contract/1/0x7f47b1ced85f5d773cd68ca606ed6f0fee381046?fields=all>`__
        returns the ceiling-rounded ``previewMint(1)``. Both expose the same
        no-argument ABI getter. Unreviewed vaults, including Lite, remain unknown.

        :param block_identifier: Block for the token's minimum calculation.
        :return: Decimal denomination-token amount, or None outside the verified scope.
        """
        if self.chain_id != 1 or self.vault_address.lower() not in _REVIEWED_MINIMUM_VAULTS:
            return None
        contract = get_deployed_contract(self.web3, "fluid/iToken.json", self.address)
        raw_minimum = contract.functions.minDeposit().call(block_identifier=block_identifier)
        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_minimum) if denomination else None

    def fetch_withdrawal_capacity_observation(self, block_identifier: BlockIdentifier) -> dict:
        """Read withdrawal capacity at a fixed block.

        Fluid Lite uses a separate withdrawal route. Its observation records TVL
        and idle USDC while capacity remains unknown.

        :param block_identifier: Numeric source block.
        :return: Withdrawal-capacity observation with amounts in denomination token units.
        """
        if self._fetch_is_lite(block_identifier):
            data = erc4626_observation(self, block_identifier)
            data["reason"] = "Liquidity available through the Fluid Lite withdrawal route is unknown"
            return data
        return fluid_observation(self, block_identifier)

    def _fetch_is_lite(self, block_identifier: BlockIdentifier) -> bool:
        """Identify the reviewed Fluid Lite implementation at the requested block.

        The EIP-1967 slot lets historical reads follow proxy upgrades. The
        reviewed address is listed in the `Fluid Lite integration docs
        <https://docs.fluid.instadapp.io/lite-usd/index.html#contract-addresses>`__.

        :param block_identifier: Block at which to read the proxy storage.
        :return: Whether the proxy points to the reviewed Lite implementation.
        """
        implementation = self.web3.eth.get_storage_at(self.address, _IMPLEMENTATION_SLOT, block_identifier=block_identifier)
        return implementation[-20:] == _LITE_IMPLEMENTATION

    def is_whitelisted_deposit(self) -> bool:
        """Check deposit admission for recognised Fluid interfaces.

        :return: ``False`` for the public deposit policy.
        :raises NotImplementedError: If the deployment interface is unrecognised.
        """
        block = self._get_block_identifier()
        try:
            liquidity = self.web3.eth.call({"to": self.address, "data": Web3.keccak(text="getData()")[:4]}, block_identifier=block)
        except (ContractLogicError, ExtraValueError):
            liquidity = b""
        # fToken/iToken getData returns five addresses, a boolean and three
        # uint256 values. The first two identify Liquidity and LendingFactory.
        if len(liquidity) == 9 * 32 and all(int.from_bytes(liquidity[i : i + 32], "big") for i in (0, 32)) and int.from_bytes(liquidity[5 * 32 : 6 * 32], "big") in (0, 1):
            return False
        if self._fetch_is_lite(block):
            return False
        raise NotImplementedError(f"Unrecognised Fluid admission interface for {self.address}")

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the maintained classifications for this reviewed deployment.

        Only source-backed address entries are classified; an unreviewed
        deployment retains the explicit missing-information result.

        :return:
            A fresh set of strategy tags, or ``None`` when information is missing.
        """
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)

    def has_custom_fees(self) -> bool:
        """Fluid has no deposit/withdrawal fees."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Fluid has no management fee.

        Interest spread is handled at the protocol level, not as an explicit fee.
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Fluid has no explicit performance fee.

        Fees are internalised in the interest rate mechanism.
        """
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Fluid fTokens have instant liquidity - no lock-up period."""
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get the Fluid protocol link.

        Since Fluid doesn't have individual vault pages, we link to the main app.
        """
        return "https://fluid.io/"

    def get_historical_reader(self, stateful: bool) -> VaultHistoricalReader:
        """Get Fluid-specific historical reader with utilisation metrics."""
        return FluidVaultHistoricalReader(self, stateful)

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
        """Get the percentage of assets currently lent out.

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


class FluidVaultHistoricalReader(ERC4626HistoricalReader):
    """Read Fluid vault core data + utilisation."""

    def get_warmup_calls(self) -> Iterable[tuple[str, callable, any]]:
        """Yield warmup calls for Fluid vaults.

        Includes base ERC-4626 calls plus idle_assets for utilisation.
        """
        yield from super().get_warmup_calls()

        denomination_token = self.vault.denomination_token
        if denomination_token is not None:
            idle_call = denomination_token.contract.functions.balanceOf(self.vault.address)
            yield ("idle_assets", lambda: idle_call.call(), idle_call)

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        yield from self.construct_core_erc_4626_multicall()
        yield from self.construct_utilisation_calls()

    def construct_utilisation_calls(self) -> Iterable[EncodedCall]:
        """Add idle assets call for utilisation calculation.

        Fluid uses idle assets pattern: asset().balanceOf(vault)
        """
        if self.should_skip_call("idle_assets"):
            return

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

    def process_utilisation_result(
        self,
        call_by_name: dict[str, EncodedCallResult],
        total_assets: Decimal | None,
    ) -> tuple[Decimal | None, Percent | None]:
        """Decode Fluid utilisation data.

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

        # Decode common variables
        share_price, total_supply, total_assets, errors, max_deposit = self.process_core_erc_4626_result(call_by_name)
        available_liquidity, utilisation = self.process_utilisation_result(call_by_name, total_assets)

        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=share_price,
            total_assets=total_assets,
            total_supply=total_supply,
            performance_fee=0.0,
            management_fee=0.0,
            errors=errors,
            max_deposit=max_deposit,
            available_liquidity=available_liquidity,
            utilisation=utilisation,
        )
