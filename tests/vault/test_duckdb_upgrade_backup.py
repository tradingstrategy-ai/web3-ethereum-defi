"""Verify that the DuckDB upgrade migration saves rollback files."""

import json
import shutil
from pathlib import Path

import duckdb

from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations


def test_duckdb_upgrade_backup_preview_and_apply(tmp_path: Path) -> None:
    """Preview is read-only and apply preserves independently readable old files."""
    data_dir = tmp_path / "data"
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    migration = next(spec for spec in discover_migrations() if spec.name == "131-back-up-duckdb-before-v2.py")
    shutil.copyfile(migration.path, scripts_dir / migration.name)

    originals = {}
    for relative_path in ("core3/core3.duckdb", "vault-post-database.duckdb", "apex-vaults.duckdb"):
        path = data_dir / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(path), config={"storage_compatibility_version": "v1.5.0"}) as connection:
            connection.execute("CREATE TABLE sample AS SELECT ? AS source", [relative_path])
        originals[path] = path.read_bytes()

    options = {"data_dir": data_dir, "scripts_dir": scripts_dir, "provenance": {}}
    assert run_pending_migrations(dry_run=True, **options) == [migration.name]
    journal = data_dir / "migration.json"
    assert not journal.exists()
    assert not list(data_dir.rglob("*.bak-*"))

    assert run_pending_migrations(dry_run=False, **options) == [migration.name]
    state = json.loads(journal.read_text())[migration.name]
    paths = [Path(path) for path in state["other_data"]["backup_paths"]]
    assert len(paths) == len(originals)
    for source, backup in zip(originals, paths, strict=True):
        assert source.read_bytes() == backup.read_bytes() == originals[source]
        assert not source.samefile(backup)
        with duckdb.connect(str(backup), read_only=True) as connection:
            assert connection.execute("SELECT source FROM sample").fetchone() == (str(source.relative_to(data_dir)),)

    assert run_pending_migrations(dry_run=False, **options) == []
