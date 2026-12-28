"""Check the complete D2 description refresh preserves unrelated persisted state."""

import runpy
from pathlib import Path

import pytest

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.d2.vault import D2_GLOBAL_MACRO_ADDRESS, D2_VAULT_DESCRIPTIONS, D2_VAULT_NAMES, D2Vault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols import migration as runner

SCRIPT_NAME = "046-d2-catalogue-descriptions.py"
GLOBAL_MACRO = VaultSpec(4663, D2_GLOBAL_MACRO_ADDRESS)
UNDOCUMENTED = VaultSpec(42161, "0x183424d5ae5ec9fd486634bc566d0f75ad9c9109")
ALPHA = VaultSpec(42161, "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004")
REFRESH = "154-d2-catalogue-metadata.py"


@pytest.mark.parametrize("target_state", ["present", "missing", "conflicting"])
def test_d2_catalogue_description_refresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target_state: str) -> None:
    """Exercise preview, scoped apply, failure and retry for the frozen catalogue.

    Use the actual runner and file-backed metadata, including every reviewed
    deployment, an unknown D2 vault and the same address on an unrelated chain.
    Compare all rows and sentinel history files, not just changed-field counts.

    :param tmp_path: Isolated pipeline and migration directories.
    :param monkeypatch: Environment isolation for database paths.
    :param target_state: Existing, missing or incorrectly attributed target.
    :return: ``None`` after verifying persistence, backups and idempotency.
    """
    for name in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = next(spec for spec in runner.discover_migrations() if spec.name == SCRIPT_NAME)
    (scripts_dir / SCRIPT_NAME).write_bytes(script.source)
    frozen = runpy.run_path(str(script.path))["TARGETS"]
    # Pin the intentional omissions independently of the current description
    # table. Otherwise a lost description would silently shrink 046's replay.
    gaps = {"Dewhales v2", "PlsDAO++ v2", "LYRA++", "GEARPENDLE++", "renzoSilo++", "VERTEXMOBY++", "dgnLYRA", "Test", "Hype EVM++"}
    targets = {spec for spec in frozen if D2_VAULT_NAMES[spec.chain_id, spec.vault_address] not in gaps}
    rows = {spec: {"Protocol": "D2 Finance"} for spec in frozen}
    rows[VaultSpec(1, GLOBAL_MACRO.vault_address)] = {"Protocol": "D2 Finance"}
    rows[VaultSpec(2, GLOBAL_MACRO.vault_address)] = {"Protocol": "Other"}
    for row in rows.values():
        row.update(_short_description="Old summary", _description="Old description", _notes="Preserve custom warning", _flags={"sentinel"}, custom=123)
    if target_state == "missing":
        del rows[GLOBAL_MACRO]
    elif target_state == "conflicting":
        rows[GLOBAL_MACRO]["Protocol"] = "Other"
    path = data_dir / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows, last_scanned_block={4663: 12345}).write(path)
    for name in ("vault-prices-1h.parquet", "reader-state.pickle", "timestamps.duckdb"):
        (data_dir / name).write_bytes(b"Preserve history")
    original = {p.name: p.read_bytes() for p in data_dir.iterdir()}
    expected = VaultDatabase.read(path)
    options = {"data_dir": data_dir, "scripts_dir": scripts_dir, "provenance": {"in_docker": False}}
    if target_state == "conflicting":
        for dry_run in (True, False):
            with pytest.raises(ValueError, match="unexpected protocol"):
                runner.run_pending_migrations(dry_run=dry_run, **options)
            assert all((data_dir / name).read_bytes() == value for name, value in original.items())
            assert not list(data_dir.glob("*.bak*"))
        return
    runner.run_pending_migrations(dry_run=True, **options)
    assert {p.name: p.read_bytes() for p in data_dir.iterdir()} == original
    runner.run_pending_migrations(dry_run=False, **options)
    for spec in targets & expected.rows.keys():
        vault = D2Vault(None, spec, features={ERC4626Feature.d2_like})
        expected.rows[spec].update(_short_description=vault.short_description, _description=vault.description)
    assert VaultDatabase.read(path) == expected
    assert all((data_dir / name).read_bytes() == value for name, value in original.items() if name != path.name)
    report = runner.load_state(data_dir / "migration.json")[SCRIPT_NAME]["other_data"]
    assert report["missing_specs"] == ([GLOBAL_MACRO.as_string_id()] if target_state == "missing" else [])
    assert report["changed_rows"] == len(targets) - (target_state == "missing")
    assert report["updated_fields"] == 2 * report["changed_rows"]
    assert Path(report["backup_paths"][0]).read_bytes() == original[path.name]
    applied = {p.name: p.read_bytes() for p in data_dir.iterdir()}
    assert runner.run_pending_migrations(dry_run=False, **options) == []
    context = runner.MigrationContext(data_dir, False, script_name=SCRIPT_NAME)
    runner._execute(script, context)
    assert context.other_data["updated_fields"] == 0
    assert {p.name: p.read_bytes() for p in data_dir.iterdir()} == applied


@pytest.mark.parametrize("conflict", [False, True])
def test_refresh_d2_catalogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, conflict: bool) -> None:
    """Check that the metadata repair is isolated, replayable and removes stale copy.

    :param tmp_path: Disposable metadata and packaged migration copy.
    :param monkeypatch: Isolate the runner from repository database settings.
    :param conflict: Assign a reviewed deployment to a different protocol.
    :return: None after verifying the stored fields and report.
    """
    for name in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    script = next(item for item in runner.discover_migrations() if item.name == REFRESH)
    (scripts / REFRESH).write_bytes(script.source)
    unknown = VaultSpec(1, ALPHA.vault_address)
    rows = {
        ALPHA: {"Protocol": "D2 Finance", "Name": "HYPE++", "_share_token": {"name": "HYPE++"}, "_notes": "Keep", "vault_slug": "hype"},
        UNDOCUMENTED: {"Protocol": "Other" if conflict else "D2 Finance", "Name": "Old", "_description": "Stale", "_short_description": "Stale"},
        unknown: {"Protocol": "D2 Finance", "Name": "Custom", "_short_description": "Strategy details are unavailable for this vault.", "_description": "Keep"},
    }
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows, last_scanned_block={42161: 123}).write(path)
    original = path.read_bytes()
    options = {"data_dir": tmp_path, "scripts_dir": scripts, "provenance": {"in_docker": False}}
    if conflict:
        with pytest.raises(ValueError, match="unexpected protocol"):
            runner.run_pending_migrations(dry_run=False, **options)
        assert path.read_bytes() == original
        return
    assert runner.run_pending_migrations(dry_run=True, **options) == [REFRESH]
    assert path.read_bytes() == original
    assert runner.run_pending_migrations(dry_run=False, **options) == [REFRESH]
    database = VaultDatabase.read(path)
    assert database.last_scanned_block == {42161: 123}
    assert database.rows[ALPHA] == rows[ALPHA] | {"Name": "Alpha Strategies", "_short_description": "Volatility and funding arbitrage with Derive options and Hyperliquid perpetual futures", "_description": D2_VAULT_DESCRIPTIONS[42161, ALPHA.vault_address]}
    assert database.rows[UNDOCUMENTED] == {"Protocol": "D2 Finance", "Name": "LYRA++", "_description": None, "_short_description": None}
    assert database.rows[unknown] == rows[unknown] | {"_short_description": None}
    assert runner.load_state(tmp_path / "migration.json")[REFRESH]["other_data"]["unmatched_specs"] == [unknown.as_string_id()]
    context = runner.MigrationContext(tmp_path, False, script_name=REFRESH)
    runner._execute(script, context)
    assert context.other_data["changed_rows"] == 0


@pytest.mark.parametrize("shares,nav", [(1, 0), (0, 1), (None, None)])
def test_hgb_existing_row_requires_unfunded_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shares: int | None, nav: int | None) -> None:
    """Check the funding guard when discovery populated HGB before migration 155.

    :param tmp_path: Isolated migration and metadata database.
    :param monkeypatch: Remove external database settings.
    :param shares: Existing share count or unavailable reading.
    :param nav: Existing assets or unavailable reading.
    :return: None after checking that neither lead nor metadata changed.
    """
    for name in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    script = next(item for item in runner.discover_migrations() if item.name == "155-d2-hgb.py")
    (scripts / script.name).write_bytes(script.source)
    hgb = VaultSpec(999, "0x0f00008223b4d4c2c466b4456df1d483743cbd60")
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows={hgb: {"Protocol": "D2 Finance", "Shares": shares, "NAV": nav}}).write(path)
    original = path.read_bytes()
    with pytest.raises(ValueError, match="Recheck deposits"):
        runner.run_pending_migrations(data_dir=tmp_path, scripts_dir=scripts, dry_run=True, provenance={"in_docker": False})
    assert path.read_bytes() == original
