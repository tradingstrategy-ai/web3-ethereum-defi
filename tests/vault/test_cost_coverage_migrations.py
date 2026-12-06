"""Exercise the packaged vault cost migrations through the scanner's runner.

A temporary pre-migration catalogue contains eligible protocols and
lookalikes with overlapping detection flags. The preview must leave its
files intact. Applying the same scripts creates the cost store and
refreshes only the expected capability or redemption-minimum fields.

Reloading the catalogue verifies what the next scanner would see. Running
the migrations again checks that the journal recognises completed work.
A later migration clears cost observations that failed on token funding.
"""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.accountable.vault import VECTIS_ULTRAX_SPEC, AccountableVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.cost_worker import DATABASE, open_store
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations
from eth_defi.vault_protocols.repairs import vault_onboarding


def test_cost_coverage_migrations_preview_and_apply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep preview read-only and refresh only the fields used for cost coverage."""
    data_dir = tmp_path / "data"
    scripts_dir = tmp_path / "scripts"
    data_dir.mkdir()
    scripts_dir.mkdir()
    names = ("122-vault-cost-simulation.py", "123-eco-vault-cost-coverage.py", "124-morpho-vault-cost-coverage.py")
    for spec in discover_migrations():
        if spec.name in names:
            (scripts_dir / spec.name).write_bytes(spec.source)

    hype = VaultSpec(42161, HexAddress("0x75288264fdfea8ce68e6d852696ab1ce2f3e5004"))
    compounder, morpho_v1, morpho_v2, capped_morpho, other_d2 = (VaultSpec(1, HexAddress(f"0x{index:040x}")) for index in range(1, 6))
    features = {
        hype: {ERC4626Feature.d2_like},
        compounder: {ERC4626Feature.yearn_compounder_like, ERC4626Feature.yearn_registry_excluded},
        morpho_v1: {ERC4626Feature.morpho_like, ERC4626Feature.euler_earn_like},
        morpho_v2: {ERC4626Feature.morpho_v2_like},
        capped_morpho: {ERC4626Feature.vault_morpho_like, ERC4626Feature.morpho_like},
        other_d2: {ERC4626Feature.d2_like},
        VECTIS_ULTRAX_SPEC: {ERC4626Feature.accountable_like},
    }
    rows = {spec: {"features": flags, "NAV": 900_000, "_minimum_redemption": Decimal(1), "_deposit_manager": None} for spec, flags in features.items()}
    path = data_dir / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows, last_scanned_block={1: 123}).write(path)
    original = path.read_bytes()
    monkeypatch.delenv("VAULT_COST_LOCAL_REPORT", raising=False)
    monkeypatch.setattr(vault_onboarding, "create_chain_web3", Mock())
    monkeypatch.setattr(AccountableVault, "fetch_minimum_redemption", Mock(return_value=Decimal(100)))

    options = {"data_dir": data_dir, "scripts_dir": scripts_dir, "provenance": {"in_docker": False}}
    assert run_pending_migrations(dry_run=True, **options) == list(names)
    assert path.read_bytes() == original
    assert sorted(data_dir.iterdir()) == [path]

    assert run_pending_migrations(dry_run=False, **options) == list(names)
    with closing(sqlite3.connect((data_dir / DATABASE).as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM observation").fetchone() == (0,)
    actual = VaultDatabase.read(path)
    both_directions = {"can_deposit": True, "can_redeem": True, "deposit_flow": "synchronous", "redemption_flow": "synchronous"}
    for spec in (hype, compounder, morpho_v1, morpho_v2):
        assert actual.rows[spec] == {**rows[spec], "_deposit_manager": both_directions}
    for spec in (capped_morpho, other_d2):
        assert actual.rows[spec] == rows[spec]
    assert actual.rows[VECTIS_ULTRAX_SPEC] == {**rows[VECTIS_ULTRAX_SPEC], "_minimum_redemption": Decimal(100)}
    assert actual.last_scanned_block == {1: 123}
    assert run_pending_migrations(dry_run=False, **options) == []


def test_invalidate_unfunded_vault_costs(tmp_path: Path) -> None:
    """Funding failures from before #1869 are cleared so the scanner remeasures those vaults.

    Without this, the failed attempts stay published and wait out their retry
    backoff. Deleting the wrong rows would instead throw away valid gas
    measurements, so other failures and successes must survive untouched.

    1. Seed a store with funding failures, a funding failure over an earlier success, another failure and a success.
    2. Preview and check the store is unchanged.
    3. Apply and check the funding failures are gone or reset, the rest is untouched and a backup exists.
    4. Run again and check the runner skips the completed migration.
    """
    # 1. Seed a store with funding failures, a funding failure over an earlier success, another failure and a success.
    data_dir = tmp_path / "data"
    scripts_dir = tmp_path / "scripts"
    data_dir.mkdir()
    scripts_dir.mkdir()
    name = "125-invalidate-unfunded-vault-costs.py"
    (scripts_dir / name).write_bytes(next(spec for spec in discover_migrations() if spec.name == name).source)
    store = data_dir / DATABASE
    success = json.dumps({"status": "success", "reason": None, "observed_at": "2026-11-01T00:00:00Z"})
    rows = [
        ("1-0x01", "entry", None, json.dumps({"status": "unavailable", "reason": "funding_balance_slot_unavailable"}), "2026-12-07T00:00:00", 3),
        ("1-0x01", "exit", None, json.dumps({"status": "blocked_by_entry", "reason": "funding_balance_slot_unavailable"}), "2026-12-07T00:00:00", 3),
        ("143-0x02", "exit", success, json.dumps({"status": "failed", "reason": "ERC20BalanceSlotNotFound"}), "2026-12-07T00:00:00", 1),
        ("1-0x03", "entry", None, json.dumps({"status": "unavailable", "reason": "deposit_closed"}), "2026-12-07T00:00:00", 2),
        ("1-0x04", "entry", success, success, None, 0),
    ]
    with closing(open_store(store)) as connection, connection:
        connection.executemany("INSERT INTO observation (vault_id, revision, scenario, direction, success, attempt, retry_at, failures) VALUES (?, 'r', 'default', ?, ?, ?, ?, ?)", rows)
    original = store.read_bytes()
    options = {"data_dir": data_dir, "scripts_dir": scripts_dir, "provenance": {"in_docker": False}}

    # 2. Preview and check the store is unchanged.
    assert run_pending_migrations(dry_run=True, **options) == [name]
    assert store.read_bytes() == original
    assert sorted(path.name for path in data_dir.iterdir()) == [DATABASE]

    # 3. Apply and check the funding failures are gone or reset, the rest is untouched and a backup exists.
    assert run_pending_migrations(dry_run=False, **options) == [name]
    with closing(sqlite3.connect(store)) as connection:
        remaining = connection.execute("SELECT vault_id, direction, success, attempt, retry_at, failures FROM observation ORDER BY vault_id").fetchall()
    assert remaining == [
        ("1-0x03", "entry", None, rows[3][3], "2026-12-07T00:00:00", 2),
        ("1-0x04", "entry", success, success, None, 0),
        ("143-0x02", "exit", success, success, None, 0),
    ]
    (backup,) = data_dir.glob(f"{DATABASE}.*.backup")
    with closing(sqlite3.connect(backup)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM observation").fetchone() == (5,)

    # 4. Run again and check the runner skips the completed migration.
    assert run_pending_migrations(dry_run=False, **options) == []
