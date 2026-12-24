"""Check the ECO fee migration through the numbered runner and scanner scheduler."""

import datetime
import json
import sqlite3
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
from eth_typing import HexAddress
from hexbytes import HexBytes

from eth_defi.vault import cost_worker
from eth_defi.vault.cost_fee import VaultStepFee
from eth_defi.vault.cost_simulation import ROUTE_REVISION, VaultCostCandidate, VaultCostForkPoint, VaultCostObservation, VaultCostSimulator, VaultCostStatus, VaultCostStep
from eth_defi.vault.cost_worker import DATABASE, complete_publication, open_store, pending_refreshes, read_observations, record_refresh, simulate_published_vault_costs
from eth_defi.vault_protocols.migration import discover_migrations, load_state, run_pending_migrations


def test_remeasure_incomplete_eco_fees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: PLR0914
    """Make only the still-unpriced legacy receipts due for the new estimator.

    1. Publish an inventory with legacy and new-estimator receipts.
    2. Preview and apply the numbered migration, preserving the original receipts.
    3. Run the normal scanner scheduler and check the new fee can be exported.
    """
    # 1. Seed a recent entry which the ordinary refresh would leave in place.
    data_dir = tmp_path / "data"
    scripts_dir = tmp_path / "scripts"
    data_dir.mkdir()
    scripts_dir.mkdir()
    name = "130-remeasure-eco-vault-fees.py"
    spec = next(spec for spec in discover_migrations() if spec.name == name)
    (scripts_dir / name).write_bytes(spec.source)
    now = datetime.datetime.fromisoformat("2026-12-08T14:00:00")
    monkeypatch.setattr(cost_worker, "native_datetime_utc_now", lambda: now)
    detrade = VaultCostCandidate(8453, HexAddress("0x8092ca384d44260ea4feaf7457b629b8dc6f88f0"), "lagoon-finance")
    yo_looper = VaultCostCandidate(8453, HexAddress("0x1166250d1d6b5a1dbb73526257f6bb2bbe235295"), "ipor-fusion")
    other = VaultCostCandidate(8453, HexAddress("0x" + "12" * 20), "lagoon-finance")
    record_refresh(data_dir, 8453)
    complete_publication(data_dir, pending_refreshes(data_dir), [detrade, yo_looper, other])

    legacy = {"status": "success", "observed_at": now.isoformat() + "Z", "totals": [{"total_cost_raw": None}]}
    legacy_priced = {**legacy, "totals": [{"total_cost_raw": "900"}]}
    estimator_unpriced = {**legacy, "fee_estimate": None}
    retry_at = (now + datetime.timedelta(hours=1)).isoformat()
    revision = f"{ROUTE_REVISION}:lagoon-finance:"
    rows = {
        (detrade.vault_id, revision, "default", "entry"): legacy,
        (detrade.vault_id, revision, "default", "exit"): legacy_priced,
        (detrade.vault_id, revision, "third_party_batch", "exit"): legacy,
        (detrade.vault_id, "old revision", "default", "entry"): legacy,
        (yo_looper.vault_id, f"{ROUTE_REVISION}:ipor-fusion:", "default", "entry"): estimator_unpriced,
        (yo_looper.vault_id, f"{ROUTE_REVISION}:ipor-fusion:", "default", "exit"): legacy_priced,
        (other.vault_id, revision, "default", "entry"): legacy,
        (other.vault_id, revision, "default", "exit"): legacy,
    }
    store = data_dir / DATABASE
    with closing(open_store(store)) as connection, connection:
        connection.executemany(
            "INSERT INTO observation VALUES (?, ?, ?, ?, ?, ?, ?, 3)",
            [(*key, json.dumps(observation), json.dumps(observation), retry_at) for key, observation in rows.items()],
        )
    original = store.read_bytes()

    # 2. The runner must preserve complete, unrelated and superseded observations.
    options = {"data_dir": data_dir, "scripts_dir": scripts_dir}
    assert run_pending_migrations(dry_run=True, **options) == [name]
    assert store.read_bytes() == original
    assert list(data_dir.iterdir()) == [store]
    assert run_pending_migrations(dry_run=False, **options) == [name]
    not_reset = load_state(data_dir / "migration.json")[name]["other_data"]["not_reset"]
    assert f"{detrade.vault_id}:entry" not in not_reset
    assert f"{detrade.vault_id}:exit" in not_reset
    assert f"{yo_looper.vault_id}:entry" in not_reset
    assert pending_refreshes(data_dir) == {}
    with closing(open_store(store)) as connection:
        saved = {tuple(row[:4]): tuple(row[4:]) for row in connection.execute("SELECT * FROM observation")}
    target = (detrade.vault_id, revision, "default", "entry")
    expected = {key: (json.dumps(observation), json.dumps(observation), retry_at, 3) for key, observation in rows.items()}
    assert saved == {**expected, target: (None, json.dumps(legacy), None, 0)}
    (backup,) = data_dir.glob("*.backup")
    with closing(sqlite3.connect(backup)) as connection:
        assert {tuple(row[:4]): tuple(row[4:]) for row in connection.execute("SELECT * FROM observation")} == expected

    # 3. Stub the fork, leaving scheduling, storage and export on their normal paths.
    step = VaultCostStep("deposit", 8453, "0x12", 100, 150, 100, "2", "200", "ETH", reference_fee=VaultStepFee(total_raw=250, basis="source_estimate"))
    measured = VaultCostObservation("entry", "direct_investor", now.isoformat() + "Z", 45, "0x12", status=VaultCostStatus.success, steps=[step])
    simulator = Mock(spec=VaultCostSimulator, usable=True)
    simulator.simulate.return_value = {"entry": measured}
    monkeypatch.setattr(cost_worker, "read_json_rpc_url", Mock(return_value="http://localhost:8545"))
    monkeypatch.setattr(VaultCostSimulator, "fetch_fork_point", Mock(return_value=VaultCostForkPoint(45, HexBytes("0x12"), 2, "fork_header")))
    monkeypatch.setattr(VaultCostSimulator, "fork", Mock(return_value=nullcontext(simulator)))

    assert simulate_published_vault_costs(data_dir, {8453}, max_workers=1) == {}
    simulator.simulate.assert_called_once_with(detrade, ("entry",), batch_payout=False)
    observations = read_observations(data_dir, [detrade])[detrade.vault_id]["default"]
    assert observations["entry"]["last_success"]["fee_estimate"]["totals"][0]["total_cost_raw"] == "250"
    assert run_pending_migrations(dry_run=False, **options) == []
