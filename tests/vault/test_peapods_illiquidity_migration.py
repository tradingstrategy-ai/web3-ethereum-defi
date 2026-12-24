"""Verify the stored illiquidity warning for Peapods USDC market 200."""

from pathlib import Path

import pytest

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations


def test_peapods_usdc_200_illiquidity_refresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Preview and apply the reviewed warning through the numbered runner.

    An existing flag and a same-address row on another chain guard against
    replacing unrelated flags or broadening the migration's scope.

    :param tmp_path: Disposable directory for the inventory and metadata.
    :param monkeypatch: Isolates the runner from legacy database overrides.
    :return: None after verifying preview and applied metadata.
    """
    monkeypatch.delenv("VAULT_DB", raising=False)
    monkeypatch.delenv("VAULT_DB_PATH", raising=False)
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = next(spec for spec in discover_migrations() if spec.name == "119-peapods-usdc-200-illiquid.py")
    (scripts_dir / script.name).write_bytes(script.source)

    address = "0x3e681f4a56c10d98757af0ead523978cbd25c841"
    target = VaultSpec(8453, address)
    other_chain = VaultSpec(1, address)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    metadata_path = data_dir / "vault-metadata-db.pickle"
    database = VaultDatabase(
        rows={
            target: {"Protocol": "Peapods", "_flags": {VaultFlag.paused}, "_notes": "Old note."},
            other_chain: {"Protocol": "Peapods", "_notes": "Separate deployment."},
        },
        last_scanned_block={8453: 65_807_177},
    )
    database.write(metadata_path)
    original = metadata_path.read_bytes()

    assert run_pending_migrations(data_dir=data_dir, scripts_dir=scripts_dir, dry_run=True) == [script.name]
    assert metadata_path.read_bytes() == original

    assert run_pending_migrations(data_dir=data_dir, scripts_dir=scripts_dir, dry_run=False, provenance={"in_docker": False}) == [script.name]
    database.rows[target].update(_flags={VaultFlag.paused, VaultFlag.illiquid}, _notes="This vault has been flagged as illiquid.")
    assert VaultDatabase.read(metadata_path) == database
