"""Shared pytest fixtures for Hyperliquid tests.

This module provides common fixtures used across all Hyperliquid test modules.
"""

import datetime
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from eth_defi.hyperliquid.session import HyperliquidSession, create_hyperliquid_session


@pytest.fixture(scope="module")
def hyperliquid_sample_vault() -> str:
    """Test vault address (Trading Strategy - IchiV3 LS).

    https://app.hyperliquid.xyz/vaults/0x3df9769bbbb335340872f01d8157c779d73c6ed0
    """
    return "0x3df9769bbbb335340872f01d8157c779d73c6ed0"


@pytest.fixture(scope="module")
def hyperliquid_test_period_start() -> datetime.datetime:
    """Fixed test time range start."""
    return datetime.datetime(2025, 12, 1)


@pytest.fixture(scope="module")
def hyperliquid_test_period_end() -> datetime.datetime:
    """Fixed test time range end."""
    return datetime.datetime(2025, 12, 28)


@pytest.fixture(scope="module")
def session():
    """Create a shared HTTP session for all tests in this module."""
    return create_hyperliquid_session()


@pytest.fixture(scope="module")
def archived_vault_fill_session(hyperliquid_sample_vault: str) -> HyperliquidSession:
    """Replay the historical vault fills at the API boundary.

    The live API no longer returns fills for this fixed historical window.
    The fetcher still builds each request and parses the API response shape.
    """
    path = Path(__file__).parent / "fixtures" / "ichi-v3-fills-2025-12.json"
    fills = json.loads(path.read_text(encoding="utf-8"))

    def post_info(payload: dict, timeout: float) -> Mock:
        assert payload["type"] == "userFillsByTime"
        assert payload["user"] == hyperliquid_sample_vault
        assert timeout > 0
        response = Mock()
        response.json.return_value = [fill for fill in fills if payload["startTime"] <= fill["time"] <= payload["endTime"]]
        return response

    session = Mock(spec=HyperliquidSession)
    session.post_info.side_effect = post_info
    return session
