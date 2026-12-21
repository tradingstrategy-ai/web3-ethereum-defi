"""Pallas asynchronous trading-vault support.

`Pallas <https://app.pallas.fund/>`__ runs trading vault contracts on HyperEVM
and Arbitrum. The original HyperEVM vaults are denominated in USDT0 and trade
Hyperliquid HIP-3 perpetual markets. The later Arbitrum vaults are
denominated in USDC.

The proxies point to verified implementations named
``ERC7540NonCustodialTradingVaultUpgradeable``. Despite that name, the public
ABI uses Pallas-specific one-argument request and claim functions instead of
the standard ERC-7540 signatures. The generic synchronous ERC-4626 transaction
manager is therefore not exposed for these vaults.

The Arbitrum implementation is a newer build with different bytecode. It keeps
the ``managementFeeBps()``, ``performanceFeeBps()`` and ``share()`` getters
that this adapter relies on, so both chains share one adapter.

- `Basis Trading HIP-3 vault <https://hyperevmscan.io/address/0x9b3aa83BD833123437d4efa656E7121B7F317899>`__
- `Directional Volatility vault <https://hyperevmscan.io/address/0xa642188e1345AEe1809f6db5431464b079978c68>`__
- `Current Basis implementation <https://hyperevmscan.io/address/0xe324e4a5C9f8ea9Db2F957702d4Bb164DE3caF17>`__
- `Basis & Funding vault on Arbitrum <https://arbiscan.io/address/0xc1D4534BF9520C4A8383B6103CB35113cfdFA3c1>`__
- `Alpha Factor vault on Arbitrum <https://arbiscan.io/address/0x800d3d4094932D8A9357B311A364769668Ecf35C>`__
- `Basis & Funding implementation on Arbitrum <https://arbiscan.io/address/0x53d11d0bfe5eb274619f01b111bdbc93c2a2b88b#code>`__
"""

from decimal import Decimal

from eth_typing import HexAddress
from web3 import Web3
from web3.types import BlockIdentifier

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.pallas.constants import HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT, PALLAS_DIRECTIONAL_VOLATILITY_VAULT, PALLAS_VAULT_LINKS
from eth_defi.erc_4626.vault_protocol.pallas.tags import get_strategy_tags as get_pallas_strategy_tags
from eth_defi.types import Percent
from eth_defi.vault.base import normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.fee import HighWaterMark
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag

#: Pallas stores management and performance fees in basis points.
PALLAS_FEE_BPS_DENOMINATOR = 10_000

#: ABI-encoded integer return size.
ABI_WORD_SIZE = 32

#: Selector for ``managementFeeBps()`` from the verified Pallas implementation.
PALLAS_MANAGEMENT_FEE_SELECTOR = bytes(Web3.keccak(text="managementFeeBps()")[0:4])

#: Selector for ``performanceFeeBps()`` from the verified Pallas implementation.
PALLAS_PERFORMANCE_FEE_SELECTOR = bytes(Web3.keccak(text="performanceFeeBps()")[0:4])

#: Verified ERC-1967 implementation for each supported Pallas proxy.
PALLAS_MINIMUM_DEPOSIT_IMPLEMENTATIONS: dict[str, HexAddress] = {
    PALLAS_BASIS_TRADING_HIP_3_VAULT.lower(): HexAddress("0xe324e4a5c9f8ea9db2f957702d4bb164de3caf17"),
    PALLAS_DIRECTIONAL_VOLATILITY_VAULT.lower(): HexAddress("0x14fbcfd4279e326ada2a0c682e77e9d686bc310b"),
}


def fetch_pallas_fee(
    web3: Web3,
    vault_address: HexAddress | str,
    selector: bytes,
    block_identifier: BlockIdentifier,
) -> Percent:
    """Read one Pallas basis-point fee getter as a fractional percentage.

    The reviewed implementation exposes ordinary no-argument fee getters.
    Reading them with their canonical selectors keeps the adapter small while
    retaining block-pinned historical reads.

    - `Verified Basis implementation <https://hyperevmscan.io/address/0xe324e4a5C9f8ea9Db2F957702d4Bb164DE3caF17#code>`__

    :param web3:
        Connection to the vault's chain.
    :param vault_address:
        Pallas proxy address.
    :param selector:
        Four-byte selector for a no-argument fee getter.
    :param block_identifier:
        Block at which the fee is read.
    :return:
        Fee as a fraction, such as ``0.0145`` for 1.45%.
    :raise ValueError:
        If the return value is malformed or outside the basis-point range.
    """

    result = web3.eth.call(
        {
            "to": Web3.to_checksum_address(vault_address),
            "data": selector,
        },
        block_identifier=block_identifier,
    )
    if len(result) != ABI_WORD_SIZE:
        raise ValueError(f"Unexpected Pallas fee return size for {vault_address}: {len(result)} bytes")

    raw_fee = int.from_bytes(result)
    if raw_fee > PALLAS_FEE_BPS_DENOMINATOR:
        raise ValueError(f"Invalid Pallas fee for {vault_address}: {raw_fee} BPS")
    return raw_fee / PALLAS_FEE_BPS_DENOMINATOR


class PallasVault(ERC4626Vault):
    """Pallas trading vault with asynchronous settlement.

    Management and performance fees are configured independently for each
    vault. The contract accrues them by minting shares to the fee recipient;
    rebates that Pallas pays out of those fee shares are separate from these
    configured rates.

    ``_accrueFees()`` runs when the operator updates the share price or fulfils
    deposit and redemption requests. The management fee is an annual rate
    charged pro rata by the second over a 365-day year. The performance fee
    applies to the gain of the post-management-fee share price above the
    vault's single ``highWaterMark()``, which then moves up to that price.
    Neither fee is deducted from deposits or redemption payouts.

    - `Verified Basis & Funding implementation on Arbitrum <https://arbiscan.io/address/0x53d11d0bfe5eb274619f01b111bdbc93c2a2b88b#code>`__
    """

    #: All holders share one high-water mark per share, and fees are minted as shares.
    high_water_mark = HighWaterMark.vault_shared

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the configurable request floor for reviewed Pallas proxies.

        The verified `Basis implementation <https://hyperevmscan.io/address/0xe324e4a5c9f8ea9db2f957702d4bb164de3caf17#code>`__
        and `Directional implementation <https://hyperevmscan.io/address/0x14fbcfd4279e326ada2a0c682e77e9d686bc310b#code>`__
        both reject ``assets == 0`` and ``assets < minimumDeposit`` in
        ``requestDeposit(uint256)``. Their `Basis proxy <https://hyperevmscan.io/address/0x9b3aa83bd833123437d4efa656e7121b7f317899#code>`__
        and `Directional proxy <https://hyperevmscan.io/address/0xa642188e1345aee1809f6db5431464b079978c68#code>`__
        use ERC-1967 implementation slots. The getter is read at the requested
        block because an admin can change it with ``setMinimumDeposit()``.
        The same source transfers ``depositTokenAddress`` and returns it from
        ``asset()``, so the raw threshold is converted using that denomination.
        The implementation check leaves other deployments and future upgrades
        unknown. NFT admission, pending requests and the pause flag are
        separate acceptance checks.

        :param block_identifier: Common block for implementation, threshold
            and denomination reads.
        :return: Minimum in denomination-token units, or ``None`` outside the
            reviewed proxies and implementations or when the token relationship
            cannot be confirmed.
        """
        if self.chain_id != HYPERLIQUID_CHAIN_ID:
            return None

        expected_implementation = PALLAS_MINIMUM_DEPOSIT_IMPLEMENTATIONS.get(self.vault_address.lower())
        if expected_implementation is None:
            return None

        # Pin "latest" once so proxy identity and mutable settings describe one state.
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        implementation = fetch_eip1967_implementation(self.web3, self.address, block)
        if implementation != expected_implementation:
            return None

        functions = get_deployed_contract(self.web3, "pallas/ERC7540NonCustodialTradingVaultUpgradeable.json", self.address).functions
        raw_minimum = functions.minimumDeposit().call(block_identifier=block)
        deposit_token_address = functions.depositTokenAddress().call(block_identifier=block)
        asset_address = functions.asset().call(block_identifier=block)
        denomination = self.denomination_token

        if deposit_token_address.lower() != asset_address.lower():
            return None
        if denomination is None or denomination.address.lower() != deposit_token_address.lower():
            return None

        return denomination.convert_to_decimals(raw_minimum)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Read the vault's annual management fee from ``managementFeeBps()``.

        :param block_identifier:
            Block at which the fee is read.
        :return:
            Annual fee as a fraction.
        """
        return fetch_pallas_fee(self.web3, self.vault_address, PALLAS_MANAGEMENT_FEE_SELECTOR, block_identifier)

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Read the vault's profit fee from ``performanceFeeBps()``.

        :param block_identifier:
            Block at which the fee is read.
        :return:
            Performance fee as a fraction.
        """
        return fetch_pallas_fee(self.web3, self.vault_address, PALLAS_PERFORMANCE_FEE_SELECTOR, block_identifier)

    @property
    def description(self) -> str | None:
        """Return the researched strategy description for a reviewed vault.

        Pallas publishes no machine-readable vault descriptions, so the copy is
        maintained in :py:mod:`eth_defi.vault.handwritten_metadata`.

        :return: Normalised Markdown, or ``None`` for a vault without reviewed copy.
        """
        copy = get_handwritten_vault_metadata(self.chain_id, self.vault_address)
        return normalise_vault_description(copy.description) if copy else None

    @property
    def short_description(self) -> str | None:
        """Return the researched one-sentence summary for a reviewed vault.

        :return: Plain single-line summary, or ``None`` for a vault without reviewed copy.
        """
        copy = get_handwritten_vault_metadata(self.chain_id, self.vault_address)
        return normalise_vault_short_description(copy.short_description) if copy else None

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the reviewed strategy tags for this deployment.

        :return: A fresh set of tags, or ``None`` for a vault without a reviewed classification.
        """
        return get_pallas_strategy_tags(self.chain_id, self.vault_address)

    def get_link(self, referral: str | None = None) -> str:
        """Return the strategy-specific Pallas app page when the vault is reviewed.

        Pallas exposes separate pages for the reviewed strategies. Unknown
        future deployments fall back to the vault list.

        :param referral:
            Unused because Pallas' vault pages do not provide a documented
            referral query parameter.
        :return:
            Strategy page for a reviewed deployment, otherwise the Pallas app.
        """
        del referral
        return PALLAS_VAULT_LINKS.get(self.address.lower(), "https://app.pallas.fund/")
