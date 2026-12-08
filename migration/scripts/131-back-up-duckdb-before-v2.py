# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Preserve DuckDB files before the scanner upgrades to DuckDB 2.

Purpose: Keep DuckDB 1.5 rollback copies before collector startup can rebuild
    a file in DuckDB 2 format.
Scope: Core3, vault-post and ApeX databases in the scanner data directory.
Branch: investigate-apex-failures-issue-1880
PR title: fix: upgrade DuckDB and isolate ApeX history failures
PR: See the pull request for the branch above.
Preserves: Live databases, WAL files, metadata, prices and scanner state.
Expected: An independent, verified backup of each existing database. Abort
    if a database has an outstanding WAL or is already in a newer format.

LLM-generated operational migration. Changes require human review.
"""

import hashlib
import os
import shutil
import tempfile
from pathlib import Path

import duckdb

from eth_defi.vault_protocols.migration import MigrationContext

# Core3 and vault posts rebuild to the latest format on open. Include the
# ApeX source store so scanner rollback keeps the history involved in #1880.
DATABASES = (Path("core3/core3.duckdb"), Path("vault-post-database.duckdb"), Path("apex-vaults.duckdb"))


def _copy_database(path: Path, script_name: str) -> Path:
    """Publish a verified, independent copy while the caller holds a read lock.

    :param path: Checkpointed source file held open read-only by DuckDB.
    :param script_name: Migration identity used in the backup filename.
    :return: Path of the complete backup beside the source.
    """
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.bak-{script_name}-", suffix=".pending", delete=False) as output:
            temporary = Path(output.name)
            with path.open("rb") as source:
                shutil.copyfileobj(source, output)
                source.seek(0)
                original_digest = hashlib.file_digest(source, "sha256").digest()
            output.flush()
            os.fsync(output.fileno())
        with temporary.open("rb") as saved:
            if hashlib.file_digest(saved, "sha256").digest() != original_digest:
                raise ValueError(f"DuckDB backup differs from {path}")
        backup = temporary.with_name(temporary.name.removeprefix(".")).with_suffix(".duckdb")
        os.link(temporary, backup)
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        return backup
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def migrate(context: MigrationContext) -> None:
    """Validate checkpointed stores and retain their original file bytes.

    The runner excludes scanner writers. Read-only DuckDB connections also
    prevent independent writer processes from modifying each file during copying.

    :param context: Numbered runner context owning preview and backup records.
    :return: None after reporting or creating and verifying the backups.
    """
    stores = []
    for relative_path in DATABASES:
        path = context.data_dir / relative_path
        if not path.exists():
            stores.append({"path": str(relative_path), "status": "missing"})
            continue
        wal = path.with_suffix(".duckdb.wal")
        with duckdb.connect(str(path), read_only=True) as connection:
            if wal.exists():
                raise ValueError(f"Checkpoint {path} with its current DuckDB version before taking a rollback backup: {wal} exists")
            storage_version = connection.execute("SELECT tags['storage_version'] FROM duckdb_databases() WHERE database_name = current_database()").fetchone()[0]
            if not storage_version.startswith("v1."):
                raise ValueError(f"{path} uses {storage_version}; a pre-upgrade DuckDB 1.x file is required")
            stores.append({"path": str(relative_path), "storage_version": storage_version, "bytes": path.stat().st_size})
            if not context.dry_run:
                context.record_modified_file(_copy_database(path, context.script_name), backup=True)
    context.report(stores=stores)
