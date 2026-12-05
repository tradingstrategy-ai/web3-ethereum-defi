"""Verify publication handoff, retry state and fee record semantics."""

import datetime
import json
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

from eth_typing import HexAddress, HexStr

from eth_defi.compat import native_datetime_utc_now
from eth_defi.vault import cost_worker
from eth_defi.vault.cost_simulation import FixedTransactionFee, VaultCostCandidate, VaultCostObservation, VaultCostSimulator
from eth_defi.vault.cost_worker import complete_publication, make_candidates, open_store, pending_refreshes, record_refresh
from eth_defi.vault_protocols.migration import discover_migrations


def test_publish_cost_inventory_after_completed_upload(tmp_path: Path) -> None:
    candidate = VaultCostCandidate(1, HexAddress(HexStr("0x" + "45" * 20)), "ember")
    record_refresh(tmp_path, 1)
    pending = pending_refreshes(tmp_path)
    assert set(pending) == {1}
    assert cost_worker._inventory(tmp_path)[0] == {}
    complete_publication(tmp_path, pending, [candidate])
    assert cost_worker._inventory(tmp_path)[0][candidate.vault_id].protocol == "ember"
    assert pending_refreshes(tmp_path) == {}


def test_published_protocol_and_stablecoin_gate() -> None:
    row = {"chain_id": 1, "address": "0x" + "ab" * 20, "protocol_slug": "ember", "denomination": "USDC"}
    assert len(make_candidates([row])) == 1
    assert make_candidates([{**row, "denomination": "WETH"}]) == []
    assert make_candidates([{**row, "protocol_slug": "morpho"}]) == []
    assert make_candidates([row], {}) == []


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
    assert set(cost_worker._inventory(tmp_path)[1]) == {8453}
    record_refresh(tmp_path, 8453)
    (tmp_path / "vault-cost-inventory" / "1.pending").write_text("[]")
    assert set(pending_refreshes(tmp_path)) == {8453}


def test_worker_keeps_success_after_failed_remeasurement(tmp_path: Path) -> None:
    """Commit separately and preserve a dated success across store reopen."""
    candidate = VaultCostCandidate(1, HexAddress(HexStr("0x" + "45" * 20)), "ember")
    now = native_datetime_utc_now()
    prior = now - datetime.timedelta(days=30)
    success = VaultCostObservation("entry", "direct_investor", prior.isoformat() + "Z", 25, "first", status="success")
    failed = VaultCostObservation("entry", "direct_investor", now.isoformat() + "Z", 26, "second", status="unavailable")
    simulator = Mock(spec=VaultCostSimulator)
    simulator.simulate.side_effect = [{"entry": success}, {"entry": failed}]

    path = tmp_path / "costs.sqlite"
    with closing(open_store(path)) as connection:
        cost_worker._run_candidate(connection, simulator, candidate, "default", prior, prior)
    with closing(open_store(path)) as connection:
        cost_worker._run_candidate(connection, simulator, candidate, "default", now + datetime.timedelta(hours=1), now)
        last_success, last_attempt = connection.execute("SELECT success, attempt FROM observation WHERE direction='entry'").fetchone()
        assert json.loads(last_success)["observed_at"] == success.observed_at
        assert json.loads(last_attempt)["status"] == "unavailable"
