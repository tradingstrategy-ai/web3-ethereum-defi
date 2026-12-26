"""Tests for execution-price resolution on executed GMX orders.

``GMXSubsquidClient.get_trade_action_by_order_key`` polls ``tradeActions``, then
``positionChanges``, then ``orderById``. Only the first two carry an
``executionPrice`` — the ``orderById`` fallback carries none, and the client
serialises an absent price as the string ``"0"``. ``create_order`` used to treat
both as "no price" and silently report ``order_result.mark_price`` (the pre-trade
mark price) as the fill, so callers stored an estimate as the real execution
price (6 of 35 live orders in the report on issue #1903).

These tests pin the resolution order without any network or RPC access:

1. An indexer result with a real price is used as-is.
2. A missing price (``orderById`` shape) and a ``"0"`` placeholder both fall
   through to the keeper execution receipt.
3. An unreadable receipt keeps the mark price but flags it as an estimate.
4. The decoded receipt is reused for fee extraction instead of read twice.
"""

from __future__ import annotations

from typing import Any

import pytest

from eth_defi.gmx.ccxt.exchange import GMX, _positive_raw_price
from eth_defi.gmx.events import OrderExecutionResult

#: Symbol used by these tests. The market dict only has to be truthy — the
#: prices below are already in the 0.01…1e6 USD window, so
#: :meth:`GMX._convert_price_to_usd` returns them without touching token metadata.
SYMBOL = "ETH/USDC:USDC"

#: Execution price the keeper actually filled at, and the pre-trade mark price
#: reported by the order creation response. Both are already in USD terms:
#: ``_convert_price_to_usd`` returns values in its 0.01…1e6 window unchanged, so
#: these tests pin which source wins, not the decimals conversion (covered by
#: the price-conversion tests).
RECEIPT_PRICE = 3350
MARK_PRICE = 3300.0

#: Keeper execution transaction of the fill.
EXECUTION_TX_HASH = "0x" + "ab" * 32


class _FakeEth:
    """Minimal ``web3.eth`` stand-in that serves one receipt and counts reads."""

    def __init__(self, receipt: dict | None = None, error: Exception | None = None):
        self.receipt = receipt if receipt is not None else {"transactionHash": EXECUTION_TX_HASH}
        self.error = error
        self.receipt_reads = 0

    def get_transaction_receipt(self, tx_hash: str) -> dict:
        self.receipt_reads += 1
        if self.error is not None:
            raise self.error
        return self.receipt


class _FakeWeb3:
    """Minimal ``Web3`` stand-in exposing only ``eth``."""

    def __init__(self, eth: _FakeEth):
        self.eth = eth


@pytest.fixture()
def gmx_stub() -> GMX:
    """Build a GMX instance without initialising ccxt, RPC or markets."""
    gmx = GMX.__new__(GMX)
    gmx.markets = {SYMBOL: {"id": SYMBOL}}
    gmx._execution_receipt = {"transactionHash": EXECUTION_TX_HASH}
    return gmx


def _order_by_id_action() -> dict[str, Any]:
    """Trade action shaped like the ``orderById`` fallback: no execution price."""
    return {
        "eventName": "OrderExecuted",
        "orderKey": "0x" + "11" * 32,
        "orderType": 2,
        "isLong": False,
        "sizeDeltaUsd": str(9820 * 10**30),
        "transaction": {"hash": EXECUTION_TX_HASH},
    }


def _executed_result(price: int = RECEIPT_PRICE) -> OrderExecutionResult:
    """Return the decoded keeper receipt for a filled order."""
    return OrderExecutionResult(order_key=b"\x11" * 32, status="executed", execution_price=price)


def _patch_receipt(monkeypatch: pytest.MonkeyPatch, gmx: GMX, eth: _FakeEth | None, result: OrderExecutionResult | None) -> None:
    """Serve ``result`` for every receipt decode, through ``eth`` when given."""
    if eth is not None:
        gmx.web3 = _FakeWeb3(eth)
    monkeypatch.setattr(
        "eth_defi.gmx.ccxt.exchange.extract_order_execution_result",
        lambda web3, receipt, order_key=None: result,
    )


def test_indexer_price_is_used_without_reading_the_receipt(gmx_stub: GMX, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``tradeActions``/``positionChanges`` result already carries the fill price."""
    action = _order_by_id_action()
    action["executionPrice"] = str(RECEIPT_PRICE)

    def _no_receipt(*args, **kwargs):
        raise AssertionError("the execution receipt must not be read when the indexer has a price")

    monkeypatch.setattr(GMX, "_fetch_execution_result", _no_receipt)

    price, price_is_estimate, exec_result = gmx_stub._resolve_execution_price(action, SYMBOL, MARK_PRICE, None)

    assert price == pytest.approx(RECEIPT_PRICE)
    assert price_is_estimate is False
    assert exec_result is None


def test_order_by_id_shape_reads_the_execution_price_from_the_receipt(gmx_stub: GMX, monkeypatch: pytest.MonkeyPatch) -> None:
    """The ``orderById`` fallback has no price, so the keeper receipt supplies it."""
    eth = _FakeEth()
    _patch_receipt(monkeypatch, gmx_stub, eth, _executed_result())

    price, price_is_estimate, exec_result = gmx_stub._resolve_execution_price(_order_by_id_action(), SYMBOL, MARK_PRICE, b"\x11" * 32)

    assert price == pytest.approx(RECEIPT_PRICE)
    assert price != pytest.approx(MARK_PRICE), "the pre-trade mark price must not be reported as the fill"
    assert price_is_estimate is False
    assert exec_result is not None
    assert eth.receipt_reads == 1


def test_zero_price_is_treated_as_missing(gmx_stub: GMX, monkeypatch: pytest.MonkeyPatch) -> None:
    """The indexer's ``"0"`` placeholder means "unknown", not "filled at zero"."""
    action = _order_by_id_action()
    action["executionPrice"] = "0"
    _patch_receipt(monkeypatch, gmx_stub, _FakeEth(), _executed_result())

    price, price_is_estimate, exec_result = gmx_stub._resolve_execution_price(action, SYMBOL, MARK_PRICE, b"\x11" * 32)

    assert price == pytest.approx(RECEIPT_PRICE)
    assert price_is_estimate is False
    assert exec_result is not None


def test_unreadable_receipt_keeps_the_mark_price_but_flags_it(gmx_stub: GMX, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no price anywhere, report the mark price and mark it as an estimate."""
    eth = _FakeEth(error=ConnectionError("no receipt for that hash"))
    _patch_receipt(monkeypatch, gmx_stub, eth, None)

    price, price_is_estimate, exec_result = gmx_stub._resolve_execution_price(_order_by_id_action(), SYMBOL, MARK_PRICE, b"\x11" * 32)

    assert price == pytest.approx(MARK_PRICE)
    assert price_is_estimate is True
    assert exec_result is None


def test_fee_extraction_reuses_the_decoded_receipt(gmx_stub: GMX, monkeypatch: pytest.MonkeyPatch) -> None:
    """One receipt read serves both the price and the fee enrichment."""
    eth = _FakeEth()
    _patch_receipt(monkeypatch, gmx_stub, eth, _executed_result())

    _, _, exec_result = gmx_stub._resolve_execution_price(_order_by_id_action(), SYMBOL, MARK_PRICE, b"\x11" * 32)
    gmx_stub._extract_fee_from_trade_action(
        _order_by_id_action(),
        SYMBOL,
        0.0,
        False,
        EXECUTION_TX_HASH,
        b"\x11" * 32,
        "test",
        exec_result=exec_result,
    )

    assert eth.receipt_reads == 1


@pytest.mark.parametrize("raw_price, expected", [(None, None), ("", None), ("0", None), ("0.0", None), ("3350.5", 3350.5), (3350, 3350.0)])
def test_positive_raw_price_treats_zero_as_missing(raw_price, expected: float | None) -> None:
    """The indexer's zero placeholder must not survive as a price."""
    assert _positive_raw_price(raw_price) == expected


def test_order_built_from_a_fallback_result_has_no_zero_price(gmx_stub: GMX) -> None:
    """``fetch_order``'s last-resort builder must not turn a legacy result into a 0 price."""
    action = _order_by_id_action()
    action["triggerPrice"] = "0"

    order = gmx_stub._build_order_from_trade_action(action, SYMBOL)

    assert order["price"] is None
    assert order["average"] is None
