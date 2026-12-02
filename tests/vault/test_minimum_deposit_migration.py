"""Verify that the numbered refresh updates only established minima."""

import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest
from web3.exceptions import BadFunctionCallOutput

from eth_defi import compat
from eth_defi.erc_4626 import classification
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.accountable.vault import AccountableVault
from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID
from eth_defi.lighter.constants import LIGHTER_ROBINHOOD
from eth_defi.token import TokenDetails
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols import migration as runner
from eth_defi.vault_protocols.repairs import vault_onboarding

SCRIPT_NAME = "112-vault-minimum-deposits.py"


@pytest.mark.parametrize("failed_threshold", ["vault", "strategy"])
def test_minimum_deposit_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_threshold: str) -> None:
    """Refresh native floors without RPC and preserve failed Accountable observations."""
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
    hyperliquid = VaultSpec(HYPERCORE_CHAIN_ID, "0xdfc24b077bc1425ad1dea75bcb6f8158e10df303")
    hyperliquid_child = VaultSpec(HYPERCORE_CHAIN_ID, "0x9999999999999999999999999999999999999999")
    lighter = VaultSpec(LIGHTER_ROBINHOOD.chain_id, LIGHTER_ROBINHOOD.format_pool_address(281474976710654))
    rows = {}
    timestamp = datetime.datetime(2026, 12, 1)
    checked_at = timestamp + datetime.timedelta(days=1)
    monkeypatch.setattr(compat, "native_datetime_utc_now", lambda: checked_at)
    features_by_spec = {
        known: {ERC4626Feature.atoma_like},
        unknown: {ERC4626Feature.atoma_like},
        failed_read: {ERC4626Feature.accountable_like},
        other_chain: {ERC4626Feature.atoma_like},
        hyperliquid: {ERC4626Feature.hypercore_native},
        hyperliquid_child: {ERC4626Feature.hypercore_native},
        lighter: {ERC4626Feature.lighter_native},
    }
    for spec in (known, unknown, failed_read, unrelated, other_chain, hyperliquid, hyperliquid_child, lighter):
        detection = ERC4262VaultDetection(
            chain=spec.chain_id,
            address=spec.vault_address,
            first_seen_at_block=100,
            first_seen_at=timestamp,
            features=features_by_spec.get(spec, set()),
            updated_at=timestamp,
            deposit_count=3,
            redeem_count=0,
        )
        rows[spec] = {"_detection_data": detection, "_minimum_deposit": Decimal(100), "Name": "Preserve"}
    # Lighter also covers replacement of an existing amount.
    for spec in (hyperliquid, hyperliquid_child):
        del rows[spec]["_minimum_deposit"]
    rows[hyperliquid]["NAV"] = Decimal(101_000_000)
    rows[hyperliquid_child]["NAV"] = Decimal(50_000_000)
    rows[hyperliquid_child]["_flags"] = {VaultFlag.subvault}
    rows[failed_read]["_slow_metadata_checked_at"] = timestamp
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
    failed_vault = AccountableVault(web3, failed_read, default_block_identifier=120)
    vault_contract = Mock()
    strategy_contract = Mock()
    vault_threshold = vault_contract.functions.MIN_AMOUNT_WEI.return_value.call
    strategy_threshold = strategy_contract.functions.loan.return_value.call
    vault_threshold.return_value = 10_000
    strategy_threshold.return_value = (100_000_000,)
    threshold_reads = {"vault": vault_threshold, "strategy": strategy_threshold}
    threshold_reads[failed_threshold].side_effect = BadFunctionCallOutput("Unavailable threshold")
    failed_vault.__dict__["vault_contract"] = vault_contract
    failed_vault.__dict__["denomination_token"] = TokenDetails(contract=Mock(), decimals=6)
    monkeypatch.setattr(failed_vault, "_fetch_strategy_contract", Mock(return_value=(failed_read.vault_address, strategy_contract)))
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
    rows[hyperliquid]["_minimum_deposit"] = Decimal(10)
    rows[lighter]["_minimum_deposit"] = Decimal(5)
    for spec in (known, unknown):
        rows[spec]["_slow_metadata_checked_at"] = checked_at
    assert VaultDatabase.read(path) == VaultDatabase(rows=rows, last_scanned_block={42161: 110})
    assert create_chain_web3.call_count == 2
    create_chain_web3.assert_called_with(42161)
    for vault in (known_vault, unknown_vault):
        assert vault.fetch_minimum_deposit.call_count == 2
        vault.fetch_minimum_deposit.assert_called_with(120)
    assert threshold_reads[failed_threshold].call_count == 2
    threshold_reads[failed_threshold].assert_called_with(block_identifier=120)

    report = runner.load_state(data_dir / "migration.json")[SCRIPT_NAME]["other_data"]
    assert (report["inspected_rows"], report["changed_rows"], report["updated_fields"]) == (6, 4, 6)
    assert report["unresolved_specs"] == [unknown.as_string_id()]
    assert report["failed_specs"] == [failed_read.as_string_id()]
    assert runner.run_pending_migrations(dry_run=False, **options) == []
