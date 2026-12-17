"""Exercise the Lagoon strategy refresh through the real numbered runner."""

import copy
import datetime
import json
from dataclasses import replace
from pathlib import Path

import pytest
from web3 import Web3

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.lagoon.tags import lookup_lagoon_strategy_tags
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault, LagoonVersion
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols import migration as runner

SCRIPT = "060-lagoon-strategy-tags.py"
TARGET = VaultSpec(1, "0xbb211be8664128e30c6adcd5998eca9592be272f")
NEW = VaultSpec(1, "0x5f9efcc03b95609346798596494cf9dbaf176312")
UNKNOWN = VaultSpec(1, "0x0000000000000000000000000000000000000123")
WRONG_CHAIN = VaultSpec(10, NEW.vault_address)
OTHER = VaultSpec(8453, NEW.vault_address)


@pytest.fixture
def pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """Create an isolated pipeline with stale, missing and unresolved tags.

    Non-tag fields and historical files are sentinels for repair scope.
    No provider requests or production files participate in these tests.

    :param tmp_path: Isolated runner directory.
    :param monkeypatch: Remove legacy storage overrides.
    :return: Keyword arguments for the numbered migration runner.
    """
    for key in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(key, raising=False)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    rows = {}
    timestamp = datetime.datetime(2026, 11, 10)
    for spec in (TARGET, NEW, UNKNOWN, WRONG_CHAIN, OTHER):
        detection = ERC4262VaultDetection(chain=spec.chain_id, address=spec.vault_address, first_seen_at_block=1, first_seen_at=timestamp, features={ERC4626Feature.lagoon_like}, updated_at=timestamp, deposit_count=1, redeem_count=1)
        rows[spec] = {"Protocol": "Control" if spec == OTHER else "Lagoon Finance", "_detection_data": detection, "_description": "Preserve text", "_flags": {"unofficial"}, "_manager_name": "Existing curator", "_strategy_tags": {StrategyTag.delta_neutral, StrategyTag.options}}
    rows[NEW]["_strategy_tags"] = None
    VaultDatabase(rows=rows, last_scanned_block={1: 123}).write(data_dir / "vault-metadata-db.pickle")
    for name in ("vault-prices-1h.parquet", "reader-state.pickle", "timestamps.duckdb"):
        (data_dir / name).write_bytes(b"Preserve historical bytes")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    script = next(item for item in runner.discover_migrations() if item.name == SCRIPT)
    (scripts / SCRIPT).write_bytes(script.source)
    return {"data_dir": data_dir, "scripts_dir": scripts, "provenance": {"in_docker": False}}


def test_lagoon_strategy_preview_apply_and_idempotency(pipeline: dict) -> None:
    """Preview is read only; apply changes only reviewed existing tag fields.

    The repair replaces stale classifications, fills missing tags, preserves
    unresolved/manual and other-protocol rows, and is safe to repeat.

    :param pipeline: Isolated numbered-runner arguments.
    :return: ``None`` after checking metadata and historical byte preservation.
    """
    data_dir = pipeline["data_dir"]
    path = data_dir / "vault-metadata-db.pickle"
    before = copy.deepcopy(VaultDatabase.read(path))
    before_files = {p.name: p.read_bytes() for p in data_dir.iterdir()}
    assert runner.run_pending_migrations(dry_run=True, **pipeline) == [SCRIPT]
    assert {p.name: p.read_bytes() for p in data_dir.iterdir()} == before_files
    assert runner.run_pending_migrations(dry_run=False, **pipeline) == [SCRIPT]
    expected = copy.deepcopy(before.rows)
    for spec in (TARGET, NEW):
        expected[spec]["_strategy_tags"] = lookup_lagoon_strategy_tags(spec.chain_id, spec.vault_address)
    after = VaultDatabase.read(path)
    assert after.rows == expected
    assert after.last_scanned_block == before.last_scanned_block
    for name, content in before_files.items():
        if name != path.name:
            assert (data_dir / name).read_bytes() == content
    report = json.loads((data_dir / "migration.json").read_text())[SCRIPT]["other_data"]
    assert report["updated_fields"] == 2
    assert report["unresolved_rows"] == 2
    assert runner.run_pending_migrations(dry_run=False, **pipeline) == []
    (data_dir / "migration.json").unlink()
    assert runner.run_pending_migrations(dry_run=False, **pipeline) == [SCRIPT]
    assert VaultDatabase.read(path).rows == expected


@pytest.mark.parametrize("features", [None, {ERC4626Feature.morpho_like}, {ERC4626Feature.mellow_like, ERC4626Feature.lagoon_like}, {ERC4626Feature.hypercore_native, ERC4626Feature.lagoon_like}])
def test_lagoon_strategy_invalid_detection_fails(pipeline: dict, features: set[ERC4626Feature] | None) -> None:
    """A known classification must not silently skip incompatible detection.

    An earlier-priority adapter must not supply unrelated tags even when the
    persisted feature set also contains Lagoon.

    :param pipeline: Isolated numbered-runner arguments.
    :param features: Missing or incompatible persisted detection evidence.
    :return: ``None`` after verifying an atomic failure.
    """
    path = pipeline["data_dir"] / "vault-metadata-db.pickle"
    database = VaultDatabase.read(path)
    if features is None:
        database.rows[TARGET].pop("_detection_data")
    else:
        database.rows[TARGET]["_detection_data"] = replace(database.rows[TARGET]["_detection_data"], features=features)
    database.write(path)
    before = path.read_bytes()
    expected_error = "incompatible adapter" if features and ERC4626Feature.lagoon_like in features else "lacks Lagoon adapter detection"
    with pytest.raises(ValueError, match=expected_error):
        runner.run_pending_migrations(dry_run=False, **pipeline)
    assert path.read_bytes() == before


def test_lagoon_lending_tag_refresh(pipeline: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """Check the corrected adapter tags and the persisted lending removal.

    Preview must leave the database untouched. Apply must preserve independent
    annotations, the borrowing loop and a deployment on another chain.

    :param pipeline: Disposable metadata and numbered runner directories.
    :param monkeypatch: Avoid the Lagoon contract version network probe.
    :return: None after verifying the scanner and migrated metadata.
    """
    monkeypatch.setattr(LagoonVault, "fetch_version", lambda self: LagoonVersion.legacy)
    mixed = {StrategyTag.arbitrage, StrategyTag.liquidity_provider, StrategyTag.multistrategy}
    neutral = mixed | {StrategyTag.delta_neutral}
    syntropia = neutral | {StrategyTag.algorithmic_trading}
    expected = {
        VaultSpec(1, "0x01f461a0bbb218bc1943aa027c5bbc424391e541"): neutral | {StrategyTag.funding_rate_arbitrage, StrategyTag.perpetual_futures},
        VaultSpec(1, "0x03d1ec0d01b659b89a87eabb56e4af5cb6e14bfc"): mixed | {StrategyTag.discretionary_trading},
        VaultSpec(1, "0x1b2cb79a4564206f53ba80b4d780f251b4ae6765"): syntropia,
        VaultSpec(1, "0x8df3deba711ae4a9af16cbca5e4fbb1402f036d5"): syntropia | {StrategyTag.lending_looping},
        VaultSpec(1, "0xd17049ed25d8f99fe3bfd10cef2263da9995cfd8"): syntropia,
    }
    script = next(item for item in runner.discover_migrations() if item.name == "139-lagoon-lending-tags.py")
    scripts = pipeline["scripts_dir"]
    (scripts / SCRIPT).unlink()
    (scripts / script.name).write_bytes(script.source)

    path = pipeline["data_dir"] / "vault-metadata-db.pickle"
    database = VaultDatabase.read(path)
    template = database.rows[TARGET]
    other_chain = VaultSpec(8453, next(iter(expected)).vault_address)
    assert LagoonVault(Web3(), other_chain).get_strategy_tags() is None
    for spec, tags in expected.items():
        assert LagoonVault(Web3(), spec).get_strategy_tags() == tags
    for spec, tags in (expected | {other_chain: set()}).items():
        detection = replace(template["_detection_data"], address=spec.vault_address, chain=spec.chain_id)
        database.rows[spec] = dict(template, _detection_data=detection, _strategy_tags=tags | {StrategyTag.lending, StrategyTag.podcast_available})
    database.write(path)
    before = path.read_bytes()
    assert runner.run_pending_migrations(dry_run=True, **pipeline) == [script.name]
    assert path.read_bytes() == before
    assert runner.run_pending_migrations(dry_run=False, **pipeline) == [script.name]
    for spec in expected:
        database.rows[spec]["_strategy_tags"].remove(StrategyTag.lending)
    assert VaultDatabase.read(path).rows == database.rows
    assert runner.run_pending_migrations(dry_run=True, **pipeline) == []


def test_lagoon_strategy_additions(pipeline: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """Apply the additive review to missing tags and a mixed lending mandate.

    Use the same address on Ethereum to check that DeTrade's RWA allocation
    is confined to its Base deployment. Keep existing editorial annotations.

    :param pipeline: Temporary runner configuration and metadata.
    :param monkeypatch: Disable version detection for local adapter lookups.
    :return: None after verifying the adapter, preview and applied rows.
    """
    monkeypatch.setattr(LagoonVault, "fetch_version", lambda self: LagoonVersion.legacy)
    detrade = VaultSpec(8453, "0x8092ca384d44260ea4feaf7457b629b8dc6f88f0")
    usual = VaultSpec(1, detrade.vault_address)
    expected = {
        detrade: {StrategyTag.amm, StrategyTag.carry_trade, StrategyTag.lending, StrategyTag.lending_looping, StrategyTag.lending_optimisation, StrategyTag.liquidity_provider, StrategyTag.multistrategy, StrategyTag.discretionary_trading, StrategyTag.rwa},
        VaultSpec(1, "0x9ff1883ec71d6f6990cb50575cce8ee83f9b8fed"): {StrategyTag.discretionary_trading, StrategyTag.lending_looping, StrategyTag.multistrategy, StrategyTag.rwa},
        VaultSpec(5042, "0x9b5126ad8cfdb216eaec3bd54a2ec3b01f742e27"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
        VaultSpec(8453, "0x06e8b5fde792d74fd2112ece0c2c3f1e5b42f394"): {StrategyTag.delta_neutral, StrategyTag.fx},
        VaultSpec(999, "0x706741d8b6934e3fa7195a55efd97305f9d9d0ef"): {StrategyTag.algorithmic_trading},
        VaultSpec(999, "0xf38760cf03b1271746bdc4628e811d8e9c4eb09e"): {StrategyTag.algorithmic_trading, StrategyTag.long_short_portfolio, StrategyTag.mean_reversion, StrategyTag.multistrategy, StrategyTag.perpetual_futures, StrategyTag.statistical_arbitrage, StrategyTag.trend_following},
    }
    script = next(item for item in runner.discover_migrations() if item.name == "140-lagoon-strategy-additions.py")
    scripts = pipeline["scripts_dir"]
    (scripts / SCRIPT).unlink()
    (scripts / script.name).write_bytes(script.source)
    path = pipeline["data_dir"] / "vault-metadata-db.pickle"
    database = VaultDatabase.read(path)
    template = database.rows[TARGET]
    for spec in (*expected, usual):
        detection = replace(template["_detection_data"], address=spec.vault_address, chain=spec.chain_id)
        database.rows[spec] = dict(template, _detection_data=detection, _strategy_tags=None)
    database.rows[detrade]["_strategy_tags"] = {StrategyTag.lending, StrategyTag.podcast_available}
    database.write(path)
    before = path.read_bytes()
    assert runner.run_pending_migrations(dry_run=True, **pipeline) == [script.name]
    assert path.read_bytes() == before
    assert runner.run_pending_migrations(dry_run=False, **pipeline) == [script.name]
    for spec, tags in expected.items():
        assert LagoonVault(Web3(), spec).get_strategy_tags() == tags
        database.rows[spec]["_strategy_tags"] = tags
    database.rows[detrade]["_strategy_tags"].add(StrategyTag.podcast_available)
    assert VaultDatabase.read(path).rows == database.rows
