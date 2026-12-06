"""Regression coverage for vault cost publication, retry timing and conditional fees."""

import datetime
import json
from collections.abc import Iterator
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from threading import Barrier, Event, get_ident
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from eth_typing import HexAddress, HexStr
from hexbytes import HexBytes

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.erc_4626.vault_protocol.yearn.compounder import YearnCompounderVault
from eth_defi.erc_4626.vault_protocol.yearn.vault import YearnV3Vault
from eth_defi.rpc_url import register_rpc_url
from eth_defi.trace import TransactionAssertionError
from eth_defi.vault import cost_simulation, cost_worker, scan_all_chains
from eth_defi.vault.cost_simulation import FixedTransactionFee, VaultCostAttemptTimeout, VaultCostCandidate, VaultCostForkPoint, VaultCostObservation, VaultCostSimulator, VaultCostStep, get_cost_simulation_adapter, get_cost_simulation_adapters
from eth_defi.vault.cost_worker import DATABASE, complete_publication, make_candidates, open_store, pending_refreshes, read_observations, record_refresh, simulate_published_vault_costs
from eth_defi.vault.deposit_redeem import CannotParseRedemptionTransaction, VaultDepositManager, VaultRequestInvariantViolation, VaultTransactionFailed
from eth_defi.vault_protocols.migration import discover_migrations


@pytest.fixture(autouse=True)
def mock_fork_point(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep control of fork outcomes in this process without upstream RPC calls."""
    monkeypatch.setenv("VAULT_COST_MAX_WORKERS", "1")
    monkeypatch.setattr(VaultCostSimulator, "fetch_fork_point", Mock(return_value=VaultCostForkPoint(45, HexBytes("0x12"), None, "test")))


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


def test_cost_dispatch_honours_yearn_attribution_and_capability() -> None:
    row = {"chain_id": 1, "address": "0x" + "ab" * 20, "protocol_slug": "erc-4626", "denomination": "USDC"}
    vault_id = f"1-{row['address']}"
    features = {ERC4626Feature.yearn_v3_like, ERC4626Feature.yearn_registry_excluded}
    assert get_cost_simulation_adapters()["erc-4626"] is ERC4626Vault
    assert get_cost_simulation_adapter("erc-4626") is ERC4626Vault
    assert get_cost_simulation_adapter("erc-4626", features) is YearnV3Vault
    assert get_cost_simulation_adapter("yearn", features) is None
    assert len(make_candidates([{**row, "features": [feature.value for feature in features]}])) == 1
    assert len(make_candidates([row], {vault_id: {"features": features}})) == 1
    assert len(make_candidates([{**row, "features": []}])) == 1
    # Registry exclusions affect publication; the compounder manager still
    # supplies the calls for the generic listing.
    compounder = {ERC4626Feature.yearn_compounder_like, ERC4626Feature.yearn_registry_excluded}
    assert get_cost_simulation_adapter("erc-4626", compounder) is YearnCompounderVault
    labels = tuple(sorted(feature.value for feature in compounder))
    from_export = make_candidates([{**row, "features": list(labels)}])
    from_catalogue = make_candidates([row], {vault_id: {"features": compounder}})
    assert from_export == from_catalogue
    assert len(from_export) == 1
    assert from_export[0].features == labels


def test_morpho_cost_dispatch_preserves_the_vault_version() -> None:
    """Canonical Morpho vaults share a slug but require different managers."""
    row = {
        "chain_id": 1,
        "address": "0x" + "ab" * 20,
        "protocol_slug": "morpho",
        "denomination": "USDC",
    }
    for adapter, features in (
        (MorphoV1Vault, [ERC4626Feature.euler_earn_like, ERC4626Feature.morpho_like]),
        (MorphoV2Vault, [ERC4626Feature.morpho_v2_like]),
    ):
        assert get_cost_simulation_adapter("morpho", set(features)) is adapter
        capability = object.__new__(adapter).get_deposit_manager_capability()
        assert capability is not None
        assert capability.can_deposit and capability.can_redeem
        flags = tuple(feature.value for feature in features)
        assert [candidate.features for candidate in make_candidates([{**row, "features": list(flags)}])] == [flags]
    # The capped VaultMorpho implementation has different execution rules.
    assert make_candidates([{**row, "features": [ERC4626Feature.vault_morpho_like.value, ERC4626Feature.morpho_like.value]}]) == []


@pytest.mark.parametrize(
    "error_type,restore,reason,chain_error",
    [
        (CannotParseRedemptionTransaction, True, "CannotParseRedemptionTransaction", None),
        (TransactionAssertionError, True, "TransactionAssertionError", None),
        (VaultTransactionFailed, True, "InsufficientLiquidity", None),
        (VaultRequestInvariantViolation, True, None, "VaultRequestInvariantViolation"),
        (KeyError, True, None, None),
        (CannotParseRedemptionTransaction, False, "CannotParseRedemptionTransaction", None),
        (VaultCostAttemptTimeout, True, "fork_timeout", None),
    ],
)
def test_worker_handles_exit_failure_at_the_fork_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error_type: type[BaseException],
    restore: bool,
    reason: str | None,
    chain_error: str | None,
) -> None:
    """An exit failure can preserve costs and allow a fresh vault snapshot."""
    first, second = (VaultCostCandidate(1, HexAddress(HexStr("0x" + suffix * 20)), "erc-4626") for suffix in ("45", "46"))
    rpc_url = "https://rpc.example.invalid/my-private-test-token"
    register_rpc_url(rpc_url)
    message = f"Exit failed at {rpc_url}"
    if error_type is VaultTransactionFailed:
        error = error_type(message, decoded_error="InsufficientLiquidity", preflight_result="not-enough-liquidity")
    else:
        error = error_type(message)
    process = Mock(return_value=100_000)
    simulator = object.__new__(VaultCostSimulator)
    simulator.web3 = Mock()
    simulator.chain_id = 1
    simulator.block = {"number": 45, "hash": HexBytes("0x12")}
    simulator.usable = True
    simulator.gas_price_basis = "fork_block_base_fee"
    manager = Mock()
    vault = SimpleNamespace(
        get_deposit_manager_capability=lambda: SimpleNamespace(can_deposit=True, can_redeem=True, deposit_flow="synchronous", redemption_flow="synchronous"),
        denomination_token=SimpleNamespace(is_stablecoin_like=lambda: True),
        deposit_manager=manager,
    )
    monkeypatch.setattr(cost_simulation, "create_vault_instance", Mock(return_value=vault))
    monkeypatch.setattr(cost_simulation, "detect_vault_features", Mock(return_value=set()))
    monkeypatch.setattr(cost_simulation, "snapshot", Mock(return_value="0x1"))
    revert = Mock(side_effect=[False, True, True] if not restore else None, return_value=True)
    monkeypatch.setattr(cost_simulation, "revert", revert)
    monkeypatch.setattr(simulator, "_deposit", process)
    must_restart = not restore or error_type is VaultCostAttemptTimeout
    failures = iter((error, error, None) if must_restart else (error, None))

    def redeem(manager: VaultDepositManager, observation: VaultCostObservation, shares: int, *, batch_payout: bool) -> None:
        observation.steps.append(VaultCostStep("approve", 1, "0x12", 50_000, 55_000, 50_000, "10", "500000", "ETH"))
        if failure := next(failures):
            raise failure

    monkeypatch.setattr(simulator, "_redeem", redeem)
    opened = []

    @contextmanager
    def open_fork(rpc_url: str, chain_id: int, *, point: VaultCostForkPoint) -> Iterator[VaultCostSimulator]:
        # The next attempt receives a fresh fork, even though its call
        # fixtures and simulated observations are shared in this test.
        simulator.usable = True
        opened.append(point)
        yield simulator

    monkeypatch.setattr(VaultCostSimulator, "fork", open_fork)
    monkeypatch.setenv("JSON_RPC_ETHEREUM", rpc_url)

    now = datetime.datetime(2026, 12, 5)
    prior = now - datetime.timedelta(days=60)
    monkeypatch.setattr(cost_worker, "native_datetime_utc_now", lambda: prior)
    saved = VaultCostObservation("exit", "direct_investor", prior.isoformat() + "Z", 44, "0x11", status="success")
    first_run = Mock(spec=VaultCostSimulator, usable=True)
    first_run.simulate.return_value = {"exit": saved}
    with monkeypatch.context() as override:
        override.setattr(VaultCostSimulator, "fork", Mock(return_value=nullcontext(first_run)))
        record_refresh(tmp_path, 1)
        complete_publication(tmp_path, pending_refreshes(tmp_path), [first])
        assert simulate_published_vault_costs(tmp_path, {1}) == {}

    monkeypatch.setattr(cost_worker, "native_datetime_utc_now", lambda: now)
    record_refresh(tmp_path, 1)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [first, second])
    with caplog.at_level("DEBUG"):
        errors = simulate_published_vault_costs(tmp_path, {1})
    results = read_observations(tmp_path, [first, second])
    first_routes = results[first.vault_id]["default"]
    assert first_routes["exit"]["last_success"]["observed_at"] == saved.observed_at
    if reason:
        assert first_routes["entry"]["last_success"]
        attempt = first_routes["exit"]["last_attempt"]
        assert attempt["reason"] == reason
        assert attempt["steps"][0]["gas_used"] == 50_000
        assert attempt["totals"][0]["execution_cost_raw"] is None
    else:
        assert "entry" not in first_routes
    assert errors == ({1: chain_error} if chain_error else {})
    assert (second.vault_id in results) is (chain_error is None)
    if error_type is VaultCostAttemptTimeout:
        # Both attempts abandon a stuck provider without trying a revert.
        assert revert.call_count == 1
        assert len(opened) == 3
    elif not restore:
        assert revert.call_count == 3
        assert len(opened) == 2
    elif error_type is KeyError:
        assert revert.call_count == 2
        assert len(opened) == 2
    else:
        assert revert.call_count == (1 if chain_error else 2)
        assert len(opened) == 1
    assert len(set(opened)) == 1
    assert "my-private-test-token" not in caplog.text
    assert "my-private-test-token" not in json.dumps(results)


def test_cost_pool_keeps_four_workers_busy_past_a_slow_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep four forks busy and save results from fast vaults before a slow one finishes."""
    candidates = [VaultCostCandidate(1, HexAddress(HexStr(f"0x{index:040x}")), "ember") for index in range(1, 7)]
    record_refresh(tmp_path, 1)
    complete_publication(tmp_path, pending_refreshes(tmp_path), candidates)
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")
    # Use threads for the scheduler test. The process entry point is exercised
    # by the real fork preview, while this substitute can synchronise vaults
    # without using signals or exposing the scanner's connection to workers.
    monkeypatch.setattr(cost_worker, "ProcessPoolExecutor", lambda **kwargs: ThreadPoolExecutor(max_workers=kwargs["max_workers"]))
    all_first_jobs_started = Barrier(4, timeout=10)
    fifth_job_started = Event()
    processed: dict[str, int] = {}
    fork_points = []

    def measure(rpc_url: str, point: VaultCostForkPoint, candidate: VaultCostCandidate, scenario: str, directions: tuple[str, ...]) -> cost_worker._ForkResult:
        processed[candidate.vault_id] = get_ident()
        fork_points.append(point)
        if candidate in candidates[:4]:
            all_first_jobs_started.wait()
        if candidate == candidates[0]:
            assert fifth_job_started.wait(timeout=10)
        if candidate == candidates[4]:
            fifth_job_started.set()
        return cost_worker._ForkResult(
            {direction: VaultCostObservation(direction, "direct_investor", "2026-12-05T00:00:00Z", point.number, point.block_hash.hex(), status="success") for direction in directions},
            started=True,
        )

    monkeypatch.setattr(cost_worker, "_simulate_in_worker", measure)
    assert simulate_published_vault_costs(tmp_path, {1}, max_workers=4) == {}
    assert len({processed[candidate.vault_id] for candidate in candidates[:4]}) == 4
    assert set(processed.values()) == {processed[candidate.vault_id] for candidate in candidates[:4]}
    assert len(set(fork_points)) == 1
    results = read_observations(tmp_path, candidates)
    assert set(results) == {candidate.vault_id for candidate in candidates}
    for routes in results.values():
        assert routes["default"]["entry"]["last_success"]["fork_block"] == 45
        assert routes["default"]["exit"]["last_success"]["fork_block"] == 45


def test_cost_pool_recovers_for_the_next_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep delivered receipts and use a replacement pool for the next chain."""
    completed, crashed, next_chain = (VaultCostCandidate(chain_id, HexAddress(HexStr(f"0x{index:040x}")), "ember") for index, chain_id in enumerate((1, 1, 8453), start=1))
    for chain_id in (1, 8453):
        record_refresh(tmp_path, chain_id)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [completed, crashed, next_chain])
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")
    monkeypatch.setenv("JSON_RPC_BASE", "http://localhost:8545")

    success = cost_worker._ForkResult(
        {direction: VaultCostObservation(direction, "direct_investor", "2026-12-05T00:00:00Z", 45, "0x12", status="success") for direction in ("entry", "exit")},
        started=True,
    )
    saved: Future[cost_worker._ForkResult] = Future()
    saved.set_result(success)
    failed: Future[cost_worker._ForkResult] = Future()
    failed.set_exception(BrokenProcessPool("Worker exited during vault simulation"))
    first = MagicMock(spec=ProcessPoolExecutor)
    first.__enter__.return_value = first
    first.submit.side_effect = [saved, failed]
    replacement = MagicMock(spec=ProcessPoolExecutor)
    replacement.__enter__.return_value = replacement
    replacement.submit.return_value = saved
    monkeypatch.setattr(cost_worker, "ProcessPoolExecutor", Mock(side_effect=[first, replacement]))

    assert simulate_published_vault_costs(tmp_path, {1, 8453}, max_workers=2) == {1: "BrokenProcessPool"}
    results = read_observations(tmp_path, [completed, crashed, next_chain])
    assert set(results) == {completed.vault_id, next_chain.vault_id}
    for routes in results.values():
        assert routes["default"]["exit"]["last_success"]["fork_block"] == 45
    first.__exit__.assert_called_once()
    replacement.__exit__.assert_called_once()


def test_cost_age_and_retry_boundary() -> None:
    now = datetime.datetime(2026, 12, 5)
    cutoff = now - datetime.timedelta(days=45)
    success = json.dumps({"observed_at": cutoff.isoformat() + "Z"})
    assert cost_worker._is_due(success, None, now, cutoff)
    assert not cost_worker._is_due(success, None, now, cutoff - datetime.timedelta(seconds=1))
    assert not cost_worker._is_due(None, (now + datetime.timedelta(seconds=1)).isoformat(), now, cutoff)
    assert cost_worker._is_due(None, now.isoformat(), now, cutoff)


def test_cost_refresh_is_staggered_by_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Vaults measured together come due on different published inventories."""
    earlier, later = (VaultCostCandidate(1, HexAddress(HexStr("0x" + suffix * 20)), "ember") for suffix in ("45", "46"))
    candidates = [earlier, later]
    start = datetime.datetime(2026, 12, 5)
    now = start
    monkeypatch.setattr(cost_worker, "native_datetime_utc_now", lambda: now)
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")

    def measure(_candidate: VaultCostCandidate, directions: tuple[str, ...], *, batch_payout: bool) -> dict[str, VaultCostObservation]:
        assert not batch_payout
        return {direction: VaultCostObservation(direction, "direct_investor", now.isoformat() + "Z", 45, "0x12", status="success") for direction in directions}

    simulator = Mock(spec=VaultCostSimulator, usable=True)
    simulator.simulate.side_effect = measure
    monkeypatch.setattr(VaultCostSimulator, "fork", Mock(return_value=nullcontext(simulator)))

    def publish_and_measure() -> None:
        record_refresh(tmp_path, 1)
        complete_publication(tmp_path, pending_refreshes(tmp_path), candidates)
        assert simulate_published_vault_costs(tmp_path, {1}) == {}

    publish_and_measure()
    assert simulator.simulate.call_count == 2
    simulator.simulate.reset_mock()
    now = start + datetime.timedelta(days=29)
    publish_and_measure()
    simulator.simulate.assert_not_called()
    now = start + datetime.timedelta(days=45)
    publish_and_measure()
    simulator.simulate.assert_called_once_with(earlier, ("entry", "exit"), batch_payout=False)

    simulator.simulate.reset_mock()
    now = start + datetime.timedelta(days=60)
    assert simulate_published_vault_costs(tmp_path, {1}) == {}
    simulator.simulate.assert_not_called()
    publish_and_measure()
    simulator.simulate.assert_called_once_with(later, ("entry", "exit"), batch_payout=False)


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
    prior = now - cost_worker._refresh_age(candidate.vault_id)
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
