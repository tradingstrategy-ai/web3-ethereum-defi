"""Representative curator override and vault strategy dispatch tests."""

import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.autopool.vault import AutoPoolVault
from eth_defi.erc_4626.vault_protocol.ember.vault import EmberVault
from eth_defi.erc_4626.vault_protocol.fluid.vault import FluidVault
from eth_defi.erc_4626.vault_protocol.forty_acres.vault import FortyAcresVault
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.plutus.vault import PlutusVault
from eth_defi.gmx.vault import GMXMarketVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.curator import identify_curator
from eth_defi.vault.strategy_tag import StrategyTag

# Fixed expectations from live protocol disclosures, independent of the matcher.
REVIEWED_VAULTS = (
    (1, "0x133614490896bc02c774bc3399e4db1b6d05a2ca", "morpho", "Presto USDC Prime", "presto", ("lending",)),
    (8453, "0xb038cf3e233b78225f6d350ac8319bec8457db4a", "morpho", "Birch Hill RWA USDC", "birch-hill", ("lending", "rwa", "rwa_lending")),
    (1, "0x7d4741ba166b21cf3168a9a0ea71388531c52ff7", "morpho", "Tenbin USDC", "waterline-rusd", ("fx", "lending", "rwa", "rwa_lending")),
    (1, "0xdcd0f5ab30856f28385f641580bbd85f88349124", "lagoon-finance", "Autonomous Liquidity USD", "almanak", ("algorithmic_trading", "lending", "lending_optimisation")),
    (1, "0xcb58582b0d52ce5feecb06ba9ce66598b0d57886", "lagoon-finance", "Strada USDC", "strada-digital", None),
    (1, "0xf3190a3ecc109f88e7947b849b281918c798a0c4", "ember", "Ember Third Eye", "third-eye", ("arbitrage", "carry_trade", "delta_neutral", "long_short_portfolio", "multistrategy")),
    (1, "0x9be9294722f8aad37b11a9792be2c782182cafa2", "ember", "Ember Earn", "ember", ("carry_trade", "lending", "liquidity_provider", "multistrategy")),
    (1, "0x9fb7b4477576fe5b32be4c1843afb1e55f251b33", "fluid", "Fluid USD Coin", "fluid", ("lending",)),
    (8453, "0xf42f5795d9ac7e9d757db633d693cd548cfd9169", "fluid", "Fluid USD Coin", "fluid", ("lending",)),
    (1, "0x273da948aca9261043fbdb2a857bc255ecc29012", "fluid", "Fluid Lite USD Vault", "fluid", None),
    (42161, "0x58bfc95a864e18e8f3041d2fcd3418f48393fe6a", "plutus", "Plutus Hedge Token", "plutus", ("algorithmic_trading", "multistrategy")),
    (42161, "0xf84eaa0685626f84fe17bc6c3c9eb2ac8a90d3c1", "plutus", "Plutus Dolomite vault", "plutus", ("algorithmic_trading",)),
    (1, "0x1abd0403591be494771115d74ed9e120530f356e", "auto-finance", "Anchorage/AUTOfinance anchrgUSD", "auto-finance", ("algorithmic_trading",)),
    (143, "0x288604ba0e9f08c22815eb36c2f4a49a44ee16bb", "auto-finance", "AUTOfinance monUSD", "auto-finance", ("algorithmic_trading",)),
    (43114, "0xc0485c4bafb594ae1457820fb6e5b67e8a04bcfd", "40acres", "Blackhole USDC", "40acres", ("lending",)),
    (1, "0xd362efc75ef1879f37a900823495f402cfdb0986", "morpho", "stcUSD/USDC Pawn Broker Looper", "yearn", ("lending", "lending_looping")),
    (42161, "0x00310c6d8a9f821e3fe991f4835f2ca4d87034cf", "gmx", "GM SKY [WETH-USDC]", "gmx", ("liquidity_provider", "market_making", "market_making_amm", "perpetual_futures")),
    (1, "0x2f56d106c6df739bdbb777c2fee79ffaed88d179", "erc-4626", "Arbitrum syrupUSDC/USDC Morpho Looper", "yearn", ("lending", "lending_looping")),
    (1, "0x3d2467cbf82332dbfb38997cbc4d2192694d9490", "erc-4626", "Morpho V2 Sentora PYUSD Convertor", "yearn", None),
)


@pytest.mark.parametrize("chain_id,address,protocol,name,curator", [row[:5] for row in REVIEWED_VAULTS if row[4] in {"presto", "waterline-rusd", "third-eye"}])
def test_reviewed_vault_attribution(chain_id: int, address: str, protocol: str, name: str, curator: str) -> None:
    """Resolve reviewed overrides even when cached manager metadata is stale."""
    assert identify_curator(chain_id, "", name, address.upper(), protocol, manager_name="Stale manager") == curator
    # The contract address is scoped to its deployment chain, not a global brand.
    assert identify_curator(31337, "", "Unbranded vault", address, protocol) is None


@pytest.mark.parametrize("chain_id,address,protocol,tags", [(row[0], row[1], row[2], row[5]) for row in REVIEWED_VAULTS])
def test_reviewed_strategy_resolvers(chain_id: int, address: str, protocol: str, tags: tuple[str, ...] | None) -> None:
    """Expose the source-backed classifications and protect them from mutation."""
    adapter = {
        "morpho": MorphoV1Vault,
        "lagoon-finance": LagoonVault,
        "ember": EmberVault,
        "fluid": FluidVault,
        "plutus": PlutusVault,
        "40acres": FortyAcresVault,
        "auto-finance": AutoPoolVault,
        "gmx": GMXMarketVault,
        "erc-4626": ERC4626Vault,
    }[protocol]
    vault = object.__new__(adapter)
    vault.spec = VaultSpec(chain_id=chain_id, vault_address=HexAddress(address))
    expected = {StrategyTag(tag) for tag in tags} if tags is not None else None
    actual = vault.get_strategy_tags()
    assert actual == expected
    if actual is not None:
        actual.clear()
        assert vault.get_strategy_tags() == expected


@pytest.mark.parametrize("adapter", (ERC4626Vault, AutoPoolVault, EmberVault, FluidVault, FortyAcresVault, PlutusVault, GMXMarketVault))
def test_unreviewed_strategy_stays_missing(adapter: type) -> None:
    """Native protocol names alone do not establish an individual strategy."""
    vault = object.__new__(adapter)
    vault.spec = VaultSpec(chain_id=1, vault_address=HexAddress("0x0000000000000000000000000000000000000001"))
    assert vault.get_strategy_tags() is None


def test_generic_strategy_is_chain_scoped() -> None:
    """Do not classify an unrelated deployment reusing a Yearn wrapper address."""
    vault = object.__new__(ERC4626Vault)
    vault.spec = VaultSpec(chain_id=8453, vault_address=HexAddress("0x2f56d106c6df739bdbb777c2fee79ffaed88d179"))
    assert vault.get_strategy_tags() is None


@pytest.mark.parametrize(
    "name,protocol,expected",
    (
        ("TelosC Almanak", "ipor-fusion", "telosc"),
        ("Venzo Third Eye", "morpho", None),
        ("Trust Wallet Fluid USDC", "fluid", "trust-wallet"),
        ("RockawayX Ember strategy", "ember", "rockawayx"),
        ("Presto USDC Prime", "morpho", None),
    ),
)
def test_names_do_not_extend_reviewed_scope(name: str, protocol: str, expected: str | None) -> None:
    """Protect sponsors, unrelated operators and unverified branded deployments."""
    assert identify_curator(1, "", name, "0x0000000000000000000000000000000000000001", protocol) == expected


def test_unreviewed_waterline_deployment_stays_unmatched() -> None:
    """A renamed curator record must not claim another chain's branded vault."""
    assert identify_curator(43114, "", "Waterline USDe", "0xbeeff96ed43f5aefb41af18c72fa2f9eac6dd2ed", "morpho") is None
