"""Shared interfaces for reading vault state and managing investor flows.

:class:`VaultSpec` identifies a deployment by chain and address.
:class:`VaultBase` is the point at which scanners and traders obtain the
protocol-specific reader or deposit manager. A scanner can price a vault
whose adapter has no executable investor route. Asset managers also use the
adapter to inspect the vault's portfolio and its underlying trading universe.

.. code-block:: text

    VaultSpec -> protocol adapter (VaultBase)
                     |
                     +-- historical reader -> prices, assets and supply
                     +-- metadata          -> limits, fees and capabilities
                     +-- deposit manager   -> investor requests and settlement

:class:`RawVaultPriceRow` describes the raw scanner Parquet row.
:class:`~eth_defi.research.wrangle_vault_prices.CleanedVaultPriceRow`
describes its enriched counterpart. Investor execution and fork settlement
use the contracts in :mod:`eth_defi.vault.deposit_redeem`.
"""

import dataclasses
import datetime
import enum
import logging
import os
import pathlib
import re
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from functools import cached_property
from typing import TYPE_CHECKING, Any, ClassVar, Iterable, Tuple, TypedDict

from eth_typing import BlockIdentifier, BlockNumber, HexAddress
from web3 import Web3

from eth_defi.event_reader.multicall_batcher import BatchCallState, EncodedCall, EncodedCallResult
from eth_defi.solana import SOLANA_CHAIN_ID, is_solana_vault_address, make_solana_vault_address
from eth_defi.token import DEFAULT_TOKEN_CACHE, TokenAddress, TokenDetails, fetch_erc20_details
from eth_defi.types import Percent
from eth_defi.utils import is_good_multichain_address
from eth_defi.vault.deposit_redeem import VaultDepositManager, VaultDepositManagerCapability
from eth_defi.vault.lower_case_dict import LowercaseDict
from eth_defi.vault.price_source import PriceSource
from eth_defi.vault.publication_state import publish_verified_parquet
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.version_info import stamp_parquet_schema_metadata

from .fee import FeeData, HighWaterMark, VaultFeeMode, get_vault_fee_mode
from .flag import VaultFlag, get_notes, get_vault_special_flags
from .risk import VaultTechnicalRisk, get_vault_risk

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    import pandas as pd
    import pyarrow

    from eth_defi.vault.withdrawal_capacity import WithdrawalCapacityLimit


def vault_price_parquet_options(schema: "pyarrow.Schema", compression: str = "zstd") -> dict[str, Any]:
    """Choose lossless Parquet encodings for hourly vault price files.

    Nearby timestamps and block numbers compress well as deltas. Splitting
    the bytes of wide floating-point columns preserves every bit. Keep
    dictionary encoding for fields that do not use a specialised encoding.

    :param schema: Final Arrow schema, including any legacy fields.
    :param compression: Caller-selected Parquet codec.
    :return: Keyword arguments for the PyArrow writer.
    """
    if compression.lower() != "zstd":
        return {"compression": compression}

    import pyarrow as pa  # noqa: PLC0415 - PyArrow is an optional dependency.

    delta_columns = {"block_number", "timestamp", "written_at", "permission_observed_at", "capacity_observed_at", "perp_metrics_observed_at"}
    split_columns = {"share_price", "raw_share_price", "returns_1h", "total_assets", "total_supply", "account_pnl"}
    encodings = {}
    for column in schema:
        if column.name in delta_columns:
            if pa.types.is_timestamp(column.type) or column.type in {pa.int32(), pa.uint32(), pa.int64(), pa.uint64()}:
                encodings[column.name] = "DELTA_BINARY_PACKED"
        elif column.name in split_columns:
            if column.type in {pa.float32(), pa.float64()}:
                encodings[column.name] = "BYTE_STREAM_SPLIT"
        elif column.name == "permission_observation_id":
            if column.type in {pa.string(), pa.large_string()}:
                encodings[column.name] = "DELTA_BYTE_ARRAY"
        else:
            continue
        if column.name not in encodings and not pa.types.is_null(column.type):
            logger.warning("Using ordinary Parquet encoding for vault price column %s with type %s", column.name, column.type)

    return {
        "compression": compression,
        "compression_level": 9,
        "use_dictionary": [column.name for column in schema if column.name not in encodings and not pa.types.is_boolean(column.type)],
        "column_encoding": encodings,
    }


BlockRange = Tuple[BlockNumber, BlockNumber]

#: Estimated USD TVL required to enter live price-row freshness monitoring.
MIN_MEANINGFUL_TVL_USD = Decimal(1_500)

#: A qualified vault leaves freshness monitoring below this estimated USD TVL.
MIN_MEANINGFUL_TVL_EXIT_USD = Decimal(1_000)

#: Maximum age of a real source observation at a successful live scan.
MAX_VAULT_PRICE_ROW_AGE = datetime.timedelta(days=14)

#: Retain an unchanged real observation once the preceding row is seven days old.
VAULT_PRICE_REFRESH_INTERVAL = datetime.timedelta(days=7)


def normalise_vault_description(text: str | None) -> str | None:
    r"""Return a vault description as tidy Markdown.

    The website renders the full description ("About the vault") as Markdown,
    so paragraph breaks, headings, bold text and inline links are preserved.
    Offchain metadata may contain Windows or old Mac line endings, literal
    ``\n`` and ``\r`` escapes, ragged whitespace or runs of blank lines.
    Convert line endings and literal escapes to real newlines, collapse spaces
    and tabs within each line, and reduce consecutive blank lines to a single
    paragraph break. Other escapes, punctuation and links are left unchanged.
    Leading indentation is not preserved, so nested lists and indented code
    blocks are flattened to their first level.

    See ``docs/README-vault-description-formatting.md`` for the field rules.

    :param text:
        Full vault description, or ``None`` when unavailable.
    :return:
        Normalised Markdown description, preserving ``None`` and empty strings.
    """
    if text is None:
        return None
    text = text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\r", "\n")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def flatten_vault_text(text: str | None) -> str | None:
    r"""Return vault text as a single line.

    Replace actual line breaks and literal ``\n`` / ``\r`` escapes with spaces
    and collapse whitespace. Used for summaries, which listings and tables
    display verbatim, and to compare texts regardless of paragraph breaks.

    :param text:
        Optional text to flatten.
    :return:
        Single-line text, preserving ``None`` and empty strings.
    """
    if text is None:
        return None
    return " ".join(text.replace("\\r", " ").replace("\\n", " ").split())


def normalise_vault_short_description(text: str | None) -> str | None:
    """Return only the first sentence of a single-line vault summary.

    Protocol APIs sometimes supply several sentences in their summary field,
    or copy the full description into it. Flatten source line breaks before
    finding the first sentence ending in a full stop, question mark or
    exclamation mark followed by whitespace. Decimal points and dots within
    URLs and dotted abbreviations such as ``U.S.`` and ``J.P.`` do not end
    sentences. Text without a sentence boundary is retained.

    :param text:
        Protocol summary or full description being copied into a summary.
    :return:
        First sentence with its punctuation, preserving ``None`` and empty strings.
    """
    text = flatten_vault_text(text)
    if not text:
        return text
    boundary = re.search(r"(?<!\b[A-Za-z]\.[A-Za-z]\.)(?<=[.!?])\s+", text)
    return text[: boundary.start()] if boundary else text


def is_meaningful_usd_tvl(current: Decimal | None, highest: Decimal | None) -> bool:
    """Check live price-row eligibility with $1,500 entry and $1,000 exit.

    Both values must already be converted to estimated USD using the vault
    reader's exchange rate. A vault that once reached the entry limit remains
    eligible while its latest TVL is at least the exit limit.

    :param current:
        Latest estimated USD TVL, or ``None`` when unavailable.
    :param highest:
        Highest previously observed estimated USD TVL, or ``None``.
    :return:
        Whether the vault meets the live freshness TVL limits.
    """
    return current is not None and (current >= MIN_MEANINGFUL_TVL_USD or (current >= MIN_MEANINGFUL_TVL_EXIT_USD and highest is not None and highest >= MIN_MEANINGFUL_TVL_USD))


#: Minimum relative share-price movement retained by historical scans.
#:
#: Ten basis points reduces repeated rows; cumulative movement is retained once
#: it exceeds the threshold relative to the last written observation.
DEFAULT_HISTORICAL_SHARE_PRICE_CHANGE_THRESHOLD: Percent = 0.001


def is_relative_change_within_threshold(
    current: Decimal | float | None,
    previous: Decimal | float | None,
    threshold: Percent = DEFAULT_HISTORICAL_SHARE_PRICE_CHANGE_THRESHOLD,
) -> bool:
    """Return whether two optional values differ by at most a relative threshold.

    Zero and missing values cannot be compared relatively and therefore match
    only when they are exactly equal. Historical readers use this helper to
    share one change-filtering rule across ERC-4626 and share-price-equivalent
    products.

    :param current:
        Newly observed value.
    :param previous:
        Previously retained value.
    :param threshold:
        Maximum absolute relative difference considered unchanged.
    :return:
        ``True`` when the observation remains inside the threshold.
    """

    if threshold < 0:
        raise ValueError(f"Relative change threshold must be non-negative, got {threshold}")
    if current is None or previous is None or current == 0 or previous == 0:
        return current == previous
    return abs((previous - current) / current) <= threshold


#: Deposit closed reason constants
DEPOSIT_CLOSED_EPOCH_WINDOW = "Epoch deposit window closed"
DEPOSIT_CLOSED_FUNDING_PHASE = "Funding phase closed"
DEPOSIT_CLOSED_BY_ADMIN = "Deposits closed by vault admin"
DEPOSIT_CLOSED_CAP_REACHED = "Max deposit cap reached"
DEPOSIT_CLOSED_UTILISATION = "Vault utilisation too high"
DEPOSIT_CLOSED_PAUSED = "Vault paused by admin"
DEPOSIT_CLOSED_FUNCTION_DISABLED = "Deposit function disabled by vault upgrade"

#: Redemption closed reason constants
REDEMPTION_CLOSED_EPOCH_WINDOW = "Epoch redemption window closed"
REDEMPTION_CLOSED_FUNDS_CUSTODIED = "Funds custodied or epoch in progress"
REDEMPTION_CLOSED_BY_ADMIN = "Redemptions closed by vault admin"
REDEMPTION_CLOSED_INSUFFICIENT_LIQUIDITY = "Insufficient liquidity for redemption"
REDEMPTION_CLOSED_PAUSED = "Vault paused by admin"


class WithdrawalDelayType(enum.StrEnum):
    """Classify how a valid withdrawal request becomes redeemable.

    This enum is exported as the ``withdrawal_delay_type`` string in public
    lifetime metrics. It describes only the protocol's normal withdrawal
    timing rule, not current liquidity, a pause, or keeper execution.

    ``instant`` applies when the protocol has no request, cooldown or epoch
    gate; a direct ERC-4626 redemption is possible subject to liquidity.
    Examples include `Aave <https://app.aave.com/markets/>`__ and
    `Yearn V3 <https://yearn.fi/vaults>`__.

    ``delay`` applies when a request follows a cooldown or asynchronous
    settlement lifecycle. Examples include `Gains gUSDC <https://gains.trade/vaults/gUSDC>`__
    and Upshift's `NEMO USDC Yield <https://app.upshift.finance/pools/1/0x955256B31097dDf47a9E47A95aDfDFB4460D8522>`__.

    ``epoch`` applies when withdrawal availability is determined by a
    protocol-defined epoch window. An example is D2's `Texas Hedge strategy
    vault <https://d2.finance/strategies/0x208f63a7f60c319597c05fa5ec67fde41839bad6>`__.
    """

    #: Immediate redemption without a protocol cooldown or epoch gate.
    #: Aave and Yearn V3 are examples.
    instant = "instant"

    #: A request follows a fixed delay or asynchronous settlement lifecycle.
    #: Gains gUSDC and Upshift NEMO USDC Yield are examples.
    delay = "delay"

    #: A request can be completed only in a protocol-defined epoch window.
    #: D2 Texas Hedge is an example.
    epoch = "epoch"


@dataclass(frozen=True, slots=True)
class RedemptionRequestObservation:
    """Observe whether a vault accepts new redemption requests at a block.

    The scanner exports this evidence independently of owner balances,
    outstanding tickets and immediate withdrawal capacity.
    """

    #: Block used for all reads making up this observation.
    block_number: int
    #: Naive UTC block timestamp.
    observed_at: datetime.datetime
    #: True when open, false when closed, or None when unreadable.
    request_open: bool | None
    #: Public explanation for a known closure.
    closed_reason: str | None = None
    #: Estimated next opening, in naive UTC.
    next_open: datetime.datetime | None = None
    #: Configured nominal epoch duration, in seconds.
    nominal_epoch_seconds: int | None = None
    #: Nominal minimum and maximum unlock distance in epochs.
    unlock_epochs: tuple[int, int] | None = None

    def export(self) -> dict[str, object]:
        """Return the JSON-ready request evidence for :py:func:`create_vault_scan_record`."""

        status = "unknown" if self.request_open is None else "open" if self.request_open else "closed"
        result = {
            "status": status,
            "block_number": self.block_number,
            "observed_at": self.observed_at.isoformat() + "Z",
        }
        if self.unlock_epochs is not None:
            result.update(
                nominal_epoch_seconds=self.nominal_epoch_seconds,
                unlock_epochs_min=self.unlock_epochs[0],
                unlock_epochs_max=self.unlock_epochs[1],
            )
        return result


@dataclass(frozen=True, slots=True)
class WithdrawalPeriod:
    """Protocol withdrawal timing bounds exported by the vault scanner.

    ``min_period`` and ``max_period`` describe the wait from a valid withdrawal
    request to redemption availability when the protocol's smart contracts
    enforce a timing rule. These binding values exclude liquidity shortages,
    paused contracts, and other exceptional operating conditions. They are
    serialised as seconds in the public lifetime-metrics JSON export.

    ``estimated_settlement`` is deliberately separate. It is a non-binding
    offchain operating estimate for backtesting, such as how often a curator
    normally performs a request-batch settlement or the expected duration of a
    liquidity-dependent redemption. It must not be used to decide whether a
    withdrawal is claimable or promised to settle by a particular time.
    """

    #: Shortest contract-enforced wait before a withdrawal can become available.
    #: ``None`` when the protocol has no binding timing bound.
    min_period: datetime.timedelta | None

    #: Longest contract-enforced wait, including any protocol scheduling window.
    #: ``None`` when the protocol has no binding timing bound.
    max_period: datetime.timedelta | None

    #: Whether the availability rule is a time delay or epoch window.
    delay_type: WithdrawalDelayType

    #: Non-binding offchain estimate of a settlement cycle or redemption wait.
    #: Used exclusively for backtesting; it never replaces a binding
    #: smart-contract withdrawal period and settlement may not occur at all.
    estimated_settlement: datetime.timedelta | None = None


#: Withdrawal metadata for adapters whose documented ERC-4626 redemption path
#: has no request, cooldown, or epoch timing gate. It is a timing declaration,
#: not a liquidity guarantee: callers must still check liquidity, permissions,
#: pause state, and transaction preflight before attempting redemption.
#:
#: An adapter must return this value explicitly. A zero
#: :meth:`VaultBase.get_estimated_lock_up` alone is not sufficient evidence:
#: it can describe a different lifecycle, such as an unlocked asynchronous
#: redemption queue.
INSTANT_WITHDRAWAL_PERIOD = WithdrawalPeriod(
    min_period=datetime.timedelta(0),
    max_period=datetime.timedelta(0),
    delay_type=WithdrawalDelayType.instant,
)


class ParquetVerificationError(Exception):
    """Raised when a parquet file fails post-write verification.

    This is a hard failure — the operator must investigate and restore
    from backup.  Never catch and swallow this exception.
    """


@dataclasses.dataclass(slots=True, frozen=True)
class ParquetVerificationResult:
    """Result of verifying a parquet file after writing.

    Returned by :py:func:`verify_parquet_file` on success.
    """

    #: Path to the verified file.
    path: pathlib.Path

    #: Number of rows read back from the file metadata.
    row_count: int

    #: Number of columns in the file schema.
    column_count: int

    #: File size in bytes on disk.
    file_size: int

    #: Column names found in the file schema.
    column_names: list[str]


def verify_parquet_file(
    path: pathlib.Path | str,
    expected_rows: int | None = None,
    expected_schema: "pyarrow.Schema | None" = None,
    required_columns: list[str] | None = None,
) -> ParquetVerificationResult:
    """Read back a parquet file after writing and verify its integrity.

    Performs a metadata read-back (not a full table load) to check:

    1. The file can be opened and its metadata read without errors
    2. Row count matches ``expected_rows`` if provided
    3. All columns in ``expected_schema`` are present with correct types
       (extra columns are permitted — e.g. native protocol columns)
    4. All ``required_columns`` are present

    Uses ``pq.read_metadata()`` and ``pq.read_schema()`` instead of
    ``pq.read_table()`` to avoid loading the full dataset into memory.

    This function should be called on a **temp file before the atomic
    replace** so that the previous good file is preserved when
    verification fails.

    :param path:
        Path to the parquet file to verify.
    :param expected_rows:
        If set, assert the file contains exactly this many rows.
    :param expected_schema:
        If set, verify that all columns in this schema are present with
        the correct types.  Extra columns are permitted.
    :param required_columns:
        If set, verify these column names are present.
    :return:
        Verification result with metadata about the file.
    :raises ParquetVerificationError:
        If any verification check fails or the file cannot be read.
    """
    import pyarrow.parquet as pq

    path = pathlib.Path(path)

    # 1. Read metadata — catches truncation and footer corruption
    try:
        metadata = pq.read_metadata(path)
        schema = pq.read_schema(path)
    except Exception as e:
        raise ParquetVerificationError(f"Cannot read parquet file {path}: {e}") from e

    row_count = metadata.num_rows
    column_names = schema.names
    file_size = path.stat().st_size

    # 2. Verify row count
    if expected_rows is not None and row_count != expected_rows:
        raise ParquetVerificationError(f"Row count mismatch in {path}: expected {expected_rows:,}, got {row_count:,}")

    # 3. Verify schema fields (extra columns allowed)
    if expected_schema is not None:
        schema_by_name = {f.name: f for f in schema}
        for field in expected_schema:
            actual = schema_by_name.get(field.name)
            if actual is None:
                raise ParquetVerificationError(f"Missing column '{field.name}' in {path}. Expected schema has {len(expected_schema)} fields, file has columns: {column_names}")
            if actual.type != field.type:
                raise ParquetVerificationError(f"Type mismatch for column '{field.name}' in {path}: expected {field.type}, got {actual.type}")

    # 4. Verify required columns
    if required_columns is not None:
        missing = set(required_columns) - set(column_names)
        if missing:
            raise ParquetVerificationError(f"Missing required columns in {path}: {sorted(missing)}. File has columns: {column_names}")

    logger.info(
        "Parquet verification passed for %s: %d rows, %d columns, %d bytes",
        path,
        row_count,
        len(column_names),
        file_size,
    )

    return ParquetVerificationResult(
        path=path,
        row_count=row_count,
        column_count=len(column_names),
        file_size=file_size,
        column_names=column_names,
    )


@dataclass(slots=True)
class VaultSpec:
    """Unique id for a vault.

    - Each vault can be identified by smart contract address by one of the contracts,
      related to its deployment. Usually this contract is vault contract itself.

    - We need both chain and address to specify vault we mean.
    - Native Solana base58 accounts resolve to reversible storage keys under
      :py:data:`eth_defi.solana.SOLANA_CHAIN_ID` without folding their text case.
    """

    #: EVM chain ID or reserved native dataset ID (Solana mainnet is 9992).
    chain_id: int

    #: Primary vault address or provider-neutral native identity.
    #:
    #: EVM/platform keys are lowercased. Raw Solana base58 input is decoded
    #: first, retaining its case-sensitive bytes in a reversible storage key.
    vault_address: HexAddress | str

    def __post_init__(self) -> None:
        """Canonicalise a chain-scoped identity without folding base58 account text.

        Raw and encoded Solana identities resolve to the same existing storage
        key, preserving hash/database lookups and collected price history.
        Solana identities cannot be paired with an EVM chain ID.

        :return: ``None`` after validating and canonicalising the identity.
        """
        assert isinstance(self.chain_id, int)
        assert isinstance(self.vault_address, str), f"Expected str, got {self.vault_address}"
        assert is_good_multichain_address(self.vault_address, self.chain_id), f"Unsupported vault address for chain {self.chain_id}: {self.vault_address}"
        # TODO: Get rid of old codepaths so we can make this dataclass frozen
        if self.chain_id == SOLANA_CHAIN_ID and not is_solana_vault_address(self.vault_address):
            self.vault_address = make_solana_vault_address(self.vault_address)
        else:
            self.vault_address = self.vault_address.lower()

    def __hash__(self):
        return hash((self.chain_id, self.vault_address))

    def __eq__(self, other):
        if not isinstance(other, VaultSpec):
            return False
        return self.chain_id == other.chain_id and self.vault_address == other.vault_address

    def as_string_id(self) -> str:
        return f"{self.chain_id}-{self.vault_address}"

    @staticmethod
    def parse_string(spec: str, separator="auto") -> "VaultSpec":
        """Parse vault spec from a string.

        :param spec:
            String in the format of "chain_id,address" or "chain_id-address"

        :param separator:
            Either "auto" or "-" or ","

        :return:
            :py:class:`VaultSpec` instance
        """

        if separator == "auto":
            if "-" in spec:
                separator = "-"
            elif "," in spec:
                separator = ","
            else:
                raise ValueError(f"Cannot parse vault spec from string: {spec}. No separator found.")

        try:
            # Split chain_id from address.
            # Use split(separator, 1) to get chain_id as the first token,
            # leaving the rest (which may contain separators) as the address.
            # For negative chain IDs (e.g. "-1-0xabc..."), the first part
            # will be empty after split, so we recombine.
            parts = spec.split(separator, 1)
            if len(parts) != 2:
                raise ValueError(f"Expected at least one separator '{separator}' in spec: {spec}")
            chain_id_str = parts[0].strip()
            address = parts[1].strip()
            # Handle negative chain IDs: if chain_id_str is empty or not a valid int,
            # the address part starts with the negative sign
            if chain_id_str == "" or (not chain_id_str.lstrip("-").isdigit()):
                # Negative chain ID: e.g. spec="-1-0xabc" splits to ["", "1-0xabc"]
                # Re-split the remainder to get the actual chain_id and address
                rest_parts = address.split(separator, 1)
                if len(rest_parts) != 2:
                    raise ValueError(f"Cannot parse negative chain ID from spec: {spec}")
                chain_id_str = f"-{rest_parts[0].strip()}"
                address = rest_parts[1].strip()
            return VaultSpec(chain_id=int(chain_id_str), vault_address=address)
        except Exception as e:
            raise ValueError(f"Cannot parse vault spec from string: {spec}") from e


class VaultInfo(TypedDict):
    """Vault-protocol specific intormation about the vault.

    - A dictionary of data we gathered about the vault deployment,
      like various smart contracts associated with the vault

    - Not standardised yet
    """


@dataclass
class TradingUniverse:
    """Describe assets vault can manage.

    - Because of brainrotten and awful ERC-20 token standard, the vault does not know what tokens it owns
      and this needs to be specific offchain
    """

    spot_token_addresses: set[TokenAddress]


@dataclass
class VaultPortfolio:
    """Track assets and balances in a vault.

    - Offchain method to track what assets a vault contains

    - Takes :py:class:`TradingUniverse` as an input and resolves all relevant balances the vault holds for this trading universe

    - Because of brainrotten and awful ERC-20 token standard, the vault does not know what tokens it owns
      and this needs to be specific offchain

    - See :py:meth:`VaultBase.fetch_portfolio`
    """

    #: List of tokens and their amounts
    #:
    #: Addresses not checksummed
    #:
    spot_erc20: LowercaseDict

    #: For route finding, which DEX tokens should use.
    #:
    #: Token address -> DEX id string mapping
    dex_hints: dict[HexAddress, list[str]] = field(default_factory=dict)

    def __post_init__(self):
        assert isinstance(self.spot_erc20, LowercaseDict), f"Got: {type(self.spot_erc20)}"

        for token, value in self.spot_erc20.items():
            assert type(token) == str
            assert isinstance(value, Decimal)

    @property
    def tokens(self) -> set[HexAddress]:
        """Get list of tokens held in this portfolio"""
        return set(self.spot_erc20.keys())

    def is_spot_only(self) -> bool:
        """Do we have only ERC-20 hold positions in this portfolio"""
        return True  # Other positiosn not supported yet

    def get_position_count(self):
        return len(self.spot_erc20)

    def get_raw_spot_balances(self, web3: Web3) -> LowercaseDict:
        """Convert spot balances to raw token balances"""
        chain_id = web3.eth.chain_id
        return LowercaseDict(**{addr: fetch_erc20_details(web3, addr, chain_id=chain_id).convert_to_raw(value) for addr, value in self.spot_erc20.items()})


_nan = float("nan")


class RawVaultPriceRow(TypedDict, total=False):
    """Schema for a single row in the uncleaned vault price parquet file.

    This is the format produced by :py:meth:`VaultHistoricalRead.export` and written
    to ``vault-prices-1h.parquet`` by the historical scanner
    (:py:func:`~eth_defi.vault.historical.scan_historical_prices_to_parquet`).

    The canonical columns are defined by :py:meth:`VaultHistoricalRead.to_pyarrow_schema`.
    Native protocol merges (Hyperliquid, GRVT, Lighter, Hibachi, ApeX) may add extra columns
    (e.g. ``account_pnl``, ``leader_fraction``) that are preserved across schema migrations
    but are not part of this TypedDict.

    See :py:class:`CleanedVaultPriceRow` in
    :py:mod:`eth_defi.research.wrangle_vault_prices` for the enriched schema
    produced by the cleaning pipeline.

    Routine live scans aim to retain a genuine observation before its source
    timestamp is 14 days old for a vault with verified USD TVL of at least
    $1,500. A previously qualified vault remains covered down to $1,000.
    This applies to successfully observed vaults; failed source reads are
    reported as overdue rather than represented by copied rows. Historical
    backfills retain the existing change-based sampling behaviour.
    """

    #: EVM chain id (e.g. ``1`` for Ethereum, ``8453`` for Base).
    #:
    #: Native (non-EVM) protocols use synthetic in-house chain ids:
    #:
    #: - ``9999`` — Hypercore (native Hyperliquid vaults),
    #:   see :py:data:`~eth_defi.hyperliquid.constants.HYPERCORE_CHAIN_ID`
    #: - ``9998`` — Lighter DEX pools,
    #:   see :py:data:`~eth_defi.lighter.constants.LIGHTER_CHAIN_ID`
    #: - ``9997`` — Hibachi native vaults,
    #:   see :py:data:`~eth_defi.hibachi.constants.HIBACHI_CHAIN_ID`
    #: - ``9995`` — ApeX native vaults,
    #:   see :py:data:`~eth_defi.apex.constants.APEX_CHAIN_ID`
    #: - ``9993`` — Derive v3 native vaults,
    #:   see :py:data:`~eth_defi.derive.v3_constants.DERIVE_V3_CHAIN_ID`
    #: - ``325`` — GRVT (Gravity Markets),
    #:   see :py:data:`~eth_defi.grvt.constants.GRVT_CHAIN_ID`
    #:
    #: The full mapping lives in :py:data:`~eth_defi.chain.CHAIN_NAMES`.
    chain: int

    #: Vault contract address, lowercase.
    #:
    #: Address formats vary by protocol:
    #:
    #: - EVM vaults: ``0x``-prefixed hex (e.g. ``"0xabcd..."``)
    #: - Hypercore: ``0x``-prefixed hex (Hyperliquid vault addresses)
    #: - GRVT: platform-specific id (e.g. ``"vlt:xxx"``)
    #: - Lighter: synthetic id (e.g. ``"lighter-pool-281474976710654"``)
    #: - Hibachi: synthetic id (e.g. ``"hibachi-vault-2"``)
    #: - ApeX: synthetic id (e.g. ``"apex-vault-2044287989957394432"``)
    #:
    #: See :py:func:`~eth_defi.utils.is_good_multichain_address` for
    #: the validation function that accepts all these formats.
    address: str

    #: Block number of the onchain read. Native protocols may use a synthetic
    #: sequence number or a placeholder. ApeX writes zero for every price.
    block_number: int

    #: Naive UTC observation time, stored to milliseconds and used for freshness.
    #:
    #: EVM reads use ``(chain, address, block_number)`` as their key. Distinct
    #: blocks can share a timestamp for the same vault. Preserve both observations.
    #:
    #: Within the ApeX partition, the key is the lower-case vault address and
    #: stored millisecond. A source observation at ``12:00:00.999500`` replays
    #: onto ``12:00:00.999``. A match between fresh and stored inputs is a
    #: correction. Repeated keys within either input make the merge ambiguous.
    timestamp: "pd.Timestamp"

    #: Optional original NAV publication time, distinct from the chain read.
    nav_timestamp: "pd.Timestamp | None"

    #: Share price in denomination token units.
    #:
    #: For ERC-4626 vaults this is read directly from the contract
    #: (``convertToAssets(1e decimals)``).
    #: GRVT, Lighter, and Hibachi provide native share prices from their
    #: respective APIs.
    #: Hypercore (native Hyperliquid vaults) does not expose a share price;
    #: it is **internally calculated** as ``total_assets / total_supply``
    #: from reconstructed equity curves and deposit/withdrawal histories.
    #: See :py:mod:`eth_defi.hyperliquid.combined_analysis` for the
    #: Hypercore share price derivation.
    share_price: float

    #: Total assets under management (TVL) in denomination token units.
    #: Eligibility for the 14-day live row limit uses the reader state's
    #: existing denomination-to-USD estimate; this field is not USD for
    #: ETH/BTC-denominated EVM vaults. Native vaults use USD accounting.
    total_assets: float

    #: Total supply of vault share tokens.
    total_supply: float

    #: Performance fee at time of read (e.g. 0.20 = 20%). NaN if unknown.
    performance_fee: float

    #: Management fee at time of read (e.g. 0.02 = 2%). NaN if unknown.
    management_fee: float

    #: Comma-separated RPC error messages, or empty string if no errors.
    #:
    #: Example values: ``"total_supply call failed"``,
    #: ``"total_assets zero: 0"``, ``"total_supply call missing"``.
    errors: str

    #: Dynamic poll frequency used when taking this sample.
    #: Empty string if not set.
    #:
    #: Example values: ``"large_tvl"``, ``"small_tvl"``, ``"tiny_tvl"``,
    #: ``"peaked"``, ``"faded"``, ``"first_read"``, ``"unverified_tvl"``
    #: and ``"contextual"``. Unknown TVL polls hourly without certifying USD value.
    #: Peaked and faded vaults poll weekly; otherwise estimated USD TVL
    #: of at least $10,000 polls hourly, $1,000-$10,000 daily, and tiny
    #: vaults weekly after their initial two-week daily period.
    vault_poll_frequency: str

    #: Maximum deposit amount allowed (ERC-4626 ``maxDeposit``),
    #: in denomination token units. NaN if unknown.
    #: ERC-4626 vaults only.
    max_deposit: float

    #: Maximum redeem amount allowed (ERC-4626 ``maxRedeem``),
    #: in share token units. NaN if unknown.
    #: ERC-4626 vaults only.
    max_redeem: float

    #: Whether deposits were open: ``"true"``, ``"false"``, or ``""`` (unknown).
    #: Stored as string for legacy reasons; see ``deposit_closed_reason`` in
    #: :py:class:`~eth_defi.research.wrangle_vault_prices.CleanedVaultPriceRow`.
    #: ERC-4626 vaults only.
    deposits_open: str

    #: Whether redemptions were open: ``"true"``, ``"false"``, or ``""`` (unknown).
    #: ERC-4626 vaults only.
    redemption_open: str

    #: Whether the vault was actively trading: ``"true"``, ``"false"``, or ``""`` (unknown).
    #: Currently only supported for D2 Finance vaults.
    trading: str

    #: Available liquidity for immediate withdrawal in denomination token units.
    #: Lending protocol vaults only (IPOR, Euler, Morpho, Gearbox, etc.). NaN otherwise.
    available_liquidity: float

    #: Utilisation ratio (0.0–1.0) for lending vaults. NaN if not applicable.
    #: Lending protocol vaults only.
    #:
    #: .. warning::
    #:
    #:    This metric measures **capital deployment efficiency**
    #:    (how much of the vault's AUM is lent out), not redeemable liquidity.
    #:    For single-market vaults (Euler EVK, Gearbox, Silo) high utilisation
    #:    does mean low available liquidity.
    #:    For multi-market aggregators (Morpho, Euler Earn, IPOR) a vault can
    #:    show 95% utilisation yet have substantial instantly redeemable
    #:    liquidity in low-utilisation underlying markets.
    #:    See ``README-vault-redeemable.md`` and ``README-utilisation.md``
    #:    in :py:mod:`eth_defi.erc_4626.vault_protocol` for details.
    utilisation: float

    #: When the row was written (naive UTC), not when the source was observed.
    #: A fresh ``written_at`` never makes an old ``timestamp`` current.
    written_at: "pd.Timestamp | None"

    #: Current long open-position notional for native perp vault accounts.
    perp_long_notional: float

    #: Current absolute short open-position notional for native perp vault accounts.
    perp_short_notional: float

    #: Count of non-zero current perp positions for native vault accounts.
    perp_open_position_count: int

    #: Largest absolute current perp position notional.
    perp_largest_position_notional: float

    #: Exact source denomination for the perp notionals.
    perp_quote_asset: str

    #: Generic current position-data availability state.
    perp_position_data_status: str

    #: Source position effective time for the materialised metrics.
    #: Account-level data uses one-second resolution. The timestamp stays
    #: attached to stale and forward-aligned values so their age is explicit.
    perp_metrics_observed_at: "pd.Timestamp | None"


@dataclass(slots=True, frozen=False)
class VaultHistoricalRead:
    """Vault share price and fee structure at the point of time."""

    #: Vault for this result is
    vault: "VaultBase"

    #: EVM block at which the vault was read.
    block_number: int

    #: Naive UTC block time. Several blocks may share the same second.
    timestamp: datetime.datetime

    #: What was the share price in vault denomination token
    #:
    #: None if the read failed (call execution reverted)
    share_price: Decimal | None

    #: NAV / Assets under management in denomination token
    #:
    #: None if the read failed (call execution reverted)
    total_assets: Decimal | None

    #: Number of share tokens
    #:
    #: None if the read failed (call execution reverted)
    total_supply: Decimal | None

    #: What was the vault performance fee around the time
    performance_fee: float | None

    #: What was the vault management fee around the time
    management_fee: float | None

    #: Add RPC error messages and such related to this read
    #:
    #: Exported as empty string in Parquet if no errors, otherwise concat strings
    errors: list[str] | None

    #: What dynamic read frequency was used at the time of taking this sample
    #:
    #: Useful for diagnostics of scanning process
    vault_poll_frequency: str | None = None

    #: Maximum deposit amount allowed at this point in time (ERC-4626 maxDeposit).
    #:
    #: In denomination token units.
    max_deposit: Decimal | None = None

    #: Maximum redeem amount allowed at this point in time (ERC-4626 maxRedeem).
    #:
    #: In share token units.
    max_redeem: Decimal | None = None

    #: Whether deposits were open at this point in time (protocol-specific logic)
    deposits_open: bool | None = None

    #: Whether redemptions were open at this point in time (protocol-specific logic)
    redemption_open: bool | None = None

    #: Whether the vault was actively trading at this point in time.
    #:
    #: Currently only supported for D2 Finance vaults.
    trading: bool | None = None

    #: Available denomination-token liquidity reported by the adapter.
    #:
    #: Only applicable to lending protocol vaults (IPOR, Euler, Morpho, Gearbox, etc.)
    #: In denomination token units. Multi-market adapters may report only idle
    #: vault assets, excluding redeemable liquidity in underlying markets.
    available_liquidity: Decimal | None = None

    #: Borrower utilisation or, for multi-market adapters, capital deployment.
    #:
    #: Only applicable to lending protocol vaults.
    #: Value between 0.0 and 1.0 (0% to 100%).
    utilisation: Percent | None = None

    #: Original NAV publication time; polling never refreshes this valuation.
    nav_timestamp: datetime.datetime | None = None

    def __eq__(self, other: "VaultHistoricalRead | None") -> bool:
        """Check if the read statistics match.

        - Used in read_historical()
        """

        if other is None:
            return False

        assert self.vault.address == other.vault.address
        return self.share_price == other.share_price and self.total_assets == other.total_assets and self.total_supply == other.total_supply and self.performance_fee == other.performance_fee and self.management_fee == other.management_fee

    def is_almost_equal(
        self,
        other: "VaultHistoricalRead | None",
        epsilon: Percent = DEFAULT_HISTORICAL_SHARE_PRICE_CHANGE_THRESHOLD,
    ) -> bool:
        """Check if the read statistics match.

        - Throttle with epsilon relative difference to get rid of small increment rows

        :param epsilon:
            Write changes with 10 BPS granularity
        """
        if other is None:
            return False

        values = (self.share_price, self.total_assets, self.total_supply, other.share_price, other.total_assets, other.total_supply)
        if any(value is None or value == 0 for value in values):
            return self.share_price == other.share_price and self.total_assets == other.total_assets and self.total_supply == other.total_supply

        return self.is_share_price_almost_equal(other, epsilon) and is_relative_change_within_threshold(self.total_assets, other.total_assets, epsilon) and is_relative_change_within_threshold(self.total_supply, other.total_supply, epsilon)

    def is_share_price_almost_equal(
        self,
        other: "VaultHistoricalRead | None",
        threshold: Percent = DEFAULT_HISTORICAL_SHARE_PRICE_CHANGE_THRESHOLD,
    ) -> bool:
        """Check whether the share price remains inside the common threshold.

        Share-price-equivalent products use this narrower comparison so a
        deposit or withdrawal can change supply and TVL without creating a
        false performance observation.

        :param other:
            Previously retained historical observation.
        :param threshold:
            Maximum relative share-price difference considered unchanged.
        :return:
            ``True`` when no economically meaningful share-price change
            occurred.
        """

        if other is None:
            return False
        assert self.vault.address == other.vault.address
        return is_relative_change_within_threshold(self.share_price, other.share_price, threshold)

    def export(self) -> "RawVaultPriceRow":
        """Convert historical read for a Parquet/DataFrame export.

        The returned dict conforms to :py:class:`RawVaultPriceRow`.
        """
        error_msgs = ", ".join(self.errors) if self.errors else None
        data = {
            "chain": self.vault.chain_id,
            "address": self.vault.address.lower(),
            "block_number": self.block_number,
            "timestamp": self.timestamp,
            "share_price": float(self.share_price) if self.share_price is not None else _nan,
            "total_assets": float(self.total_assets) if self.total_assets is not None else _nan,
            "total_supply": float(self.total_supply) if self.total_supply is not None else _nan,
            "performance_fee": float(self.performance_fee) if self.performance_fee is not None else _nan,
            "management_fee": float(self.management_fee) if self.management_fee is not None else _nan,
            "errors": error_msgs if error_msgs else "",
            "vault_poll_frequency": self.vault_poll_frequency if self.vault_poll_frequency else "",
            "max_deposit": float(self.max_deposit) if self.max_deposit is not None else _nan,
            "max_redeem": float(self.max_redeem) if self.max_redeem is not None else _nan,
            # TODO: deposits_open is stored as string ("true"/"false"/"") for historical reasons.
            # Should be migrated to pa.bool_() with a proper Parquet schema migration.
            # The canonical deposit state column is now deposit_closed_reason (string | None)
            # in the cleaned DataFrame, derived by wrangle_vault_prices.derive_deposit_closed_reason().
            "deposits_open": str(self.deposits_open).lower() if self.deposits_open is not None else "",
            "redemption_open": str(self.redemption_open).lower() if self.redemption_open is not None else "",
            "trading": str(self.trading).lower() if self.trading is not None else "",
            "available_liquidity": float(self.available_liquidity) if self.available_liquidity is not None else _nan,
            "utilisation": float(self.utilisation) if self.utilisation is not None else _nan,
            "nav_timestamp": self.nav_timestamp,
            "written_at": None,  # Stamped in batch at Parquet write time
        }
        return data

    @classmethod
    def to_pyarrow_schema(cls) -> "pyarrow.Schema":
        """Return the shared raw price schema for EVM and native observations.

        :py:class:`RawVaultPriceRow` documents the protocol-specific row keys.
        Native merges that use the stored timestamp for identity must compare
        it at this field's precision before deciding which rows to retain.

        :return: Arrow schema for the combined raw price Parquet.
        """
        import pyarrow as pa

        schema = pa.schema(
            [
                ("chain", pa.uint32()),
                ("address", pa.string()),  # Lowercase
                ("block_number", pa.uint64()),
                # ApeX uses this precision to match replays. EVM blocks may share this value.
                ("timestamp", pa.timestamp("ms")),
                ("nav_timestamp", pa.timestamp("ms")),
                ("share_price", pa.float64()),
                ("total_assets", pa.float64()),
                ("total_supply", pa.float64()),
                ("performance_fee", pa.float32()),
                ("management_fee", pa.float32()),
                ("errors", pa.string()),
                ("vault_poll_frequency", pa.string()),
                ("max_deposit", pa.float64()),
                ("max_redeem", pa.float64()),
                ("deposits_open", pa.string()),  # TODO: migrate to pa.bool_(); see export() comment
                ("redemption_open", pa.string()),
                ("trading", pa.string()),
                ("available_liquidity", pa.float64()),
                ("utilisation", pa.float32()),
                ("written_at", pa.timestamp("ms")),  # When this row was actually written/fetched (naive UTC)
                ("perp_long_notional", pa.float64()),
                ("perp_short_notional", pa.float64()),
                ("perp_open_position_count", pa.int64()),
                ("perp_largest_position_notional", pa.float64()),
                ("perp_quote_asset", pa.string()),
                ("perp_position_data_status", pa.string()),
                # One-second accuracy is sufficient for account-level perp
                # metrics and remains attached to stale/aligned observations.
                # Parquet needs the ms logical type for a stable round trip.
                ("perp_metrics_observed_at", pa.timestamp("ms")),
            ]
        )
        return schema

    #: Legacy columns that should be dropped during migration.
    #: ``__index_level_0__`` is a pandas artefact from old parquet writes.
    _LEGACY_COLUMNS = {"__index_level_0__"}

    @staticmethod
    def migrate_parquet_schema(existing_table: "pyarrow.Table") -> "pyarrow.Table":
        """Migrate an existing Parquet table to the current schema.

        When new columns are added to :py:meth:`to_pyarrow_schema`,
        existing parquet files still have the old schema. This function
        adds missing columns as null arrays so incremental scans can
        write new data without losing columns.

        Non-canonical columns (e.g. ``account_pnl``, ``leader_fraction``
        added by native protocol merges) are preserved so that the EVM
        scanner does not destroy data written by Hyperliquid/GRVT/Lighter.

        :param existing_table:
            Table read from an older parquet file.

        :return:
            Table with all canonical columns present (missing ones filled
            with nulls), legacy columns removed, extra columns preserved.
        """
        import pyarrow as pa

        target_schema = VaultHistoricalRead.to_pyarrow_schema()
        # Pandas metadata describes the schema at the time a DataFrame was
        # written and becomes stale after a migration.  Perp capability
        # metadata, in contrast, is part of the reproducibility contract for
        # the raw artefact and must survive an ordinary schema migration.
        source_metadata = existing_table.schema.metadata or {}
        preserved_metadata = {key: value for key, value in source_metadata.items() if key.startswith(b"perp_dex.")}
        existing_names = set(existing_table.schema.names)

        # Add missing canonical columns as null arrays
        for target_field in target_schema:
            if target_field.name not in existing_names:
                null_array = pa.nulls(len(existing_table), type=target_field.type)
                existing_table = existing_table.append_column(target_field, null_array)

        # Drop only known legacy columns, preserve native protocol columns
        for name in VaultHistoricalRead._LEGACY_COLUMNS:
            if name in existing_table.schema.names:
                existing_table = existing_table.drop(name)

        # Reorder: canonical columns first (in canonical order), then extras
        target_names = list(target_schema.names)
        extra_names = [n for n in existing_table.schema.names if n not in set(target_names)]
        existing_table = existing_table.select(target_names + extra_names)

        # Cast canonical columns to their correct types
        for target_field in target_schema:
            col_idx = existing_table.schema.get_field_index(target_field.name)
            col = existing_table.column(col_idx)
            if col.type != target_field.type:
                existing_table = existing_table.set_column(
                    col_idx,
                    target_field,
                    col.cast(target_field.type, safe=False),
                )

        # Strip pandas metadata to avoid stale schema info, while retaining
        # the immutable perp capability registry for deterministic re-cleaning.
        existing_table = existing_table.replace_schema_metadata(preserved_metadata or None)

        return existing_table

    @staticmethod
    def write_uncleaned_parquet(
        df: "pd.DataFrame",
        path: "pathlib.Path",
        compression: str = "zstd",
    ) -> None:
        """Write a DataFrame to the uncleaned parquet using proper PyArrow types.

        This DataFrame writer and the native Arrow merge both use the canonical
        Parquet types. Casting timestamps to milliseconds can give distinct source
        times the same stored value. Callers that merge by timestamp must resolve
        replays and reject ambiguous keys before writing. EVM block observations
        may share the resulting timestamp.

        Columns present in the canonical schema are cast to their canonical
        types. Extra columns (from native protocols) are kept with their
        pandas-inferred types. No pandas index is written.

        :param df:
            Combined DataFrame to write.
        :param path:
            Output parquet file path.
        :param compression:
            Parquet compression codec.
        """
        import pyarrow as pa

        table = pa.Table.from_pandas(df, preserve_index=False)

        # Cast canonical columns to the correct types
        canonical = VaultHistoricalRead.to_pyarrow_schema()
        canonical_by_name = {f.name: f for f in canonical}

        for i, existing_field in enumerate(table.schema):
            target_field = canonical_by_name.get(existing_field.name)
            if target_field is not None and existing_field.type != target_field.type:
                table = table.set_column(
                    i,
                    target_field,
                    table.column(i).cast(target_field.type, safe=False),
                )

        VaultHistoricalRead.write_uncleaned_arrow_table(table, path, compression=compression)

    @staticmethod
    def write_uncleaned_arrow_table(
        table: "pyarrow.Table",
        path: "pathlib.Path",
        compression: str = "zstd",
    ) -> None:
        """Write a pre-aligned raw-price Arrow table with atomic verification.

        Both the EVM-compatible pandas writer and the direct PyArrow native
        merge path use this method. The caller is responsible for aligning
        canonical column types before calling this method; the output is
        stamped with the current Docker ``metadata.version`` provenance,
        written beside the target, verified, and atomically replaced only on
        success.

        :param table:
            Raw price table with its final canonical and native-only schema.
        :param path:
            Target uncleaned parquet path.
        :param compression:
            Parquet compression codec.
        """
        import pyarrow.parquet as pq

        table = table.replace_schema_metadata(stamp_parquet_schema_metadata(table.schema).metadata)

        # Write to a temp file, verify, then atomically replace the target.
        # If verification fails, the original file is preserved.
        temp_fd, temp_path = tempfile.mkstemp(
            suffix=".parquet",
            dir=str(path.parent),
        )
        try:
            os.close(temp_fd)
            pq.write_table(table, temp_path, **vault_price_parquet_options(table.schema, compression))
            verify_parquet_file(
                temp_path,
                expected_rows=len(table),
                expected_schema=table.schema,
            )
            publish_verified_parquet(pathlib.Path(temp_path), path)
        except BaseException:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
            raise


@dataclasses.dataclass(slots=True, frozen=True)
class VaultReadCondition:
    last_timestamp: datetime.datetime

    last_tvl: Decimal

    def __init__(self):
        pass

    def __call__(self):
        pass


class VaultHistoricalReader(ABC):
    """Support reading historical vault share prices.

    - Allows to construct historical returns
    """

    #: Retain every successful static Multicall sample, including unchanged NAVs.
    write_all_samples: bool = False

    #: Also sample end_block - 1 in stateless scans, after the regular grid.
    #: Published NAV readers use this to retain a final partial interval.
    include_historical_end_sample: bool = False

    def __init__(self, vault: "VaultBase"):
        assert isinstance(vault, VaultBase)
        self.vault = vault
        self.reader_state: BatchCallState | None = None

    @property
    def share_price_change_threshold(self) -> Percent:
        """Return this reader's sparse share-price comparison threshold.

        Event-only readers may require every exact price change; ordinary
        readers retain the existing ten-basis-point suppression threshold.

        :return: Non-negative relative suppression threshold.
        """
        return DEFAULT_HISTORICAL_SHARE_PRICE_CHANGE_THRESHOLD

    @property
    def uses_contextual_history(self) -> bool:
        """Return whether this reader supplies protocol-sourced observations.

        Most EVM vaults expose static calldata that the common multicaller can
        execute on a regular block grid. Protocols such as GMX instead expose
        sparse value events that are prefetched into a protocol-owned cache.

        :return:
            ``False`` for the ordinary static-multicall path.
        """

        return False

    @property
    def uses_share_price_equivalence(self) -> bool:
        """Return whether cash flows must be ignored by the sparse filter.

        Vault-like products without a standard share-price method can still
        expose a supply-normalised price equivalent. Their TVL and supply
        changes must not create false performance observations.

        :return:
            ``True`` when the vault carries the
            ``share_price_equivalence`` feature.
        """

        features = getattr(self.vault, "features", None) or ()
        return any(getattr(feature, "value", None) == "share_price_equivalence" for feature in features)

    def fetch_contextual_historical_reads(
        self,
        start_block: int,
        end_block: int,
        step: int,
    ) -> Iterable[VaultHistoricalRead]:
        """Yield protocol-sourced historical rows outside the static call grid.

        Contextual readers override this method and read an already-prefilled
        local cache. Network collection belongs before the common price scan.

        :param start_block:
            Inclusive archive block boundary.
        :param end_block:
            Exclusive archive block boundary.
        :param step:
            Approximate block spacing used to downsample source observations.
        :return:
            Ordinary :class:`VaultHistoricalRead` rows for the common writer.
        :raises NotImplementedError:
            If a reader opts into contextual history without implementing it.
        """

        raise NotImplementedError(f"{self.__class__.__name__} does not implement contextual history")

    @property
    def first_block(self) -> int | None:
        return self.vault.first_seen_at_block

    @property
    def address(self) -> HexAddress:
        return self.vault.address

    @abstractmethod
    def construct_multicalls(self) -> Iterable[EncodedCall]:
        """Create smart contract calls needed to read the historical state of this vault.

        - Multicall machinery will call these calls at a specific block and report back to :py:meth:`process_result`
        """
        pass

    @abstractmethod
    def process_result(
        self,
        block_number: int,
        timestamp: datetime.datetime,
        call_results: list[EncodedCallResult],
    ) -> VaultHistoricalRead:
        """Process the result of mult

        - Calls are created in :py:meth:`construct_multicalls`

        - This method combines result of this calls to a easy to manage historical record :py:class:`VaultHistoricalRead`
        """


class VaultFlowManager(ABC):
    """Manage deposit/redemption events.

    - For some vault structures, we need to know how much redemptions there are in the queue, so
      we can rebalance to have enough cash

    - Create a replay of flow events that happened for a vault within a specific block range

    - Not implemented yet
    """

    @abstractmethod
    def fetch_pending_redemption(
        self,
        block_identifier: BlockIdentifier,
    ) -> Decimal:
        """Get how much users want to redeem from the vault.

        :param block_identifier:
            Block number

        :return:
            Number of share tokens the users want to redeem from the vault.

            Shares must be valued separately.
        """

    @abstractmethod
    def fetch_pending_deposit(
        self,
        block_identifier: BlockIdentifier,
    ) -> Decimal:
        """Get how much users want to redeem from the vault.

        :param block_identifier:
            Block number

        :return:
            Number of underlying tokens the users want to redeem from the vault.

        """

    @abstractmethod
    def fetch_pending_deposit_events(
        self,
        range: BlockRange,
    ) -> None:
        """Read incoming pending deposits."""

    @abstractmethod
    def fetch_pending_redemption_event(
        self,
        range: BlockRange,
    ) -> None:
        """Read outgoing pending withdraws."""

    @abstractmethod
    def fetch_processed_deposit_event(
        self,
        range: BlockRange,
    ) -> None:
        """Read incoming pending deposits."""

    @abstractmethod
    def fetch_processed_redemption_event(
        self,
        vault: VaultSpec,
        range: BlockRange,
    ) -> None:
        """Read outgoing pending withdraws."""


class VaultBase(ABC):
    """Base class for vault protocol adapters.

    For the deposit and redemption support contract for subclasses and their
    managers, see
    :file:`eth_defi/erc_4626/README-vault-protocol-support.md`.

    - Allows automated interaction with different `vault protocols <https://tradingstrategy.ai/glossary/vault>`__.

    - Contains various abstract methods that the implementation class must override

    Supported protocols include

    - Lagoon Finance: :py:class:`eth_defi.lagoon.vault.LagoonVault`

    - Velvet Capital: :py:class:`eth_defi.velvet.vault.VelvetVault`

    Code exists, but does not confirm the interface yet:

    - Enzyme Finance: :py:class:`eth_defi.enzyme.vault.Vault`

    **Vault covered functionality**

    - Fetching the current balances, deposits or redemptions

        - Either using naive polling approach with :py:meth:`fetch_portfolio`
        - Listen to vault events for deposits and redemptions using :py:meth:`get_flow_manager`

    - Get vault information with :py:meth:`fetch_info`
        - No standardised data structures or functions yet

    - Build a swap through a vault
        - No standardised data structure yet

    - Update vault position valuations
        - No standardised data structure yet

    **Integration check list**

    Integration tests needed for:

    - ☑️ read vault core info
    - ☑️ read vault investors
    - ☑️ read vault share price
    - ☑️ read vault share token
    - ☑️ read all positions
    - ☑️ read NAV
    - ☑️ read pending redemptions to know how much USDC we will need for the next settlement cycles
    - ☑️ deposit integration test
    - ☑️ redemption integration
    - ☑️ swap integration test
    - ☑️ re-valuation integration test
    - ☑️ only asset manager allowed to swap negative test
    - ☑️ only valuation commitee allowed to update vault valuations (if applicable)
    - ☑️ can redeem if enough USDC to settle
    - ☑️ cannot redeem not enough USDC to settle

    For code examples see `tests/lagoon` and `tests/velvet` on the `Github repository <https://github.com/tradingstrategy-ai/web3-ethereum-defi>`__.
    """

    #: Investor routes to measure when the deposit manager supports the lifecycle.
    #: A queued exit may also support settlement by a third-party batch caller.
    cost_simulation_routes: ClassVar[tuple[str, ...]] = ("default",)

    #: Retain saved source rows unless a successful replacement was observed.
    #: Opt-in readers return errors without advancing state for invalid data.
    preserve_unavailable_price_history: bool = False

    #: Block number hint when this vault was deployed.
    #:
    #: Must be set externally, as because of shitty Ethereum RPC we cannot query this.
    #: Allows us to avoid unnecessary work when scanning historical price data.
    #:
    first_seen_at_block: int | None

    #: Optional qualification for the exported whitelist status.
    whitelist_notes: ClassVar[str | None] = None

    #: Explicit execution authorisation for a public liquidity recovery step.
    #: None disables recovery; an integer caps the onchain penalty in basis
    #: points. Set per instance from the caller's reviewed vault rules. This
    #: never authorises synthetic funding or changes deposit admission.
    redemption_recovery_max_fee_bps: int | None = None

    #: Explicit data-only integration decision; blocks new investment without RPC.
    #: Existing-position redemption/recovery is assessed independently.
    unsupported_protocol_reason: ClassVar[str | None] = None

    #: Whether NAV and historical total_assets already use synthetic USD units.
    #:
    #: Contextual adapters such as YieldBasis and Kinexys intentionally have no
    #: ERC-20 denomination. Scanner admission and freshness conversion must use
    #: a unit exchange rate for them without inventing a token contract. This
    #: declaration does not assert that a volatile underlying asset is stable.
    synthetic_usd_denomination: ClassVar[bool] = False

    #: Reviewed scope of this adapter's performance-fee accounting.
    high_water_mark: ClassVar[HighWaterMark | None] = None

    def __init__(
        self,
        token_cache: dict | None = None,
        require_denomination_token: bool = False,
    ):
        """
        :param token_cache:
            Token cache for vault tokens.

            Allows to pass :py:class:`eth_defi.token.TokenDiskCache` to speed up operations.

        :param require_denomination_token:
            If ``True``, accessing :py:attr:`denomination_token` will raise
            :py:exc:`RuntimeError` when the on-chain lookup returns ``None``.

            Use for deployment scripts and operational contexts where a missing
            denomination token is always a hard error.
        """
        self.first_seen_at_block = None
        if token_cache is None:
            token_cache = DEFAULT_TOKEN_CACHE

        self.token_cache = token_cache
        self.require_denomination_token = require_denomination_token

    def __repr__(self):
        return f"<{self.__class__.__name__} {self.name} {self.symbol} at {self.address}>"

    def get_spec(self) -> VaultSpec:
        return VaultSpec(
            chain_id=self.chain_id,
            vault_address=self.address,
        )

    @property
    @abstractmethod
    def chain_id(self) -> int:
        """Chain this vault is on"""

    @property
    @abstractmethod
    def address(self) -> HexAddress:
        """Vault contract address.

        - Often vault protocols need multiple contracts per vault,
          so what this function returns depends on the protocol
        """

    @property
    @abstractmethod
    def name(self) -> str:
        """Vault name."""
        pass

    @property
    @abstractmethod
    def symbol(self) -> str:
        """Vault share token symbol"""
        pass

    @property
    def description(self) -> str | None:
        r"""Human-readable vault strategy description in Markdown.

        The website shows this as "About the vault" and renders it as Markdown.
        Write it in paragraphs of two or three sentences separated by a blank
        line. Bold text, inline links and ``####`` subheadings are allowed.
        Adapters must use :py:func:`normalise_vault_description` on offchain
        text, which converts carriage returns and literal ``\n`` / ``\r``
        escapes to real line breaks. See
        ``docs/README-vault-description-formatting.md`` for the field rules.

        - Fetched from protocol-specific offchain sources (e.g. Euler GitHub labels, Lagoon web app API)
        - Returns None if the protocol does not provide descriptions or the vault is not in the metadata source
        - Override in subclasses that support offchain metadata
        """
        return None

    @property
    def short_description(self) -> str | None:
        r"""Single-line, single-sentence vault summary.

        Summaries must not contain newline or carriage-return characters,
        paragraph breaks, or literal ``\n`` / ``\r`` escape sequences. Adapters
        must use :py:func:`normalise_vault_short_description` on offchain text.
        When automatically copying a description or a provider-supplied summary,
        retain only its first sentence, including the ending punctuation.

        - Shorter version of :py:meth:`description` suitable for listings and tables
        - Plain text only: Markdown (links, emphasis, lists) is not allowed, because
          listings and tables render the short description verbatim.
          Put links and formatted copy in :py:meth:`description` or :py:meth:`get_notes`
        - Returns None if not available
        - Override in subclasses that support offchain metadata
        """
        return None

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Get the known investment strategy classifications for this vault.

        Override this method when an adapter or its metadata source can
        determine the vault's strategy. ``None`` means the strategy
        information is missing or has not yet been classified; it is distinct
        from an empty set, which would mean the strategy was evaluated but did
        not match any available tag. Maintained mappings normally omit an
        unclassified address; use ``StrategyTag.unknown`` only when research
        establishes that the strategy itself is unknown.

        :return:
            Strategy tag set, or ``None`` when the information is missing.
        """
        return None

    @property
    def manager_name(self) -> str | None:
        """Protocol-supplied vault manager or curator display name.

        - Used when the vault name itself does not contain the curator brand
        - Returns None if the protocol does not expose separate manager metadata
        - Override in subclasses that support manager or operator metadata
        """
        return None

    def get_share_price_source(self) -> PriceSource | None:  # noqa: PLR6301
        """Return the source used for share-price observations.

        Vault integrations override this method when they expose a share
        price. Returning ``None`` distinguishes unsupported or unknown pricing
        from a known source classification.

        :return:
            Share-price source, or ``None`` when the adapter does not provide
            one.
        """

        return None

    def fetch_scan_record_extra_data(self) -> dict[str, object]:  # noqa: PLR6301
        """Fetch protocol-specific private scan row columns.

        Some vault protocols expose structured metadata that is useful for the
        raw scanner output but does not fit the shared human-readable columns.
        Override this hook in protocol-specific subclasses instead of adding a
        separate branch to :py:func:`eth_defi.erc_4626.scan.create_vault_scan_record`.

        :return:
            Mapping of private scan-row column names, usually prefixed with
            ``_``. The default implementation returns no extra data.
        """

        return {}

    @cached_property
    def flow_manager(self) -> VaultFlowManager:
        """Flow manager associated with this vault"""
        return self.get_flow_manager()

    @cached_property
    def deposit_manager(self) -> VaultDepositManager:
        """Deposit manager assocaited with this vault"""
        return self.get_deposit_manager()

    def get_simulation_deposit_manager(self) -> VaultDepositManager:
        """Return the deposit manager used by the fork cost simulator.

        :return: The ordinary manager unless the vault has a separate replay route.
        """
        return self.deposit_manager

    def get_simulation_exit_delay_seconds(self) -> int:  # noqa: PLR6301 - Adapters can derive the delay from the vault instance.
        """Return the minimum fork time to advance before attempting exit.

        The fork simulator applies this delay before constructing a redemption
        request, alongside any account-specific redemption lock.

        :return: Seconds to advance, or zero when no protocol delay is needed.
        """
        return 0

    @staticmethod
    def apply_cost_observations_to_export(vault_id: str, record: dict, state_entry: dict, default_costs: dict) -> None:
        """Apply protocol-specific cost evidence to a public catalogue row.

        The exporter calls this hook without constructing a vault instance or
        opening an RPC connection. Adapters may retain their evidence in the
        sticky state when a subsequent export has no cost observations.

        :param vault_id: Canonical chain-and-address identity of the exported vault.
        :param record: Mutable public catalogue row for this export.
        :param state_entry: Mutable per-vault sticky export state.
        :param default_costs: Latest and last successful observations by direction, or an empty mapping.
        :return: None. Implementations can update the catalogue row and sticky state in place.
        """

    @staticmethod
    def should_invalidate_cost_observation(vault_id: str, direction: str, last_success: dict | None) -> bool:  # noqa: ARG004 - The default has no adapter-specific invalidation rules.
        """Check whether an adapter change requires remeasuring a stored route.

        Migrations call this hook on the adapter class without RPC access.
        The hook only handles protocol-specific changes to stored measurements.

        :param vault_id: Canonical chain-and-address identity of the measured vault.
        :param direction: Investor direction, either ``entry`` or ``exit``.
        :param last_success: Stored successful observation, if the route has one.
        :return: Whether to discard this direction's observation and retry backoff.
        """
        return False

    def fetch_redemption_request_unlock(self, owner: HexAddress) -> datetime.datetime | None:
        """Return the earliest time this investor can request redemption.

        Some vaults lock newly minted shares before the investor can even
        submit a request. :meth:`~eth_defi.vault.cost_simulation.VaultCostSimulator.simulate`
        advances the fork past that lock before measuring the request. The
        settlement delay for an already submitted request is a separate wait.

        :param owner: Investor whose newly minted shares may be locked.
        :return: Naive UTC unlock time, or None when there is no known pre-request lock.
        """
        return None

    def get_deposit_manager_capability(self) -> VaultDepositManagerCapability | None:
        """Return static public transaction-adapter support, if any.

        This method deliberately does not attempt to construct a manager or
        query live pause, cap, epoch, balance, allow-list, or liquidity state.
        Adapters opt in only after their complete deposit and redemption
        lifecycles have focused coverage.  ``None`` is therefore the safe
        default for unknown and protocol-specific vaults.

        :return:
            Adapter-specific capability object, or ``None`` when unsupported.
        """
        return None

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Fetch a source-proven minimum deposit in decimal token units.

        Override this method when the deployed deposit path establishes a
        vault-wide amount floor. Cite the applicable smart contract source
        and identify the deployment or implementation covered. Read any
        configurable threshold or rate at ``block_identifier`` and use the
        denomination token's decimals to convert raw amounts.
        Include the share conversion floor when all deposits must mint
        positive shares at a common rate. If the route enforces a positive
        floor for every account and can increase it for individual accounts,
        return the shared floor and document those separate checks. Return
        ``None`` when the minimum is unresolved or depends entirely on the
        account. Return ``Decimal(0)`` when the reviewed path has no additional
        floor beyond requiring a positive raw asset amount.

        :meth:`~eth_defi.vault.deposit_redeem.VaultDepositManager.get_min_deposit`
        calls this accessor to obtain the latest amount. The scanner stores
        the result as ``_minimum_deposit``. The JSON export publishes it as
        ``minimum_deposit`` and includes ``deposit_manager.min_deposit`` when
        deposit capability metadata is available. ``minimum_deposit_raw`` and
        ``deposit_manager.min_deposit_raw`` carry the exact denomination-token
        amount as a smallest-unit integer string. Positive amounts require
        recorded token decimals. See
        :meth:`~eth_defi.erc_4626.vault_protocol.atoma.vault.AtomaVault.fetch_minimum_deposit`
        for an example and
        :meth:`~eth_defi.erc_4626.vault_protocol.atoma.deposit_redeem.AtomaDepositManager.get_min_deposit`
        for the corresponding latest-state manager read.

        :param block_identifier:
            Block at which to read the protocol configuration.
        :return:
            Decimal denomination-token minimum, or ``None`` when unknown.
        """
        del block_identifier
        return None

    def fetch_minimum_redemption(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Fetch a source-proven redemption minimum in decimal share units.

        A ``None`` result means this adapter does not expose a known minimum;
        it does not prove the protocol accepts arbitrarily small redemptions.
        A zero result means the adapter positively established that the vault
        has no minimum redemption.

        :param block_identifier:
            Block at which to read the protocol configuration.
        :return:
            Decimal vault-share minimum, or ``None`` when unknown.
        """
        del block_identifier
        return None

    def is_whitelisted_deposit(self) -> bool:
        """Determine whether deposits require pre-approved recipient accounts.

        Protocol adapters override this predicate only when the deployed
        contract version has verified implementation source or a canonical
        application ABI that proves a reliable vault-wide policy read. An
        explicitly documented operating assumption may also override it, but
        must set :attr:`whitelist_notes` so consumers can distinguish it from
        a source-proven result. ``True`` means the vault requires KYC,
        manual identity approval, or a source-proven recipient allowlist;
        ``False`` means its policy is permissionless. An open date, lock-up,
        epoch, pause, cap, token balance, or other runtime eligibility
        condition must not affect the result.
        A source-proven override requires a fixed-block adapter test for every
        supported implementation generation. An operating assumption requires
        a unit test that asserts both its classification and its caveat. This
        is independent of a caller's current balance, allowance, pause state,
        capacity, and request lifecycle.

        Inspect every supported deployment generation for optional account
        gates. A public app listing or one permissionless example must not
        become a protocol-wide ``False`` default: Upshift's USPC deployment
        configures a sender allow-list while other Upshift deployments do not.
        Keep account and accepted-token allow-lists separate. Permissionless
        strategy shortlists exclude a ``True`` result even if one particular
        custody account is admitted. Repairs to this accessor need a numbered
        migration for the persisted ``_deposit_permission`` field and normal
        export publication; changing the adapter alone leaves stale labels.

        :return:
            ``True`` when deposits require account pre-approval and
            ``False`` when they do not.

        :raise NotImplementedError:
            If the adapter cannot safely determine the policy.
        """
        raise NotImplementedError()

    def is_permissionless(self, owner: HexAddress) -> bool:
        """Inspect the required deposit and exit route without investing capital.

        This opt-in policy check is independent of whether an admitted account
        can trade. Adapters must verify the complete route before returning true.
        Unsupported policy remains unknown; ordinary trading is unaffected.

        :param owner: Intended asset sender, share owner and payout recipient.
        :return: Whether the supported route is permissionless.
        :raises NotImplementedError: If complete-route policy is not established.
        """
        raise NotImplementedError("Complete-route permission policy is not implemented")

    def get_whitelist_notes(self) -> str | None:
        """Return an export caveat for the vault-wide whitelist status.

        Adapters may attach a concise, stable explanation when a classification
        is an explicitly requested operating assumption or excludes an
        integration-specific permission mechanism. The note describes the
        policy classification only; it must not be used to report temporary
        deposit availability.

        :return:
            Export note, or ``None`` when the classification needs no caveat.
        """
        return self.whitelist_notes

    def is_account_whitelisted(self, address: HexAddress) -> bool:
        """Determine whether an account has completed the vault's KYC policy.

        The result concerns KYC, manual identity approval, or recipient
        allowlist membership only. A protocol may still require scheduling, a
        token balance, an allowance,
        available capacity, or an open epoch before a deposit can be submitted.
        Callers must use the relevant deposit manager pre-flight before
        broadcasting a transaction.

        :param address:
            Account whose deposit-policy membership is queried.

        :return:
            ``True`` when the account has the required pre-approval.

        :raise NotImplementedError:
            If the adapter cannot safely query account membership.
        """
        raise NotImplementedError()

    @abstractmethod
    def has_block_range_event_support(self) -> bool:
        """Does this vault support block range-based event queries for deposits and redemptions.

        - If not we use chain balance polling-based approach
        """

    @abstractmethod
    def has_deposit_distribution_to_all_positions(self) -> bool:
        """Deposits go automatically to all open positions.

        - Deposits do not land into the vault as cash

        - Instead, smart contracts automatically increase all open positions

        - The behaviour of Velvet Capital
        """

    @abstractmethod
    def fetch_portfolio(
        self,
        universe: TradingUniverse,
        block_identifier: BlockIdentifier | None = None,
    ) -> VaultPortfolio:
        """Read the current token balances of a vault.

        - SHould be supported by all implementations
        """

    @abstractmethod
    def fetch_info(self) -> VaultInfo:
        """Read vault parameters from the chain.

        Use :py:meth:`info` property for cached access.
        """

    @abstractmethod
    def get_flow_manager(self) -> VaultFlowManager:
        """Get flow manager to read indiviaul settle events.

        - Only supported if :py:meth:`has_block_range_event_support` is True
        """

    @abstractmethod
    def get_deposit_manager(self) -> VaultDepositManager:
        """Get deposit manager to deposit/redeem from the vault."""

    @abstractmethod
    def get_historical_reader(self, stateful: bool) -> VaultHistoricalReader:
        """Get share price reader to fetch historical returns.

        :param stateful:
            If True, use a stateful reading strategy.

        :return:
            None if unsupported
        """

    def fetch_denomination_token_address(self) -> HexAddress | None:
        """Get the address for the denomination token when one exists.

        Synthetic accounting units used by some tokenised funds do not have
        an ERC-20 denomination token and return ``None``.

        This may trigger an RPC call.

        :return:
            ERC-20 denomination token address, or ``None`` for a synthetic
            accounting unit.
        """
        raise NotImplementedError()

    @abstractmethod
    def fetch_denomination_token(self) -> TokenDetails:
        """Read denomination token from onchain.

        Use :py:meth:`denomination_token` for cached access.
        """

    @abstractmethod
    def fetch_nav(self) -> Decimal:
        """Fetch the most recent onchain NAV value.

        :return:
            Vault NAV, denominated in :py:meth:`denomination_token`
        """

    @cached_property
    def denomination_token(self) -> TokenDetails | None:
        """Get the token which denominates the vault valuation

        - Used in deposits and redemptions

        - Used in NAV calculation

        - Used in profit benchmarks

        - Usually USDC

        :return:
            Token wrapper instance.

            Maybe None for broken vaults like
            https://arbiscan.io/address/0x9d0fbc852deccb7dcdd6cb224fa7561efda74411#code

        .. note::

            ``None`` results are **not** cached — the next access will
            retry the on-chain call.  This avoids permanently caching a
            transient RPC failure.
        """
        result = self.fetch_denomination_token()
        if result is None:
            if getattr(self, "require_denomination_token", False):
                raise RuntimeError(f"Vault {self.address} denomination token is None — asset() returned zero address or token lookup failed. Set require_denomination_token=False to allow None.")
            # Do not let @cached_property memoise None — delete
            # the descriptor value so the next access retries.
            try:
                del self.__dict__["denomination_token"]
            except KeyError:
                pass
        return result

    @abstractmethod
    def fetch_share_token(self) -> TokenDetails:
        """Read share token details onchain.

        Use :py:meth:`share_token` for cached access.
        """

    @cached_property
    def share_token(self) -> TokenDetails:
        """ERC-20 that presents vault shares.

        - User gets shares on deposit and burns them on redemption
        """
        return self.fetch_share_token()

    @cached_property
    def info(self) -> VaultInfo:
        """Get info dictionary related to this vault deployment.

        - Get cached data on the various vault parameters

        :return:
            Vault protocol specific information dictionary
        """
        return self.fetch_info()

    def get_protocol_name(self) -> str:
        """Return the name of the vault protocol."""

        # TODO: Refactor modules
        from ..erc_4626.core import ERC4626Feature, get_vault_protocol_name

        features = getattr(self, "features", None)
        if features is None:
            features = {ERC4626Feature.broken}
        return get_vault_protocol_name(features)

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Get the current management fee as a percent.

        Internal: Use :py:meth:`get_fee_data`.

        :return:
            0.1 = 10%
        """
        raise NotImplementedError(f"Class {self.__class__.__name__} does not implement get_management_fee()")

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float:
        """Get the current performance fee as a percent.

        Internal: Use :py:meth:`get_fee_data`.

        :return:
            0.1 = 10%
        """
        raise NotImplementedError(f"Class {self.__class__.__name__} does not implement get_performance_fee()")

    def has_custom_fees(self) -> bool:
        """Does this vault have fees outside the shared fee model.

        Custom fees cause risk in vault comparison because the shared
        management/performance/deposit/withdraw fee fields cannot describe the
        full fee structure.

        Do not return ``True`` merely because a vault implements custom
        accessors for ordinary management, performance, deposit, or withdraw
        fees. Return ``True`` only when some vault fee cannot be reflected in
        those standard fields as a fee-like value.

        :return:
            ``True`` if the vault has fees outside the shared fee model.
        """
        return False

    def get_deposit_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Deposit fee is set to zero by default as vaults usually do not have deposit fees.

        Internal: Use :py:meth:`get_fee_data`.
        """
        return 0.0

    def get_withdraw_fee(self, block_identifier: BlockIdentifier) -> float:
        """Withdraw fee is set to zero by default as vaults usually do not have withdraw fees.

        Internal: Use :py:meth:`get_fee_data`.
        """
        return 0.0

    def get_risk(self) -> VaultTechnicalRisk | None:
        """Get risk profile of this vault."""
        address = self.address
        protocol = self.get_protocol_name()
        return get_vault_risk(protocol, address)

    def get_fee_mode(self) -> VaultFeeMode | None:
        """Get how this vault accounts its fees."""
        address = self.address
        protocol = self.get_protocol_name()
        return get_vault_fee_mode(protocol, address)

    def get_high_water_mark(self) -> HighWaterMark | None:
        """Return whose gains determine the vault's performance fee.

        The scanner stores this classification for the vault JSON. Adapters can
        supply a protocol default or resolve the scope for a specific deployment.

        :return: Investor-level or shared accounting, or None when unspecified.
        """
        return self.high_water_mark

    def get_fee_data(self, block_identifier: BlockIdentifier = "latest") -> FeeData:
        """Get fee data structure for this vault.

        Component fee reads share the requested block. Existing no-argument
        callers retain latest-state behaviour.

        :param block_identifier: Common fee source block, default latest.
        :return: Fee mode and component fractions.
        :raise ValueError:
            In the case of broken or unimplemented fee reading methods in the smart contract
        """

        fee_mode = self.get_fee_mode()

        fees = FeeData(
            fee_mode=fee_mode,
            management=self.get_management_fee(block_identifier=block_identifier),
            performance=self.get_performance_fee(block_identifier=block_identifier),
            deposit=self.get_deposit_fee(block_identifier=block_identifier),
            withdraw=self.get_withdraw_fee(block_identifier=block_identifier),
        )
        return fees

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """What is the estimated lock-up period for this vault.

        :return:
            None if not know
        """
        return None

    def get_withdrawal_period(self) -> WithdrawalPeriod | None:
        """Return binding withdrawal timing and optional settlement estimates.

        Unlike :meth:`get_estimated_lock_up`, this reports the redemption
        lifecycle after a user submits a valid withdrawal request. Adapters use
        ``min_period`` and ``max_period`` only for a binding smart-contract
        timing rule. An adapter may instead return a non-binding
        ``estimated_settlement`` for backtesting an offchain operating cadence
        or redemption wait; that estimate never establishes claimability and
        does not require a synthetic timing bound.

        :return:
            Withdrawal period details, or ``None`` when unavailable.
        """
        return None

    def fetch_deposit_closed_reason(self) -> str | None:
        """Get human-readable reason why deposits are closed.

        - Override in protocol-specific subclasses
        - Default behaviour: no closure reason is known (return None)

        :return:
            Human-readable string explaining why deposits are closed,
            or None if deposits are open or the adapter cannot determine a
            closure reason. Use :py:meth:`fetch_deposit_open` for explicit
            tri-state availability metadata.

            Example reasons:

            - "Epoch redemption window closed (opens in 14h)"
            - "Vault paused by admin"
            - "Max deposit cap reached"
            - "Vault utilisation too high"
        """
        return None

    def fetch_deposit_open(self) -> bool | None:  # noqa: PLR6301
        """Fetch the current protocol-defined deposit availability.

        This is deliberately a tri-state value. ``True`` and ``False`` mean
        that the adapter read an authoritative vault-wide state; ``None``
        means that the generic adapter cannot safely determine the state.  It
        is separate from :py:meth:`fetch_deposit_closed_reason`, because an
        absent human-readable reason does not prove that deposits are open.

        :return:
            ``True`` when deposits are open, ``False`` when they are closed,
            or ``None`` when the protocol does not expose a reliable global
            availability read.
        """
        return None

    def fetch_redemption_request_observation(self, block_identifier: BlockIdentifier) -> RedemptionRequestObservation | None:
        """Fetch block-tagged request availability when the adapter supports it.

        :param block_identifier: Block number or tag selected by the metadata scanner.
        :return: A request observation, or None for adapters without this reporting hook.
        """
        return None

    def fetch_redemption_closed_reason(self) -> str | None:
        """Get human-readable reason why redemptions are closed.

        - Override in protocol-specific subclasses
        - Default behaviour: assume redemptions are always open (return None)

        :return:
            Human-readable string explaining why redemptions are closed,
            or None if redemptions are open.

            Example reasons:

            - "Epoch funding phase in progress (opens in 2d 5h)"
            - "Vault paused by admin"
            - "Vault utilisation too high - insufficient liquidity"
        """
        return None

    def fetch_deposit_next_open(self) -> datetime.datetime | None:
        """Get when deposits will next be open.

        - For epoch-based vaults (Ostium, D2), return calculated window open time
        - For non-epoch vaults (Plutus, IPOR, Morpho), return None
        - Override in protocol-specific subclasses

        :return:
            Naive UTC datetime when deposits will next be available,
            or None if:

            - Deposits are currently open
            - Timing is unpredictable (manually controlled)
            - Protocol does not support timing information
        """
        return None

    def fetch_redemption_next_open(self) -> datetime.datetime | None:
        """Get when withdrawals/redemptions will next be open.

        - For epoch-based vaults (Ostium, D2), return calculated window open time
        - For non-epoch vaults (Plutus, IPOR, Morpho), return None
        - Override in protocol-specific subclasses

        :return:
            Naive UTC datetime when withdrawals will next be available,
            or None if:

            - Withdrawals are currently open
            - Timing is unpredictable (manually controlled)
            - Protocol does not support timing information
        """
        return None

    #: Structural exit risk independent of transient buffer measurements.
    withdrawal_capacity_structural_warning = False

    def fetch_withdrawal_capacity_limit(self, block_identifier: BlockIdentifier = "latest", capacity_threshold: Percent = 0.15) -> "WithdrawalCapacityLimit":
        """Assess current withdrawal buffer with one read-only, block-pinned call.

        :param block_identifier: Numeric historical block or a block tag.
        :param capacity_threshold: Minimum capacity/TVL fraction, default 15%.
        :return: A WithdrawalCapacityLimit, retaining unknown unsupported readings.
        """
        # withdrawal_capacity imports VaultSpec from this module at runtime.
        # Import here to avoid a cycle while the base classes are initialising.
        from eth_defi.vault.withdrawal_capacity import fetch_withdrawal_capacity_limit

        return fetch_withdrawal_capacity_limit(self, block_identifier, capacity_threshold)

    def fetch_withdrawal_capacity_observation(self, block_identifier: BlockIdentifier) -> dict:
        """Read adapter-owned capacity facts; unimplemented capacity stays unknown.

        :param block_identifier: Resolved numeric block for every underlying read.
        :return: Primitive observation dictionary for the catalogue and assessor.
        """
        return {"status": "unsupported", "reason": f"{type(self).__name__} has no authoritative ownerless withdrawal capacity reader"}

    def fetch_available_liquidity(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the adapter's available denomination-token liquidity.

        Single-market adapters report market liquidity. Multi-market adapters
        such as Morpho and IPOR currently report idle vault assets, which can
        understate redeemable liquidity in their underlying markets. A user's
        withdrawal can also be limited by share ownership or protocol restrictions.
        Non-lending adapters should leave this method unimplemented.

        ``maxRedeem(address(0))`` cannot measure market-wide liquidity because
        ERC-4626 caps redemptions by the owner's share balance. The zero address
        normally holds no shares, so a zero result says nothing about liquidity.

        :param block_identifier:
            Block to query. Defaults to "latest".

        :raises NotImplementedError:
            For non-lending protocol vaults.

        :return:
            Amount in denomination token units (human-readable Decimal).
        """
        raise NotImplementedError(f"{self.__class__.__name__} does not implement fetch_available_liquidity(). This method is only available for lending protocol vaults.")

    def fetch_utilisation_percent(self, block_identifier: BlockIdentifier = "latest") -> Percent | None:
        """Read the adapter's lending or capital-deployment utilisation.

        Single-market adapters measure borrower utilisation. Multi-market
        adapters such as Morpho and IPOR currently measure allocation outside
        the vault, rather than aggregate utilisation by underlying borrowers.
        Non-lending adapters should leave this method unimplemented.

        :param block_identifier:
            Block to query. Defaults to "latest".

        :raises NotImplementedError:
            For non-lending protocol vaults.

        :return:
            Utilisation as float between 0.0 and 1.0 (0% to 100%).
        """
        raise NotImplementedError(f"{self.__class__.__name__} does not implement fetch_utilisation_percent(). This method is only available for lending protocol vaults.")

    def get_flags(self) -> set[VaultFlag]:
        """Get various vault state flags from the smart contract.

        - Override to add status flags
        - Also add flags from our manual flag list in :py:mod:`eth_defi.vault.flag`

        The vault metadata scan stores this result as ``_flags`` in
        ``vault-metadata-db.pickle``. ``top_vaults_by_chain.json`` is generated
        from those stored values through ``scripts/erc-4626/vault-analysis-json.py``
        / :py:mod:`eth_defi.vault.top_vaults_json`.

        After editing manual flags in :py:mod:`eth_defi.vault.flag`, rerun the
        vault metadata scan and top-vault JSON post-processing. Regenerating the
        JSON from an old metadata database will not pick up new manual flags.

        :return:
            Flag set.

            Do not modify in place.
        """
        return get_vault_special_flags(self.address, self.get_protocol_name())

    def get_notes(self) -> str | None:
        """Get a human readable message if we know somethign special is going on with this vault."""
        return get_notes(self.address, chain_id=self.chain_id, protocol_name=self.get_protocol_name())

    def get_link(self, referral: str | None = None) -> str:
        """Get a link to the vault dashboard on its native site.

        - By default, give RouteScan link

        :param referral:
            Optional referral code to append to the URL.

        :return:
            URL string
        """
        return f"https://routescan.io/address/{self.vault_address}"
