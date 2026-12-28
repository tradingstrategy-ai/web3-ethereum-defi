"""Pallas vault characterisation tests."""

import os
from decimal import Decimal

import pytest
from web3 import Web3

from eth_defi.erc_4626.classification import _get_hardcoded_protocol_features, create_vault_instance_autodetect  # noqa: PLC2701
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.discovery_base import DEFAULT_HARDCODED_VAULT_LEAD_SOURCES
from eth_defi.erc_4626.vault_protocol.pallas.constants import (
    ARBITRUM_CHAIN_ID,
    HYPERLIQUID_CHAIN_ID,
    PALLAS_ALPHA_FACTOR_VAULT,
    PALLAS_BASIS_FUNDING_VAULT,
    PALLAS_BASIS_TRADING_HIP_3_VAULT,
    PALLAS_DIRECTIONAL_VOLATILITY_VAULT,
    PALLAS_HARDCODED_LEADS,
)
from eth_defi.erc_4626.vault_protocol.pallas.vault import PallasVault
from eth_defi.provider.env import read_json_rpc_url
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import HYPERLIQUID_MIDNIGHT_BLOCK
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.fee import HighWaterMark, VaultFeeMode
from eth_defi.vault.strategy_tag import StrategyTag

#: Reviewed strategy tags of Pallas Basis & Funding on Arbitrum, as exported.
#: The source mapping's basis trade alias resolves to carry trade.
BASIS_FUNDING_STRATEGY_TAGS = {
    StrategyTag.algorithmic_trading,
    StrategyTag.arbitrage,
    StrategyTag.carry_trade,
    StrategyTag.delta_neutral,
    StrategyTag.funding_rate_arbitrage,
    StrategyTag.leveraged_portfolio,
    StrategyTag.long_short_portfolio,
    StrategyTag.perpetual_futures,
    StrategyTag.portfolio_3x,
}

JSON_RPC_HYPERLIQUID = os.environ.get("JSON_RPC_HYPERLIQUID")

pytestmark = [
    # Shared with other Hyperliquid characterisation tests at the canonical block.
    pytest.mark.xdist_group("fork:hyperliquid:midnight"),
]


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Return Web3 backed by the shared read-only HyperEVM fork.

    The Basis Trading HIP-3 vault existed at the canonical shared block. The
    Directional Volatility deployment is newer, so its hardcoded chain-aware
    classification is checked without trying to read code before deployment.

    :param anvil_fork_pool:
        Session-scoped shared Anvil fork registry.
    :return:
        Web3 client connected to the shared HyperEVM fork.
    """
    return anvil_fork_pool.get_web3(JSON_RPC_HYPERLIQUID, HYPERLIQUID_MIDNIGHT_BLOCK)


@pytest.mark.parametrize(
    "chain_id,address,other_chain_id",
    [
        (HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT, ARBITRUM_CHAIN_ID),
        (ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT, HYPERLIQUID_CHAIN_ID),
    ],
)
def test_pallas_hardcoded_addresses_are_chain_aware(chain_id: int, address: str, other_chain_id: int) -> None:
    """Classify each reviewed Pallas address only on its deployment chain.

    Address-only detection would allow a same-address contract on another
    network to be incorrectly labelled as Pallas. Pallas now deploys on both
    HyperEVM and Arbitrum, so each address is also checked against the other
    Pallas chain.

    :param chain_id:
        Deployment chain of the reviewed vault.
    :param address:
        Reviewed vault address.
    :param other_chain_id:
        Pallas chain on which this address is not deployed.
    :return:
        ``None``. Assertions validate the address registry.
    """
    assert _get_hardcoded_protocol_features(address, chain_id=chain_id) == {ERC4626Feature.pallas_like}
    assert _get_hardcoded_protocol_features(address, chain_id=other_chain_id) is None
    assert _get_hardcoded_protocol_features(address, chain_id=1) is None


@pytest.mark.skipif(JSON_RPC_HYPERLIQUID is None, reason="JSON_RPC_HYPERLIQUID needed to run this test")
def test_pallas_basis_trading_hip_3(web3: Web3) -> None:
    """Read the Pallas Basis Trading HIP-3 vault at the fixed shared fork block.

    This confirms the hardcoded deployment receives the Pallas adapter while
    preserving the contract's asynchronous lifecycle: no generic synchronous
    deposit or redemption capability is advertised.

    :param web3:
        Web3 client connected to the fixed HyperEVM fork.
    :return:
        ``None``. Assertions validate adapter metadata and public capability.
    """
    vault = create_vault_instance_autodetect(web3, vault_address=PALLAS_BASIS_TRADING_HIP_3_VAULT)

    assert isinstance(vault, PallasVault)
    assert vault.features == {ERC4626Feature.pallas_like}
    assert vault.get_protocol_name() == "Pallas"
    assert vault.name == "Pallas Vault Share"
    assert vault.symbol == "PALLAS"
    assert vault.denomination_token.symbol == "USD₮0"
    assert vault.fetch_minimum_deposit(HYPERLIQUID_MIDNIGHT_BLOCK) == Decimal(50)
    assert vault.get_management_fee(HYPERLIQUID_MIDNIGHT_BLOCK) == pytest.approx(0.0145)
    assert vault.get_performance_fee(HYPERLIQUID_MIDNIGHT_BLOCK) == pytest.approx(0.17)
    assert vault.get_fee_mode() is VaultFeeMode.internalised_minting
    assert vault.get_high_water_mark() is HighWaterMark.vault_shared
    assert vault.get_estimated_lock_up() is None
    assert vault.erc_7540 is False
    assert vault.get_deposit_manager_capability() is None
    assert vault.get_link() == "https://app.pallas.fund/vault/basis-trading-hip-3"
    # Handwritten copy is address-scoped; this vault has none yet.
    assert vault.description is None
    assert vault.short_description is None


def test_pallas_hardcoded_leads_are_enabled_for_default_discovery() -> None:
    """Keep reviewed Pallas deployments available to default lead discovery.

    Hardcoded leads keep the reviewed deployments available without relying on
    prior ERC-4626 activity or Pallas' custom request events.

    :return:
        ``None``. Assertion validates default discovery source registration.
    """

    assert ("Pallas", PALLAS_HARDCODED_LEADS) in DEFAULT_HARDCODED_VAULT_LEAD_SOURCES


@pytest.mark.skipif(JSON_RPC_HYPERLIQUID is None, reason="JSON_RPC_HYPERLIQUID archive provider needed")
def test_pallas_directional_vault_minimum_deposit() -> None:
    """Read the reviewed Directional request floor after its deployment."""
    web3 = create_multi_provider_web3(read_json_rpc_url(HYPERLIQUID_CHAIN_ID))
    vault = create_vault_instance_autodetect(web3, PALLAS_DIRECTIONAL_VOLATILITY_VAULT)

    assert isinstance(vault, PallasVault)
    assert vault.fetch_minimum_deposit(HYPERLIQUID_MIDNIGHT_BLOCK) is None
    assert vault.fetch_minimum_deposit(52_799_144) == Decimal(50)


def test_pallas_strategy_tags() -> None:
    """Classify only the reviewed Basis & Funding deployment.

    The other Pallas vaults and a same-address contract on another chain have
    no reviewed classification and must report missing tags.

    :return:
        ``None``. Assertions validate the adapter's tag lookup.
    """
    for spec, expected in (
        (VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT), BASIS_FUNDING_STRATEGY_TAGS),
        (VaultSpec(ARBITRUM_CHAIN_ID, Web3.to_checksum_address(PALLAS_BASIS_FUNDING_VAULT)), BASIS_FUNDING_STRATEGY_TAGS),
        (VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT), None),
        (VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_ALPHA_FACTOR_VAULT), None),
        (VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT), None),
    ):
        vault = object.__new__(PallasVault)
        vault.spec = spec
        assert vault.get_strategy_tags() == expected
