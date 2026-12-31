"""Minimal real public-provider checks for execution-oriented API decoding.

These checks never sign or submit transactions. The funded authenticated
lifecycle is the separate manual round-trip command documented in the tutorial.
"""

from decimal import Decimal

from eth_defi.lighter.execution import fetch_execution_account, fetch_pool_state
from eth_defi.lighter.session import LighterSession
from eth_defi.lighter.vault import fetch_system_config


def test_current_pool_state_and_strict_account_from_real_provider(lighter_session: LighterSession) -> None:
    """Decode current LLP constraints and the strict execution account schema.

    The public funding-rebate account exposes the strict execution schema.
    """
    config = fetch_system_config(lighter_session)
    state = fetch_pool_state(lighter_session, int(config["liquidity_pool_index"]))
    assert state.is_llp
    assert state.share_value > 0
    assert state.cooldown.total_seconds() >= 0

    account, equity = fetch_execution_account(lighter_session, int(config["funding_fee_rebate_account_index"]))
    assert isinstance(account["shares"], list)
    assert equity.collateral.is_finite() and isinstance(equity.available_balance, Decimal)
