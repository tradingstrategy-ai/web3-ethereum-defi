"""Exercise vault cost scheduling across publication, interruption and restart.

The scanner records a refresh, the exporter acknowledges the generation it
uploaded, and the final scan phase reads the published inventory. Tests
drive those boundaries with temporary SQLite state so a later invocation
sees the same attempts, timestamps and last successful measurements.

Controlled fork results and clocks make out-of-order completion, worker
loss and retry deadlines reproducible. Protocol receipts themselves are
exercised on pinned forks in :file:`tests/vault/test_cost_simulation.py`.
"""

import datetime
import json
import logging
import sqlite3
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
from web3.exceptions import ContractLogicError

from eth_defi.erc_4626.core import ERC4626Feature, get_vault_protocol_name
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.erc_4626.vault_protocol.yearn.compounder import YearnCompounderVault
from eth_defi.erc_4626.vault_protocol.yearn.vault import YearnV3Vault
from eth_defi.rpc_url import register_rpc_url
from eth_defi.trace import TransactionAssertionError
from eth_defi.vault import cost_fee, cost_simulation, cost_worker, scan_all_chains
from eth_defi.vault.cost_simulation import VaultCostAttemptTimeout, VaultCostCandidate, VaultCostForkPoint, VaultCostObservation, VaultCostSimulator, VaultCostStatus, VaultCostStep, get_cost_simulation_adapter
from eth_defi.vault.cost_worker import DATABASE, complete_publication, make_candidates, open_store, pending_refreshes, read_observations, record_refresh, simulate_published_vault_costs, summarise_cost_coverage
from eth_defi.vault.deposit_redeem import CannotParseRedemptionTransaction, VaultDepositManager, VaultRequestInvariantViolation, VaultTransactionFailed


@pytest.fixture(autouse=True)
def mock_fork_point(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep control of fork outcomes in this process without upstream RPC calls."""
    monkeypatch.setenv("VAULT_COST_MAX_WORKERS", "1")
    monkeypatch.setattr(VaultCostSimulator, "fetch_fork_point", Mock(return_value=VaultCostForkPoint(45, HexBytes("0x12"), None, "test")))


def test_publish_cost_inventory_after_completed_upload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Measure the latest uploaded candidates and ignore replayed acknowledgements."""
    candidate, removed = (VaultCostCandidate(1, HexAddress(HexStr("0x" + suffix * 20)), "ember") for suffix in ("45", "46"))
    simulator = Mock(spec=VaultCostSimulator, usable=True)
    simulator.simulate.return_value = {direction: VaultCostObservation(direction, "direct_investor", "2026-12-05T00:00:00Z", 25, "first", status=VaultCostStatus.success) for direction in ("entry", "exit")}
    fork = Mock(return_value=nullcontext(simulator))
    monkeypatch.setattr(VaultCostSimulator, "fork", fork)
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")

    record_refresh(tmp_path, 1)
    pending = pending_refreshes(tmp_path)
    assert simulate_published_vault_costs(tmp_path, {1}) == {}
    fork.assert_not_called()
    with closing(open_store(tmp_path / DATABASE)) as reader:
        record_refresh(tmp_path, 1)
        newer = pending_refreshes(tmp_path)
        complete_publication(tmp_path, pending, [candidate, removed])
        assert pending_refreshes(tmp_path) == newer
        generation, rows = reader.execute("SELECT published, candidates FROM chain_inventory").fetchone()
        assert generation == pending[1]
        assert [row["address"] for row in json.loads(rows)] == [candidate.address, removed.address]

        complete_publication(tmp_path, newer, [candidate])
        assert pending_refreshes(tmp_path) == {}
        assert simulate_published_vault_costs(tmp_path, {1}) == {}
        simulator.simulate.assert_called_once_with(candidate, ("entry", "exit"), batch_payout=False)
        assert set(read_observations(tmp_path, [candidate, removed])) == {candidate.vault_id}

        record_refresh(tmp_path, 1)
        empty = pending_refreshes(tmp_path)
        complete_publication(tmp_path, empty, [])
        published = reader.execute("SELECT published, completed_at, candidates FROM chain_inventory").fetchone()
        assert published[0] == empty[1] and json.loads(published[2]) == []
        # Replaying either upload must preserve the newer, successfully published empty inventory.
        for replay in (empty, newer):
            complete_publication(tmp_path, replay, [removed])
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
    """Use the verified wrapper adapter under its public protocol attribution."""
    row = {"chain_id": 1, "address": "0x" + "ab" * 20, "protocol_slug": "erc-4626", "denomination": "USDC"}
    vault_id = f"1-{row['address']}"
    features = {ERC4626Feature.yearn_v3_like, ERC4626Feature.yearn_registry_excluded}
    assert get_cost_simulation_adapter("erc-4626") is ERC4626Vault
    assert get_cost_simulation_adapter("erc-4626", features) is YearnV3Vault
    assert get_cost_simulation_adapter("yearn", features) is None
    assert len(make_candidates([{**row, "features": []}])) == 1

    # A wrapper can invest in Fluid without using the Fluid contract interface.
    compounder = {ERC4626Feature.fluid_like, ERC4626Feature.yearn_compounder_like}
    assert get_vault_protocol_name(compounder) == "Yearn"
    assert get_cost_simulation_adapter("yearn", compounder) is YearnCompounderVault
    assert make_candidates([{**row, "protocol_slug": "fluid"}], {vault_id: {"features": compounder}}) == []

    # Removing Yearn attribution leaves the same technical adapter available
    # to the generic listing, both from a saved export and scanner metadata.
    excluded = compounder | {ERC4626Feature.yearn_registry_excluded}
    assert get_cost_simulation_adapter("erc-4626", excluded) is YearnCompounderVault
    labels = tuple(sorted(feature.value for feature in excluded))
    from_export = make_candidates([{**row, "features": list(labels)}])
    from_catalogue = make_candidates([row], {vault_id: {"features": excluded}})
    expected = [VaultCostCandidate(1, HexAddress(HexStr(row["address"])), "erc-4626", labels)]
    assert from_export == from_catalogue == expected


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
        flags = tuple(feature.value for feature in features)
        assert [candidate.features for candidate in make_candidates([{**row, "features": list(flags)}])] == [flags]
    # The capped VaultMorpho implementation has different execution rules.
    assert make_candidates([{**row, "features": [ERC4626Feature.vault_morpho_like.value, ERC4626Feature.morpho_like.value]}]) == []


def test_current_tvl_excludes_cost_measurement_without_hiding_old_receipts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A low current NAV overrides peak qualification for new measurements."""
    row = {
        "chain_id": 1,
        "address": "0xef53663bb775a51181f04d590f88fc38d6bd5751",
        "protocol_slug": "ipor-fusion",
        "denomination": "USDC",
        "current_nav": 56.99,
        "peak_nav": 18_089.48,
    }
    (candidate,) = make_candidates([row])
    first_export = read_observations(tmp_path, [candidate])[candidate.vault_id]["default"]
    assert first_export["entry"]["last_attempt"]["status"] == VaultCostStatus.too_small_tvl
    record_refresh(tmp_path, 1)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [candidate])
    old = '{"status":"success","totals":[{"gas_used":123456}]}'
    legacy = '{"status":"unavailable","reason":"deposit_capacity_limited"}'
    with closing(open_store(tmp_path / DATABASE)) as connection, connection:
        connection.executemany(
            "INSERT INTO observation (vault_id, revision, scenario, direction, success, attempt) VALUES (?, ?, 'default', ?, ?, ?)",
            [(candidate.vault_id, cost_worker._identity(candidate), "entry", old, old), (candidate.vault_id, cost_worker._identity(candidate), "exit", None, legacy)],
        )
    launch = Mock(side_effect=AssertionError("Below-floor vaults must not fork"))
    monkeypatch.setattr(VaultCostSimulator, "fetch_fork_point", launch)
    assert simulate_published_vault_costs(tmp_path, {1}) == {}
    launch.assert_not_called()
    summary = summarise_cost_coverage(tmp_path, [1])[1]
    assert summary["too_small_tvl"] == 1 and summary["unavailable"] == 0
    observations = read_observations(tmp_path, [candidate])[candidate.vault_id]["default"]
    assert observations["entry"]["last_success"]["totals"] == [{"gas_used": 123456}]
    for direction in ("entry", "exit"):
        attempt = observations[direction]["last_attempt"]
        assert attempt["status"] == VaultCostStatus.too_small_tvl
        assert attempt["fork_block"] is None
        assert "$56.99" in attempt["reason"] and "$10,000" in attempt["reason"]

    (qualified,) = make_candidates([{**row, "current_nav": 10_000}])
    resumed = read_observations(tmp_path, [qualified])[candidate.vault_id]["default"]
    assert resumed["exit"]["last_attempt"]["status"] == VaultCostStatus.not_supported


@pytest.mark.parametrize(
    "error_type,restore,status,chain_error",
    [
        (TransactionAssertionError, True, VaultCostStatus.unknown_smart_contract_error, None),
        (VaultTransactionFailed, True, VaultCostStatus.unknown_smart_contract_error, None),
        (VaultRequestInvariantViolation, True, None, "VaultRequestInvariantViolation"),
        (KeyError, True, None, None),
        (CannotParseRedemptionTransaction, False, VaultCostStatus.unknown_infrastructure_error, None),
        (VaultCostAttemptTimeout, True, VaultCostStatus.unknown_infrastructure_error, None),
    ],
)
def test_worker_handles_exit_failure_at_the_fork_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error_type: type[BaseException],
    restore: bool,
    status: VaultCostStatus | None,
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
        get_simulation_deposit_manager=lambda: manager,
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
    saved = VaultCostObservation("exit", "direct_investor", prior.isoformat() + "Z", 44, "0x11", status=VaultCostStatus.success)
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
    if status:
        assert first_routes["entry"]["last_success"]
        attempt = first_routes["exit"]["last_attempt"]
        assert attempt["status"] == status
        assert attempt["reason"]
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
            {direction: VaultCostObservation(direction, "direct_investor", "2026-12-05T00:00:00Z", point.number, point.block_hash.hex(), status=VaultCostStatus.success) for direction in directions},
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
    """Keep delivered receipts, replace the pool and retry the interrupted vault."""
    completed, crashed, next_chain = (VaultCostCandidate(chain_id, HexAddress(HexStr(f"0x{index:040x}")), "ember") for index, chain_id in enumerate((1, 1, 8453), start=1))
    clock = datetime.datetime(2026, 12, 5)
    monkeypatch.setattr(cost_worker, "native_datetime_utc_now", lambda: clock)
    for chain_id in (1, 8453):
        record_refresh(tmp_path, chain_id)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [completed, crashed, next_chain])
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")
    monkeypatch.setenv("JSON_RPC_BASE", "http://localhost:8545")

    success = cost_worker._ForkResult(
        {direction: VaultCostObservation(direction, "direct_investor", "2026-12-05T00:00:00Z", 45, "0x12", status=VaultCostStatus.success) for direction in ("entry", "exit")},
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

    simulator = Mock(spec=VaultCostSimulator, usable=True)
    simulator.simulate.return_value = success.observations
    monkeypatch.setattr(VaultCostSimulator, "fork", Mock(return_value=nullcontext(simulator)))
    clock += datetime.timedelta(minutes=4, seconds=59)
    assert simulate_published_vault_costs(tmp_path, {1}) == {}
    simulator.simulate.assert_not_called()
    clock += datetime.timedelta(seconds=1)
    assert simulate_published_vault_costs(tmp_path, {1}) == {}
    simulator.simulate.assert_called_once_with(crashed, ("entry", "exit"), batch_payout=False)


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
        return {direction: VaultCostObservation(direction, "direct_investor", now.isoformat() + "Z", 45, "0x12", status=VaultCostStatus.success) for direction in directions}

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


def test_invalid_published_inventory_is_isolated_to_its_chain(tmp_path: Path) -> None:
    for chain_id in (1, 8453):
        record_refresh(tmp_path, chain_id)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [])
    with closing(open_store(tmp_path / DATABASE)) as connection:
        with connection:
            connection.execute("UPDATE chain_inventory SET candidates='invalid' WHERE chain_id=1")
    assert simulate_published_vault_costs(tmp_path, {1, 8453}) == {1: "JSONDecodeError"}


def test_export_prices_arbitrum_posting_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Preserve both the native estimate and the independent fork evidence.

    1. Quote the fork call upstream and export the successful direction.
    2. Simulate a source revert from missing fork-created shares and price posting separately.
    3. Verify that a missing posting quote leaves only the legacy receipt.
    """
    transaction = {
        "from": "0x" + "11" * 20,
        "to": "0x" + "22" * 20,
        "input": HexBytes("0xaabb"),
        "gas": 160,
        "value": 7,
    }
    # Mock only the upstream node and its ABI proxy. There is no need for a
    # funded sender when testing which costs belong in the exported route.
    upstream = Mock()
    upstream.eth.estimate_gas.return_value = 120
    oracle = Mock()
    posting_quote = oracle.functions.gasEstimateL1Component.return_value.call
    posting_quote.return_value = (20, 2, 50)
    bind_oracle = Mock(return_value=oracle)
    monkeypatch.setattr(cost_fee, "get_deployed_contract", bind_oracle)

    def export() -> dict:
        fee = cost_fee.fetch_vault_step_fee(upstream, 42161, 25, transaction, 100, raw_per_gas=2)
        observation = VaultCostObservation("exit", "direct_investor", "2026-12-07T10:00:00Z", 25, "test", status=VaultCostStatus.success)
        observation.steps.append(VaultCostStep("redeem", 42161, "test", 100, 160, None, "2", None, "ETH", reference_fee=fee))
        return cost_worker.observation_json(observation, 42161)

    # 1. A native estimate already bills both components.
    native = export()
    upstream.eth.estimate_gas.assert_called_once_with(
        {key: transaction["input" if key == "data" else key] for key in ("from", "to", "data", "value")},
        block_identifier=25,
    )
    bind_oracle.assert_not_called()
    assert native["fee_estimate"] == {
        "basis": "source_estimate",
        "block": 25,
        "totals": [{"chain_id": 42161, "fee_asset": "ETH", "fee_decimals": 18, "total_cost_raw": "240"}],
    }
    assert native["totals"][0]["total_cost_raw"] is None

    # 2. Recover the posting part without estimating the unavailable call.
    upstream.eth.estimate_gas.side_effect = ContractLogicError("shares unavailable")
    fallback = export()
    assert fallback["fee_estimate"]["basis"] == "fork_receipt_with_source_posting"
    assert fallback["fee_estimate"]["totals"] == native["fee_estimate"]["totals"]

    # 3. An execution-only reference cannot be published as a full fee.
    posting_quote.side_effect = ContractLogicError("posting unavailable")
    partial = export()
    assert partial["fee_estimate"] is None
    assert partial["steps"][0]["reference_fee"]["reason"] == "arbitrum_posting_fee_ContractLogicError"


def test_export_preserves_mixed_fee_receipts_without_a_total() -> None:
    """A sum of raw fee units only has meaning within one chain and asset."""
    fee = cost_fee.VaultStepFee(total_raw=200, basis="source_estimate")
    general = VaultCostStep("approve", 1, "first", 100, 160, 100, "2", "200", "ETH", reference_fee=fee)
    for chain_id, asset in ((42161, "ETH"), (1, "USDC")):
        observation = VaultCostObservation("entry", "direct_investor", "2026-12-07T10:00:00Z", 25, "test", status=VaultCostStatus.success)
        observation.steps.extend([general, VaultCostStep("deposit", chain_id, "second", 100, 160, 100, "2", "200", asset, reference_fee=fee)])
        exported = cost_worker.observation_json(observation, 1)
        assert exported["fee_estimate"] is None
        assert exported["totals"] == []
        assert exported["steps"][1]["chain_id"] == chain_id
        assert exported["steps"][1]["fee_asset"] == asset


@pytest.mark.parametrize(
    ("tx_type", "fee_fields", "encoded"),
    [
        (0, {"gasPrice": 15_000_000}, "e60183e4e1c082afc8941212121212121212121212121212121212121212078201238221058080"),
        (2, {"maxPriorityFeePerGas": 5_000_000, "maxFeePerGas": 15_000_000}, "02e982210501834c4b4083e4e1c082afc894121212121212121212121212121212121212121207820123c0"),
    ],
)
def test_op_stack_fee_includes_data_and_operator(
    tx_type: int,
    fee_fields: dict[str, int],
    encoded: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Quote each unsigned OP Stack envelope and require both oracle outputs.

    The byte vectors were checked against the installed eth-account signing
    hashes. Only the RPC and oracle are mocked so local tests are repeatable.
    """
    transaction = {
        "from": "0x" + "11" * 20,
        "to": "0x" + "12" * 20,
        "input": HexBytes("0x0123"),
        "value": 7,
        "nonce": 1,
        "gas": 45_000,
        "type": tx_type,
        **fee_fields,
    }
    source = Mock()
    source.eth.estimate_gas.return_value = 45_000
    oracle = Mock()
    oracle.functions.getL1Fee.return_value.call.return_value = 30
    operator_fee = oracle.functions.getOperatorFee.return_value.call
    operator_fee.return_value = 40
    monkeypatch.setattr(cost_fee, "get_deployed_contract", Mock(return_value=oracle))

    fee = cost_fee.fetch_vault_step_fee(source, 8453, 25, transaction, 44_000, raw_per_gas=2)
    oracle.functions.getL1Fee.assert_called_once_with(bytes.fromhex(encoded))
    oracle.functions.getL1Fee.return_value.call.assert_called_once_with(block_identifier=25)
    oracle.functions.getOperatorFee.assert_called_once_with(45_000)
    operator_fee.assert_called_once_with(block_identifier=25)
    assert fee.total_raw == 90_070

    operator_fee.side_effect = ContractLogicError("operator fee unavailable")
    incomplete = cost_fee.fetch_vault_step_fee(source, 8453, 25, transaction, 44_000, raw_per_gas=2)
    assert incomplete.total_raw is None
    assert incomplete.reason == "op_stack_fee_ContractLogicError"


def test_recover_saved_avalanche_fee_uses_active_billing_rule() -> None:
    """Older receipts supply both inputs for the chargeable gas floor."""
    step = {"chain_id": 43114, "gas_used": 20, "gas_limit": 101, "fee_asset": "AVAX", "gas_price_wei": "2"}
    saved = {"status": "success", "fork_block": cost_fee.AVALANCHE_HELICON_BLOCK, "steps": [step]}
    result = cost_worker.recover_receipt_fee(saved, 43114)
    assert result["steps"] == saved["steps"]
    assert result["fee_estimate"]["totals"][0]["total_cost_raw"] == "102"
    before = cost_worker.recover_receipt_fee({**saved, "fork_block": cost_fee.AVALANCHE_HELICON_BLOCK - 1}, 43114)
    assert before["fee_estimate"]["totals"][0]["total_cost_raw"] == "40"
    assert "fee_estimate" not in cost_worker.recover_receipt_fee(saved, 42161)


def test_worker_keeps_complete_fees_until_refresh_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep earlier usable fees through an unpriced refresh and a refused exit.

    Submit controlled fork outcomes to the worker in publication order. The
    store must retain both legacy and additive fees, respect retry deadlines,
    and retry only the direction whose fee is still unavailable.
    """
    candidate = VaultCostCandidate(1, HexAddress(HexStr("0x" + "45" * 20)), "ember")
    now = datetime.datetime(2026, 12, 7)
    prior = now - cost_worker._refresh_age(candidate.vault_id)
    first_retry = now + datetime.timedelta(minutes=5)
    second_retry = first_retry + datetime.timedelta(minutes=10)

    def complete(direction: str, timestamp: datetime.datetime, block: int, *, legacy: bool = False) -> VaultCostObservation:
        """Supply a legacy receipt or a source estimate to the actual exporter."""
        result = VaultCostObservation(direction, "direct_investor", timestamp.isoformat() + "Z", block, "fork", status=VaultCostStatus.success)
        reference_fee = None if legacy else cost_fee.VaultStepFee(total_raw=block * 10, basis="source_estimate")
        result.steps.append(VaultCostStep(direction, 1, "priced", block * 5, block * 6, block * 5, "2", str(block * 10), "ETH", reference_fee=reference_fee))
        return result

    first = {"entry": complete("entry", prior, 25, legacy=True), "exit": complete("exit", prior, 25)}
    unpriced = {}
    for direction in first:
        latest = VaultCostObservation(direction, "direct_investor", now.isoformat() + "Z", 26, "fork", status=VaultCostStatus.success)
        latest.steps.append(VaultCostStep(direction, 1, "unpriced", 150, 200, 150, None, None, "ETH", reference_fee=cost_fee.VaultStepFee(reason="reference_gas_price_unavailable")))
        unpriced[direction] = latest
    refused = VaultCostObservation("exit", "direct_investor", first_retry.isoformat() + "Z", 27, "fork", status=VaultCostStatus.not_supported)
    simulator = Mock(spec=VaultCostSimulator, usable=True)
    simulator.simulate.side_effect = [
        first,
        unpriced,
        {"entry": complete("entry", first_retry, 27), "exit": refused},
        {"exit": complete("exit", second_retry, 28)},
    ]
    monkeypatch.setattr(VaultCostSimulator, "fork", Mock(return_value=nullcontext(simulator)))
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")
    clock = prior
    monkeypatch.setattr(cost_worker, "native_datetime_utc_now", lambda: clock)

    def measure_at(timestamp: datetime.datetime) -> dict:
        nonlocal clock
        clock = timestamp
        record_refresh(tmp_path, 1)
        complete_publication(tmp_path, pending_refreshes(tmp_path), [candidate])
        assert simulate_published_vault_costs(tmp_path, {1}) == {}
        return read_observations(tmp_path, [candidate])[candidate.vault_id]["default"]

    assert read_observations(tmp_path, [candidate]) == {}
    measure_at(prior)
    measure_at(now - datetime.timedelta(seconds=1))
    simulator.simulate.assert_called_once()
    partial = measure_at(now)
    for direction in first:
        outcome = partial[direction]
        assert outcome["last_success"]["fork_block"] == 25
        assert cost_fee.complete_reference_totals(outcome["last_success"])[0]["total_cost_raw"] == "250"
        assert outcome["last_attempt"]["fork_block"] == 26
        assert outcome["last_attempt"]["fee_estimate"] is None
    assert summarise_cost_coverage(tmp_path, [1])[1]["unpriced"] == 2
    assert len([r for r in caplog.records if "Keeping the last complete fee" in r.getMessage()]) == 2

    measure_at(first_retry - datetime.timedelta(seconds=1))
    assert simulator.simulate.call_count == 2
    blocked = measure_at(first_retry)
    assert blocked["entry"]["last_success"]["fork_block"] == 27
    assert blocked["exit"]["last_success"]["fork_block"] == 25
    assert blocked["exit"]["last_attempt"]["status"] == VaultCostStatus.not_supported

    measure_at(second_retry - datetime.timedelta(seconds=1))
    assert simulator.simulate.call_count == 3
    recovered = measure_at(second_retry)
    simulator.simulate.assert_called_with(candidate, ("exit",), batch_payout=False)
    assert recovered["entry"]["last_success"]["fork_block"] == 27
    assert cost_fee.complete_reference_totals(recovered["exit"]["last_success"])[0]["total_cost_raw"] == "280"

    reclassified = VaultCostCandidate(candidate.chain_id, candidate.address, "upshift")
    assert read_observations(tmp_path, [reclassified]) == {}


@pytest.mark.parametrize("published", [True, False, None], ids=["uploaded", "upload-failed", "skipped"])
def test_costs_run_at_end_of_published_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, published: bool | None) -> None:
    """Only a successful top-vaults upload starts the final stage on configured discovery chains.

    After the stage, each discovery chain gets a coverage line, even without an
    inventory, so a chain without gas estimates is visible in the scanner log.
    """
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
    caplog.set_level(logging.INFO, logger=scan_all_chains.__name__)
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
    coverage_lines = [record.getMessage() for record in caplog.records if record.getMessage().startswith("Vault cost coverage")]
    if published:
        assert coverage_lines == ["Vault cost coverage chain=Ethereum inventory=missing candidates=0 entry_gas=0 exit_gas=0 failed=0 unavailable=0 unpriced=0 too_small_tvl=0 not_attempted=0"]
    elif published is False:
        assert coverage_lines == ["Vault cost coverage not updated: the top-vaults JSON was not uploaded in this tick"]


def test_cost_coverage_counts_published_estimates_per_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Count the new and legacy gas estimates each published inventory exposes.

    Issue #1867 exposed gaps between chains. Count directions with applicable
    estimates even when a later attempt failed, and count a blocked exit once
    through its entry failure. Distinguish inventories awaiting upload from
    chains with no inventory.
    """
    round_trip, closed, stuck = (VaultCostCandidate(1, HexAddress(HexStr("0x" + suffix * 20)), "ember") for suffix in ("41", "42", "43"))
    now = datetime.datetime.fromisoformat("2026-12-06T00:00:00")
    monkeypatch.setattr(cost_worker, "native_datetime_utc_now", lambda: now)
    record_refresh(tmp_path, 1)
    complete_publication(tmp_path, pending_refreshes(tmp_path), [round_trip, closed, stuck])
    record_refresh(tmp_path, 8453, only_if_missing=True)

    legacy_success = {"status": "success", "observed_at": "2026-12-05T00:00:00Z", "totals": [{"gas_used": 150_000}]}
    success_json = json.dumps(legacy_success)
    rows = [
        (closed, "entry", None, '{"status":"unavailable","reason":"deposit_closed"}'),
        (closed, "exit", None, '{"status":"blocked_by_entry","reason":"deposit_closed"}'),
        (stuck, "entry", success_json, success_json),
        (stuck, "exit", success_json, '{"status":"failed","reason":"SomeProviderError"}'),
    ]
    retry_at = (now + datetime.timedelta(hours=1)).isoformat()
    with closing(open_store(tmp_path / DATABASE)) as connection, connection:
        connection.executemany(
            "INSERT INTO observation (vault_id, revision, scenario, direction, success, attempt, retry_at) VALUES (?, ?, 'default', ?, ?, ?, ?)",
            [(candidate.vault_id, cost_worker._identity(candidate), direction, success, attempt, retry_at) for candidate, direction, success, attempt in rows],
        )
    simulator = Mock(spec=VaultCostSimulator, usable=True)
    simulator.simulate.return_value = {
        direction: VaultCostObservation(
            direction,
            "direct_investor",
            now.isoformat() + "Z",
            25,
            "0x12",
            status=VaultCostStatus.success,
            steps=[VaultCostStep(action, 1, "0x34", gas, gas * 2, None, None, None, "ETH")],
        )
        for direction, action, gas in (("entry", "deposit", 200_000), ("exit", "redeem", 150_000))
    }
    monkeypatch.setattr(VaultCostSimulator, "fork", Mock(return_value=nullcontext(simulator)))
    monkeypatch.setenv("JSON_RPC_ETHEREUM", "http://localhost:8545")
    assert simulate_published_vault_costs(tmp_path, {1}) == {}
    simulator.simulate.assert_called_once_with(round_trip, ("entry", "exit"), batch_payout=False)

    observations = read_observations(tmp_path, [round_trip, closed, stuck])
    closed_routes = observations[closed.vault_id]["default"]
    assert closed_routes["entry"]["last_attempt"]["status"] == VaultCostStatus.vault_closed
    assert closed_routes["exit"]["last_attempt"]["status"] == VaultCostStatus.not_supported
    assert closed_routes["exit"]["last_attempt"]["blocked_by_entry"] is True
    failed_exit = observations[stuck.vault_id]["default"]["exit"]
    assert failed_exit["last_attempt"]["status"] == VaultCostStatus.unknown_infrastructure_error
    assert failed_exit["last_success"] == legacy_success
    coverage = summarise_cost_coverage(tmp_path, [1, 8453, 999])
    assert coverage[1] == {"inventory": "published", "candidates": 3, "entry_gas": 2, "exit_gas": 2, "failed": 1, "unavailable": 1, "unpriced": 0, "too_small_tvl": 0, "not_attempted": 0}
    assert coverage[8453]["inventory"] == "pending"
    assert coverage[999] == {"inventory": "missing", "candidates": 0, "entry_gas": 0, "exit_gas": 0, "failed": 0, "unavailable": 0, "unpriced": 0, "too_small_tvl": 0, "not_attempted": 0}


def test_scan_seeds_inventory_on_lead_discovery_cache_hit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """Seed a first inventory on a cache hit and advance it after real discovery.

    A cache hit initially supplies the missing inventory. Later cache hits
    must preserve both pending and published generations. If the inventory
    write fails, the scanner must still record the chain as completed.
    """
    cache_hit = True

    def scan_chain(*args: object, **kwargs: object) -> scan_all_chains.ChainResult:
        return scan_all_chains.ChainResult(name="Ethereum", status="success", vault_scan_ok=True, price_scan_ok=True, chain_id=1, lead_discovery_cache_hit=cache_hit)

    monkeypatch.setattr(scan_all_chains, "scan_chain", scan_chain)
    monkeypatch.setattr(scan_all_chains, "print_dashboard", lambda *args, **kwargs: None)

    def tick(**kwargs: object) -> None:
        scan_all_chains.run_scan_tick(
            chains=[scan_all_chains.ChainConfig("Ethereum", "JSON_RPC_ETHEREUM")],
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
            skip_post_processing=True,
            skip_cleaning=True,
            skip_top_vaults=True,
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
            **kwargs,
        )

    caplog.set_level(logging.INFO, logger=scan_all_chains.__name__)
    tick()
    first_generation = pending_refreshes(tmp_path)
    assert first_generation == {1: 1}
    assert "Cost inventory recorded for Ethereum: first inventory seeded on lead discovery cache hit" in caplog.messages

    caplog.clear()
    tick()
    assert pending_refreshes(tmp_path) == first_generation
    assert "Cost inventory not refreshed for Ethereum: lead discovery cache hit" in caplog.messages

    complete_publication(tmp_path, first_generation, [])
    tick()
    assert pending_refreshes(tmp_path) == {}

    cache_hit = False
    tick()
    assert pending_refreshes(tmp_path) == {1: first_generation[1] + 1}

    # Inject a write error without depending on SQLite lock timing.
    def fail(*args: object, **kwargs: object) -> bool:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(scan_all_chains, "record_refresh", fail)
    completed = []
    tick(on_item_success=completed.append)
    assert "Cost inventory not recorded for Ethereum: store error" in caplog.messages
    assert completed == ["Ethereum"]
