"""Tests for maintained vault strategy classifications."""

from collections.abc import Callable
from types import SimpleNamespace

import pytest
from eth_typing import HexAddress

from eth_defi.enzyme.onyx_vault import EnzymeVault
from eth_defi.erc_4626.vault_protocol.accountable.vault import AccountableVault
from eth_defi.erc_4626.vault_protocol.axis.constants import AXIS_ETHEREUM_STAKED_USDX_VAULT
from eth_defi.erc_4626.vault_protocol.axis.vault import AxisVault
from eth_defi.erc_4626.vault_protocol.ethena.vault import EthenaVault
from eth_defi.erc_4626.vault_protocol.t3tris.vault import T3trisVault
from eth_defi.erc_4626.vault_protocol.yieldnest.vault import YNRWAX_VAULT_ADDRESS, YieldNestVault
from eth_defi.midas.vault import MidasVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag


def test_staked_usde_strategy_tags() -> None:
    """Staked USDe returns its automated delta-neutral carry tags."""
    vault = object.__new__(EthenaVault)
    vault.vault_address = HexAddress("0x9d39a5de30e57443bff2a8307a4256c8797a3497")

    assert vault.get_strategy_tags() == {
        StrategyTag.algorithmic_trading,
        StrategyTag.carry_trade,
        StrategyTag.delta_neutral,
        StrategyTag.funding_rate_arbitrage,
        StrategyTag.perpetual_futures,
    }

    vault.vault_address = HexAddress("0x0000000000000000000000000000000000000000")
    assert vault.get_strategy_tags() is None


def test_yieldnest_strategy_tags() -> None:
    """YieldNest's RWA lending vault returns both relevant strategy tags."""
    vault = object.__new__(YieldNestVault)
    vault.vault_address = YNRWAX_VAULT_ADDRESS

    assert vault.get_strategy_tags() == {StrategyTag.rwa, StrategyTag.rwa_lending}


def test_axis_staked_usdx_strategy_tags() -> None:
    """Axis StakedUSDx V2 returns its documented market-neutral strategy tags."""
    vault = object.__new__(AxisVault)
    vault.vault_address = AXIS_ETHEREUM_STAKED_USDX_VAULT

    assert vault.get_strategy_tags() == {
        StrategyTag.arbitrage,
        StrategyTag.delta_neutral,
        StrategyTag.funding_rate_arbitrage,
        StrategyTag.multistrategy,
        StrategyTag.perpetual_futures,
    }

    vault.vault_address = HexAddress("0x0000000000000000000000000000000000000000")
    assert vault.get_strategy_tags() is None


def test_opalaccess_liquidstone_strategy_tags() -> None:
    """Return researched RWA-credit tags and Enzyme's default classification."""

    vault = object.__new__(EnzymeVault)
    vault.spec = VaultSpec(chain_id=8453, vault_address=HexAddress("0x1B6d1EDf854CA5d8A7c32DDb79C24B117eBc6433"))

    tags = vault.get_strategy_tags()

    assert tags == {
        StrategyTag.discretionary_trading,
        StrategyTag.multistrategy,
        StrategyTag.rwa,
        StrategyTag.rwa_credit,
    }

    assert tags is not None
    tags.add(StrategyTag.carry_trade)
    assert vault.get_strategy_tags() == {
        StrategyTag.discretionary_trading,
        StrategyTag.multistrategy,
        StrategyTag.rwa,
        StrategyTag.rwa_credit,
    }


@pytest.mark.parametrize(
    ("resolver", "chain_id", "address"),
    (
        (AccountableVault.get_strategy_tags, 1, "0x99351baed3d8ab544ccb08af96a105910fda71e7"),
        (MidasVault.get_strategy_tags, 1, "0x827ce7e8e35861d9ac7fe002755767b695a5594a"),
        (T3trisVault.get_strategy_tags, 4663, "0x5b93dd3eb7fd224565498045f5e1a2ebda49e672"),
    ),
)
def test_morini_capital_adapters_return_fx_strategy_tag(
    resolver: Callable[[object], set[StrategyTag] | None],
    chain_id: int,
    address: str,
) -> None:
    """Non-Morpho Morini products expose FX through their scan adapters."""

    vault = SimpleNamespace(chain_id=chain_id, address=HexAddress(address))

    expected = {StrategyTag.fx}
    if resolver is AccountableVault.get_strategy_tags:
        expected |= {StrategyTag.arbitrage, StrategyTag.delta_neutral, StrategyTag.market_making, StrategyTag.carry_trade}
    assert resolver(vault) == expected


def test_accountable_glasgow_cosmic_strategy_tags() -> None:
    """Classify Ryllo's receivables-backed lending without RPC calls.

    Address casing must not affect lookup, and modifying a returned set
    must not change the maintained classification for later readers.

    :return:
        ``None``. Assertions validate the exact classification and isolation.
    """
    vault = SimpleNamespace(chain_id=143, address=HexAddress("0x899e270Df335287f687FdAC8a9089059B042044f"))
    expected = {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending}

    tags = AccountableVault.get_strategy_tags(vault)
    assert tags == expected
    tags.clear()
    assert AccountableVault.get_strategy_tags(vault) == expected


@pytest.mark.parametrize(
    ("chain_id", "address"),
    ((143, "0x0000000000000000000000000000000000000000"),),
)
def test_accountable_unmapped_strategy_tags(chain_id: int, address: str) -> None:
    """Keep unrelated deployments and unreviewed vaults unclassified.

    The Glasgow Cosmic classification applies only to its Monad deployment.

    :param chain_id:
        Chain identifier for the candidate deployment.
    :param address:
        Candidate vault address.
    :return:
        ``None``. Assertions validate missing-information behaviour.
    """
    vault = SimpleNamespace(chain_id=chain_id, address=HexAddress(address))
    assert AccountableVault.get_strategy_tags(vault) is None
