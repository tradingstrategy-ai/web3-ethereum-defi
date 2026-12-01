"""Verify that the numbered refresh updates only established minima."""

import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest
from web3.exceptions import ContractLogicError

from eth_defi.erc_4626 import classification
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols import migration as runner
from eth_defi.vault_protocols.repairs import vault_onboarding

SCRIPT_NAME = "112-vault-minimum-deposits.py"


def test_minimum_deposit_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Distinguish confirmed zero, unresolved rules and failed reads in preview and apply."""
    for name in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = next(item for item in runner.discover_migrations() if item.name == SCRIPT_NAME)
    (scripts_dir / SCRIPT_NAME).write_bytes(script.source)

    known, unknown, failed_read, unrelated = (VaultSpec(42161, f"0x{i:040x}") for i in range(1, 5))
    other_chain = VaultSpec(1, known.vault_address)
    rows = {}
    timestamp = datetime.datetime(2026, 12, 1)
    for spec in (known, unknown, failed_read, unrelated, other_chain):
        detection = ERC4262VaultDetection(
            chain=spec.chain_id,
            address=spec.vault_address,
            first_seen_at_block=100,
            first_seen_at=timestamp,
            features={ERC4626Feature.atoma_like} if spec != unrelated else set(),
            updated_at=timestamp,
            deposit_count=3,
            redeem_count=0,
        )
        rows[spec] = {"_detection_data": detection, "_minimum_deposit": Decimal(100), "Name": "Preserve"}
    path = data_dir / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows, last_scanned_block={42161: 110}).write(path)
    original = path.read_bytes()

    web3 = Mock()
    web3.eth.chain_id = 42161
    web3.eth.block_number = 120
    create_chain_web3 = Mock(return_value=web3)
    monkeypatch.setattr(vault_onboarding, "create_chain_web3", create_chain_web3)
    known_vault = Mock()
    known_vault.fetch_minimum_deposit.return_value = Decimal(0)
    unknown_vault = Mock()
    unknown_vault.fetch_minimum_deposit.return_value = None
    failed_vault = Mock()
    failed_vault.fetch_minimum_deposit.side_effect = ContractLogicError("execution reverted")
    vaults = {known.vault_address: known_vault, unknown.vault_address: unknown_vault, failed_read.vault_address: failed_vault}
    create_vault_instance = Mock(side_effect=lambda _web3, address, **_kwargs: vaults[address])
    monkeypatch.setattr(classification, "create_vault_instance", create_vault_instance)

    options = {"data_dir": data_dir, "scripts_dir": scripts_dir, "provenance": {"in_docker": False}}
    runner.run_pending_migrations(dry_run=True, **options)
    assert path.read_bytes() == original
    assert not (data_dir / "migration.json").exists()

    runner.run_pending_migrations(dry_run=False, **options)
    rows[known]["_minimum_deposit"] = Decimal(0)
    rows[unknown]["_minimum_deposit"] = None
    assert VaultDatabase.read(path) == VaultDatabase(rows=rows, last_scanned_block={42161: 110})
    assert create_chain_web3.call_count == 2
    create_chain_web3.assert_called_with(42161)
    for vault in (known_vault, unknown_vault, failed_vault):
        assert vault.fetch_minimum_deposit.call_count == 2
        vault.fetch_minimum_deposit.assert_called_with(120)

    report = runner.load_state(data_dir / "migration.json")[SCRIPT_NAME]["other_data"]
    assert report["changed_rows"] == 2
    assert report["unresolved_specs"] == [unknown.as_string_id()]
    assert report["failed_specs"] == [failed_read.as_string_id()]
    assert runner.run_pending_migrations(dry_run=False, **options) == []
