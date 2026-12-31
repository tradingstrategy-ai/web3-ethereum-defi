"""File-backed recovery of recorded policy inputs, including explicit zero caps."""

# ruff: noqa: S608 - Table and column identifiers are fixed fixture constants.

import pandas as pd
import pytest

from eth_defi.hyperliquid.permission import project_permission_prices
from eth_defi.hyperliquid.vault_data_export import _compute_deposit_state_columns  # noqa: PLC2701 - Exercise the shared daily/HF export classifier.


@pytest.mark.parametrize("clock", ["date", "timestamp"])
def test_archived_policy_projection_keeps_coherent_values(clock: str) -> None:
    """Carry archived policy snapshots without mixing inputs or requiring a receipt.

    A higher archived share clears the old zero cap. A later explicit zero
    without a share replaces both inputs coherently and remains usable.

    :param clock: Daily or HF source clock column.
    :return: ``None`` after checking projected shares and exported policy caps.
    """
    prices = pd.DataFrame({"vault_address": ["0x" + "a" * 40] * 6, clock: pd.date_range("2026-04-11", periods=6, freq="D"), "leader_fraction": [0.03, None, 0.10, None, None, None], "max_deposit": [0.0, None, None, None, 0.0, None]})
    projected = project_permission_prices(prices, pd.DataFrame(), clock)
    _, _, caps = _compute_deposit_state_columns(projected, projected.leader_fraction)
    assert projected.leader_fraction.iloc[:4].tolist() == [0.03, 0.03, 0.10, 0.10]
    assert projected.leader_fraction.iloc[4:].isna().all()
    assert caps.iloc[[0, 1, 4, 5]].eq(0.0).all()
    assert caps.iloc[2:4].isna().all()
