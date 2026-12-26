"""CCXT-Compatible Wrapper for GMX Protocol.

This module provides a CCXT-compatible synchronous interface for accessing GMX protocol
market data and trading functionality.

Example usage::

    from web3 import Web3
    from eth_defi.gmx.config import GMXConfig
    from eth_defi.gmx.ccxt import GMX

    # Initialize
    web3 = Web3(Web3.HTTPProvider("https://arb1.arbitrum.io/rpc"))
    config = GMXConfig(web3)
    gmx = GMX(config)

    # Fetch OHLCV data (CCXT-style)
    ohlcv = gmx.fetch_ohlcv("ETH/USD", "1h", limit=100)

.. note::
    GMX protocol does not provide volume data in candlesticks, so volume
    will always be 0 in the returned OHLCV arrays.
"""

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

from ccxt.base.errors import (
    BaseError,
    ExchangeError,
    ExchangeNotAvailable,
    InvalidOrder,
    NotSupported,
    OrderNotFound,
)
from eth_utils import to_checksum_address
from web3.exceptions import ContractLogicError, Web3RPCError

from eth_defi.ccxt.exchange_compatible import ExchangeCompatible
from eth_defi.chain import get_chain_name
from eth_defi.gmx.api import GMXAPI
from eth_defi.gmx.cache import GMXMarketCache
from eth_defi.gmx.ccxt.cancel_helpers import (
    build_cancel_order_response,
    resolve_order_id,
)
from eth_defi.gmx.ccxt.order_key_cache import OrderKeyCache, OrderKeyRecord
from eth_defi.gmx.ccxt.properties import describe_gmx
from eth_defi.gmx.ccxt.validation import _validate_ohlcv_data_sufficiency
from eth_defi.gmx.config import GMXConfig
from eth_defi.gmx.core.abi_named import reader_named_output
from eth_defi.gmx.symbols import DEPRECATED_MARKET_TOKENS, SYMBOL_NORMALISE
from eth_defi.gmx.collateral_routing import (
    assign_usdc_routed_symbols,
    calculate_swap_min_output,
    get_usdc_route,
    get_usdc_route_for_market_tokens,
    get_usdc_route_from_market,
    is_zero_open_interest_cap,
)
from eth_defi.gmx.market_guards import filter_zero_open_interest_cap_markets
from eth_defi.gmx.constants import (
    DECREASE_POSITION_SWAP_TYPES,
    DEFAULT_GAS_CRITICAL_THRESHOLD_USD,
    DEFAULT_GAS_ESTIMATE_BUFFER,
    DEFAULT_GAS_MONITOR_ENABLED,
    DEFAULT_GAS_RAISE_ON_CRITICAL,
    DEFAULT_GAS_WARNING_THRESHOLD_USD,
    GMX_MIN_COST_USD,
    GMX_SUPPORTED_CHAINS,
    PRECISION,
    _MIN_LOG_CHUNK_BLOCKS,
)
from eth_defi.gmx.contracts import (
    get_contract_addresses,
    get_datastore_contract,
    get_reader_contract,
    get_token_address_normalized,
)
from eth_defi.gmx.keys import is_market_disabled_key
from eth_defi.revert_reason import fetch_transaction_revert_reason
from eth_defi.gmx.core.markets import Markets
from eth_defi.gmx.core.open_positions import GetOpenPositions
from eth_defi.gmx.core.oracle import OraclePrices
from eth_defi.gmx.precision import cap_size_delta_to_position, is_raw_usd_amount
from eth_defi.gmx.errors import decode_gmx_revert_selector
from eth_defi.gmx.events import (
    OrderExecutionResult,
    _get_event_emitter_contract,
    decode_error_reason,
    decode_gmx_event,
    decode_gmx_events,
    extract_order_execution_result,
    extract_order_key_from_receipt,
)
from eth_defi.gmx.gas_refusal import GasRefusalProof, GasRejectedOrder, GMXPreflightGasError
from eth_defi.gmx.gas_monitor import (
    GasMonitorConfig,
    GMXGasMonitor,
)
from eth_defi.gmx.graphql.client import GMXSubsquidClient
from eth_defi.gmx.order.cancel_order import CancelOrder
from eth_defi.gmx.order.pending_orders import PendingOrder, fetch_pending_orders
from eth_defi.gmx.order.sltp_order import SLTPEntry, SLTPOrder, SLTPParams
from eth_defi.gmx.order_tracking import check_order_status, is_order_pending
from eth_defi.gmx.retry import GMXAPIUnavailable
from eth_defi.gmx.trading import GMXTrading
from eth_defi.gmx.ccxt._position_metrics import safe_liquidation_price
from eth_defi.gmx.ccxt.token_symbols import (
    resolve_market_token_symbol,
    token_symbols_by_address,
)
from eth_defi.gmx.utils import convert_raw_price_to_usd
from eth_defi.hotwallet import HotWallet
from eth_defi.provider.fallback import ExtraValueError, get_fallback_provider
from eth_defi.provider.log_block_range import get_logs_max_block_range
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.event_reader.multicall_batcher import get_multicall_contract
from eth_defi.gmx.lagoon.wallet import LagoonGMXTradingWallet
from eth_defi.token import fetch_erc20_details

logger = logging.getLogger(__name__)

#: Maps GMX order type integers to human-readable names for position-close events.
_GMX_ORDER_TYPE_NAMES: dict[int, str] = {
    4: "market_decrease",
    5: "limit_decrease",
    6: "stop_loss",
    7: "liquidation",
}


def _get_logs_adaptive(web3, address: str, from_block: int, to_block: int) -> list:
    """Fetch eth_getLogs, splitting into smaller sub-ranges when the log-count limit is exceeded.

    Some RPC providers (e.g. Alchemy) cap the number of log *entries* per query at 10,000
    regardless of the block range.  When the GMX EventEmitter is busy a single 10,000-block
    chunk can contain more than 10,000 events, causing the provider to return an error instead
    of truncating results.

    This helper catches that error and recursively bisects the block range until each
    sub-range fits within the provider limit.

    :param web3: Web3 instance.
    :param address: Contract address to filter logs by.
    :param from_block: Start block (inclusive).
    :param to_block: End block (inclusive).
    :returns: Combined list of log entries across all sub-ranges.
    :raises ExtraValueError: Re-raised when the range is already at the minimum and still overflows.
    """
    try:
        return web3.eth.get_logs(
            {
                "address": address,
                "fromBlock": from_block,
                "toBlock": to_block,
            }
        )
    except ExtraValueError as exc:
        payload = exc.args[0] if exc.args else {}
        msg = payload.get("message", "") if isinstance(payload, dict) else str(payload)
        if "exceeds limit" in msg and to_block > from_block and (to_block - from_block) >= _MIN_LOG_CHUNK_BLOCKS:
            mid = (from_block + to_block) // 2
            logger.debug(
                "Log count exceeded for blocks %d-%d, bisecting at block %d",
                from_block,
                to_block,
                mid,
            )
            left = _get_logs_adaptive(web3, address, from_block, mid)
            right = _get_logs_adaptive(web3, address, mid + 1, to_block)
            return left + right
        raise


def _scan_logs_chunked_for_trade_action(
    web3,
    event_emitter: str,
    order_key: bytes,
    order_key_hex: str,
    from_block: int,
    to_block: int,
) -> dict | None:
    """Scan EventEmitter logs in chunks for order execution event.

    Uses chunked queries to avoid RPC timeouts on large block ranges.

    :param web3:
        Web3 instance
    :param event_emitter:
        EventEmitter contract address
    :param order_key:
        The 32-byte order key to search for
    :param order_key_hex:
        The order key as hex string (with 0x prefix)
    :param from_block:
        Start block for scanning
    :param to_block:
        End block for scanning
    :return:
        trade_action dict if found, None otherwise
    """
    chunk_size = get_logs_max_block_range(web3)
    total_blocks = to_block - from_block + 1

    if total_blocks <= 0:
        return None

    logger.debug(
        "Scanning %d blocks for order %s in chunks of %d",
        total_blocks,
        order_key_hex[:18],
        chunk_size,
    )

    for chunk_start in range(from_block, to_block + 1, chunk_size):
        chunk_end = min(chunk_start + chunk_size - 1, to_block)

        logger.debug(
            "Scanning blocks %d-%d for order %s",
            chunk_start,
            chunk_end,
            order_key_hex[:18],
        )

        try:
            logs = _get_logs_adaptive(web3, event_emitter, chunk_start, chunk_end)

            for log in logs:
                try:
                    event = decode_gmx_event(web3, log)
                    if not event:
                        continue

                    if event.event_name not in (
                        "OrderExecuted",
                        "OrderCancelled",
                        "OrderFrozen",
                    ):
                        continue

                    # Check if this event matches our order_key
                    event_order_key = event.topic1 or event.get_bytes32("key")
                    if event_order_key != order_key:
                        continue

                    # Found our order's execution event
                    logger.debug(
                        "Found %s event for order %s in block %d via chunked scan",
                        event.event_name,
                        order_key_hex[:18],
                        log["blockNumber"],
                    )

                    # Build trade_action dict from event
                    order_type = event.get_uint("orderType")
                    _raw_reason_bytes = event.get_bytes("reasonBytes") if event.event_name in ("OrderCancelled", "OrderFrozen") else None
                    _decoded_reason = decode_error_reason(_raw_reason_bytes) if _raw_reason_bytes else None
                    trade_action = {
                        "eventName": event.event_name,
                        "orderKey": order_key_hex,
                        "isLong": event.get_bool("isLong"),
                        "orderType": order_type,
                        "reason": _decoded_reason,
                        "reasonBytes": _raw_reason_bytes.hex() if _raw_reason_bytes else "",
                        "transaction": {
                            "hash": log["transactionHash"].hex() if isinstance(log["transactionHash"], bytes) else log["transactionHash"],
                        },
                    }

                    logger.info(
                        "EventEmitter trade_action for order %s: eventName=%s, orderType=%s, isLong=%s, available_uint_keys=%s, available_bool_keys=%s",
                        order_key_hex[:18],
                        event.event_name,
                        order_type,
                        event.get_bool("isLong"),
                        list(event.uint_items.keys()),
                        list(event.bool_items.keys()),
                    )

                    # Get execution price if available
                    if event.event_name == "OrderExecuted":
                        exec_price = event.get_uint("executionPrice")
                        if exec_price:
                            trade_action["executionPrice"] = str(exec_price)

                    return trade_action

                except Exception as e:
                    logger.debug("Error decoding log: %s", e)
                    continue

        except Exception as e:
            logger.warning(
                "Error scanning blocks %d-%d for order %s: %s",
                chunk_start,
                chunk_end,
                order_key_hex[:18],
                e,
            )
            # Continue to next chunk - partial failure is acceptable

    return None


def _derive_side_from_trade_action(trade_action: dict) -> str | None:
    """Derive CCXT order side from trade action data.

    Uses ``orderType`` and ``isLong`` fields to reverse-map the side
    that was used when the order was originally created.

    Mapping (reverse of ``create_order()`` logic):

    - MarketIncrease (2) + long  -> ``"buy"``  (opening long)
    - MarketIncrease (2) + short -> ``"sell"`` (opening short)
    - MarketDecrease (3) + long  -> ``"sell"`` (closing long)
    - MarketDecrease (3) + short -> ``"buy"``  (closing short)

    :param trade_action:
        Dict from Subsquid or EventEmitter with ``orderType`` and ``isLong`` fields.
    :return:
        ``"buy"`` or ``"sell"`` if derivable, ``None`` otherwise.
    """
    order_type = trade_action.get("orderType")
    is_long = trade_action.get("isLong")

    if order_type is None or is_long is None:
        return None

    # Coerce to int in case it comes as string from some sources
    try:
        order_type = int(order_type)
    except (ValueError, TypeError):
        return None

    if order_type == 2:  # MarketIncrease
        return "buy" if is_long else "sell"
    elif order_type == 3:  # MarketDecrease
        return "sell" if is_long else "buy"

    return None


def _block_timestamp_ms(web3: "Web3", block_number: int | None) -> int | None:
    """Return block-creation epoch milliseconds for ``block_number``, or ``None``.

    Used to build synthetic CCXT-order dicts in the cache-miss path of
    :meth:`GMX.fetch_order` after a bot restart. Falling back to ``None`` on
    any failure keeps the order construction non-fatal — downstream consumers
    (e.g. the freqtrade wrapper) already handle ``timestamp=None`` safely.

    :param web3: Connected :class:`web3.Web3` instance.
    :param block_number: Block number to look up. ``None`` or ``0`` returns
        ``None`` without making an RPC call.
    :returns: ``block.timestamp * 1000`` in epoch milliseconds, or ``None`` if
        ``block_number`` is falsy or the RPC call fails.
    :raises: Never — RPC failures are logged at debug and return ``None``.
    """
    if not block_number:
        return None
    try:
        block = web3.eth.get_block(block_number)
        return int(block["timestamp"]) * 1000
    except Exception as e:  # noqa: BLE001 — fetch_order must never raise here
        logger.debug("_block_timestamp_ms: get_block(%s) failed: %s", block_number, e)
        return None


def _positive_raw_price(raw_price) -> float | None:
    """Parse a raw GMX price, treating the indexer's ``"0"`` placeholder as missing.

    :class:`~eth_defi.gmx.graphql.client.GMXSubsquidClient` serialises an absent
    ``executionPrice`` as ``"0"``. A real GMX fill or trigger price is never
    zero, and letting the placeholder through reported "unknown" as a fill price
    of 0 (or hid it behind a truthy string check).

    :param raw_price: Raw price from the indexer, in GMX 30-decimal format
    :return: The price as a float, or ``None`` when it is missing or zero
    """
    if raw_price is None or raw_price == "":
        return None
    try:
        price = float(raw_price)
    except (TypeError, ValueError):
        return None
    return price if price > 0 else None


def _resolve_reduce_only_size_delta_usd(
    *,
    requested_size_usd: float,
    gmx_position: dict,
    full_close_tolerance: float = 0.995,
) -> float | int:
    """Resolve the GMX ``sizeDeltaUsd`` for a reduce-only close.

    Background. Freqtrade's stock ``execute_trade_exit`` calls
    ``exchange.create_order(..., amount=Trade.amount, reduceOnly=True, ...)``
    without forwarding a ``sub_trade_amt`` CCXT parameter. The GMX adapter
    therefore must decide the on-chain decrease size from the ``amount``
    Freqtrade passes (translated to USD by the caller before this helper is
    invoked), NOT from the external GMX net position size — otherwise a
    logical per-trade close flattens the entire on-chain position when
    multiple Freqtrade trades share a single GMX market position (the
    same-pair NT-HEDGING parity case shipped in the
    ``feat/orchestrator-live-independent-same-pair`` work upstream of this
    fix).

    Three cases.

    * ``actual_size_usd <= 0`` (invalid / closed) — return ``requested_size_usd``
      unchanged; the calling create_order path will surface the
      ``InvalidDecreaseOrderSize`` revert if it really is invalid.
    * ``requested_size_usd >= actual_size_usd * full_close_tolerance`` (the
      caller is effectively asking for the whole position) — return the
      raw uint256 ``position_size_usd_raw`` if available, else
      ``actual_size_usd``. Preserves the historical dust-prevention behaviour
      for true full closes (avoids ``int(float * 10^30)`` overshoot causing
      GMX ``InvalidDecreaseOrderSize`` reverts).
    * Otherwise — return ``min(requested_size_usd, actual_size_usd)``. The
      ``min`` caps the request at the actual on-chain size so a bug in the
      caller can never over-reduce a position; ``cap_size_delta_to_position``
      later in ``create_order`` keeps a final safety net.

    :param requested_size_usd: The amount the Freqtrade caller asked to
        decrease, already translated to USD (``amount * price``).
    :param gmx_position: Dict from ``GetOpenPositions`` with at least
        ``position_size`` (float USD) and optionally
        ``position_size_usd_raw`` (uint256 with 30 decimals).
    :param full_close_tolerance: Fraction of ``actual_size_usd`` at or above
        which the request is treated as a full close. Default ``0.995`` —
        ie. the caller must request at least 99.5% of the on-chain size to
        get the dust-preventing raw int substitution.
    :returns: The ``sizeDeltaUsd`` value the GMX order builder should use.
        May be a ``float`` (USD) or a ``int`` (raw uint256, 30 decimals);
        downstream ``_format_size_info`` already handles both.
    """
    actual_size_usd = float(gmx_position.get("position_size", 0.0) or 0.0)
    actual_size_usd_raw = int(gmx_position.get("position_size_usd_raw", 0) or 0)
    if actual_size_usd <= 0:
        return requested_size_usd
    if requested_size_usd >= actual_size_usd * full_close_tolerance:
        return actual_size_usd_raw if actual_size_usd_raw > 0 else actual_size_usd
    return min(requested_size_usd, actual_size_usd)


def _resolve_reduce_only_requested_size_usd(
    *,
    close_amount: float,
    gmx_position: dict,
    current_price: float,
) -> float:
    """Resolve the USD basis for a reduce-only close request.

    Background — the ~1% token-dust incident. GMX's on-chain
    ``position.sizeInUsd`` (surfaced here as ``gmx_position["position_size"]``)
    is an ENTRY-priced invariant: it is set when the position is
    opened/increased and never re-marks to the current price. Pricing the
    Freqtrade-requested ``close_amount`` at the CURRENT market price (the
    pre-fix behaviour) therefore compares two values on different price
    bases whenever price has moved since entry. A short in profit (price
    fell) or a long in loss (price also fell) both understate
    ``requested_size_usd`` relative to ``position_size``, so a genuine
    100%-of-tokens close can compute to *below*
    ``position_size * full_close_tolerance`` and get misclassified as a
    PARTIAL close by :func:`_resolve_reduce_only_size_delta_usd` — GMX then
    reduces the position only proportionally, leaving token dust
    approximately equal to the price-move percentage.

    Repricing the request at ENTRY price instead removes the basis
    mismatch entirely: a full-token close now computes to ~=
    ``position_size`` regardless of how far price has moved since entry. It
    is also decimals-free — no on-chain raw-int / token-decimals bookkeeping
    is required, because both sides of the ratio evaluated in
    :func:`_resolve_reduce_only_size_delta_usd` are then expressed in the
    same entry-priced USD space that ``position_size`` already uses. A
    genuine partial close (DCA ``sub_trade_amt``, or a same-pair sibling
    logical trade) is unaffected: it still resolves to
    ``close_amount * entry_price``, which is the correct pro-rata
    ``sizeDeltaUsd`` in GMX's entry-priced ``sizeInUsd`` space.

    Falls back to ``current_price`` when ``gmx_position["entry_price"]`` is
    missing, ``None``, or ``0`` — this must never raise or block the close;
    a missing entry price only means we lose the repricing benefit for that
    one order, not that the order should fail.

    :param close_amount: The token amount being closed — the CCXT caller's
        authoritative close size (``sub_trade_amt`` if set, else the full
        requested ``amount``).
    :param gmx_position: Dict from ``GetOpenPositions``. Uses
        ``entry_price`` (float USD/token) when present and truthy.
    :param current_price: The current/order price already resolved by the
        caller (from the order ``price`` or a ticker fetch), used only as
        the fallback basis.
    :returns: ``close_amount`` priced in USD — at entry price when
        available, else at ``current_price``.
    """
    entry_price = gmx_position.get("entry_price")
    if not entry_price:
        logger.debug(
            "_resolve_reduce_only_requested_size_usd: entry_price missing/zero on gmx_position (%s) — falling back to current_price=%s",
            entry_price,
            current_price,
        )
        entry_price = current_price
    return close_amount * entry_price


def _resolve_close_order_filled_amount(
    *,
    requested_amount: float,
    size_delta_usd: float | None,
    execution_price: float | None,
    gmx_position: dict | None,
    full_close_tolerance: float = 0.995,
) -> float:
    """Resolve the ``filled`` / ``amount`` value reported in a close-order CCXT response.

    Background. The GMX close-order response previously reported
    ``size_delta_usd / execution_price`` for both ``filled`` and ``amount``.
    That value is the *post-execution* base-currency amount derived from
    on-chain ``sizeInTokens``, which differs from the Freqtrade-requested
    ``amount`` by a few wei because GMX price impact + integer rounding
    shift the fill price slightly relative to the signal price the caller
    used to size the trade.

    For partial closes that token-derived value is correct — Freqtrade
    needs the accurate base-currency delta to keep its wallet view aligned
    with the on-chain position.

    For full closes it is destructive. Freqtrade's
    :func:`freqtrade.persistence.trade_model.Trade.update_trade` calls
    ``isclose(filled, amount, abs_tol=1e-14)`` to decide whether the close
    was full or partial. The wei-level gap blows that tolerance — Freqtrade
    marks the successful full close as a PARTIAL fill, keeps
    ``Trade.is_open = True`` with a dust residual base amount, and
    re-fires ``should_exit`` on the next tick, triggering a 6-minute
    dust-close retry via the Subsquid event-scanner fallback. Live
    evidence: LINK trade #8 on 2026-05-22 closed at 01:37 for 0.30608767
    LINK then again at 01:43 for 0.00107856 LINK dust.

    Decision matrix.

    * ``size_delta_usd`` falsy or ``execution_price`` falsy / None →
      return ``requested_amount``. No token-derived value possible.
    * ``gmx_position`` is None or ``position_size`` ≤ 0 →
      return ``requested_amount``. We can't compare against actual size.
    * Full close (``size_delta_usd >= actual_size_usd × full_close_tolerance``) →
      return ``requested_amount``. Keeps ``filled == amount`` exactly so
      Freqtrade sees a full fill.
    * Partial close → return ``size_delta_usd / execution_price``
      (token-derived). Preserves the wallet-sync behaviour.

    Complement to :func:`_resolve_reduce_only_size_delta_usd` — that helper
    fixes the *sizing* (entry into ``create_order``), this one fixes the
    *reporting* (close-order response). Both are required for correct
    same-pair NT-HEDGING parity behaviour in the
    ``feat/orchestrator-live-independent-same-pair`` work upstream of this
    fix.

    :param requested_amount: The Freqtrade-requested ``amount`` (in base
        currency). For DCA closes, callers should pass
        ``params.get("sub_trade_amt") or amount`` so the authoritative
        partial value flows through.
    :param size_delta_usd: The USD size delta of the executed close, as
        reported by the keeper trade-action event (post price-impact).
        May be ``0.0`` / ``None`` when the order was already closed via
        the Subsquid fallback paths (synthetic responses).
        Must already be normalised to a float — **not** a raw 1e30-scaled
        integer. The caller passes the value decoded from the confirmed
        trade-action event, not the possibly-raw figure used to build the
        on-chain order.
    :param execution_price: The on-chain executed price in USD per base
        currency. May be ``None`` when no execution event was found.
    :param gmx_position: The ``GetOpenPositions`` dict for the position
        being closed, or ``None`` if the position was already gone. Must
        contain at least ``position_size`` (float USD) when not None.
    :param full_close_tolerance: Fraction of ``actual_size_usd`` at or
        above which the close is treated as full. Default ``0.995``
        mirrors :func:`_resolve_reduce_only_size_delta_usd`.
    :returns: The base-currency amount to report in the CCXT response's
        ``filled`` and ``amount`` fields.
    """
    # Fallback: no token-derived value possible.
    if not size_delta_usd or not execution_price:
        return requested_amount

    # The caller supplied no token amount at all — it sized the order in USD via
    # ``size_usd`` instead. Returning ``requested_amount`` here would report
    # ``filled=0``/``amount=0`` for an order that did execute. Zero is never a
    # truthful fill report, so derive the amount from the executed size.
    #
    # This sits ahead of the ``gmx_position is None`` fallback, so it also covers
    # USD-sized OPENS (``amount=0`` plus ``size_usd`` — "Approach 2" in
    # :meth:`GMX.create_order`), where ``_gmx_position`` has been popped. That is
    # intentional: those opens previously reported zero too. Opens that pass a
    # token ``amount`` still fall through and echo it unchanged.
    if not requested_amount:
        return size_delta_usd / execution_price

    # Fallback: no comparable on-chain position.
    if gmx_position is None:
        return requested_amount

    actual_size_usd = float(gmx_position.get("position_size", 0.0) or 0.0)
    if actual_size_usd <= 0:
        return requested_amount

    # Full-close path: return the FT-requested amount so Freqtrade's
    # isclose(filled, amount) check sees an exact match.
    if size_delta_usd >= actual_size_usd * full_close_tolerance:
        return requested_amount

    # Partial-close path: return the token-derived value (wallet-sync).
    return size_delta_usd / execution_price


class GMX(ExchangeCompatible):
    """
    CCXT-compatible wrapper for GMX protocol market data and trading.

    This class provides a familiar CCXT-style interface for interacting with
    GMX protocol, implementing synchronous methods and data structures that match
    CCXT conventions. This allows traders to use GMX with minimal changes to
    existing CCXT-based trading systems.

    **Market Data Methods:**

    - ``load_markets()`` / ``fetch_markets()`` - Get all available markets
    - ``fetch_ticker(symbol)`` - Get current price and 24h stats for one market
    - ``fetch_tickers(symbols)`` - Get ticker data for multiple markets
    - ``fetch_ohlcv(symbol, timeframe)`` - Get candlestick/OHLCV data
    - ``fetch_trades(symbol, since, limit)`` - Get recent public trades
    - ``fetch_currencies()`` - Get token metadata (decimals, addresses)
    - ``fetch_time()`` - Get blockchain time
    - ``fetch_status()`` - Check API operational status

    **Open Interest & Funding:**

    - ``fetch_open_interest(symbol)`` - Current open interest
    - ``fetch_open_interest_history(symbol, timeframe, since, limit)`` - Historical OI
    - ``fetch_open_interests(symbols)`` - Batch OI fetch
    - ``fetch_funding_rate(symbol)`` - Current funding rate
    - ``fetch_funding_rate_history(symbol, since, limit)`` - Historical funding

    **Trading Methods:**

    - ``fetch_balance()`` - Get account token balances
    - ``fetch_open_orders(symbol)`` - List open positions as orders
    - ``fetch_my_trades(symbol, since, limit)`` - User trade history
    - ``create_order(symbol, type, side, amount, price, params)`` - Create and execute order (requires wallet)
    - ``create_market_buy_order(symbol, amount, params)`` - Open long position
    - ``create_market_sell_order(symbol, amount, params)`` - Open short position
    - ``create_limit_order(symbol, side, amount, price, params)`` - Create limit order (behaves as market)

    **Position Management:**

    - ``fetch_positions(symbols)`` - Get detailed position information with metrics
    - ``set_leverage(leverage, symbol)`` - Configure leverage settings
    - ``fetch_leverage(symbol)`` - Query leverage configuration

    **GMX Limitations:**

    - No ``fetch_order_book()`` - GMX uses liquidity pools, not order books
    - No ``cancel_order()`` - GMX orders execute immediately or revert
    - No ``fetch_order()`` - Orders execute immediately via keeper system
    - Volume data not available in OHLCV
    - 24h high/low calculated from recent OHLCV data
    - Trades derived from position change events
    - Balance "used" amount not calculated (shown as 0.0)
    - Order creation requires wallet parameter during initialization

    :ivar config: GMX configuration object
    :vartype config: GMXConfig
    :ivar api: GMX API client for market data
    :vartype api: GMXAPI
    :ivar web3: Web3 instance for blockchain queries
    :vartype web3: Web3
    :ivar subsquid: Subsquid GraphQL client for historical data
    :vartype subsquid: GMXSubsquidClient
    :ivar markets: Dictionary of available markets (populated by load_markets)
    :vartype markets: Dict[str, Any]
    :ivar timeframes: Supported timeframe intervals
    :vartype timeframes: Dict[str, str]
    :ivar markets_loaded: Flag indicating if markets have been loaded
    :vartype markets_loaded: bool
    """

    # GMX markets that should be skipped due to deprecated or unsupported feeds
    EXCLUDED_SYMBOLS: set[str] = {
        "BTC2",
        "ETH2",
        "GMX2",
        "SOL2",
        "ARB2",
        "APE_DEPRECATED",
    }

    @property
    def _is_lagoon_mode(self) -> bool:
        """Return ``True`` when the exchange operates through a Lagoon vault.

        Detected by checking if the wallet is a
        :class:`~eth_defi.gmx.lagoon.wallet.LagoonGMXTradingWallet`.
        """
        return isinstance(getattr(self, "wallet", None), LagoonGMXTradingWallet)

    @property
    def _gas_payer_address(self) -> str:
        """Return the address that pays gas fees.

        In Lagoon mode this is the asset manager, not the Safe.
        """
        return getattr(self.wallet, "gas_address", self.wallet.address)

    @property
    def _gas_simulation_address(self) -> str:
        """Return the address to use as ``from`` in gas estimation simulations.

        Gas estimation runs ``eth_estimateGas`` which simulates the full call
        including ERC-20 token transfers.  In Lagoon mode the inner call is
        executed *from the Safe* (via ``performCall``), so the Safe must be used
        as the simulated sender — otherwise the simulation sees the asset manager
        address (which holds no USDC collateral) and fails with
        ``ERC20: transfer amount exceeds balance``.

        For non-Lagoon wallets the gas payer and the simulation address are the
        same, so we fall back to :attr:`_gas_payer_address`.
        """
        return self.wallet.address

    def __init__(
        self,
        config: GMXConfig | None = None,
        params: dict | None = None,
        subsquid_endpoint: str | None = None,
        wallet: HotWallet | None = None,
        price_sanity_config: "PriceSanityCheckConfig | None" = None,
        **kwargs,
    ):
        """
        Initialize the CCXT wrapper with GMX configuration.

        Supports two initialization styles:

        1. CCXT-style (recommended)::

            gmx = GMX(
                params={
                    "rpcUrl": "https://arb1.arbitrum.io/rpc",
                    "privateKey": "0x...",  # Optional - for trading
                    "chainId": 42161,  # Optional - auto-detected from RPC
                    "subsquidEndpoint": "...",  # Optional
                    "wallet": wallet_object,  # Optional - alternative to privateKey
                    "verbose": True,  # Optional - enable debug logging
                    "requireMultipleProviders": True,  # Optional - enforce fallback support
                    "referralCode": "tano",  # Optional - GMX referral code for fee discounts
                }
            )

        2. Legacy-style (backward compatible)::

            gmx = GMX(config=config, wallet=wallet, subsquid_endpoint="...")

        :param config: GMXConfig object (legacy) or parameters dict (if passed as first arg)
        :type config: GMXConfig | dict | None
        :param params: CCXT-style parameters dictionary
        :type params: dict | None
        :param subsquid_endpoint: Optional Subsquid GraphQL endpoint URL (legacy only)
        :type subsquid_endpoint: str | None
        :param wallet: HotWallet for transaction signing (legacy only)
        :type wallet: HotWallet | None
        :param price_sanity_config: Configuration for price sanity checks (optional)
        :type price_sanity_config: PriceSanityCheckConfig | None
        """
        # Handle positional arguments and mixed usage
        # If the first argument 'config' is actually a dict, treat it as params
        self.markets_loaded = None
        if isinstance(config, dict):
            params = config
            config = None

        # Store price sanity config (will be initialized in _init_common if None)
        self._price_sanity_config = price_sanity_config

        # Initialize oracle prices instance (will be lazily created when needed)
        self._oracle_prices_instance = None

        # Prepare kwargs for CCXT base class
        # CCXT expects 'config' to be a dict of parameters if provided
        ccxt_kwargs = kwargs.copy()
        if params:
            ccxt_kwargs.update(params)

        # Initialize CCXT base class
        # We do NOT pass GMXConfig object to super().__init__ as it expects a dict
        # Note: CCXT may try to access properties during init, so we need config set first
        try:
            super().__init__(config=ccxt_kwargs)
        except ValueError as e:
            # CCXT tries to access oracle_prices property during init, which may fail
            # if config isn't set yet. This is OK - we'll set it properly below.
            if "Cannot access oracle prices" not in str(e):
                raise

        # Detect initialization style and route to appropriate method
        if params:
            # CCXT-style: dictionary parameters
            self._init_from_parameters(params)
        elif config is not None:
            # Legacy style: GMXConfig object
            self._init_from_config(config, subsquid_endpoint, wallet)
        else:
            # No parameters - minimal initialization
            self._init_empty()

    def _init_from_parameters(self, parameters: dict):
        """Initialize from CCXT-style parameters dictionary.

        :param parameters: Dictionary with rpcUrl, privateKey, chainId, etc.
        :type parameters: dict
        """
        # Extract parameters
        self._rpc_url = parameters.get("rpcUrl", "")
        self._private_key = parameters.get("privateKey", "")
        self._subsquid_endpoint = parameters.get("subsquidEndpoint")
        self._chain_id_override = parameters.get("chainId")
        self._wallet = parameters.get("wallet")
        self._verbose = parameters.get("verbose", False)
        self.execution_buffer = parameters.get("executionBuffer", 2.2)
        self.default_slippage = parameters.get("defaultSlippage", 0.003)  # 0.3% default
        self._require_multiple_providers = parameters.get("requireMultipleProviders", False)
        self._oracle_prices_instance = None

        # Referral code — human-readable string up to 32 chars (e.g. "tano").
        # Stored as bytes32 and embedded in every on-chain order for fee discounts.
        referral_code_str = parameters.get("referralCode")
        if referral_code_str:
            from eth_defi.event_reader.conversion import convert_string_to_bytes32

            self._referral_code: bytes | None = convert_string_to_bytes32(referral_code_str)
            logger.info("GMX referral code configured: %s", referral_code_str)
        else:
            self._referral_code = None

        # Configure verbose logging if requested
        if self._verbose:
            self._configure_verbose_logging()

        # Create web3 instance from RPC URL
        if not self._rpc_url:
            keys = parameters.keys()
            raise ValueError(f"rpcUrl is required in parameters - we got keys: {keys}")

        # Log detected RPC providers (space-separated format)
        rpc_urls = [u for u in self._rpc_url.split() if u and not u.startswith("mev+")]
        logger.info("RPC configuration: %d provider(s) detected", len(rpc_urls))

        # Create web3 with multi-provider support
        self.web3 = create_multi_provider_web3(self._rpc_url)

        # Validate provider count if required
        if self._require_multiple_providers:
            fallback = get_fallback_provider(self.web3)
            if len(fallback.providers) < 2:
                raise ValueError(f"GMX CCXT requires at least 2 providers for proper fallback functionality, but only {len(fallback.providers)} provider(s) configured. Set requireMultipleProviders=False to allow single-provider mode.")

        # Detect chain from web3 or use override
        if self._chain_id_override:
            chain_id = self._chain_id_override
        else:
            chain_id = self.web3.eth.chain_id

        chain_name = get_chain_name(chain_id).lower()

        # Validate that GMX is supported on this chain
        if chain_name not in GMX_SUPPORTED_CHAINS:
            raise ValueError(
                f"GMX not supported on chain {chain_name} (chain_id: {chain_id}). Supported chains: {list(GMX_SUPPORTED_CHAINS)}",
            )

        # Create wallet if private key provided
        if self._private_key and not self._wallet:
            self._wallet = HotWallet.from_private_key(self._private_key)
            self._wallet.sync_nonce(self.web3)

        self.wallet = self._wallet
        wallet_address = self.wallet.address if self.wallet else None

        # Warn if no wallet (view-only mode)
        if not self.wallet:
            logger.warning(
                "GMX initialized without wallet or privateKey. Running in VIEW-ONLY mode. Order creation methods will fail.",
            )

        # Create GMX config from web3 and wallet
        # Pass wallet to config so BaseOrder can access it for auto-approval
        self.config = GMXConfig(
            self.web3,
            user_wallet_address=wallet_address,
            wallet=self.wallet,
            referral_code=self._referral_code,
        )

        # Parse gas monitoring config from CCXT options
        options = parameters.get("options", {})
        self._gas_monitor_config = GasMonitorConfig(
            warning_threshold_usd=options.get("gasWarningThresholdUsd", DEFAULT_GAS_WARNING_THRESHOLD_USD),
            critical_threshold_usd=options.get("gasCriticalThresholdUsd", DEFAULT_GAS_CRITICAL_THRESHOLD_USD),
            enabled=options.get("gasMonitorEnabled", DEFAULT_GAS_MONITOR_ENABLED),
            gas_estimate_buffer=options.get("gasEstimateBuffer", DEFAULT_GAS_ESTIMATE_BUFFER),
            raise_on_critical=options.get("gasRaiseOnCritical", DEFAULT_GAS_RAISE_ON_CRITICAL),
        )

        # Initialize API and trader with gas monitoring config
        self.api = GMXAPI(self.config)
        self.trader = GMXTrading(self.config, gas_monitor_config=self._gas_monitor_config) if self.wallet else None
        self._gas_monitor: GMXGasMonitor | None = None

        # Store wallet address
        self.wallet_address = wallet_address

        # Initialize Subsquid client
        chain = self.config.get_chain()
        self.subsquid = GMXSubsquidClient(
            chain=chain,
            custom_endpoint=self._subsquid_endpoint,
        )

        # Common initialization
        self._init_common()
        self._init_order_key_cache()

    def _configure_verbose_logging(self):
        """Enable verbose logging for GMX SDK components."""
        # Set DEBUG level for all GMX-related loggers
        loggers_to_configure = [
            "eth_defi.gmx",
            "eth_defi.gmx.ccxt",
            "eth_defi.gmx.trading",
            "eth_defi.gmx.api",
            "eth_defi.gmx.config",
        ]

        for logger_name in loggers_to_configure:
            logger = logging.getLogger(logger_name)
            logger.setLevel(logging.DEBUG)

            # Add console handler if none exists
            if not logger.handlers:
                handler = logging.StreamHandler()
                handler.setLevel(logging.DEBUG)
                formatter = logging.Formatter(
                    "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
                )
                handler.setFormatter(formatter)
                logger.addHandler(handler)

    def _init_from_config(
        self,
        config: GMXConfig,
        subsquid_endpoint: str | None,
        wallet: HotWallet | None,
    ):
        """Initialize from legacy GMXConfig object.

        :param config: GMX configuration object
        :type config: GMXConfig
        :param subsquid_endpoint: Optional Subsquid endpoint
        :type subsquid_endpoint: str | None
        :param wallet: Optional wallet for trading
        :type wallet: HotWallet | None
        """
        self.config = config
        self.api = GMXAPI(config)
        self.web3 = config.web3
        self.wallet = wallet
        self.execution_buffer = 2.2  # Default execution buffer for legacy config
        self.default_slippage = 0.003  # Default 0.3% slippage
        self._oracle_prices_instance = None

        # Use default gas monitoring config for legacy initialization
        self._gas_monitor_config = GasMonitorConfig()

        # Initialize trading manager with gas monitoring config
        self.trader = GMXTrading(config, gas_monitor_config=self._gas_monitor_config) if wallet else None
        self._gas_monitor: GMXGasMonitor | None = None

        # Store wallet address
        self.wallet_address = (
            config.get_wallet_address()
            if hasattr(
                config,
                "get_wallet_address",
            )
            else None
        )

        # Initialize Subsquid client
        chain = config.get_chain()
        self.subsquid = GMXSubsquidClient(
            chain=chain,
            custom_endpoint=subsquid_endpoint,
        )

        # Common initialization
        self._init_common()
        self._init_order_key_cache()

    def _load_markets_from_graphql(self) -> dict[str, Any]:
        """Load markets from GraphQL.

        Fast market loading using SubSquid GraphQL endpoint.
        Significantly faster than RPC loading (1-2s vs 87-217s).

        Uses GMX API /tokens endpoint to fetch token metadata instead of hardcoding.

        :return: dictionary mapping unified symbols to market info
        :rtype: dict[str, Any]
        """
        try:
            market_infos = self.subsquid.get_market_infos(limit=200)
            logger.debug("Fetched %s markets from GraphQL", len(market_infos))

            # Fetch token data from GMX API
            tokens_data = self.api.get_tokens()
            logger.debug("Fetched tokens from GMX API, type: %s", type(tokens_data))

            # Build address->symbol mapping (lowercase addresses for matching)
            address_to_symbol = {}
            if isinstance(tokens_data, dict):
                # If tokens_data is a dict, extract the list of tokens
                tokens_list = tokens_data.get("tokens", [])
            elif isinstance(tokens_data, list):
                tokens_list = tokens_data
            else:
                logger.error("Unexpected tokens_data format: %s", type(tokens_data))
                tokens_list = []

            for token in tokens_list:
                if not isinstance(token, dict):
                    continue
                address = token.get("address", "").lower()
                symbol = token.get("symbol", "")
                if address and symbol:
                    address_to_symbol[address] = symbol

            logger.debug("Built address mapping for %s tokens", len(address_to_symbol))

            markets_dict = {}
            # Special wstETH market address (has WETH as index but should be treated as wstETH market)
            _special_wsteth_address = "0x0Cf1fb4d1FF67A3D8Ca92c9d6643F8F9be8e03E5".lower()

            for market_info in market_infos:
                try:
                    index_token_addr = (market_info.get("indexTokenAddress") or "").lower()
                    market_token_addr = market_info.get("marketTokenAddress", "")
                    market_token_addr_lower = market_token_addr.lower()
                    long_token_addr = (market_info.get("longTokenAddress") or "").lower()
                    short_token_addr = (market_info.get("shortTokenAddress") or "").lower()

                    # Malformed record guard: a market missing either token field
                    # would satisfy the synthetic check below via "" == "" and be
                    # silently mislabelled/dropped. Skip loudly instead — a missing
                    # market means freqtrade skips the pair (fail-safe), while a
                    # mislabelled one can misroute live orders.
                    if not long_token_addr or not short_token_addr:
                        logger.warning(
                            "GraphQL: skipping market %s with missing long/short token fields",
                            market_token_addr,
                        )
                        continue

                    # Skip known-deprecated market tokens (address-based, symbol-name alone
                    # cannot distinguish deprecated from active when both share a canonical name).
                    if market_token_addr_lower in DEPRECATED_MARKET_TOKENS:
                        logger.debug(
                            "GraphQL: skipping deprecated market token %s",
                            market_token_addr,
                        )
                        continue

                    # Skip retired pools: GMX sets both open-interest caps to 0, every
                    # open is then keeper-cancelled with MaxOpenInterestExceeded(0).
                    if is_zero_open_interest_cap(market_info.get("maxOpenInterestLong"), market_info.get("maxOpenInterestShort")):
                        logger.warning(
                            "GraphQL: skipping market %s with maxOpenInterest 0 on both sides (retired pool)",
                            market_token_addr,
                        )
                        continue

                    # Single-token markets whose collateral is USDC-routed (USDG) bypass
                    # EXCLUDED_SYMBOLS here; assign_usdc_routed_symbols() names them after
                    # the loop, once every other market's name is known.
                    usdc_route = get_usdc_route_for_market_tokens(self.config.get_chain(), long_token_addr, short_token_addr)

                    # Special case for wstETH market
                    # This market has WETH as index token but should be treated as wstETH
                    if market_token_addr_lower == _special_wsteth_address:
                        symbol_name = "wstETH"
                        # Override index token to wstETH token for correct identification
                        index_token_addr = "0x5979D7b546E38E414F7E9822514be443A4800529".lower()
                    else:
                        # Look up symbol from GMX API tokens data
                        symbol_name = address_to_symbol.get(index_token_addr)

                    if not symbol_name:
                        logger.debug(
                            "Skipping market with unknown index token: %s",
                            index_token_addr,
                        )
                        continue  # Skip unknown tokens

                    # Handle synthetic markets (where long_token == short_token)
                    # These are marked with "2" suffix (e.g., ETH2, BTC2)
                    if long_token_addr == short_token_addr:
                        symbol_name = f"{symbol_name}2"

                    # Normalise versioned symbols to canonical names (e.g. "XAUT.v2" -> "XAUT").
                    raw_symbol = symbol_name
                    symbol_name = SYMBOL_NORMALISE.get(raw_symbol, raw_symbol)
                    was_remapped = raw_symbol != symbol_name

                    # Skip excluded symbols
                    if symbol_name in self.EXCLUDED_SYMBOLS and usdc_route is None:
                        continue

                    # Use Freqtrade futures format (consistent with regular load_markets)
                    unified_symbol = f"{symbol_name}/USDC:USDC"

                    # When multiple markets share the same canonical symbol, keep the
                    # remapped/versioned market (the active replacement). Skip the
                    # un-remapped entry if a remapped entry already exists.
                    if unified_symbol in markets_dict and not was_remapped:
                        logger.debug(
                            "Skipping duplicate market %s — keeping remapped entry",
                            unified_symbol,
                        )
                        continue

                    # Calculate max leverage from minCollateralFactor
                    min_collateral_factor = market_info.get("minCollateralFactor")
                    max_leverage = 50.0  # Default
                    if min_collateral_factor:
                        max_leverage = GMXSubsquidClient.calculate_max_leverage(min_collateral_factor) or 50.0
                    # don't ask why it works
                    maintenance_margin_rate = 1.0 / max_leverage if max_leverage > 0 else 0.02

                    markets_dict[unified_symbol] = {
                        "id": symbol_name,
                        "symbol": unified_symbol,
                        "base": symbol_name,
                        "quote": "USDC",
                        "baseId": symbol_name,
                        "quoteId": "USDC",
                        "settle": "USDC",
                        "settleId": "USDC",
                        "active": True,
                        "type": "swap",
                        "spot": False,
                        "swap": True,
                        "future": True,
                        "option": False,
                        "contract": True,
                        "linear": True,
                        "inverse": False,
                        # GMX position open/close fee — required by FreqTrade's
                        # dry_run_liquidation_price() for isolated-futures short
                        # position liquidation calculations.  The GraphQL market
                        # loading path was missing these fields (present in the
                        # REST API path), causing KeyError: 'taker' when backtesting
                        # strategies with can_short=True.
                        "maker": 0.0003,
                        "taker": 0.0006,
                        "contractSize": self.parse_number("1"),
                        "precision": {
                            "amount": self.parse_number(self.parse_precision("8")),
                            "price": self.parse_number(self.parse_precision("8")),
                        },
                        "limits": {
                            "amount": {"min": None, "max": None},
                            "price": {"min": None, "max": None},
                            "cost": {"min": GMX_MIN_COST_USD, "max": None},
                            "leverage": {"min": 1.1, "max": max_leverage},
                        },
                        "maintenanceMarginRate": maintenance_margin_rate,
                        "info": {
                            "market_token": market_token_addr,
                            "index_token": index_token_addr,  # Use overridden value (e.g., wstETH token for wstETH market)
                            "long_token": market_info.get("longTokenAddress"),
                            "short_token": market_info.get("shortTokenAddress"),
                            "graphql_only": True,  # Flag to indicate this was loaded from GraphQL
                        },
                    }
                except Exception as e:
                    logger.debug(
                        "Failed to process market %s: %s",
                        market_info.get("marketTokenAddress"),
                        e,
                    )
                    continue

            self.markets = markets_dict
            self.markets_loaded = True
            self.symbols = list(self.markets.keys())

            self.markets = self._filter_datastore_disabled_markets(self.markets)
            self.markets = assign_usdc_routed_symbols(self.markets, self.config.get_chain(), self.EXCLUDED_SYMBOLS)
            self.symbols = list(self.markets.keys())
            logger.info("Loaded %s markets from GraphQL", len(self.markets))
            logger.debug("Market symbols: %s", self.symbols)
            return self.markets

        except Exception as e:
            logger.error("Failed to load markets from GraphQL: %s", e)
            # Return empty markets rather than failing completely
            self.markets = {}
            self.markets_loaded = True
            self.symbols = []
            return self.markets

    def _load_markets_from_rest_api(self) -> dict[str, Any]:
        """Load markets from GMX REST API.

        Fast market loading using GMX REST API /markets/info endpoint.
        Performance similar to GraphQL (1-2s) but uses official GMX API.

        This is now the DEFAULT loading mode as it provides:
        - Fast performance (1-2s vs 87-217s for RPC)
        - Official GMX-maintained endpoint
        - Comprehensive market data including rates and liquidity
        - isListed status for filtering

        :return: dictionary mapping unified symbols to market info
        :rtype: dict[str, Any]
        """
        try:
            # Check disk cache first
            if self._market_cache is not None:
                cached_markets = self._market_cache.get_markets("rest_api")
                if cached_markets:
                    # Re-apply SYMBOL_REMAP so stale cache entries (e.g. "XAUT.v2/USDC:USDC"
                    # written before the remap was added) are normalised on load.
                    remapped: dict = {}
                    for sym, mkt in cached_markets.items():
                        # Drop deprecated market token addresses from cache.
                        _cached_token = mkt.get("info", {}).get("market_token", "")
                        if _cached_token and _cached_token.lower() in DEPRECATED_MARKET_TOKENS:
                            logger.info(
                                "Disk cache: dropping deprecated market token %s (%s)",
                                _cached_token,
                                sym,
                            )
                            continue
                        base = sym.split("/")[0] if "/" in sym else sym
                        canonical_base = SYMBOL_NORMALISE.get(base, base)
                        if canonical_base != base:
                            canonical_sym = sym.replace(base + "/", canonical_base + "/", 1)
                            logger.info("Disk cache: remapping %s -> %s", sym, canonical_sym)
                            mkt = dict(mkt)
                            mkt["symbol"] = canonical_sym
                            remapped[canonical_sym] = mkt
                        else:
                            remapped[sym] = mkt
                    logger.info(
                        "Loaded %d markets from disk cache",
                        len(remapped),
                    )
                    # Log market_token for key pairs so stale cache entries are visible
                    for _sym in ("XAUT/USDC:USDC", "OM/USDC:USDC"):
                        if _sym in remapped:
                            _tok = remapped[_sym].get("info", {}).get("market_token", "?")
                            logger.info("Disk cache market_token for %s = %s", _sym, _tok)
                    self.markets = self._filter_datastore_disabled_markets(remapped)
                    self.markets = assign_usdc_routed_symbols(self.markets, self.config.get_chain(), self.EXCLUDED_SYMBOLS)
                    self.markets_loaded = True
                    self.symbols = list(self.markets.keys())
                    return self.markets

            # Fetch comprehensive market data from REST API
            markets_info = self.api.get_markets_info(market_tokens_data=True)
            logger.debug("Fetched markets info from REST API")

            # Fetch token metadata for symbol mapping
            tokens_data = self.api.get_tokens()
            logger.debug("Fetched tokens from GMX API")

            # Build address->symbol mapping (lowercase for matching)
            address_to_symbol = {}
            if isinstance(tokens_data, dict):
                tokens_list = tokens_data.get("tokens", [])
            elif isinstance(tokens_data, list):
                tokens_list = tokens_data
            else:
                logger.error("Unexpected tokens_data format: %s", type(tokens_data))
                tokens_list = []

            for token in tokens_list:
                if not isinstance(token, dict):
                    continue
                address = token.get("address", "").lower()
                symbol = token.get("symbol", "")
                if address and symbol:
                    address_to_symbol[address] = symbol

            logger.debug("Built address mapping for %d tokens", len(address_to_symbol))

            # Process markets from /markets/info response
            markets_dict = {}
            markets_list = markets_info.get("markets", [])

            # Special wstETH market address (has WETH as index but should be wstETH)
            _special_wsteth_address = "0x0Cf1fb4d1FF67A3D8Ca92c9d6643F8F9be8e03E5".lower()

            for market_info in markets_list:
                try:
                    # Extract addresses
                    index_token_addr = (market_info.get("indexToken") or "").lower()
                    market_token_addr = market_info.get("marketToken", "")
                    market_token_addr_lower = market_token_addr.lower()
                    long_token_addr = (market_info.get("longToken") or "").lower()
                    short_token_addr = (market_info.get("shortToken") or "").lower()

                    # Malformed record guard — see GraphQL loader; "" == "" would
                    # mislabel the market as synthetic.
                    if not long_token_addr or not short_token_addr:
                        logger.warning(
                            "REST API: skipping market %s with missing long/short token fields",
                            market_token_addr,
                        )
                        continue

                    # Skip known-deprecated market tokens before any symbol resolution.
                    if market_token_addr_lower in DEPRECATED_MARKET_TOKENS:
                        logger.debug(
                            "REST API: skipping deprecated market token %s",
                            market_token_addr,
                        )
                        continue

                    # Check if market is listed
                    is_listed = market_info.get("isListed", False)
                    if not is_listed:
                        logger.debug(
                            "Skipping unlisted market: %s",
                            market_info.get("name", market_token_addr),
                        )
                        continue

                    # Special case for wstETH market
                    if market_token_addr_lower == _special_wsteth_address:
                        symbol_name = "wstETH"
                        index_token_addr = "0x5979D7b546E38E414F7E9822514be443A4800529".lower()
                    else:
                        # Look up symbol from token metadata
                        symbol_name = address_to_symbol.get(index_token_addr)

                    if not symbol_name:
                        logger.debug(
                            "Skipping market with unknown index token: %s",
                            index_token_addr,
                        )
                        continue

                    # Handle synthetic markets (where long_token == short_token)
                    # Marked with "2" suffix (e.g., ETH2, BTC2)
                    if long_token_addr == short_token_addr:
                        symbol_name = f"{symbol_name}2"

                    # Normalise versioned symbols to canonical names (e.g. "XAUT.v2" -> "XAUT").
                    symbol_name = SYMBOL_NORMALISE.get(symbol_name, symbol_name)

                    # Skip excluded symbols. USDC-routed single-token markets (USDG) are
                    # named by assign_usdc_routed_symbols() after the loop instead.
                    usdc_route = get_usdc_route_for_market_tokens(self.config.get_chain(), long_token_addr, short_token_addr)
                    if symbol_name in self.EXCLUDED_SYMBOLS and usdc_route is None:
                        logger.debug("Skipping excluded symbol: %s", symbol_name)
                        continue

                    # Use Freqtrade futures format
                    unified_symbol = f"{symbol_name}/USDC:USDC"

                    # Calculate max leverage (default to 50x if not available)
                    max_leverage = 50.0
                    min_collateral_factor = None

                    # Try to get leverage from subsquid if available
                    # For now, use default - can enhance later with subsquid integration
                    maintenance_margin_rate = 1.0 / max_leverage if max_leverage > 0 else 0.02

                    # Extract additional data from REST API response
                    listing_date = market_info.get("listingDate")
                    open_interest_long = market_info.get("openInterestLong")
                    open_interest_short = market_info.get("openInterestShort")
                    funding_rate_long = market_info.get("fundingRateLong")
                    funding_rate_short = market_info.get("fundingRateShort")
                    borrowing_rate_long = market_info.get("borrowingRateLong")
                    borrowing_rate_short = market_info.get("borrowingRateShort")
                    net_rate_long = market_info.get("netRateLong")
                    net_rate_short = market_info.get("netRateShort")
                    available_liquidity_long = market_info.get("availableLiquidityLong")
                    available_liquidity_short = market_info.get("availableLiquidityShort")
                    pool_amount_long = market_info.get("poolAmountLong")
                    pool_amount_short = market_info.get("poolAmountShort")

                    # Build CCXT-compatible market structure
                    markets_dict[unified_symbol] = {
                        "id": symbol_name,
                        "symbol": unified_symbol,
                        "base": symbol_name,
                        "quote": "USDC",
                        "baseId": symbol_name,
                        "quoteId": "USDC",
                        "settle": "USDC",
                        "settleId": "USDC",
                        "active": is_listed,  # Use isListed from API
                        "type": "swap",
                        "spot": False,
                        "swap": True,
                        "future": True,
                        "option": False,
                        "contract": True,
                        "linear": True,
                        "contractSize": self.parse_number("1"),
                        "precision": {
                            "amount": self.parse_number(self.parse_precision("8")),
                            "price": self.parse_number(self.parse_precision("8")),
                        },
                        "limits": {
                            "amount": {"min": None, "max": None},
                            "price": {"min": None, "max": None},
                            "cost": {"min": GMX_MIN_COST_USD, "max": None},
                            "leverage": {"min": 1.1, "max": max_leverage},
                        },
                        "maintenanceMarginRate": maintenance_margin_rate,
                        "info": {
                            # Original fields (backwards compatible)
                            "market_token": market_token_addr,
                            "index_token": index_token_addr,
                            "long_token": long_token_addr,
                            "short_token": short_token_addr,
                            "min_collateral_factor": min_collateral_factor,
                            "max_leverage": max_leverage,
                            "rest_api_mode": True,  # Flag to indicate REST API mode
                            # New fields from REST API
                            "is_listed": is_listed,
                            "listing_date": listing_date,
                            "open_interest_long": open_interest_long,
                            "open_interest_short": open_interest_short,
                            "funding_rate_long": funding_rate_long,
                            "funding_rate_short": funding_rate_short,
                            "borrowing_rate_long": borrowing_rate_long,
                            "borrowing_rate_short": borrowing_rate_short,
                            "net_rate_long": net_rate_long,
                            "net_rate_short": net_rate_short,
                            "available_liquidity_long": available_liquidity_long,
                            "available_liquidity_short": available_liquidity_short,
                            "pool_amount_long": pool_amount_long,
                            "pool_amount_short": pool_amount_short,
                        },
                    }

                except Exception as e:
                    logger.debug(
                        "Failed to process market %s: %s",
                        market_info.get("marketToken"),
                        e,
                    )
                    continue

            self.markets = markets_dict
            self.markets_loaded = True
            self.symbols = list(self.markets.keys())

            # Empty discovery responses must not poison the cache for its full TTL.
            if self._market_cache is not None and markets_dict:
                try:
                    self._market_cache.set_markets(
                        markets_dict,
                        "rest_api",
                        ttl=3600,  # 1 hour TTL for market metadata
                    )
                except Exception as e:
                    logger.warning("Failed to save markets to cache: %s", e)

            self.markets = self._filter_datastore_disabled_markets(self.markets)
            self.markets = assign_usdc_routed_symbols(self.markets, self.config.get_chain(), self.EXCLUDED_SYMBOLS)
            self.symbols = list(self.markets.keys())
            logger.info(
                "Loaded %d markets from REST API (%d excluded)",
                len(self.markets),
                len(markets_list) - len(self.markets),
            )
            logger.debug("Market symbols: %s", self.symbols)

            return self.markets

        except Exception as e:
            logger.error("Failed to load markets from REST API: %s", e)
            # Return empty markets rather than failing completely
            self.markets = {}
            self.markets_loaded = True
            self.symbols = []
            return self.markets

    def _filter_datastore_disabled_markets(self, markets: dict) -> dict:
        """Cross-check loaded markets against ``DataStore.getBool(IS_MARKET_DISABLED)``.

        REST API ``isListed`` is unreliable — a market can appear listed but be
        disabled on-chain (e.g. OM/USDC).  All ``getBool`` calls are batched into a
        single Multicall3 ``tryAggregate`` round-trip instead of N individual calls.

        :param markets: CCXT markets dict keyed by symbol.
        :return: Filtered markets dict with on-chain-disabled markets removed.
        """
        try:
            chain = self.config.get_chain()
            datastore = get_datastore_contract(self.web3, chain)
            multicall = get_multicall_contract(self.web3)

            # Build ordered list of (symbol, market, encoded_calldata) for markets that have a token
            batch: list[tuple[str, dict, bytes]] = []
            no_token: dict[str, dict] = {}
            for symbol, market in markets.items():
                market_token = market.get("info", {}).get("market_token") or market.get("info", {}).get("marketToken") or ""
                if not market_token:
                    no_token[symbol] = market
                    continue
                key = is_market_disabled_key(market_token)
                calldata = bytes.fromhex(datastore.encode_abi(abi_element_identifier="getBool", args=[key])[2:])
                batch.append((symbol, market, calldata))

            if not batch:
                return markets

            datastore_addr = datastore.address
            filtered: dict[str, dict] = dict(no_token)

            # Up to 2 Multicall3 attempts; retry only the entries that failed in round 1
            pending = batch  # list of (symbol, market, calldata)
            for attempt in range(1, 3):
                mc_calls = [(datastore_addr, True, data) for (_sym, _mkt, data) in pending]
                results = multicall.functions.aggregate3(mc_calls).call()

                retry: list[tuple[str, dict, bytes]] = []
                for (symbol, market, calldata), (success, return_data) in zip(pending, results):
                    if not success or not return_data:
                        if attempt < 2:
                            retry.append((symbol, market, calldata))
                        else:
                            # Second attempt also failed — include conservatively
                            logger.warning(
                                "DataStore check failed for %s after 2 attempts — including conservatively",
                                symbol,
                            )
                            filtered[symbol] = market
                        continue
                    disabled = bool(int(return_data.hex(), 16))
                    if disabled:
                        market_token = market.get("info", {}).get("market_token") or market.get("info", {}).get("marketToken") or ""
                        logger.warning(
                            "Market %s (%s) is disabled in DataStore — excluding from active markets",
                            symbol,
                            market_token,
                        )
                    else:
                        filtered[symbol] = market

                if not retry:
                    break
                logger.warning(
                    "DataStore Multicall3 attempt %d: %d calls failed, retrying",
                    attempt,
                    len(retry),
                )
                pending = retry

            removed = len(markets) - len(filtered)
            logger.info(
                "DataStore disabled-market filter checked %d markets via Multicall3, removed %d",
                len(batch),
                removed,
            )
            # Retired pools stay listed and enabled but have both open-interest
            # caps at 0; drop them on every loading path, not just GraphQL.
            return filter_zero_open_interest_cap_markets(self.web3, chain, filtered)
        except Exception as e:
            logger.warning(
                "_filter_datastore_disabled_markets failed, returning unfiltered markets: %s",
                e,
            )
            return markets

    def get_on_chain_index_tokens(self) -> set[str]:
        """Return the set of index-token addresses currently listed on GMX V2.

        Bypasses the oracle-snapshot filter that
        :meth:`Markets.get_available_markets` historically applied and gives
        the **structural** answer to "is this token a GMX market right now?".
        That structural view is the correct input for startup whitelist
        validation — it must not drop pairs whose oracle feed is momentarily
        unavailable.  This is the decoupling pin called out in the
        issue-#67 deep-dive: a transient oracle gap must never silently
        shrink the production whitelist again.

        Uses :meth:`Markets._fetch_markets_from_onchain` — a pure on-chain
        ``SyntheticsReader.getMarkets()`` read with a DataStore
        ``IS_MARKET_DISABLED`` filter, no REST endpoint and no
        :class:`~eth_defi.gmx.core.oracle.OraclePrices` dependency at all.
        (The private ``Markets._get_available_markets_raw`` this method used
        to call was removed by the same issue-#67 refactor that introduced
        this method, without updating this call site — see
        ``tradingstrategy-ai/freqtrade-multistrategy-orchestrator#519``.)

        :returns: EIP-55 checksummed Ethereum addresses of every listed index
            token on the configured chain.  Zero-address sentinels (used by
            swap-only markets / the wstETH special-case) are filtered out.
        :raises: Propagates any RPC error from the underlying reader call.
            Callers performing startup validation should treat a raise as
            "no validation possible — keep whitelist as-is" and log loudly.
        """
        from eth_defi.gmx.core.markets import Markets

        raw_markets = Markets(self.config)._fetch_markets_from_onchain()
        zero = "0x" + "0" * 40
        return {to_checksum_address(row["index_token_address"]) for row in raw_markets if row["index_token_address"] and row["index_token_address"].lower() != zero}

    def _fetch_position_close_from_event_logs(
        self,
        market_address: str,
        is_long: bool,
        wallet_addr: str,
        lookback_blocks: int = 2000,
    ) -> dict | None:
        """Scan EventEmitter logs for a PositionDecrease matching this wallet + market.

        Used as a fallback when Subsquid is unavailable.  Scans the most recent
        ``lookback_blocks`` blocks (≈ 8 minutes on Arbitrum) for ``PositionDecrease``
        events emitted by the GMX EventEmitter that match the caller's wallet address,
        market token, and position direction.

        :param market_address: GMX market token address.
        :param is_long: ``True`` for long, ``False`` for short.
        :param wallet_addr: Trader wallet address.
        :param lookback_blocks: Number of blocks to scan backwards (default 2000 ≈ 8 min).
        :return: Close-info dict compatible with :meth:`get_latest_position_close`, or ``None``.
        """
        try:
            chain = self.config.get_chain()
            event_emitter_addr = get_contract_addresses(chain).eventemitter
            emitter_contract = _get_event_emitter_contract(self.web3)

            latest = self.web3.eth.block_number
            from_block = max(0, latest - lookback_blocks)

            logs = _get_logs_adaptive(self.web3, event_emitter_addr, from_block, latest)

            wallet_lower = wallet_addr.lower()
            market_lower = market_address.lower()

            for log in reversed(logs):  # most recent first
                try:
                    event = decode_gmx_event(self.web3, log, event_emitter_contract=emitter_contract)
                    if not event or event.event_name != "PositionDecrease":
                        continue

                    if (event.get_address("account") or "").lower() != wallet_lower:
                        continue
                    if (event.get_address("market") or "").lower() != market_lower:
                        continue
                    if event.get_bool("isLong") != is_long:
                        continue

                    order_key_bytes = event.get_bytes32("orderKey")
                    order_key_hex = order_key_bytes.hex() if isinstance(order_key_bytes, bytes) else (order_key_bytes or "")
                    exec_price_raw = event.get_uint("executionPrice") or 0
                    size_delta_usd = float(event.get_uint("sizeDeltaUsd") or 0) / PRECISION
                    pnl_usd = float(event.get_int("basePnlUsd") or 0) / PRECISION

                    tx_hash = log["transactionHash"]
                    if isinstance(tx_hash, bytes):
                        tx_hash = tx_hash.hex()

                    # Determine order type from OrderExecuted event in the same tx
                    order_type_int = None
                    try:
                        receipt = self.web3.eth.get_transaction_receipt(tx_hash)
                        for ev in decode_gmx_events(self.web3, receipt):
                            if ev.event_name == "OrderExecuted":
                                order_type_int = ev.get_uint("orderType")
                                break
                    except Exception:
                        pass

                    order_type = _GMX_ORDER_TYPE_NAMES.get(order_type_int, "market_decrease")

                    try:
                        block = self.web3.eth.get_block(log["blockNumber"])
                        timestamp_ms = block["timestamp"] * 1000
                    except Exception:
                        timestamp_ms = self.milliseconds()

                    logger.info(
                        "_fetch_position_close_from_event_logs: found %s close for %s at block %s (order_type=%s)",
                        "long" if is_long else "short",
                        market_address,
                        log["blockNumber"],
                        order_type,
                    )
                    return {
                        "order_key": order_key_hex,
                        "order_type_int": order_type_int,
                        "order_type": order_type,
                        "is_long": is_long,
                        "execution_price_raw": exec_price_raw,
                        "size_delta_usd": size_delta_usd,
                        "pnl_usd": pnl_usd,
                        "fees_usd": 0.0,
                        "timestamp_ms": timestamp_ms,
                        "tx_hash": tx_hash,
                        "block": log["blockNumber"],
                    }
                except Exception as ev_err:
                    logger.debug(
                        "_fetch_position_close_from_event_logs: log decode error: %s",
                        ev_err,
                    )
                    continue

        except Exception as e:
            logger.warning("_fetch_position_close_from_event_logs failed: %s", e)

        return None

    def _fetch_position_close_info(
        self,
        symbol: str,
        market_address: str,
        is_long: bool,
        wallet_addr: str,
    ) -> dict | None:
        """Fetch actual close data for a position that no longer exists on-chain.

        Tries data sources in order of speed and reliability:

        1. **Subsquid GraphQL** — ``get_latest_position_close()`` returns execution
           price, PnL, fees, and order type (stop-loss / liquidation / market close).
           Cached by the indexer; occasionally unavailable during Subsquid outages.

        2. **EventEmitter on-chain logs** — Scans the last 2 000 blocks (≈ 8 min on
           Arbitrum) for ``PositionDecrease`` events matching the wallet + market.
           Always available but slower than Subsquid.

        :param symbol: CCXT symbol for logging (e.g. ``"VVV/USDC:USDC"``).
        :param market_address: GMX market token address.
        :param is_long: ``True`` for long, ``False`` for short.
        :param wallet_addr: Trader wallet address.
        :return: Close-info dict or ``None`` if all sources failed.
        """
        # Source 1: Subsquid GraphQL
        if hasattr(self, "subsquid") and self.subsquid:
            try:
                info = self.subsquid.get_latest_position_close(
                    account=wallet_addr,
                    market_address=market_address,
                    is_long=is_long,
                    max_wait_seconds=10.0,
                )
                if info:
                    logger.info(
                        "_fetch_position_close_info: Subsquid returned %s close for %s",
                        info.get("order_type", "unknown"),
                        symbol,
                    )
                    return info
            except Exception as e:
                logger.warning(
                    "_fetch_position_close_info: Subsquid lookup failed for %s: %s",
                    symbol,
                    e,
                )

        # Source 2: EventEmitter on-chain logs
        logger.info(
            "_fetch_position_close_info: falling back to EventEmitter log scan for %s",
            symbol,
        )
        return self._fetch_position_close_from_event_logs(market_address, is_long, wallet_addr)

    def _try_decode_gmx_custom_error(self, tx_hash_bytes) -> str | None:
        """Replay a reverted transaction via ``eth_call`` and decode the revert reason.

        Tries multiple decoding strategies in order so the result is not tied to
        any specific revert encoding:

        1. **Raw data bytes** — ``ContractLogicError.data`` carries the 4-byte ABI
           selector.  ``decode_error_reason()`` handles all of: ``Error(string)``
           (0x08c379a0), ``Panic(uint256)`` (0x4e487b71), and 50+ GMX-specific
           custom errors (``DisabledMarket``, ``InsufficientCollateralUsd``, etc.).
        2. **String message** — ``ContractLogicError.args[0]`` / ``e.message``
           contains a readable string on some nodes (e.g. Alchemy, Infura).
        3. ``fetch_transaction_revert_reason()`` is the outer fallback called by
           the caller when this method returns ``None``.

        :param tx_hash_bytes: Transaction hash (bytes or str).
        :return: Decoded error string or ``None`` if not decodable.
        """
        try:
            tx = self.web3.eth.get_transaction(tx_hash_bytes)
            replay_tx = {
                "to": tx["to"],
                "from": tx["from"],
                "value": tx["value"],
                "data": tx.get("input") or tx.get("data", b""),
                "gas": tx["gas"],
            }
            try:
                self.web3.eth.call(replay_tx)
            except ContractLogicError as e:
                # Strategy 1: decode raw ABI-encoded revert data (4-byte selector)
                raw_data = getattr(e, "data", None)
                if raw_data:
                    try:
                        raw_bytes = bytes.fromhex(str(raw_data).replace("0x", ""))
                        decoded = decode_error_reason(raw_bytes)
                        if decoded:
                            logger.debug(
                                "_try_decode_gmx_custom_error: decoded from data bytes: %s",
                                decoded,
                            )
                            return decoded
                    except Exception:
                        pass

                # Strategy 2: use string message returned directly by the node
                for attr in ("message", "args"):
                    candidate = getattr(e, attr, None)
                    if attr == "args" and candidate:
                        candidate = candidate[0] if candidate else None
                    if candidate and isinstance(candidate, str):
                        msg = candidate.strip()
                        # Filter out uninformative generic strings
                        if msg and msg.lower() not in (
                            "execution reverted",
                            "revert",
                            "",
                        ):
                            logger.debug(
                                "_try_decode_gmx_custom_error: decoded from node message: %s",
                                msg,
                            )
                            return msg
        except Exception as err:
            logger.debug("_try_decode_gmx_custom_error failed: %s", err)
        return None

    def _init_common(self):
        """Initialize common attributes regardless of init method."""
        self.markets = {}
        self.markets_loaded = False
        self.symbols = []
        self._orders = {}  # Order cache - cleared on fresh runs to avoid stale data
        self._order_key_cache: OrderKeyCache | None = None

        # Consecutive failure tracking for safety
        self._consecutive_failures = 0  # Track consecutive transaction failures
        self._max_consecutive_failures = 3  # Threshold to pause trading
        self._trading_paused = False  # Flag to indicate if trading is paused
        self._trading_paused_reason = None  # Store reason for pause

        #: Per-symbol keeper cancellation tracking for both open and close orders.
        #: Prevents infinite retry loops when structurally doomed orders are retried every cycle.
        #: Close orders are keyed by ``symbol``; open orders by ``open:{symbol}``.
        #: Format: ``{key: {"count": int, "cooldown_until": float, "last_reason": str}}``
        self._keeper_cancel_tracker: dict = {}
        #: Non-fatal warnings accumulated during the last create_order() call.
        #: Drained by gmx_exchange.py after super().create_order() returns so they
        #: can be forwarded to Telegram without breaking the CCXT layer's separation of concerns.
        self._order_warnings: list[str] = []
        #: Bulk market-infos cache shared by fetch_open_interest / fetch_funding_rate.
        #: One Subsquid query serves all per-symbol calls within the TTL window instead of N queries.
        self._bulk_market_infos_by_addr: dict = {}
        self._bulk_market_infos_ts: float = 0.0
        #: Max consecutive keeper cancellations before cooldown is applied.
        self._max_keeper_cancels: int = 3
        #: Cooldown duration after hitting the cancel limit (seconds).
        self._keeper_cancel_cooldown_secs: int = 3600

        self.timeframes = {
            "1m": "1m",
            "5m": "5m",
            "15m": "15m",
            "1h": "1h",
            "4h": "4h",
            "1d": "1d",
        }

        # GMX trading fees (approximately 0.07% for most markets)
        # GMX uses perpetual swaps, so fees are defined under 'swap'
        self.fees = {
            "trading": {
                "tierBased": False,
                "percentage": True,
                "maker": 0.0007,  # 0.07% maker fee
                "taker": 0.0007,  # 0.07% taker fee
            },
            "swap": {
                "tierBased": False,
                "percentage": True,
                "maker": 0.0007,  # 0.07% maker fee
                "taker": 0.0007,  # 0.07% taker fee
            },
        }

        self.leverage = {}
        self._token_metadata = {}

        # Initialize price sanity config if not already set
        if self._price_sanity_config is None:
            from eth_defi.gmx.price_sanity import PriceSanityCheckConfig

            self._price_sanity_config = PriceSanityCheckConfig()

        # Initialise disk cache for markets
        # Can be disabled via options or environment variable
        cache_disabled = self.options.get("disable_market_cache") is True or os.environ.get("GMX_DISABLE_MARKET_CACHE", "").lower() == "true"

        cache_dir = self.options.get("market_cache_dir")
        if cache_dir:
            cache_dir = Path(cache_dir)

        try:
            chain = self.config.get_chain() if hasattr(self, "config") and self.config else "arbitrum"
            self._market_cache = GMXMarketCache.get_cache(
                chain=chain,
                cache_dir=cache_dir,
                disabled=cache_disabled,
            )
        except Exception as e:
            logger.warning("Failed to initialise market cache: %s", e)
            self._market_cache = None

    def _init_order_key_cache(self) -> None:
        """Initialise the disk-persisted order-key cache when wallet info is available."""
        if getattr(self, "web3", None) is None or not getattr(self, "wallet_address", None):
            return
        try:
            self._order_key_cache = OrderKeyCache(
                chain_id=self.web3.eth.chain_id,
                wallet=self.wallet_address,
            )
        except Exception as e:
            logger.warning("OrderKeyCache init failed (memory-only mode): %s", e)

    def _resolve_amount_for_cache(
        self,
        order_key_hex: str | None,
        symbol: str | None,
        local_amount: float | None,
    ) -> float:
        """Return a reliable order amount for the :class:`OrderKeyCache` record.

        When ``local_amount`` is unavailable (``None`` / ``0``) the order's
        size is fetched live via :meth:`_resolve_order_from_sources` so the
        persisted record carries the real size — important because the
        cached amount survives bot restarts and is used by reconciliation.

        :param order_key_hex: GMX ``orderKey`` (``0x``-prefixed hex) used
            for the live lookup.  Falsy values short-circuit to the fallback.
        :param symbol: CCXT-style pair forwarded to the resolver.
        :param local_amount: Amount known to the caller; may be ``None`` or
            ``0`` on edge paths.
        :returns: A positive amount when at least one source has data; ``0.0``
            only when every source comes back empty.
        """
        if local_amount and float(local_amount) > 0:
            return float(local_amount)
        if not order_key_hex:
            return 0.0
        try:
            resolved = self._resolve_order_from_sources(
                order_key_hex=order_key_hex,
                symbol=symbol,
                receipt=None,
                tx=None,
            )
            if resolved is not None:
                api_amount = resolved.get("amount")
                if api_amount and float(api_amount) > 0:
                    logger.info(
                        "OrderKeyCache: filled missing amount for %s via live API (amount=%.6f)",
                        order_key_hex[:18],
                        float(api_amount),
                    )
                    return float(api_amount)
        except Exception as e:
            logger.warning(
                "OrderKeyCache: live amount lookup failed for %s: %s",
                order_key_hex[:18],
                e,
            )
        logger.warning(
            "OrderKeyCache: amount unresolved for %s — caching 0.0",
            (order_key_hex or "unknown")[:18],
        )
        return 0.0

    def _init_empty(self):
        """Initialize with minimal functionality (no RPC/config)."""
        self.config = None
        self.api = None
        self.web3 = None
        self.wallet = None
        self.trader = None
        self.subsquid = None
        self.wallet_address = None
        self.default_slippage = 0.003  # Default 0.3% slippage
        self._oracle_prices_instance = None
        self._init_common()

    @property
    def oracle_prices(self) -> OraclePrices:
        """Oracle prices instance for retrieving current prices.

        Uses lazy initialization pattern for efficiency. Only creates
        the OraclePrices instance when first accessed.

        :return: OraclePrices instance for this exchange's chain
        :rtype: OraclePrices
        :raises ValueError: If accessed before config is set
        """
        # Check if the instance exists using getattr to avoid AttributeError during initialization
        instance = getattr(self, "_oracle_prices_instance", None)
        if instance is None:
            # Use getattr to safely check if config exists (it may not during initialization)
            config = getattr(self, "config", None)
            if config is None:
                # During initialization, config might not be set yet
                # This is OK - the instance will be created when actually needed
                raise ValueError("Cannot access oracle prices without a config. Initialize with config or params.")
            self._oracle_prices_instance = OraclePrices(config.get_chain())
            instance = self._oracle_prices_instance
        return instance

    @property
    def gas_monitor(self) -> GMXGasMonitor | None:
        """Gas monitor instance for checking balance and estimating gas costs.

        Uses lazy initialisation pattern for efficiency. Only creates
        the GMXGasMonitor instance when first accessed.

        :return: GMXGasMonitor instance for this exchange's chain, or None during initialisation
        :rtype: GMXGasMonitor | None
        """
        # Use getattr to avoid AttributeError during parent class initialization
        instance = getattr(self, "_gas_monitor", None)
        if instance is None:
            config = getattr(self, "config", None)
            # Return None during CCXT base class init (config not set yet)
            if config is None:
                return None
            web3 = getattr(self, "web3", None)
            if web3 is None:
                return None
            gas_config = getattr(self, "_gas_monitor_config", None) or GasMonitorConfig()
            self._gas_monitor = GMXGasMonitor(
                web3=web3,
                chain=config.get_chain(),
                config=gas_config,
            )
            instance = self._gas_monitor
        return instance

    def calculate_fee(
        self,
        symbol: str,
        type: str,
        side: str,
        amount: float,
        price: float,
        takerOrMaker: str = "taker",
        params: dict = None,
    ) -> dict:
        """Calculate trading fee for GMX positions.

        GMX uses dynamic fees based on pool balancing:
        - Position open/close: 0.04% (balanced) or 0.06% (imbalanced)
        - Normal swaps: 0.05% (balanced) or 0.07% (imbalanced)
        - Stablecoin swaps: 0.005% (balanced) or 0.02% (imbalanced)

        For backtesting, we use a fixed 0.06% (0.0006) which represents
        a realistic middle ground for position trading.

        :param symbol: Trading pair symbol (e.g., "ETH/USD")
        :param type: Order type (e.g., "market", "limit")
        :param side: Order side ("buy" or "sell")
        :param amount: Order amount in base currency
        :param price: Order price
        :param takerOrMaker: "taker" or "maker" (not used for GMX)
        :param params: Additional parameters
        :return: Fee dictionary with rate and cost
        """
        if params is None:
            params = {}

        # GMX fee rate: 0.06% (0.0006) for positions
        rate = 0.0006

        # Get market to determine fee currency
        market = None
        if self.markets_loaded:
            normalized_symbol = self._normalize_symbol(symbol)
            if normalized_symbol in self.markets:
                market = self.markets[normalized_symbol]

        # Fee currency is the settlement currency (USDC for GMX)
        currency = market.get("settle", "USDC") if market else "USDC"

        # Calculate fee cost based on position notional value
        cost = amount * price * rate if price and amount else None

        return {
            "type": takerOrMaker,
            "currency": currency,
            "rate": rate,
            "cost": cost,
        }

    def _build_trading_fee(self, symbol: str, size_delta_usd: float) -> dict:
        """Build a CCXT fee dict for GMX trading fees.

        GMX charges 0.04-0.07% position fees depending on price impact direction.
        We use 0.06% as the standard rate (the conservative/common case).

        Fee is denominated in the settlement/quote currency (typically USDC).

        :param symbol:
            Trading pair symbol
        :param size_delta_usd:
            Position size in USD
        :return:
            CCXT fee dict with cost, currency, and rate

        .. seealso::

            - https://docs.gmx.io/docs/trading#fees-and-rebates
        """
        rate = 0.0006  # 0.06% - matches calculate_fee()
        market = self.markets.get(symbol) if self.markets_loaded else None
        currency = self.safe_string(market, "settle", "USDC") if market else "USDC"
        cost = abs(size_delta_usd) * rate if size_delta_usd else 0.0
        return {"cost": cost, "currency": currency, "rate": rate}

    def _fetch_execution_result(
        self,
        execution_tx_hash: str | None,
        order_key: bytes | None,
        web3_instance=None,
    ) -> OrderExecutionResult | None:
        """Read and decode a keeper execution receipt.

        Shared by :py:meth:`_resolve_execution_price` and
        :py:meth:`_extract_fee_from_trade_action`, so a fallback result that has
        neither a price nor fee data costs one receipt read instead of two.

        :param execution_tx_hash: Keeper execution transaction hash
        :param order_key: Order key bytes, used to pick the right event in the receipt
        :param web3_instance: Sync Web3 instance to use. Defaults to ``self.web3``
        :return: Decoded fill, or ``None`` when the receipt cannot be read
        """
        if not execution_tx_hash:
            return None

        w3 = web3_instance or self.web3
        try:
            receipt = w3.eth.get_transaction_receipt(execution_tx_hash)
            return extract_order_execution_result(w3, receipt, order_key)
        except Exception as e:  # noqa: BLE001 - a missing receipt must not fail the order
            logger.warning("_fetch_execution_result: could not read receipt %s: %s", execution_tx_hash, e)
            return None

    def _resolve_execution_price(
        self,
        trade_action: dict,
        symbol: str,
        mark_price: float | None,
        order_key: bytes | None,
    ) -> tuple[float | None, bool, OrderExecutionResult | None]:
        """Resolve the fill price to report for an executed order.

        The indexer's ``tradeActions`` and ``positionChanges`` results carry an
        ``executionPrice``, but the ``orderById`` fallback carries none. When the
        price is missing, read it from the keeper execution receipt instead of
        silently reporting the pre-trade mark price as the fill.

        :param trade_action: Trade action (or ``orderById``-shaped dict) from the indexer
        :param symbol: CCXT market symbol
        :param mark_price: Pre-trade mark price, reported only when no fill price can be read
        :param order_key: Order key bytes, used to pick the right event in the receipt
        :return: ``(price, price_is_estimate, execution_result)``. ``execution_result``
            is the decoded receipt when one was read, so the caller can hand it to
            :py:meth:`_extract_fee_from_trade_action`.
        """
        market = self.markets.get(symbol)
        raw_exec_price = _positive_raw_price(trade_action.get("executionPrice"))
        if raw_exec_price is not None and market:
            return self._convert_price_to_usd(raw_exec_price, market), False, None

        exec_result = self._fetch_execution_result((trade_action.get("transaction") or {}).get("hash"), order_key)
        if exec_result and exec_result.execution_price:
            return self._convert_price_to_usd(exec_result.execution_price, market), False, exec_result

        # Keep a usable value for callers, but the mark price is not the price
        # the keeper executed at: flag it so nobody stores it as a fill.
        return mark_price, True, exec_result

    def _extract_fee_from_trade_action(
        self,
        trade_action: dict,
        symbol: str,
        size_delta_usd: float,
        is_long: bool,
        execution_tx_hash: str | None,
        order_key: bytes | None,
        log_prefix: str = "",
        web3_instance=None,
        exec_result: OrderExecutionResult | None = None,
    ) -> dict:
        """Extract actual trading fee from trade_action event data.

        Reads ``positionFeeAmount``, ``borrowingFeeAmount`` and ``fundingFeeAmount``
        from the trade_action (EventEmitter or Subsquid), converts to USD via
        :py:meth:`_convert_token_fee_to_usd`, and returns a CCXT fee dict.

        Falls back to :py:meth:`_build_trading_fee` estimate when no fee data
        is available in the trade_action.

        :param trade_action: Trade action dict from EventEmitter or Subsquid
        :param symbol: Trading pair symbol
        :param size_delta_usd: Position size in USD
        :param is_long: Whether position is long
        :param execution_tx_hash: Keeper execution tx hash (for collateral enrichment)
        :param order_key: Order key bytes (for collateral enrichment)
        :param log_prefix: Prefix for log messages (e.g. order ID)
        :param web3_instance: Sync Web3 instance to use for RPC calls.
            Defaults to ``self.web3``. Pass ``self.sync_web3`` from async exchange.
        :param exec_result: Already-decoded keeper receipt, when the caller read one
            to resolve the execution price. Saves a second receipt read.
        :return: CCXT fee dict with cost, currency and rate
        """
        w3 = web3_instance or self.web3
        market = self.markets.get(symbol) if symbol else None

        # Sum all fee components from trade_action (in collateral token decimals)
        raw_position_fee = trade_action.get("positionFeeAmount")
        raw_borrowing_fee = trade_action.get("borrowingFeeAmount")
        raw_funding_fee = trade_action.get("fundingFeeAmount")
        total_fee_tokens = 0
        if raw_position_fee:
            total_fee_tokens += int(float(raw_position_fee))
        if raw_borrowing_fee:
            total_fee_tokens += int(float(raw_borrowing_fee))
        if raw_funding_fee:
            total_fee_tokens += int(float(raw_funding_fee))

        logger.info(
            "%s: fee raw tokens from trade_action: position=%s, borrowing=%s, funding=%s, total=%s, is_long=%s, collateral=%s, collateral_price=%s",
            log_prefix,
            raw_position_fee,
            raw_borrowing_fee,
            raw_funding_fee,
            total_fee_tokens,
            is_long,
            trade_action.get("collateralToken"),
            trade_action.get("collateralTokenPriceMax"),
        )

        # Extract collateral token data
        ta_collateral_token = trade_action.get("collateralToken")
        ta_collateral_price_raw = trade_action.get("collateralTokenPriceMax")
        ta_collateral_price = int(float(ta_collateral_price_raw)) if ta_collateral_price_raw else None

        # If trade_action lacks fee data or collateral data, enrich from on-chain events
        if (total_fee_tokens == 0 or ta_collateral_token is None) and execution_tx_hash:
            if exec_result is None:
                exec_result = self._fetch_execution_result(execution_tx_hash, order_key, w3)
            if exec_result:
                # Enrich collateral data
                if ta_collateral_token is None and exec_result.collateral_token:
                    ta_collateral_token = exec_result.collateral_token
                if ta_collateral_price is None and exec_result.collateral_token_price:
                    ta_collateral_price = exec_result.collateral_token_price

                # Enrich fee amounts from PositionFeesCollected event
                if total_fee_tokens == 0 and exec_result.fees:
                    total_fee_tokens = (exec_result.fees.position_fee or 0) + (exec_result.fees.borrowing_fee or 0) + (exec_result.fees.funding_fee or 0)
                    logger.info(
                        "%s: enriched fees from on-chain PositionFeesCollected: position=%s, borrowing=%s, funding=%s, total=%s, collateral_token=%s, collateral_price=%s",
                        log_prefix,
                        exec_result.fees.position_fee,
                        exec_result.fees.borrowing_fee,
                        exec_result.fees.funding_fee,
                        total_fee_tokens,
                        ta_collateral_token,
                        ta_collateral_price,
                    )

        if total_fee_tokens > 0 and market:
            fee_usd = self._convert_token_fee_to_usd(
                total_fee_tokens,
                market,
                is_long,
                collateral_token=ta_collateral_token,
                collateral_token_price=ta_collateral_price,
            )
            actual_rate = fee_usd / size_delta_usd if size_delta_usd > 0 else 0.0
            currency = self.safe_string(market, "settle", "USDC")
            fee_dict = {"cost": fee_usd, "currency": currency, "rate": actual_rate}

            # Determine fee source for logging
            fee_source = "trade_action"
            if raw_position_fee is None and raw_borrowing_fee is None and raw_funding_fee is None:
                fee_source = "on-chain PositionFeesCollected"

            logger.info(
                "%s: TRADING FEE BREAKDOWN: source=%s | position_fee=%s, borrowing_fee=%s, funding_fee=%s | total_raw_tokens=%s | collateral=%s (price=%s) | fee_usd=$%.6f %s | rate=%.4f%% | size_usd=$%.2f",
                log_prefix,
                fee_source,
                raw_position_fee or "(enriched)",
                raw_borrowing_fee or "(enriched)",
                raw_funding_fee or "(enriched)",
                total_fee_tokens,
                ta_collateral_token,
                ta_collateral_price,
                fee_usd,
                currency,
                actual_rate * 100,
                size_delta_usd,
            )
            return fee_dict

        if size_delta_usd > 0 and symbol:
            fee_dict = self._build_trading_fee(symbol, size_delta_usd)
            logger.info(
                "%s: TRADING FEE BREAKDOWN: source=estimated (no fee data in trade_action) | fee_usd=$%.6f %s | rate=%.4f%% | size_usd=$%.2f",
                log_prefix,
                fee_dict.get("cost", 0),
                fee_dict.get("currency", "USDC"),
                fee_dict.get("rate", 0) * 100,
                size_delta_usd,
            )
            return fee_dict

        # Last resort: zero fee
        logger.warning(
            "%s: TRADING FEE BREAKDOWN: source=none (no fee data or size available) | fee_usd=$0.00",
            log_prefix,
        )
        return {"cost": 0.0, "currency": "USDC", "rate": 0.0}

    def _convert_token_fee_to_usd(
        self,
        fee_tokens: int,
        market: dict,
        is_long: bool,
        collateral_token: str | None = None,
        collateral_token_price: int | None = None,
    ) -> float:
        """Convert raw token fee amount to USD.

        GMX fees are denominated in the collateral token. The actual collateral
        token is determined dynamically from event data (users can choose USDC
        as collateral even for long positions).

        For stablecoin collateral (USDC), fee_in_tokens ~ fee_in_usd.
        For non-stablecoin collateral (WETH, WBTC), multiply by collateral price.

        :param fee_tokens:
            Raw fee amount in token's native decimals
        :param market:
            CCXT market dict
        :param is_long:
            Whether position is long (True) or short (False)
        :param collateral_token:
            Actual collateral token address from event data. If not provided,
            falls back to market's long_token/short_token.
        :param collateral_token_price:
            Collateral token price in raw 30-decimal GMX format from event data.
            Used for USD conversion of non-stablecoin fees.
        :return:
            Fee amount in USD
        """
        if not fee_tokens or not market:
            return 0.0

        # Get collateral token address - prefer event data, fall back to market assumption
        if not collateral_token:
            collateral_token = self.safe_string(market.get("info", {}), "long_token" if is_long else "short_token")

        if not collateral_token:
            return 0.0

        # Look up token decimals from _token_metadata (keyed by lowercase address)
        if not getattr(self, "_token_metadata", None):
            self._token_metadata = {}
        if not self._token_metadata:
            self._load_token_metadata()

        token_meta = self._token_metadata.get(collateral_token.lower())
        if not token_meta:
            logger.warning(
                "Token metadata not found for collateral %s, cannot convert fee",
                collateral_token,
            )
            return 0.0

        token_decimals = token_meta.get("decimals")
        if token_decimals is None:
            return 0.0

        # Convert to token amount
        fee_in_tokens = fee_tokens / (10 ** int(token_decimals))

        token_symbol = token_meta.get("symbol", "?")

        # Check if collateral is a stablecoin (USDC, USDT, DAI - 6 decimals typical)
        # If we have a collateral token price from events, use it for accurate conversion
        if collateral_token_price is not None:
            collateral_price_usd = convert_raw_price_to_usd(collateral_token_price, int(token_decimals))
            if collateral_price_usd and collateral_price_usd > 0:
                fee_usd = fee_in_tokens * collateral_price_usd
                logger.info(
                    "Fee conversion (event price): %s raw -> %s %s * $%s = $%s USD",
                    fee_tokens,
                    fee_in_tokens,
                    token_symbol,
                    collateral_price_usd,
                    fee_usd,
                )
                return fee_usd

        # No collateral price from events - check if token is a stablecoin
        # For stablecoins, token amount ≈ USD amount. For non-stablecoins, we
        # cannot accurately convert without a price, so return 0 to avoid
        # reporting misleadingly wrong values (e.g. 0.001 WETH as $0.001)
        stablecoin_symbols = {
            "USDC",
            "USDC.e",
            "USDT",
            "DAI",
            "FRAX",
            "BUSD",
            "TUSD",
            "LUSD",
        }
        if token_symbol.upper() in stablecoin_symbols:
            logger.info(
                "Fee conversion (stablecoin fallback): %s raw -> %s %s ≈ $%s USD",
                fee_tokens,
                fee_in_tokens,
                token_symbol,
                fee_in_tokens,
            )
            return fee_in_tokens

        # Non-stablecoin without price data - cannot convert accurately
        logger.warning(
            "Fee conversion failed: no collateral_token_price for non-stablecoin %s (fee_tokens=%s, is_long=%s). Returning 0 to avoid misleading values.",
            token_symbol,
            fee_in_tokens,
            is_long,
        )
        return 0.0

    def _extract_actual_fee(self, verification, market: dict, is_long: bool, size_delta_usd: float) -> dict:
        """Extract actual fees from order verification.

        Calculates total trading fee (position + borrowing + funding) from
        on-chain events and computes the actual fee rate.

        Returns CCXT-compliant fee structure with cost, currency, and rate.

        :param verification:
            GMXOrderVerificationResult with fee data
        :param market:
            CCXT market dict
        :param is_long:
            Whether position is long
        :param size_delta_usd:
            Position size in USD
        :return:
            CCXT fee dict with actual cost, currency, and rate

        CCXT Fee Structure::

            {
                "cost": float,  # Fee amount in currency units
                "currency": str,  # Fee denomination (USDC)
                "rate": float,  # Fee percentage (e.g., 0.0006 = 0.06%)
            }
        """
        if not verification or not verification.fees:
            # Fallback to fixed rate if no fee data available
            fallback = self._build_trading_fee(market.get("symbol", ""), size_delta_usd)
            logger.info(
                "Fee extract: no verification fees, using estimated fee: %s",
                fallback,
            )
            return fallback

        # Sum all fee components (in collateral token amounts)
        total_fee_tokens = verification.fees.position_fee + verification.fees.borrowing_fee + verification.fees.funding_fee + verification.fees.liquidation_fee

        logger.info(
            "Fee extract: position_fee=%s, borrowing_fee=%s, funding_fee=%s, liquidation_fee=%s, total_tokens=%s, is_long=%s",
            verification.fees.position_fee,
            verification.fees.borrowing_fee,
            verification.fees.funding_fee,
            verification.fees.liquidation_fee,
            total_fee_tokens,
            is_long,
        )

        # Convert to USD using actual collateral token from events
        fee_usd = self._convert_token_fee_to_usd(
            total_fee_tokens,
            market,
            is_long,
            collateral_token=getattr(verification, "collateral_token", None),
            collateral_token_price=getattr(verification, "collateral_token_price", None),
        )

        # Calculate actual rate
        actual_rate = fee_usd / size_delta_usd if size_delta_usd > 0 else 0.0

        # Get currency from market using CCXT safe access
        currency = self.safe_string(market, "settle", "USDC") if market else "USDC"

        fee_result = {"cost": fee_usd, "currency": currency, "rate": actual_rate}
        logger.info(
            "Fee extract: fee_usd=$%s, rate=%s%%, currency=%s -> %s",
            fee_usd,
            actual_rate * 100 if actual_rate else 0,
            currency,
            fee_result,
        )

        # Return CCXT-compliant structure
        return fee_result

    def _build_fee_breakdown(self, verification, market: dict, is_long: bool, execution_fee_eth: float) -> dict:
        """Build comprehensive fee breakdown for order info.

        Creates detailed breakdown of all fee components:
        - Trading fees (position, borrowing, funding, liquidation)
        - Execution fees (ETH gas paid to keepers)

        :param verification:
            GMXOrderVerificationResult with fee data
        :param market:
            CCXT market
        :param is_long:
            Position direction
        :param execution_fee_eth:
            Execution fee in ETH
        :return:
            Detailed fee breakdown dict
        """
        breakdown = {}

        if verification and verification.fees:
            coll_token = getattr(verification, "collateral_token", None)
            coll_price = getattr(verification, "collateral_token_price", None)
            # Convert each fee component to USD using actual collateral data
            position_fee_usd = self._convert_token_fee_to_usd(
                verification.fees.position_fee,
                market,
                is_long,
                collateral_token=coll_token,
                collateral_token_price=coll_price,
            )
            borrowing_fee_usd = self._convert_token_fee_to_usd(
                verification.fees.borrowing_fee,
                market,
                is_long,
                collateral_token=coll_token,
                collateral_token_price=coll_price,
            )
            funding_fee_usd = self._convert_token_fee_to_usd(
                verification.fees.funding_fee,
                market,
                is_long,
                collateral_token=coll_token,
                collateral_token_price=coll_price,
            )
            liquidation_fee_usd = (
                self._convert_token_fee_to_usd(
                    verification.fees.liquidation_fee,
                    market,
                    is_long,
                    collateral_token=coll_token,
                    collateral_token_price=coll_price,
                )
                if verification.fees.liquidation_fee
                else 0.0
            )

            total_trading_fee_usd = position_fee_usd + borrowing_fee_usd + funding_fee_usd + liquidation_fee_usd

            breakdown["trading_fees"] = {
                "position_fee_usd": position_fee_usd,
                "borrowing_fee_usd": borrowing_fee_usd,
                "funding_fee_usd": funding_fee_usd,
                "liquidation_fee_usd": liquidation_fee_usd,
                "total_usd": total_trading_fee_usd,
            }

        # Execution fees (keeper gas)
        if execution_fee_eth:
            breakdown["execution_fees"] = {
                "eth": execution_fee_eth,
                "usd": None,
            }

        return breakdown

    def describe(self):
        """Get CCXT exchange description."""
        return describe_gmx()

    def _load_token_metadata(self):
        """Load token metadata for price decimal conversion.

        Caches token decimals and synthetic flags needed for correct price parsing.
        """
        if self._token_metadata:
            return  # Already loaded

        tokens_data = self.api.get_tokens()
        token_list = tokens_data.get("tokens", []) if isinstance(tokens_data, dict) else tokens_data

        for token in token_list:
            address = token.get("address", "").lower()
            symbol = token.get("symbol", "")
            decimals = token.get("decimals")
            if address:
                if decimals is None:
                    raise ValueError(f"GMX API did not return decimals for token {symbol} ({address}). Cannot safely convert prices.")
                self._token_metadata[address] = {
                    "decimals": decimals,
                    "synthetic": token.get("synthetic", False),
                    "symbol": symbol,
                }

    def load_markets(
        self,
        reload: bool = False,
        params: dict | None = None,
    ) -> dict[str, Any]:
        """Load available markets from GMX protocol (synchronous version).

        This is the synchronous implementation for the sync GMX class.
        For async support, use the GMX class from eth_defi.gmx.ccxt.async_support.

        Loading modes (in priority order):
        1. REST API (DEFAULT) - Fast (1-2s), official GMX endpoint, comprehensive data
        2. GraphQL - Fast (1-2s), requires subsquid
        3. RPC - Slow (87-217s), most comprehensive on-chain data

        Use options or params to control loading mode:
        - options={'rest_api_mode': False} - Disable REST API mode
        - options={'graphql_only': True} - Force GraphQL mode
        - params={'graphql_only': True} - Force GraphQL mode (CCXT style)

        :param reload: If True, force reload markets even if already loaded
        :type reload: bool
        :param params: Additional parameters (for CCXT compatibility)
        :type params: dict | None
        :return: dictionary mapping unified symbols (e.g. "ETH/USDC") to market info
        :rtype: dict[str, Any]
        """
        if self.markets_loaded and not reload:
            return self.markets

        # Determine loading mode based on configuration
        rest_api_disabled = (params and params.get("rest_api_mode") is False) or self.options.get("rest_api_mode") is False

        use_graphql_only = (params and params.get("graphql_only") is True) or self.options.get("graphql_only") is True

        # Check if we're on a testnet - REST API only supports mainnet
        # Testnets must use RPC mode for accurate on-chain market data
        is_testnet = self.config and self.config.chain in (
            "arbitrum_sepolia",
            "avalanche_fuji",
        )
        if is_testnet:
            rest_api_disabled = True
            logger.info(
                "Testnet detected (%s) - REST API not available, using RPC mode",
                self.config.chain,
            )

        # Priority 1: GraphQL (when subsquid is configured and not testnet)
        if self.subsquid and not is_testnet:
            logger.info("Loading markets from GraphQL (primary)")
            markets = self._load_markets_from_graphql()
            if markets:
                return markets
            logger.warning("GraphQL returned empty markets, falling back to REST API")

        # Priority 2: REST API (fallback when GraphQL unavailable or failed)
        if not rest_api_disabled and not is_testnet:
            logger.info("Loading markets from REST API (fallback)")
            markets = self._load_markets_from_rest_api()
            if markets:
                return markets
            logger.warning("REST API returned empty markets, falling back to RPC")

        # Priority 3: RPC last resort (on-chain, slow)
        logger.info("Loading markets from RPC (last resort)")

        # Fetch available markets from GMX using Markets class (makes RPC calls)
        markets_instance = Markets(self.config)
        available_markets = markets_instance.get_available_markets()

        # Fetch leverage data from subsquid if available
        leverage_by_market = {}
        min_collateral_by_market = {}
        if self.subsquid:
            try:
                market_infos = self.subsquid.get_market_infos(limit=200)
                for market_info in market_infos:
                    market_addr = market_info.get("marketTokenAddress")
                    min_collateral_factor = market_info.get("minCollateralFactor")
                    if market_addr and min_collateral_factor:
                        # Normalise address to checksum format to match available_markets keys
                        market_addr = to_checksum_address(market_addr)
                        max_leverage = GMXSubsquidClient.calculate_max_leverage(
                            min_collateral_factor,
                        )
                        if max_leverage is not None:
                            leverage_by_market[market_addr] = max_leverage
                            min_collateral_by_market[market_addr] = min_collateral_factor
            except Exception as e:
                logger.warning("Failed to fetch leverage data from subsquid: %s", e)

        # Process markets into CCXT-style format
        for market_address, market_data in available_markets.items():
            symbol_name = market_data.get("market_symbol", "")
            if not symbol_name or symbol_name == "UNKNOWN":
                continue

            # Skip known-deprecated market tokens.
            if market_address.lower() in DEPRECATED_MARKET_TOKENS:
                logger.debug(
                    "RPC: skipping deprecated market token %s (%s)",
                    market_address,
                    symbol_name,
                )
                continue

            # Normalise versioned symbols to canonical names (e.g. "XAUT.v2" -> "XAUT").
            symbol_name = SYMBOL_NORMALISE.get(symbol_name, symbol_name)

            _usdc_route = get_usdc_route_for_market_tokens(
                self.config.get_chain(),
                market_data.get("long_token_address"),
                market_data.get("short_token_address"),
            )
            if symbol_name in self.EXCLUDED_SYMBOLS and _usdc_route is None:
                logger.debug(
                    "Skipping excluded GMX market %s (address %s)",
                    symbol_name,
                    market_address,
                )
                continue

            # Create unified symbol for Freqtrade futures (e.g., ETH/USDC:USDC)
            unified_symbol = f"{symbol_name}/USDC:USDC"

            # Get max leverage for this market
            max_leverage = leverage_by_market.get(market_address)
            min_collateral_factor = min_collateral_by_market.get(market_address)

            # Calculate maintenance margin rate from min collateral factor
            # maintenanceMarginRate = 1 / max_leverage (approximately)
            # If max_leverage is 50x, maintenance margin is ~2%
            # Default to 0.02 (2%, equivalent to 50x leverage) if not available
            maintenance_margin_rate = (1.0 / max_leverage) if max_leverage else 0.02

            self.markets[unified_symbol] = {
                "id": symbol_name,  # GMX market symbol
                "symbol": unified_symbol,  # CCXT unified symbol
                "base": symbol_name,  # Base currency (e.g., ETH)
                "quote": "USDC",  # Quote currency (settlement in USDC)
                "baseId": symbol_name,
                "quoteId": "USDC",
                "settle": "USDC",  # Settlement currency
                "settleId": "USDC",  # Settlement currency ID
                "active": True,
                "type": "swap",  # GMX provides perpetual swaps
                "spot": False,
                "margin": True,
                "swap": True,
                "future": True,  # Enable for Freqtrade futures backtesting
                "option": False,
                "contract": True,
                "linear": True,
                "inverse": False,
                "contractSize": self.parse_number("1"),
                "maker": 0.0003,
                "taker": 0.0006,
                "precision": {
                    "amount": self.parse_number(self.parse_precision("8")),
                    "price": self.parse_number(self.parse_precision("8")),
                },
                "limits": {
                    "amount": {"min": None, "max": None},
                    "price": {"min": None, "max": None},
                    "cost": {"min": GMX_MIN_COST_USD, "max": None},
                    "leverage": {"min": 1.1, "max": max_leverage},
                },
                "maintenanceMarginRate": maintenance_margin_rate,
                "info": {
                    "market_token": market_address,  # Market contract address
                    "index_token": market_data.get("index_token_address"),
                    "long_token": market_data.get("long_token_address"),
                    "short_token": market_data.get("short_token_address"),
                    "min_collateral_factor": min_collateral_factor,
                    "max_leverage": max_leverage,
                    **market_data,
                },
            }

        self.markets_loaded = True

        # Update symbols list (CCXT compatibility)
        self.markets = self._filter_datastore_disabled_markets(self.markets)
        self.markets = assign_usdc_routed_symbols(self.markets, self.config.get_chain(), self.EXCLUDED_SYMBOLS)
        self.symbols = list(self.markets.keys())

        return self.markets

    def fetch_markets(
        self,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Fetch all available markets from GMX protocol.

        This method fetches market data from GMX and returns it as a list of market structures.
        Unlike load_markets(), this method does not cache the results and always fetches fresh data.

        :param params: Additional parameters (not used currently)
        :type params: Dict[str, Any | None]
        :returns: List of market structures
        :rtype: List[Dict[str, Any]]

        Example::

            markets = gmx.fetch_markets()
            for market in markets:
                print(f"{market['symbol']}: {market['base']}/{market['quote']}")
        """
        if params is None:
            params = {}

        # Fetch available markets from GMX using Markets class
        markets_instance = Markets(self.config)
        available_markets = markets_instance.get_available_markets()

        # Fetch leverage data from subsquid
        leverage_by_market = {}
        min_collateral_by_market = {}
        if self.subsquid:
            try:
                market_infos = self.subsquid.get_market_infos(limit=200)
                for market_info in market_infos:
                    market_addr = market_info.get("marketTokenAddress")
                    min_collateral_factor = market_info.get("minCollateralFactor")
                    if market_addr and min_collateral_factor:
                        # Normalize address to checksum format to match available_markets keys
                        market_addr = to_checksum_address(market_addr)
                        max_leverage = GMXSubsquidClient.calculate_max_leverage(
                            min_collateral_factor,
                        )
                        if max_leverage is not None:
                            leverage_by_market[market_addr] = max_leverage
                            min_collateral_by_market[market_addr] = min_collateral_factor
            except Exception as e:
                logger.warning("Failed to fetch leverage data from subsquid: %s", e)

        markets = []

        # Process markets into CCXT-style format
        for market_address, market_data in available_markets.items():
            symbol_name = market_data.get("market_symbol", "")
            if not symbol_name or symbol_name == "UNKNOWN":
                continue

            # Skip known-deprecated market tokens.
            if market_address.lower() in DEPRECATED_MARKET_TOKENS:
                logger.debug(
                    "RPC: skipping deprecated market token %s (%s)",
                    market_address,
                    symbol_name,
                )
                continue

            # Normalise versioned symbols to canonical names (e.g. "XAUT.v2" -> "XAUT").
            symbol_name = SYMBOL_NORMALISE.get(symbol_name, symbol_name)

            if symbol_name in self.EXCLUDED_SYMBOLS:
                continue

            # Use Freqtrade futures format
            unified_symbol = f"{symbol_name}/USDC:USDC"

            # Get max leverage for this market
            max_leverage = leverage_by_market.get(market_address)
            min_collateral_factor = min_collateral_by_market.get(market_address)

            # Calculate maintenance margin rate from min collateral factor
            # maintenanceMarginRate = 1 / max_leverage (approximately)
            # If max_leverage is 50x, maintenance margin is ~2%
            # Default to 0.02 (2%, equivalent to 50x leverage) if not available
            maintenance_margin_rate = (1.0 / max_leverage) if max_leverage else 0.02

            market = {
                "id": symbol_name,
                "symbol": unified_symbol,
                "base": symbol_name,
                "quote": "USDC",
                "baseId": symbol_name,
                "quoteId": "USDC",
                "settle": "USDC",  # Settlement currency
                "settleId": "USDC",  # Settlement currency ID
                "active": True,
                "type": "swap",  # GMX provides perpetual swaps
                "spot": False,
                "margin": True,
                "swap": True,
                "future": True,  # Enable for Freqtrade futures backtesting
                "option": False,
                "contract": True,
                "linear": True,
                "inverse": False,
                "contractSize": self.parse_number("1"),
                "maker": 0.0003,
                "taker": 0.0006,
                "precision": {
                    "amount": self.parse_number(self.parse_precision("8")),
                    "price": self.parse_number(self.parse_precision("8")),
                },
                "limits": {
                    "amount": {"min": None, "max": None},
                    "price": {"min": None, "max": None},
                    "cost": {"min": GMX_MIN_COST_USD, "max": None},
                    "leverage": {"min": 1.1, "max": max_leverage},
                },
                "maintenanceMarginRate": maintenance_margin_rate,
                "info": {
                    "market_token": market_address,  # Market contract address
                    "index_token": market_data.get("index_token_address"),
                    "long_token": market_data.get("long_token_address"),
                    "short_token": market_data.get("short_token_address"),
                    "min_collateral_factor": min_collateral_factor,
                    "max_leverage": max_leverage,
                    **market_data,
                },
            }
            markets.append(market)

        return markets

    def _normalize_symbol(self, symbol: str) -> str:
        """Normalize symbol to Freqtrade futures format.

        GMX markets are stored with Freqtrade futures format (e.g., "ETH/USDC:USDC")
        but users may call methods with simpler format (e.g., "ETH/USDC").
        This method normalizes the symbol to the internal format.

        :param symbol: Symbol in either format ("ETH/USDC" or "ETH/USDC:USDC")
        :type symbol: str
        :return: Normalized symbol in Freqtrade futures format
        :rtype: str
        """
        # If already in futures format, return as-is
        if ":USDC" in symbol:
            return symbol

        # If in simple format, add :USDC suffix
        # ETH/USDC -> ETH/USDC:USDC
        if "/USDC" in symbol and ":USDC" not in symbol:
            return f"{symbol}:USDC"

        # Return as-is if not a USDC pair
        return symbol

    def market(self, symbol: str) -> dict[str, Any]:
        """Get market information for a specific trading pair.

        :param symbol: Unified symbol (e.g., "ETH/USD" or "ETH/USDC:USDC")
        :type symbol: str
        :return: Market information dictionary
        :rtype: dict[str, Any]
        :raises ValueError: If markets haven't been loaded or symbol not found
        """
        if not self.markets_loaded:
            raise ValueError("Markets not loaded. Call load_markets() first.")

        # Normalize symbol to internal format
        normalized_symbol = self._normalize_symbol(symbol)

        if normalized_symbol not in self.markets:
            raise ValueError(
                f"Market {symbol} not found. Available markets: {list(self.markets.keys())}",
            )

        return self.markets[normalized_symbol]

    def fetch_market_leverage_tiers(
        self,
        symbol: str,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch leverage tiers for a specific market.

        GMX uses a dynamic leverage system where minimum collateral requirements
        increase with open interest. This method returns discrete tiers approximating
        the continuous leverage model.

        :param symbol: Unified symbol (e.g., "ETH/USD", "BTC/USD")
        :type symbol: str
        :param params: Optional parameters:

            - side: "long" or "short" (default: "long")
            - num_tiers: Number of tiers to generate (default: 5)

        :type params: dict[str, Any] | None
        :return: List of leverage tier dictionaries with fields:

            - tier: Tier number
            - minNotional: Minimum position size in USD
            - maxNotional: Maximum position size in USD
            - maxLeverage: Maximum leverage for this tier
            - minCollateralFactor: Required collateral factor

        :rtype: list[dict[str, Any]]

        Example::

            # Get leverage tiers for ETH/USD longs
            tiers = gmx.fetch_market_leverage_tiers("ETH/USD")

            # Get tiers for shorts
            tiers = gmx.fetch_market_leverage_tiers("ETH/USD", {"side": "short"})
        """
        if params is None:
            params = {}

        if not self.subsquid:
            raise NotSupported("Subsquid client not initialized - leverage tiers unavailable")

        # Ensure markets are loaded
        self.load_markets()

        # Get market info
        market_info_ccxt = self.market(symbol)
        market_address = market_info_ccxt["info"]["market_token"]

        # Get leverage tier parameters
        side = params.get("side", "long")
        is_long = side.lower() == "long"
        num_tiers = params.get("num_tiers", 5)

        # Fetch market info from subsquid
        market_infos = self.subsquid.get_market_infos(
            market_address=market_address,
            limit=1,
        )

        if not market_infos:
            return []

        market_info = market_infos[0]

        # Calculate tiers
        return GMXSubsquidClient.calculate_leverage_tiers(
            market_info,
            is_long=is_long,
            num_tiers=num_tiers,
        )

    def fetch_leverage_tiers(
        self,
        symbols: list[str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Fetch leverage tiers for multiple markets.

        :param symbols: List of symbols (e.g., ["ETH/USD", "BTC/USD"]). If None, fetches for all markets.
        :type symbols: list[str] | None
        :param params: Optional parameters (passed to fetch_market_leverage_tiers)
        :type params: dict[str, Any] | None
        :return: Dictionary mapping symbols to their leverage tiers
        :rtype: dict[str, list[dict[str, Any]]]

        Example::

            # Get leverage tiers for all markets
            all_tiers = gmx.fetch_leverage_tiers()

            # Get tiers for specific markets
            tiers = gmx.fetch_leverage_tiers(["ETH/USD", "BTC/USD"])
        """
        if params is None:
            params = {}

        # Ensure markets are loaded
        self.load_markets()

        # If no symbols specified, use all available markets
        if symbols is None:
            symbols = list(self.markets.keys())

        # Fetch tiers for each symbol
        result = {}
        for symbol in symbols:
            try:
                tiers = self.fetch_market_leverage_tiers(symbol, params)
                result[symbol] = tiers
            except Exception as e:
                logger.warning("Failed to fetch leverage tiers for %s: %s", symbol, e)
                result[symbol] = []

        return result

    def _resolve_market_token_symbol(self, market_info: dict[str, Any]) -> str:
        """Return the token symbol the GMX price endpoints accept.

        Synthetic markets are named with a ``2`` suffix (``HYPE2``) and some
        markets carry a ``k`` prefix; neither is a symbol in ``/tokens``, so
        use the market's index token address instead. The address-to-symbol
        map is fetched once per exchange instance.

        :param market_info:
            CCXT market dict.

        :return:
            GMX token symbol for the price request.
        """
        symbols_by_address = getattr(self, "_market_token_symbols", None)
        if symbols_by_address is None:
            try:
                symbols_by_address = token_symbols_by_address(self.api.get_tokens())
            except GMXAPIUnavailable as exc:
                logger.warning("Could not load GMX token symbols for price lookup: %s", exc)
                return market_info["id"]
            self._market_token_symbols = symbols_by_address
        return resolve_market_token_symbol(market_info, symbols_by_address)

    def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "1m",
        since: int | None = None,
        limit: int | None = None,
        params: dict[str, Any] | None = None,
    ) -> list[list]:
        """Fetch historical OHLCV (Open, High, Low, Close, Volume) candlestick data.

        This method follows CCXT conventions for fetching historical market data.
        It returns a list of OHLCV candles where each candle is a list of
        [timestamp, open, high, low, close, volume].

        :param symbol: Unified symbol (e.g., "ETH/USD", "BTC/USD")
        :type symbol: str
        :param timeframe: Candlestick interval - "1m", "5m", "15m", "1h", "4h", "1d"
        :type timeframe: str
        :param since: Unix timestamp in milliseconds for the earliest candle to fetch (GMX API returns recent candles, filtering is done client-side)
        :type since: int | None
        :param limit: Maximum number of candles to return
        :type limit: int | None
        :param params: Additional parameters (e.g., {"until": timestamp_ms, "skip_validation": True})
        :type params: dict[str, Any] | None
        :return: list of OHLCV candles, each as [timestamp_ms, open, high, low, close, volume]
        :rtype: list[list]
        :raises ValueError: If invalid symbol or timeframe
        :raises InsufficientHistoricalDataError: If insufficient data for requested time range (when since is specified)

        .. note::
            Volume is always 0 as GMX API doesn't provide volume data

        Example::

            # Fetch last 100 hourly candles for ETH
            candles = gmx.fetch_ohlcv("ETH/USD", "1h", limit=100)

            # Fetch candles since specific time
            since = int(time.time() * 1000) - 86400000
            candles = gmx.fetch_ohlcv("ETH/USD", "1h", since=since)

            # Each candle: [timestamp, open, high, low, close, volume]
            for candle in candles:
                timestamp, o, h, l, c, v = candle
                print(f"{timestamp}: O:{o} H:{h} L:{l} C:{c} V:{v}")
        """
        # TODO: Keeping fot CCXT compatibility. Not using this parameter for now
        if params is None:
            params = {}

        # Ensure markets are loaded
        self.load_markets()

        # Get market info and extract GMX token symbol
        market_info = self.market(symbol)
        token_symbol = self._resolve_market_token_symbol(market_info)

        # Validate timeframe
        if timeframe not in self.timeframes:
            raise ValueError(
                f"Invalid timeframe: {timeframe}. Supported: {list(self.timeframes.keys())}",
            )

        gmx_period = self.timeframes[timeframe]

        # --- Data source: GMX REST API v1 (production) ---
        # Endpoint: /prices/candles  (gmxinfra.io)
        # Response: {"candles": [[ts_sec, o, h, l, c], ...]}
        #
        # The v2 /prices/ohlcv endpoint (DigitalOcean-hosted) is available via
        # api.get_ohlcv() for ad-hoc use but is NOT used here in the live trading
        # path — it returns 400 for some symbols (e.g. wstETH) and times out
        # intermittently, adding 3×retry latency on every bot loop.  Keep v1 as
        # the sole production source until the v2 endpoint is proven stable.
        try:
            response = self.api.get_candlesticks(token_symbol, gmx_period)
        except GMXAPIUnavailable as exc:
            raise ExchangeNotAvailable(str(exc)) from exc
        candles_data = response.get("candles", [])
        ohlcv = self.parse_ohlcvs(candles_data, market_info, timeframe, since, limit)

        # Validate data sufficiency for backtesting
        _validate_ohlcv_data_sufficiency(
            ohlcv=ohlcv,
            symbol=symbol,
            timeframe=timeframe,
            since=since,
            params=params,
        )

        return ohlcv

    def parse_ohlcvs(
        self,
        ohlcvs: list[list],
        market: dict[str, Any] | None = None,
        timeframe: str = "1m",  # CCXT uses this format so adding this for interface compatibility
        since: int | None = None,
        limit: int | None = None,
        use_tail: bool = True,
    ) -> list[list]:
        """Parse multiple OHLCV candles from GMX format to CCXT format.

        Converts GMX candlestick data (5 fields) to CCXT format (6 fields with volume).
        Applies filtering based on 'since' timestamp and 'limit' parameters.

        :param ohlcvs: list of raw OHLCV data from GMX API (V will be always 0 for GMX)
        :type ohlcvs: list[list]
        :param market: Market information dictionary (optional)
        :type market: dict[str, Any] | None
        :param timeframe: Candlestick interval
        :type timeframe: str
        :param since: Filter candles after this timestamp (ms)
        :type since: int | None
        :param limit: Maximum number of candles to return
        :type limit: int | None
        :param use_tail: If True, return the most recent candles when limiting
        :type use_tail: bool
        :return: list of parsed OHLCV candles in CCXT format
        :rtype: list[list]
        """
        parsed = [self.parse_ohlcv(ohlcv, market) for ohlcv in ohlcvs]

        # Sort by timestamp (ascending)
        parsed = sorted(parsed, key=lambda x: x[0])

        # Filter by 'since' parameter if provided
        if since is not None:
            parsed = [candle for candle in parsed if candle[0] >= since]

        # Apply limit
        if limit is not None and len(parsed) > limit:
            if use_tail:
                # Return the most recent 'limit' candles
                parsed = parsed[-limit:]
            else:
                # Return the oldest 'limit' candles
                parsed = parsed[:limit]

        return parsed

    def parse_ticker(
        self,
        ticker: dict,
        market: dict = None,
    ) -> dict:
        """
        Parse GMX ticker data to CCXT format.

        :param ticker: Raw ticker data from GMX API
        :param market: Market structure from load_markets()
        :return: CCXT-formatted ticker::

            {
                "symbol": "ETH/USD",
                "timestamp": 1234567890000,
                "datetime": "2021-01-01T00:00:00.000Z",
                "high": None,  # Calculated separately from OHLCV
                "low": None,  # Calculated separately from OHLCV
                "bid": last_price,  # GMX doesn't have order books
                "bidVolume": None,
                "ask": last_price,
                "askVolume": None,
                "vwap": None,
                "open": None,  # Calculated separately from OHLCV
                "close": 3350.0,  # Current price
                "last": 3350.0,  # Current price
                "previousClose": None,
                "change": None,
                "percentage": None,
                "average": None,
                "baseVolume": None,  # GMX doesn't provide volume
                "quoteVolume": None,
                "info": {...},  # Raw GMX ticker data
            }
        """
        # Get current timestamp
        timestamp = self.milliseconds()

        # Load token metadata if not already loaded (for decimal conversion)
        self._load_token_metadata()

        # Extract price from ticker
        # GMX API ticker structure: {"maxPrice": "339822976278", "minPrice": "339695402118", "tokenAddress": "0x..."}
        # Price decimal format depends on token type:
        # - Non-synthetic tokens: 12 decimals
        # - Synthetic tokens: (30 - token_decimals) decimals
        max_price = self.safe_string(ticker, "maxPrice")
        min_price = self.safe_string(ticker, "minPrice")
        token_address = self.safe_string(ticker, "tokenAddress", "").lower()

        # Get token metadata for correct decimal conversion
        token_meta = self._token_metadata.get(token_address)
        if not token_meta:
            raise ValueError(f"Token metadata not found for {token_address}. Ensure load_markets() was called and token exists in GMX API.")
        token_decimals = token_meta.get("decimals")
        if token_decimals is None:
            raise ValueError(f"Token decimals not found for {token_address}. Cannot safely convert prices.")

        # Convert from appropriate decimal format to float
        # GMX uses 30-decimal PRECISION for all prices
        # Formula: price_usd = raw_price / 10^(30 - token_decimals)
        # Examples: BTC (8 decimals) = 10^22, ETH (18 decimals) = 10^12
        last_price = None
        if max_price and min_price:
            price_decimals = 30 - token_decimals

            max_price_float = float(max_price) / (10**price_decimals)
            min_price_float = float(min_price) / (10**price_decimals)
            # Use midpoint as last price
            last_price = (max_price_float + min_price_float) / 2

        return {
            "symbol": self.safe_string(market, "symbol"),
            "timestamp": timestamp,
            "datetime": self.iso8601(timestamp),
            "high": None,  # Will calculate from OHLCV in fetch_ticker
            "low": None,  # Will calculate from OHLCV in fetch_ticker
            "bid": last_price,  # TEMPORARY: Using last price for testing
            "bidVolume": None,
            "ask": last_price,  # TEMPORARY: Using last price for testing
            "askVolume": None,
            "vwap": None,
            "open": None,  # Will calculate from OHLCV in fetch_ticker
            "close": last_price,
            "last": last_price,
            "previousClose": None,
            "change": None,
            "percentage": None,
            "average": None,
            "baseVolume": None,  # GMX doesn't track volume
            "quoteVolume": None,
            "info": ticker.copy(),  # Copy to avoid mutating cached ticker
        }

    def _get_bulk_market_infos(self, ttl: int = 60) -> dict:
        """Return a cached addr→market-info dict, refreshed at most once per ``ttl`` seconds.

        Replaces per-symbol ``get_market_infos(limit=1)`` calls inside
        ``fetch_open_interest`` and ``fetch_funding_rate`` with a single bulk
        ``get_market_infos(limit=200)`` shared across all symbols.

        :param ttl: Cache lifetime in seconds (default 60).
        :return: Dict mapping lowercase market-token address to the latest market-info record.
        """
        now = time.monotonic()
        if now - self._bulk_market_infos_ts < ttl and self._bulk_market_infos_by_addr:
            return self._bulk_market_infos_by_addr

        if not self.subsquid:
            return {}

        try:
            count = self.subsquid.get_market_count()
            all_infos = self.subsquid.get_market_infos(limit=count + 1)
            by_addr: dict = {}
            for mi in all_infos:
                addr = mi.get("marketTokenAddress", "").lower()
                if addr:
                    by_addr[addr] = mi
            self._bulk_market_infos_by_addr = by_addr
            self._bulk_market_infos_ts = now
            logger.debug(
                "_get_bulk_market_infos: refreshed cache with %d markets (limit=%d)",
                len(by_addr),
                count,
            )
        except Exception as e:
            logger.warning("_get_bulk_market_infos: bulk fetch failed, using stale cache: %s", e)

        return self._bulk_market_infos_by_addr

    def fetch_open_interest(
        self,
        symbol: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Fetch current open interest for a symbol.

        This method returns the current open interest data for both long and short
        positions on GMX protocol using the fast Subsquid GraphQL endpoint.

        Follows CCXT standard by aggregating long + short into openInterestValue,
        while preserving granular long/short breakdown in info field.

        :param symbol: Unified symbol (e.g., "ETH/USD", "BTC/USD")
        :type symbol: str
        :param params: Additional parameters - can include "market_address" to query specific market
        :type params: dict[str, Any] | None
        :returns: dictionary with open interest information::

            {
                "symbol": "ETH/USD",
                "baseVolume": None,
                "quoteVolume": None,
                "openInterestAmount": 12345.67,  # Total OI in tokens (ETH)
                "openInterestValue": 37615898.78,  # Aggregated long + short OI in USD
                "timestamp": 1234567890000,
                "datetime": "2021-01-01T00:00:00.000Z",
                "info": {
                    "longOpenInterest": 18807949.39,  # Long OI in USD (parsed)
                    "shortOpenInterest": 18807949.39,  # Short OI in USD (parsed)
                    "longOpenInterestTokens": 6172.835,  # Long OI in ETH (parsed)
                    "shortOpenInterestTokens": 6172.835,  # Short OI in ETH (parsed)
                    ...  # Raw Subsquid data + raw USD/token values
                }
            }

        :rtype: dict[str, Any]
        :raises ValueError: If invalid symbol or markets not loaded

        Example::

            # Get current open interest for ETH
            oi = gmx.fetch_open_interest("ETH/USD")
            print(f"Total OI: {oi['openInterestAmount']:.2f} ETH")
            print(f"Total OI: ${oi['openInterestValue']:,.0f}")

            # Access long/short breakdown from info field
            print(f"Long: {oi['info']['longOpenInterestTokens']:.2f} ETH")
            print(f"Short: {oi['info']['shortOpenInterestTokens']:.2f} ETH")
            print(f"Long: ${oi['info']['longOpenInterest']:,.0f}")
            print(f"Short: ${oi['info']['shortOpenInterest']:,.0f}")

        .. note::
            Data is fetched from Subsquid GraphQL endpoint for fast access.
            Long/short breakdown is available in the info field.
        """
        if params is None:
            params = {}

        # Ensure markets are loaded
        self.load_markets()

        # Get market info
        market_info = self.market(symbol)
        market_address = params.get(
            "market_address",
            market_info["info"]["market_token"],
        )

        # Use bulk cache — one Subsquid query per minute shared across all symbols
        bulk = self._get_bulk_market_infos()
        raw_info = bulk.get(market_address.lower())

        if raw_info is None:
            raise ValueError(f"No market info found for {symbol}")

        # Parse using helper method (pass market for symbol)
        return self.parse_open_interest(raw_info, market_info)

    def fetch_open_interest_history(
        self,
        symbol: str,
        timeframe: str = "1h",
        since: int | None = None,
        limit: int | None = None,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Fetch historical open interest data from Subsquid.

        Retrieves historical open interest snapshots from the GMX Subsquid GraphQL endpoint.
        Data includes long and short open interest values over time.

        :param symbol: Unified symbol (e.g., "ETH/USD")
        :type symbol: str
        :param timeframe: Time interval (note: data is snapshot-based, not aggregated)
        :type timeframe: str
        :param since: Start timestamp in milliseconds
        :type since: int | None
        :param limit: Maximum number of records (default: 100)
        :type limit: int | None
        :param params: Additional parameters (e.g., {"market_address": "0x..."})
        :type params: dict[str, Any] | None
        :returns: list of historical open interest snapshots
        :rtype: list[dict[str, Any]]
        :raises ValueError: If invalid symbol or markets not loaded

        Example::

            # Get historical OI for ETH
            history = exchange.fetch_open_interest_history("ETH/USD", limit=50)
            for snapshot in history:
                print(f"{snapshot['datetime']}: ${snapshot['openInterestValue']:,.0f}")

        .. note::
            Data is fetched from Subsquid GraphQL endpoint.
            Returns snapshots, not time-aggregated data.
        """
        if params is None:
            params = {}

        if limit is None:
            limit = 100

        # Ensure markets are loaded for market info
        self.load_markets()

        # Get market info for symbol
        market_info = self.market(symbol) if symbol else None
        market_address = params.get("market_address")
        if market_info and not market_address:
            market_address = market_info["info"]["market_token"]

        market_infos = self.subsquid.get_market_infos(
            market_address=market_address,
            limit=limit,
        )

        result = []
        for info in market_infos:
            parsed = self.parse_open_interest(info, market_info)
            result.append(parsed)

        return result

    def fetch_open_interests(
        self,
        symbols: list[str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """
        Fetch open interest for multiple symbols at once.

        :param symbols: List of symbols (e.g., ["ETH/USD", "BTC/USD"]). If None, fetch all markets.
        :type symbols: list[str] | None
        :param params: Additional parameters
        :type params: dict[str, Any] | None
        :return: Dictionary mapping symbols to open interest data
        :rtype: dict[str, dict[str, Any]]

        Example::

            # Fetch OI for multiple markets
            ois = gmx.fetch_open_interests(["ETH/USD", "BTC/USD", "ARB/USD"])
            for symbol, oi in ois.items():
                print(f"{symbol}: ${oi['openInterestValue']:,.0f}")

            # Fetch OI for all markets
            all_ois = gmx.fetch_open_interests()
        """
        if params is None:
            params = {}

        self.load_markets()

        # If no symbols specified, use all markets
        if symbols is None:
            symbols = list(self.markets.keys())

        # Fetch all market infos in one Subsquid call, then look up per-symbol
        # Avoids N sequential per-market queries when called for many symbols
        all_market_infos_by_addr: dict = {}
        if self.subsquid:
            try:
                all_minfos = self.subsquid.get_market_infos(limit=200)
                for mi in all_minfos:
                    addr = mi.get("marketTokenAddress", "").lower()
                    if addr:
                        all_market_infos_by_addr[addr] = mi
            except Exception as e:
                logger.warning("fetch_open_interests: failed to pre-fetch market infos: %s", e)

        result = {}
        for symbol in symbols:
            try:
                market_info_ccxt = self.market(symbol)
                market_address = market_info_ccxt["info"]["market_token"]
                raw_info = all_market_infos_by_addr.get(market_address.lower())
                if raw_info is None:
                    continue
                oi = self.parse_open_interest(raw_info, market_info_ccxt)
                result[oi["symbol"]] = oi
            except Exception as e:
                # Skip symbols that fail (e.g., swap-only markets without OI data)
                continue

        return result

    def parse_open_interest(
        self,
        interest: dict[str, Any],
        market: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Parse raw open interest data to CCXT format.

        Follows CCXT pattern: aggregates long + short into standard fields,
        preserves granular breakdown in info field.

        :param interest: Raw market info from Subsquid with fields:
            - longOpenInterestUsd: Long OI in USD (30 decimals)
            - shortOpenInterestUsd: Short OI in USD (30 decimals)
            - longOpenInterestInTokens: Long OI in tokens (token decimals)
            - shortOpenInterestInTokens: Short OI in tokens (token decimals)
        :type interest: dict[str, Any]
        :param market: Market information (CCXT market structure)
        :type market: dict[str, Any] | None
        :return: Parsed open interest in CCXT format with structure::

            {
                "symbol": "ETH/USD",
                "openInterestAmount": 12345.67,  # Total OI in tokens (ETH)
                "openInterestValue": 37615898.78,  # Total OI in USD
                "timestamp": 1234567890000,
                "datetime": "2021-01-01T00:00:00.000Z",
                "info": {
                    "longOpenInterest": 18807949.39,  # Long OI in USD (parsed)
                    "shortOpenInterest": 18807949.39,  # Short OI in USD (parsed)
                    "longOpenInterestUsd": "...",  # Long OI in USD (raw 30 decimals)
                    "shortOpenInterestUsd": "...",  # Short OI in USD (raw 30 decimals)
                    "longOpenInterestTokens": 6172.835,  # Long OI in ETH (parsed)
                    "shortOpenInterestTokens": 6172.835,  # Short OI in ETH (parsed)
                    "longOpenInterestInTokens": "...",  # Long OI (raw with decimals)
                    "shortOpenInterestInTokens": "...",  # Short OI (raw with decimals)
                    ...  # Additional Subsquid fields
                }
            }

        :rtype: dict[str, Any]

        Example::

            raw_data = subsquid.get_market_infos(market_address, limit=1)[0]
            market_info = gmx.market("ETH/USD")
            parsed = gmx.parse_open_interest(raw_data, market_info)

            # Access aggregated values
            print(f"Total OI: {parsed['openInterestAmount']:.2f} ETH")
            print(f"Total OI: ${parsed['openInterestValue']:,.2f} USD")

            # Access long/short breakdown
            print(f"Long: {parsed['info']['longOpenInterestTokens']:.2f} ETH")
            print(f"Short: {parsed['info']['shortOpenInterestTokens']:.2f} ETH")
        """
        # Parse 30-decimal USD values
        long_oi_usd_raw = interest.get("longOpenInterestUsd", 0)
        short_oi_usd_raw = interest.get("shortOpenInterestUsd", 0)

        # Convert from 30 decimals to float
        long_oi_usd = float(long_oi_usd_raw) / 10**PRECISION if long_oi_usd_raw else 0.0
        short_oi_usd = float(short_oi_usd_raw) / 10**PRECISION if short_oi_usd_raw else 0.0
        total_oi_usd = long_oi_usd + short_oi_usd

        # Parse token amounts (if available)
        long_oi_tokens_raw = interest.get("longOpenInterestInTokens", 0)
        short_oi_tokens_raw = interest.get("shortOpenInterestInTokens", 0)

        # Convert token amounts to human-readable (need decimals from market info)
        long_oi_tokens = 0.0
        short_oi_tokens = 0.0
        total_oi_tokens = None

        if market and (long_oi_tokens_raw or short_oi_tokens_raw):
            try:
                # Get index token address and decimals
                index_token_address = market["info"]["index_token"]
                decimals = self.subsquid.get_token_decimals(index_token_address)

                # Convert to human-readable amounts
                long_oi_tokens = float(long_oi_tokens_raw) / (10**decimals) if long_oi_tokens_raw else 0.0
                short_oi_tokens = float(short_oi_tokens_raw) / (10**decimals) if short_oi_tokens_raw else 0.0
                total_oi_tokens = long_oi_tokens + short_oi_tokens
            except (KeyError, TypeError, ValueError):
                # If we can't get decimals, leave as None
                pass

        # Get timestamp (use current time as Subsquid doesn't provide snapshot timestamp)
        timestamp = self.milliseconds()

        # Build enriched info dict with both parsed and raw values
        info_dict = {
            # USD values (parsed from 30 decimals)
            "longOpenInterest": long_oi_usd,
            "shortOpenInterest": short_oi_usd,
            # USD values (raw 30 decimals)
            "longOpenInterestUsd": long_oi_usd_raw,
            "shortOpenInterestUsd": short_oi_usd_raw,
            # Token amounts (parsed, human-readable)
            "longOpenInterestTokens": long_oi_tokens,
            "shortOpenInterestTokens": short_oi_tokens,
            # Token amounts (raw with decimals)
            "longOpenInterestInTokens": long_oi_tokens_raw,
            "shortOpenInterestInTokens": short_oi_tokens_raw,
            **interest,  # Include all raw Subsquid data
        }

        return {
            "symbol": self.safe_string(market, "symbol"),
            "baseVolume": None,  # GMX doesn't provide volume data
            "quoteVolume": None,  # GMX doesn't provide volume data
            "openInterestAmount": total_oi_tokens,  # Total in tokens (raw)
            "openInterestValue": total_oi_usd,  # Total in USD
            "timestamp": timestamp,
            "datetime": self.iso8601(timestamp),
            "info": info_dict,
        }

    def fetch_funding_rate(
        self,
        symbol: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Fetch current funding rate for a symbol.

        This method returns the current funding rate for both long and short
        positions on GMX protocol using the fast Subsquid GraphQL endpoint.

        :param symbol: Unified symbol (e.g., "ETH/USD", "BTC/USD")
        :type symbol: str
        :param params: Additional parameters - can include "market_address" to query specific market
        :type params: dict[str, Any] | None
        :returns: dictionary with funding rate information::

            {
                "symbol": "ETH/USD",
                "fundingRate": 0.0001,  # Per-second rate (as decimal)
                "longFundingRate": 0.0001,  # Long position rate (per-second)
                "shortFundingRate": -0.0001,  # Short position rate (per-second)
                "fundingTimestamp": 1234567890000,
                "fundingDatetime": "2021-01-01T00:00:00.000Z",
                "timestamp": 1234567890000,
                "datetime": "2021-01-01T00:00:00.000Z",
                "info": {...},  # Raw Subsquid data
            }

        :rtype: dict[str, Any]
        :raises ValueError: If invalid symbol or markets not loaded

        Example::

            # Get current funding rate for BTC
            fr = exchange.fetch_funding_rate("BTC/USD")
            # Convert per-second to hourly
            hourly_rate = fr["fundingRate"] * 3600
            print(f"Hourly funding: {hourly_rate:.6f}")

            # Positive rate = longs pay shorts
            # Negative rate = shorts pay longs

        .. note::
            Data is fetched from Subsquid GraphQL endpoint for fast access.
            Rates are per-second values. Multiply by 3600 for hourly rate.
        """
        if params is None:
            params = {}

        # Ensure markets are loaded
        self.load_markets()

        # Get market info
        market_info = self.market(symbol)
        market_address = params.get(
            "market_address",
            market_info["info"]["market_token"],
        )

        # Use bulk cache — one Subsquid query per minute shared across all symbols
        bulk = self._get_bulk_market_infos()
        info = bulk.get(market_address.lower())

        if info is None:
            raise ValueError(f"No market info found for {symbol}")

        # Parse 30-decimal funding rate values
        funding_per_second = float(info.get("fundingFactorPerSecond", 0)) / 10**PRECISION
        longs_pay_shorts = info.get("longsPayShorts", True)

        # Determine direction based on longsPayShorts flag
        if longs_pay_shorts:
            long_funding = funding_per_second
            short_funding = -funding_per_second
        else:
            long_funding = -funding_per_second
            short_funding = funding_per_second

        timestamp = self.milliseconds()

        return {
            "symbol": market_info["symbol"],  # Use canonical symbol (ETH/USDC:USDC)
            "fundingRate": funding_per_second,  # Per-second rate
            "longFundingRate": long_funding,  # GMX-specific field
            "shortFundingRate": short_funding,  # GMX-specific field
            "fundingTimestamp": timestamp,
            "fundingDatetime": datetime.fromtimestamp(timestamp / 1000).isoformat() + "Z",
            "timestamp": timestamp,
            "datetime": datetime.fromtimestamp(timestamp / 1000).isoformat() + "Z",
            "info": info,
        }

    def fetch_funding_rate_history(
        self,
        symbol: str,
        since: int | None = None,
        limit: int | None = None,
        params: dict | None = None,
    ) -> list[dict[str, Any]]:
        """
        Fetch historical funding rate data from Subsquid.

        Retrieves historical funding rate snapshots from the GMX Subsquid GraphQL endpoint.
        Data includes funding rates per second and direction (longs pay shorts or vice versa).

        :param symbol: Unified symbol (e.g., "ETH/USD")
        :type symbol: str
        :param since: Start timestamp in milliseconds
        :type since: int | None
        :param limit: Maximum number of records (default: 100)
        :type limit: int | None
        :param params: Additional parameters (e.g., {"market_address": "0x..."})
        :type params: dict | None
        :returns: list of historical funding rate snapshots
        :rtype: list[dict[str, Any]]
        :raises ValueError: If invalid symbol or markets not loaded

        Example::

            # Get historical funding rates for BTC
            history = exchange.fetch_funding_rate_history("BTC/USD", limit=50)
            for snapshot in history:
                rate = snapshot["fundingRate"]
                print(f"{snapshot['datetime']}: {rate * 100:.6f}% per hour")

        .. note::
            Data is fetched from Subsquid GraphQL endpoint.
            Funding rates are per-second values, multiply by 3600 for hourly rate.
        """
        if params is None:
            params = {}

        if limit is None:
            limit = 100

        # Get canonical symbol from market
        market_info = self.market(symbol)
        canonical_symbol = market_info["symbol"]

        market_address = params.get("market_address")
        since_seconds = since // 1000 if since else None

        market_infos = self.subsquid.get_market_infos(
            market_address=market_address,
            limit=limit,
        )

        result = []
        for info in market_infos:
            funding_per_second = float(info.get("fundingFactorPerSecond", 0)) / 10**PRECISION
            longs_pay_shorts = info.get("longsPayShorts", True)

            # Try to extract timestamp from ID or use current time
            timestamp_ms = None
            try:
                info_id = info.get("id", "")
                # Subsquid IDs often contain block number or timestamp
                # For now, we'll use current time if no explicit timestamp field
                timestamp_ms = self.milliseconds()
            except Exception:
                timestamp_ms = self.milliseconds()

            datetime_str = datetime.fromtimestamp(timestamp_ms / 1000).isoformat() + "Z"

            result.append(
                {
                    "symbol": canonical_symbol,
                    "fundingRate": funding_per_second,
                    "longFundingRate": funding_per_second if longs_pay_shorts else -funding_per_second,
                    "shortFundingRate": -funding_per_second if longs_pay_shorts else funding_per_second,
                    "fundingTimestamp": timestamp_ms,
                    "fundingDatetime": datetime_str,
                    "timestamp": timestamp_ms,
                    "datetime": datetime_str,
                    "info": info,
                }
            )

        return result

    def fetch_funding_history(
        self,
        symbol: str | None = None,
        since: int | None = None,
        limit: int | None = None,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Fetch funding fee payment history for positions.

        GMX V2 does not track historical funding fee payments per position.
        This method returns an empty list to indicate no funding history is available.
        Freqtrade will calculate funding fees as 0.0 when summing the empty list.

        :param symbol: Unified symbol (e.g., "ETH/USD", "BTC/USD") - not used
        :type symbol: str | None
        :param since: Timestamp in milliseconds - not used
        :type since: int | None
        :param limit: Maximum number of records - not used
        :type limit: int | None
        :param params: Additional parameters - not used
        :type params: dict[str, Any] | None
        :returns: Empty list (GMX doesn't provide funding history)
        :rtype: list[dict[str, Any]]

        .. note::
            GMX V2 does not track historical funding fee payments. Funding fees
            are continuously accrued and settled, but the protocol does not
            maintain a queryable history of past payments.

            If you need funding rate history (not payment history), use
            fetch_funding_rate_history() instead.
        """
        logger.warning("fetch_funding_history() called but GMX V2 does not track historical funding fee payments. Returning empty list (funding fees will be calculated as 0.0).")
        return []

    def fetch_ticker(
        self,
        symbol: str,
        params: dict = None,
    ) -> dict:
        """
        Fetch ticker data for a single market.

        Gets current price and 24h statistics for the specified market.
        Note: GMX doesn't provide 24h high/low, so these are calculated from recent OHLCV.

        :param symbol: CCXT symbol (e.g., "ETH/USD")
        :param params: Optional parameters (not used currently)
        :return: CCXT-formatted ticker (see parse_ticker for structure)

        Example::

            ticker = gmx.fetch_ticker("ETH/USD")
            print(f"Current price: ${ticker['last']}")
            print(f"24h high: ${ticker['high']}")
        """
        params = params or {}
        self.load_markets()

        # Get market info
        market = self.market(symbol)

        # Get index token address for this market
        index_token_address = market["info"]["index_token"]

        # Fetch ticker from GMX API
        try:
            all_tickers = self.api.get_tickers()
        except GMXAPIUnavailable as exc:
            raise ExchangeNotAvailable(str(exc)) from exc

        # Find ticker for this token
        ticker = None
        for t in all_tickers:
            if t.get("tokenAddress", "").lower() == index_token_address.lower():
                ticker = t
                break

        if not ticker:
            raise ExchangeNotAvailable(f"No ticker data found for {symbol}")

        # Parse to CCXT format
        result = self.parse_ticker(ticker, market)

        # Perform price sanity check if enabled
        if self._price_sanity_config.enabled:
            try:
                from eth_defi.gmx.price_sanity import (
                    PriceSanityAction,
                    PriceSanityException,
                    check_price_sanity,
                )

                # Get oracle prices (lazy initialization)
                if self._oracle_prices_instance is None:
                    self._oracle_prices_instance = OraclePrices(self.config.get_chain())
                oracle_prices = self._oracle_prices_instance.get_recent_prices()

                # Get token decimals from market info
                # Try multiple sources for compatibility with different loading modes
                token_decimals = None

                # First try market_metadata (RPC mode)
                market_metadata = market["info"].get("market_metadata")
                if market_metadata:
                    token_decimals = market_metadata.get("decimals")

                # Fall back to _token_metadata (REST API mode, loaded by parse_ticker)
                if not token_decimals and self._token_metadata:
                    token_meta = self._token_metadata.get(index_token_address.lower(), {})
                    token_decimals = token_meta.get("decimals")

                # Last resort: direct field in info (if added by some loading mode)
                if not token_decimals:
                    token_decimals = market["info"].get("index_token_decimals")

                if not token_decimals:
                    logger.debug(
                        "Cannot get decimals for %s, skipping price sanity check",
                        index_token_address,
                    )
                    return result  # Return ticker without sanity check

                # Normalise token address for lookup
                # Oracle prices use checksum addresses, so we need to normalise
                try:
                    oracle_address = to_checksum_address(index_token_address)
                except (ValueError, AttributeError):
                    oracle_address = index_token_address

                # Handle testnet address translation
                if hasattr(self.config, "get_chain") and self.config.get_chain() in [
                    "arbitrum_sepolia",
                    "avalanche_fuji",
                ]:
                    from eth_defi.gmx.core.oracle import _TESTNET_TO_MAINNET_ADDRESSES

                    testnet_mappings = _TESTNET_TO_MAINNET_ADDRESSES.get(self.config.get_chain(), {})
                    oracle_address = testnet_mappings.get(oracle_address, oracle_address)

                # Get oracle price for this token
                oracle_price = oracle_prices.get(oracle_address)

                if oracle_price:
                    # Perform sanity check
                    sanity_result = check_price_sanity(
                        oracle_price=oracle_price,
                        ticker_price=ticker,
                        token_address=index_token_address,
                        token_decimals=token_decimals,
                        config=self._price_sanity_config,
                    )

                    # Store result in ticker info
                    result["info"]["price_sanity_check"] = {
                        "passed": sanity_result.passed,
                        "deviation_percent": sanity_result.deviation_percent,
                        "oracle_price_usd": sanity_result.oracle_price_usd,
                        "ticker_price_usd": sanity_result.ticker_price_usd,
                        "action_taken": sanity_result.action_taken.value,
                        "timestamp": sanity_result.timestamp.isoformat(),
                        "reason": sanity_result.reason,
                    }

                    # Apply action if check failed
                    if not sanity_result.passed:
                        if sanity_result.action_taken == PriceSanityAction.use_oracle_warn:
                            # Use oracle price instead of ticker price
                            result["last"] = sanity_result.oracle_price_usd
                            result["close"] = sanity_result.oracle_price_usd
                            result["bid"] = sanity_result.oracle_price_usd
                            result["ask"] = sanity_result.oracle_price_usd
                        # use_ticker_warn and raise_exception are already handled by check_price_sanity

            except PriceSanityException:
                # Re-raise price sanity exceptions
                raise
            except Exception as e:
                # Log but don't fail on sanity check errors
                logger.warning(
                    "Price sanity check failed for %s: %s. Continuing with ticker price.",
                    symbol,
                    str(e),
                )

        # Calculate 24h high/low from recent OHLCV (last 24 hours of 1h candles)
        try:
            since = self.milliseconds() - (24 * 60 * 60 * 1000)  # 24 hours ago
            ohlcv = self.fetch_ohlcv(symbol, "1h", since=since, limit=24)

            if ohlcv:
                # Extract highs and lows
                highs = [candle[2] for candle in ohlcv]  # Index 2 is high
                lows = [candle[3] for candle in ohlcv]  # Index 3 is low

                result["high"] = max(highs) if highs else None
                result["low"] = min(lows) if lows else None

                # Also get open from first candle
                result["open"] = ohlcv[0][1] if ohlcv else None  # Index 1 is open
        except Exception:
            # If OHLCV fetch fails, leave high/low as None
            pass

        return result

    def fetch_tickers(
        self,
        symbols: list[str] = None,
        params: dict = None,
    ) -> dict:
        """
        Fetch ticker data for multiple markets at once.

        :param symbols: List of CCXT symbols to fetch. If None, fetches all markets.
        :param params: Optional parameters (not used currently)
        :return: Dict mapping symbols to ticker data::

            {
                "ETH/USD": {...},
                "BTC/USD": {...},
                ...
            }

        Example::

            # Fetch all tickers
            tickers = gmx.fetch_tickers()

            # Fetch specific symbols
            tickers = gmx.fetch_tickers(["ETH/USD", "BTC/USD"])
        """
        params = params or {}
        self.load_markets()

        # Fetch all tickers from GMX API once
        try:
            all_tickers = self.api.get_tickers()
        except GMXAPIUnavailable as exc:
            raise ExchangeNotAvailable(str(exc)) from exc

        # Build mapping of token address to ticker data
        ticker_by_address = {}
        for ticker in all_tickers:
            address = ticker.get("tokenAddress", "").lower()
            if address:
                ticker_by_address[address] = ticker

        # If symbols specified, filter to those; otherwise use all markets
        if symbols is not None:
            target_symbols = symbols
        else:
            target_symbols = list(self.markets.keys())

        # Parse ticker for each requested symbol (first pass - basic ticker data)
        result = {}
        symbols_needing_ohlcv = []
        since = self.milliseconds() - (24 * 60 * 60 * 1000)

        for symbol in target_symbols:
            try:
                market = self.market(symbol)
                canonical_symbol = market["symbol"]
                index_token_address = market["info"]["index_token"].lower()

                if index_token_address in ticker_by_address:
                    ticker_data = ticker_by_address[index_token_address]
                    result[canonical_symbol] = self.parse_ticker(ticker_data, market)
                    symbols_needing_ohlcv.append(canonical_symbol)
            except Exception:
                pass

        # Fetch OHLCV data in parallel for 24h high/low calculation
        if symbols_needing_ohlcv:
            max_workers = int(os.environ.get("MAX_WORKERS", "4"))
            ohlcv_map = {}

            try:
                with ThreadPoolExecutor(max_workers=min(max_workers, len(symbols_needing_ohlcv))) as executor:
                    future_to_symbol = {executor.submit(self._fetch_ohlcv_for_ticker, sym, since): sym for sym in symbols_needing_ohlcv}

                    for future in as_completed(future_to_symbol, timeout=60):
                        symbol, ohlcv = future.result()
                        if ohlcv:
                            ohlcv_map[symbol] = ohlcv

            except Exception as e:
                logger.warning("Parallel OHLCV fetch failed, falling back to sequential: %s", e)
                for sym in symbols_needing_ohlcv:
                    _, ohlcv = self._fetch_ohlcv_for_ticker(sym, since)
                    if ohlcv:
                        ohlcv_map[sym] = ohlcv

            # Apply OHLCV data to tickers
            for symbol, ohlcv in ohlcv_map.items():
                if symbol in result and ohlcv:
                    highs = [candle[2] for candle in ohlcv]
                    lows = [candle[3] for candle in ohlcv]
                    result[symbol]["high"] = max(highs) if highs else None
                    result[symbol]["low"] = min(lows) if lows else None
                    result[symbol]["open"] = ohlcv[0][1] if ohlcv else None

        return result

    def _fetch_ohlcv_for_ticker(
        self,
        symbol: str,
        since: int,
    ) -> tuple[str, list | None]:
        """Fetch 24h OHLCV data for a single ticker.

        :param symbol: Market symbol (e.g., "ETH/USDC:USDC")
        :param since: Start timestamp in milliseconds
        :return: Tuple of (symbol, ohlcv_data) or (symbol, None) on error
        """
        try:
            ohlcv = self.fetch_ohlcv(symbol, "1h", since=since, limit=24)
            return symbol, ohlcv
        except Exception as e:
            logger.debug("Failed to fetch OHLCV for %s: %s", symbol, e)
            return symbol, None

    def fetch_apy(
        self,
        symbol: str | None = None,
        period: str = "30d",
        params: dict | None = None,
    ) -> dict[str, Any] | float | None:
        """Fetch APY (Annual Percentage Yield) data for GMX markets.

        Retrieves yield data from GMX REST API with disk caching support.
        Can fetch APY for a specific market or all markets at once.

        :param symbol:
            CCXT market symbol (e.g., "ETH/USDC:USDC").
            If None, returns APY for all markets as a dictionary.
        :param period:
            Time period for APY calculation.
            Valid values: '1d', '7d', '30d', '90d', '180d', '1y', 'total'
            Default: '30d'
        :param params:
            Optional parameters (not used currently)
        :return:
            If symbol is specified: float APY value or None if not found
            If symbol is None: dict mapping symbols to APY values
        :raises ValueError: If period is invalid

        Example::

            # Fetch 30-day APY for specific market
            apy = gmx.fetch_apy("ETH/USDC:USDC", period="30d")
            print(f"ETH/USDC APY: {apy * 100:.2f}%")

            # Fetch APY for all markets
            all_apy = gmx.fetch_apy(period="7d")
            for symbol, apy_value in all_apy.items():
                print(f"{symbol}: {apy_value * 100:.2f}%")
        """
        params = params or {}

        # Ensure markets are loaded
        self.load_markets()

        # Try disk cache first
        cached_apy = None
        if self._market_cache is not None:
            try:
                cached_apy = self._market_cache.get_apy(period=period, check_expiry=True)
                if cached_apy:
                    logger.debug("Using cached APY data for period %s", period)
            except Exception as e:
                logger.warning("Failed to read APY from disk cache: %s", e)

        # Fetch from API if cache miss
        if cached_apy is None:
            try:
                apy_response = self.api.get_apy(period=period, use_cache=True)
                cached_apy = apy_response.get("markets", {})

                # Save to disk cache
                if self._market_cache is not None and cached_apy:
                    try:
                        self._market_cache.set_apy(
                            data=cached_apy,
                            period=period,
                            ttl=None,  # Use default TTL from constants
                        )
                        logger.debug("Saved APY data to disk cache for period %s", period)
                    except Exception as e:
                        logger.warning("Failed to save APY to disk cache: %s", e)

            except Exception as e:
                logger.error("Failed to fetch APY data from API: %s", e)
                return None if symbol else {}

        # Build mapping of market token address to CCXT symbol
        market_token_to_symbol = {}
        for ccxt_symbol, market_info in self.markets.items():
            market_token = market_info["info"].get("market_token", "").lower()
            if market_token:
                market_token_to_symbol[market_token] = ccxt_symbol

        # If symbol specified, return APY for that market only
        if symbol is not None:
            # Get market info for this symbol
            market = self.market(symbol)
            market_token = market["info"].get("market_token", "").lower()

            # Look up APY by market token address (case-insensitive)
            for addr, apy_data in cached_apy.items():
                if addr.lower() == market_token:
                    # Return base APY value
                    return apy_data.get("apy", 0.0)

            # Market not found in APY data
            logger.warning("No APY data found for %s (market token: %s)", symbol, market_token)
            return None

        # Return APY for all markets (map from market token addresses to CCXT symbols)
        result = {}
        for market_token_addr, apy_data in cached_apy.items():
            market_token_lower = market_token_addr.lower()

            # Find CCXT symbol for this market token
            if market_token_lower in market_token_to_symbol:
                ccxt_symbol = market_token_to_symbol[market_token_lower]
                result[ccxt_symbol] = apy_data.get("apy", 0.0)

        return result

    def fetch_currencies(
        self,
        params: dict = None,
    ) -> dict:
        """
        Fetch currency/token metadata.

        Returns information about all tradeable tokens including decimals,
        addresses, and symbols.

        :param params: Optional parameters (not used currently)
        :return: Dict mapping currency codes to metadata::

            {
                "ETH": {
                    "id": "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1",
                    "code": "ETH",
                    "name": "Ethereum",
                    "active": True,
                    "fee": None,
                    "precision": 18,
                    "limits": {
                        "amount": {"min": None, "max": None},
                        "withdraw": {"min": None, "max": None}
                    },
                    "info": {...}
                },
                ...
            }

        Example::

            currencies = gmx.fetch_currencies()
            eth_decimals = currencies["ETH"]["precision"]
        """
        params = params or {}

        # Fetch token data from GMX API
        tokens_data = self.api.get_tokens()

        # Extract token list from response (structure is {"tokens": [...]})
        token_list = tokens_data.get("tokens", []) if isinstance(tokens_data, dict) else tokens_data

        result = {}
        for token in token_list:
            # Extract token info (keys are: symbol, address, decimals)
            address = token.get("address", "")
            symbol = token.get("symbol", "")
            decimals = token.get("decimals")
            name = symbol  # GMX API doesn't provide full names

            if symbol and address:
                if decimals is None:
                    raise ValueError(f"GMX API did not return decimals for token {symbol} ({address}). Cannot safely process currencies.")
                result[symbol] = {
                    "id": address,
                    "code": symbol,
                    "name": name,
                    "active": True,  # Assume all GMX tokens are active
                    "fee": None,
                    "precision": decimals,
                    "limits": {
                        "amount": {"min": None, "max": None},
                        "withdraw": {"min": None, "max": None},
                    },
                    "info": token,
                }

        return result

    def parse_trade(
        self,
        trade: dict,
        market: dict = None,
    ) -> dict:
        """
        Parse trade data to CCXT format.

        GMX doesn't have traditional public trades, so we derive this from
        position change events (opens and closes).

        :param trade: Position change event from Subsquid
        :param market: Market structure
        :return: CCXT-formatted trade::

            {
                "id": "0x123...",
                "order": None,
                "timestamp": 1234567890000,
                "datetime": "2021-01-01T00:00:00.000Z",
                "symbol": "ETH/USD",
                "type": None,
                "side": "buy",  # or "sell"
                "takerOrMaker": None,
                "price": 3350.0,
                "amount": 10.5,
                "cost": 35175.0,
                "fee": {...},
                "info": {...},
            }
        """
        # Get timestamp from trade event
        timestamp = self.safe_integer(trade, "timestamp")
        if timestamp:
            timestamp = timestamp * 1000  # Convert to milliseconds if needed
        else:
            timestamp = self.milliseconds()

        # Determine side from position change action
        # Use explicit mapping for robustness
        action = self.safe_string(trade, "action")
        ACTION_TO_SIDE = {
            "PositionIncrease": "buy",
            "PositionDecrease": "sell",
            "IncreaseLong": "buy",
            "IncreaseShort": "sell",
            "DecreaseLong": "sell",  # Closing long = selling
            "DecreaseShort": "buy",  # Closing short = buying
        }
        side = ACTION_TO_SIDE.get(action, "buy" if "Increase" in str(action) else "sell")

        # Get price and amount
        # Subsquid returns raw values: sizeDeltaUsd and feeUsd in 30-decimal format,
        # executionPrice in token-specific format (10^(30 - token_decimals))
        raw_exec_price = self.safe_number(trade, "executionPrice")
        raw_size_delta = self.safe_number(trade, "sizeDeltaUsd")

        # Convert executionPrice using token-decimal-aware conversion
        price = self._convert_price_to_usd(raw_exec_price, market) if raw_exec_price else None
        # Convert sizeDeltaUsd from 30-decimal format to USD
        size_delta = raw_size_delta / 10**PRECISION if raw_size_delta else None

        # Calculate amount in base currency
        amount = None
        cost = None
        if price and size_delta:
            cost = abs(size_delta)
            amount = cost / price if price > 0 else None

        # Parse fee if available
        # feeUsd from Subsquid is in 30-decimal raw format
        fee = None
        raw_fee = self.safe_number(trade, "feeUsd")
        if raw_fee:
            fee_cost = abs(raw_fee) / 10**PRECISION
            # Calculate rate if we have the cost
            fee_rate = fee_cost / cost if cost and cost > 0 else 0.0006
            fee = {"cost": fee_cost, "currency": "USD", "rate": fee_rate}

        return {
            "id": self.safe_string(trade, "id"),
            "order": None,
            "timestamp": timestamp,
            "datetime": self.iso8601(timestamp),
            "symbol": self.safe_string(market, "symbol"),
            "type": None,
            "side": side,
            "takerOrMaker": None,
            "price": price,
            "amount": amount,
            "cost": cost,
            "fee": fee,
            "info": trade,
        }

    def fetch_trades(
        self,
        symbol: str,
        since: int = None,
        limit: int = None,
        params: dict = None,
    ) -> list[dict]:
        """
        Fetch recent public trades for a market.

        Note: GMX doesn't have traditional public trades. This method derives
        trade data from position change events via Subsquid GraphQL.

        :param symbol: CCXT symbol (e.g., "ETH/USD")
        :param since: Timestamp in milliseconds to fetch trades from
        :param limit: Maximum number of trades to return
        :param params: Optional parameters (not used currently)
        :return: List of CCXT-formatted trades

        Example::

            # Get last 50 trades
            trades = gmx.fetch_trades("ETH/USD", limit=50)

            # Get trades since yesterday
            since = int((datetime.now() - timedelta(days=1)).timestamp() * 1000)
            trades = gmx.fetch_trades("ETH/USD", since=since)
        """
        params = params or {}
        self.load_markets()

        # Get market info
        market = self.market(symbol)
        market_address = market["info"]["market_token"].lower()

        # Fetch position changes from Subsquid
        # Note: get_position_changes() doesn't support filtering by market or timestamp
        # so we fetch more and filter manually
        position_changes = self.subsquid.get_position_changes(limit=limit or 100)

        # Parse and filter position changes as trades
        trades = []
        for change in position_changes:
            try:
                # Filter by market address
                change_market = change.get("market", "").lower()
                if change_market != market_address:
                    continue

                # Filter by timestamp if specified
                if since:
                    change_timestamp = change.get("timestamp", 0) * 1000  # Convert to ms
                    if change_timestamp < since:
                        continue

                trade = self.parse_trade(change, market)
                trades.append(trade)
            except Exception:
                # Skip trades we can't parse
                pass

        # Sort by timestamp descending (most recent first)
        trades.sort(key=lambda x: x["timestamp"], reverse=True)

        # Apply limit if specified
        if limit:
            trades = trades[:limit]

        return trades

    def fetch_time(
        self,
        params: dict = None,
    ) -> int:
        """
        Fetch current server time.

        For GMX (blockchain-based), this returns the timestamp of the latest
        Arbitrum block.

        :param params: Optional parameters (not used currently)
        :return: Current timestamp in milliseconds

        Example::

            server_time = gmx.fetch_time()
            print(f"Server time: {server_time}")
        """
        params = params or {}

        # Get latest block timestamp from Arbitrum
        latest_block = self.web3.eth.get_block("latest")
        timestamp_seconds = latest_block["timestamp"]

        # Convert to milliseconds
        return timestamp_seconds * 1000

    def fetch_status(
        self,
        params: dict = None,
    ) -> dict:
        """
        Fetch API operational status.

        Checks if GMX API and Subsquid endpoints are responding.

        :param params: Optional parameters (not used currently)
        :return: Status information::

            {
                "status": "ok",  # or "maintenance"
                "updated": 1234567890000,
                "datetime": "2021-01-01T00:00:00.000Z",
                "eta": None,
                "url": None,
                "info": {...},
            }

        Example::

            status = gmx.fetch_status()
            if status["status"] == "ok":
                print("API is operational")
        """
        params = params or {}

        timestamp = self.milliseconds()
        status_result = "ok"
        info = {}

        try:
            # Test GMX API by fetching tickers
            tickers = self.api.get_tickers()
            info["gmx_api"] = "ok"
            info["gmx_api_markets"] = len(tickers)
        except Exception as e:
            status_result = "maintenance"
            info["gmx_api"] = f"error: {str(e)}"

        try:
            # Test Subsquid by fetching markets
            markets = self.subsquid.get_markets()
            info["subsquid"] = "ok"
            info["subsquid_markets"] = len(markets)
        except Exception as e:
            status_result = "maintenance"
            info["subsquid"] = f"error: {str(e)}"

        try:
            # Test web3 connection
            latest_block = self.web3.eth.block_number
            info["web3"] = "ok"
            info["web3_block_number"] = latest_block
        except Exception as e:
            status_result = "maintenance"
            info["web3"] = f"error: {str(e)}"

        return {
            "status": status_result,
            "updated": timestamp,
            "datetime": self.iso8601(timestamp),
            "eta": None,
            "url": None,
            "info": info,
        }

    def fetch_balance(
        self,
        params: dict = None,
    ) -> dict:
        """
        Fetch account token balances.

        Returns wallet balances for all supported tokens.
        Requires user_wallet_address to be set in GMXConfig.

        :param params: Optional parameters
            - wallet_address: Override default wallet address from config
        :return: CCXT-formatted balance::

            {
                "ETH": {
                    "free": 1.5,  # Available balance
                    "used": 0.0,  # Locked in positions (not implemented yet)
                    "total": 1.5,  # Total balance
                },
                "USDC": {...},
                "free": {...},  # Summary of all free balances
                "used": {...},  # Summary of all used balances
                "total": {...},  # Summary of all total balances
                "info": {...},  # Raw balance data
            }

        Example::

            # Initialize with wallet address
            config = GMXConfig(web3, user_wallet_address="0x...")
            gmx = GMX(config)
            balance = gmx.fetch_balance()
            eth_balance = balance["ETH"]["free"]
        """
        params = params or {}

        # Get wallet address from params or stored wallet_address
        wallet = params.get("wallet_address", self.wallet_address)
        if not wallet:
            raise ValueError("wallet_address must be provided in GMXConfig or params")

        # Convert to checksum address
        wallet = self.web3.to_checksum_address(wallet)

        logger.debug("=" * 80)
        logger.debug("BALANCE_TRACE: fetch_balance() CALLED, wallet=%s", wallet)

        # Fetch currency metadata
        currencies = self.fetch_currencies()

        # Fetch open positions to calculate locked collateral
        collateral_locked = {}  # Maps token symbol to locked amount (in token units)
        try:
            positions_manager = GetOpenPositions(self.config)
            positions = positions_manager.get_data(wallet)

            for position_key, position_data in positions.items():
                # Get collateral token and USD-denominated collateral amount.
                # Use initial_collateral_amount_usd which is already properly
                # scaled in all data sources (REST API, GraphQL, RPC).
                # The raw initial_collateral_amount field has inconsistent
                # decimal formats across sources (30-decimal from REST API vs
                # token-native from RPC/GraphQL), so dividing by token_decimals
                # produces wildly wrong results for REST API data.
                collateral_token = position_data.get("collateral_token", "")
                collateral_amount_usd = position_data.get("initial_collateral_amount_usd", 0)

                if collateral_token and collateral_amount_usd:
                    collateral_amount_float = float(collateral_amount_usd)

                    # Add to locked amounts
                    if collateral_token not in collateral_locked:
                        collateral_locked[collateral_token] = 0.0
                    collateral_locked[collateral_token] += collateral_amount_float

        except Exception as e:
            # If we can't fetch positions, we cannot reliably calculate locked collateral
            # Raising exception prevents incorrect balance from being used
            logger.error("Failed to fetch positions for balance calculation: %s", e)
            raise ExchangeError(f"Cannot calculate balance: position fetch failed: {e}") from e

        logger.debug("BALANCE_TRACE: collateral_locked=%s", collateral_locked)

        # Build balance dict
        result = {"free": {}, "used": {}, "total": {}, "info": {}}

        # Query balance for each token in parallel
        max_workers = int(os.environ.get("MAX_WORKERS", "4"))
        currency_items = list(currencies.items())

        if currency_items:
            balance_results = []
            try:
                with ThreadPoolExecutor(max_workers=min(max_workers, len(currency_items))) as executor:
                    future_to_code = {}
                    for code, currency in currency_items:
                        future = executor.submit(self._fetch_single_token_balance, code, currency, wallet)
                        future_to_code[future] = code

                    for future in as_completed(future_to_code, timeout=30):
                        balance_results.append(future.result())

            except Exception as e:
                logger.warning("Parallel balance fetch failed, falling back to sequential: %s", e)
                # Fallback to sequential execution
                for code, currency in currency_items:
                    balance_results.append(self._fetch_single_token_balance(code, currency, wallet))

            # Process results
            for code, balance_float, balance_raw, error in balance_results:
                currency = currencies.get(code, {})
                token_address = currency.get("id", "")
                decimals = currency.get("precision", 18)

                if error:
                    result["info"][code] = {"error": error}
                else:
                    # Collateral sent to GMX is already removed from the Safe's ERC-20 balance.
                    # free  = wallet ERC-20 balance (what is available for new positions)
                    # used  = collateral locked inside open GMX positions
                    # total = free + used  (true value managed by the vault)
                    # Previously total=balance_float and free=max(0,balance-used) caused a
                    # double-subtraction: the collateral was already gone from balance_float,
                    # so subtracting it again made free shrink to 0 and total exclude the GMX
                    # collateral, causing freqtrade to re-base starting_capital downward on
                    # every loop iteration as positions were opened.
                    used_amount = collateral_locked.get(code, 0.0)
                    free_amount = balance_float
                    total_amount = balance_float + used_amount

                    result[code] = {
                        "free": free_amount,
                        "used": used_amount,
                        "total": total_amount,
                    }

                    result["free"][code] = free_amount
                    result["used"][code] = used_amount
                    result["total"][code] = total_amount

                    result["info"][code] = {
                        "address": token_address,
                        "raw_balance": str(balance_raw),
                        "decimals": decimals,
                    }

        # Log final balance state
        logger.debug("BALANCE_TRACE: fetch_balance() RETURNING")
        for code in ["USDC", "ETH", "WETH"]:
            if code in result and isinstance(result[code], dict):
                logger.debug(
                    "BALANCE_TRACE: %s: free=%.8f, used=%.8f, total=%.8f",
                    code,
                    result[code].get("free", 0),
                    result[code].get("used", 0),
                    result[code].get("total", 0),
                )
        logger.debug("=" * 80)

        return result

    def _fetch_single_token_balance(
        self,
        code: str,
        currency: dict,
        wallet: str,
    ) -> tuple[str, float | None, int | None, str | None]:
        """Fetch balance for a single token.

        :param code: Token code (e.g., "ETH", "USDC")
        :param currency: Currency metadata with id (address) and precision (decimals)
        :param wallet: Wallet address to check balance for
        :return: Tuple of (code, balance_float, raw_balance, error_message)
        """
        # Skip synthetic tokens - they don't exist as ERC20 contracts on this chain
        if currency.get("info", {}).get("synthetic", False):
            return code, None, None, "synthetic_token"

        token_address = currency["id"]
        decimals = currency["precision"]

        try:
            token_details = fetch_erc20_details(self.web3, token_address, chain_id=self.web3.eth.chain_id)
            balance_raw = token_details.contract.functions.balanceOf(wallet).call()
            balance_float = float(balance_raw) / (10**decimals)
            return code, balance_float, balance_raw, None
        except Exception as e:
            logger.warning("Failed to fetch balance for %s: %s", code, e)
            return code, None, None, str(e)

    def _get_token_decimals(self, market: dict | None) -> int | None:
        """Get token decimals from market metadata.

        :param market: Market structure with info containing index_token address
        :return: Token decimals or None if not found
        """
        if not market or not isinstance(market, dict):
            return None

        # Ensure token metadata is loaded
        if not getattr(self, "_token_metadata", None):
            self._token_metadata = {}
        if not self._token_metadata:
            self._load_token_metadata()

        info = market.get("info", {}) or {}
        index_addr = (info.get("index_token") or info.get("indexTokenAddress") or "").lower()
        if not index_addr:
            raise ValueError(f"Market {market.get('symbol', 'unknown')} has no index_token address. Cannot determine decimals.")

        token_meta = self._token_metadata.get(index_addr)
        if not token_meta:
            raise ValueError(f"Token metadata not found for index token {index_addr}. Ensure load_markets() was called.")

        decimals = token_meta.get("decimals")
        if decimals is None:
            raise ValueError(f"Decimals not found for token {index_addr}. GMX API response is missing decimals.")

        return int(decimals)

    def _convert_price_to_usd(self, raw_price: float | int | None, market: dict | None) -> float | None:
        """Convert GMX raw price to USD using the standard formula.

        Uses the same conversion as open_positions.py:
            price_usd = raw_price / 10^(30 - token_decimals)

        :param raw_price: Raw price from GMX (may be in 30-decimal format or already USD)
        :param market: Market structure to get token decimals
        :return: Price in USD or None
        """
        if raw_price is None:
            return None

        try:
            v = float(raw_price)
        except Exception:
            return None

        # If already looks like a valid USD price, return as-is
        # This handles data that's already been converted (e.g., from GetOpenPositions)
        if 0.01 <= v <= 1_000_000:
            return v

        # Get token decimals from market metadata
        token_decimals = self._get_token_decimals(market)
        if token_decimals is None:
            # Cannot convert without knowing token decimals
            # Return as-is - caller should ensure proper conversion upstream
            return v

        return convert_raw_price_to_usd(v, token_decimals)

    def parse_order(
        self,
        order: dict,
        market: dict = None,
    ) -> dict:
        """
        Parse order/position data to CCXT format.

        :param order: Order/position data from GMX
        :param market: Market structure
        :return: CCXT-formatted order::

            {"id": "ETH_long", "clientOrderId": None, "timestamp": 1234567890000, "datetime": "2021-01-01T00:00:00.000Z", "lastTradeTimestamp": None, "symbol": "ETH/USD", "type": "market", "side": "buy", "price": 3350.0, "amount": 10.5, "cost": 35175.0, "average": 3350.0, "filled": 10.5, "remaining": 0.0, "status": "open", "fee": None, "trades": [], "info": {...}}
        """
        # Get timestamp (if available)
        timestamp = self.milliseconds()

        # Determine side from position
        is_long = order.get("is_long", True)
        side = "buy" if is_long else "sell"

        # Get position size and prices
        # Note: Data from GetOpenPositions is already converted to USD
        # _convert_price_to_usd handles both raw and pre-converted values
        position_size_usd = self.safe_number(order, "position_size")
        raw_entry_price = self.safe_number(order, "entry_price")
        raw_mark_price = self.safe_number(order, "mark_price")

        # Convert prices to USD (handles already-converted values gracefully)
        entry_price = self._convert_price_to_usd(raw_entry_price, market)
        mark_price = self._convert_price_to_usd(raw_mark_price, market)

        # Calculate amount in base currency
        amount = None
        if position_size_usd and entry_price and entry_price > 0:
            amount = position_size_usd / entry_price

        # Get position key as order ID
        order_id = order.get("position_key", "unknown")

        return {
            "id": order_id,
            "clientOrderId": None,
            "timestamp": timestamp,
            "datetime": self.iso8601(timestamp),
            "lastTradeTimestamp": timestamp,
            "symbol": self.safe_string(market, "symbol"),
            "type": "market",  # GMX primarily uses market orders
            "timeInForce": None,
            "postOnly": False,
            "side": side,
            "price": entry_price or mark_price,
            "stopPrice": None,
            "amount": amount,
            "cost": position_size_usd,
            "average": entry_price or mark_price,
            "filled": amount,  # Assume fully filled for market orders
            "remaining": 0.0,
            "status": "open",
            "fee": None,
            "trades": [],
            "info": order,
        }

    def parse_position(
        self,
        position: dict,
        market: dict = None,
    ) -> dict:
        """
        Parse position data to CCXT format.

        :param position: Position data from GMX
        :param market: Market structure
        :return: CCXT-formatted position::

            {"id": "ETH_long_0x123...", "symbol": "ETH/USD", "timestamp": 1234567890000, "datetime": "2021-01-01T00:00:00.000Z", "isolated": False, "hedged": False, "side": "long", "contracts": 10.5, "contractSize": 1, "entryPrice": 3350.0, "markPrice": 3400.0, "notional": 35700.0, "leverage": 5.0, "collateral": 7140.0, "initialMargin": 7140.0, "maintenanceMargin": 357.0, "initialMarginPercentage": 0.20, "maintenanceMarginPercentage": 0.01, "unrealizedPnl": 525.0, "liquidationPrice": 2680.0, "marginRatio": 0.05, "percentage": 7.35, "info": {...}}
        """
        # Get timestamp
        timestamp = self.milliseconds()

        # Determine side from position
        is_long = position.get("is_long", True)
        side = "long" if is_long else "short"

        # Get position size and prices
        position_size_usd = self.safe_number(position, "position_size")
        entry_price = self.safe_number(position, "entry_price")
        mark_price = self.safe_number(position, "mark_price")
        collateral_amount = self.safe_number(
            position,
            "initial_collateral_amount_usd",
        )

        # Calculate contracts (amount in base currency)
        contracts = None
        if position_size_usd and entry_price and entry_price > 0:
            contracts = position_size_usd / entry_price

        # Calculate notional (current position value)
        notional = None
        if contracts and mark_price:
            notional = contracts * mark_price

        # Calculate leverage
        leverage = None
        if position_size_usd and collateral_amount and collateral_amount > 0:
            leverage = position_size_usd / collateral_amount

        # Calculate unrealized PnL
        unrealized_pnl = None
        percentage = self.safe_number(position, "percent_profit")
        if position_size_usd and percentage is not None:
            unrealized_pnl = position_size_usd * (percentage / 100)

        # Liquidation price via the shared sync/async helper — see
        # :pymod:`eth_defi.gmx.ccxt._position_metrics` for why the
        # validation chain lives there.
        liquidation_price = safe_liquidation_price(
            entry_price=entry_price,
            collateral_usd=collateral_amount,
            position_size_usd=position_size_usd,
            is_long=is_long,
        )

        # Calculate margin ratio (used margin / total position value)
        margin_ratio = None
        if collateral_amount and notional and notional > 0:
            margin_ratio = collateral_amount / notional

        # Initial margin equals collateral for GMX
        initial_margin = collateral_amount

        # Maintenance margin (approximate - GMX uses ~1% of position size)
        maintenance_margin = None
        if position_size_usd:
            maintenance_margin = position_size_usd * 0.01

        # Margin percentages
        initial_margin_percentage = None
        if leverage:
            initial_margin_percentage = 1.0 / leverage

        maintenance_margin_percentage = 0.01  # GMX typically uses 1%

        # Get position key as ID
        position_id = position.get("position_key", "unknown")

        return {
            "id": position_id,
            "symbol": self.safe_string(market, "symbol") if market else None,
            "timestamp": timestamp,
            "datetime": self.iso8601(timestamp),
            "isolated": False,  # GMX uses cross margin
            "hedged": False,  # GMX doesn't support hedging mode
            "side": side,
            "contracts": contracts,
            "contractSize": self.parse_number("1"),
            "entryPrice": entry_price,
            "markPrice": mark_price,
            "notional": notional,
            "leverage": leverage,
            "collateral": collateral_amount,
            "initialMargin": initial_margin,
            "maintenanceMargin": maintenance_margin,
            "initialMarginPercentage": initial_margin_percentage,
            "maintenanceMarginPercentage": maintenance_margin_percentage,
            "unrealizedPnl": unrealized_pnl,
            "liquidationPrice": liquidation_price,
            "marginRatio": margin_ratio,
            "percentage": percentage,
            "info": position,
        }

    def _market_address_to_symbol(self, market_address: str) -> str | None:
        """Map a GMX market contract address to a unified CCXT symbol.

        Iterates loaded markets to find the one whose ``market_token`` matches
        the given address.

        :param market_address:
            Checksummed or lowercase market contract address.
        :return:
            Unified symbol string (e.g. ``"ETH/USDC:USDC"``) or ``None`` if not found.
        """
        addr_lower = market_address.lower()
        for mkt_symbol, mkt in self.markets.items():
            info = mkt.get("info") or {}
            if info.get("market_token", "").lower() == addr_lower:
                return mkt_symbol
        return None

    def _pending_order_to_ccxt(self, order: PendingOrder, symbol: str | None = None) -> dict:
        """Convert a :class:`~eth_defi.gmx.order.pending_orders.PendingOrder` to CCXT format.

        :param order:
            Pending limit order fetched from the GMX DataStore.
        :param symbol:
            Unified symbol override; resolved from the market address if not provided.
        :return:
            CCXT-compatible order dict with ``status="open"``.
        """
        order_key_hex = "0x" + order.order_key.hex()

        if symbol is None:
            symbol = self._market_address_to_symbol(order.market)

        if order.is_stop_loss:
            # Use "stopLoss" (camelCase) rather than "stop_loss" — the underscore
            # in "stop_loss" is interpreted as an italic marker in Telegram MarkdownV1,
            # causing "Can't parse entities" errors in freqtrade Telegram notifications.
            order_type = "stopLoss"
        elif order.is_take_profit:
            order_type = "take_profit"
        else:
            order_type = "limit"

        size_usd = order.size_delta_usd_human
        trigger = order.trigger_price_usd

        return {
            "id": order_key_hex,
            "clientOrderId": None,
            "timestamp": order.updated_at_time * 1000,
            "datetime": self.iso8601(order.updated_at_time * 1000),
            "lastTradeTimestamp": None,
            "status": "open",
            "symbol": symbol,
            "type": order_type,
            "timeInForce": None,
            "side": "buy" if order.is_long else "sell",
            "price": trigger,
            "amount": size_usd,
            "filled": 0.0,
            "remaining": size_usd,
            "cost": None,
            "trades": [],
            "fee": None,
            "info": {
                "order_key": order_key_hex,
                "order_type": order.order_type.name,
                "market": order.market,
                "is_long": order.is_long,
                "trigger_price_usd": trigger,
                "size_delta_usd": size_usd,
                "execution_fee": order.execution_fee,
                "is_frozen": order.is_frozen,
                "auto_cancel": order.auto_cancel,
            },
            "average": None,
            "fees": [],
        }

    def fetch_open_orders(
        self,
        symbol: str = None,
        since: int = None,
        limit: int = None,
        params: dict = None,
    ) -> list[dict]:
        """Fetch open orders for the account.

        By default, returns current open **positions** formatted as CCXT orders
        (the original GMX behaviour). Pass ``params={"pending_orders_only": True}``
        to return only pending DataStore limit orders (stop loss, take profit,
        limit increase) instead.

        :param symbol: Filter by symbol (optional).
        :param since: Not used.
        :param limit: Maximum number of results.
        :param params:
            Optional parameters:

            - ``wallet_address`` (str): Override default wallet address.
            - ``pending_orders_only`` (bool): Return pending limit orders only (default: ``False``).

        :return: List of CCXT-formatted orders.

        Example::

            # Initialize with wallet address
            config = GMXConfig(web3, user_wallet_address="0x...")
            gmx = GMX(config)

            # Default: returns open positions as orders
            orders = gmx.fetch_open_orders()

            # Pending DataStore limit orders only (SL, TP, limit increase)
            pending = gmx.fetch_open_orders(params={"pending_orders_only": True})
        """
        params = params or {}
        self.load_markets()

        # Get wallet address
        wallet = params.get("wallet_address", self.wallet_address)
        if not wallet:
            raise ValueError("wallet_address must be provided in GMXConfig or params")

        pending_orders_only = params.get("pending_orders_only", False)

        if pending_orders_only:
            # Return pending DataStore limit orders (SL, TP, limit increase)
            chain = self.config.get_chain()
            result = []
            for order in fetch_pending_orders(self.web3, chain, wallet):
                try:
                    ccxt_order = self._pending_order_to_ccxt(order)
                    # Apply symbol filter
                    if symbol and ccxt_order.get("symbol"):
                        normalized_input = self._normalize_symbol(symbol)
                        if ccxt_order["symbol"] != normalized_input:
                            continue
                    result.append(ccxt_order)
                except Exception as exc:
                    logger.warning(
                        "Could not convert pending order %s to CCXT format: %s",
                        order.order_key.hex()[:16],
                        exc,
                    )

            if limit:
                result = result[:limit]
            return result

        # Default: return open positions as orders
        positions_manager = GetOpenPositions(self.config)
        positions = positions_manager.get_data(wallet)

        result = []
        for position_key, position_data in positions.items():
            try:
                # Find matching market
                unified_symbol = self._unified_symbol_for_position(position_data)

                # Skip if filtering by symbol
                if symbol:
                    # Normalize the input symbol for comparison
                    normalized_input_symbol = self._normalize_symbol(symbol)
                    if unified_symbol != normalized_input_symbol:
                        continue

                # Get market info
                if unified_symbol in self.markets:
                    market = self.markets[unified_symbol]
                else:
                    # Create minimal market if not found
                    market = {"symbol": unified_symbol}

                # Add position key to data for ID
                position_data["position_key"] = position_key

                # Parse position as order
                order = self.parse_order(position_data, market)
                result.append(order)

            except Exception:
                # Skip positions we can't parse
                pass

        # Apply limit
        if limit:
            result = result[:limit]

        return result

    def _get_trades_from_order_cache(
        self,
        symbol: str = None,
        since: int = None,
    ) -> list[dict]:
        """
        Convert cached orders to trade format.

        This provides immediate trade data from recent orders without waiting for
        Subsquid indexer to process them. This solves the race condition where
        Freqtrade tries to fetch trade details immediately after order execution.

        :param symbol: Filter by symbol (optional)
        :param since: Timestamp in milliseconds to fetch trades from
        :return: List of CCXT-formatted trades from cached orders
        """
        trades = []

        for order_id, order in self._orders.items():
            # Only process closed (filled) orders
            # IMPORTANT: Failed transactions have status="failed" and are skipped here.
            # GMX orders execute atomically on-chain - they either succeed completely
            # (receipt.status=1 → order.status="closed") or revert completely
            # (receipt.status=0 → order.status="failed"). This ensures failed orders
            # in the cache never appear as trades, preventing conflicts.
            if order.get("status") != "closed":
                continue

            # Filter by symbol if specified
            if symbol:
                normalized_symbol = self._normalize_symbol(symbol)
                if order.get("symbol") != normalized_symbol:
                    continue

            # Filter by timestamp if specified
            if since and order.get("timestamp", 0) < since:
                continue

            # Convert order to trade format
            # CCXT trade format: https://docs.ccxt.com/#/?id=trade-structure
            trade = {
                "id": order_id,  # Transaction hash
                "order": order_id,  # Link to order
                "timestamp": order.get("timestamp"),
                "datetime": order.get("datetime"),
                "symbol": order.get("symbol"),
                "type": order.get("type"),
                "side": order.get("side"),
                "takerOrMaker": None,  # GMX doesn't distinguish
                "price": order.get("average") or order.get("price"),
                "amount": order.get("filled") or order.get("amount"),
                "cost": order.get("cost"),
                "fee": order.get("fee"),
                "fees": [order.get("fee")] if order.get("fee") else [],
                "info": order.get("info", {}),
            }
            trades.append(trade)

        return trades

    def fetch_my_trades(
        self,
        symbol: str = None,
        since: int = None,
        limit: int = None,
        params: dict = None,
    ) -> list[dict]:
        """
        Fetch user's trade history.

        Uses RPC-first approach:
        1. First checks local order cache for recent trades (immediate blockchain data)
        2. Then fetches historical trades from Subsquid GraphQL
        3. Merges and deduplicates results

        This solves the race condition where Freqtrade fetches trades immediately
        after order execution, before the Subsquid indexer has processed them.

        Requires user_wallet_address to be set in GMXConfig.

        :param symbol: Filter by symbol (optional)
        :param since: Timestamp in milliseconds to fetch trades from
        :param limit: Maximum number of trades to return
        :param params: Optional parameters
            - wallet_address: Override default wallet address
        :return: List of CCXT-formatted trades

        Example::

            config = GMXConfig(web3, user_wallet_address="0x...")
            gmx = GMX(config)
            trades = gmx.fetch_my_trades(limit=50)

            # Filter by symbol
            eth_trades = gmx.fetch_my_trades(symbol="ETH/USD")
        """
        params = params or {}
        self.load_markets()

        # Get wallet address
        wallet = params.get("wallet_address", self.wallet_address)
        if not wallet:
            raise ValueError("wallet_address must be provided in GMXConfig or params")

        # Step 1: Get trades from local order cache (RPC-based, immediate)
        cache_trades = self._get_trades_from_order_cache(symbol=symbol, since=since)

        # Step 2: Fetch position changes from Subsquid (historical data)
        # NOTE: get_position_changes() only accepts account, position_key, and limit parameters
        # We need to filter by timestamp manually
        position_changes = self.subsquid.get_position_changes(
            account=wallet,
            limit=limit or 100,
        )

        # Parse each position change as a trade
        subsquid_trades = []
        for change in position_changes:
            try:
                # Filter by timestamp if specified
                if since:
                    change_timestamp = change.get("timestamp", 0) * 1000  # Convert to milliseconds
                    if change_timestamp < since:
                        continue

                # Find market
                market_address = change.get("market")
                market = None

                # Search for matching market
                for symbol_key, market_info in self.markets.items():
                    if market_info["info"]["market_token"].lower() == market_address.lower():
                        market = market_info
                        break

                if market is None:
                    continue

                # Skip if filtering by symbol
                if symbol and market["symbol"] != symbol:
                    continue

                # Parse trade
                trade = self.parse_trade(change, market)
                subsquid_trades.append(trade)
            except (KeyError, ValueError, TypeError) as e:
                # Skip trades we can't parse due to missing/invalid data
                logger.debug("Skipping unparseable trade: %s", str(e))
            except Exception as e:
                # Unexpected error - log at warning level for investigation
                logger.warning("Unexpected error parsing trade: %s", str(e), exc_info=True)

        # Step 3: Merge results, deduplicating by transaction hash (id)
        # Cache trades take precedence (more recent/accurate)
        seen_ids = {trade["id"] for trade in cache_trades if trade.get("id")}
        trades = cache_trades.copy()

        # Add Subsquid trades that aren't in cache
        for trade in subsquid_trades:
            trade_id = trade.get("id")
            if trade_id and trade_id not in seen_ids:
                trades.append(trade)
                seen_ids.add(trade_id)

        # Step 4: Sort by timestamp descending
        trades.sort(key=lambda x: x.get("timestamp", 0), reverse=True)

        # Apply limit
        if limit:
            trades = trades[:limit]

        return trades

    def fetch_positions(
        self,
        symbols: list[str] = None,
        params: dict = None,
    ) -> list[dict]:
        """
        Fetch all open positions for the account.

        Returns detailed position information with full metrics (leverage, PnL, liquidation price, etc.).
        Requires user_wallet_address to be set in GMXConfig.

        :param symbols: Filter by list of symbols (optional)
        :param params: Optional parameters
            - wallet_address: Override default wallet address
        :return: List of CCXT-formatted positions

        Example::

            config = GMXConfig(web3, user_wallet_address="0x...")
            gmx = GMX(config)

            # Fetch all positions
            positions = gmx.fetch_positions()

            # Filter specific symbols
            positions = gmx.fetch_positions(symbols=["ETH/USD", "BTC/USD"])

            # Access position details
            for pos in positions:
                print(f"{pos['symbol']}: {pos['side']} {pos['contracts']} @ {pos['entryPrice']}")
                print(f"  Leverage: {pos['leverage']}x")
                print(f"  PnL: ${pos['unrealizedPnl']:.2f} ({pos['percentage']:.2f}%)")
                print(f"  Liquidation: ${pos['liquidationPrice']:.2f}")
        """
        logger.debug("ORDER_TRACE: fetch_positions() CALLED - symbols=%s", symbols)
        params = params or {}
        self.load_markets()

        # Get wallet address
        wallet = params.get("wallet_address", self.wallet_address)
        if not wallet:
            raise ValueError(
                "wallet_address must be provided in GMXConfig or params",
            )

        # Fetch open positions
        positions_manager = GetOpenPositions(self.config)
        positions = positions_manager.get_data(wallet)

        # Parse to CCXT positions
        result = []
        for position_key, position_data in positions.items():
            try:
                # Find matching market
                unified_symbol = self._unified_symbol_for_position(position_data)

                # Skip if filtering by symbols
                if symbols:
                    # Normalize input symbols for comparison
                    normalized_symbols = [self._normalize_symbol(s) for s in symbols]
                    if unified_symbol not in normalized_symbols:
                        continue

                # Get market info
                if unified_symbol in self.markets:
                    market = self.markets[unified_symbol]
                else:
                    # Create minimal market if not found
                    market = {"symbol": unified_symbol}

                # Add position key to data for ID
                position_data["position_key"] = position_key

                # Parse position
                position = self.parse_position(position_data, market)
                result.append(position)

            except Exception as e:
                # Skip positions we can't parse
                logger.debug("Skipping unparseable position: %s", str(e))
                pass

        # Log summary of positions found
        logger.info(
            "ORDER_TRACE: fetch_positions() RETURNING %d position(s)",
            len(result),
        )
        for pos in result:
            logger.info(
                "ORDER_TRACE:   - Position: symbol=%s, side=%s, size=%.8f, entry_price=%s, unrealized_pnl=%s, leverage=%.1fx",
                pos.get("symbol"),
                pos.get("side"),
                pos.get("contracts", 0),
                pos.get("entryPrice", 0),
                pos.get("unrealizedPnl", 0),
                pos.get("leverage", 0),
            )

        return result

    def set_leverage(
        self,
        leverage: float,
        symbol: str = None,
        params: dict = None,
    ) -> dict:
        """
        Set leverage for a symbol (or all symbols if not specified).

        Note: This only stores leverage settings locally for future order creation.
        GMX leverage is set per-position when creating the order, not globally.

        :param leverage: Leverage multiplier (e.g., 5.0 for 5x leverage)
        :param symbol: Symbol to set leverage for (e.g., "ETH/USD"). If None, sets default for all symbols
        :param params: Optional parameters (reserved for future use)
        :return: Leverage info dictionary

        Example::

            gmx = GMX(config)

            # Set leverage for specific symbol
            gmx.set_leverage(5.0, "ETH/USD")

            # Set default leverage for all symbols
            gmx.set_leverage(10.0)
        """
        params = params or {}

        # TODO: GMX now supports leverage less than 1. Handle this new update
        # Validate leverage
        if leverage < 1.0:
            raise ValueError(f"Leverage must be >= 1.0, got {leverage}")
        if leverage > 100.0:
            raise ValueError(f"Leverage cannot exceed 100x, got {leverage}")

        if symbol:
            # Set leverage for specific symbol
            self.leverage[symbol] = leverage
            return {
                "symbol": symbol,
                "leverage": leverage,
                "info": {"message": f"Leverage set to {leverage}x for {symbol}"},
            }
        else:
            # Set default leverage (stored with key '*')
            self.leverage["*"] = leverage
            return {
                "symbol": "*",
                "leverage": leverage,
                "info": {"message": f"Default leverage set to {leverage}x for all symbols"},
            }

    def fetch_leverage(
        self,
        symbol: str = None,
        params: dict = None,
    ) -> dict | list[dict]:
        """
        Get current leverage setting(s).

        Returns stored leverage configuration. If no leverage has been set,
        returns default of 1.0 (no leverage).

        :param symbol: Symbol to get leverage for. If None, returns all leverage settings
        :param params: Optional parameters (reserved for future use)
        :return: Leverage info dictionary or list of dictionaries

        Example::

            gmx = GMX(config)

            # Get leverage for specific symbol
            info = gmx.fetch_leverage("ETH/USD")
            print(f"ETH/USD leverage: {info['leverage']}x")

            # Get all leverage settings
            all_leverage = gmx.fetch_leverage()
        """
        params = params or {}

        if symbol:
            # Get leverage for specific symbol
            leverage = self.leverage.get(symbol)
            if leverage is None:
                # Try to get default leverage
                leverage = self.leverage.get("*", 1.0)

            return {"symbol": symbol, "leverage": leverage, "info": {}}
        else:
            # Return all leverage settings
            result = []
            for sym, lev in self.leverage.items():
                result.append({"symbol": sym, "leverage": lev, "info": {}})

            # If no settings, return default
            if not result:
                result.append(
                    {
                        "symbol": "*",
                        "leverage": 1.0,
                        "info": {"message": "No leverage settings configured, using default 1.0x"},
                    },
                )

            return result

    def add_margin(
        self,
        symbol: str,
        amount: float,
        params: dict = None,
    ) -> dict:
        """
        Add margin to an existing position.

        Note: This method is not yet implemented and requires GMX contract integration.

        :param symbol: Symbol of the position (e.g., "ETH/USD")
        :param amount: Amount of collateral to add (in USD)
        :param params: Optional parameters
        :raises NotImplementedError: Method requires GMX contract integration

        Example::

            # This will raise NotImplementedError
            gmx.add_margin("ETH/USD", 1000.0)
        """
        raise NotImplementedError(
            "add_margin() requires GMX smart contract integration. This method will be implemented in a future update when GMX trading contract methods are added to the library.",
        )

    def reduce_margin(
        self,
        symbol: str,
        amount: float,
        params: dict = None,
    ) -> dict:
        """
        Remove margin from an existing position.

        Note: This method is not yet implemented and requires GMX contract integration.

        :param symbol: Symbol of the position (e.g., "ETH/USD")
        :param amount: Amount of collateral to remove (in USD)
        :param params: Optional parameters
        :raises NotImplementedError: Method requires GMX contract integration

        Example::

            # This will raise NotImplementedError
            gmx.reduce_margin("ETH/USD", 500.0)
        """
        raise NotImplementedError(
            "reduce_margin() requires GMX smart contract integration. This method will be implemented in a future update when GMX trading contract methods are added to the library.",
        )

    def parse_ohlcv(
        self,
        ohlcv: list,
        market: dict[str, Any] | None = None,  # CCXT uses this format so adding this for interface compatibility
    ) -> list:
        """Parse a single OHLCV candle from GMX format to CCXT format.

        GMX returns: [timestamp_seconds, open, high, low, close]
        CCXT expects: [timestamp_ms, open, high, low, close, volume]

        :param ohlcv: Single candle data from GMX [timestamp_s, open, high, low, close]
        :type ohlcv: list
        :param market: Market information dictionary (optional)
        :type market: dict[str, Any] | None
        :return: Parsed candle in CCXT format [timestamp_ms, open, high, low, close, volume]
        :rtype: list

        .. note::
            Volume is set to 0 as GMX doesn't provide it
        """
        # GMX format: [timestamp (seconds), open, high, low, close]
        # CCXT format: [timestamp (milliseconds), open, high, low, close, volume]

        if len(ohlcv) < 5:
            raise ValueError(f"Invalid OHLCV data: expected at least 5 fields, got {len(ohlcv)}")

        timestamp_seconds = ohlcv[0]
        timestamp_ms = int(timestamp_seconds * 1000)  # Convert to milliseconds

        return [
            timestamp_ms,  # Timestamp in milliseconds
            float(ohlcv[1]),  # Open
            float(ohlcv[2]),  # High
            float(ohlcv[3]),  # Low
            float(ohlcv[4]),  # Close
            1.0,  # Volume (GMX doesn't provide volume data, use dummy value to avoid Freqtrade filtering)
        ]

    def parse_timeframe(self, timeframe: str) -> int:
        """Convert timeframe string to duration in seconds.

        :param timeframe: Timeframe string (e.g., "1m", "1h", "1d")
        :type timeframe: str
        :return: Duration in seconds
        :rtype: int

        Example::

            seconds = gmx.parse_timeframe("1h")  # Returns 3600
            seconds = gmx.parse_timeframe("1d")  # Returns 86400
        """
        timeframe_mapping = {
            "1m": 60,
            "5m": 300,
            "15m": 900,
            "1h": 3600,
            "4h": 14400,
            "1d": 86400,
        }

        if timeframe not in timeframe_mapping:
            raise ValueError(f"Invalid timeframe: {timeframe}")

        return timeframe_mapping[timeframe]

    def milliseconds(self) -> int:
        """Get current Unix timestamp in milliseconds.

        :return: Current timestamp in milliseconds
        :rtype: int

        Example::

            now = gmx.milliseconds()
            print(f"Current time: {now} ms")
        """
        return int(time.time() * 1000)

    def safe_integer(
        self,
        dictionary: dict[str, Any],
        key: str,
        default: int | None = None,
    ) -> int | None:
        """Safely extract an integer value from a dictionary.

        :param dictionary: dictionary to extract from
        :type dictionary: dict[str, Any]
        :param key: Key to look up
        :type key: str
        :param default: Default value if key not found
        :type default: int | None
        :return: Integer value or default
        :rtype: int | None
        """
        value = dictionary.get(key, default)
        if value is None:
            return default
        try:
            return int(value)
        except (ValueError, TypeError):
            return default

    def safe_string(
        self,
        dictionary: dict[str, Any],
        key: str,
        default: str | None = None,
    ) -> str | None:
        """Safely extract a string value from a dictionary.

        :param dictionary: dictionary to extract from
        :type dictionary: dict[str, Any]
        :param key: Key to look up
        :type key: str
        :param default: Default value if key not found
        :type default: str | None
        :return: String value or default
        :rtype: str | None
        """
        value = dictionary.get(key, default)
        if value is None:
            return default
        return str(value)

    def safe_number(
        self,
        dictionary: dict[str, Any],
        key: str,
        default: float | None = None,
    ) -> float | None:
        """Safely extract a numeric value from a dictionary.

        :param dictionary: dictionary to extract from
        :type dictionary: dict[str, Any]
        :param key: Key to look up
        :type key: str
        :param default: Default value if key not found
        :type default: float | None
        :return: Float value or default
        :rtype: float | None
        """
        value = dictionary.get(key, default)
        if value is None:
            return default
        try:
            return float(value)
        except (ValueError, TypeError):
            return default

    def safe_timestamp(
        self,
        dictionary: dict[str, Any],
        key: str,
        default: int | None = None,
    ) -> int | None:
        """Safely extract a timestamp and convert to milliseconds.

        :param dictionary: dictionary to extract from
        :type dictionary: dict[str, Any]
        :param key: Key to look up
        :type key: str
        :param default: Default value if key not found
        :type default: int | None
        :return: Timestamp in milliseconds or default
        :rtype: int | None
        """
        value = dictionary.get(key, default)
        if value is None:
            return default
        try:
            # Convert to int and ensure it's in milliseconds
            timestamp = int(value)
            # If timestamp is in seconds (< year 2100 in seconds), convert to ms
            if timestamp < 4102444800:
                timestamp = timestamp * 1000
            return timestamp
        except (ValueError, TypeError):
            return default

    def iso8601(
        self,
        timestamp: int | None,
    ) -> str | None:
        """Convert timestamp in milliseconds to ISO8601 string.

        :param timestamp: Timestamp in milliseconds
        :type timestamp: int | None
        :return: ISO8601 formatted datetime string
        :rtype: str | None
        """
        if timestamp is None:
            return None
        try:
            return datetime.fromtimestamp(timestamp / 1000).isoformat() + "Z"
        except (ValueError, OSError):
            return None

    def sum(self, a: float, b: float) -> float:
        """Add two numbers safely.

        :param a: First number
        :type a: float
        :param b: Second number
        :type b: float
        :return: Sum of a and b
        :rtype: float
        """
        return a + b

    def omit(self, dictionary: dict[str, Any], keys: list[str]) -> dict[str, Any]:
        """Create a new dictionary excluding specified keys.

        :param dictionary: Source dictionary
        :type dictionary: dict[str, Any]
        :param keys: list of keys to exclude
        :type keys: list[str]
        :return: New dictionary without the specified keys
        :rtype: dict[str, Any]
        """
        return {k: v for k, v in dictionary.items() if k not in keys}

    # Order Creation Methods
    def _resolve_market_info(self, symbol: str, params: dict) -> dict:
        """Resolve market info for an order, honouring an optional ``market_address`` param.

        When the caller supplies ``market_address`` in *params*, that specific pool is
        looked up from ``Markets.get_available_markets()`` (cached via ``_CLASS_MARKETS_CACHE``)
        instead of the default pool stored in ``self.markets`` for the unified symbol.
        This allows trading on secondary pools such as BTC-BTC or tBTC-tBTC in addition
        to the default BTC-USDC pool for a given index token.

        When ``market_address`` is absent, the method returns the same info as
        ``self.markets[normalized_symbol]["info"]``, preserving existing behaviour.

        :param symbol: CCXT symbol, e.g. ``'BTC/USD'``
        :param params: CCXT params dict — may contain optional ``market_address``
        :return: dict with keys ``market_token``, ``index_token``, ``long_token``, ``short_token``
        :raises ValueError: If the supplied ``market_address`` is not in the available markets
        """
        custom_address = params.get("market_address")
        if custom_address:
            checksum_addr = to_checksum_address(custom_address)
            # Markets.get_available_markets() is backed by _CLASS_MARKETS_CACHE, so
            # repeated calls within a session are essentially free (no extra RPC).
            all_markets = Markets(self.config).get_available_markets()
            if checksum_addr not in all_markets:
                available = list(all_markets.keys())
                raise ValueError(f"market_address {custom_address!r} not found in available GMX markets.\nAvailable market addresses: {available}")
            m = all_markets[checksum_addr]
            logger.info(
                "Using custom market pool %s (long=%s, short=%s) for symbol %s",
                checksum_addr,
                m["long_token_address"],
                m["short_token_address"],
                symbol,
            )
            return {
                "market_token": m["gmx_market_address"],
                "index_token": m["index_token_address"],
                "long_token": m["long_token_address"],
                "short_token": m["short_token_address"],
            }

        # Default branch: collateral-aware pool selection (issue #1178).
        #
        # This is the ONLY market-selection logic that runs on the live ccxt
        # order path — ``market_key`` is injected into ``OrderArgumentParser``
        # from here, so the parser's own USDC-preference disambiguation
        # (``_handle_missing_market_key``) never executes. We therefore apply
        # the same strategy it documents: keep the mapped pool if it accepts
        # the order's collateral; otherwise pick a sibling pool (same index
        # token) that does, defaulting to USDC — the ``<base>-USDC`` pools have
        # orders-of-magnitude deeper liquidity than synthetic single-sided
        # pools. Any lookup failure falls back to the mapped pool (never crash
        # the order path here — B3 fails loudly downstream if it is unusable).
        normalized_symbol = self._normalize_symbol(symbol)
        default_info = self.markets.get(normalized_symbol, {}).get("info", {})

        # CLOSE orders (reduceOnly) must NEVER run this scan (adversarial-review
        # finding). Closes are resolved authoritatively from the on-chain
        # position in ``_execute_close_with_position``, which unconditionally
        # overrides ``market_key`` whenever the position record has one — so
        # this branch's output is normally discarded for closes anyway, and
        # running it is wasted RPC-backed work. Worse, in the rare case the
        # on-chain record lacks a market address, code falls back to WHATEVER
        # this branch returns — a value computed with zero knowledge of which
        # specific position is being closed. Return the plain mapped info,
        # exactly matching pre-B2 behaviour for closes.
        if params.get("reduceOnly"):
            return default_info

        # The order's collateral token. Default USDC (deepest liquidity) when
        # the caller names none — mirrors OrderArgumentParser's USDC_PAIRED
        # default; an explicit ``collateral_symbol`` wins.
        collateral_symbol = (params.get("collateral_symbol") or "USDC").upper()
        chain = self.config.get_chain() if hasattr(self, "config") and self.config else "arbitrum"

        # A USDC-routed market (single-token USDG pool) accepts USDC through its
        # swap leg, so it must not be swapped for a sibling pool that accepts USDC
        # directly — after a GMX migration that sibling is the retired pool.
        _route = get_usdc_route_from_market({"info": default_info}, chain)
        if _route is not None and collateral_symbol in (_route.pay_symbol, _route.collateral_symbol):
            return default_info

        if chain == "arbitrum" and collateral_symbol == "BTC":
            collateral_address = "0x2f2a2543B76A4166549F7aaB2e75Bef0aefC5B0f"
        else:
            collateral_address = None
            try:
                collateral_address = get_token_address_normalized(chain, collateral_symbol)
            except Exception as exc:  # noqa: BLE001 - resolver failure must not block fallback symbol matching
                logger.warning(
                    "OPEN: collateral address resolution failed for %s on %s (%r) — falling back to symbol matching",
                    collateral_symbol,
                    chain,
                    exc,
                )
                collateral_address = None

        try:
            pools = self.fetch_pools_for_symbol(symbol)
        except Exception as exc:  # noqa: BLE001 - never block the order on a scan error
            logger.warning(
                "OPEN: pool scan failed for %s (%r) — using mapped pool %s unverified",
                symbol,
                exc,
                default_info.get("market_token"),
            )
            return default_info

        if not pools:
            return default_info

        def _accepts(pool: dict) -> bool:
            if collateral_address is not None and collateral_address.lower() in (
                (pool.get("long_token") or "").lower(),
                (pool.get("short_token") or "").lower(),
            ):
                return True
            return collateral_symbol in (
                (pool.get("long_token_symbol") or "").upper(),
                (pool.get("short_token_symbol") or "").upper(),
            )

        # If the mapped pool already accepts the collateral, keep it — never
        # override an acceptable pool (avoids churn when several pools qualify).
        mapped_token = (default_info.get("market_token") or "").lower()
        mapped_pool = next(
            (p for p in pools if (p.get("market_address") or "").lower() == mapped_token),
            None,
        )
        if mapped_pool is not None and _accepts(mapped_pool):
            return default_info

        accepting = [p for p in pools if _accepts(p)]
        if not accepting:
            logger.warning(
                "OPEN: no pool for %s accepts collateral %s — using mapped pool %s (order may be rejected pre-flight; see InvalidCollateralForMarketError)",
                symbol,
                collateral_symbol,
                mapped_token or "<none>",
            )
            return default_info

        # Deterministic tie-break (adversarial-review finding): ``pools`` order
        # reflects RPC/API response order, not a correctness signal — picking
        # accepting[0] made the choice depend on iteration order. Sort by
        # market address so the same inputs always resolve to the same pool,
        # regardless of how the underlying catalogue happens to enumerate them.
        # (No liquidity data is available in fetch_pools_for_symbol's output to
        # rank by depth directly; determinism is the achievable bar here.)
        accepting.sort(key=lambda p: (p.get("market_address") or "").lower())
        chosen = accepting[0]
        logger.warning(
            "OPEN: overriding market_key for %s — mapped pool %s does not accept collateral %s; using %s (long=%s, short=%s) instead",
            symbol,
            mapped_token or "<none>",
            collateral_symbol,
            chosen["market_address"],
            chosen.get("long_token_symbol"),
            chosen.get("short_token_symbol"),
        )
        return {
            "market_token": chosen["market_address"],
            "index_token": chosen["index_token"],
            "long_token": chosen["long_token"],
            "short_token": chosen["short_token"],
        }

    def fetch_pools_for_symbol(self, symbol: str) -> list[dict]:
        """Return all available GMX pools for a given market symbol.

        GMX can have multiple pools for the same index token (e.g. BTC/USDC has
        BTC-USDC, BTC-BTC and tBTC-tBTC pools).  This method exposes all of them so
        callers can choose a specific pool via the ``market_address`` param.

        :param symbol: CCXT symbol, e.g. ``'BTC/USD'`` or just ``'BTC'``
        :return: List of pool dicts, each with keys:

            - ``market_address`` — pool contract address
            - ``long_token`` — long collateral token address
            - ``long_token_symbol`` — long collateral token symbol
            - ``short_token`` — short collateral token address
            - ``short_token_symbol`` — short collateral token symbol
            - ``index_token`` — index token address

        :rtype: list[dict]
        """
        # Resolve the index token address for this symbol from the already-loaded
        # self.markets (fast, no extra RPC).  Then return every pool from
        # Markets.get_available_markets() that shares that index token — this
        # catches pools like tBTC-tBTC which carry a "BTC2" market_symbol but
        # the same underlying index token as the default WBTC-USDC pool.
        normalized_symbol = self._normalize_symbol(symbol)
        default_info = self.markets.get(normalized_symbol, {}).get("info", {})
        index_token_addr = default_info.get("index_token") or default_info.get("indexToken")

        all_markets = Markets(self.config).get_available_markets()
        pools = []
        for addr, m in all_markets.items():
            # Never offer a deprecated pool: Markets() does not apply
            # DEPRECATED_MARKET_TOKENS, and the collateral-aware open path would
            # otherwise reroute USDC opens to a retired [X-USDC] pool.
            if addr.lower() in DEPRECATED_MARKET_TOKENS:
                continue
            match = False
            if index_token_addr:
                match = m.get("index_token_address", "").lower() == index_token_addr.lower()
            else:
                # Match only the canonical symbol and its synthetic variant.
                # Prefix matching misroutes live AR fallback lookups to ARB pools.
                base = symbol.split("/")[0].upper()
                market_sym = m.get("market_symbol", "").upper()
                match = market_sym in (base, f"{base}2")
            if match:
                pools.append(
                    {
                        "market_address": addr,
                        "index_token": m["index_token_address"],
                        "long_token": m["long_token_address"],
                        "long_token_symbol": m["long_token_metadata"].get("symbol", "?"),
                        "short_token": m["short_token_address"],
                        "short_token_symbol": m["short_token_metadata"].get("symbol", "?"),
                    }
                )
        return pools

    def _convert_ccxt_to_gmx_params(
        self,
        symbol: str,
        type: str,
        side: str,
        amount: float,
        price: float | None,
        params: dict,
        gmx_position: dict | None = None,
    ) -> dict:
        """Convert CCXT order parameters to GMX trading parameters.

        Maps standard CCXT order creation parameters to the GMX protocol's
        parameter structure for position opening/closing.

        :param symbol: CCXT symbol (e.g., 'ETH/USD')
        :type symbol: str
        :param type: Order type ('market' or 'limit')
        :type type: str
        :param side: Order side ('buy' or 'sell')
        :type side: str
        :param amount: Order size in base currency contracts (e.g., BTC for BTC/USD)
        :type amount: float
        :param price: Price in quote currency (USD). Used to convert amount to USD. Fetched from ticker if None.
        :type price: float | None
        :param params: Additional parameters (leverage, collateral_symbol, etc.)
        :type params: dict
        :param gmx_position: Optional GMX position data from GetOpenPositions.
            When provided (for closes), use exact GMX values instead of calculating
            from amount × price. This prevents remnants from calculation mismatches.
        :type gmx_position: dict | None
        :return: GMX-compatible parameter dictionary
        :rtype: dict
        :raises ValueError: If symbol is invalid or parameters are incompatible
        """
        # Ensure markets are loaded before processing
        if not self.markets_loaded or not self.markets:
            self.load_markets()

        # Normalize symbol to internal format (ETH/USDC -> ETH/USDC:USDC)
        normalized_symbol = self._normalize_symbol(symbol)

        # Validate symbol exists
        if normalized_symbol not in self.markets:
            raise ValueError(f"Market {symbol} not found. Call load_markets() first.")

        market = self.markets[normalized_symbol]
        base_currency = market["base"]  # e.g., 'ETH' from 'ETH/USD'

        # Extract GMX-specific parameters from params
        collateral_symbol = params.get("collateral_symbol", "USDC")  # Default to USDC
        leverage = params.get("leverage", self.leverage.get(normalized_symbol, 1.0))
        slippage_percent = params.get("slippage_percent", self.default_slippage)

        # Determine position direction based on side and reduceOnly
        # Following Freqtrade/CCXT standard pattern:
        # - Opening: buy=LONG, sell=SHORT
        # - Closing: sell=close LONG, buy=close SHORT
        reduceOnly = params.get("reduceOnly", False)

        if not reduceOnly:
            # Opening a position
            is_long = side == "buy"  # buy = LONG, sell = SHORT
        else:
            # Closing a position
            is_long = side == "sell"  # sell = close LONG, buy = close SHORT

        # ============================================
        # SIZE CALCULATION - EXACT GMX SIZE LOGIC
        # ============================================
        # For closes: Use exact GMX position size to prevent remnants
        # For opens: Calculate from amount × price as usual

        if reduceOnly and gmx_position:
            # ============================================
            # CLOSING WITH GMX POSITION DATA
            # Use exact on-chain values to prevent remnants
            # ============================================

            actual_size_usd = gmx_position.get("position_size", 0.0)
            # Raw uint256 with 30 decimals — avoids float precision loss on full close.
            # Without this, int(float * 10^30) can round UP past the on-chain position
            # size, causing GMX to revert with InvalidDecreaseOrderSize.
            actual_size_usd_raw = gmx_position.get("position_size_usd_raw", 0)

            # Validate position size is positive
            if actual_size_usd <= 0:
                logger.warning(
                    "CLOSE: GMX position has invalid size %.2f, falling back to calculated size",
                    actual_size_usd,
                )
                # Fall through to standard CCXT calculation by setting gmx_position to None
                gmx_position = None

        # Only proceed with GMX position logic if we still have a valid position
        if reduceOnly and gmx_position:
            # The CCXT caller's authoritative close size is whichever of these
            # is set: an explicit ``sub_trade_amt`` (Freqtrade DCA partial-exit
            # path) OR the ``amount`` argument itself (Freqtrade's stock
            # ``execute_trade_exit`` — the same-pair logical-trade case). Pre
            # this fix the ``sub_trade_amt is None`` branch substituted the
            # external net GMX position size, which silently flattened sibling
            # logical Trades sharing one GMX position. Make ``amount``
            # authoritative; the historical dust-prevention behaviour for true
            # full closes is preserved by
            # :func:`_resolve_reduce_only_size_delta_usd`'s
            # ``full_close_tolerance`` branch.
            sub_trade_amt = params.get("sub_trade_amt")
            close_amount = sub_trade_amt if sub_trade_amt is not None else amount

            if price:
                current_price = price
            else:
                ticker = self.fetch_ticker(symbol)
                current_price = ticker["last"]

            # Reprice the close request at ENTRY price, not current price.
            # GMX's on-chain position_size (sizeInUsd) is an entry-priced
            # invariant that never re-marks, so comparing a current-priced
            # request against it misclassifies genuine full closes as
            # partial whenever price has moved since entry (short in
            # profit / long in loss), leaving ~price-move% token dust. See
            # :func:`_resolve_reduce_only_requested_size_usd`.
            explicit_size_usd = params.get("size_usd")
            if not close_amount and explicit_size_usd:
                # The caller sized the close in USD rather than in tokens, which
                # is what ``size_usd`` already means for opens. Without this the
                # USD figure was ignored and ``close_amount`` of 0 priced out to
                # a ``size_delta_usd`` of 0, failing the close outright. Only
                # applies when no token amount was supplied, so the token-based
                # dust-prevention path above is untouched.
                #
                # BASIS CONTRACT: ``size_usd`` must be **entry-priced**, i.e. in
                # the same space as GMX's ``sizeInUsd`` — for a full close, the
                # position's original notional. It is used verbatim, with none of
                # the entry-price repricing
                # :func:`_resolve_reduce_only_requested_size_usd` applies to
                # token amounts, because there is no token quantity to reprice.
                # Passing a *current*-priced figure for an intended full close
                # would compute below ``position_size * full_close_tolerance``,
                # so :func:`_resolve_reduce_only_size_delta_usd` would classify it
                # as PARTIAL and clamp it — quietly under-closing and leaving
                # roughly price-move% token dust, the exact failure that repricing
                # exists to prevent. Callers that only know a token quantity
                # should pass it as ``amount`` and let the repricing path run.
                requested_size_usd = float(explicit_size_usd)
                logger.info(
                    "CLOSE: sizing reduce-only order from size_usd=%.2f (no token amount supplied)",
                    requested_size_usd,
                )
            else:
                requested_size_usd = _resolve_reduce_only_requested_size_usd(
                    close_amount=close_amount,
                    gmx_position=gmx_position,
                    current_price=current_price,
                )

            size_delta_usd = _resolve_reduce_only_size_delta_usd(
                requested_size_usd=requested_size_usd,
                gmx_position=gmx_position,
            )

            # Diagnostic log distinguishes the three resolved paths so prod
            # operators can grep for unexpected full closes in 5-min logs.
            if isinstance(size_delta_usd, int) and size_delta_usd > 10**20:
                logger.info(
                    "FULL CLOSE: Using exact GMX position size %.2f USD (raw=%s, requested %.2f USD ≥ %.1f%% of actual — substituting raw int to prevent dust)",
                    actual_size_usd,
                    size_delta_usd,
                    requested_size_usd,
                    99.5,
                )
            elif size_delta_usd < requested_size_usd:
                logger.warning(
                    "PARTIAL CLOSE: Clamping size from %.2f to %.2f USD (actual GMX position)",
                    requested_size_usd,
                    size_delta_usd,
                )
            else:
                logger.info(
                    "PARTIAL CLOSE: size_delta_usd=%.2f (requested %.2f, actual position %.2f, source=%s)",
                    size_delta_usd,
                    requested_size_usd,
                    actual_size_usd,
                    "sub_trade_amt" if sub_trade_amt is not None else "amount",
                )

        elif "size_usd" in params:
            # GMX Extension: Direct USD sizing via size_usd parameter
            # Validate: size_usd and non-zero amount should not be used together
            if amount and amount > 0:
                raise InvalidOrder(f"Cannot use both 'size_usd' ({params['size_usd']}) and non-zero 'amount' ({amount}) together. Use either: (1) 'size_usd' in params for direct USD sizing (recommended), or (2) 'amount' for base currency sizing (will be multiplied by price). Recommendation: Use 'size_usd' with amount=0 for precise USD-denominated positions.")
            size_delta_usd = params["size_usd"]
            logger.debug("ORDER_TRACE: Using size_usd=%s from params", size_delta_usd)

        else:
            # Standard CCXT: amount in base currency, convert to USD
            if price:
                size_delta_usd = amount * price
                logger.debug(
                    "ORDER_TRACE: Using amount=%.8f * price=%s = size_delta_usd=%s",
                    amount,
                    price,
                    size_delta_usd,
                )
            else:
                # Market orders: fetch current price
                ticker = self.fetch_ticker(symbol)
                current_price = ticker["last"]
                size_delta_usd = amount * current_price
                logger.debug(
                    "ORDER_TRACE: Using amount=%.8f * current_price=%s = size_delta_usd=%s",
                    amount,
                    current_price,
                    size_delta_usd,
                )

        # GMX protocol minimum order notional is ``GMX_MIN_COST_USD`` ($2).
        # The market-limits dict already advertises this to Freqtrade, but a
        # bypassed limits check or a custom client could still submit a
        # sub-$2 order — GMX would reject on-chain with no clear surface
        # error.  Fail fast at the application layer instead.  Reduce-only
        # closes are exempt because a tiny remainder close can legitimately
        # fall below the floor and GMX accepts it as a dust cleanup.
        if not reduceOnly and size_delta_usd < GMX_MIN_COST_USD:
            raise InvalidOrder(
                f"Order notional ${size_delta_usd:.4f} below GMX minimum ${GMX_MIN_COST_USD} for {symbol} {side}; adjust stake / position sizing.",
            )

        # Resolve market info — honours optional ``market_address`` param so callers can
        # select a non-default pool (e.g. BTC-BTC instead of the default BTC-USDC pool).
        # When ``market_address`` is absent the resolved info is identical to what
        # ``self.markets[normalized_symbol]["info"]`` would return, preserving current behaviour.
        _resolved_info = self._resolve_market_info(symbol, params)
        _market_key = _resolved_info.get("market_token") or _resolved_info.get("marketToken", "")
        _index_token_addr = _resolved_info.get("index_token") or _resolved_info.get("indexToken", "")

        # Track whether the caller explicitly chose a collateral token.
        # The default value "USDC" is NOT treated as an explicit choice so that
        # _create_order_with_sltp() can fall back to the market's natural long/short token.
        _collateral_explicitly_set = "collateral_symbol" in params

        # Build GMX params dict with calculated/exact size
        gmx_params = {
            "market_symbol": base_currency,
            "collateral_symbol": collateral_symbol,
            "start_token_symbol": collateral_symbol,
            "is_long": is_long,
            "size_delta_usd": size_delta_usd,  # Now uses exact GMX value for closes
            "leverage": leverage,
            "slippage_percent": slippage_percent,
            "_gmx_position": gmx_position,  # Pass through for reuse in close path (avoids duplicate RPC)
            "_resolved_market_info": _resolved_info,  # Full resolved pool info for downstream use
            "_collateral_explicitly_set": _collateral_explicitly_set,  # Whether user chose collateral
        }

        # USDC-routed market (single-token USDG pool): the position's collateral
        # is USDG, but the wallet funds the open with USDC and GMX swaps it along
        # swap_path (GMX guidance for the 2026-11 USDG migration). Only applies
        # when the caller asked for USDC collateral (the default); an explicit
        # USDG collateral is sent as-is. Closes take collateral and swap path from
        # the on-chain position in _execute_close_with_position().
        _chain = self.config.get_chain() if getattr(self, "config", None) else None
        _usdc_route = get_usdc_route_from_market({"info": _resolved_info}, _chain)
        if _usdc_route is not None and not reduceOnly and str(collateral_symbol).upper() == _usdc_route.pay_symbol:
            gmx_params["collateral_symbol"] = _usdc_route.collateral_symbol
            gmx_params["start_token_symbol"] = _usdc_route.pay_symbol
            gmx_params["swap_path"] = list(_usdc_route.swap_path)
            logger.info(
                "OPEN: %s is USDC-routed — collateral %s funded with %s via swap path %s",
                symbol,
                _usdc_route.collateral_symbol,
                _usdc_route.pay_symbol,
                list(_usdc_route.swap_path),
            )

        # Inject pre-resolved addresses so OrderArgumentParser skips its internal
        # _handle_missing_market_key / _handle_missing_index_token_address lookups.
        if _market_key:
            gmx_params["market_key"] = _market_key
        if _index_token_addr:
            gmx_params["index_token_address"] = _index_token_addr

        # Add any additional parameters
        if "execution_buffer" in params:
            gmx_params["execution_buffer"] = params["execution_buffer"]
        if "auto_cancel" in params:
            gmx_params["auto_cancel"] = params["auto_cancel"]
        # GMX PnL-payout direction on close -- see DECREASE_POSITION_SWAP_TYPES
        # in eth_defi.gmx.constants and OrderParams in eth_defi.gmx.order.base_order.
        # Only meaningful on a decrease/close; harmless (ignored by GMX) on an open.
        if "decrease_position_swap_type" in params:
            gmx_params["decrease_position_swap_type"] = params["decrease_position_swap_type"]
        if "should_unwrap_native_token" in params:
            gmx_params["should_unwrap_native_token"] = params["should_unwrap_native_token"]

        return gmx_params

    def _parse_sltp_params(self, params: dict) -> tuple[SLTPEntry | None, SLTPEntry | None]:
        """Parse CCXT-style SL/TP params into GMX SLTPEntry objects.

        Supports both CCXT unified (stopLossPrice/takeProfitPrice) and object (stopLoss/takeProfit) styles.

        :param params: CCXT parameters dict containing SL/TP configuration
        :type params: dict
        :return: Tuple of (stop_loss_entry, take_profit_entry)
        :rtype: tuple[SLTPEntry | None, SLTPEntry | None]
        """
        stop_loss_entry = None
        take_profit_entry = None

        # Parse Stop Loss
        if "stopLossPrice" in params:
            # CCXT unified style - simple price
            stop_loss_entry = SLTPEntry(
                trigger_price=params["stopLossPrice"],
                close_percent=1.0,
                auto_cancel=True,
            )
        elif "stopLoss" in params:
            # CCXT object style or GMX extensions
            sl = params["stopLoss"]
            if isinstance(sl, dict):
                stop_loss_entry = SLTPEntry(
                    trigger_price=sl.get("triggerPrice"),
                    trigger_percent=sl.get("triggerPercent"),  # GMX extension
                    close_percent=sl.get("closePercent", 1.0),  # GMX extension
                    close_size_usd=sl.get("closeSizeUsd"),  # GMX extension
                    auto_cancel=sl.get("autoCancel", True),
                )
            else:
                # Backwards compat: stopLoss as price value
                stop_loss_entry = SLTPEntry(trigger_price=sl, close_percent=1.0)

        # Parse Take Profit (same logic)
        if "takeProfitPrice" in params:
            # CCXT unified style
            take_profit_entry = SLTPEntry(
                trigger_price=params["takeProfitPrice"],
                close_percent=1.0,
                auto_cancel=True,
            )
        elif "takeProfit" in params:
            # CCXT object style or GMX extensions
            tp = params["takeProfit"]
            if isinstance(tp, dict):
                take_profit_entry = SLTPEntry(
                    trigger_price=tp.get("triggerPrice"),
                    trigger_percent=tp.get("triggerPercent"),  # GMX extension
                    close_percent=tp.get("closePercent", 1.0),  # GMX extension
                    close_size_usd=tp.get("closeSizeUsd"),  # GMX extension
                    auto_cancel=tp.get("autoCancel", True),
                )
            else:
                # Backwards compat: takeProfit as price value
                take_profit_entry = SLTPEntry(trigger_price=tp, close_percent=1.0)

        return stop_loss_entry, take_profit_entry

    def _create_order_with_sltp(
        self,
        symbol: str,
        type: str,
        side: str,
        amount: float,
        price: float | None,
        params: dict,
        sl_entry: SLTPEntry | None,
        tp_entry: SLTPEntry | None,
    ) -> dict:
        """Create order with bundled SL/TP (atomic transaction).

        Opens position + SL + TP in a single multicall transaction.

        :param symbol: Market symbol (e.g., 'ETH/USD')
        :param type: Order type ('market' or 'limit')
        :param side: Order side ('buy' for long, 'sell' for short)
        :param amount: Order size in USD
        :param price: Price (for limit orders, or None for market)
        :param params: Additional CCXT parameters
        :param sl_entry: Stop loss configuration
        :param tp_entry: Take profit configuration
        :return: CCXT-compatible order structure
        """
        # Only support bundled SL/TP for opening positions (reduceOnly=False)
        reduceOnly = params.get("reduceOnly", False)
        if reduceOnly:
            raise ValueError("Bundled SL/TP only supported for opening positions (reduceOnly=False). Use standalone SL/TP for closing positions.")

        # Convert CCXT params to GMX params (no position query needed for opening positions)
        gmx_params = self._convert_ccxt_to_gmx_params(symbol, type, side, amount, price, params, gmx_position=None)

        # Get market and token info
        normalized_symbol = self._normalize_symbol(symbol)
        market = self.markets[normalized_symbol]
        base_currency = market["base"]

        collateral_symbol = gmx_params["collateral_symbol"]
        leverage = gmx_params["leverage"]
        size_delta_usd = gmx_params["size_delta_usd"]
        slippage_percent = gmx_params.get("slippage_percent", self.default_slippage)
        execution_buffer = gmx_params.get("execution_buffer", self.execution_buffer)

        # Use the resolved market info from _convert_ccxt_to_gmx_params.
        # When the caller supplied market_address in params, _resolved_market_info points to that
        # specific pool; otherwise it mirrors self.markets[symbol]["info"] (no behaviour change).
        chain = self.config.get_chain()
        _resolved_info = gmx_params.get("_resolved_market_info", market.get("info", {}))
        market_address = _resolved_info.get("market_token") or market["info"].get("market_token", "")

        # Sanity-check: log the exact market token being submitted so mismatches are
        # immediately visible in logs without needing to decode the raw transaction.
        logger.info(
            "ORDER_TRACE: symbol=%s market_token=%s index_token=%s long_token=%s short_token=%s",
            symbol,
            market_address,
            _resolved_info.get("index_token", "?"),
            _resolved_info.get("long_token", "?"),
            _resolved_info.get("short_token", "?"),
        )

        # Determine position direction from gmx_params (set by _convert_ccxt_to_gmx_params)
        is_long = gmx_params["is_long"]

        # Resolve collateral address:
        # - If the caller explicitly passed collateral_symbol, resolve it and validate it is a
        #   valid long or short token for the resolved market.
        # - Otherwise fall back to the market's natural token for the position direction
        #   (long_token for longs, short_token for shorts), which is the original behaviour.
        if gmx_params.get("_collateral_explicitly_set"):
            collateral_symbol = gmx_params["collateral_symbol"]
            # Resolve symbol → address via token metadata
            from eth_defi.gmx.order.order_argument_parser import _get_token_metadata_dict

            tokens = _get_token_metadata_dict(self.web3, chain)
            resolved_long = to_checksum_address(_resolved_info.get("long_token", "")) if _resolved_info.get("long_token") else None
            resolved_short = to_checksum_address(_resolved_info.get("short_token", "")) if _resolved_info.get("short_token") else None
            # Find address for symbol
            collateral_address = None
            for addr, meta in tokens.items():
                if meta.get("symbol") == collateral_symbol:
                    collateral_address = addr
                    break
            if collateral_address is None:
                raise ValueError(f"collateral_symbol {collateral_symbol!r} not found in GMX token list")
            collateral_address = to_checksum_address(collateral_address)
            if collateral_address not in (resolved_long, resolved_short):
                raise ValueError(f"collateral_symbol {collateral_symbol!r} ({collateral_address}) is not a valid collateral for market {market_address}.\n  valid long_token:  {resolved_long}\n  valid short_token: {resolved_short}")
            logger.info(
                "Using explicit collateral %s (%s) for symbol %s",
                collateral_symbol,
                collateral_address,
                symbol,
            )
        else:
            # Default: use the market's natural long/short token for the direction
            if is_long:
                collateral_address = _resolved_info.get("long_token") or market["info"].get("long_token")
            else:
                collateral_address = _resolved_info.get("short_token") or market["info"].get("short_token")

        # USDC-routed market (USDG single-token pool): _convert_ccxt_to_gmx_params set
        # swap_path when the order is funded with USDC. The main leg then sends USDC
        # and swaps it to the USDG collateral; SL/TP legs swap their payout back.
        sltp_swap_path = list(gmx_params.get("swap_path") or [])
        _bundled_route = get_usdc_route_from_market({"info": _resolved_info}, chain) if sltp_swap_path else None
        if _bundled_route is not None:
            collateral_address = _bundled_route.collateral_token
            initial_collateral_address = _bundled_route.pay_token
        else:
            sltp_swap_path = []
            initial_collateral_address = collateral_address

        index_token_address = _resolved_info.get("index_token") or market["info"].get("index_token")

        if not collateral_address or not index_token_address:
            raise ValueError(f"Could not resolve token addresses for {symbol} market")

        # Calculate collateral amount from size and leverage. The amount is in
        # units of the token the order sends (initial_collateral_address).
        collateral_usd = size_delta_usd / leverage
        token_details = fetch_erc20_details(self.web3, initial_collateral_address, chain_id=self.web3.eth.chain_id)

        # Get the price of the collateral token to convert USD to token amount
        # For GMX markets, we need the actual price of the long_token (e.g., wstETH price, not ETH price)
        oracle = OraclePrices(self.config.chain)

        # Get price for token (handles testnet address translation)
        price_data = oracle.get_price_for_token(initial_collateral_address)
        if price_data is None:
            raise ValueError(f"No oracle price available for collateral token {initial_collateral_address}. This may indicate the token is not supported by GMX oracle feeds.")
        raw_price = median([float(price_data["maxPriceFull"]), float(price_data["minPriceFull"])])

        # Convert from 30-decimal precision to USD price
        collateral_token_price = raw_price / (10 ** (PRECISION - token_details.decimals))

        # Calculate token amount: collateral_usd / token_price_usd = tokens
        # Then convert to smallest unit (wei-equivalent)
        collateral_tokens = collateral_usd / collateral_token_price
        collateral_amount = int(collateral_tokens * (10**token_details.decimals))

        # Ensure token approval for the actual collateral token
        # Use token symbol from token_details since we might be using a different token
        # (e.g., market uses wstETH but user specified "ETH")
        actual_collateral_symbol = token_details.symbol
        self._ensure_token_approval(actual_collateral_symbol, size_delta_usd, leverage)

        # PnL-payout direction for the bundled SL/TP decrease legs -- see
        # DECREASE_POSITION_SWAP_TYPES in eth_defi.gmx.constants. Falls back
        # to OrderParams' own defaults so an unconfigured caller gets exactly
        # SLTPOrder's existing behaviour, unchanged.
        decrease_position_swap_type = gmx_params.get(
            "decrease_position_swap_type",
            DECREASE_POSITION_SWAP_TYPES["swap_pnl_token_to_collateral_token"],
        )
        should_unwrap_native_token = gmx_params.get("should_unwrap_native_token", False)

        # Create SLTPOrder instance
        sltp_order = SLTPOrder(
            config=self.config,
            market_key=to_checksum_address(market_address),
            collateral_address=to_checksum_address(collateral_address),
            index_token_address=to_checksum_address(index_token_address),
            is_long=is_long,  # Use actual position direction from gmx_params
            decrease_position_swap_type=decrease_position_swap_type,
            should_unwrap_native_token=should_unwrap_native_token,
            decrease_swap_path=sltp_swap_path,
            initial_collateral_address=to_checksum_address(initial_collateral_address),
        )

        # Build SLTPParams
        sltp_params = SLTPParams(
            stop_loss=sl_entry,
            take_profit=tp_entry,
        )

        # Create bundled order
        _main_min_output = 0
        if sltp_swap_path:
            _collateral_details = fetch_erc20_details(self.web3, collateral_address, chain_id=self.web3.eth.chain_id)
            _main_min_output = calculate_swap_min_output(collateral_amount, token_details.decimals, _collateral_details.decimals, slippage_percent)

        sltp_result = sltp_order.create_increase_order_with_sltp(
            size_delta_usd=size_delta_usd,
            initial_collateral_delta_amount=collateral_amount,
            sltp_params=sltp_params,
            slippage_percent=slippage_percent,
            swap_path=sltp_swap_path,
            execution_buffer=execution_buffer,
            min_output_amount=_main_min_output,
        )

        logger.info(
            "SL/TP result created: entry_price=%s, sl_trigger=%s, tp_trigger=%s, sl_fee=%s, tp_fee=%s",
            sltp_result.entry_price,
            sltp_result.stop_loss_trigger_price,
            sltp_result.take_profit_trigger_price,
            sltp_result.stop_loss_fee,
            sltp_result.take_profit_fee,
        )

        # Gas estimation and logging (if gas monitoring enabled)
        gas_config = getattr(self, "_gas_monitor_config", None)

        # Log position size details (if gas monitoring enabled)
        if gas_config and gas_config.enabled:
            position_type = "LONG" if is_long else "SHORT"
            logger.info(
                "Opening %s position with SL/TP: size=$%.2f, collateral=$%.2f (%.6f %s), leverage=%.1fx",
                position_type,
                size_delta_usd,
                collateral_usd,
                collateral_tokens,
                actual_collateral_symbol,
                leverage,
            )
        monitor = self.gas_monitor
        gas_estimate = None
        native_price_usd = None
        if gas_config and gas_config.enabled and monitor and not self._is_lagoon_mode:
            try:
                gas_estimate = monitor.estimate_transaction_gas(
                    tx=sltp_result.transaction,
                    from_addr=self._gas_simulation_address,
                )
                monitor.log_gas_estimate(gas_estimate, "GMX SL/TP order")
                native_price_usd = gas_estimate.native_price_usd
            except Exception as e:
                logger.warning("Gas estimation failed: %s - using order gas_limit", e)

        # Sign transaction
        transaction = dict(sltp_result.transaction)
        if "nonce" in transaction:
            del transaction["nonce"]

        # Use estimated gas if available
        if gas_estimate:
            transaction["gas"] = gas_estimate.gas_limit

        signed_tx = self.wallet.sign_transaction_with_new_nonce(transaction)

        # Submit to blockchain
        tx_hash_bytes = self.web3.eth.send_raw_transaction(signed_tx.rawTransaction)
        tx_hash = self.web3.to_hex(tx_hash_bytes)

        # Wait for confirmation
        receipt = self.web3.eth.wait_for_transaction_receipt(tx_hash_bytes)

        # Log actual gas usage (if gas monitoring enabled)
        if gas_config and gas_config.enabled and monitor:
            try:
                monitor.log_gas_usage(
                    receipt=dict(receipt),
                    native_price_usd=native_price_usd,
                    operation="GMX SL/TP order",
                    estimated_gas=gas_estimate.gas_limit if gas_estimate else None,
                )
            except Exception as e:
                logger.warning("Failed to log gas usage: %s", e)

        # Convert to CCXT format with SL/TP info
        order = self._parse_sltp_result_to_ccxt(
            sltp_result,
            symbol,
            side,
            type,
            amount,
            tx_hash,
            receipt,
        )

        return order

    def _parse_sltp_result_to_ccxt(
        self,
        sltp_result,
        symbol: str,
        side: str,
        type: str,
        amount: float,
        tx_hash: str,
        receipt: dict,
    ) -> dict:
        """Convert SLTPOrderResult to CCXT order structure.

        :param sltp_result: SLTPOrderResult from SLTPOrder
        :param symbol: CCXT symbol
        :param side: Order side
        :param type: Order type
        :param amount: Order size
        :param tx_hash: Transaction hash
        :param receipt: Transaction receipt
        :return: CCXT-compatible order structure with SL/TP info
        """
        timestamp = self.milliseconds()
        tx_success = receipt.get("status") == 1
        status = "closed" if tx_success else "failed"

        # Build info dict with SL/TP data
        info = {
            "tx_hash": tx_hash,
            "receipt": receipt,
            "block_number": receipt.get("blockNumber"),
            "gas_used": receipt.get("gasUsed"),
            "total_execution_fee": sltp_result.total_execution_fee,
            "main_order_fee": sltp_result.main_order_fee,
            "stop_loss_fee": sltp_result.stop_loss_fee,
            "take_profit_fee": sltp_result.take_profit_fee,
            "entry_price": sltp_result.entry_price,
            "has_stop_loss": sltp_result.stop_loss_trigger_price is not None,
            "has_take_profit": sltp_result.take_profit_trigger_price is not None,
        }

        # Add trigger prices if they exist
        if sltp_result.stop_loss_trigger_price is not None:
            info["stop_loss_trigger_price"] = sltp_result.stop_loss_trigger_price
        if sltp_result.take_profit_trigger_price is not None:
            info["take_profit_trigger_price"] = sltp_result.take_profit_trigger_price

        # Store execution fee in info (ETH gas paid to keeper)
        info["execution_fee_eth"] = sltp_result.total_execution_fee / 1e18

        # Use entry price from result
        mark_price = sltp_result.entry_price

        # GMX orders execute immediately
        filled_amount = amount if tx_success else 0.0
        remaining_amount = 0.0 if tx_success else amount

        order = {
            "id": tx_hash,
            "clientOrderId": None,
            "timestamp": timestamp,
            "datetime": self.iso8601(timestamp),
            "lastTradeTimestamp": timestamp if tx_success else None,
            "symbol": symbol,
            "type": type,
            "side": side,
            "price": mark_price,
            "amount": amount,
            "cost": amount if tx_success else None,
            "average": mark_price if tx_success else None,
            "filled": filled_amount,
            "remaining": remaining_amount,
            "status": status,
            "fee": self._build_trading_fee(symbol, amount * mark_price if mark_price else 0.0),
            "trades": None,
            "info": info,
        }

        return order

    def _create_standalone_sltp_order(
        self,
        symbol: str,
        type: str,
        side: str,
        amount: float,
        params: dict,
    ) -> dict:
        """Create standalone SL/TP order for existing position.

        This method creates a standalone stop-loss or take-profit order for an
        existing GMX position. Unlike bundled orders (created with position opening),
        these are created separately after a position is already open.

        Used by Freqtrade's ``create_stoploss()`` method when
        ``stoploss_on_exchange=True``.

        :param symbol: Market symbol (e.g., "ETH/USDC:USDC")
        :param type: Order type ("stop_loss" or "take_profit")
        :param side: Order side ("sell" to close long, "buy" to close short)
        :param amount: Position size in USD to close
        :param params: Parameters dict containing:

            - ``stopLossPrice`` or ``takeProfitPrice``: Trigger price (float)
            - ``leverage``: Position leverage (required)
            - ``collateral_symbol``: Collateral token (optional, inferred from symbol)
            - ``slippage_percent``: Slippage tolerance (default: 0.003)
            - ``execution_buffer``: Execution fee buffer multiplier (default: 2.5)

        :return: CCXT-compatible order structure
        :raises NotSupported: If trying to create SL/TP without existing position
        :raises InvalidOrder: If required parameters are missing
        """

        # Parse parameters
        trigger_price = params.get("stopLossPrice" if type == "stop_loss" else "takeProfitPrice")
        if not trigger_price:
            # Try alternative parameter names
            if type == "stop_loss" and "stopLoss" in params:
                sl_param = params["stopLoss"]
                trigger_price = sl_param.get("triggerPrice") if isinstance(sl_param, dict) else sl_param
            elif type == "take_profit" and "takeProfit" in params:
                tp_param = params["takeProfit"]
                trigger_price = tp_param.get("triggerPrice") if isinstance(tp_param, dict) else tp_param

        if not trigger_price:
            raise InvalidOrder(f"Trigger price required for standalone {type} order")

        leverage = params.get("leverage", 1.0)
        slippage_percent = params.get("slippage_percent", self.default_slippage)
        execution_buffer = params.get("execution_buffer", 2.5)

        # Parse symbol to get market info
        market_info = self.market(symbol)
        market_symbol = market_info["base"]  # e.g., "BTC" from "BTC/USDC:USDC"
        collateral_symbol = params.get("collateral_symbol", "USDC")

        # Determine position direction from side
        # For SL/TP: sell = closing long position, buy = closing short position
        is_long = side == "sell"

        # We need to know the entry price to calculate percentage
        # For now, use trigger price to calculate entry price
        # This assumes the user passed absolute trigger price
        # In reality, we should fetch the position from chain, but that's expensive

        # Create GMX trading instance
        trading = GMXTrading(self.config)

        # Pre-resolve market_key and index_token_address from self.markets
        # to bypass OrderArgumentParser's _MARKETS_CACHE lookup — which
        # returns the deprecated pool for versioned markets like XAUT.v2.
        _market_info = market_info.get("info", {})
        _market_key = _market_info.get("market_token") or _market_info.get("marketToken", "")
        _index_token_addr = _market_info.get("index_token") or _market_info.get("indexToken", "")
        market_overrides: dict = {}
        if _market_key:
            market_overrides["market_key"] = _market_key
        if _index_token_addr:
            market_overrides["index_token_address"] = _index_token_addr

        # USDC-routed market: the position collateral is USDG and the SL/TP payout
        # is swapped back to USDC (same as a market close).
        _sltp_route = get_usdc_route_from_market(market_info, self.config.get_chain())
        if _sltp_route is not None and collateral_symbol.upper() in (_sltp_route.pay_symbol, _sltp_route.collateral_symbol):
            collateral_symbol = _sltp_route.collateral_symbol
            market_overrides["swap_path"] = list(_sltp_route.swap_path)

        # Create standalone SL or TP order
        try:
            if type == "stop_loss":
                result = trading.create_stop_loss(
                    market_symbol=market_symbol,
                    collateral_symbol=collateral_symbol,
                    is_long=is_long,
                    position_size_usd=amount,
                    entry_price=None,  # Will be inferred from position
                    stop_loss_price=trigger_price,
                    close_percent=1.0,  # Close entire position
                    slippage_percent=slippage_percent,
                    execution_buffer=execution_buffer,
                    **market_overrides,
                )
            else:  # take_profit
                result = trading.create_take_profit(
                    market_symbol=market_symbol,
                    collateral_symbol=collateral_symbol,
                    is_long=is_long,
                    position_size_usd=amount,
                    entry_price=None,  # Will be inferred from position
                    take_profit_price=trigger_price,
                    close_percent=1.0,
                    slippage_percent=slippage_percent,
                    execution_buffer=execution_buffer,
                    **market_overrides,
                )
        except ValueError as e:
            if "entry_price is required" in str(e):
                raise InvalidOrder(
                    f"Cannot create {type} order without entry price: {e}. If using percentage trigger, you must provide entry_price or fetch position first. If using absolute price, ensure parameter name is correct.",
                ) from e
            raise

        # Gas estimation and logging (if gas monitoring enabled)
        gas_config = getattr(self, "_gas_monitor_config", None)
        monitor = self.gas_monitor

        # Log position size details for SL/TP order (if gas monitoring enabled)
        if gas_config and gas_config.enabled:
            position_type = "LONG" if is_long else "SHORT"
            order_type_display = "Stop Loss" if type == "stop_loss" else "Take Profit"
            logger.info(
                "Creating %s for %s position: size=$%.2f, trigger=$%.2f, collateral=%s",
                order_type_display,
                position_type,
                amount,
                trigger_price,
                collateral_symbol,
            )

        gas_estimate = None
        native_price_usd = None
        if gas_config and gas_config.enabled and monitor and not self._is_lagoon_mode:
            try:
                gas_estimate = monitor.estimate_transaction_gas(
                    tx=result.transaction,
                    from_addr=self._gas_simulation_address,
                )
                monitor.log_gas_estimate(gas_estimate, f"GMX {type} order")
                native_price_usd = gas_estimate.native_price_usd
            except Exception as e:
                logger.warning("Gas estimation failed: %s - using order gas_limit", e)

        # Sign and submit transaction
        transaction = dict(result.transaction)
        if "nonce" in transaction:
            del transaction["nonce"]

        # Use estimated gas if available
        if gas_estimate:
            transaction["gas"] = gas_estimate.gas_limit

        signed_tx = self.wallet.sign_transaction_with_new_nonce(transaction)
        tx_hash = self.web3.eth.send_raw_transaction(signed_tx.rawTransaction)
        receipt = self.web3.eth.wait_for_transaction_receipt(tx_hash)

        # Log actual gas usage (if gas monitoring enabled)
        if gas_config and gas_config.enabled and monitor:
            try:
                monitor.log_gas_usage(
                    receipt=dict(receipt),
                    native_price_usd=native_price_usd,
                    operation=f"GMX {type} order",
                    estimated_gas=gas_estimate.gas_limit if gas_estimate else None,
                )
            except Exception as e:
                logger.warning("Failed to log gas usage: %s", e)

        # Build CCXT-compatible order structure
        timestamp = self.milliseconds()
        tx_success = receipt.get("status") == 1

        # Extract the GMX order_key from the receipt so that cancel_order() and
        # fetch_order() can use it.  The order_key is stored by the GMX DataStore
        # and is distinct from the tx hash — cancel_order must send the order_key,
        # not the tx hash.
        order_key_hex: str | None = None
        if tx_success:
            try:
                order_key_bytes = extract_order_key_from_receipt(self.web3, receipt)
                if order_key_bytes:
                    order_key_hex = "0x" + order_key_bytes.hex()
                    logger.debug(
                        "Extracted order_key=%s from standalone %s tx=%s",
                        order_key_hex[:18],
                        type,
                        tx_hash.hex()[:16],
                    )
            except Exception as e:
                logger.warning(
                    "Could not extract order_key from standalone %s receipt: %s",
                    type,
                    e,
                )

        # GMX uses a two-phase model: the on-chain tx only registers the order in the
        # DataStore; the keeper executes it later when the trigger price is hit.
        # Returning "closed" here would make freqtrade mark ft_is_open=False immediately,
        # causing it to think no SL exists and create a duplicate on every bot loop.
        # Use "open" to signal the order is placed and waiting for trigger execution.
        order = {
            "id": tx_hash.hex(),
            "clientOrderId": None,
            "timestamp": timestamp,
            "datetime": self.iso8601(timestamp),
            "lastTradeTimestamp": None,
            "symbol": symbol,
            "type": type,
            "side": side,
            "price": trigger_price,
            "amount": amount,
            "cost": None,
            "average": None,
            "filled": 0.0,
            "remaining": amount,
            "status": "open" if tx_success else "canceled",
            "fee": self._build_trading_fee(symbol, amount),
            "trades": None,
            "stopPrice": trigger_price,  # Freqtrade expects this field
            "info": {
                "tx_hash": tx_hash.hex(),
                "block_number": receipt.get("blockNumber"),
                "gas_used": receipt.get("gasUsed"),
                "execution_fee": result.execution_fee,
                "execution_fee_eth": result.execution_fee / 10**18,
                "trigger_price": trigger_price,
                "order_type": type,
                "order_key": order_key_hex,  # Used by cancel_order() and fetch_order()
                "receipt": receipt,
            },
        }

        # Cache the order so that fetch_order(tx_hash) and cancel_order(tx_hash)
        # can find the real order_key via info["order_key"] without re-parsing the receipt.
        self._orders[tx_hash.hex()] = order
        if self._order_key_cache is not None and order_key_hex:
            try:
                cached_amount = self._resolve_amount_for_cache(order_key_hex, symbol, order.get("amount"))
                self._order_key_cache.put(
                    OrderKeyRecord(
                        order_key=order_key_hex,
                        tx_hash=tx_hash.hex(),
                        symbol=symbol,
                        side=order.get("side", ""),
                        amount=cached_amount,
                        price=float(order.get("stopPrice") or order.get("price") or 0.0),
                    )
                )
            except Exception as _e:
                logger.warning("OrderKeyCache.put failed for tx %s: %s", tx_hash.hex()[:16], _e)

        logger.info(
            "Created standalone %s order for %s: trigger=%.2f, amount=%.2f USD, tx=%s, order_key=%s",
            type,
            symbol,
            trigger_price,
            amount,
            tx_hash.hex()[:16],
            order_key_hex[:18] if order_key_hex else "unknown",
        )

        return order

    def _ensure_token_approval(
        self,
        collateral_symbol: str,
        size_delta_usd: float,
        leverage: float,
    ):
        """Ensure token approval for order creation.

        Checks if the collateral token has sufficient allowance for the GMX router.
        If not, automatically approves the token with a large allowance to avoid
        repeated approval transactions.

        Based on reference implementation from tests/gmx/debug_deploy.py

        :param collateral_symbol: Symbol of collateral token (e.g., 'USDC', 'WETH')
        :param size_delta_usd: Position size in USD
        :param leverage: Leverage multiplier
        """
        # Skip approval for ETH (native token)
        if collateral_symbol in ["ETH", "AVAX"]:
            logger.debug("Using native %s - no approval needed", collateral_symbol)
            return

        # Get token address
        chain = self.config.get_chain()
        collateral_token_address = get_token_address_normalized(chain, collateral_symbol)

        if not collateral_token_address:
            # If token address not found, assume it's OK (might be native or not need approval)
            logger.debug("Token address not found for %s, skipping approval", collateral_symbol)
            return

        # Get contract addresses (for router address)
        contract_addresses = get_contract_addresses(chain)
        spender_address = contract_addresses.syntheticsrouter

        # Get token details and contract
        token_details = fetch_erc20_details(self.web3, collateral_token_address, chain_id=self.web3.eth.chain_id)
        token_contract = token_details.contract

        # Check current allowance
        wallet_address = self.wallet.address
        current_allowance = token_contract.functions.allowance(to_checksum_address(wallet_address), spender_address).call()

        # Calculate required collateral amount (position size / leverage)
        # Add 10% buffer for fees
        required_collateral_usd = (size_delta_usd / leverage) * 1.1

        # Get token price to convert USD to token amount
        oracle = OraclePrices(self.config.chain)

        # Get price for token (handles testnet address translation)
        price_data = oracle.get_price_for_token(collateral_token_address)
        if price_data is None:
            raise ValueError(f"No oracle price available for collateral token {collateral_token_address}. This may indicate the token is not supported by GMX oracle feeds.")
        raw_price = median([float(price_data["maxPriceFull"]), float(price_data["minPriceFull"])])

        # Convert from 30-decimal precision to USD price
        token_price = raw_price / (10 ** (PRECISION - token_details.decimals))

        # Convert USD to token amount: usd / price = tokens
        required_tokens = required_collateral_usd / token_price
        required_amount = int(required_tokens * (10**token_details.decimals))

        logger.debug(
            "Token approval check: %s allowance=%.4f, required=%.4f, token_price=$%.2f",
            collateral_symbol,
            current_allowance / (10**token_details.decimals),
            required_amount / (10**token_details.decimals),
            token_price,
        )

        # If allowance is sufficient, no action needed
        if current_allowance >= required_amount:
            logger.debug("Sufficient %s allowance exists", collateral_symbol)
            return

        # Need to approve - use a large amount to avoid repeated approvals
        # Approve 1 billion tokens (same pattern as debug_deploy.py)
        approve_amount = 1_000_000_000 * (10**token_details.decimals)

        logger.info(
            "Insufficient %s allowance. Current: %.4f, Required: %.4f. Approving %.0f %s...",
            collateral_symbol,
            current_allowance / (10**token_details.decimals),
            required_amount / (10**token_details.decimals),
            approve_amount / (10**token_details.decimals),
            collateral_symbol,
        )

        # Build approval transaction
        approve_tx = token_contract.functions.approve(spender_address, approve_amount).build_transaction(
            {
                "from": to_checksum_address(wallet_address),
                "gas": 100_000,
            }
        )

        # Apply EIP-1559 gas pricing with safety buffer to avoid
        # "max fee per gas less than block base fee" race condition on L2s
        from eth_defi.gas import estimate_gas_price, apply_gas

        gas_fees = estimate_gas_price(self.web3)
        apply_gas(approve_tx, gas_fees)

        # CRITICAL: Remove nonce before calling sign_transaction_with_new_nonce
        # The wallet will manage the nonce automatically
        if "nonce" in approve_tx:
            del approve_tx["nonce"]

        # Sign and send approval transaction
        signed_approve_tx = self.wallet.sign_transaction_with_new_nonce(approve_tx)
        approve_tx_hash = self.web3.eth.send_raw_transaction(signed_approve_tx.rawTransaction)

        logger.info(
            "Approval transaction sent: %s. Waiting for confirmation...",
            approve_tx_hash.hex(),
        )

        # Wait for confirmation
        approve_receipt = self.web3.eth.wait_for_transaction_receipt(approve_tx_hash, timeout=120)

        if approve_receipt["status"] == 1:
            logger.info(
                "Token approval successful! Approved %.0f %s for %s",
                approve_amount / (10**token_details.decimals),
                collateral_symbol,
                spender_address,
            )
        else:
            raise Exception(f"Token approval transaction failed: {approve_tx_hash.hex()}")

    def _parse_order_result_to_ccxt(
        self,
        order_result,
        symbol: str,
        side: str,
        type: str,
        amount: float,
        tx_hash: str,
        receipt: dict,
        order_key: bytes | None = None,
    ) -> dict:
        """Convert GMX OrderResult to CCXT order structure.

        This method is called after the ORDER CREATION transaction succeeds.
        The order is returned with status "open" because GMX uses a two-phase
        execution model:

        1. Order Creation - User submits order, receives OrderCreated event
        2. Keeper Execution - Keeper executes order in separate tx

        The actual order status (closed/cancelled) is determined later by
        fetch_order() which polls the DataStore and EventEmitter.

        :param order_result: GMX OrderResult from trading module
        :param symbol: CCXT symbol
        :type symbol: str
        :param side: Order side ('buy' or 'sell')
        :type side: str
        :param type: Order type ('market' or 'limit')
        :type type: str
        :param amount: Order size in USD
        :type amount: float
        :param tx_hash: Transaction hash of order creation
        :type tx_hash: str
        :param receipt: Transaction receipt of order creation
        :type receipt: dict
        :param order_key: Order key from OrderCreated event (for tracking)
        :type order_key: bytes | None
        :return: CCXT-compatible order structure with status "open"
        :rtype: dict
        """
        timestamp = self.milliseconds()

        # Order is "open" (pending keeper execution)
        # Status will be updated to "closed" or "cancelled" by fetch_order()
        status = "open"

        # Build info dict with all GMX-specific data
        info = {
            "tx_hash": tx_hash,
            "creation_receipt": receipt,
            "block_number": receipt.get("blockNumber"),
            "gas_used": receipt.get("gasUsed"),
            "execution_fee": order_result.execution_fee,
            "acceptable_price": order_result.acceptable_price,
            "mark_price": order_result.mark_price,
            "gas_limit": order_result.gas_limit,
        }

        # Store order_key for fetch_order() to track execution
        if order_key:
            info["order_key"] = order_key.hex()

        if order_result.estimated_price_impact is not None:
            info["estimated_price_impact"] = order_result.estimated_price_impact

        # Store execution fee in info (ETH gas paid to keeper)
        info["execution_fee_eth"] = order_result.execution_fee / 1e18

        # Use mark_price as initial price estimate
        mark_price = order_result.mark_price

        # Order is not yet filled - waiting for keeper
        filled_amount = 0.0
        remaining_amount = amount

        order = {
            "id": tx_hash,
            "clientOrderId": None,
            "timestamp": timestamp,
            "datetime": self.iso8601(timestamp),
            "lastTradeTimestamp": None,  # Not executed yet
            "symbol": symbol,
            "type": type,
            "side": side,
            "price": mark_price if type == "market" else None,
            "amount": amount,
            "cost": None,  # Unknown until executed
            "average": None,  # Unknown until executed
            "filled": filled_amount,
            "remaining": remaining_amount,
            "status": status,
            "fee": self._build_trading_fee(symbol, amount * mark_price if mark_price else 0.0),
            "trades": [],
            "info": info,
        }

        # Store order for fetch_order() to retrieve
        self._orders[tx_hash] = order

        order_key_hex_cached = "0x" + order_key.hex() if order_key else None
        if self._order_key_cache is not None and order_key_hex_cached:
            try:
                cached_amount = self._resolve_amount_for_cache(order_key_hex_cached, symbol, amount)
                self._order_key_cache.put(
                    OrderKeyRecord(
                        order_key=order_key_hex_cached,
                        tx_hash=tx_hash if tx_hash.startswith("0x") else f"0x{tx_hash}",
                        symbol=symbol,
                        side=side,
                        amount=cached_amount,
                        price=float(order.get("price") or 0.0),
                    )
                )
            except Exception as _e:
                logger.warning("OrderKeyCache.put failed for tx %s: %s", str(tx_hash)[:16], _e)

        logger.debug(
            "ORDER_TRACE: Created order id=%s with status='open' (pending keeper execution), order_key=%s",
            tx_hash,
            order_key.hex()[:16] if order_key else "unknown",
        )

        return order

    def _execute_close_with_position(
        self,
        symbol: str,
        type: str,
        side: str,
        gmx_params: dict,
        position_to_close: dict,
        size_delta_usd: int | float,
        initial_collateral_delta: float,
    ) -> dict:
        """Assemble ``close_kwargs`` and invoke ``trader.close_position``.

        Extracted from :meth:`create_order` so the pool-override logic can be
        exercised by unit tests without hitting an RPC endpoint.

        Closing a position must always target the on-chain pool recorded in
        ``position_to_close["market"]`` — never the pool cached in
        ``self.markets[symbol]["info"]["market_token"]``.  The cached value can
        point at the wrong pool when multiple GMX pools share the same index token.
        For example, SOL-USDC and the SOL-SOL synthetic pool both have WSOL as
        index token; the RPC market loader has a dict-overwrite race that can
        clobber one entry with the other.  The on-chain position is always the
        authoritative source of which pool and collateral were actually used.

        :param symbol:
            CCXT symbol (e.g. ``SOL/USDC:USDC``) — used for log context only.
        :param type:
            CCXT order type (``market`` or ``limit``) — used for log context only.
        :param side:
            CCXT order side (``buy`` / ``sell``) — used for log context only.
        :param gmx_params:
            Parameters produced by :meth:`_convert_ccxt_to_gmx_params`.
            ``market_key`` and ``collateral_symbol`` here may be stale and will
            be overridden from ``position_to_close`` when they differ.
        :param position_to_close:
            On-chain position dict as produced by
            :class:`eth_defi.gmx.core.open_positions.GetOpenPositions`.
            Must contain ``market`` (authoritative pool address) and
            ``collateral_token`` (authoritative collateral symbol).
        :param size_delta_usd:
            Decrease size already capped against the on-chain ``sizeInUsd``.
        :param initial_collateral_delta:
            Pro-rata collateral withdrawal amount in USD.
        :return:
            Order result dict returned by ``trader.close_position``.
        """
        logger.debug(
            "CLOSE: _execute_close_with_position symbol=%s type=%s side=%s",
            symbol,
            type,
            side,
        )

        # Use on-chain position as the authoritative source for pool + collateral.
        # self.markets[symbol] can hold the wrong pool when multiple pools share one
        # index token (e.g. SOL-USDC and SOL-SOL synthetic both have WSOL as index).
        # The open position dict always records which pool was actually used on-chain.
        authoritative_market_key = position_to_close.get("market")
        if authoritative_market_key:
            authoritative_market_key = to_checksum_address(authoritative_market_key)
            _existing_key = gmx_params.get("market_key") or ""
            if authoritative_market_key.lower() != _existing_key.lower():
                logger.warning(
                    "CLOSE: overriding market_key from on-chain position for %s: %s -> %s",
                    symbol,
                    _existing_key or "<unset>",
                    authoritative_market_key,
                )
        authoritative_collateral_symbol = position_to_close.get("collateral_token")
        if authoritative_collateral_symbol and authoritative_collateral_symbol != gmx_params.get("collateral_symbol"):
            logger.warning(
                "CLOSE: overriding collateral_symbol from on-chain position for %s: %s -> %s",
                symbol,
                gmx_params.get("collateral_symbol"),
                authoritative_collateral_symbol,
            )

        # Call close_position with the derived parameters.
        # Use the actual position direction from the on-chain position.
        # Pass market_key and index_token_address so that close_position()
        # bypasses OrderArgumentParser's _MARKETS_CACHE lookup — which returns
        # the deprecated pool for versioned markets like XAUT.v2.
        _close_collateral_symbol = authoritative_collateral_symbol or gmx_params["collateral_symbol"]

        # USDC-routed collateral (USDG): keep USDG as initialCollateralToken (it is
        # part of the position key) and swap the payout back to USDC. Decided from
        # the position's collateral ADDRESS so a mislabelled symbol cannot hide it.
        # minOutputAmount stays 0: GMX checks it as a USD floor on both the swap
        # and the swap-failure fallback, so a floor could block the close; with 0
        # a failed swap pays out USDG instead.
        _chain = self.config.get_chain() if getattr(self, "config", None) else None
        _close_route = get_usdc_route(_chain, position_to_close.get("collateral_token_address"))
        if _close_route is not None:
            if _close_collateral_symbol != _close_route.collateral_symbol:
                logger.warning(
                    "CLOSE: position collateral address %s is %s, overriding label %s",
                    position_to_close.get("collateral_token_address"),
                    _close_route.collateral_symbol,
                    _close_collateral_symbol,
                )
            _close_collateral_symbol = _close_route.collateral_symbol
            logger.info(
                "CLOSE: %s position collateral %s — payout swapped to %s via %s",
                symbol,
                _close_route.collateral_symbol,
                _close_route.pay_symbol,
                list(_close_route.swap_path),
            )

        close_kwargs: dict = dict(
            market_symbol=gmx_params["market_symbol"],
            collateral_symbol=_close_collateral_symbol,
            start_token_symbol=_close_collateral_symbol,
            is_long=position_to_close.get("is_long"),  # Use actual position direction
            size_delta_usd=size_delta_usd,
            initial_collateral_delta=initial_collateral_delta,
            slippage_percent=gmx_params.get("slippage_percent", self.default_slippage),
            execution_buffer=gmx_params.get("execution_buffer", self.execution_buffer),
            auto_cancel=gmx_params.get("auto_cancel", False),
        )
        if authoritative_market_key:
            close_kwargs["market_key"] = authoritative_market_key
        elif gmx_params.get("market_key"):
            close_kwargs["market_key"] = gmx_params["market_key"]
        if gmx_params.get("index_token_address"):
            close_kwargs["index_token_address"] = gmx_params["index_token_address"]
        # PnL-payout direction on close. Only added when the caller configured
        # one; DecreaseOrder.create_decrease_order() supplies its own default
        # (swap_pnl_token_to_collateral_token / should_unwrap_native_token=False)
        # otherwise.
        if "decrease_position_swap_type" in gmx_params:
            close_kwargs["decrease_position_swap_type"] = gmx_params["decrease_position_swap_type"]
        if "should_unwrap_native_token" in gmx_params:
            close_kwargs["should_unwrap_native_token"] = gmx_params["should_unwrap_native_token"]
        if _close_route is not None:
            close_kwargs["swap_path"] = list(_close_route.swap_path)
        return self.trader.close_position(**close_kwargs)

    def _find_position_for_close(
        self,
        positions: dict,
        market: dict,
        collateral_symbol: str,
        is_closing_long: bool,
    ) -> dict | None:
        """Pick the on-chain position a reduce-only order closes.

        1. A position in the market's own pool (by address). For a USDC-routed
           single-token pool any collateral matches (the pool has one); otherwise
           the collateral symbol must match too, as before.
        2. The legacy rule: same base symbol and collateral symbol. This also finds
           a leftover position in a pool that was replaced (e.g. an old ZEC [WBTC-USDC]
           position after ZEC/USDC:USDC moved to the USDG pool); the close then uses
           that position's own pool and collateral.

        Matching by address is needed because the position tiers name single-token
        pools differently (REST ``ZEC``, GraphQL/RPC ``ZEC2``).

        :param positions: ``GetOpenPositions.get_data()`` result.
        :param market: CCXT market entry being closed.
        :param collateral_symbol: Collateral symbol the caller expects.
        :param is_closing_long: True when closing a long.
        :return: Position dict or ``None``.
        """

        def _direction_ok(position: dict) -> bool:
            return bool(position.get("is_long")) if is_closing_long else not position.get("is_long")

        info = market.get("info", {})
        market_token = (info.get("market_token") or info.get("marketToken") or "").lower()
        routed = get_usdc_route_from_market(market) is not None
        if market_token:
            for position in positions.values():
                if (position.get("market") or "").lower() != market_token or not _direction_ok(position):
                    continue
                if routed or position.get("collateral_token", "") == collateral_symbol:
                    return position

        base_currency = market.get("base", "")
        for position in positions.values():
            if position.get("market_symbol", "") == base_currency and position.get("collateral_token", "") == collateral_symbol and _direction_ok(position):
                return position
        return None

    def _unified_symbol_for_position(self, position_data: dict) -> str:
        """CCXT symbol for an on-chain position, resolved by pool address first.

        Falls back to ``<market_symbol>/USDC:USDC``. Needed because the GraphQL/RPC
        position tiers name single-token pools ``ZEC2`` while the market is listed as
        ``ZEC/USDC:USDC`` once it is USDC-routed.
        """
        market_address = (position_data.get("market") or "").lower()
        if market_address and self.markets:
            for unified, market in self.markets.items():
                if (market.get("info", {}).get("market_token") or "").lower() == market_address:
                    return unified
        return f"{position_data.get('market_symbol', '')}/USDC:USDC"

    def create_order(
        self,
        symbol: str,
        type: str,
        side: str,
        amount: float,
        price: float | None = None,
        params: dict | None = None,
    ) -> dict:
        """Create and execute a GMX order.

        This method creates orders on GMX protocol with CCXT-compatible interface.
        Orders are automatically signed with the wallet provided during initialization
        and submitted to the Arbitrum blockchain.

        **Example Usage:**

        .. code-block:: python

            from eth_defi.hotwallet import HotWallet
            from eth_defi.gmx.ccxt import GMX
            from eth_defi.gmx.config import GMXConfig
            from web3 import Web3

            # Initialize with wallet
            web3 = Web3(Web3.HTTPProvider("https://arb1.arbitrum.io/rpc"))
            config = GMXConfig(web3=web3)
            wallet = HotWallet.from_private_key("0x...")
            gmx = GMX(config, wallet=wallet)

            # Approach 1: CCXT standard (amount in base currency)
            order = gmx.create_order(
                "ETH/USD",
                "market",
                "buy",
                0.5,  # 0.5 ETH
                params={
                    "leverage": 3.0,
                    "collateral_symbol": "USDC",
                },
            )

            # Approach 2: GMX extension (size_usd in USD)
            order = gmx.create_order(
                "ETH/USD",
                "market",
                "buy",
                0,  # Ignored when size_usd is provided
                params={
                    "size_usd": 1000,  # $1000 position
                    "leverage": 3.0,
                    "collateral_symbol": "USDC",
                },
            )

            print(f"Order created: {order['id']}")  # Transaction hash
            print(f"Status: {order['status']}")  # 'open' or 'failed'

        :param symbol: Market symbol (e.g., 'ETH/USD', 'BTC/USD')
        :type symbol: str
        :param type: Order type ('market' or 'limit')
        :type type: str
        :param side: Order side ('buy' for long, 'sell' for short)
        :type side: str
        :param amount: Order size in base currency contracts (e.g., ETH for ETH/USD). Use params['size_usd'] for USD-based sizing.
        :type amount: float
        :param price: Price for limit orders. For market orders, used to convert amount to USD if provided.
        :type price: float | None
        :param params: Additional parameters:
            - size_usd (float): GMX Extension - Order size in USD (alternative to amount parameter)
            - leverage (float): Leverage multiplier (default: 1.0)
            - collateral_symbol (str): Collateral token (default: 'USDC')
            - slippage_percent (float): Slippage tolerance (default: 0.003)
            - execution_buffer (float): Gas buffer multiplier (default: 2.2)
            - auto_cancel (bool): Auto-cancel if execution fails (default: False)
            - wait_for_execution (bool): Wait for keeper execution via Subsquid/EventEmitter (default: True).
              Set to False for fork tests where Subsquid won't have the order data.
        :type params: dict | None
        :return: CCXT-compatible order structure with transaction hash and status
        :rtype: dict
        :raises ValueError: If wallet not provided, parameters invalid, or market doesn't exist
        """
        if params is None:
            params = {}

        # Require wallet for order creation
        if not self.wallet:
            raise ValueError(
                "Wallet required for order creation. GMX is running in VIEW-ONLY mode. Provide 'privateKey' or 'wallet' in constructor parameters. Example: GMX({'rpcUrl': '...', 'privateKey': '0x...'})",
            )

        # Check if trading is paused due to consecutive failures
        if self._trading_paused:
            # Get current wallet balance for detailed error message
            try:
                eth_balance = self.web3.eth.get_balance(self.wallet.address)
                eth_balance_eth = eth_balance / 1e18
                # Estimate USD value (using $2000/ETH as approximation)
                eth_balance_usd = eth_balance_eth * 2000
                balance_str = f"{eth_balance_eth:.6f} ETH (${eth_balance_usd:.2f})"
            except Exception as e:
                balance_str = f"<failed to fetch: {e}>"

            # Get the last failed transaction hash if available
            last_tx_hash = getattr(self, "_last_failed_tx_hash", None)
            tx_link = f"TX: https://arbiscan.io/tx/{last_tx_hash}" if last_tx_hash else ""

            # Build detailed error message
            error_msg = f"🛑 GMX BOT PAUSED: {self._consecutive_failures} order failures detected.\n\n{self._trading_paused_reason}\n\nWallet balance: {balance_str}\n{tx_link}\n\nACTION REQUIRED: Increase executionBuffer in config (try 2.0x or higher), top up wallet if needed, then restart bot."
            logger.error(error_msg)
            # Raise InvalidOrder (not BaseError) so the freqtrade wrapper can lock the
            # offending pair and reset the global pause counter without stopping the bot.
            # The "PAIR_PAUSED:" prefix is detected in gmx_exchange.py to trigger pair lock.
            raise InvalidOrder(f"PAIR_PAUSED:{symbol}: {self._trading_paused_reason or 'consecutive tx reverts'}")

        # Nonce is managed by the HotWallet's internal counter:
        # - Initialised once via sync_nonce() at wallet creation (line ~406)
        # - Incremented locally by each sign_transaction_with_new_nonce() call
        # Do NOT re-sync from chain here — the RPC may return a stale count
        # (e.g. load-balanced nodes 1 block behind), causing "nonce too low".

        # Check gas balance before creating order (if gas monitoring enabled)
        gas_config = getattr(self, "_gas_monitor_config", None)
        monitor = self.gas_monitor
        if gas_config and gas_config.enabled and monitor:
            gas_check = monitor.check_gas_balance(self._gas_payer_address)
            if gas_check.status == "critical":
                monitor.log_gas_check_warning(gas_check)
                if gas_config.raise_on_critical:
                    raise GMXPreflightGasError(
                        gas_check.message,
                        GasRefusalProof(
                            version=1,
                            branch="ccxt_critical_raise",
                            phase="pre_sign_pre_submit",
                            chain_id=self.web3.eth.chain_id,
                            payer=self._gas_payer_address,
                            pair=symbol,
                            observed_at=datetime.now(timezone.utc),
                            signed=False,
                            broadcast=False,
                        ),
                    )
                # Return failed order dict instead of crashing.
                # Use a unique timestamp-based ID so that freqtrade can INSERT
                # multiple rejected orders for the same pair without hitting the
                # UNIQUE constraint on (ft_pair, order_id).  A Python None here
                # gets stringified to the literal "None" by SQLAlchemy, which
                # causes IntegrityError on the second rejection for the same pair.
                _rejected_id = f"gas_rejected_{symbol.replace('/', '_').replace(':', '_')}_{self.milliseconds()}"
                rejected = {
                    "id": _rejected_id,
                    "clientOrderId": None,
                    "datetime": self.iso8601(self.milliseconds()),
                    "timestamp": self.milliseconds(),
                    "lastTradeTimestamp": None,
                    "status": "rejected",
                    "symbol": symbol,
                    "type": type,
                    "side": side,
                    "price": price,
                    "amount": amount,
                    "filled": 0.0,
                    "remaining": amount,
                    "cost": 0.0,
                    "trades": [],
                    "fee": None,
                    "info": {
                        "error": "insufficient_gas",
                        "message": gas_check.message,
                        "gas_check": {
                            "balance_native": str(gas_check.native_balance),
                            "balance_usd": gas_check.balance_usd,
                            "critical_threshold_usd": gas_config.critical_threshold_usd,
                        },
                    },
                    "average": None,
                    "fees": [],
                }
                return GasRejectedOrder(
                    rejected,
                    GasRefusalProof(
                        version=1,
                        branch="ccxt_critical_return",
                        phase="pre_sign_pre_submit",
                        chain_id=self.web3.eth.chain_id,
                        payer=self._gas_payer_address,
                        pair=symbol,
                        observed_at=datetime.now(timezone.utc),
                        signed=False,
                        broadcast=False,
                        raw_result=rejected,
                    ),
                )
            elif gas_check.status == "warning":
                monitor.log_gas_check_warning(gas_check)

        # Clear warnings from any previous call before this order starts
        self._order_warnings.clear()

        logger.info("=" * 80)
        logger.info(
            "ORDER_TRACE: create_order() CALLED - symbol=%s, type=%s, side=%s, amount=%.8f",
            symbol,
            type,
            side,
            amount,
        )
        logger.info(
            "ORDER_TRACE:   params - reduceOnly=%s, leverage=%s, collateral_symbol=%s",
            params.get("reduceOnly", False) if params else False,
            params.get("leverage") if params else None,
            params.get("collateral_symbol") if params else None,
        )

        # Ensure markets are loaded and populated
        if not self.markets_loaded or not self.markets:
            self.load_markets()

        # Parse SL/TP parameters (CCXT standard)
        sl_entry, tp_entry = self._parse_sltp_params(params)

        # Check for standalone SL/TP order types
        if type in ["stop_loss", "take_profit"]:
            return self._create_standalone_sltp_order(
                symbol,
                type,
                side,
                amount,
                params,
            )

        # Bundled approach: SL/TP with position opening
        if sl_entry or tp_entry:
            return self._create_order_with_sltp(symbol, type, side, amount, price, params, sl_entry, tp_entry)

        # ============================================
        # NEW: Query GMX position BEFORE size calculation for closes
        # ============================================
        gmx_position = None
        reduceOnly = params.get("reduceOnly", False)

        if reduceOnly:
            try:
                # Parse symbol to get market details
                normalized_symbol = self._normalize_symbol(symbol)
                market = self.markets[normalized_symbol]
                base_currency = market["base"]

                # Determine position direction from side
                is_closing_long = side == "sell"  # sell = close LONG
                is_closing_short = side == "buy"  # buy = close SHORT

                # Extract collateral symbol
                collateral_symbol = params.get("collateral_symbol")
                if not collateral_symbol:
                    if "collateral_token" in params:
                        collateral_symbol = params["collateral_token"]
                    else:
                        # Default to quote currency (strip :USDC suffix if present)
                        collateral_symbol = market["quote"].replace(":USDC", "").replace(":USDT", "")

                # Query all positions for this wallet
                logger.info(
                    "CLOSE ORDER: Querying GMX for actual position (market=%s, collateral=%s, direction=%s)",
                    base_currency,
                    collateral_symbol,
                    "LONG" if is_closing_long else "SHORT",
                )

                positions_manager = GetOpenPositions(self.config)
                existing_positions = positions_manager.get_data(self.wallet.address)

                # Find matching position: pool address first, then market + collateral.
                gmx_position = self._find_position_for_close(
                    existing_positions,
                    market,
                    collateral_symbol,
                    is_closing_long,
                )

                if gmx_position:
                    logger.info(
                        "CLOSE ORDER: Found GMX position - size_usd=%.2f, collateral_usd=%.2f, tokens=%s",
                        gmx_position.get("position_size", 0),
                        gmx_position.get("initial_collateral_amount_usd", 0),
                        gmx_position.get("size_in_tokens", 0),
                    )
                else:
                    logger.warning("CLOSE ORDER: No GMX position found - may already be closed")

            except Exception as e:
                logger.error("Failed to query GMX position for close: %s", e)
                # Continue with calculated size as fallback
                gmx_position = None

        # ============================================
        # Convert CCXT params to GMX params
        # NOW PASSING gmx_position for accurate sizing
        # ============================================
        gmx_params = self._convert_ccxt_to_gmx_params(
            symbol=symbol,
            type=type,
            side=side,
            amount=amount,
            price=price,
            params=params,
            gmx_position=gmx_position,  # NEW: Pass actual position data
        )

        # Ensure token approval before creating order (opens only —
        # closing/decreasing withdraws collateral, no approval needed)
        if not reduceOnly:
            # Approve the token the order actually sends: the start token. It
            # differs from the collateral only for swap-routed opens (USDC sent,
            # USDG collateral), where approving the collateral would be wrong.
            self._ensure_token_approval(
                collateral_symbol=gmx_params.get("start_token_symbol") or gmx_params["collateral_symbol"],
                size_delta_usd=gmx_params["size_delta_usd"],
                leverage=gmx_params["leverage"],
            )

        # Note: reduceOnly already extracted earlier (before position query)

        # Log position size details (if gas monitoring enabled)
        if gas_config and gas_config.enabled:
            size_usd_raw = gmx_params.get("size_delta_usd", 0)
            # Convert raw 30-decimal int to human-readable float for logging
            size_usd = size_usd_raw / 10**30 if isinstance(size_usd_raw, int) and size_usd_raw > 10**20 else float(size_usd_raw)
            leverage = gmx_params.get("leverage", 1.0)
            collateral_usd = size_usd / leverage if leverage > 0 else 0
            collateral_symbol = gmx_params.get("collateral_symbol", "unknown")
            is_long = gmx_params.get("is_long", True)
            position_type = "LONG" if is_long else "SHORT"
            action = "Closing" if reduceOnly else "Opening"

            # Try to get raw token amount using oracle price
            collateral_tokens = None
            try:
                from statistics import median

                from eth_defi.gmx.contracts import get_token_address_normalized
                from eth_defi.gmx.core.oracle import OraclePrices

                chain = self.config.get_chain()
                collateral_address = get_token_address_normalized(chain, collateral_symbol)
                if collateral_address:
                    oracle = OraclePrices(chain)
                    price_data = oracle.get_price_for_token(collateral_address)
                    if price_data:
                        token_details = fetch_erc20_details(self.web3, collateral_address)
                        raw_price = median(
                            [
                                float(price_data["maxPriceFull"]),
                                float(price_data["minPriceFull"]),
                            ]
                        )
                        token_price_usd = raw_price / (10 ** (PRECISION - token_details.decimals))
                        if token_price_usd > 0:
                            collateral_tokens = collateral_usd / token_price_usd
            except Exception as e:
                logger.debug("Could not calculate raw token amount: %s", e)

            if collateral_tokens is not None:
                logger.info(
                    "%s %s position: size=$%.2f, collateral=$%.2f (%.6f %s), leverage=%.1fx",
                    action,
                    position_type,
                    size_usd,
                    collateral_usd,
                    collateral_tokens,
                    collateral_symbol,
                    leverage,
                )
            else:
                logger.info(
                    "%s %s position: size=$%.2f, collateral=$%.2f %s, leverage=%.1fx",
                    action,
                    position_type,
                    size_usd,
                    collateral_usd,
                    collateral_symbol,
                    leverage,
                )

        if not reduceOnly:
            # ============================================
            # OPENING POSITIONS (buy=LONG, sell=SHORT)
            # ============================================

            # Circuit breaker: refuse open orders for symbols with too many consecutive
            # keeper cancellations.  This prevents burning gas + keeper fees on orders
            # that are structurally rejected (e.g., low-liquidity markets, bad price feed).
            _open_key = f"open:{symbol}"
            _open_cb_entry = self._keeper_cancel_tracker.get(_open_key, {})
            _open_cooldown_until = _open_cb_entry.get("cooldown_until", 0.0)
            if time.monotonic() < _open_cooldown_until:
                _open_remaining = int(_open_cooldown_until - time.monotonic())
                _open_last_reason = _open_cb_entry.get("last_reason", "unknown")
                _open_count = _open_cb_entry.get("count", 0)
                raise InvalidOrder(f"OPEN_CIRCUIT_BREAKER: skipping open for {symbol} — {_open_count} consecutive keeper cancellations (last reason: {_open_last_reason}). Cooldown: {_open_remaining}s remaining. Call reset_keeper_cancel_count('{symbol}') to resume.")

            # Remove internal keys not consumed by GMXTrading / IncreaseOrder
            gmx_params.pop("_gmx_position", None)
            gmx_params.pop("_resolved_market_info", None)
            gmx_params.pop("_collateral_explicitly_set", None)

            # Apply the adapter's configured execution-fee buffer. Without this the
            # ``executionBuffer`` constructor parameter was silently dropped when
            # opening a position: ``_convert_ccxt_to_gmx_params()`` does not emit
            # ``execution_buffer``, so GMXTrading fell back to its own default and
            # the order could revert with ``InsufficientExecutionFee``. Closing
            # positions already does this (see ``close_kwargs`` below).
            gmx_params.setdefault("execution_buffer", self.execution_buffer)

            if type == "limit":
                # Limit order - triggers at specified price
                if price is None:
                    raise ValueError("Limit orders require a price parameter")
                order_result = self.trader.open_limit_position(
                    trigger_price=price,
                    **gmx_params,
                )
            else:
                # Market order - executes immediately
                order_result = self.trader.open_position(**gmx_params)

        else:
            # ============================================
            # CLOSING POSITIONS (sell=close LONG, buy=close SHORT)
            # ============================================
            # For closing positions, use on-chain position data from GetOpenPositions
            # to derive the correct decrease size and collateral delta.
            #
            # This mirrors the recommendation from the GMX SDK: always base the
            # decrease on the actual open position instead of the user-requested
            # amount to avoid "invalid decrease order size" reverts.

            # Circuit breaker: refuse close orders for symbols with too many consecutive
            # keeper cancellations to prevent burn loops (e.g., 436 retries in 17 hours).
            _cancel_entry = self._keeper_cancel_tracker.get(symbol, {})
            _cooldown_until = _cancel_entry.get("cooldown_until", 0.0)
            if time.monotonic() < _cooldown_until:
                _remaining = int(_cooldown_until - time.monotonic())
                _last_reason = _cancel_entry.get("last_reason", "unknown")
                _cancel_count = _cancel_entry.get("count", 0)
                raise InvalidOrder(f"CIRCUIT_BREAKER: skipping close for {symbol} — {_cancel_count} consecutive keeper cancellations (last reason: {_last_reason}). Cooldown: {_remaining}s remaining. Call reset_keeper_cancel_count('{symbol}') to resume.")

            # RACE CONDITION FIX: When stop-loss executes, it closes the position on-chain.
            # If Freqtrade's main loop then tries to close the same position (e.g., via ROI),
            # we need to handle this gracefully instead of raising an error.

            # Determine which type of position we're closing
            is_closing_long = side == "sell"  # sell = close LONG
            is_closing_short = side == "buy"  # buy = close SHORT

            normalized_symbol = self._normalize_symbol(symbol)
            market = self.markets[normalized_symbol]
            base_currency = market["base"]

            # Reuse position data from _convert_ccxt_to_gmx_params if available
            # (avoids a duplicate GetOpenPositions RPC call and race condition window)
            cached_position = gmx_params.get("_gmx_position")

            try:
                if cached_position:
                    position_to_close = cached_position
                    logger.debug("CLOSE: Reusing cached position data from _convert_ccxt_to_gmx_params")
                else:
                    # Fallback: query positions if not cached (shouldn't happen in normal flow)
                    positions_manager = GetOpenPositions(self.config)
                    existing_positions = positions_manager.get_data(self.wallet.address)

                    # Find the matching position: pool address first, then market + collateral.
                    position_to_close = self._find_position_for_close(
                        existing_positions,
                        market,
                        gmx_params["collateral_symbol"],
                        is_closing_long,
                    )

                if not position_to_close:
                    # Position not found - likely already closed (e.g., by stop-loss)
                    position_type = "long" if is_closing_long else "short"
                    logger.warning(
                        "No %s position found for %s with collateral %s — querying close data.",
                        position_type,
                        symbol,
                        gmx_params["collateral_symbol"],
                    )

                    market_address = market.get("info", {}).get("market_token", "")
                    close_info = self._fetch_position_close_info(
                        symbol=symbol,
                        market_address=market_address,
                        is_long=is_closing_long,
                        wallet_addr=self.wallet.address,
                    )

                    if close_info:
                        market_obj = self.markets.get(symbol)
                        exec_price = self._convert_price_to_usd(close_info["execution_price_raw"], market_obj)
                        fees_usd = close_info["fees_usd"]
                        order_key = close_info["order_key"]
                        order_type = close_info["order_type"]
                        timestamp = close_info["timestamp_ms"] or self.milliseconds()
                        order_id = f"closed_{order_key[-16:] if order_key else timestamp}"

                        logger.info(
                            "Position for %s closed by %s at %.6f — returning verified order id=%s",
                            symbol,
                            order_type,
                            exec_price or 0,
                            order_id,
                        )
                        verified_order = {
                            "id": order_id,
                            "clientOrderId": order_key or None,
                            "timestamp": timestamp,
                            "datetime": self.iso8601(timestamp),
                            "lastTradeTimestamp": timestamp,
                            "symbol": symbol,
                            "type": type,
                            "side": side,
                            "price": exec_price,
                            "amount": amount,
                            "cost": amount * exec_price if exec_price else 0,
                            "average": exec_price,
                            "filled": amount,
                            "remaining": 0.0,
                            "status": "closed",
                            "fee": {"cost": fees_usd, "currency": "USDC"},
                            "trades": [],
                            "info": {
                                "reason": order_type,
                                "order_key": order_key,
                                "pnl_usd": close_info.get("pnl_usd"),
                                "tx_hash": close_info.get("tx_hash"),
                                "block": close_info.get("block"),
                                "message": f"Position for {symbol} was closed by {order_type}",
                            },
                        }
                        self._orders[verified_order["id"]] = verified_order
                        return verified_order

                    # No close data found — fall back to mark-price synthetic order
                    logger.warning(
                        "No close event found for %s — returning synthetic order with mark price.",
                        symbol,
                    )
                    # Get current mark price for cost calculation
                    try:
                        ticker = self.fetch_ticker(symbol)
                        mark_price = ticker.get("last") or ticker.get("close")
                    except Exception as e:
                        logger.warning("Failed to fetch ticker for synthetic order price: %s", e)
                        mark_price = None

                    # Return a synthetic "closed" order to allow Freqtrade to reconcile state
                    timestamp = self.milliseconds()
                    synthetic_order = {
                        "id": f"already_closed_{timestamp}",
                        "clientOrderId": None,
                        "timestamp": timestamp,
                        "datetime": self.iso8601(timestamp),
                        "lastTradeTimestamp": timestamp,
                        "symbol": symbol,
                        "type": type,
                        "side": side,
                        "price": mark_price,  # Current mark price (approximation)
                        "amount": amount,
                        "cost": amount * mark_price if mark_price else 0,  # Cost in stake currency = amount * price
                        "average": mark_price,  # Average fill price (approximation)
                        "filled": amount,  # Mark as fully filled
                        "remaining": 0.0,
                        "status": "closed",  # Position already closed
                        "fee": {
                            "cost": 0.0,
                            "currency": "ETH",
                            "rate": None,
                        },  # No additional fee for this synthetic order
                        "trades": [],
                        "info": {
                            "reason": "position_already_closed",
                            "exit_reason": "sold_on_exchange",
                            "message": f"Position for {symbol} was already closed (likely by stop-loss)",
                            "requested_close_size_usd": gmx_params["size_delta_usd"],
                        },
                    }
                    # Add synthetic order to cache for consistency
                    self._orders[synthetic_order["id"]] = synthetic_order
                    logger.info(
                        "Position for %s already closed - returning synthetic order id=%s",
                        symbol,
                        synthetic_order["id"],
                    )
                    return synthetic_order

                # ============================================
                # NEW SIMPLIFIED LOGIC
                # Size already calculated correctly in _convert_ccxt_to_gmx_params
                # with exact GMX values - no clamping needed here
                # ============================================

                size_delta_usd = gmx_params["size_delta_usd"]

                # SAFETY CAP: For MarketDecrease, sizeDeltaUsd must NEVER exceed
                # the on-chain sizeInUsd, or GMX reverts with InvalidDecreaseOrderSize.
                # LimitDecrease/StopLossDecrease auto-cap, but MarketDecrease does not.
                # This mirrors the GMX SDK: values.sizeDeltaUsd = position.sizeInUsd
                position_size_raw = position_to_close.get("position_size_usd_raw", 0)
                if position_size_raw > 0 and is_raw_usd_amount(size_delta_usd):
                    size_delta_usd = cap_size_delta_to_position(
                        size_delta_usd,
                        position_size_raw,
                        label=symbol,
                    )

                # Human-readable float for logging and collateral math
                size_delta_usd_display = size_delta_usd / 10**30 if isinstance(size_delta_usd, int) and size_delta_usd > 10**20 else float(size_delta_usd)

                # Validation: Ensure size is positive
                if size_delta_usd <= 0:
                    raise ValueError(f"Invalid close size {size_delta_usd} for {symbol}. Position data: {position_to_close}")

                logger.info(
                    "CLOSE: Using size_delta_usd=%.2f from exact GMX position data (raw=%s, type=%s)",
                    size_delta_usd_display,
                    size_delta_usd,
                    size_delta_usd.__class__.__name__,
                )

                # Derive collateral delta proportionally from the original collateral.
                # Since size is now exact from GMX, this calculation is accurate.
                collateral_amount_usd = position_to_close.get("initial_collateral_amount_usd")
                if collateral_amount_usd is None:
                    # Fallback: approximate from leverage if USD value is missing
                    leverage = float(position_to_close.get("leverage", 1.0) or 1.0)
                    if leverage > 0:
                        collateral_amount_usd = size_delta_usd_display / leverage
                    else:
                        collateral_amount_usd = size_delta_usd_display

                # Pro-rata collateral for partial closes, full amount for full close
                # Use float for the fraction calculation (raw int / float would overflow)
                position_size_usd = position_to_close.get("position_size", size_delta_usd_display)
                close_fraction = min(1.0, size_delta_usd_display / position_size_usd) if position_size_usd > 0 else 1.0
                initial_collateral_delta = collateral_amount_usd * close_fraction

                # Safety floor – avoid tiny dust values
                if initial_collateral_delta <= 0:
                    initial_collateral_delta = collateral_amount_usd

                logger.info(
                    "CLOSE: size_delta=%.2f (%.1f%%), collateral_delta=%.2f (%.1f%%)",
                    size_delta_usd_display,
                    close_fraction * 100,
                    initial_collateral_delta,
                    close_fraction * 100,
                )

                # Delegate close_kwargs assembly + pool override to helper.
                # See _execute_close_with_position for bug context (SOL/USDC:USDC
                # pool disambiguation — on-chain position is source of truth).
                order_result = self._execute_close_with_position(
                    symbol=symbol,
                    type=type,
                    side=side,
                    gmx_params=gmx_params,
                    position_to_close=position_to_close,
                    size_delta_usd=size_delta_usd,
                    initial_collateral_delta=initial_collateral_delta,
                )

            except ValueError as e:
                # Check if this is a "position not found" error (our code above)
                # or some other ValueError that should be re-raised
                error_msg = str(e)
                if "No long position found" in error_msg or "position was already closed" in error_msg:
                    # The position was already closed before our market-sell arrived.
                    # Query Subsquid to find what actually closed it and return real data.
                    logger.warning(
                        "Position for %s not found on-chain — querying Subsquid for actual close event.",
                        symbol,
                    )

                    _market_info = self.markets.get(symbol, {}).get("info", {})
                    _market_address = _market_info.get("market_token", "")
                    _is_long = side == "sell"  # sell = close LONG (mirrors is_closing_long logic)

                    close_info = self._fetch_position_close_info(
                        symbol=symbol,
                        market_address=_market_address,
                        is_long=_is_long,
                        wallet_addr=self.wallet.address,
                    )

                    if close_info:
                        # execution_price_raw is in 10^(30-token_decimals) format —
                        # apply token-decimal-aware conversion via _convert_price_to_usd.
                        market_obj = self.markets.get(symbol)
                        exec_price = self._convert_price_to_usd(close_info["execution_price_raw"], market_obj)
                        fees_usd = close_info["fees_usd"]
                        order_key = close_info["order_key"]
                        order_type = close_info["order_type"]
                        timestamp = close_info["timestamp_ms"] or self.milliseconds()
                        order_id = f"subsquid_{order_key[-16:] if order_key else timestamp}"

                        logger.info(
                            "Position for %s closed by %s at %.6f — returning verified order id=%s",
                            symbol,
                            order_type,
                            exec_price or 0,
                            order_id,
                        )
                        verified_order = {
                            "id": order_id,
                            "clientOrderId": order_key or None,
                            "timestamp": timestamp,
                            "datetime": self.iso8601(timestamp),
                            "lastTradeTimestamp": timestamp,
                            "symbol": symbol,
                            "type": type,
                            "side": side,
                            "price": exec_price,
                            "amount": amount,
                            "cost": amount * exec_price if exec_price else 0,
                            "average": exec_price,
                            "filled": amount,
                            "remaining": 0.0,
                            "status": "closed",
                            "fee": {"cost": fees_usd, "currency": "USDC"},
                            "trades": [],
                            "info": {
                                "reason": order_type,
                                "order_key": order_key,
                                "pnl_usd": close_info.get("pnl_usd"),
                                "tx_hash": close_info.get("tx_hash"),
                                "block": close_info.get("block"),
                                "message": error_msg,
                            },
                        }
                        self._orders[verified_order["id"]] = verified_order
                        return verified_order

                    # Subsquid returned nothing — fall back to synthetic order with mark price.
                    logger.warning(
                        "Subsquid returned no close event for %s — falling back to synthetic order.",
                        symbol,
                    )
                    try:
                        ticker = self.fetch_ticker(symbol)
                        mark_price = ticker.get("last") or ticker.get("close")
                    except Exception as ticker_error:
                        logger.warning(
                            "Failed to fetch ticker for synthetic order price: %s",
                            ticker_error,
                        )
                        mark_price = None

                    timestamp = self.milliseconds()
                    synthetic_order = {
                        "id": f"already_closed_{timestamp}",
                        "clientOrderId": None,
                        "timestamp": timestamp,
                        "datetime": self.iso8601(timestamp),
                        "lastTradeTimestamp": timestamp,
                        "symbol": symbol,
                        "type": type,
                        "side": side,
                        "price": mark_price,
                        "amount": amount,
                        "cost": amount * mark_price if mark_price else 0,
                        "average": mark_price,
                        "filled": amount,
                        "remaining": 0.0,
                        "status": "closed",
                        "fee": {"cost": 0.0, "currency": "ETH", "rate": None},
                        "trades": [],
                        "info": {
                            "reason": "position_already_closed",
                            "exit_reason": "sold_on_exchange",
                            "message": error_msg,
                            "requested_close_size_usd": gmx_params.get("size_delta_usd"),
                        },
                    }
                    self._orders[synthetic_order["id"]] = synthetic_order
                    return synthetic_order
                else:
                    # Some other ValueError - re-raise it
                    raise

        # Gas estimation and logging (if gas monitoring enabled)
        gas_estimate = None
        native_price_usd = None
        # Skip gas estimation in Lagoon mode — eth_estimateGas replays the inner
        # GMX call from the asset manager address which doesn't hold collateral
        # tokens, so it always reverts with "ERC20: transfer amount exceeds balance".
        if gas_config and gas_config.enabled and monitor and not self._is_lagoon_mode:
            try:
                gas_estimate = monitor.estimate_transaction_gas(
                    tx=order_result.transaction,
                    from_addr=self._gas_simulation_address,
                )
                monitor.log_gas_estimate(gas_estimate, "GMX order")
                native_price_usd = gas_estimate.native_price_usd
            except Exception as e:
                logger.warning("Gas estimation failed: %s - using order gas_limit", e)
                # Accumulate for gmx_exchange.py to forward to Telegram (non-fatal)
                self._order_warnings.append(f"Gas estimation failed: {e}")

        # Sign transaction (remove nonce if present, wallet will manage it)
        transaction = dict(order_result.transaction)
        if "nonce" in transaction:
            del transaction["nonce"]

        # Use estimated gas if available, otherwise use order's gas_limit
        if gas_estimate:
            transaction["gas"] = gas_estimate.gas_limit

        signed_tx = self.wallet.sign_transaction_with_new_nonce(transaction)

        # Submit to blockchain (nonce errors auto-recovered by helper)
        tx_hash_bytes = self._send_signed_tx_with_nonce_recovery(transaction, signed_tx, "create_order")
        tx_hash = self.web3.to_hex(tx_hash_bytes)  # Use to_hex to include "0x" prefix

        # Wait for confirmation
        receipt = self.web3.eth.wait_for_transaction_receipt(tx_hash_bytes)

        # Log actual gas usage (if gas monitoring enabled)
        if gas_config and gas_config.enabled and monitor:
            try:
                monitor.log_gas_usage(
                    receipt=dict(receipt),
                    native_price_usd=native_price_usd,
                    operation="GMX order",
                    estimated_gas=gas_estimate.gas_limit if gas_estimate else None,
                )
            except Exception as e:
                logger.warning("Failed to log gas usage: %s", e)

        # logger.info(
        #     "ORDER_TRACE: Transaction submitted tx_hash=%s, status=%s",
        #     tx_hash,
        #     receipt.get("status"),
        # )

        # Check if transaction reverted on-chain
        if receipt.get("status") == 0:
            logger.error(
                "Order creation transaction REVERTED on-chain: tx_hash=%s, block=%s",
                tx_hash,
                receipt.get("blockNumber"),
            )

            # Try to get revert reason using transaction replay
            # If that fails, use gas usage patterns for diagnostics
            revert_reason = "Transaction reverted on-chain"

            # First attempt: decode GMX-specific custom errors (DisabledMarket, etc.)
            # These use 4-byte selectors that fetch_transaction_revert_reason() ignores.
            gmx_custom_error = self._try_decode_gmx_custom_error(tx_hash_bytes)
            if gmx_custom_error:
                revert_reason = gmx_custom_error
                logger.error("Transaction revert reason (GMX custom error): %s", revert_reason)

            try:
                if not gmx_custom_error:
                    revert_reason = fetch_transaction_revert_reason(
                        self.web3,
                        tx_hash_bytes,
                        unknown_error_message="<revert reason not available>",
                    )

                # Check if extraction failed - use gas diagnostics
                if "<revert reason not available>" in revert_reason:
                    logger.debug("Transaction replay could not extract revert reason, using gas diagnostics")

                    # Fetch transaction to get gas limit (already done below, but needed here for diagnostics)
                    try:
                        tx = self.web3.eth.get_transaction(tx_hash_bytes)
                        gas_limit = tx.get("gas", 0)
                    except Exception:
                        gas_limit = 0

                    gas_used = receipt.get("gasUsed", 0)

                    # Check for out of gas
                    if gas_limit > 0 and gas_used >= gas_limit:
                        revert_reason = f"Transaction ran out of gas (used {gas_used:,} / {gas_limit:,}). Increase gas limit or check for infinite loops."
                    # Check for low gas (used > 95% of limit)
                    elif gas_limit > 0 and (gas_used / gas_limit) > 0.95:
                        revert_reason = f"Transaction used {gas_used:,} of {gas_limit:,} gas ({gas_used * 100 // gas_limit}%). Likely insufficient gas."
                    # Check for very low gas usage (likely failed early)
                    elif gas_used < 50000:
                        revert_reason = f"Transaction failed early (used only {gas_used:,} gas). Likely invalid parameters or contract state."
                    else:
                        # Generic message with gas info
                        revert_reason = f"Transaction reverted (used {gas_used:,} of {gas_limit:,} gas). Revert reason could not be extracted."

                    logger.error(
                        "Could not extract revert reason via replay. Diagnostic: %s. Block: %s",
                        revert_reason,
                        receipt.get("blockNumber"),
                    )
                else:
                    # fetch_transaction_revert_reason succeeded
                    logger.error("Transaction revert reason: %s", revert_reason)

            except Exception as fetch_error:
                # fetch_transaction_revert_reason raised exception - use gas diagnostics
                logger.debug("Transaction replay failed: %s", fetch_error)

                # Fetch transaction to get gas limit
                try:
                    tx = self.web3.eth.get_transaction(tx_hash_bytes)
                    gas_limit = tx.get("gas", 0)
                except Exception:
                    gas_limit = 0

                gas_used = receipt.get("gasUsed", 0)

                if gas_limit > 0 and gas_used >= gas_limit:
                    revert_reason = f"Transaction ran out of gas (used {gas_used:,} / {gas_limit:,})."
                elif gas_limit > 0 and (gas_used / gas_limit) > 0.95:
                    revert_reason = f"Transaction likely ran out of gas (used {gas_used:,} of {gas_limit:,}, {gas_used * 100 // gas_limit}%)."
                elif gas_used < 50000:
                    revert_reason = f"Transaction failed early (used only {gas_used:,} gas). Likely invalid parameters."
                else:
                    revert_reason = f"Transaction reverted (gas: {gas_used:,} / {gas_limit:,}). Reason could not be extracted."

                logger.error("Transaction replay failed. Diagnostic: %s", revert_reason)

            # Increment consecutive failure counter
            self._consecutive_failures += 1
            # Store last failed tx hash for pause message
            self._last_failed_tx_hash = tx_hash

            # Get gas and balance info for detailed notification
            gas_used = receipt.get("gasUsed", 0)

            # Fetch transaction to get gas limit (receipts don't have gas limit, only gasUsed)
            try:
                tx = self.web3.eth.get_transaction(tx_hash_bytes)
                gas_limit = tx.get("gas", 0)
            except Exception as e:
                logger.warning("Could not fetch transaction for gas limit: %s", e)
                gas_limit = 0

            gas_left = gas_limit - gas_used if gas_limit > 0 else 0

            # Get current ETH balance
            try:
                eth_balance = self.web3.eth.get_balance(self.wallet.address)
                eth_balance_formatted = f"{eth_balance / 1e18:.6f} ETH (${eth_balance / 1e18 * 2000:.2f} @ $2000/ETH)"
            except Exception as e:
                eth_balance_formatted = f"<failed to fetch: {e}>"

            # Build error message for Freqtrade/Telegram notification
            # Use f-string to avoid % formatting issues with logging
            gas_pct = (gas_used * 100 / gas_limit) if gas_limit > 0 else 0
            separator = "=" * 80
            error_msg = f"\n{separator}\nCRITICAL: Order creation transaction REVERTED on-chain\n{separator}\nTransaction Hash: {tx_hash}\nBlock Number: {receipt.get('blockNumber')}\nRevert Reason: {revert_reason}\nGas Used: {gas_used:,} / {gas_limit:,} ({gas_pct:.1f}%)\nGas Left: {gas_left:,}\nWallet Balance: {eth_balance_formatted}\nConsecutive Failures: {self._consecutive_failures} / {self._max_consecutive_failures}\n{separator}"
            logger.error(error_msg)

            # Check if threshold reached - PAUSE TRADING
            if self._consecutive_failures >= self._max_consecutive_failures:
                self._trading_paused = True

                # Calculate gas cost in USD
                try:
                    eth_balance = self.web3.eth.get_balance(self.wallet.address)
                    eth_balance_eth = eth_balance / 1e18
                    eth_balance_usd = eth_balance_eth * 2000  # Estimate USD value
                    gas_cost_eth = (gas_used * 2) / 1e9  # Estimate at 2 gwei
                    gas_cost_usd = gas_cost_eth * 2000

                    # Build detailed pause reason with gas costs
                    if "out of gas" in revert_reason.lower() or gas_used >= gas_limit * 0.95:
                        self._trading_paused_reason = f"LOW GAS: {eth_balance_eth:.6f} ETH (${eth_balance_usd:.2f})! Last tx used {gas_used:,} / {gas_limit:,} gas (${gas_cost_usd:.2f}). Last failure: {revert_reason[:150]}"
                    else:
                        self._trading_paused_reason = f"Last tx: {gas_used:,} gas used (${gas_cost_usd:.2f}). Wallet: {eth_balance_eth:.6f} ETH (${eth_balance_usd:.2f}). Reason: {revert_reason[:150]}"
                except Exception as e:
                    # Fallback if gas calculation fails
                    self._trading_paused_reason = f"Reached {self._consecutive_failures} consecutive transaction failures. Last failure: {revert_reason[:200]}"

                # Critical alert for auto-pause
                pause_separator = "!" * 80
                pause_msg = f"\n{pause_separator}\nTRADING PAUSED - MANUAL INTERVENTION REQUIRED\n{pause_separator}\nReason: {self._consecutive_failures} consecutive transaction failures\n{self._trading_paused_reason}\nTo resume trading, call: gmx.reset_failure_counter()\n{pause_separator}"
                logger.error(pause_msg)

            # Raise InvalidOrder so freqtrade does NOT persist a broken order/exit_reason.
            # The auto-pause logic above already ran and set _trading_paused if needed.
            # Freqtrade catches this as DependencyException — bot loop continues.
            raise InvalidOrder(f"GMX order creation tx reverted for {symbol}: {revert_reason[:200]} (tx={tx_hash[:18]}...)")

        # Transaction succeeded - reset consecutive failure counter
        if self._consecutive_failures > 0:
            logger.info(
                "Transaction succeeded - resetting consecutive failure counter (was %d)",
                self._consecutive_failures,
            )
            self._consecutive_failures = 0

        # Extract order_key from OrderCreated or OrderExecuted event for tracking
        try:
            order_key = extract_order_key_from_receipt(self.web3, receipt)
            # logger.info(
            #     "ORDER_TRACE: Extracted order_key=%s from receipt",
            #     order_key.hex()[:16] if order_key else "none",
            # )
        except ValueError as e:
            logger.warning("Could not extract order_key from receipt: %s", e)
            order_key = None

        # Check if order was immediately executed (single-phase market order)
        # GMX market orders execute atomically - OrderExecuted is in same receipt
        immediate_execution = extract_order_execution_result(self.web3, receipt, order_key)
        if immediate_execution and immediate_execution.status == "executed":
            # logger.info(
            #     "ORDER_TRACE: Order was immediately executed in same tx (single-phase), execution_price=%s, size_delta_usd=%s",
            #     immediate_execution.execution_price,
            #     immediate_execution.size_delta_usd,
            # )
            # Order is already executed - return with status="closed"
            order = self._format_order(
                symbol=symbol,
                order_type=order_type,
                side=side,
                amount=amount,
                price=price,
                tx_hash=tx_hash,
                receipt=receipt,
                order_key=order_key,
            )
            order["status"] = "closed"
            order["filled"] = order["amount"]
            order["remaining"] = 0.0

            # Set execution price if available
            # Convert using token-specific decimals (30 - token_decimals)
            if immediate_execution.execution_price:
                market = self.markets[symbol]
                order["average"] = self._convert_price_to_usd(immediate_execution.execution_price, market)

            self._orders[order["id"]] = order
            return order

        # Check if we should wait for keeper execution
        # For fork tests, Subsquid won't have the order data, so skip waiting
        wait_for_execution = params.get("wait_for_execution", True) if params else True

        # Wait for keeper execution before returning
        # GMX uses two-phase execution: order creation → keeper execution
        # We must verify the keeper result to avoid reporting phantom trades
        if order_key and wait_for_execution:
            order_key_hex = "0x" + order_key.hex()
            trade_action = None
            execution_price = None
            execution_tx_hash = None

            # Try Subsquid first (fast indexed query)
            # logger.info(
            #     "ORDER_TRACE: Waiting for keeper execution via Subsquid (order_key=%s)...",
            #     order_key_hex[:18],
            # )

            try:
                subsquid = GMXSubsquidClient(chain=self.config.get_chain())
                trade_action = subsquid.get_trade_action_by_order_key(
                    order_key_hex,
                    timeout_seconds=30,
                    poll_interval=0.5,
                    account=self.wallet_address,
                )

                # Debug: Print full trade_action response
                # import json
                # print(f"DEBUG: trade_action response = {json.dumps(trade_action, indent=2, default=str)}")

                # if trade_action:
                # logger.debug(
                #     "ORDER_TRACE: Subsquid returned trade action: eventName=%s",
                #     trade_action.get("eventName"),
                # )

            except Exception as e:
                logger.debug(
                    "ORDER_TRACE: Subsquid query failed, falling back to EventEmitter logs: %s",
                    e,
                )

            # Fallback: Query EventEmitter logs directly if Subsquid failed
            if trade_action is None:
                logger.debug(
                    "ORDER_TRACE: Falling back to EventEmitter log search...",
                )

                addresses = get_contract_addresses(self.config.get_chain())
                event_emitter = addresses.eventemitter
                creation_block = receipt.get("blockNumber", 0)

                # Poll EventEmitter logs for up to 60 seconds using chunked scanning
                max_wait_seconds = 60
                poll_interval = 2
                start_time = time.time()

                while time.time() - start_time < max_wait_seconds:
                    try:
                        current_block = self.web3.eth.block_number

                        # Use chunked scanning to avoid RPC timeouts on large block ranges
                        trade_action = _scan_logs_chunked_for_trade_action(
                            self.web3,
                            event_emitter,
                            order_key,
                            order_key_hex,
                            creation_block,
                            current_block,
                        )

                        if trade_action:
                            logger.debug(
                                "ORDER_TRACE: Found %s event in EventEmitter logs",
                                trade_action.get("eventName"),
                            )
                            break

                    except Exception as e:
                        logger.debug("Error fetching EventEmitter logs: %s", e)

                    time.sleep(poll_interval)

            # Process the trade action result
            if trade_action is None:
                # Timeout - no execution event found
                logger.debug(
                    "ORDER_TRACE: Keeper execution timeout, order_key=%s",
                    order_key_hex[:18],
                )
                # Return with status "open" - let fetch_order() handle later
                order = self._parse_order_result_to_ccxt(
                    order_result,
                    symbol,
                    side,
                    type,
                    amount,
                    tx_hash,
                    receipt,
                    order_key=order_key,
                )
                return order

            # Check if order was cancelled or frozen
            event_name = trade_action.get("eventName", "")
            if event_name in ("OrderCancelled", "OrderFrozen"):
                # Try to decode reasonBytes for a precise GMX error name.
                # Subsquid provides "reasonBytes" as a hex string; blockchain fallback puts decoded text in "reason".
                raw_reason_bytes = trade_action.get("reasonBytes", "") or ""
                decoded_error = None
                if raw_reason_bytes:
                    try:
                        _reason_bytes = bytes.fromhex(raw_reason_bytes.replace("0x", ""))
                        decoded_error = decode_error_reason(_reason_bytes)
                    except Exception:
                        pass
                # If the legacy events.py registry only produced a bare
                # "Unknown error (selector: 0x...)" string, consult the
                # comprehensive GMX V2 selector registry in eth_defi.gmx.errors
                # to surface the human-readable error name + description.
                # Example uplift:
                #   "Unknown error (selector: 0x839c693e)"
                #     -> "InvalidCollateralTokenForMarket — The collateral
                #         token is not accepted by this market
                #         (selector: 0x839c693e)"
                if decoded_error and decoded_error.startswith("Unknown error (selector: 0x"):
                    _selector_hex = decoded_error.split("0x", 1)[1].rstrip(")")
                    _named = decode_gmx_revert_selector(_selector_hex)
                    if _named is not None:
                        _desc = f" — {_named.description}" if _named.description else ""
                        decoded_error = f"{_named.name}{_desc} (selector: {_named.selector})"
                error_reason = decoded_error or trade_action.get("reason") or f"Order {event_name.lower()}"
                logger.warning(
                    "ORDER_TRACE: create_order() - Order %s by keeper for %s - decoded=%s, raw_reason=%s, tx=%s, order_key=%s",
                    event_name,
                    symbol,
                    decoded_error,
                    trade_action.get("reason"),
                    tx_hash[:18],
                    order_key.hex()[:18] if order_key else "N/A",
                )

                # Circuit breaker: track consecutive keeper cancellations for both open
                # and close orders to prevent burning gas + keeper fees on doomed orders.
                # Close orders are keyed by symbol; open orders by "open:{symbol}".
                _cb_key = symbol if reduceOnly else f"open:{symbol}"
                _cb_order_type = "close" if reduceOnly else "open"
                _cb_entry = self._keeper_cancel_tracker.setdefault(_cb_key, {"count": 0, "cooldown_until": 0.0, "last_reason": ""})
                _cb_entry["count"] += 1
                _cb_entry["last_reason"] = error_reason
                if _cb_entry["count"] >= self._max_keeper_cancels:
                    _cb_entry["cooldown_until"] = time.monotonic() + self._keeper_cancel_cooldown_secs
                    logger.error(
                        "CIRCUIT_BREAKER: %d consecutive keeper cancellations for %s %s orders. Setting %ds cooldown. Last reason: %s",
                        _cb_entry["count"],
                        symbol,
                        _cb_order_type,
                        self._keeper_cancel_cooldown_secs,
                        error_reason,
                    )
                else:
                    logger.warning(
                        "CIRCUIT_BREAKER: keeper cancel %d/%d for %s %s. Reason: %s",
                        _cb_entry["count"],
                        self._max_keeper_cancels,
                        symbol,
                        _cb_order_type,
                        error_reason,
                    )

                # Raise InvalidOrder so freqtrade does NOT set exit_reason on the trade.
                # Freqtrade's exchange wrapper converts ccxt.InvalidOrder to
                # InvalidOrderException (subclass of DependencyException), which is
                # caught per-trade in exit_positions() — the bot loop continues.
                raise InvalidOrder(f"GMX order {event_name} by keeper for {symbol}: {error_reason} (tx={tx_hash[:18]}..., order_key={order_key.hex()[:18] if order_key else 'N/A'}...)")

            # Order executed successfully — reset keeper cancel counter for this symbol.
            # Reset keeper cancel counter for this symbol after a successful execution.
            _success_key = symbol if reduceOnly else f"open:{symbol}"
            _success_order_type = "close" if reduceOnly else "open"
            if _success_key in self._keeper_cancel_tracker:
                logger.info(
                    "CIRCUIT_BREAKER: resetting keeper cancel counter for %s after successful %s",
                    symbol,
                    _success_order_type,
                )
                self._keeper_cancel_tracker.pop(_success_key, None)

            # Parse the execution price from the indexer (30 decimals, converted
            # with token-specific decimals) or, when the indexer result has none,
            # from the keeper's execution receipt. The ``orderById`` fallback has
            # no ``executionPrice`` at all and serialises an absent one as "0",
            # which used to be reported as a fill of 0 or as the pre-trade mark
            # price — silently wrong for every caller that stored it.
            execution_tx_hash = trade_action.get("transaction", {}).get("hash")
            is_long = trade_action.get("isLong")
            execution_price, price_is_estimate, exec_result = self._resolve_execution_price(
                trade_action,
                symbol,
                getattr(order_result, "mark_price", None),
                order_key,
            )
            if price_is_estimate:
                logger.warning(
                    "ORDER_TRACE: create_order() - no execution price for %s (execution tx=%s); reporting mark price %s as an estimate",
                    symbol,
                    execution_tx_hash,
                    execution_price,
                )

            size_delta_usd = float(trade_action.get("sizeDeltaUsd", 0)) / 10**PRECISION if trade_action.get("sizeDeltaUsd") else 0.0

            logger.info(
                "ORDER_TRACE: create_order() - Order EXECUTED successfully - price=%s, size_usd=%s",
                execution_price or 0,
                size_delta_usd,
            )

            # Extract actual trading fee from trade_action (same logic as fetch_order blockchain path)
            fee_dict = self._extract_fee_from_trade_action(
                trade_action,
                symbol,
                size_delta_usd,
                is_long,
                execution_tx_hash,
                order_key,
                tx_hash[:16],
                exec_result=exec_result,
            )

            timestamp = self.milliseconds()
            # Compute the reportable filled/amount once so close-order responses
            # report the FT-requested amount on a full close (avoids the wei-level
            # gap between token-derived and requested amounts blowing Freqtrade's
            # isclose(filled, amount, abs_tol=1e-14) check → dust-residual retry).
            # See :func:`_resolve_close_order_filled_amount` for the full rationale.
            # For opens, `_gmx_position` is popped from gmx_params at line ~7333,
            # so the helper hits its `gmx_position is None` fallback and returns
            # `amount` unchanged — with one deliberate exception. An open sized in
            # USD ("Approach 2": `amount=0` plus `size_usd`) supplies no token
            # amount, so the helper's zero-amount guard reports the token-derived
            # value rather than echoing the caller's 0. That is the same reasoning
            # as on the close side: zero is not a truthful fill report for an order
            # that executed. Opens passing a token `amount` are unaffected.
            _reportable_amount = _resolve_close_order_filled_amount(
                requested_amount=(params.get("sub_trade_amt") if params else None) or amount,
                size_delta_usd=size_delta_usd,
                execution_price=execution_price,
                gmx_position=gmx_params.get("_gmx_position") if isinstance(gmx_params, dict) else None,
            )
            order = {
                "id": tx_hash,
                "clientOrderId": None,
                "timestamp": timestamp,
                "datetime": self.iso8601(timestamp),
                "lastTradeTimestamp": timestamp,
                "symbol": symbol,
                "type": type,
                "side": side,
                "price": execution_price,
                # On a full close (requested >= 99.5% × actual on-chain position) we
                # report the Freqtrade-requested amount so update_trade's
                # isclose(filled, amount) sees an exact match and marks the trade
                # closed. On a partial close we keep the post-execution token-derived
                # value (size_delta_usd / execution_price) so the Freqtrade wallet
                # view stays aligned with the on-chain position (avoids the
                # "Wallet shows X but trade has Y" warning).
                "amount": _reportable_amount,
                "cost": size_delta_usd if size_delta_usd else ((execution_price or 0) * amount if execution_price else None),
                "average": execution_price,
                "filled": _reportable_amount,
                "remaining": 0.0,
                "status": "closed",
                "fee": fee_dict,
                "trades": [],
                "info": {
                    "tx_hash": tx_hash,
                    "creation_receipt": receipt,
                    "execution_tx_hash": execution_tx_hash,
                    "order_key": order_key.hex(),
                    "execution_price": execution_price,
                    # True when no fill price could be read and the pre-trade
                    # mark price stands in for it — not a real execution price.
                    "price_is_estimate": price_is_estimate,
                    "execution_fee": order_result.execution_fee,
                    "execution_fee_eth": order_result.execution_fee / 1e18,
                    "is_long": is_long,
                    "event_name": event_name,
                    "pnl_usd": float(trade_action.get("pnlUsd", 0)) / 10**PRECISION if trade_action.get("pnlUsd") else None,
                    "size_delta_usd": size_delta_usd,
                    "price_impact_usd": float(trade_action.get("priceImpactUsd", 0)) / 10**PRECISION if trade_action.get("priceImpactUsd") else None,
                },
            }

            # Store in cache
            self._orders[tx_hash] = order

            logger.info(
                "ORDER_TRACE: create_order() RETURNING - order_id=%s, status=%s, filled=%.8f, remaining=%.8f | trading_fee=$%.6f %s (rate=%.4f%%)",
                order.get("id")[:16] if order.get("id") else "None",
                order.get("status"),
                order.get("filled", 0),
                order.get("remaining", 0),
                fee_dict.get("cost", 0),
                fee_dict.get("currency", "USDC"),
                fee_dict.get("rate", 0) * 100,
            )
            logger.info("=" * 80)

            return order

        # No order_key - fall back to legacy behaviour (return "open" status)
        order = self._parse_order_result_to_ccxt(
            order_result,
            symbol,
            side,
            type,
            amount,
            tx_hash,
            receipt,
            order_key=order_key,
        )

        logger.info(
            "ORDER_TRACE: create_order() RETURNING - order_id=%s, status=%s, filled=%.8f, remaining=%.8f, order_key=%s",
            order.get("id")[:16] if order.get("id") else "None",
            order.get("status"),
            order.get("filled", 0),
            order.get("remaining", 0),
            order.get("info", {}).get("order_key", "unknown")[:16] if order.get("info", {}).get("order_key") else "unknown",
        )
        logger.info("=" * 80)

        return order

    def create_market_buy_order(
        self,
        symbol: str,
        amount: float,
        params: dict | None = None,
    ) -> dict:
        """Create a market buy order (long position).

        Convenience wrapper around create_order() for market buy orders.

        :param symbol: Market symbol (e.g., 'ETH/USD')
        :type symbol: str
        :param amount: Order size in base currency contracts (e.g., ETH for ETH/USD). Use params['size_usd'] for USD-based sizing.
        :type amount: float
        :param params: Additional parameters (see create_order). Use 'size_usd' for direct USD sizing.
        :type params: dict | None
        :return: CCXT-compatible order structure
        :rtype: dict
        """
        return self.create_order(
            symbol,
            "market",
            "buy",
            amount,
            None,
            params,
        )

    def create_market_sell_order(
        self,
        symbol: str,
        amount: float,
        params: dict | None = None,
    ) -> dict:
        """Create a market sell order (close long position).

        Convenience wrapper around create_order() for market sell orders.

        :param symbol: Market symbol (e.g., 'ETH/USD')
        :type symbol: str
        :param amount: Order size in base currency contracts (e.g., ETH for ETH/USD). Use params['size_usd'] for USD-based sizing.
        :type amount: float
        :param params: Additional parameters (see create_order). Use 'size_usd' for direct USD sizing.
        :type params: dict | None
        :return: CCXT-compatible order structure
        :rtype: dict
        """
        return self.create_order(
            symbol,
            "market",
            "sell",
            amount,
            None,
            params,
        )

    def create_limit_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
        params: dict | None = None,
    ) -> dict:
        """Create a limit order that triggers at specified price.

        Creates a GMX LIMIT_INCREASE order that remains pending until the market
        price reaches the trigger price. Unlike market orders which execute
        immediately, limit orders allow you to enter positions at specific price levels.

        **Example:**

        .. code-block:: python

            # Limit long order - buy ETH if price drops to $3000
            order = gmx.create_limit_order(
                "ETH/USD",
                "buy",
                0,  # Ignored when size_usd is provided
                3000.0,  # Trigger price
                params={
                    "size_usd": 1000,
                    "leverage": 2.5,
                    "collateral_symbol": "ETH",
                },
            )

            # Limit short order - short ETH if price rises to $4000
            order = gmx.create_limit_order(
                "ETH/USD",
                "sell",
                0,
                4000.0,
                params={
                    "size_usd": 1000,
                    "leverage": 2.0,
                    "collateral_symbol": "USDC",
                },
            )

        :param symbol: Market symbol (e.g., 'ETH/USD')
        :type symbol: str
        :param side: Order side ('buy' for long, 'sell' for short)
        :type side: str
        :param amount: Order size in base currency (or 0 if using size_usd in params)
        :type amount: float
        :param price: Trigger price at which the order executes (USD)
        :type price: float
        :param params: Additional parameters (see create_order)
        :type params: dict | None
        :return: CCXT-compatible order structure with transaction hash
        :rtype: dict
        """
        return self.create_order(symbol, "limit", side, amount, price, params)

    # Unsupported methods (GMX protocol limitations)

    def clear_order_cache(self):
        """Clear the in-memory order cache.

        Call this when switching strategies or starting a fresh session
        to avoid stale order data from previous runs.
        """
        self._orders = {}
        logger.info("Cleared order cache")

    def _patch_cached_order_key(self, order_id: str, order_key_hex: str) -> None:
        """Patch a recovered GMX order key into all cached aliases for an order.

        Called by the freqtrade wrapper when the no-key reconciler recovers
        the real ``order_key`` from a live GMX pending order or a historical
        Subsquid / EventEmitter record.  Patching the cache in place lets
        the next ``fetch_order`` cycle hit the normal order-key-aware path
        (``exchange.py`` lines 8593+ — DataStore + verification) instead of
        re-triggering the no-key fallback.

        Orders are inserted into ``self._orders`` under both their bare
        (``"{hash}"``) and ``0x``-prefixed (``"0x{hash}"``) form by various
        creation paths and by the cache-key resolver at
        ``fetch_order`` line 8542.  The patch must update whichever alias(es)
        the order is currently under so a subsequent lookup via either form
        sees the recovered key.

        :param order_id:
            The order id that the wrapper is reconciling.  Either form
            (``"0x..."`` or bare) is accepted; both aliases are checked.
        :param order_key_hex:
            Recovered GMX order key as a ``0x``-prefixed hex string.
        """
        bare = order_id.removeprefix("0x")
        aliases = {order_id, bare, f"0x{bare}"}
        for alias in aliases:
            cached = self._orders.get(alias)
            if not cached:
                continue
            cached.setdefault("info", {})["order_key"] = order_key_hex

    def reset_failure_counter(self):
        """Reset consecutive failure counter and resume trading.

        Call this method manually after investigating and resolving the cause
        of consecutive transaction failures. This will:

        - Reset the consecutive failure counter to 0
        - Resume trading if it was paused
        - Clear the pause reason

        :Example:

            .. code-block:: python

                # After fixing gas issues or other problems
                gmx.reset_failure_counter()

                # Trading will resume on next create_order() call

        .. warning::
            Only call this after investigating and resolving the root cause
            of the failures. Resetting without fixing the underlying issue
            may lead to more wasted gas.
        """
        was_paused = self._trading_paused
        failure_count = self._consecutive_failures

        self._consecutive_failures = 0
        self._trading_paused = False
        self._trading_paused_reason = None

        if was_paused:
            logger.info(
                "Trading RESUMED - failure counter reset (was %d failures, trading was paused)",
                failure_count,
            )
        else:
            logger.info(
                "Failure counter reset (was %d failures, trading was not paused)",
                failure_count,
            )

    def _send_signed_tx_with_nonce_recovery(
        self,
        transaction: dict,
        signed_tx,
        context: str = "transaction",
    ) -> bytes:
        """Send a signed transaction, recovering from nonce-sync errors with one retry.

        :param transaction:
            Transaction dict as returned by the order builder, already passed through
            :meth:`~eth_defi.hotwallet.HotWallet.sign_transaction_with_new_nonce` by the
            caller.  The helper never mutates the caller's dict — the retry path works
            on an internal copy.
        :param signed_tx:
            The already-signed transaction returned by
            ``wallet.sign_transaction_with_new_nonce()``.
        :param context:
            Short description used only for the warning log message (e.g. ``"cancel_order"``).
        :return:
            Raw transaction hash bytes from the RPC.
        :raises Web3RPCError:
            Re-raised for any error that is not a nonce mismatch.
        """
        try:
            return self.web3.eth.send_raw_transaction(signed_tx.rawTransaction)
        except Web3RPCError as e:
            err = str(e).lower()
            if "nonce too high" in err:
                # Wallet counter got ahead of the chain (tx was built but never sent).
                on_chain_nonce = self.web3.eth.get_transaction_count(self.wallet.address)
                logger.warning(
                    "Nonce too high in %s (signed %d, chain at %d) – resyncing and retrying",
                    context,
                    signed_tx.nonce,
                    on_chain_nonce,
                )
                # Direct assignment bypasses sync_nonce()'s stale-read guard —
                # the RPC error confirms the on-chain state is authoritative.
                self.wallet.current_nonce = on_chain_nonce
            elif "nonce too low" in err:
                # Wallet counter behind the chain (external tx mined, or mempool race).
                # Use "pending" to account for already-queued transactions.
                on_chain_nonce = self.web3.eth.get_transaction_count(self.wallet.address, "pending")
                logger.warning(
                    "Nonce too low in %s (signed %d, chain pending at %d) – resyncing and retrying",
                    context,
                    signed_tx.nonce,
                    on_chain_nonce,
                )
                # Direct assignment bypasses sync_nonce()'s stale-read guard —
                # the RPC error confirms the on-chain state is authoritative.
                self.wallet.current_nonce = on_chain_nonce
            else:
                raise

            # Re-sign with the corrected nonce and retry once.
            # Use a shallow copy so the caller's dict is never mutated.
            retry_tx = {k: v for k, v in transaction.items() if k != "nonce"}
            signed_tx = self.wallet.sign_transaction_with_new_nonce(retry_tx)
            try:
                return self.web3.eth.send_raw_transaction(signed_tx.rawTransaction)
            except Web3RPCError as retry_err:
                raise Web3RPCError(f"Nonce recovery retry failed in {context} (original error: {err!r}): {retry_err}") from retry_err

    def reset_keeper_cancel_count(self, symbol: str | None = None) -> None:
        """Reset keeper cancellation counter and cooldown for a symbol or all symbols.

        Call this after investigating why close orders are being cancelled, or
        when you want the bot to retry a pair that is currently in cooldown.

        :param symbol:
            Symbol to reset (e.g. ``"ONDO/USDC:USDC"``), or ``None`` to reset all symbols.

        :Example:

            .. code-block:: python

                # Reset one symbol after fixing slippage settings
                gmx.reset_keeper_cancel_count("ONDO/USDC:USDC")

                # Reset everything
                gmx.reset_keeper_cancel_count()

        .. warning::
            Only call this after investigating and resolving the root cause
            of the cancellations. Resetting without fixing the underlying issue
            will simply re-enter the retry loop.
        """
        if symbol is None:
            count = len(self._keeper_cancel_tracker)
            self._keeper_cancel_tracker.clear()
            logger.info("CIRCUIT_BREAKER: reset all keeper cancel counters (%d symbols)", count)
        else:
            self._keeper_cancel_tracker.pop(symbol, None)
            logger.info("CIRCUIT_BREAKER: reset keeper cancel counter for %s", symbol)

    def cancel_order(
        self,
        id: str,
        symbol: str | None = None,
        params: dict | None = None,
    ) -> dict:
        """Cancel a pending limit order (stop loss, take profit, or limit increase).

        Only pending limit orders stored in the GMX DataStore can be cancelled.
        Market orders execute immediately via keepers and are not cancellable.

        :param id:
            Order key as a hex string (``"0x..."`` or bare hex). Obtained from
            :func:`~eth_defi.gmx.order.pending_orders.fetch_pending_orders` or
            from a previous SL/TP order creation response.
        :param symbol:
            Symbol (not used, included for CCXT compatibility).
        :param params:
            Additional parameters (not used).
        :return:
            CCXT-compatible order dict with ``status="cancelled"``.
        :raises ValueError:
            If wallet not configured.
        :raises OrderNotFound:
            If the order key does not exist in the DataStore.
        :raises ExchangeError:
            If the cancel transaction reverts on-chain.
        """
        if not self.wallet:
            raise ValueError(
                "Wallet required for order cancellation. Provide 'privateKey' or 'wallet' in constructor parameters.",
            )

        id, order_key = resolve_order_id(self._orders, id, "cancel_order")

        chain = self.config.get_chain()

        # Verify the order exists in the DataStore
        if not is_order_pending(self.web3, order_key, chain):
            raise OrderNotFound(
                f"{self.id} order {id} not found in DataStore (may have already been executed or cancelled).",
            )

        logger.info(
            "Cancelling limit order %s with execution_buffer=%.1fx",
            id[:18],
            self.execution_buffer,
        )

        # Build unsigned cancel transaction
        canceller = CancelOrder(self.config)
        result = canceller.cancel_order(order_key, execution_buffer=self.execution_buffer)

        # Sign (wallet manages nonce internally)
        transaction = dict(result.transaction)
        if "nonce" in transaction:
            del transaction["nonce"]

        signed_tx = self.wallet.sign_transaction_with_new_nonce(transaction)

        # Submit and wait for on-chain confirmation (nonce errors auto-recovered)
        tx_hash_bytes = self._send_signed_tx_with_nonce_recovery(transaction, signed_tx, "cancel_order")
        tx_hash = self.web3.to_hex(tx_hash_bytes)
        receipt = self.web3.eth.wait_for_transaction_receipt(tx_hash_bytes)

        if receipt.get("status") == 0:
            raise ExchangeError(
                f"{self.id} cancel_order() transaction reverted on-chain: {tx_hash}",
            )

        logger.info("Order %s cancelled successfully: tx_hash=%s", id[:18], tx_hash)

        return build_cancel_order_response(
            order_id=id,
            symbol=symbol,
            tx_hash=tx_hash,
            block_number=receipt.get("blockNumber"),
            timestamp_ms=self.milliseconds(),
            iso8601_fn=self.iso8601,
        )

    def cancel_orders(
        self,
        ids: list[str],
        symbol: str | None = None,
        params: dict | None = None,
    ) -> list[dict]:
        """Cancel multiple pending limit orders in a single batch transaction.

        Batches all ``cancelOrder`` calls into one ``multicall`` via
        :class:`~eth_defi.gmx.order.cancel_order.CancelOrder`, which is more
        gas-efficient than calling :meth:`cancel_order` in a loop.  The same
        ``execution_buffer`` applied to individual cancels is used here.

        :param ids:
            List of order keys as hex strings (``"0x..."`` or bare hex).
            Each may be a tx_hash (resolved to order_key via the orders
            cache) or a raw DataStore order_key.
        :param symbol:
            Symbol (not used, included for CCXT compatibility).
        :param params:
            Additional parameters (not used).
        :return:
            List of CCXT-compatible order dicts with ``status="cancelled"``,
            one per cancelled order.  All entries share the same ``tx_hash``
            (single batch transaction on-chain).
        :raises ValueError:
            If *ids* is empty or wallet not configured.
        :raises OrderNotFound:
            If any order key does not exist in the DataStore.
        :raises ExchangeError:
            If the batch cancel transaction reverts on-chain.

        .. note::
            Each order key is validated via a separate ``is_order_pending()`` RPC
            call before the batch transaction is built (O(N) sequential reads).
            For large batches this can add noticeable latency.
        """
        if not ids:
            raise ValueError("ids must not be empty")

        if not self.wallet:
            raise ValueError(
                "Wallet required for order cancellation. Provide 'privateKey' or 'wallet' in constructor parameters.",
            )

        order_keys: list[bytes] = []
        resolved_ids: list[str] = []
        # Resolve once — chain never changes between iterations.
        chain = self.config.get_chain()

        for raw_id in ids:
            raw_id, order_key = resolve_order_id(self._orders, raw_id, "cancel_orders")
            if not is_order_pending(self.web3, order_key, chain):
                raise OrderNotFound(
                    f"{self.id} order {raw_id} not found in DataStore (may have already been executed or cancelled).",
                )
            order_keys.append(order_key)
            resolved_ids.append(raw_id)

        logger.info(
            "Cancelling %d orders in batch with execution_buffer=%.1fx",
            len(order_keys),
            self.execution_buffer,
        )

        canceller = CancelOrder(self.config)
        result = canceller.cancel_orders(order_keys, execution_buffer=self.execution_buffer)

        transaction = dict(result.transaction)
        if "nonce" in transaction:
            del transaction["nonce"]

        signed_tx = self.wallet.sign_transaction_with_new_nonce(transaction)

        # Submit and wait for on-chain confirmation (nonce errors auto-recovered)
        tx_hash_bytes = self._send_signed_tx_with_nonce_recovery(transaction, signed_tx, "cancel_orders")
        tx_hash = self.web3.to_hex(tx_hash_bytes)
        receipt = self.web3.eth.wait_for_transaction_receipt(tx_hash_bytes)

        if receipt.get("status") == 0:
            raise ExchangeError(
                f"{self.id} cancel_orders() transaction reverted on-chain: {tx_hash}",
            )

        logger.info(
            "%d orders cancelled in batch: tx_hash=%s",
            len(order_keys),
            tx_hash,
        )

        timestamp = self.milliseconds()
        block_number = receipt.get("blockNumber")
        return [
            build_cancel_order_response(
                order_id=resolved_id,
                symbol=symbol,
                tx_hash=tx_hash,
                block_number=block_number,
                timestamp_ms=timestamp,
                iso8601_fn=self.iso8601,
            )
            for resolved_id in resolved_ids
        ]

    # ------------------------------------------------------------------
    # Tiered order resolution helpers
    # ------------------------------------------------------------------

    def _map_market_to_symbol(self, market_address: str) -> str | None:
        """Return the CCXT symbol for a GMX market-token address, or ``None``.

        Looks up ``market_address`` in ``self.markets`` using the ``market_token``
        field stored in each market's ``info`` dict.

        :param market_address: GMX market-token contract address (any case).
        :returns: CCXT symbol string (e.g. ``"APE/USDC:USDC"``) or ``None``.
        """
        if not market_address or not self.markets:
            return None
        market_lower = market_address.lower()
        for sym, mkt in self.markets.items():
            info = mkt.get("info", {})
            token = info.get("market_token") or info.get("marketToken") or ""
            if token.lower() == market_lower:
                return sym
        return None

    def _resolve_order_from_sources(
        self,
        order_key_hex: str,
        symbol: str | None,
        receipt: dict | None,
        tx: dict | None,
    ) -> dict | None:
        """Resolve order state from authoritative sources after a cache miss.

        Tier ladder (A → B → C → D → None) — reordered 2026-05-14 per
        operator directive to put Subsquid last after it produced 818×404 +
        818×400 errors on 2026-05-14 logs, blinding the resolver to
        BONK / SHIB fills:

        A. GMX REST API v2 ``/orders`` + ``/positions`` — returns live status
           directly from the GMX team's hosted API.  Lowest latency among
           sources that don't require Subsquid indexing.
        B. On-chain ``SyntheticsReader.getAccountOrders/Positions`` —
           authoritative.  Slower than REST (RPC round-trips) but never
           depends on third-party indexing.
        C. EventEmitter log scan — slow but comprehensive when the order
           creation receipt is available.
        D. Subsquid ``tradeActions`` — last-resort fallback.  Useful for
           historical resolution but flaky for live order confirmation,
           hence the demotion.

        Returns a CCXT-shaped order dict, or ``None`` if all tiers are
        exhausted.  ``None`` means the caller should build a
        synthetic-from-receipt fallback.

        :param order_key_hex: GMX ``orderKey`` as ``0x``-prefixed hex string.
        :param symbol: CCXT-style pair (e.g. ``"APE/USDC:USDC"``), may be ``None``.
        :param receipt: Raw tx receipt dict (used only by EventEmitter tier).
        :param tx: Raw tx dict (used only by EventEmitter tier).
        :returns: CCXT order dict or ``None``.
        """
        #: Structured error context for the final WARNING when every tier
        #: misses.  Populated as each tier reports its failure mode so the
        #: emitted log includes the actual cause per source, not just
        #: "everything failed".
        tier_errors: dict[str, str] = {}

        # Tier A — GMX REST API v2
        if self.wallet_address:
            try:
                gmx_api = GMXAPI(chain=self.config.get_chain())
                rest_orders = gmx_api.get_orders(self.wallet_address) or []
                for rest_order in rest_orders:
                    key = rest_order.get("key") or rest_order.get("orderKey", "")
                    if key.lower() == order_key_hex.lower():
                        logger.debug(
                            "_resolve_order_from_sources(%s): resolved via REST v2 orders (Tier A)",
                            order_key_hex[:10],
                        )
                        return self._build_order_from_rest_order(rest_order, symbol)
                rest_positions = gmx_api.get_positions(self.wallet_address) or []
                for pos in rest_positions:
                    pos_symbol = self._map_market_to_symbol(pos.get("market", ""))
                    if pos_symbol == symbol:
                        logger.debug(
                            "_resolve_order_from_sources(%s): inferred executed via REST v2 position (Tier A)",
                            order_key_hex[:10],
                        )
                        return self._build_order_from_rest_position(pos, order_key_hex, symbol)
                tier_errors["A_rest"] = "no match in /orders or /positions"
            except Exception as exc:
                tier_errors["A_rest"] = str(exc)
                logger.debug(
                    "_resolve_order_from_sources(%s): REST v2 Tier A failed: %s",
                    order_key_hex[:10],
                    exc,
                )
        else:
            tier_errors["A_rest"] = "no wallet_address configured"

        # Tier B — On-chain SyntheticsReader
        if self.wallet_address:
            try:
                chain = self.config.get_chain()
                contract_addresses = get_contract_addresses(chain)
                reader = get_reader_contract(self.web3, chain)
                datastore_addr = contract_addresses.datastore
                raw_orders = reader.functions.getAccountOrders(datastore_addr, self.wallet_address, 0, 100).call()
                named_orders = reader_named_output(raw_orders, "getAccountOrders")
                for raw_order, named_order in zip(raw_orders, named_orders):
                    key_bytes = named_order["orderKey"]
                    if key_bytes and ("0x" + key_bytes.hex()) == order_key_hex.lower():
                        logger.debug(
                            "_resolve_order_from_sources(%s): resolved via Reader orders (Tier B)",
                            order_key_hex[:10],
                        )
                        _ts_ms = _block_timestamp_ms(self.web3, self.web3.eth.block_number)
                        return self._build_open_order_from_reader(raw_order, order_key_hex, symbol, _ts_ms)
                raw_positions = reader.functions.getAccountPositions(datastore_addr, self.wallet_address, 0, 100).call()
                matching_pos = self._find_matching_reader_position(raw_positions, symbol)
                _ts_ms = _block_timestamp_ms(self.web3, tx.get("blockNumber") if tx else None)
                if matching_pos is not None:
                    logger.debug(
                        "_resolve_order_from_sources(%s): order not in DataStore but position exists — closed (Tier B)",
                        order_key_hex[:10],
                    )
                    return self._build_closed_order_no_fill(order_key_hex, symbol, _ts_ms)
                else:
                    logger.debug(
                        "_resolve_order_from_sources(%s): order not in DataStore, no position — cancelled (Tier B)",
                        order_key_hex[:10],
                    )
                    return self._build_cancelled_order(order_key_hex, symbol, _ts_ms)
            except Exception as exc:
                tier_errors["B_reader"] = str(exc)
                logger.debug(
                    "_resolve_order_from_sources(%s): Reader Tier B failed: %s",
                    order_key_hex[:10],
                    exc,
                )
        else:
            tier_errors["B_reader"] = "no wallet_address configured"

        # Tier C — EventEmitter log scan
        if receipt is not None:
            try:
                chain = self.config.get_chain()
                addresses = get_contract_addresses(chain)
                event_emitter = addresses.eventemitter
                creation_block = receipt.get("blockNumber", 0)
                current_block = self.web3.eth.block_number
                order_key_bytes = bytes.fromhex(order_key_hex.lstrip("0x"))
                trade_action = _scan_logs_chunked_for_trade_action(
                    self.web3,
                    event_emitter,
                    order_key_bytes,
                    order_key_hex,
                    creation_block,
                    current_block,
                )
                if trade_action is not None:
                    logger.debug(
                        "_resolve_order_from_sources(%s): resolved via EventEmitter scan (Tier C)",
                        order_key_hex[:10],
                    )
                    return self._build_order_from_trade_action(trade_action, symbol)
                tier_errors["C_eventemitter"] = "no matching trade_action in scanned range"
            except Exception as exc:
                tier_errors["C_eventemitter"] = str(exc)
                logger.debug(
                    "_resolve_order_from_sources(%s): EventEmitter Tier C failed: %s",
                    order_key_hex[:10],
                    exc,
                )
        else:
            tier_errors["C_eventemitter"] = "no receipt provided"

        # Tier D — Subsquid tradeActions (last-resort, demoted 2026-05-14
        # after 818 × 404 + 818 × 400 errors blinded production fill detection)
        try:
            subsquid = GMXSubsquidClient(chain=self.config.get_chain())
            trade_action = subsquid.get_trade_action_by_order_key(
                order_key_hex,
                timeout_seconds=5,
                poll_interval=0.5,
                account=self.wallet_address,
            )
            if trade_action is not None:
                logger.debug(
                    "_resolve_order_from_sources(%s): resolved via Subsquid (Tier D, last-resort)",
                    order_key_hex[:10],
                )
                return self._build_order_from_trade_action(trade_action, symbol)
            tier_errors["D_subsquid"] = "no trade_action returned"
        except Exception as exc:
            tier_errors["D_subsquid"] = str(exc)
            logger.debug(
                "_resolve_order_from_sources(%s): Subsquid Tier D (last-resort) failed: %s",
                order_key_hex[:10],
                exc,
            )

        # All tiers exhausted — emit a structured warning with the per-tier
        # error context so operators can see *why* each source missed,
        # not just "everything failed".  Use ``extra=`` so log aggregators
        # can index by field; the formatted line remains human-readable.
        logger.warning(
            "_resolve_order_from_sources: all tiers exhausted for order_key=%s symbol=%s wallet=%s tier_errors=%s — caller will use synthetic fallback",
            order_key_hex,
            symbol,
            self.wallet_address,
            tier_errors,
            extra={
                "gmx_order_key": order_key_hex,
                "gmx_symbol": symbol,
                "gmx_wallet": self.wallet_address,
                "gmx_chain": self.config.get_chain(),
                "gmx_tier_errors": tier_errors,
            },
        )
        return None

    def _build_order_from_trade_action(self, trade_action: dict, symbol: str | None) -> dict:
        """Build a CCXT order dict from a Subsquid tradeAction or EventEmitter action.

        :param trade_action: Trade action dict from Subsquid or EventEmitter.
        :param symbol: CCXT pair symbol.
        :returns: CCXT-shaped order dict.
        """
        event_name = trade_action.get("eventName", "")
        if "Executed" in event_name or "Execute" in event_name:
            status = "closed"
        elif "Cancelled" in event_name or "Cancel" in event_name:
            status = "cancelled"
        elif "Frozen" in event_name:
            status = "expired"
        else:
            status = "open"

        market = self.markets.get(symbol) if symbol else None

        # GMX prices are scaled by 10^(30 - index_token_decimals).  Hard
        # ``/1e30`` is wrong for DOGE (8), TAO (9), WBTC (8), etc.  Use the
        # standard decimals-aware helper so the persisted price field is
        # always a clean human-readable USD number.
        exec_price_raw = _positive_raw_price(trade_action.get("executionPrice")) or _positive_raw_price(trade_action.get("triggerPrice"))
        exec_price = self._convert_price_to_usd(exec_price_raw, market) if exec_price_raw else None

        # ``sizeDeltaUsd`` is pure USD (always /1e30 — fees + USD-only fields).
        # ``sizeDeltaInTokens`` is base-token in token decimals.  CCXT's
        # ``amount`` must be base tokens, so prefer ``sizeDeltaInTokens``
        # when present; otherwise derive base tokens from sizeDeltaUsd / price.
        size_tokens_raw = trade_action.get("sizeDeltaInTokens")
        size_usd_raw = trade_action.get("sizeDeltaUsd")
        filled: float | None = None
        if size_tokens_raw is not None and market is not None:
            try:
                token_decimals = self._get_token_decimals(market)
                if token_decimals is not None:
                    filled = float(size_tokens_raw) / (10**token_decimals)
            except Exception:
                filled = None
        if filled is None and size_usd_raw is not None and exec_price not in (None, 0.0):
            filled = (float(size_usd_raw) / 1e30) / exec_price
        if filled is None and size_usd_raw is not None:
            # No price available — fall back to USD notional.  Better than
            # silently dropping the order, callers should treat ``amount``
            # carefully when ``price`` is also None.
            filled = float(size_usd_raw) / 1e30
        ts_s = trade_action.get("timestamp")
        ts_ms = int(ts_s) * 1000 if ts_s else None
        order_key = trade_action.get("orderKey", trade_action.get("id", ""))

        pos_fee_raw = trade_action.get("positionFeeAmount", 0) or 0
        borrow_fee_raw = trade_action.get("borrowingFeeAmount", 0) or 0
        funding_fee_raw = trade_action.get("fundingFeeAmount", 0) or 0
        total_fee = (float(pos_fee_raw) + float(borrow_fee_raw) + float(funding_fee_raw)) / 1e30

        return {
            "id": order_key,
            "clientOrderId": None,
            "datetime": self.iso8601(ts_ms) if ts_ms else None,
            "timestamp": ts_ms,
            "lastTradeTimestamp": ts_ms if status == "closed" else None,
            "status": status,
            "symbol": symbol,
            "type": "limit",
            "side": _derive_side_from_trade_action(trade_action),
            "price": exec_price,
            "average": exec_price,
            "amount": filled,
            "filled": filled if status == "closed" else 0.0,
            "remaining": 0.0 if status == "closed" else filled,
            "cost": (exec_price * filled) if (exec_price and filled) else None,
            "trades": [],
            "fee": {"currency": "USDC", "cost": total_fee, "rate": None},
            "fees": [{"currency": "USDC", "cost": total_fee, "type": "taker"}],
            "info": {
                "trade_action": trade_action,
                "reconciler_tier": "subsquid_or_event_emitter",
            },
        }

    def _build_order_from_rest_order(self, rest_order: dict, symbol: str | None) -> dict:
        """Build a CCXT order dict from a GMX REST v2 /orders entry.

        :param rest_order: Order dict from the GMX REST v2 API.
        :param symbol: CCXT pair symbol.
        :returns: CCXT-shaped order dict with ``status="open"``.
        """
        _ts_ms = _block_timestamp_ms(self.web3, self.web3.eth.block_number)
        market = self.markets.get(symbol) if symbol else None

        # ``triggerPrice`` is scaled by 10^(30 - index_token_decimals);
        # ``sizeDeltaUsd`` is pure USD (/1e30).  CCXT ``amount`` must be in
        # base tokens, so we compute it as size_usd / trigger_usd when
        # both are known.  Falls back to USD notional only when the price
        # is missing — better than silently mixing units in the cached row.
        raw_trigger = rest_order.get("triggerPrice", 0)
        trigger_usd = self._convert_price_to_usd(float(raw_trigger), market) if raw_trigger else None
        size_usd = float(rest_order.get("sizeDeltaUsd", 0) or 0) / 1e30 or None
        if size_usd is not None and trigger_usd not in (None, 0.0):
            amount_tokens: float | None = size_usd / trigger_usd
        else:
            amount_tokens = size_usd  # last-resort fallback (USD notional)

        return {
            "id": rest_order.get("key", rest_order.get("orderKey", "")),
            "clientOrderId": None,
            "datetime": self.iso8601(_ts_ms) if _ts_ms else None,
            "timestamp": _ts_ms,
            "lastTradeTimestamp": None,
            "status": "open",
            "symbol": symbol,
            "type": "limit",
            "side": "buy" if rest_order.get("isLong") else "sell",
            "price": trigger_usd,
            "average": None,
            "amount": amount_tokens,
            "filled": 0.0,
            "remaining": amount_tokens,
            "cost": None,
            "trades": [],
            "fee": None,
            "fees": [],
            "info": {"rest_order": rest_order, "reconciler_tier": "rest_v2", "fill_data_pending": True},
        }

    def _build_order_from_rest_position(self, pos: dict, order_key_hex: str, symbol: str | None) -> dict:
        """Build a partial CCXT ``"closed"`` order from a REST v2 position (no exact fill price).

        :param pos: Position dict from the GMX REST v2 API.
        :param order_key_hex: Order key as ``0x``-prefixed hex.
        :param symbol: CCXT pair symbol.
        :returns: CCXT-shaped order dict with ``status="closed"`` and ``fill_data_pending=True``.
        """
        _ts_ms = _block_timestamp_ms(self.web3, self.web3.eth.block_number)
        size_usd = float(pos.get("sizeInUsd", 0)) / 1e30
        return {
            "id": order_key_hex,
            "clientOrderId": None,
            "datetime": self.iso8601(_ts_ms) if _ts_ms else None,
            "timestamp": _ts_ms,
            "lastTradeTimestamp": _ts_ms,
            "status": "closed",
            "symbol": symbol,
            "type": "limit",
            "side": "buy" if pos.get("isLong") else "sell",
            "price": None,
            "average": None,
            "amount": size_usd,
            "filled": size_usd,
            "remaining": 0.0,
            "cost": size_usd,
            "trades": [],
            "fee": None,
            "fees": [],
            "info": {"rest_position": pos, "reconciler_tier": "rest_v2", "fill_data_pending": True},
        }

    def _build_open_order_from_reader(
        self,
        raw_order: tuple,
        order_key_hex: str,
        symbol: str | None,
        ts_ms: int | None,
    ) -> dict:
        """Build a CCXT ``"open"`` order from SyntheticsReader.getAccountOrders entry.

        :param raw_order: Raw tuple from the Reader contract.
        :param order_key_hex: Order key as ``0x``-prefixed hex.
        :param symbol: CCXT pair symbol.
        :param ts_ms: Block timestamp in milliseconds, or ``None``.
        :returns: CCXT-shaped order dict with ``status="open"``.
        """
        return {
            "id": order_key_hex,
            "clientOrderId": None,
            "datetime": self.iso8601(ts_ms) if ts_ms else None,
            "timestamp": ts_ms,
            "lastTradeTimestamp": None,
            "status": "open",
            "symbol": symbol,
            "type": "limit",
            "side": None,
            "price": None,
            "average": None,
            "amount": None,
            "filled": 0.0,
            "remaining": None,
            "cost": None,
            "trades": [],
            "fee": None,
            "fees": [],
            "info": {"reader_order": list(raw_order), "reconciler_tier": "reader"},
        }

    def _build_closed_order_no_fill(
        self,
        order_key_hex: str,
        symbol: str | None,
        ts_ms: int | None,
    ) -> dict:
        """Build a CCXT ``"closed"`` order when Reader shows no pending order but a position exists.

        :param order_key_hex: Order key as ``0x``-prefixed hex.
        :param symbol: CCXT pair symbol.
        :param ts_ms: Block timestamp in milliseconds, or ``None``.
        :returns: CCXT-shaped order dict with ``status="closed"`` and ``fill_data_pending=True``.
        """
        return {
            "id": order_key_hex,
            "clientOrderId": None,
            "datetime": self.iso8601(ts_ms) if ts_ms else None,
            "timestamp": ts_ms,
            "lastTradeTimestamp": ts_ms,
            "status": "closed",
            "symbol": symbol,
            "type": "limit",
            "side": None,
            "price": None,
            "average": None,
            "amount": None,
            "filled": 0.0,  # conservative; fill_data_pending=True means exact amount unknown
            "remaining": 0.0,
            "cost": None,
            "trades": [],
            "fee": None,
            "fees": [],
            "info": {"reconciler_tier": "reader", "fill_data_pending": True},
        }

    def _build_cancelled_order(
        self,
        order_key_hex: str,
        symbol: str | None,
        ts_ms: int | None,
    ) -> dict:
        """Build a CCXT ``"cancelled"`` order when not in DataStore and no matching position.

        :param order_key_hex: Order key as ``0x``-prefixed hex.
        :param symbol: CCXT pair symbol.
        :param ts_ms: Block timestamp in milliseconds, or ``None``.
        :returns: CCXT-shaped order dict with ``status="cancelled"``.
        """
        return {
            "id": order_key_hex,
            "clientOrderId": None,
            "datetime": self.iso8601(ts_ms) if ts_ms else None,
            "timestamp": ts_ms,
            "lastTradeTimestamp": None,
            "status": "cancelled",
            "symbol": symbol,
            "type": "limit",
            "side": None,
            "price": None,
            "average": None,
            "amount": None,
            "filled": 0.0,
            "remaining": None,
            "cost": None,
            "trades": [],
            "fee": None,
            "fees": [],
            "info": {"reconciler_tier": "reader"},
        }

    def _find_matching_reader_position(
        self,
        raw_positions: list,
        symbol: str | None,
    ) -> dict | None:
        """Return the first Reader position whose market maps to ``symbol``, or ``None``.

        :param raw_positions: List of raw position tuples from the Reader contract.
        :param symbol: CCXT pair symbol to match against.
        :returns: Matching position dictionary named from the Reader ABI, or ``None``.
        """
        if not symbol:
            return None
        named_positions = reader_named_output(raw_positions, "getAccountPositions")
        for pos in named_positions:
            market_address = pos["addresses"]["market"]
            pos_symbol = self._map_market_to_symbol(market_address)
            if pos_symbol == symbol:
                return pos
        return None

    def fetch_order(
        self,
        id: str,
        symbol: str | None = None,
        params: dict | None = None,
    ):
        """Fetch order by ID (transaction hash).

        Returns the order that was created with the given transaction hash.
        For orders with status "open", this method checks the GMX DataStore
        and EventEmitter to determine if the keeper has executed the order.

        GMX uses a two-phase execution model:
        1. Order Creation - User submits, receives status "open"
        2. Keeper Execution - Keeper executes, status changes to "closed" or "cancelled"

        This method is called by Freqtrade to poll for order status updates.

        :param id: Order ID (transaction hash of order creation)
        :type id: str
        :param symbol: Symbol (not used, for CCXT compatibility)
        :type symbol: str | None
        :param params: Additional parameters (not used)
        :type params: dict | None
        :return: CCXT-compatible order structure
        :rtype: dict
        :raises OrderNotFound: If order with given ID doesn't exist
        """
        logger.debug(
            "ORDER_TRACE: fetch_order() CALLED - order_id=%s, symbol=%s",
            id if id else "None",
            symbol,
        )

        # Check if order exists in stored orders.
        # Handle 0x prefix mismatch: orders stored as tx_hash.hex() (no 0x) but
        # freqtrade calls fetch_order with "0x{tx_hash}" (with 0x).
        _cache_key = id if id in self._orders else id.removeprefix("0x")
        if _cache_key in self._orders:
            order = self._orders[_cache_key].copy()
            logger.info(
                "ORDER_TRACE: fetch_order(%s) - FOUND IN CACHE - status=%s, filled=%.8f, remaining=%.8f",
                id,
                order.get("status"),
                order.get("filled", 0),
                order.get("remaining", 0),
            )

            # Always check fresh status - do not cache order status
            # This ensures we detect order execution/cancellation promptly
            order_key_hex = order.get("info", {}).get("order_key")
            if not order_key_hex:
                logger.warning(
                    "fetch_order(%s): no order_key stored, cannot check execution status",
                    id,
                )
                return order

            order_key = bytes.fromhex(order_key_hex.removeprefix("0x"))

            # Get creation block for accurate log scanning (important after bot restart)
            creation_block = order.get("info", {}).get("block_number")

            # Check if order still pending in DataStore
            try:
                status_result = check_order_status(
                    self.web3,
                    order_key,
                    self.config.get_chain(),
                    creation_block=creation_block,
                )
            except Exception as e:
                logger.warning("fetch_order(%s): error checking order status: %s", id, e)
                return order

            if status_result.is_pending:
                # Still waiting for keeper execution
                logger.debug("fetch_order(%s): order still pending (waiting for keeper)", id)
                return order

            # Order no longer pending - verify execution result
            if status_result.execution_receipt:
                # Import here to avoid circular dependency
                from eth_defi.gmx.verification import verify_gmx_order_execution

                verification = verify_gmx_order_execution(
                    self.web3,
                    status_result.execution_receipt,
                    order_key,
                )

                if verification.success:
                    # Order executed successfully
                    order["status"] = "closed"
                    order["filled"] = order["amount"]
                    order["remaining"] = 0.0

                    # Convert raw execution_price using token-specific decimals
                    # verification.execution_price is in raw format (30 decimals)
                    symbol = order.get("symbol")
                    if symbol and verification.execution_price:
                        market = self.markets[symbol]
                        order["average"] = self._convert_price_to_usd(verification.execution_price, market)
                    else:
                        # Fallback: keep raw value if symbol not available (shouldn't happen)
                        order["average"] = verification.execution_price

                    order["lastTradeTimestamp"] = self.milliseconds()

                    # Calculate cost based on actual execution price
                    if order.get("average") and order["amount"]:
                        order["cost"] = order["amount"] * order["average"]

                    # Update fee: replace execution fee (ETH gas) with actual trading fee (USD)
                    # Store old execution fee
                    if order.get("fee"):
                        order["info"]["execution_fee_eth"] = order["fee"].get("cost")

                    # Get market and position direction for fee calculation
                    symbol = order.get("symbol", "")
                    market = self.markets.get(symbol) if symbol and self.markets_loaded else None
                    is_long = verification.is_long if verification.is_long is not None else True

                    # Extract actual fees from verification events
                    order["fee"] = self._extract_actual_fee(verification, market, is_long, verification.size_delta_usd)

                    # Add detailed fee breakdown
                    execution_fee_eth = order["info"].get("execution_fee_eth", 0.0)
                    order["info"]["fees_breakdown"] = self._build_fee_breakdown(verification, market, is_long, execution_fee_eth)

                    # Update info with verification data
                    order["info"]["execution_tx_hash"] = status_result.execution_tx_hash
                    order["info"]["execution_receipt"] = status_result.execution_receipt
                    order["info"]["execution_block"] = status_result.execution_block
                    order["info"]["verification"] = {
                        "execution_price": verification.execution_price,
                        "size_delta_usd": verification.size_delta_usd,
                        "pnl_usd": verification.pnl_usd,
                        "price_impact_usd": verification.price_impact_usd,
                        "event_count": verification.event_count,
                        "event_names": verification.event_names,
                        "is_long": verification.is_long,
                        "fees": {
                            "position_fee": verification.fees.position_fee,
                            "borrowing_fee": verification.fees.borrowing_fee,
                            "funding_fee": verification.fees.funding_fee,
                        }
                        if verification.fees
                        else None,
                    }

                    logger.info(
                        "fetch_order(%s): order EXECUTED at price=%s, size_usd=%s, trading_fee=%s USD (rate=%s), execution_fee=%s ETH",
                        id,
                        verification.execution_price or 0,
                        verification.size_delta_usd or 0,
                        order["fee"].get("cost", 0.0) if order.get("fee") else 0.0,
                        order["fee"].get("rate", 0.0) if order.get("fee") else 0.0,
                        order["info"].get("execution_fee_eth", 0.0),
                    )
                else:
                    # Order was cancelled or frozen
                    # Use "expired" for frozen orders — still in NON_OPEN_EXCHANGE_STATES
                    # but distinguishable from hard cancels
                    is_frozen = "OrderFrozen" in (verification.event_names or [])
                    order["status"] = "expired" if is_frozen else "cancelled"
                    order["filled"] = 0.0
                    order["remaining"] = order["amount"]

                    # Update info with cancellation details
                    order["info"]["execution_tx_hash"] = status_result.execution_tx_hash
                    order["info"]["execution_receipt"] = status_result.execution_receipt
                    order["info"]["execution_block"] = status_result.execution_block
                    order["info"]["cancellation_reason"] = verification.decoded_error or verification.reason
                    order["info"]["event_names"] = verification.event_names
                    order["info"]["gmx_status"] = "frozen" if is_frozen else "cancelled"

                    logger.warning(
                        "fetch_order(%s): order CANCELLED - reason=%s, events=%s",
                        id,
                        verification.decoded_error or verification.reason,
                        verification.event_names,
                    )

                # Update cache with new status
                self._orders[id] = order

            else:
                # Order removed from DataStore but no execution receipt found
                # check_order_status() already logged detailed diagnostics (Subsquid + log scan)
                logger.warning(
                    "fetch_order(%s): order removed from DataStore but no execution event found (see check_order_status logs for details)",
                    id,
                )

            return order

        # Order not in cache - try to fetch from blockchain directly
        # This handles orders from previous sessions (e.g., after bot restart)
        # Follow GMX SDK flow: extract order_key → query execution status → return correct status
        logger.info(
            "ORDER_TRACE: fetch_order(%s) - NOT IN CACHE, fetching from blockchain (e.g., after bot restart)",
            id if id else "None",
        )

        # Fast path: disk cache survives bot restarts and avoids a full tx-receipt round-trip.
        _order_key_cache = getattr(self, "_order_key_cache", None)
        if _order_key_cache is not None:
            _cached_rec = _order_key_cache.get(id)
            if _cached_rec is not None:
                logger.info(
                    "ORDER_TRACE: fetch_order(%s) - disk cache hit (order_key=%s), resolving via sources",
                    id,
                    _cached_rec.order_key[:16],
                )
                _resolved = self._resolve_order_from_sources(
                    order_key_hex=_cached_rec.order_key,
                    symbol=symbol or _cached_rec.symbol or None,
                    receipt=None,
                    tx=None,
                )
                if _resolved is not None:
                    _resolved["id"] = id
                    self._orders[id] = _resolved
                    return _resolved

        normalized_id = id if id.startswith("0x") else f"0x{id}"

        if len(normalized_id) == 66:  # Valid tx hash length (0x + 64 hex chars)
            try:
                receipt = self.web3.eth.get_transaction_receipt(normalized_id)
                tx = self.web3.eth.get_transaction(normalized_id)

                tx_success = receipt.get("status") == 1
                if not tx_success:
                    # Transaction failed - return failed order
                    _ts_ms = _block_timestamp_ms(self.web3, tx.get("blockNumber"))
                    order = {
                        "id": id,
                        "clientOrderId": None,
                        "datetime": self.iso8601(_ts_ms) if _ts_ms is not None else None,
                        "timestamp": _ts_ms,
                        "lastTradeTimestamp": None,
                        "status": "failed",
                        "symbol": symbol if symbol else None,
                        "type": "market",
                        "side": None,
                        "price": None,
                        "amount": None,
                        "filled": 0.0,
                        "remaining": None,
                        "cost": None,
                        "trades": [],
                        "fee": {
                            "currency": "ETH",
                            "cost": float(receipt.get("gasUsed", 0)) * float(tx.get("gasPrice", 0)) / 1e18,
                            "rate": None,
                        },
                        "info": {
                            "creation_receipt": receipt,
                            "transaction": tx,
                        },
                        "average": None,
                        "fees": [],
                    }
                    logger.info("fetch_order(%s): tx failed, status=failed", id)
                    return order

                # Transaction succeeded - extract order_key to verify execution
                try:
                    order_key = extract_order_key_from_receipt(self.web3, receipt)
                except ValueError as e:
                    logger.warning("fetch_order(%s): could not extract order_key: %s", id, e)
                    order_key = None

                if not order_key:
                    # No order_key - can't verify execution, assume still pending
                    logger.warning("fetch_order(%s): no order_key, returning status=open", id)
                    _ts_ms = _block_timestamp_ms(self.web3, tx.get("blockNumber"))
                    order = {
                        "id": id,
                        "clientOrderId": None,
                        "datetime": self.iso8601(_ts_ms) if _ts_ms is not None else None,
                        "timestamp": _ts_ms,
                        "lastTradeTimestamp": None,
                        "status": "open",
                        "symbol": symbol if symbol else None,
                        "type": "market",
                        "side": None,
                        "price": None,
                        "amount": None,
                        "filled": None,
                        "remaining": None,
                        "cost": None,
                        "trades": [],
                        "fee": {
                            "currency": "ETH",
                            "cost": float(receipt.get("gasUsed", 0)) * float(tx.get("gasPrice", 0)) / 1e18,
                            "rate": None,
                        },
                        "info": {
                            "creation_receipt": receipt,
                            "transaction": tx,
                        },
                        "average": None,
                        "fees": [],
                    }
                    return order

                # Follow tiered resolution: Subsquid → REST v2 → Reader → EventEmitter → synthetic
                order_key_hex = "0x" + order_key.hex()
                resolved = self._resolve_order_from_sources(
                    order_key_hex=order_key_hex,
                    symbol=symbol,
                    receipt=receipt,
                    tx=tx,
                )
                if resolved is not None:
                    resolved["id"] = id
                    self._orders[id] = resolved
                    return resolved

                # All tiers exhausted — build synthetic as last resort
                logger.warning(
                    "ORDER_TRACE: fetch_order(%s) - all resolution tiers exhausted, returning synthetic open",
                    id,
                )
                _ts_ms = _block_timestamp_ms(self.web3, tx.get("blockNumber"))
                order = {
                    "id": id,
                    "clientOrderId": None,
                    "datetime": self.iso8601(_ts_ms) if _ts_ms is not None else None,
                    "timestamp": _ts_ms,
                    "lastTradeTimestamp": None,
                    "status": "open",
                    "symbol": symbol if symbol else None,
                    "type": "market",
                    "side": None,
                    "price": None,
                    "amount": None,
                    "filled": None,
                    "remaining": None,
                    "cost": None,
                    "trades": [],
                    "fee": {
                        "currency": "ETH",
                        "cost": float(receipt.get("gasUsed", 0)) * float(tx.get("gasPrice", 0)) / 1e18,
                        "rate": None,
                    },
                    "info": {
                        "creation_receipt": receipt,
                        "transaction": tx,
                        "order_key": order_key_hex,
                    },
                    "average": None,
                    "fees": [],
                }
                self._orders[id] = order
                return order

            except Exception as e:
                logger.warning("Could not fetch transaction %s from blockchain: %s", id, e)
                # Blockchain lookup failed (e.g., tx pruned from Arbitrum node after restart).
                # Try to recover the order by querying the GMX DataStore for pending orders.
                # This prevents freqtrade from thinking the SL is gone and trying to re-create
                # it (which would cause a UNIQUE constraint violation in the DB).
                if symbol:
                    try:
                        pending = self.fetch_open_orders(symbol=symbol, params={"pending_orders_only": True})
                        matching = [o for o in pending if o.get("type") in ("stopLoss", "take_profit", "limit")]
                        if matching:
                            recovered = dict(matching[0])
                            # Override the id to match what freqtrade has stored in its DB
                            # (the original tx_hash), so freqtrade does not try to re-create
                            # or re-insert the order.
                            recovered["id"] = id
                            # Cache under both the 0x and non-0x forms for future lookups.
                            normalized_id = id if id.startswith("0x") else f"0x{id}"
                            self._orders[id] = recovered
                            self._orders[normalized_id] = recovered
                            logger.info(
                                "ORDER_TRACE: fetch_order(%s) - RECOVERED via pending orders (tx not on node), order still active on GMX, order_key=%s",
                                id[:16],
                                matching[0].get("info", {}).get("order_key", "?")[:18],
                            )
                            return recovered
                    except Exception as recover_err:
                        logger.warning(
                            "fetch_order(%s): pending order recovery also failed: %s",
                            id[:16],
                            recover_err,
                        )
                # Fall through to raise OrderNotFound

        # Order not found anywhere
        raise OrderNotFound(f"{self.id} order {id} not found in stored orders or on blockchain")

    def fetch_order_book(
        self,
        symbol: str,
        limit: int | None = None,
        params: dict | None = None,
    ):
        """Fetch order book.

        Not supported by GMX - uses liquidity pools instead of order books.

        :raises NotSupported: GMX uses liquidity pools, not order books
        """
        raise NotSupported(
            self.id + " fetch_order_book() is not supported - GMX uses liquidity pools instead of traditional order books. Use fetch_ticker() for current prices or fetch_open_interest() for market depth.",
        )

    def fetch_closed_orders(
        self,
        symbol: str | None = None,
        since: int | None = None,
        limit: int | None = None,
        params: dict | None = None,
    ):
        """Fetch closed orders.

        Not supported by GMX - use fetch_my_trades() instead.

        :raises NotSupported: GMX doesn't track closed orders
        """
        raise NotSupported(
            self.id + " fetch_closed_orders() is not supported - Use fetch_my_trades() to see your trading history or fetch_positions() for current positions.",
        )

    def fetch_orders(
        self,
        symbol: str | None = None,
        since: int | None = None,
        limit: int | None = None,
        params: dict | None = None,
    ) -> list[dict]:
        """Fetch orders including pending, executed, and cancelled.

        Returns a merged list of:

        1. Pending DataStore limit orders (SL, TP, limit increase) — still
           waiting for keeper execution.
        2. Recently executed/cancelled orders from the in-memory order cache —
           orders the bot created that were later executed or cancelled by
           GMX keepers.
        3. Recent position decrease/close events from Subsquid — catches
           keeper-executed closes, liquidations, and other on-chain events
           that the bot did not initiate.

        This is critical for Freqtrade's ``handle_onexchange_order()`` recovery
        flow, which calls ``fetch_orders()`` to discover orders it doesn't know
        about.  Without the cache and Subsquid results, keeper-executed closes
        are invisible and trades stay "open" in the database forever.

        :param symbol:
            Filter by market symbol (optional).
        :param since:
            Timestamp in milliseconds; filters cache and Subsquid results.
        :param limit:
            Maximum number of results.
        :param params:
            Forwarded to :meth:`fetch_open_orders`. ``wallet_address`` override supported.
        :return:
            List of CCXT-formatted orders (pending + executed + cancelled).
        """
        merged = dict(params or {})
        result = []
        seen_ids: set[str] = set()

        # 1. Pending DataStore orders (existing behaviour)
        merged["pending_orders_only"] = True
        pending = self.fetch_open_orders(symbol=symbol, since=since, limit=limit, params=merged)
        for order in pending:
            order_id = order.get("id")
            if order_id:
                seen_ids.add(order_id)
            result.append(order)

        # 2. Executed/cancelled orders from in-memory cache
        normalized_symbol = self._normalize_symbol(symbol) if symbol else None
        for order_id, order in self._orders.items():
            if order.get("status") not in ("closed", "cancelled", "expired"):
                continue
            if normalized_symbol and order.get("symbol") != normalized_symbol:
                continue
            if since and order.get("timestamp", 0) < since:
                continue
            if order_id not in seen_ids:
                seen_ids.add(order_id)
                result.append(order.copy())

        # Build a set of orderKeys already covered by the in-memory cache so
        # that Subsquid position-change events for the same execution are not
        # re-injected as phantom orders.  Subsquid uses its own event IDs
        # (not tx-hashes), so simple `change_id in seen_ids` dedup is not
        # sufficient — we must also check the underlying GMX orderKey.
        #
        # Normalise to lowercase without '0x' prefix because different code
        # paths store the key with and without the prefix (see lines 5567, 5760).
        def _normalise_key(k: str) -> str:
            s = k.lower()
            return s[2:] if s.startswith("0x") else s

        cached_order_keys: set[str] = {_normalise_key(str(o.get("info", {}).get("order_key"))) for o in self._orders.values() if o.get("info", {}).get("order_key")}

        # 3. Recent position changes from Subsquid (catches liquidations and
        #    keeper-executed closes that the bot didn't initiate)
        wallet = merged.get("wallet_address", self.wallet_address)
        if wallet:
            try:
                position_changes = self.subsquid.get_position_changes(
                    account=wallet,
                    limit=limit or 50,
                )
                for change in position_changes:
                    try:
                        change_id = change.get("id")
                        if change_id and change_id in seen_ids:
                            continue

                        # Skip if the underlying GMX orderKey is already
                        # represented by a cached in-memory order — this
                        # prevents Subsquid events from being added as
                        # duplicate phantom exit orders alongside the real
                        # cached order.
                        change_order_key = change.get("orderKey")
                        if change_order_key and _normalise_key(str(change_order_key)) in cached_order_keys:
                            logger.debug(
                                "fetch_orders: skipping Subsquid change %s — orderKey %s already in order cache",
                                change_id,
                                change_order_key,
                            )
                            continue

                        # Parse timestamp (Subsquid returns seconds or ms)
                        change_ts = change.get("timestamp", 0) or 0
                        if isinstance(change_ts, str):
                            change_ts = int(change_ts) if change_ts.isdigit() else 0
                        change_ts_ms = int(change_ts * 1000) if change_ts < 1e12 else int(change_ts)

                        # Filter by timestamp if specified
                        if since and change_ts_ms < since:
                            continue

                        # Find matching market
                        market_address = change.get("market", "")
                        market_symbol = self._market_address_to_symbol(market_address)
                        if not market_symbol:
                            continue
                        if normalized_symbol and market_symbol != normalized_symbol:
                            continue

                        # Only include position decreases/closes (not increases)
                        size_delta = change.get("sizeDeltaUsd")
                        change_type = str(change.get("type", "")).lower()
                        if "increase" in change_type:
                            continue

                        # Convert position change to CCXT order format
                        # Subsquid returns sizeDeltaUsd in 30-decimal raw format
                        # but executionPrice uses token-specific decimals: 10^(30 - token_decimals)
                        is_long = change.get("isLong", True)
                        raw_exec_price = change.get("executionPrice")
                        size_usd = abs(float(size_delta)) / 10**PRECISION if size_delta else None

                        # Use _convert_price_to_usd for proper token-decimal-aware conversion
                        market_obj = self.markets.get(market_symbol) if market_symbol else None
                        price_float = self._convert_price_to_usd(float(raw_exec_price), market_obj) if raw_exec_price and market_obj else None
                        amount = size_usd / price_float if size_usd and price_float and price_float > 0 else size_usd

                        ts = change_ts_ms or self.milliseconds()
                        order = {
                            "id": change_id,
                            "clientOrderId": None,
                            "timestamp": ts,
                            "datetime": self.iso8601(ts),
                            "lastTradeTimestamp": ts,
                            "status": "closed",
                            "symbol": market_symbol,
                            "type": "market",
                            "side": "sell" if is_long else "buy",
                            "price": price_float,
                            "amount": amount,
                            "filled": amount,
                            "remaining": 0.0,
                            "cost": size_usd,
                            "average": price_float,
                            "trades": [],
                            "fee": None,
                            "fees": [],
                            "info": {
                                "source": "subsquid_position_change",
                                "change_type": change_type,
                                "order_key": change.get("orderKey"),
                            },
                        }
                        if change_id:
                            seen_ids.add(change_id)
                        result.append(order)
                    except Exception as exc:
                        logger.debug("Skipping unparseable position change: %s", exc)
            except Exception as exc:
                logger.warning("fetch_orders: Subsquid position changes query failed: %s", exc)

        if limit:
            result = result[:limit]
        return result

    async def close(self) -> None:
        """Close exchange connection and clean up resources.

        GMX exchange doesn't maintain persistent WebSocket connections or
        HTTP sessions that need cleanup, but this method is provided for
        compatibility with the async CCXT exchange interface.

        This method can be called in async cleanup code or context managers.
        """
        # GMX doesn't maintain persistent connections, so this is a no-op
        # If future implementations add connection pooling or caching,
        # cleanup logic should be added here
        pass
