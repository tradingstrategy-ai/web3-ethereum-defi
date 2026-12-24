"""Test Aera vault metadata."""

import os
from decimal import Decimal

import flaky
import pytest
from eth_typing import HexAddress
from web3 import Web3

from eth_defi.erc_4626.classification import HARDCODED_PROTOCOLS, create_vault_instance_autodetect, detect_vault_features
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.aera.vault import AeraVault, convert_aera_tvl_fee_to_annual_management_fee
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.vault.base import VaultTechnicalRisk
from eth_defi.vault.fee import VaultFeeMode

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")

pytestmark = [
    pytest.mark.skipif(JSON_RPC_ETHEREUM is None, reason="JSON_RPC_ETHEREUM needed to run these tests"),
    pytest.mark.xdist_group("fork:ethereum:25301420"),
]

#: USDC AeraVault Strategy on Ethereum.
AERA_USDC_STRATEGY: HexAddress = "0x6593bb7272237f36444dee44df46ab3b0233a9a0"

#: WBTC strategy with a verified Yearn and Aera hook route.
AERA_WBTC_STRATEGY = HexAddress("0x8041ba598f0e656ebe80c67289efb42c09e86ae3")

#: Underlying Aera V2 vault used by the USDC strategy.
AERA_USDC_UNDERLYING_VAULT: HexAddress = "0xFA60E843a52eff94901f43ac08232b59351192cc"

#: Aera V2 documented maximum raw TVL fee per second.
AERA_MAX_RAW_TVL_FEE_PER_SECOND = 10**9

#: Annualised Aera maximum TVL fee, mapped to management fee.
EXPECTED_AERA_MAX_MANAGEMENT_FEE = 0.031536

#: Current Aera V2 TVL fee on the tested strategy, mapped to annual management fee.
EXPECTED_AERA_MANAGEMENT_FEE = 0.0

#: Current Yearn TokenizedStrategy performance fee on the tested strategy.
EXPECTED_AERA_PERFORMANCE_FEE = 0.10

#: Aera vaults currently identified by hardcoded addresses.
AERA_VAULT_ADDRESSES: set[HexAddress] = {
    "0x8041ba598f0e656ebe80c67289efb42c09e86ae3",
    "0x6593bb7272237f36444dee44df46ab3b0233a9a0",
    "0x7077ef67fe49ffb1260b893f2cd8475eeb72bbbb",
    "0x00be76740759518db9c51bc59ec1993f2ffa4648",
    "0x83cd3d0e9f027b70cb4833b5c251f6fb62cfd9b0",
}


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Share the read-only Aera fork and its warmed RPC cache."""
    return anvil_fork_pool.get_web3(JSON_RPC_ETHEREUM, 25_301_420, web3_retries=2)


def test_aera_hardcoded_addresses() -> None:
    """Check all known Aera addresses are present in hardcoded classification.

    The first Aera integration deliberately uses address-based classification.
    This test keeps the supported address set visible and prevents accidental
    removal before a generic Aera contract probe exists.

    1. Iterate through the known Aera address set
    2. Look up each address in hardcoded protocol classification
    3. Verify each address maps to the Aera feature flag
    """
    # 1. Iterate through the known Aera address set
    for address in AERA_VAULT_ADDRESSES:
        # 2. Look up each address in hardcoded protocol classification
        features = HARDCODED_PROTOCOLS[address]

        # 3. Verify each address maps to the Aera feature flag
        assert features == {ERC4626Feature.aera_like}


def test_aera_tvl_fee_annualisation() -> None:
    """Check Aera TVL fee annualisation maths with a non-zero input.

    1. Use Aera V2's documented maximum per-second TVL fee
    2. Convert the raw fee to an annual management fee
    3. Verify the annualised management fee is 3.1536%
    """
    # 1. Use Aera V2's documented maximum per-second TVL fee
    raw_fee_per_second = AERA_MAX_RAW_TVL_FEE_PER_SECOND

    # 2. Convert the raw fee to an annual management fee
    management_fee = convert_aera_tvl_fee_to_annual_management_fee(raw_fee_per_second)

    # 3. Verify the annualised management fee is 3.1536%
    assert management_fee == pytest.approx(EXPECTED_AERA_MAX_MANAGEMENT_FEE)


@flaky.flaky
def test_aera(web3: Web3) -> None:
    """Read Aera vault metadata.

    https://etherscan.io/address/0x6593bb7272237f36444dee44df46ab3b0233a9a0

    1. Detect Aera feature flags from the live fork
    2. Create the typed Aera vault adapter
    3. Verify protocol metadata, fees, risk and app link
    """
    # 1. Detect Aera feature flags from the live fork
    features = detect_vault_features(web3, AERA_USDC_STRATEGY, verbose=False)
    assert features == {ERC4626Feature.aera_like}

    # 2. Create the typed Aera vault adapter
    vault = create_vault_instance_autodetect(
        web3,
        vault_address=AERA_USDC_STRATEGY,
    )

    # 3. Verify protocol metadata, fees, risk and app link
    assert isinstance(vault, AeraVault)
    assert vault.get_protocol_name() == "Aera"
    assert vault.features == {ERC4626Feature.aera_like}
    assert vault.get_management_fee("latest") == pytest.approx(EXPECTED_AERA_MANAGEMENT_FEE)
    assert vault.get_performance_fee("latest") == pytest.approx(EXPECTED_AERA_PERFORMANCE_FEE)
    assert vault.get_risk() == VaultTechnicalRisk.severe
    assert vault.get_link() == "https://app.aera.finance/"
    assert vault.fetch_minimum_deposit(web3.eth.block_number) is None

    wbtc_vault = create_vault_instance_autodetect(web3, vault_address=AERA_WBTC_STRATEGY)
    assert isinstance(wbtc_vault, AeraVault)
    assert wbtc_vault.fetch_minimum_deposit(web3.eth.block_number) == Decimal("0.00000001")


@flaky.flaky
def test_aera_strategy_fees(web3: Web3) -> None:
    """Read Aera strategy fee data.

    Aera V2 exposes its TVL fee as a per-second fixed-point ``fee()`` on the
    underlying Aera vault. This maps to our annual management fee. The ERC-4626
    strategy wrapper exposes ``performanceFee()`` in basis points through the
    Yearn TokenizedStrategy fallback.

    1. Create the typed Aera vault adapter
    2. Read the underlying Aera V2 vault address
    3. Verify TVL/performance fees and fee accounting mode
    """
    # 1. Create the typed Aera vault adapter
    vault = create_vault_instance_autodetect(
        web3,
        vault_address=AERA_USDC_STRATEGY,
    )

    assert isinstance(vault, AeraVault)

    # 2. Read the underlying Aera V2 vault address
    assert vault.fetch_aera_vault_address("latest") == AERA_USDC_UNDERLYING_VAULT

    # 3. Verify TVL/performance fees and fee accounting mode
    assert vault.get_management_fee("latest") == pytest.approx(EXPECTED_AERA_MANAGEMENT_FEE)
    assert vault.get_performance_fee("latest") == pytest.approx(EXPECTED_AERA_PERFORMANCE_FEE)
    assert vault.get_fee_mode() == VaultFeeMode.internalised_skimming
