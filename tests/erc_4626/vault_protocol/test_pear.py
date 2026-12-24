"""Regression tests for Pear classification and scanner integration."""

import datetime
import os
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import eth_abi
import pytest
from eth_typing import HexAddress
from web3.exceptions import BadFunctionCallOutput

from eth_defi.erc_4626 import classification, scan
from eth_defi.erc_4626.classification import create_vault_instance, probe_vaults
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.pear.constants import PEAR_CHAIN_ID, PEAR_VAULT_FACTORY
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositPermission
from eth_defi.vault.exception import UnsupportedVaultProtocol
from eth_defi.vault.fee import FeeData, HighWaterMark, VaultFeeMode
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols import migration as runner

AGENT_PEAR = HexAddress("0x65c9f4665c7d9ce96f53aafc67796dcad46f4096")
EMPORIUM_VENTURES = HexAddress("0xd38a67a4f54a9b4286d72f08440485a395ddfa70")
LONGEVITY = HexAddress("0x69f2ed780a4cec49e552dbcd35a60f41368bc362")
PEAR_FEATURES = {ERC4626Feature.pear_like}
PEAR_COMMON_TAGS = {StrategyTag.long_short_portfolio, StrategyTag.perpetual_futures}
PEAR_UNSUPPORTED_CAPABILITY = {
    "can_deposit": False,
    "can_redeem": False,
    "deposit_unsupported_reason": "pear_unverified_contract_source",
    "redemption_unsupported_reason": "pear_unverified_contract_source",
}

#: Use a post-launch fork because the shared HyperEVM midnight block is too early.
PEAR_FORK_BLOCK = 51_750_000


def test_pear_classifies_standard_leads_without_historical_conversion(monkeypatch: pytest.MonkeyPatch) -> None:
    """A matching factory identifies Pear on HyperEVM despite failed conversion."""

    def classify(factory: str, chain_id: int) -> set[ERC4626Feature]:
        """Classify probe results with failed conversions and one factory word."""
        word = eth_abi.encode(["address"], [factory])

        def read_probes(_chain: int, _factory: object, calls: list[EncodedCall], **_kwargs: object) -> Iterator[EncodedCallResult]:
            """Return only a successful factory observation for this candidate."""
            assert any(call.func_name == "pear_factory" for call in calls) == (chain_id == PEAR_CHAIN_ID)
            for call in calls:
                matched = call.func_name == "pear_factory"
                yield EncodedCallResult(call=call, success=matched, result=word if matched else b"", block_identifier=PEAR_FORK_BLOCK)

        monkeypatch.setattr(classification, "read_multicall_chunked", read_probes)
        (result,) = probe_vaults(chain_id, SimpleNamespace(), [AGENT_PEAR], block_identifier=PEAR_FORK_BLOCK)
        return result.features

    assert classify(PEAR_VAULT_FACTORY, PEAR_CHAIN_ID) == PEAR_FEATURES
    assert classify("0x" + "11" * 20, PEAR_CHAIN_ID) == {ERC4626Feature.broken}
    assert classify(PEAR_VAULT_FACTORY, 1) == {ERC4626Feature.broken}


@pytest.mark.parametrize(("current_state", "expected_block"), [(True, "latest"), (False, PEAR_FORK_BLOCK)])
def test_pear_metadata_keeps_historical_block_pinned(monkeypatch: pytest.MonkeyPatch, *, current_state: bool, expected_block: int | str) -> None:
    """Only live metadata uses the latest tag, so historical requests stay pinned."""
    first_seen = datetime.datetime.fromisoformat("2026-09-14")
    detection = ERC4262VaultDetection(PEAR_CHAIN_ID, AGENT_PEAR, 45_896_885, first_seen, PEAR_FEATURES, first_seen, 6, 0)
    web3 = SimpleNamespace()
    scanner = Mock(return_value={})
    monkeypatch.setattr(scan, "create_vault_scan_record", scanner)
    monkeypatch.setattr(scan, "_metadata_worker_cache", SimpleNamespace(token_cache={}))
    assert scan.fetch_vault_scan_record_in_worker(lambda: web3, detection, PEAR_FORK_BLOCK, current_state=current_state) == {}
    scanner.assert_called_once_with(web3, detection, expected_block, token_cache={})


@pytest.mark.skipif(not os.environ.get("JSON_RPC_HYPERLIQUID"), reason="JSON_RPC_HYPERLIQUID is needed for the Pear fee reads")
@pytest.mark.xdist_group("fork:hyperliquid:51750000")
def test_pear_fee_scale(anvil_fork_pool: AnvilForkPool) -> None:
    """Read exact deployed fees through the read-only adapter."""
    web3 = anvil_fork_pool.get_web3(os.environ["JSON_RPC_HYPERLIQUID"], PEAR_FORK_BLOCK)
    agent = create_vault_instance(web3, AGENT_PEAR, features=PEAR_FEATURES, default_block_identifier=PEAR_FORK_BLOCK)
    longevity = create_vault_instance(web3, LONGEVITY, features=PEAR_FEATURES)
    assert agent.get_protocol_name() == "Pear"
    fees = agent.get_fee_data(PEAR_FORK_BLOCK)
    assert fees.fee_mode is VaultFeeMode.externalised
    assert agent.get_high_water_mark() is HighWaterMark.investor_level
    assert (fees.management, fees.performance, fees.deposit, fees.withdraw) == pytest.approx((0, 0.2, 0, 0))
    assert agent.fetch_scan_record_extra_data() == {
        "_pear": {
            "hypercore_address": "0x2e9d9f8bc560c3eafa336d774c14c196a6af6500",
            "minimum_withdrawal_fee": Decimal("0.001"),
        },
    }
    assert longevity.get_performance_fee(PEAR_FORK_BLOCK) == pytest.approx(0.08)
    assert longevity.get_withdraw_fee(PEAR_FORK_BLOCK) == pytest.approx(0.01)


def test_pear_deposits_are_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    """Block execution and preserve the scanner status when the vault's NAV call fails."""
    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=PEAR_CHAIN_ID))
    vault = create_vault_instance(web3, AGENT_PEAR, features=PEAR_FEATURES)
    assert scan.fetch_deposit_permission(vault) is VaultDepositPermission.unsupported_protocol
    assert vault.get_deposit_manager_capability().as_initial_public_schema() == PEAR_UNSUPPORTED_CAPABILITY
    assert vault.fetch_minimum_deposit() is None
    assert not vault.supports_generic_deposit_manager()
    with pytest.raises(UnsupportedVaultProtocol, match="verified source and a transaction ABI"):
        vault.get_deposit_manager()

    now = datetime.datetime(2026, 12, 7)
    detection = ERC4262VaultDetection(PEAR_CHAIN_ID, AGENT_PEAR, 45_896_885, now, PEAR_FEATURES, now, 6, 0)
    monkeypatch.setattr(type(vault), "get_fee_data", Mock(return_value=scan.BROKEN_FEE_DATA))
    monkeypatch.setattr(type(vault), "fetch_total_assets", Mock(side_effect=BadFunctionCallOutput("NAV unavailable")))

    record = scan.create_vault_scan_record(web3, detection, "latest", token_cache={})
    assert record["Name"] == "<broken: BadFunctionCallOutput>"
    assert record["_deposit_permission"] == VaultDepositPermission.unsupported_protocol.value


def test_pear_unsupported_deposit_migration(tmp_path: Path) -> None:
    """Refresh saved Pear execution fields and preserve unrelated vaults and valuations."""
    spec = VaultSpec(PEAR_CHAIN_ID, AGENT_PEAR)
    other_chain = VaultSpec(1, AGENT_PEAR)
    other_vault = VaultSpec(PEAR_CHAIN_ID, "0x0000000000000000000000000000000000000001")
    now = datetime.datetime(2026, 12, 7)
    rows = {
        target: {
            "_detection_data": ERC4262VaultDetection(
                target.chain_id,
                target.vault_address,
                45_896_885,
                now,
                set() if target == other_vault else PEAR_FEATURES,
                now,
                6,
                0,
            ),
            "_deposit_permission": "unknown",
            "_deposit_manager": None,
            "NAV": 100,
        }
        for target in (spec, other_chain, other_vault)
    }
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows).write(path)
    before = path.read_bytes()
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    migration = next(item for item in runner.discover_migrations() if item.name == "129-pear-unsupported-deposits.py")
    (scripts / migration.name).write_bytes(migration.source)

    assert runner.run_pending_migrations(data_dir=data_dir, scripts_dir=scripts) == [migration.name]
    assert path.read_bytes() == before
    assert runner.run_pending_migrations(data_dir=data_dir, scripts_dir=scripts, dry_run=False, provenance={}) == [migration.name]
    assert VaultDatabase.read(path).rows == {
        **rows,
        spec: {
            **rows[spec],
            "_deposit_permission": "unsupported_protocol",
            "_deposit_manager": PEAR_UNSUPPORTED_CAPABILITY,
        },
    }


def test_pear_reviewed_strategy_tags() -> None:
    """Resolve distinct strategies by deployment and keep unreviewed routes untagged."""
    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=PEAR_CHAIN_ID))
    agent = create_vault_instance(web3, AGENT_PEAR, features=PEAR_FEATURES)
    valkyria = create_vault_instance(web3, "0xdf6917ee9a2d9b34075bb099a0a1e955bcfcdf84", features=PEAR_FEATURES)
    assert agent.get_strategy_tags() == PEAR_COMMON_TAGS | {
        StrategyTag.algorithmic_trading,
        StrategyTag.arbitrage,
        StrategyTag.delta_neutral,
        StrategyTag.mean_reversion,
        StrategyTag.pair_trading,
        StrategyTag.statistical_arbitrage,
    }
    assert valkyria.get_strategy_tags() == PEAR_COMMON_TAGS | {
        StrategyTag.delta_neutral,
        StrategyTag.directional_trading,
        StrategyTag.discretionary_trading,
        StrategyTag.pair_trading,
    }

    ethereum = SimpleNamespace(eth=SimpleNamespace(chain_id=1))
    other_chain = create_vault_instance(ethereum, AGENT_PEAR, features=PEAR_FEATURES)
    unreviewed = create_vault_instance(web3, "0xd9c45133b7506735bfc242f7a7940c23a16f7132", features=PEAR_FEATURES)
    assert other_chain.get_strategy_tags() is None
    assert unreviewed.get_strategy_tags() is None


@pytest.mark.parametrize(
    ("script_name", "address", "old_specific_tags", "expected_specific_tags"),
    [
        ("100-pear-strategy-tags.py", LONGEVITY, {StrategyTag.discretionary_trading}, {StrategyTag.discretionary_trading, StrategyTag.pair_trading}),
        (
            "102-pear-remove-index-tag.py",
            EMPORIUM_VENTURES,
            {StrategyTag.algorithmic_trading, StrategyTag.delta_neutral, StrategyTag.index},
            {StrategyTag.algorithmic_trading, StrategyTag.delta_neutral},
        ),
    ],
)
def test_pear_strategy_tag_migration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script_name: str,
    address: HexAddress,
    old_specific_tags: set[StrategyTag],
    expected_specific_tags: set[StrategyTag],
) -> None:
    """Preview and apply the Pear tag refresh to an isolated catalogue.

    The existing Pear deployment receives its corrected categories. A
    same-address row on another chain retains the full original metadata.

    :param tmp_path: Temporary metadata database, scripts and journal.
    :param monkeypatch: Fixture used to remove metadata path overrides.
    :param script_name: Numbered migration to run in isolation.
    :param address: HyperEVM address targeted by the migration.
    :param old_specific_tags: Persisted categories beyond the shared Pear tags.
    :param expected_specific_tags: Expected categories beyond the shared tags.
    """
    for variable in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(variable, raising=False)
    now = datetime.datetime.fromisoformat("2026-11-20")
    pear = VaultSpec(PEAR_CHAIN_ID, address)
    unrelated = VaultSpec(1, address)
    old_tags = old_specific_tags | PEAR_COMMON_TAGS
    rows = {
        spec: {
            "Protocol": "Pear",
            "_detection_data": ERC4262VaultDetection(spec.chain_id, spec.vault_address, 50_802_226, now, PEAR_FEATURES, now, 6, 0),
            "_strategy_tags": old_tags.copy(),
            "NAV": 42,
        }
        for spec in (pear, unrelated)
    }
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows).write(path)
    before = path.read_bytes()
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = next(spec for spec in runner.discover_migrations() if spec.name == script_name)
    (scripts_dir / script.name).write_bytes(script.source)
    options = {"data_dir": data_dir, "scripts_dir": scripts_dir, "provenance": {"in_docker": False}}

    runner.run_pending_migrations(dry_run=True, **options)
    assert path.read_bytes() == before
    runner.run_pending_migrations(dry_run=False, **options)
    updated = VaultDatabase.read(path).rows
    assert updated[pear] == rows[pear] | {"_strategy_tags": expected_specific_tags | PEAR_COMMON_TAGS}
    assert updated[unrelated] == rows[unrelated]


def test_high_water_mark_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Refresh saved Pear and Lagoon classifications while preserving fee rates.

    The former Lagoon mode is corrected alongside the Pear metadata. A
    same-address Pear row on another chain retains its metadata. Preview
    leaves the catalogue file byte-for-byte intact.

    :param tmp_path: Isolated catalogue, migration journal and script copy.
    :param monkeypatch: Fixture used to remove metadata path overrides.
    """
    for variable in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(variable, raising=False)
    now = datetime.datetime.fromisoformat("2026-11-24")
    pear = VaultSpec(PEAR_CHAIN_ID, AGENT_PEAR)
    unrelated = VaultSpec(1, AGENT_PEAR)
    lagoon = VaultSpec(1, "0x0000000000000000000000000000000000000001")
    fees = FeeData(fee_mode=None, management=0, performance=0.2, deposit=0, withdraw=0)
    rows = {
        spec: {
            "Protocol": protocol,
            "_detection_data": ERC4262VaultDetection(spec.chain_id, spec.vault_address, 0, now, features, now, 1, 0),
            "_fees": fees,
            "NAV": 42,
        }
        for spec, protocol, features in ((pear, "Pear", PEAR_FEATURES), (lagoon, "Lagoon Finance", {ERC4626Feature.lagoon_like}), (unrelated, "Pear", PEAR_FEATURES))
    }
    rows[lagoon]["_fees"] = replace(fees, fee_mode=VaultFeeMode.externalised)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows).write(path)
    before = path.read_bytes()
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = next(spec for spec in runner.discover_migrations() if spec.name == "107-vault-high-water-marks.py")
    (scripts_dir / script.name).write_bytes(script.source)
    options = {"data_dir": data_dir, "scripts_dir": scripts_dir, "provenance": {"in_docker": False}}

    runner.run_pending_migrations(dry_run=True, **options)
    assert path.read_bytes() == before
    runner.run_pending_migrations(dry_run=False, **options)
    updated = VaultDatabase.read(path).rows
    assert updated[pear] == rows[pear] | {"_high_water_mark": HighWaterMark.investor_level, "_fees": replace(fees, fee_mode=VaultFeeMode.externalised)}
    assert updated[lagoon] == rows[lagoon] | {"_high_water_mark": HighWaterMark.vault_shared, "_fees": replace(fees, fee_mode=VaultFeeMode.internalised_minting)}
    assert updated[unrelated] == rows[unrelated]
