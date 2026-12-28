"""
Tests for GMX gas monitoring functionality.

This module tests the gas monitoring system including:
- GasMonitorConfig configuration
- GasCheckResult status levels
- GasEstimate calculations
- TradeExecutionResult data structures
- GMXGasMonitor class methods
- Environment variable configuration
"""

import os
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from eth_defi.gmx.gas_monitor import (
    GasCheckResult,
    GasEstimate,
    GasMonitorConfig,
    GMXGasMonitor,
    InsufficientGasError,
    create_gas_monitor_config_from_env,
)
from eth_defi.gmx.constants import (
    DEFAULT_GAS_CRITICAL_THRESHOLD_USD,
    DEFAULT_GAS_ESTIMATE_BUFFER,
    DEFAULT_GAS_MONITOR_ENABLED,
    DEFAULT_GAS_RAISE_ON_CRITICAL,
    DEFAULT_GAS_WARNING_THRESHOLD_USD,
)


# =============================================================================
# Configuration and error reporting
# =============================================================================


def test_insufficient_gas_error():
    """Test InsufficientGasError exception."""
    gas_check = GasCheckResult(
        passed=False,
        native_balance_wei=100000000000000,
        native_balance=Decimal("0.0001"),
        native_price_usd=3500.0,
        balance_usd=0.35,
        status="critical",
        message="Critical balance",
    )

    error = InsufficientGasError("Insufficient gas for trade", gas_check)

    assert str(error) == "Insufficient gas for trade"
    assert error.gas_check is gas_check
    assert error.gas_check.status == "critical"


def test_create_gas_monitor_config_from_env_defaults():
    """Test create_gas_monitor_config_from_env with no env vars set."""
    # Clear any existing env vars
    env_vars = [
        "GMX_GAS_WARNING_THRESHOLD_USD",
        "GMX_GAS_CRITICAL_THRESHOLD_USD",
        "GMX_GAS_MONITOR_ENABLED",
        "GMX_GAS_ESTIMATE_BUFFER",
        "GMX_GAS_RAISE_ON_CRITICAL",
    ]
    original_values = {}
    for var in env_vars:
        original_values[var] = os.environ.pop(var, None)

    try:
        config = create_gas_monitor_config_from_env()

        assert config.warning_threshold_usd == DEFAULT_GAS_WARNING_THRESHOLD_USD
        assert config.critical_threshold_usd == DEFAULT_GAS_CRITICAL_THRESHOLD_USD
        assert config.enabled == DEFAULT_GAS_MONITOR_ENABLED
        assert config.raise_on_critical == DEFAULT_GAS_RAISE_ON_CRITICAL
        assert config.gas_estimate_buffer == DEFAULT_GAS_ESTIMATE_BUFFER

    finally:
        # Restore original env vars
        for var, value in original_values.items():
            if value is not None:
                os.environ[var] = value


def test_create_gas_monitor_config_from_env_custom():
    """Test create_gas_monitor_config_from_env with custom env vars."""
    env_vars = {
        "GMX_GAS_WARNING_THRESHOLD_USD": "15.0",
        "GMX_GAS_CRITICAL_THRESHOLD_USD": "3.0",
        "GMX_GAS_MONITOR_ENABLED": "false",
        "GMX_GAS_ESTIMATE_BUFFER": "1.5",
        "GMX_GAS_RAISE_ON_CRITICAL": "false",
    }

    original_values = {}
    for var in env_vars:
        original_values[var] = os.environ.get(var)

    try:
        for var, value in env_vars.items():
            os.environ[var] = value

        config = create_gas_monitor_config_from_env()

        assert config.warning_threshold_usd == 15.0
        assert config.critical_threshold_usd == 3.0
        assert config.enabled is False
        assert config.gas_estimate_buffer == 1.5
        assert config.raise_on_critical is False

    finally:
        # Restore original env vars
        for var, value in original_values.items():
            if value is not None:
                os.environ[var] = value
            else:
                os.environ.pop(var, None)


# =============================================================================
# Integration tests with mock Web3 (no actual RPC required)
# =============================================================================


def test_check_gas_balance_ok():
    """Test check_gas_balance returns ok status for sufficient balance."""
    mock_web3 = MagicMock()
    mock_web3.eth.get_balance.return_value = 10000000000000000000  # 10 ETH

    monitor = GMXGasMonitor(
        web3=mock_web3,
        chain="arbitrum",
        config=GasMonitorConfig(
            warning_threshold_usd=10.0,
            critical_threshold_usd=2.0,
        ),
    )

    # Mock the oracle prices to return ETH at $3500
    with patch.object(monitor, "get_native_token_price_usd", return_value=3500.0):
        result = monitor.check_gas_balance("0x1234567890123456789012345678901234567890")

    assert result.passed is True
    assert result.status == "ok"
    assert result.balance_usd == 35000.0  # 10 ETH * $3500


def test_check_gas_balance_warning():
    """Test check_gas_balance returns warning status for low balance."""
    mock_web3 = MagicMock()
    mock_web3.eth.get_balance.return_value = 2500000000000000  # 0.0025 ETH

    monitor = GMXGasMonitor(
        web3=mock_web3,
        chain="arbitrum",
        config=GasMonitorConfig(
            warning_threshold_usd=10.0,
            critical_threshold_usd=2.0,
        ),
    )

    # Mock the oracle prices to return ETH at $3500 -> 0.0025 ETH = $8.75
    with patch.object(monitor, "get_native_token_price_usd", return_value=3500.0):
        result = monitor.check_gas_balance("0x1234567890123456789012345678901234567890")

    assert result.passed is True  # Warning still passes
    assert result.status == "warning"
    assert result.balance_usd == pytest.approx(8.75, rel=0.01)


def test_check_gas_balance_critical():
    """Test check_gas_balance returns critical status for very low balance."""
    mock_web3 = MagicMock()
    mock_web3.eth.get_balance.return_value = 500000000000000  # 0.0005 ETH

    monitor = GMXGasMonitor(
        web3=mock_web3,
        chain="arbitrum",
        config=GasMonitorConfig(
            warning_threshold_usd=10.0,
            critical_threshold_usd=2.0,
        ),
    )

    # Mock the oracle prices to return ETH at $3500 -> 0.0005 ETH = $1.75
    with patch.object(monitor, "get_native_token_price_usd", return_value=3500.0):
        result = monitor.check_gas_balance("0x1234567890123456789012345678901234567890")

    assert result.passed is False
    assert result.status == "critical"
    assert result.balance_usd == pytest.approx(1.75, rel=0.01)


def test_check_gas_balance_no_price():
    """Test check_gas_balance when price is unavailable falls back to native balance."""
    mock_web3 = MagicMock()
    mock_web3.eth.get_balance.return_value = 10000000000000000  # 0.01 ETH

    monitor = GMXGasMonitor(
        web3=mock_web3,
        chain="arbitrum",
        config=GasMonitorConfig(),
    )

    # Mock the oracle prices to return None (unavailable)
    with patch.object(monitor, "get_native_token_price_usd", return_value=None):
        result = monitor.check_gas_balance("0x1234567890123456789012345678901234567890")

    # With 0.01 ETH, should be ok (above 0.001 heuristic threshold)
    assert result.passed is True
    assert result.status == "ok"
    assert result.balance_usd is None


def test_estimate_transaction_gas():
    """Test estimate_transaction_gas applies buffer correctly."""
    mock_web3 = MagicMock()
    mock_web3.eth.estimate_gas.return_value = 375000
    mock_web3.eth.gas_price = 80000000  # 0.08 gwei
    mock_web3.to_wei = lambda x, unit: int(x * 10**9) if unit == "gwei" else x

    monitor = GMXGasMonitor(
        web3=mock_web3,
        chain="arbitrum",
        config=GasMonitorConfig(gas_estimate_buffer=1.2),
    )

    tx = {"to": "0x1234", "data": "0x"}

    with patch.object(monitor, "get_native_token_price_usd", return_value=3500.0):
        estimate = monitor.estimate_transaction_gas(
            tx=tx,
            from_addr="0x1234567890123456789012345678901234567890",
        )

    assert estimate.raw_gas_limit == 375000
    assert estimate.gas_limit == 450000  # 375000 * 1.2
    assert estimate.safety_buffer == 1.2


def test_log_gas_estimate(caplog):
    """Test log_gas_estimate produces correct output."""
    mock_web3 = MagicMock()

    monitor = GMXGasMonitor(web3=mock_web3, chain="arbitrum")

    estimate = GasEstimate(
        raw_gas_limit=375000,
        gas_limit=450000,
        safety_buffer=1.2,
        gas_price_wei=80000000000,  # 80 gwei
        estimated_cost_wei=36000000000000000,  # 0.036 ETH
        estimated_cost_native=Decimal("0.036"),
        native_price_usd=3500.0,
        estimated_cost_usd=126.0,
    )

    import logging

    with caplog.at_level(logging.INFO):
        monitor.log_gas_estimate(estimate, "GMX order")

    # Check that logs contain expected information
    log_text = caplog.text
    assert "375000" in log_text  # raw estimate
    assert "1.2" in log_text  # buffer
    assert "450000" in log_text  # final estimate


def test_log_gas_usage(caplog):
    """Test log_gas_usage produces correct output."""
    mock_web3 = MagicMock()

    monitor = GMXGasMonitor(web3=mock_web3, chain="arbitrum")

    receipt = {
        "gasUsed": 387234,
        "effectiveGasPrice": 80000000000,  # 80 gwei
    }

    import logging

    with caplog.at_level(logging.INFO):
        gas_cost_native, gas_cost_usd = monitor.log_gas_usage(
            receipt=receipt,
            native_price_usd=3500.0,
            operation="GMX order",
            estimated_gas=450000,
        )

    # Check return values
    assert gas_cost_native > 0
    assert gas_cost_usd > 0

    # Check that logs contain expected information
    log_text = caplog.text
    assert "387234" in log_text  # actual gas used


# =============================================================================
# Integration tests with real RPC (requires JSON_RPC_ARBITRUM env var)
# =============================================================================


def test_get_native_token_price_usd_arbitrum(chain_name, web3_mainnet):
    """Test fetching native token price from GMX oracle on mainnet."""
    monitor = GMXGasMonitor(
        web3=web3_mainnet,
        chain=chain_name,
    )

    price = monitor.get_native_token_price_usd()

    # ETH price should be reasonable (between $100 and $100000)
    assert price is not None
    assert 100 < price < 100000
