"""Test bounded per-chain vault lead-discovery state."""

import datetime
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from eth_typing import HexAddress

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626 import lead_discovery_state
from eth_defi.erc_4626.classification import create_vault_classifier_signature, is_hardcoded_vault
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.discovery_base import LeadScanReport, PotentialVaultMatch
from eth_defi.erc_4626.lead_discovery_state import (
    LEGACY_VAULT_CLASSIFIER_SIGNATURE,
    VAULT_METADATA_REFRESH_VERSION,
    LeadDiscoveryState,
    create_lead_discovery_signature,
    get_lead_discovery_state_path,
    hash_function_source,
    load_lead_discovery_state,
    save_lead_discovery_state,
    validate_lead_discovery_state,
)
from eth_defi.erc_4626.lead_scan_core import scan_leads
from eth_defi.erc_4626.vault_protocol.alphaprimer.constants import ALPHAPRIMER_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.pallas.constants import PALLAS_BASIS_FUNDING_VAULT
from eth_defi.gmx.vault_sync import GMXVaultCatalogueSyncResult
from eth_defi.vault import scan_all_chains
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.rpc_scan_state import load_rpc_scan_state, save_rpc_scan_state
from eth_defi.vault.scan_all_chains import ChainConfig
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations
from eth_defi.yield_basis.vault_catalog import YieldBasisScanPreparation

LAST_CACHED_BLOCK = 456
FULL_SCAN_BLOCK = 789


def _isolate_yield_basis_pre_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep lead-cache tests independent of YieldBasis contract reads.

    :param monkeypatch:
        Pytest monkeypatch fixture used to replace the protocol pre-scan.
    :return:
        None.
    """

    monkeypatch.setattr(scan_all_chains, "get_almost_latest_block_number", lambda _web3: FULL_SCAN_BLOCK)
    monkeypatch.setattr(
        scan_all_chains,
        "fetch_yield_basis_scan_preparation",
        lambda _web3, block_number: YieldBasisScanPreparation(1, block_number, False, None, (), ("not exercised by lead-cache test",)),
    )


def test_function_source_hash_ignores_name_and_docstring() -> None:
    """Equivalent documented functions receive the same source digest."""

    def first(value: int) -> int:
        """First description."""
        return value + 1

    def second(value: int) -> int:
        """Second description."""
        return value + 1

    def changed(value: int) -> int:
        """Same signature but different behaviour."""
        return value + 2

    assert hash_function_source(first) == hash_function_source(second)
    assert hash_function_source(first) != hash_function_source(changed)


def test_signature_includes_metadata_refresh_version_and_enabled_chain_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The signature records metadata semantics alongside enabled chain scope.

    1. Create signatures with distinct enabled-chain configurations.
    2. Confirm the persisted diagnostics include the metadata refresh version.
    3. Confirm a metadata-version bump changes the signature.
    """

    # 1. Create signatures with distinct enabled-chain configurations.
    original_signature, original_configuration = create_lead_discovery_signature([("Ethereum", "JSON_RPC_ETHEREUM")])
    changed_signature, changed_configuration = create_lead_discovery_signature([("Ethereum", "JSON_RPC_ETHEREUM"), ("Base", "JSON_RPC_BASE")])

    # 2. Confirm the persisted diagnostics include the metadata refresh version.
    assert original_signature != changed_signature
    assert original_configuration["vault_metadata_refresh_version"] == VAULT_METADATA_REFRESH_VERSION
    assert original_configuration["enabled_chains"] == [{"name": "Ethereum", "rpc_environment_variable": "JSON_RPC_ETHEREUM"}]
    assert changed_configuration["enabled_chains"][0]["name"] == "Base"
    assert original_configuration["vault_classifier_signature"] == create_vault_classifier_signature()
    with monkeypatch.context() as classifier_patch:
        classifier_patch.setattr(lead_discovery_state, "create_vault_classifier_signature", lambda: "new Arc probe")
        classifier_signature, _ = create_lead_discovery_signature([("Ethereum", "JSON_RPC_ETHEREUM")])
    assert classifier_signature != original_signature

    # 3. Confirm a metadata-version bump changes the signature.
    with monkeypatch.context() as metadata_version_patch:
        metadata_version_patch.setattr(lead_discovery_state, "VAULT_METADATA_REFRESH_VERSION", VAULT_METADATA_REFRESH_VERSION + 1)
        refreshed_signature, refreshed_configuration = create_lead_discovery_signature([("Ethereum", "JSON_RPC_ETHEREUM")])
    assert refreshed_signature != original_signature
    assert refreshed_configuration["vault_metadata_refresh_version"] == VAULT_METADATA_REFRESH_VERSION + 1


def test_state_round_trip_and_timeout_validation(tmp_path: Path) -> None:
    """Persisted state is valid only with matching cache inputs and age."""

    path = get_lead_discovery_state_path(tmp_path, 1)
    signature = "signature"
    now = native_datetime_utc_now()
    state = LeadDiscoveryState(
        chain_id=1,
        signature=signature,
        signature_configuration={"enabled_chains": []},
        completed_at=now - datetime.timedelta(days=6),
        completed_block=123,
    )
    save_lead_discovery_state(state, path)

    loaded, reason = load_lead_discovery_state(path)
    assert reason is None
    assert loaded == state
    assert validate_lead_discovery_state(loaded, 1, signature, now, datetime.timedelta(days=7), has_metadata_cursor=True) is None
    assert "expired" in validate_lead_discovery_state(loaded, 1, signature, now, datetime.timedelta(days=5), has_metadata_cursor=True)
    assert "signature changed" in validate_lead_discovery_state(loaded, 1, "different", now, datetime.timedelta(days=7), has_metadata_cursor=True)
    assert "no discovery cursor" in validate_lead_discovery_state(loaded, 1, signature, now, datetime.timedelta(days=7), has_metadata_cursor=False)


def test_shared_rules_ignore_documentation_but_invalidate_both_chains(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Distinguish a module documentation edit from a global rules change.

    The scanner loads a deployed source file once per process. Clear the
    process cache between simulated deployments and before later tests.
    """
    source = tmp_path / "classification.py"
    monkeypatch.setattr(lead_discovery_state.classification, "__file__", str(source))
    signatures = []
    try:
        for text in ('"""Original."""\nVERSION = 1', '"""Revised."""\nVERSION = 1  # Same rules', '"""Revised."""\nVERSION = 2'):
            source.write_text(text)
            lead_discovery_state.fetch_classifier_rules_digest.cache_clear()
            signatures.append([lead_discovery_state.create_chain_classifier_signature(chain) for chain in (137, 42161)])
    finally:
        lead_discovery_state.fetch_classifier_rules_digest.cache_clear()
    assert signatures[0] == signatures[1]
    assert all(previous != current for previous, current in zip(signatures[1], signatures[2], strict=True))


@pytest.mark.parametrize("address", [PALLAS_BASIS_FUNDING_VAULT, ALPHAPRIMER_VAULT_ADDRESS])
def test_arbitrum_activity_exemption_does_not_apply_to_polygon(address: HexAddress) -> None:
    """A same-address contract on Polygon still has to meet the activity threshold."""
    assert is_hardcoded_vault(address, chain_id=42161)
    assert not is_hardcoded_vault(address, chain_id=137)


def test_scoped_deployment_change_keeps_polygon_receipt_valid(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Recheck the affected Arbitrum receipt and preserve Polygon's deadline."""
    now = datetime.datetime.fromisoformat("2026-12-21")
    polygon = [("Polygon", "JSON_RPC_POLYGON")]
    arbitrum = [("Arbitrum", "JSON_RPC_ARBITRUM")]
    polygon_key, polygon_config = create_lead_discovery_signature(polygon, chain_id=137)
    arbitrum_key, arbitrum_config = create_lead_discovery_signature(arbitrum, chain_id=42161)
    address = HexAddress("0x" + "e1" * 20)
    monkeypatch.setitem(lead_discovery_state.classification.CHAIN_SCOPED_VAULT_FEATURES, (42161, address), ERC4626Feature.alphaprimer_like)
    next_key, next_config = create_lead_discovery_signature(arbitrum, chain_id=42161)
    arbitrum_state = LeadDiscoveryState(42161, arbitrum_key, arbitrum_config, now, LAST_CACHED_BLOCK)
    assert validate_lead_discovery_state(arbitrum_state, 42161, next_key, now, datetime.timedelta(days=7), has_metadata_cursor=True, signature_configuration=next_config) == "lead discovery signature changed"

    receipt = get_lead_discovery_state_path(tmp_path, 137)
    save_lead_discovery_state(LeadDiscoveryState(137, polygon_key, polygon_config, now, LAST_CACHED_BLOCK), receipt)
    for hours in (8, 16):
        state, reason = load_lead_discovery_state(receipt)
        next_key, next_config = create_lead_discovery_signature(polygon, chain_id=137)
        assert reason is None
        assert validate_lead_discovery_state(state, 137, next_key, now + datetime.timedelta(hours=hours), datetime.timedelta(days=7), has_metadata_cursor=True, signature_configuration=next_config) is None
        assert state.completed_at == now


@pytest.mark.parametrize("installed_classifier", [LEGACY_VAULT_CLASSIFIER_SIGNATURE, "later-adapter-mapping"])
def test_metadata_provenance_migration_preserves_freshness(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, installed_classifier: str) -> None:
    """Preview and apply the numbered upgrade on a copied scheduling sidecar."""
    data = tmp_path / "data"
    scripts = tmp_path / "scripts"
    data.mkdir()
    scripts.mkdir()
    spec = next(spec for spec in discover_migrations() if spec.name == "144-vault-metadata-rpc-provenance.py")
    (scripts / spec.name).write_bytes(spec.source)
    now = datetime.datetime.fromisoformat("2026-12-21")
    monkeypatch.setattr(lead_discovery_state, "create_chain_classifier_signature", lambda _chain_id: LEGACY_VAULT_CLASSIFIER_SIGNATURE)
    monkeypatch.setattr(lead_discovery_state, "VAULT_METADATA_REFRESH_VERSION", 7)
    signature, configuration = create_lead_discovery_signature([("Polygon", "JSON_RPC_POLYGON")], chain_id=137)
    save_lead_discovery_state(LeadDiscoveryState(137, signature, configuration, now, LAST_CACHED_BLOCK), get_lead_discovery_state_path(data, 137))
    # Success observations carry a source block. Failures are identified
    # by the shared start time or the time of a subsequent pending retry.
    # Each tuple gives hours from completion, source block and eligibility.
    cases = [
        (-1, LAST_CACHED_BLOCK, True),
        (-2, LAST_CACHED_BLOCK - 1, False),
        (-1, None, True),
        (-2, None, False),
        (1, LAST_CACHED_BLOCK + 1, True),
        (1, None, True),
    ]
    rows = {}
    entries = {}
    expected = {}
    for number, (hours, source_block, eligible) in enumerate(cases, 1):
        checked_at = now + datetime.timedelta(hours=hours)
        address = HexAddress(f"0x{number:040x}")
        detection = ERC4262VaultDetection(chain=137, address=address, features=set(), first_seen_at_block=1, first_seen_at=now - datetime.timedelta(days=1), updated_at=checked_at, deposit_count=1, redeem_count=0)
        rows[detection.get_spec()] = {"_detection_data": detection}
        entry = {
            "status": "ok" if source_block is not None else "unavailable",
            "features": [],
            "classifier_version": LEGACY_VAULT_CLASSIFIER_SIGNATURE,
            "checked_at": checked_at.isoformat(),
            "next_attempt_at": (checked_at + datetime.timedelta(days=7)).isoformat(),
        }
        if source_block is not None:
            entry["source_block"] = source_block
        entries[address] = entry
        expected[address] = entry | {"metadata_version": 7, "adapter": "eth_defi.erc_4626.vault.ERC4626Vault"} if eligible else entry
    VaultDatabase(last_scanned_block={137: LAST_CACHED_BLOCK}, rows=rows).write(data / "vault-metadata-db.pickle")
    path = data / "rpc-metadata-137.json"
    save_rpc_scan_state(path, entries)
    # Keep the on-disk receipt fixed while simulating a host that upgrades
    # directly to a later scanner with a different adapter mapping.
    monkeypatch.setattr(lead_discovery_state, "create_chain_classifier_signature", lambda _chain_id: installed_classifier)
    run_pending_migrations(dry_run=True, data_dir=data, scripts_dir=scripts)
    assert load_rpc_scan_state(path) == entries
    run_pending_migrations(dry_run=False, data_dir=data, scripts_dir=scripts)
    if installed_classifier == LEGACY_VAULT_CLASSIFIER_SIGNATURE:
        assert load_rpc_scan_state(path) == expected
        assert load_rpc_scan_state(path.with_suffix(".before-144.json")) == entries
    else:
        assert load_rpc_scan_state(path) == entries
        assert not path.with_suffix(".before-144.json").exists()


@pytest.mark.parametrize("invalidate", ["metadata_version", "legacy_pending"])
def test_lead_discovery_reuses_cache_until_signature_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    invalidate: str,
) -> None:
    """Re-enter discovery for changed metadata rules or unversioned pending work."""
    _isolate_yield_basis_pre_scan(monkeypatch)
    vault_db_path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(last_scanned_block={1: LAST_CACHED_BLOCK}).write(vault_db_path)
    policy = frozenset({HexAddress("0x0000000000000000000000000000000000000001")})

    def fake_scan_leads(**kwargs: object) -> LeadScanReport:
        """Simulate the cursor write owned by generic discovery."""
        assert kwargs["greylist"] == policy
        VaultDatabase(last_scanned_block={1: FULL_SCAN_BLOCK}).write(vault_db_path)
        return LeadScanReport(end_block=FULL_SCAN_BLOCK)

    scan_leads_mock = Mock(side_effect=fake_scan_leads)
    monkeypatch.setattr(scan_all_chains, "create_multi_provider_web3", Mock(return_value=SimpleNamespace(eth=SimpleNamespace(chain_id=1))))
    monkeypatch.setattr(
        scan_all_chains,
        "build_chain_configs",
        lambda: [ChainConfig(name="Ethereum", env_var="JSON_RPC_ETHEREUM", scan_vaults=True)],
    )
    monkeypatch.setattr(scan_all_chains, "scan_leads", scan_leads_mock)
    signature, configuration = create_lead_discovery_signature([("Ethereum", "JSON_RPC_ETHEREUM")], chain_id=1)
    state_path = get_lead_discovery_state_path(tmp_path, 1)
    save_lead_discovery_state(
        LeadDiscoveryState(1, signature, configuration, native_datetime_utc_now(), LAST_CACHED_BLOCK),
        state_path,
    )

    with caplog.at_level(logging.DEBUG, logger="eth_defi.vault.scan_all_chains"):
        success, metrics = scan_all_chains.scan_vaults_for_chain("https://rpc.example", max_workers=1, vault_db_path=vault_db_path, greylist=policy)

    assert success
    assert metrics["lead_discovery_cache_hit"] is True
    assert metrics["items_scanned"] == 0
    assert metrics["end_block"] == LAST_CACHED_BLOCK
    scan_leads_mock.assert_not_called()
    levels = {record.levelno for record in caplog.records if "Lead discovery cache hit" in record.message}
    assert levels == {logging.DEBUG}

    if invalidate == "metadata_version":
        monkeypatch.setattr(lead_discovery_state, "VAULT_METADATA_REFRESH_VERSION", VAULT_METADATA_REFRESH_VERSION + 1)
    else:
        # A current receipt alone cannot establish that the queued protocol
        # is still correct. Recovery must wait for classification.
        save_rpc_scan_state(tmp_path / "rpc-pending-metadata-1.json", {"0x" + "1" * 40: {"features": ["euler_like"], "next_attempt_at": native_datetime_utc_now().isoformat()}})
        monkeypatch.setattr(scan_all_chains, "resume_pending_vault_metadata", lambda *_args, **_kwargs: pytest.fail("stale features reached the metadata worker"))
    success, metrics = scan_all_chains.scan_vaults_for_chain("https://rpc.example", max_workers=1, vault_db_path=vault_db_path, greylist=policy)

    assert success
    assert metrics["lead_discovery_cache_hit"] is False
    scan_leads_mock.assert_called_once()
    state, reason = load_lead_discovery_state(state_path)
    assert reason is None
    assert state.completed_block == FULL_SCAN_BLOCK


@pytest.mark.parametrize(("chain_id", "refresh_gmx"), [(43114, False), (42161, True)], ids=["avalanche", "arbitrum"])
def test_discovery_refreshes_gmx_only_on_compatible_chain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    chain_id: int,
    refresh_gmx: bool,
) -> None:
    """Preserve stored GMX rows and gate the live catalogue on both discovery paths."""
    vault_db_path = tmp_path / "vault-metadata-db.pickle"
    now = native_datetime_utc_now()
    detection = ERC4262VaultDetection(
        chain=chain_id,
        address=HexAddress("0x0000000000000000000000000000000000000001"),
        first_seen_at_block=LAST_CACHED_BLOCK,
        first_seen_at=now,
        features={ERC4626Feature.gmx_gm},
        updated_at=now,
        deposit_count=0,
        redeem_count=0,
    )
    existing_row = {"_detection_data": detection, "Name": "Existing GM pool"}
    VaultDatabase(
        rows={detection.get_spec(): existing_row},
        last_scanned_block={chain_id: LAST_CACHED_BLOCK},
    ).write(vault_db_path)

    def fake_scan_leads(**_kwargs: object) -> LeadScanReport:
        """Advance the generic discovery cursor as the real lead scan does."""
        vault_db = VaultDatabase.read(vault_db_path)
        vault_db.last_scanned_block[chain_id] = FULL_SCAN_BLOCK
        vault_db.write(vault_db_path)
        return LeadScanReport(end_block=FULL_SCAN_BLOCK)

    live_sync = Mock(return_value=GMXVaultCatalogueSyncResult(products=1, inserted=0, updated=1))
    scan_leads_mock = Mock(side_effect=fake_scan_leads)
    monkeypatch.setattr(scan_all_chains, "create_multi_provider_web3", Mock(return_value=SimpleNamespace(eth=SimpleNamespace(chain_id=chain_id))))
    monkeypatch.setattr(scan_all_chains, "scan_leads", scan_leads_mock)
    monkeypatch.setattr(scan_all_chains, "TokenDiskCache", Mock())
    monkeypatch.setattr(scan_all_chains, "fetch_and_sync_gmx_vault_catalogue", live_sync)

    for expect_cache_hit in (False, True):
        live_sync.reset_mock()
        success, metrics = scan_all_chains.scan_vaults_for_chain("https://rpc.example", max_workers=1, vault_db_path=vault_db_path)

        assert success
        assert metrics["lead_discovery_cache_hit"] is expect_cache_hit
        assert metrics["end_block"] == FULL_SCAN_BLOCK
        assert metrics["gmx_products"] == int(refresh_gmx)
        assert live_sync.call_count == int(refresh_gmx)
        assert VaultDatabase.read(vault_db_path).rows[detection.get_spec()] == existing_row
    scan_leads_mock.assert_called_once()


@pytest.mark.parametrize("cache_mode", ["fresh", "expired", "forced", "version_changed"])
def test_incremental_discovery_keeps_cursor_and_seeds_persisted_leads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cache_mode: str,
) -> None:
    """Incremental discovery classifies saved leads without replaying historical events."""

    vault_db_path = tmp_path / "vault-metadata-db.pickle"
    vault_address = HexAddress("0x0000000000000000000000000000000000000001")
    persisted_lead = PotentialVaultMatch(
        chain=1,
        address=vault_address,
        first_seen_at_block=123,
        first_seen_at=native_datetime_utc_now(),
        deposit_count=1,
    )
    VaultDatabase(
        leads={VaultSpec(1, vault_address): persisted_lead},
        last_scanned_block={1: LAST_CACHED_BLOCK},
    ).write(vault_db_path)

    now = native_datetime_utc_now()
    save_rpc_scan_state(
        tmp_path / "rpc-classification-1.json",
        {
            vault_address.lower(): {
                "features": ["morpho_like"],
                "checked_at": now.isoformat(),
                "expires_at": (now + datetime.timedelta(days=-1 if cache_mode == "expired" else 1)).isoformat(),
                "classifier_version": "old-version" if cache_mode == "version_changed" else lead_discovery_state.create_chain_classifier_signature(1),
            }
        },
    )
    captured: dict[str, object] = {}

    class FakeHypersyncVaultDiscover:
        """Capture scanner inputs without contacting HyperSync or an RPC endpoint."""

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.cached_features = {}

        @staticmethod
        def seed_existing_leads(leads: dict[HexAddress, PotentialVaultMatch]) -> None:
            captured["seeded_leads"] = leads

        def scan_vaults(self, start_block: int, end_block: int, greylist: frozenset[HexAddress] = frozenset()) -> LeadScanReport:
            captured["greylist"] = greylist
            captured["cached_features"] = dict(self.cached_features)
            captured["current_state"] = self.current_state
            captured["start_block"] = start_block
            captured["end_block"] = end_block
            return LeadScanReport(
                leads=captured["seeded_leads"],  # type: ignore[arg-type]
                start_block=start_block,
                end_block=end_block,
            )

    fake_web3 = SimpleNamespace(
        eth=SimpleNamespace(chain_id=1, block_number=FULL_SCAN_BLOCK),
        provider=object(),
    )
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.get_chain_name", lambda _chain_id: "Test")
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.get_provider_name", lambda _provider: "Test RPC")
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.MultiProviderWeb3Factory", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(
        "eth_defi.erc_4626.lead_scan_core.configure_hypersync_from_env",
        lambda *_args, **_kwargs: SimpleNamespace(hypersync_client=object(), hypersync_url="https://hypersync.example"),
    )
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.HypersyncVaultDiscover", FakeHypersyncVaultDiscover)

    report = scan_leads(
        "https://rpc.example",
        vault_db_path,
        max_workers=1,
        end_block=FULL_SCAN_BLOCK,
        web3=fake_web3,
        printer=lambda _message: None,
        force_classification_refresh=cache_mode == "forced",
        greylist=frozenset({vault_address}),
    )

    assert captured["start_block"] == LAST_CACHED_BLOCK + 1
    assert captured["end_block"] == FULL_SCAN_BLOCK
    assert captured["seeded_leads"] == {vault_address: persisted_lead}
    assert report.start_block == LAST_CACHED_BLOCK + 1
    assert VaultDatabase.read(vault_db_path).last_scanned_block == {1: FULL_SCAN_BLOCK}

    assert bool(captured["cached_features"]) == (cache_mode == "fresh")
    assert captured["current_state"] is False
    assert captured["greylist"] == frozenset({vault_address})


def test_discovery_refuses_json_rpc_event_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Lead discovery requires Hypersync before scanning any block range."""

    fake_web3 = SimpleNamespace(
        eth=SimpleNamespace(chain_id=1, block_number=FULL_SCAN_BLOCK),
        provider=object(),
    )
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.get_chain_name", lambda _chain_id: "Test")
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.get_provider_name", lambda _provider: "Test RPC")
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.MultiProviderWeb3Factory", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(
        "eth_defi.erc_4626.lead_scan_core.configure_hypersync_from_env",
        lambda *_args, **_kwargs: SimpleNamespace(hypersync_client=None, hypersync_url=None),
    )

    with pytest.raises(RuntimeError, match="requires HyperSync"):
        scan_leads(
            "https://rpc.example",
            tmp_path / "vault-metadata-db.pickle",
            max_workers=1,
            end_block=FULL_SCAN_BLOCK,
            web3=fake_web3,
            printer=lambda _message: None,
        )


def test_failed_metadata_refresh_keeps_previous_cache_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed refresh does not hide a retry behind a fresh cache timestamp."""

    _isolate_yield_basis_pre_scan(monkeypatch)

    vault_db_path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(last_scanned_block={1: LAST_CACHED_BLOCK}).write(vault_db_path)
    state_path = get_lead_discovery_state_path(tmp_path, 1)
    previous_state = LeadDiscoveryState(
        chain_id=1,
        signature="obsolete-signature",
        signature_configuration={},
        completed_at=native_datetime_utc_now(),
        completed_block=LAST_CACHED_BLOCK,
    )
    save_lead_discovery_state(previous_state, state_path)

    def fake_web3(*_args: object, **_kwargs: object) -> SimpleNamespace:
        """Return a minimal verified Web3 substitute."""
        return SimpleNamespace(eth=SimpleNamespace(chain_id=1))

    def failing_scan_leads(**_kwargs: object) -> LeadScanReport:
        """Simulate a lagging or unavailable event backend."""
        message = "Hypersync has not advanced"
        raise RuntimeError(message)

    monkeypatch.setattr(scan_all_chains, "create_multi_provider_web3", fake_web3)
    monkeypatch.setattr(
        scan_all_chains,
        "build_chain_configs",
        lambda: [ChainConfig(name="Test", env_var="JSON_RPC_TEST", scan_vaults=True)],
    )
    monkeypatch.setattr(scan_all_chains, "scan_leads", failing_scan_leads)

    success, _metrics = scan_all_chains.scan_vaults_for_chain("https://rpc.example", 1, vault_db_path=vault_db_path)

    state, reason = load_lead_discovery_state(state_path)
    assert success is False
    assert reason is None
    assert state == previous_state


def test_incremental_discovery_rejects_nonadvancing_cursor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lagging HyperSync head cannot rewind the persisted discovery cursor."""

    vault_db_path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(last_scanned_block={1: LAST_CACHED_BLOCK}).write(vault_db_path)

    class FakeHypersyncVaultDiscover:
        """Return a stale clipped head without issuing network requests."""

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        @staticmethod
        def seed_existing_leads(_leads: dict[HexAddress, PotentialVaultMatch]) -> None:
            pass

        @staticmethod
        def scan_vaults(start_block: int, _end_block: int, greylist: frozenset[HexAddress] = frozenset()) -> LeadScanReport:
            return LeadScanReport(start_block=start_block, end_block=start_block)

    fake_web3 = SimpleNamespace(
        eth=SimpleNamespace(chain_id=1, block_number=FULL_SCAN_BLOCK),
        provider=object(),
    )
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.get_chain_name", lambda _chain_id: "Test")
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.get_provider_name", lambda _provider: "Test RPC")
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.MultiProviderWeb3Factory", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(
        "eth_defi.erc_4626.lead_scan_core.configure_hypersync_from_env",
        lambda *_args, **_kwargs: SimpleNamespace(hypersync_client=object(), hypersync_url="https://hypersync.example"),
    )
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.HypersyncVaultDiscover", FakeHypersyncVaultDiscover)

    with pytest.raises(RuntimeError, match="did not advance past its scan range"):
        scan_leads(
            "https://rpc.example",
            vault_db_path,
            max_workers=1,
            end_block=FULL_SCAN_BLOCK,
            web3=fake_web3,
            printer=lambda _message: None,
        )

    assert VaultDatabase.read(vault_db_path).last_scanned_block == {1: LAST_CACHED_BLOCK}


def test_legacy_discovery_signature_migrates_without_extending_expiry() -> None:
    """A broad legacy signature narrows scope while keeping its original TTL."""
    now = native_datetime_utc_now()
    _, old = create_lead_discovery_signature([("Ethereum", "JSON_RPC_ETHEREUM"), ("Base", "JSON_RPC_BASE")])
    signature, current = create_lead_discovery_signature([("Ethereum", "JSON_RPC_ETHEREUM")])
    state = LeadDiscoveryState(1, "legacy", old, now - datetime.timedelta(days=6), 123)
    assert validate_lead_discovery_state(state, 1, signature, now, datetime.timedelta(days=7), has_metadata_cursor=True, signature_configuration=current) is None
    assert "expired" in validate_lead_discovery_state(state, 1, signature, now + datetime.timedelta(days=1), datetime.timedelta(days=7), has_metadata_cursor=True, signature_configuration=current)
    changed = {**current, "vault_metadata_refresh_version": "new"}
    assert "signature changed" in validate_lead_discovery_state(state, 1, signature, now, datetime.timedelta(days=7), has_metadata_cursor=True, signature_configuration=changed)


@pytest.mark.parametrize("old_classifier", [None, "classifier before Arc support"])
def test_legacy_discovery_cache_rejects_missing_or_changed_classifier(old_classifier: str | None) -> None:
    """A broad cache must not hide new classification probes when scope narrows.

    Production discovery states written before classifier provenance was
    included must refresh metadata even while their seven-day TTL is valid.

    :param old_classifier: Absent or outdated classifier provenance.
    :return: ``None`` after confirming the discovery cache misses.
    """
    now = native_datetime_utc_now()
    _, old = create_lead_discovery_signature([("Arc", "JSON_RPC_ARC"), ("Ethereum", "JSON_RPC_ETHEREUM")])
    if old_classifier is None:
        old.pop("vault_classifier_signature")
    else:
        old["vault_classifier_signature"] = old_classifier
    signature, current = create_lead_discovery_signature([("Arc", "JSON_RPC_ARC")])
    state = LeadDiscoveryState(5042, "old signature", old, now - datetime.timedelta(hours=1), 123)
    assert validate_lead_discovery_state(state, 5042, signature, now, datetime.timedelta(days=7), has_metadata_cursor=True, signature_configuration=current) == "lead discovery signature changed"
