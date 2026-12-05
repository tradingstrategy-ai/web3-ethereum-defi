"""Regression coverage for vault cost publication, retry timing and conditional fees."""

import datetime
import json
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
from eth_typing import HexAddress, HexStr

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.vault import cost_worker, scan_all_chains
from eth_defi.vault.cost_simulation import FixedTransactionFee, VaultCostCandidate, VaultCostObservation, VaultCostSimulator
from eth_defi.vault.cost_worker import DATABASE, complete_publication, make_candidates, open_store, pending_refreshes, read_observations, record_refresh, simulate_published_vault_costs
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
    assert make_candidates([{**row, "chain_id": 9999}]) == []
    assert make_candidates([{**row, "protocol_slug": "morpho", "deposit_manager": None}]) == []
    euler = {**row, "protocol_slug": "euler", "deposit_manager": {"can_deposit": True, "can_redeem": True}}
    assert [candidate.protocol for candidate in make_candidates([euler])] == ["euler"]
    assert make_candidates([row], {}) == []
    vault_id = f"1-{row['address']}"
    generic = {**row, "protocol_slug": "erc-4626"}
    assert [candidate.protocol for candidate in make_candidates([generic], {vault_id: {"features": set()}})] == ["erc-4626"]
    candidates = make_candidates([row], {vault_id: {"features": {ERC4626Feature.ember_like}}})
    assert [candidate.features for candidate in candidates] == [("ember_like",)]
    # A sticky Ember row must follow the current factory's higher-priority Lagoon detection.
    assert make_candidates([row], {vault_id: {"features": {ERC4626Feature.lagoon_like, ERC4626Feature.ember_like}}}) == []
    # Attribution prefers Atoma for these flags, but the factory selects IPOR.
    mixed = {vault_id: {"features": {ERC4626Feature.atoma_like, ERC4626Feature.ipor_like}}}
    assert make_candidates([{**row, "protocol_slug": "atoma"}], mixed) == []
    assert make_candidates([{**row, "protocol_slug": "ipor-fusion"}], mixed) == []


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


def test_scan_uses_latest_published_candidates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A vault removed by the latest publication is skipped when the scan opens a fork."""
    first, removed = (VaultCostCandidate(1, HexAddress(HexStr("0x" + suffix * 20)), "ember") for suffix in ("45", "46"))
    record_refresh(tmp_path, 1)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [first, removed])
    record_refresh(tmp_path, 1)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [first])
    simulator = Mock(spec=VaultCostSimulator, usable=True)

    def simulate(candidate: VaultCostCandidate, directions: tuple[str, ...], *, batch_payout: bool) -> dict[str, VaultCostObservation]:
        assert candidate == first
        return {direction: VaultCostObservation(direction, "direct_investor", "2026-12-05T00:00:00Z", 25, "first", status="success") for direction in directions}

    simulator.simulate.side_effect = simulate
    monkeypatch.setattr(VaultCostSimulator, "fork", Mock(return_value=nullcontext(simulator)))
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")
    simulate_published_vault_costs(tmp_path, {1})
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
    assert simulate_published_vault_costs(tmp_path, {1, 8453}) == {1: "JSONDecodeError"}


def test_worker_keeps_success_after_failed_remeasurement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed exit refresh must preserve its last successful quote and timestamp."""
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
        simulate_published_vault_costs(tmp_path, {1})
    # Restarting during backoff must not open another fork.
    simulate_published_vault_costs(tmp_path, {1})
    assert fork.call_count == 2
    simulator.simulate.assert_called_with(candidate, ("exit",), batch_payout=False)
    snapshot = read_observations(tmp_path, [candidate])[candidate.vault_id]["default"]
    assert snapshot["entry"]["last_success"]["observed_at"] == entry.observed_at
    assert snapshot["exit"]["last_success"]["observed_at"] == success.observed_at
    assert snapshot["exit"]["last_attempt"]["status"] == "unavailable"
    reclassified = VaultCostCandidate(candidate.chain_id, candidate.address, "upshift")
    assert read_observations(tmp_path, [reclassified]) == {}


@pytest.mark.parametrize("published", [True, False, None], ids=["uploaded", "upload-failed", "skipped"])
def test_costs_run_at_end_of_published_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, published: bool | None) -> None:
    """Only a successful top-vaults upload starts the final stage on configured discovery chains."""
    stages = []

    def publish(**kwargs: object) -> dict[str, bool]:
        stages.append("publication")
        return {"export-top-vaults-json": published} if published is not None else {}

    def simulate(data_dir: Path, chains: set[int]) -> dict[int, str]:
        assert data_dir == tmp_path
        assert chains == {1}
        assert not (data_dir / "post-processing-pending.json").exists()
        stages.append("simulation")
        return {}

    monkeypatch.setattr(scan_all_chains, "run_post_processing", publish)
    monkeypatch.setattr(scan_all_chains, "simulate_published_vault_costs", simulate)
    scan_all_chains.run_scan_tick(
        chains=[],
        capacity_chains=[scan_all_chains.ChainConfig("Ethereum", "JSON_RPC_ETHEREUM"), scan_all_chains.ChainConfig("Base", "JSON_RPC_BASE", scan_vaults=False)],
        active_protocols=[],
        scan_prices=False,
        scan_hypercore=False,
        scan_grvt=False,
        scan_lighter=False,
        scan_hibachi=False,
        scan_apex=False,
        scan_core3=False,
        scan_currency_rates=False,
        max_workers=1,
        core3_max_workers=1,
        currency_api_max_workers=1,
        frequency="1h",
        retry_count=0,
        publication_retry=True,
        skip_post_processing=False,
        skip_cleaning=False,
        skip_top_vaults=published is None,
        skip_sparklines=True,
        skip_metadata=True,
        skip_data=True,
        skip_samples=True,
        vault_db_path=tmp_path / "vaults.pickle",
        uncleaned_price_path=tmp_path / "prices.parquet",
        reader_state_path=tmp_path / "state.pickle",
        hyperliquid_db_path=tmp_path / "hyperliquid.duckdb",
        hyperliquid_hf_db_path=tmp_path / "hf.duckdb",
        grvt_db_path=tmp_path / "grvt.duckdb",
        lighter_db_path=tmp_path / "lighter.duckdb",
        hibachi_db_path=tmp_path / "hibachi.duckdb",
        apex_db_path=tmp_path / "apex.duckdb",
        bkp_files=[],
        bkp_dir=tmp_path / "backups",
        rpc_tracking_database_path=tmp_path / "rpc.duckdb",
    )
    assert stages == (["publication", "simulation"] if published else ["publication"])
    assert (tmp_path / "post-processing-pending.json").exists() == (published is False)
