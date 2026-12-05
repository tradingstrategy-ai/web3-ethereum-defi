"""Verify publication handoff, retry state and fee record semantics."""

import datetime
import json
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
from eth_typing import HexAddress, HexStr

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.vault import cost_worker
from eth_defi.vault.cost_simulation import FixedTransactionFee, VaultCostCandidate, VaultCostObservation, VaultCostSimulator
from eth_defi.vault.cost_worker import DATABASE, INVENTORY, complete_publication, make_candidates, open_store, pending_refreshes, read_observations, record_refresh, run_worker
from eth_defi.vault_protocols.migration import discover_migrations


def test_publish_cost_inventory_after_completed_upload(tmp_path: Path) -> None:
    candidate = VaultCostCandidate(1, HexAddress(HexStr("0x" + "45" * 20)), "ember")
    record_refresh(tmp_path, 1)
    pending = pending_refreshes(tmp_path)
    assert set(pending) == {1}
    receipt = tmp_path / INVENTORY / "1.json"
    assert not receipt.exists()
    complete_publication(tmp_path, pending, [candidate])
    assert json.loads(receipt.read_text())["candidates"][0]["address"] == candidate.address
    assert pending_refreshes(tmp_path) == {}


def test_published_protocol_and_stablecoin_gate() -> None:
    row = {"chain_id": 1, "address": "0x" + "ab" * 20, "protocol_slug": "ember", "denomination": "USDC"}
    assert len(make_candidates([row])) == 1
    assert make_candidates([{**row, "denomination": "WETH"}]) == []
    assert make_candidates([{**row, "protocol_slug": "morpho"}]) == []
    assert make_candidates([row], {}) == []
    vault_id = f"1-{row['address']}"
    candidates = make_candidates([row], {vault_id: {"features": {ERC4626Feature.ember_like}}})
    assert [candidate.features for candidate in candidates] == [("ember_like",)]
    # A sticky Ember row must follow the current factory's higher-priority Lagoon detection.
    assert make_candidates([row], {vault_id: {"features": {ERC4626Feature.lagoon_like, ERC4626Feature.ember_like}}}) == []


def test_cost_age_and_retry_boundary() -> None:
    now = datetime.datetime(2026, 12, 5)
    exactly_due = now - datetime.timedelta(days=30)
    success = json.dumps({"observed_at": exactly_due.isoformat() + "Z"})
    assert cost_worker._is_due(success, None, now, now)
    assert not cost_worker._is_due(success, None, now, now - datetime.timedelta(seconds=1))
    assert not cost_worker._is_due(None, (now + datetime.timedelta(seconds=1)).isoformat(), now, now)
    assert cost_worker._is_due(None, now.isoformat(), now, now)


def test_activation_charge_applicability() -> None:
    fee = FixedTransactionFee("USDC", "1000000", 6, "deposit", "https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/activation-gas-fee", "new_recipient")
    assert fee.applies(True)
    assert fee.applies(False) is False
    assert fee.applies(None) is None


def test_numbered_cost_store_is_packaged(tmp_path: Path) -> None:
    names = {migration.name for migration in discover_migrations()}
    assert "122-vault-cost-simulation.py" in names
    for _ in range(2):
        with closing(open_store(tmp_path / "costs.sqlite")) as connection:
            assert connection.execute("SELECT COUNT(*) FROM observation").fetchone() == (0,)


def test_invalid_receipt_leaves_other_chains_usable(tmp_path: Path) -> None:
    """An incomplete handoff cannot stop work from a successful chain."""
    record_refresh(tmp_path, 1)
    record_refresh(tmp_path, 8453)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [])
    (tmp_path / "vault-cost-inventory" / "1.json").write_text('{"candidates": [], "digest": "incorrect"}')
    with closing(open_store(tmp_path / DATABASE)) as connection:
        assert cost_worker._process_inventories(connection, tmp_path, set()) == {1: "ValueError"}
    record_refresh(tmp_path, 8453)
    (tmp_path / "vault-cost-inventory" / "1.pending").write_text("[]")
    assert set(pending_refreshes(tmp_path)) == {8453}


def test_worker_keeps_success_after_failed_remeasurement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Resume after a failed exit and publish its dated success until the retry is due."""
    candidate = VaultCostCandidate(1, HexAddress(HexStr("0x" + "45" * 20)), "ember")
    now = datetime.datetime(2026, 12, 5)
    prior = now - datetime.timedelta(days=30)
    success = VaultCostObservation("exit", "direct_investor", prior.isoformat() + "Z", 25, "first", status="success")
    entry = VaultCostObservation("entry", "direct_investor", (prior + datetime.timedelta(hours=1)).isoformat() + "Z", 25, "first", status="success")
    failed = VaultCostObservation("exit", "direct_investor", now.isoformat() + "Z", 26, "second", status="unavailable")
    simulator = Mock(spec=VaultCostSimulator, usable=True)
    simulator.simulate.side_effect = [{"entry": entry, "exit": success}, {"exit": failed}]
    fork = Mock(return_value=nullcontext(simulator))
    monkeypatch.setattr(VaultCostSimulator, "fork", fork)
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")

    assert read_observations(tmp_path, [candidate]) == {}
    assert not (tmp_path / DATABASE).exists()
    for published in (prior, now):
        monkeypatch.setattr(cost_worker, "native_datetime_utc_now", lambda: published)
        record_refresh(tmp_path, 1)
        complete_publication(tmp_path, pending_refreshes(tmp_path), [candidate])
        run_worker(tmp_path, chains={1}, poll_seconds=1, once=True)
    # Restart within backoff. The healthy entry and the failed exit are both skipped.
    run_worker(tmp_path, chains={1}, poll_seconds=1, once=True)
    assert fork.call_count == 2
    simulator.simulate.assert_called_with(candidate, ("exit",), batch_payout=False)
    snapshot = read_observations(tmp_path, [candidate])[candidate.vault_id]["default"]
    assert snapshot["entry"]["last_success"]["observed_at"] == entry.observed_at
    assert snapshot["exit"]["last_success"]["observed_at"] == success.observed_at
    assert snapshot["exit"]["last_attempt"]["status"] == "unavailable"
    reclassified = VaultCostCandidate(candidate.chain_id, candidate.address, "upshift")
    assert read_observations(tmp_path, [reclassified]) == {}
