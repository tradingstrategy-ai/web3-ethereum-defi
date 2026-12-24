"""Frax lending and staking vault support.

Frax is a decentralised finance protocol offering stablecoins (frxUSD),
liquid staking (frxETH/sfrxETH), and lending markets (Fraxlend).

- Homepage: https://frax.com/
- Documentation: https://docs.frax.finance/
- Fraxlend documentation: https://docs.frax.finance/fraxlend/fraxlend-overview
- Smart contracts: https://github.com/FraxFinance/fraxlend
- Example Fraxlend pair: https://etherscan.io/address/0xee847a804b67f4887c9e8fe559a2da4278defb52
- sFRAX: https://etherscan.io/address/0xa663b02cf0a4b149d2ad41910cb81e23e1c41c32
- sfrxUSD: https://etherscan.io/address/0xcf62f905562626cfcdd2261162a51fd02fc9c5b6
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.frax.constants import (
    FRAX_SFRAX_MINIMUM_DEPOSIT_VAULTS_BY_CHAIN,
    FRAX_STAKING_VAULT_METADATA_BY_CHAIN,
    FRAXLEND_FEE_PRECISION,
    FRAXLEND_MAX_PROTOCOL_FEE_RAW,
    FRAXLEND_MINIMUM_DEPOSIT_ZERO_VAULTS_BY_CHAIN,
    FRAXLEND_NOTES,
    FRAXLEND_SHORT_DESCRIPTION,
)
from eth_defi.types import Percent
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod
from eth_defi.vault.fee import VaultFeeMode

logger = logging.getLogger(__name__)

#: ``currentRateInfo()`` returns five ABI words in every reviewed Fraxlend version.
FRAXLEND_CURRENT_RATE_INFO_RETURN_SIZE = 32 * 5

#: Canonical selector for Fraxlend's packed interest-rate and fee state.
FRAXLEND_CURRENT_RATE_INFO_SELECTOR = Web3.keccak(text="currentRateInfo()")[0:4]


def fetch_fraxlend_protocol_fee(web3: Web3, vault_address: HexAddress | str, block_identifier: BlockIdentifier) -> Percent:
    """Read a Fraxlend pair's active share of borrower interest.

    Fraxlend stores the per-pair fee in the second ABI word returned by
    ``currentRateInfo()``. The timelock may change this value independently for
    each pair, so callers must not substitute a protocol-wide default.

    - https://github.com/FraxFinance/fraxlend/blob/main/src/contracts/FraxlendPairCore.sol
    - https://github.com/FraxFinance/fraxlend/blob/main/src/contracts/FraxlendPair.sol#L437-L451

    :param web3:
        Web3 connection for the pair's chain.
    :param vault_address:
        Fraxlend pair contract address.
    :param block_identifier:
        Block at which to read the active fee.
    :return:
        Protocol share of borrower interest as a fraction, such as ``0.09``.
    :raise ValueError:
        If the return data does not match the reviewed Fraxlend ABI or exceeds
        the contract's 50% maximum.
    """

    result = web3.eth.call(
        {
            "to": Web3.to_checksum_address(vault_address),
            "data": FRAXLEND_CURRENT_RATE_INFO_SELECTOR,
        },
        block_identifier=block_identifier,
    )
    if len(result) != FRAXLEND_CURRENT_RATE_INFO_RETURN_SIZE:
        raise ValueError(f"Unexpected currentRateInfo() return size for Fraxlend pair {vault_address}: {len(result)} bytes")

    raw_fee = int.from_bytes(result[32:64], byteorder="big")
    if raw_fee > FRAXLEND_MAX_PROTOCOL_FEE_RAW:
        raise ValueError(f"Fraxlend pair {vault_address} returned invalid protocol fee {raw_fee}")
    return raw_fee / FRAXLEND_FEE_PRECISION


class FraxVault(ERC4626Vault):
    """Shared base and legacy Fraxlend reader for Frax protocol vaults.

    Frax exposes multiple ERC-4626 product families with different economics.
    Concrete readers keep those differences explicit while sharing the Frax
    protocol classification. The Fraxlend fee defaults remain on this class for
    backwards compatibility with callers that instantiated ``FraxVault`` before
    the product-family split.

    Fraxlend is a lending protocol by Frax that allows users to lend assets and
    earn interest from borrowers. Each Fraxlend pair is an isolated lending
    market with its own ERC-4626 compatible vault for lenders.

    - Frax homepage: https://frax.com/
    - Frax documentation: https://docs.frax.com/
    - Fraxlend overview: https://docs.frax.finance/fraxlend/fraxlend-overview
    - Protocol fees: 10% of interest revenue goes to the Frax protocol
    - Smart contracts: https://github.com/FraxFinance/fraxlend
    - Audits: https://docs.frax.finance/other/audits
    """

    def has_custom_fees(self) -> bool:  # noqa: PLR6301
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> Percent:  # noqa: PLR6301, ARG002
        """Fraxlend has no management fee for lenders.

        Any per-pair protocol cut of interest revenue is exposed separately as
        the performance fee and is already internalised in the share price.
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> Percent:
        """Read this pair's active Fraxlend protocol fee.

        The timelock-controlled ``feeToProtocolRate`` is a per-pair share of
        borrower interest. It is internalised in the share price by minting fee
        shares and can vary between pairs and over time.

        :param block_identifier:
            Block at which to read the active fee.
        :return:
            Protocol share of borrower interest as a fraction.
        """

        return fetch_fraxlend_protocol_fee(self.web3, self.vault_address, block_identifier)

    def get_estimated_lock_up(self) -> datetime.timedelta | None:  # noqa: PLR6301
        """No lock-up for Fraxlend lenders.

        Lenders can withdraw at any time, subject to available liquidity.
        """
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:  # noqa: ARG002
        return f"https://app.frax.finance/fraxlend/pair/{self.vault_address}"


class FraxlendPairVault(FraxVault):
    """Concrete reader for a Fraxlend isolated lending pair.

    This explicit class distinguishes lending pairs from Frax staking vaults
    while inheriting the legacy Fraxlend behaviour from :class:`FraxVault`.
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report the minimum for the three reviewed Fraxlend lending pairs.

        The verified direct pairs on Ethereum `0x0601…0c6e
        <https://sourcify.dev/server/v2/contract/1/0x0601b72bef2b3f09e9f48b7d60a8d7d2d3800c6e?fields=sources>`__,
        `0xee84…fb52
        <https://sourcify.dev/server/v2/contract/1/0xee847a804b67f4887c9e8fe559a2da4278defb52?fields=sources>`__
        and on Arbitrum `0x9168…ef08
        <https://sourcify.dev/server/v2/contract/42161/0x9168ac3a83a31bd85c93f4429a84c05db2caef08?fields=sources>`__
        accept the lending asset and mint the floor-rounded fToken share
        amount, including zero. The deposit limit only caps capacity.

        :param block_identifier: Block to check for the vault deployment.
        :return: Zero for a reviewed deployed pair, otherwise ``None``.
        """
        reviewed_addresses = FRAXLEND_MINIMUM_DEPOSIT_ZERO_VAULTS_BY_CHAIN.get(self.chain_id, frozenset())
        if self.address.lower() not in reviewed_addresses:
            return None
        if not self.web3.eth.get_code(self.address, block_identifier=block_identifier):
            return None
        return Decimal(0)

    @property
    def short_description(self) -> str:
        """Return a concise explanation of the Fraxlend lender product.

        Fraxlend does not expose curated per-pair prose through an off-chain
        metadata API. The vault name already identifies the pair assets, while
        this family-level summary explains what the ERC-4626 share represents.

        :return:
            One-line description for vault listings.
        """

        return FRAXLEND_SHORT_DESCRIPTION

    def get_notes(self) -> str | None:
        """Return Fraxlend-specific lender mechanics and risk notes.

        Manual shared notes retain priority, following the same precedence as
        Lagoon and D2 adapters. Otherwise explain the isolated-market model,
        liquidity constraint and lender bad-debt exposure common to every
        Fraxlend pair.

        :return:
            Manual notes when configured, otherwise a Markdown Fraxlend note.
        """

        manual_notes = super().get_notes()
        if manual_notes:
            return manual_notes

        return FRAXLEND_NOTES


class FraxStakingVault(FraxVault):
    """Frax stablecoin staking vault.

    This reader covers the reviewed sFRAX and sfrxUSD deployments. Yield is
    distributed through the vault share price, with no explicit management,
    performance, deposit, withdrawal or lock-up fee in the reviewed contracts.

    - sFRAX documentation: https://docs.frax.finance/frax-v3-100-cr-and-more/sfrax
    - sfrxUSD documentation: https://docs.frax.com/protocol/assets/frxusd/sfrxusd
    - sfrxUSD staking fees: https://docs.frax.com/frxusd/stake-and-unstake-overview
    - Verified sFRAX contract: https://etherscan.io/address/0xa663b02cf0a4b149d2ad41910cb81e23e1c41c32#code
    - Verified sfrxUSD implementation: https://eth.blockscout.com/address/0xAad4A1D92053a62cE7a787641d8b4E5883e96700?tab=contract
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the one-share floor for the reviewed sFRAX vaults.

        The `legacy sFRAX
        <https://sourcify.dev/server/v2/contract/1/0x03cb4438d015b9646d666316b617a694410c216d?fields=sources>`__
        and `canonical sFRAX
        <https://sourcify.dev/server/v2/contract/1/0xa663b02cf0a4b149d2ad41910cb81e23e1c41c32?fields=sources>`__
        use Solmate ERC-4626, which rejects zero-share deposits. Their
        total-assets view accounts for the pending rewards distributed at the
        start of a deposit, so ``previewMint(1)`` gives the rounded-up FRAX
        amount for one raw share at that block.

        The reviewed `sfrxUSD implementation
        <https://sourcify.dev/server/v2/contract/1/0xaad4a1d92053a62ce7a787641d8b4e5883e96700?fields=sources>`__
        disables standard deposits and mints. The `published Ethereum route
        <https://docs.frax.com/frxusd/stake-and-unstake-quickstart-ethereum>`__
        uses a cross-chain quote and supplies no direct vault floor here.

        :param block_identifier: Block for deployment and share-rate reads.
        :return: Decimal FRAX, or ``None`` for an unresolved route or rate.
        """
        reviewed_addresses = FRAX_SFRAX_MINIMUM_DEPOSIT_VAULTS_BY_CHAIN.get(self.chain_id, frozenset())
        if self.address.lower() not in reviewed_addresses:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if not self.web3.eth.get_code(self.address, block_identifier=block):
            return None
        denomination = self.denomination_token
        if denomination is None:
            return None
        raw_minimum = self.vault_contract.functions.previewMint(1).call(block_identifier=block)
        return denomination.convert_to_decimals(raw_minimum) if raw_minimum else None

    @property
    def short_description(self) -> str:
        """Return the hardcoded product summary for this staking deployment.

        The reviewed contracts share a generic linear-reward implementation,
        so their product identity cannot be recovered reliably through ABI
        probes. Address-specific metadata distinguishes legacy sFRAX, current
        sFRAX and sfrxUSD.

        :return:
            One-line description for vault listings.
        """

        metadata = FRAX_STAKING_VAULT_METADATA_BY_CHAIN.get(self.chain_id, {}).get(HexAddress(self.address.lower()))
        if metadata:
            return metadata.short_description
        return "Stake a Frax stablecoin in an ERC-4626 vault to earn protocol-distributed yield."

    def get_notes(self) -> str | None:
        """Return address-specific Frax staking notes.

        Manual shared notes retain priority. The fallback copy is hardcoded
        because the staking ABI does not distinguish the Frax product or expose
        lifecycle and strategy descriptions.

        :return:
            Manual notes when configured, otherwise a Markdown staking note.
        """

        manual_notes = super().get_notes()
        if manual_notes:
            return manual_notes

        metadata = FRAX_STAKING_VAULT_METADATA_BY_CHAIN.get(self.chain_id, {}).get(HexAddress(self.address.lower()))
        if metadata:
            return metadata.notes
        return "Frax stablecoin staking vault. Yield is distributed through an increasing ERC-4626 share price, with no explicit vault fee or time lock in the reviewed contract."

    def get_management_fee(self, block_identifier: BlockIdentifier) -> Percent:  # noqa: PLR6301, ARG002
        """Return the explicit annual management fee.

        The reviewed staking vault contracts do not charge a management fee.

        :param block_identifier:
            Block used for the fee lookup. The fee is static.
        :return:
            Zero percent.
        """

        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> Percent | None:  # noqa: PLR6301, ARG002
        """Return the explicit performance fee.

        Frax distributes protocol yield into these vaults without an on-chain
        performance fee charged to vault shareholders.

        :param block_identifier:
            Block used for the fee lookup. The fee is static.
        :return:
            Zero percent.
        """

        return 0.0

    def get_fee_mode(self) -> VaultFeeMode:  # noqa: PLR6301
        """Return the staking-vault fee accounting mode.

        Frax protocol-level fee metadata describes Fraxlend. Override it for
        staking vaults so both product families can share the protocol name.

        :return:
            Feeless vault accounting.
        """

        return VaultFeeMode.feeless

    def get_estimated_lock_up(self) -> datetime.timedelta | None:  # noqa: PLR6301
        """Return the staking lock-up period.

        sFRAX and sfrxUSD shares can be redeemed without a time lock.

        :return:
            Zero-day lock-up.
        """

        return datetime.timedelta(days=0)

    def get_link(self, referral: str | None = None) -> str:  # noqa: PLR6301, ARG002
        """Return the Frax earn page for stablecoin staking.

        :param referral:
            Optional referral identifier. Frax does not expose one here.
        :return:
            Frax earn page URL.
        """

        return "https://frax.com/earn"
