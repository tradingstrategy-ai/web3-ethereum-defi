"""Aera vault protocol support.

Aera is non-custodial vault infrastructure for onchain treasury management
and multi-depositor yield strategies. Vault owners configure assets,
protocol allowlists, guardians, and hooks that constrain strategy execution
onchain while allowing optimisation logic to run offchain.

- `Homepage <https://www.aera.finance/>`__
- `Documentation <https://docs.aera.finance/>`__
- `Protocol overview <https://docs.aera.finance/aera-protocol-in-one-page>`__
- `BaseVault documentation <https://docs.aera.finance/basevault-and-core-interactions>`__
- `GitHub <https://github.com/aera-finance/aera-contracts-public>`__

This integration initially identifies known Aera vaults by hardcoded vault
addresses. A generic contract probe can be added once we have a stable
protocol-specific signature that avoids false positives with wrapper and
strategy contracts.
"""

import datetime
import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3.contract import Contract
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.provider.fallback import ExtraValueError

logger = logging.getLogger(__name__)

_AERA_BASIS_POINTS = 10_000
_AERA_FEE_FIXED_POINT_ONE = 10**18
_SECONDS_PER_YEAR = 365 * 24 * 60 * 60

#: The verified Ethereum strategy whose eligible-deposit floor is read below.
_AERA_MINIMUM_DEPOSIT_STRATEGY: HexAddress = "0x8041ba598f0e656ebe80c67289efb42c09e86ae3"
#: TokenizedStrategy implementation used by the verified Aera strategy.
_AERA_MINIMUM_DEPOSIT_IMPLEMENTATION: HexAddress = "0x975304c676eb3dc86cd336138328e107a95eaa50"
#: Direct Aera V2 vault owned by the verified strategy.
_AERA_MINIMUM_DEPOSIT_VAULT: HexAddress = "0x14c79c24b2a82ce36e3f3d693aeea17e268f5a98"
#: Empty, non-proxy hooks configured on the verified Aera V2 vault.
_AERA_MINIMUM_DEPOSIT_HOOKS: HexAddress = "0x820788210bcb35883876cf91f14dd24648b1343d"
#: Immutable receiver and caller admitted by the verified Aera strategy.
_AERA_MINIMUM_DEPOSIT_RECEIVER: HexAddress = "0x8db2350d78abc13f5673a411d4700bcf87864dde"
#: The denomination deployed by the verified Aera strategy.
_AERA_MINIMUM_DEPOSIT_ASSET: HexAddress = "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599"


def convert_aera_tvl_fee_to_annual_management_fee(raw_fee_per_second: int) -> float:
    """Convert the raw Aera V2 TVL fee to an annual management fee.

    Aera V2 exposes its TVL fee as a per-second 18-decimal fixed point value.
    The vault protocol abstraction reports management fees as annual fractions,
    so ``10**9`` maps to ``0.031536`` or 3.1536% per year.

    :param raw_fee_per_second:
        Aera V2 ``fee()`` value.

    :return:
        Annual management fee as a fraction.
    """
    return raw_fee_per_second * _SECONDS_PER_YEAR / _AERA_FEE_FIXED_POINT_ONE


class AeraVault(ERC4626Vault):
    """Aera vault support.

    Aera V3 vaults inherit from a common ``BaseVault`` security model that
    supports guardian operations protected by owner-approved hooks and
    whitelists. The public documentation describes two audited implementations:
    ``SingleDepositorVault`` for treasury management and ``MultiDepositorVault``
    for yield vaults with multiple depositors.

    The current deployed ERC-4626 Aera vaults are Yearn TokenizedStrategy-style
    wrappers around Aera V2 vaults. The wrapper exposes ``performanceFee()`` in
    basis points through the TokenizedStrategy fallback, while ``vaultAera()``
    points to the underlying Aera V2 vault whose ``fee()`` is a per-second
    TVL fee in 18-decimal fixed point format.
    """

    @cached_property
    def strategy_contract(self) -> Contract:
        """Get the deployed Aera strategy wrapper contract.

        :return:
            Web3 contract proxy using the Aera strategy ABI fragment.
        """
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="aera/AeraStrategy.json",
        )

    def fetch_aera_vault_address(self, block_identifier: BlockIdentifier) -> HexAddress | None:
        """Read the underlying Aera V2 vault address from the strategy wrapper.

        Some hardcoded Aera addresses are legacy wrappers that do not expose
        the same strategy ABI. Those return ``None`` until a dedicated adapter
        is added for them.

        :param block_identifier:
            Block number or ``"latest"``.

        :return:
            Underlying Aera V2 vault address, or ``None`` if not available.
        """
        try:
            return self.strategy_contract.functions.vaultAera().call(block_identifier=block_identifier)
        except (BadFunctionCallOutput, ContractLogicError, ExtraValueError):
            return None

    def fetch_aera_vault_contract(self, block_identifier: BlockIdentifier) -> Contract | None:
        """Read the underlying Aera V2 vault contract.

        :param block_identifier:
            Block number or ``"latest"``.

        :return:
            Web3 contract proxy using the Aera V2 vault ABI fragment, or
            ``None`` if the wrapper does not expose ``vaultAera()``.
        """
        vault_address = self.fetch_aera_vault_address(block_identifier)
        if vault_address is None:
            return None

        return get_deployed_erc_4626_contract(
            self.web3,
            vault_address,
            abi_fname="aera/AeraVaultV2.json",
        )

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Return the management fee.

        Aera V2 calls this a TVL fee. It maps to our annual management fee
        because it accrues continuously on vault value. The contract exposes the
        rate as a per-second 18-decimal fixed point number, so the annualised
        percentage is ``fee() * 365 days / 1e18``.

        :param block_identifier:
            Block number or ``"latest"``.

        :return:
            Annual management fee as a fraction, e.g. ``0.02`` for 2%.
        """
        aera_vault_contract = self.fetch_aera_vault_contract(block_identifier)
        if aera_vault_contract is None:
            return None

        raw_fee_per_second = aera_vault_contract.functions.fee().call(block_identifier=block_identifier)
        return convert_aera_tvl_fee_to_annual_management_fee(raw_fee_per_second)

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Return the performance fee.

        Current Aera ERC-4626 strategy wrappers expose the Yearn
        TokenizedStrategy ``performanceFee()`` getter through their fallback.
        The value is in basis points.

        :param block_identifier:
            Block number or ``"latest"``.

        :return:
            Performance fee as a fraction, e.g. ``0.1`` for 10%.
        """
        try:
            raw_fee = self.strategy_contract.functions.performanceFee().call(block_identifier=block_identifier)
        except (BadFunctionCallOutput, ContractLogicError, ExtraValueError):
            return None

        return raw_fee / _AERA_BASIS_POINTS

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the one-share floor for the reviewed Ethereum WBTC strategy.

        The verified `Aera strategy <https://etherscan.io/address/0x8041ba598f0e656ebe80c67289efb42c09e86ae3#code>`__
        delegates accounting to `TokenizedStrategy <https://etherscan.io/address/0x975304c676eb3dc86cd336138328e107a95eaa50#code>`__.
        Deposits must mint positive shares, and ``previewMint(1)`` gives the
        upward-rounded asset cost of the first raw share. The strategy only
        admits its configured Yearn vault as both caller and receiver.

        During a deposit the strategy forwards WBTC to the reviewed direct
        `AeraVaultV2 <https://etherscan.io/address/0x14c79c24b2a82ce36e3f3d693aeea17e268f5a98#code>`__.
        The vault checks ownership and asset registration. Its verified
        `AeraVaultHooks <https://etherscan.io/address/0x820788210bcb35883876cf91f14dd24648b1343d#code>`__
        check the caller and impose no amount threshold. The other Ethereum
        wrappers use an Aera vault currently owned by the separate
        `RedeemVault <https://etherscan.io/address/0xa913418838682684a7f56b2dc0f3d83c85bd273b#code>`__.
        The Polygon wrappers still lack verified deposit sources.

        :param block_identifier: Common block for the strategy and vault reads.
        :return: Decimal WBTC amount, or ``None`` for an unavailable or
            unreviewed route.
        """
        if self.chain_id != 1 or self.vault_address_checksumless != _AERA_MINIMUM_DEPOSIT_STRATEGY:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if fetch_eip1967_implementation(self.web3, self.address, block) != _AERA_MINIMUM_DEPOSIT_IMPLEMENTATION:
            return None

        strategy = get_deployed_contract(self.web3, "aera/AeraStrategyComplete.json", self.address)
        vault_address = strategy.functions.vaultAera().call(block_identifier=block)
        receiver = strategy.functions.vaultYearn().call(block_identifier=block)
        if vault_address.lower() != _AERA_MINIMUM_DEPOSIT_VAULT or receiver.lower() != _AERA_MINIMUM_DEPOSIT_RECEIVER:
            return None

        tokenized_strategy = get_deployed_contract(self.web3, "aera/TokenizedStrategy.json", self.address)
        asset_address = tokenized_strategy.functions.asset().call(block_identifier=block)
        if asset_address.lower() != _AERA_MINIMUM_DEPOSIT_ASSET:
            return None

        aera_vault = get_deployed_contract(self.web3, "aera/AeraVaultV2Complete.json", vault_address)
        if aera_vault.functions.owner().call(block_identifier=block) != self.address:
            return None
        if aera_vault.functions.hooks().call(block_identifier=block).lower() != _AERA_MINIMUM_DEPOSIT_HOOKS:
            return None
        if aera_vault.functions.finalized().call(block_identifier=block):
            return None

        # holdings() includes registered assets with zero balance.
        registered_holdings = aera_vault.functions.holdings().call(block_identifier=block)
        if not any(holding[0] == asset_address for holding in registered_holdings):
            return None

        raw_minimum = tokenized_strategy.functions.previewMint(1).call(block_identifier=block)
        if not 0 < raw_minimum <= tokenized_strategy.functions.maxDeposit(receiver).call(block_identifier=block):
            return None

        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_minimum) if denomination and denomination.address == asset_address else None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:  # noqa: PLR6301
        """Return the estimated lock-up period.

        Aera vault deposit and redemption mechanics vary by implementation and
        wrapper strategy. No protocol-wide lock-up estimate is available.

        :return:
            ``None`` because lock-up data is vault-specific.
        """
        return None

    def get_link(self, referral: str | None = None) -> str:  # noqa: ARG002, PLR6301
        """Return the Aera app link.

        :param referral:
            Optional referral code. Not used by Aera links.

        :return:
            Aera application URL.
        """
        return "https://app.aera.finance/"
