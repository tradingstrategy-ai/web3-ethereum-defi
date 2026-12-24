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
from eth_defi.vault.withdrawal_capacity_readers import fluid_lite_observation, fluid_observation

logger = logging.getLogger(__name__)

#: EIP-1967 proxy implementation slot.
_IMPLEMENTATION_SLOT = int.from_bytes(Web3.keccak(text="eip1967.proxy.implementation"), "big") - 1
#: Reviewed Fluid Lite implementation from the Fluid Lite integration docs.
_LITE_IMPLEMENTATION = bytes.fromhex("e16ccc91a8134d428e7b6240177f9e2b227b9743")

#: Direct lending-token deployments with a reviewed denomination and deposit path.
_REVIEWED_MINIMUM_VAULTS: frozenset[tuple[int, str]] = frozenset(
    {
        (1, "0x15e8c742614b5d8db4083a41df1a14f5d2bfb400"),
        (1, "0x5c20b550819128074fd538edf79791733ccedd18"),
        (1, "0x6a29a46e21c730dca1d8b23d637c101cec605c5b"),
        (1, "0x7f47b1ced85f5d773cd68ca606ed6f0fee381046"),
        (1, "0x9fb7b4477576fe5b32be4c1843afb1e55f251b33"),
        (56, "0xa5b8fca32e5252b0b58eabf1a8c79d958f8ee6a2"),
        (56, "0xfe60462e93cee34319f48cfc6acfbc13c2882df9"),
        (137, "0x571d456b578fdc34e26e6d636736ed7c0cdb9d89"),
        (137, "0x6f5e34eff43d9ab7c977512509c53840b5efba85"),
        (137, "0xd70dd80bc39d56e21a4475f72021bc6c5b0e4518"),
        (8453, "0x8ddbffa3cfda2355a23d6b11105ac624bdbe3631"),
        (8453, "0xf42f5795d9ac7e9d757db633d693cd548cfd9169"),
        (9745, "0x1dd4b13fcae900c60a350589be8052959d2ed27b"),
        (9745, "0x96d7478219bfcc9b5d25f08ccb983815ee9d05e2"),
        (9745, "0xd8f824d4252cae7d5e49b95d47b0efafe6f2d570"),
        (42161, "0x037dff1c12805707d7c29f163e0f09fc9102657a"),
        (42161, "0x1a996cb54bb95462040408c06122d45d6cdb6096"),
        (42161, "0x4a03f37e7d3fc243e3f99341d36f4b829bee5e03"),
    }
)

#: The legacy Ethereum iUSDC path permits deposits that mint zero shares.
_LEGACY_IUSDC = "0x7f47b1ced85f5d773cd68ca606ed6f0fee381046"
#: The reviewed Ethereum Lite proxy and its constructor-bound lending token.
_REVIEWED_LITE_VAULT = "0x273da948aca9261043fbdb2a857bc255ecc29012"
_REVIEWED_LITE_FUSDC = "0x9fb7b4477576fe5b32be4c1843afb1e55f251b33"

#: Fluid Liquidity dispatchers from the two mainnet releases.
_LIQUIDITY_PROXY = "0x52aa899454998be5b000ad077a46bbe360f4e497"
_LEGACY_LIQUIDITY_PROXY = "0x52ef3f34ae6ed1b4b5044ee7dc2b929461736254"
#: Verified ``operate()`` targets that share the checked rounding and storage layout.
_SHARED_LIQUIDITY_OPERATOR = "0x6c0c0d0f5f4a9308a49ffc2dec7552c398efbc8b"
_EARLIER_LIQUIDITY_OPERATOR = "0x3c06514287e74ede035d293362a2369bda60e642"
_LIQUIDITY_OPERATORS = {
    (1, _LIQUIDITY_PROXY): frozenset({"0x4bdc8816f2f56914b66ebf3786d78872d3a73ab7", "0x6a887dad0852b1a8fa5429fb9c7f83a943469f06"}),
    (1, _LEGACY_LIQUIDITY_PROXY): frozenset({"0x7c4a9272275222a798fb93d5c41fe7220c3c7e2c"}),
    (56, _LIQUIDITY_PROXY): frozenset({_EARLIER_LIQUIDITY_OPERATOR}),
    (137, _LIQUIDITY_PROXY): frozenset({_SHARED_LIQUIDITY_OPERATOR}),
    (8453, _LIQUIDITY_PROXY): frozenset({_SHARED_LIQUIDITY_OPERATOR}),
    (9745, _LIQUIDITY_PROXY): frozenset({_EARLIER_LIQUIDITY_OPERATOR, _SHARED_LIQUIDITY_OPERATOR}),
    (42161, _LIQUIDITY_PROXY): frozenset({_SHARED_LIQUIDITY_OPERATOR}),
}

#: Selector whose implementation determines the Liquidity deposit rules.
_OPERATE_SELECTOR = Web3.keccak(text="operate(address,int256,int256,address,address,bytes)")[:4]

#: Slots and packed fields from the reviewed LiquiditySlotsLink layout.
_TOTAL_AMOUNTS_SLOT = 7
_USER_SUPPLY_SLOT = 8
_EXPONENT_MASK = 0xFF
_EXCHANGE_PRICE_PRECISION = 10**12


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
        """Read the floor enforced by Fluid lending tokens and the Lite vault.

        The verified `fToken deposit path
        <https://etherscan.io/address/0x9fb7b4477576fe5b32be4c1843afb1e55f251b33#code>`__
        requires positive shares. The `legacy iToken
        <https://etherscan.io/address/0x7f47b1ced85f5d773cd68ca606ed6f0fee381046#code>`__
        permits zero-share mints. Both supply the denomination asset to
        Fluid Liquidity. The legacy getter quotes one share, while the
        modern getter uses the total supply exponent and the one-share quote.
        The deposit itself must change both packed supply balances after the
        Liquidity exchange-rate conversion. This can require more assets
        than either getter reports.

        The `Ethereum Liquidity operator
        <https://etherscan.io/address/0x6a887dad0852b1a8fa5429fb9c7f83a943469f06#code>`__,
        `legacy operator
        <https://etherscan.io/address/0x7c4a9272275222a798fb93d5c41fe7220c3c7e2c#code>`__,
        `BNB Chain and earlier Plasma operator
        <https://bscscan.com/address/0x3c06514287e74ede035d293362a2369bda60e642#code>`__
        and `shared module on Arbitrum, Base, Plasma and Polygon
        <https://arbiscan.io/address/0x6c0c0d0f5f4a9308a49ffc2dec7552c398efbc8b#code>`__
        use the same checked rounding. The reader verifies the active
        ``operate()`` target and reads the rate, packed balances and share
        quote at the same block.

        The `verified Ethereum Lite implementation
        <https://etherscan.io/address/0xe16ccc91a8134d428e7b6240177f9e2b227b9743#code>`__
        also requires positive shares and forwards the accepted USDC to its
        immutable fUSDC vault. Take the larger of the two floors for this
        route. Other wrappers and unreviewed upgrade targets return ``None``.

        :param block_identifier: State block for the selected route and price.
        :return: Minimum in denomination-token units, or ``None`` when the
            deployed route or its threshold cannot be resolved.
        """
        route = (self.chain_id, self.vault_address.lower())
        is_lite = route == (1, _REVIEWED_LITE_VAULT)
        if block_identifier == "earliest" or (route not in _REVIEWED_MINIMUM_VAULTS and not is_lite):
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if is_lite:
            if not self._fetch_is_lite(block):
                return None
            lite = get_deployed_contract(self.web3, "fluid/FluidLiteVault.json", self.address).functions
            token_address = lite.getFUSDC().call(block_identifier=block)
            if token_address.lower() != _REVIEWED_LITE_FUSDC or lite.isDepositsPaused().call(block_identifier=block):
                return None
            minimum = self._fetch_lending_minimum(token_address, block)
            if minimum is None or minimum[0] != lite.asset().call(block_identifier=block):
                return None
            asset, lending_minimum = minimum
            raw_minimum = max(lending_minimum, lite.previewMint(1).call(block_identifier=block))
        else:
            minimum = self._fetch_lending_minimum(self.address, block)
            if minimum is None:
                return None
            asset, raw_minimum = minimum

        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_minimum) if denomination and denomination.address == asset else None

    def _fetch_lending_minimum(self, address: HexAddress, block_identifier: BlockIdentifier) -> tuple[HexAddress, int] | None:
        """Read the denomination and raw lower limit of a verified direct lending token.

        Fluid packs each supply amount as a coefficient and a binary exponent.
        A supply requires a change to both the lending token's own balance and
        Liquidity's aggregate balance. The larger exponent gives the required
        increment in packed units. Interest-bearing balances divide supplied
        assets by the Liquidity price and round down, so invert with ceiling
        division to obtain the minimum raw asset amount.

        :param address: Verified direct fToken or legacy iToken contract.
        :param block_identifier: Common block for Liquidity and share reads.
        :return: Denomination address and minimum raw amount, or ``None``
            before deployment or outside the verified Liquidity versions.
        """
        if not self.web3.eth.get_code(address, block_identifier=block_identifier):
            return None
        token = get_deployed_contract(self.web3, "fluid/iToken.json", address).functions
        asset = token.asset().call(block_identifier=block_identifier)
        liquidity_address, _, _, _, _, _, _, exchange_price, _ = token.getData().call(block_identifier=block_identifier)
        reviewed_operators = _LIQUIDITY_OPERATORS.get((self.chain_id, liquidity_address.lower()))
        if not reviewed_operators:
            return None
        liquidity = get_deployed_contract(self.web3, "fluid/LiquidityProxy.json", liquidity_address).functions
        target = liquidity.getSigsImplementation(_OPERATE_SELECTOR).call(block_identifier=block_identifier)
        if target.lower() not in reviewed_operators:
            return None

        encode = self.web3.codec.encode
        user_mapping = Web3.keccak(encode(["address", "uint256"], [address, _USER_SUPPLY_SLOT]))
        user_slot = Web3.keccak(encode(["address", "bytes32"], [asset, user_mapping]))
        packed_user = liquidity.readFromStorage(user_slot).call(block_identifier=block_identifier)
        if packed_user == 0:
            return None
        total_slot = Web3.keccak(encode(["address", "uint256"], [asset, _TOTAL_AMOUNTS_SLOT]))
        packed_total = liquidity.readFromStorage(total_slot).call(block_identifier=block_identifier)

        # Bit zero identifies interest-bearing supply. The user balance starts
        # at bit one. The total packs interest-free supply above the low 64 bits.
        interest_bearing = bool(packed_user & 1)
        user_exponent = (packed_user >> 1) & _EXPONENT_MASK
        total_exponent = (packed_total >> (0 if interest_bearing else 64)) & _EXPONENT_MASK
        raw_minimum = 1 << max(user_exponent, total_exponent)
        if interest_bearing:
            if exchange_price <= 0:
                return None
            raw_minimum = (raw_minimum * exchange_price + _EXCHANGE_PRICE_PRECISION - 1) // _EXCHANGE_PRICE_PRECISION

        if address.lower() != _LEGACY_IUSDC:
            raw_minimum = max(raw_minimum, token.previewMint(1).call(block_identifier=block_identifier))
        return asset, raw_minimum

    def fetch_withdrawal_capacity_observation(self, block_identifier: BlockIdentifier) -> dict:
        """Read withdrawal capacity at a fixed block.

        Fluid Lite pays withdrawals only from its fUSDC buffer, measured by
        :py:func:`eth_defi.vault.withdrawal_capacity_readers.fluid_lite_observation`.
        The shared capacity threshold then warns when that buffer is small
        relative to TVL.

        :param block_identifier: Numeric source block.
        :return: Withdrawal-capacity observation with amounts in denomination token units.
        """
        if self._fetch_is_lite(block_identifier):
            return fluid_lite_observation(self, block_identifier)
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
