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
from eth_defi.vault.cost_worker import DATABASE, complete_publication, make_candidates, open_store, pending_refreshes, read_observations, record_refresh, run_worker
from eth_defi.vault_protocols.migration import discover_migrations


def test_publish_cost_inventory_after_completed_upload(tmp_path: Path) -> None:
    candidate = VaultCostCandidate(1, HexAddress(HexStr("0x" + "45" * 20)), "ember")
    record_refresh(tmp_path, 1)
    pending = pending_refreshes(tmp_path)
    with closing(open_store(tmp_path / DATABASE)) as reader:
        assert reader.execute("SELECT COUNT(*) FROM chain_inventory WHERE published > 0").fetchone() == (0,)
        record_refresh(tmp_path, 1)
        newer = pending_refreshes(tmp_path)
        complete_publication(tmp_path, pending, [candidate])
        assert pending_refreshes(tmp_path) == newer
        first = reader.execute("SELECT published, candidates FROM chain_inventory").fetchone()
        assert first[0] == pending[1]
        assert [row["address"] for row in json.loads(first[1])] == [candidate.address]

        complete_publication(tmp_path, newer, [])
        published = reader.execute("SELECT published, completed_at, candidates FROM chain_inventory").fetchone()
        assert published[0] == newer[1] and json.loads(published[2]) == []
        # Replaying either upload must preserve the newer, successfully published empty inventory.
        for replay in (newer, pending):
            complete_publication(tmp_path, replay, [candidate])
        assert reader.execute("SELECT published, completed_at, candidates FROM chain_inventory").fetchone() == published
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


def test_worker_sees_republication_while_simulating(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A new inventory can commit during a fork and remove a vault from remaining work."""
    first, removed = (VaultCostCandidate(1, HexAddress(HexStr("0x" + suffix * 20)), "ember") for suffix in ("45", "46"))
    record_refresh(tmp_path, 1)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [first, removed])
    simulator = Mock(spec=VaultCostSimulator, usable=True)

    def simulate(candidate: VaultCostCandidate, directions: tuple[str, ...], *, batch_payout: bool) -> dict[str, VaultCostObservation]:
        assert candidate == first
        record_refresh(tmp_path, 1)
        complete_publication(tmp_path, pending_refreshes(tmp_path), [])
        return {direction: VaultCostObservation(direction, "direct_investor", "2026-12-05T00:00:00Z", 25, "first", status="success") for direction in directions}

    simulator.simulate.side_effect = simulate
    monkeypatch.setattr(VaultCostSimulator, "fork", Mock(return_value=nullcontext(simulator)))
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")
    run_worker(tmp_path, chains={1}, poll_seconds=1, once=True)
    simulator.simulate.assert_called_once_with(first, ("entry", "exit"), batch_payout=False)
    assert pending_refreshes(tmp_path) == {}
    assert set(read_observations(tmp_path, [first, removed])) == {first.vault_id}


def test_invalid_published_inventory_is_isolated_to_its_chain(tmp_path: Path) -> None:
    for chain_id in (1, 8453):
        record_refresh(tmp_path, chain_id)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [])
    with closing(open_store(tmp_path / DATABASE)) as connection:
        with connection:
            connection.execute("UPDATE chain_inventory SET candidates='invalid' WHERE chain_id=1")
        assert cost_worker._process_inventories(connection, set()) == {1: "JSONDecodeError"}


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
