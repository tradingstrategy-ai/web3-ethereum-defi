"""Exercise the packaged vault cost migrations through the scanner's runner.

A temporary pre-migration catalogue contains eligible protocols and
lookalikes with overlapping detection flags. The preview must leave its
files intact. Applying the same scripts creates the cost store and
refreshes only the expected capability or redemption-minimum fields.

Reloading the catalogue verifies what the next scanner would see. Running
the migrations again checks that the journal recognises completed work.
A later migration clears cost observations that failed on token funding.
"""

import datetime
import json
import sqlite3
from contextlib import closing, nullcontext
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, call

import pytest
from eth_typing import HexAddress
from hexbytes import HexBytes

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.accountable.vault import VECTIS_ULTRAX_SPEC, AccountableVault
from eth_defi.vault import cost_worker
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.cost_simulation import ROUTE_REVISION, VaultCostCandidate, VaultCostForkPoint, VaultCostObservation, VaultCostSimulator, VaultCostStatus, VaultCostStep
from eth_defi.vault.cost_worker import DATABASE, complete_publication, open_store, pending_refreshes, read_observations, record_refresh, simulate_published_vault_costs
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


def test_refresh_vault_cost_tvl_inventory_preserves_observations(tmp_path: Path) -> None:
    """Only uploaded inventories without an existing refresh become pending."""
    data_dir = tmp_path / "data"
    scripts_dir = tmp_path / "scripts"
    data_dir.mkdir()
    scripts_dir.mkdir()
    name = "127-refresh-vault-cost-tvl-inventories.py"
    (scripts_dir / name).write_bytes(next(spec for spec in discover_migrations() if spec.name == name).source)
    store = data_dir / DATABASE
    rows = [(1, 2, 2, "[]"), (8453, 3, 2, "[]"), (999, 1, 0, None)]
    old_attempt = '{"status":"failed","reason":"Web3RPCError"}'
    with closing(open_store(store)) as connection, connection:
        connection.executemany("INSERT INTO chain_inventory (chain_id, refreshed, published, candidates) VALUES (?, ?, ?, ?)", rows)
        connection.execute("INSERT INTO observation (vault_id, revision, scenario, direction, attempt) VALUES ('1-0x01', 'r', 'default', 'entry', ?)", (old_attempt,))
    query = "SELECT chain_id, refreshed, published, candidates FROM chain_inventory ORDER BY chain_id"
    options = {"data_dir": data_dir, "scripts_dir": scripts_dir}
    run_pending_migrations(dry_run=True, **options)
    with closing(open_store(store)) as connection:
        assert connection.execute(query).fetchall() == sorted(rows)
    run_pending_migrations(dry_run=False, **options)
    with closing(open_store(store)) as connection:
        assert connection.execute(query).fetchall() == [(1, 3, 2, "[]"), (999, 1, 0, None), (8453, 3, 2, "[]")]
        assert connection.execute("SELECT attempt FROM observation").fetchone() == (old_attempt,)
    assert len(list(data_dir.glob("*.backup"))) == 1


@pytest.mark.parametrize("hyperevm_chain_id", [998, 999])
def test_cost_migration_clears_invalid_directions_and_remeasures_next_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hyperevm_chain_id: int) -> None:  # noqa: PLR0914
    """Clear stale rows and backoff while scheduling only the affected directions."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    name = "127-refresh-vault-cost-tvl-inventories.py"
    (scripts_dir / name).write_bytes(next(spec for spec in discover_migrations() if spec.name == name).source)

    now = datetime.datetime.fromisoformat("2026-12-07T00:00:00")
    monkeypatch.setattr(cost_worker, "native_datetime_utc_now", lambda: now)
    detrade = VaultCostCandidate(1, HexAddress("0x7d2c2f54792ad72cb834d298f542145b06b703cb"), "lagoon-finance")
    # Use an arbitrary Lagoon deployment and vary the chain and protocol
    # independently to exercise discovery without an address allowlist.
    hyperevm_lagoon = VaultCostCandidate(hyperevm_chain_id, HexAddress("0x" + "34" * 20), "lagoon-finance")
    ethereum_lagoon = VaultCostCandidate(1, hyperevm_lagoon.address, "lagoon-finance")
    hyperevm_other = VaultCostCandidate(hyperevm_chain_id, HexAddress("0x" + "56" * 20), "ember")
    tulipa = VaultCostCandidate(1, HexAddress("0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26"), "ember")
    enigma = VaultCostCandidate(1, HexAddress("0xbfda6fb6e61bdeb2a2ce3befebbd4939d0d828aa"), "ember")
    other = VaultCostCandidate(1, HexAddress("0x" + "12" * 20), "ember")
    candidates = [detrade, hyperevm_lagoon, tulipa, enigma, other, ethereum_lagoon, hyperevm_other]
    for chain_id in (1, hyperevm_chain_id):
        record_refresh(data_dir, chain_id)
    complete_publication(data_dir, pending_refreshes(data_dir), candidates)

    success = {"status": "success", "observed_at": now.isoformat() + "Z", "adapter": "EmberDepositManager"}
    native_only = json.dumps({**success, "steps": [{"gas_used": 50}], "totals": [{"total_cost_raw": "100"}]})
    chargeable_only = json.dumps({**success, "steps": [{"chargeable_gas": 50}], "totals": [{"total_cost_raw": None}]})
    incomplete = json.dumps({**success, "steps": [{"chargeable_gas": 50}, {"gas_used": 50}], "totals": [{"gas_used": 100, "total_cost_raw": None}]})
    failed = json.dumps({"status": "failed", "reason": "Web3RPCError"})
    replacement = json.dumps({**success, "adapter": "EmberQueuedDepositManager", "steps": [{"chargeable_gas": 50}]})
    rows = [
        (detrade, "entry", native_only, native_only),
        (detrade, "exit", None, json.dumps({"status": "unavailable", "reason": "lagoon_valuation_guardrails"})),
        (hyperevm_lagoon, "entry", None, failed),
        (hyperevm_lagoon, "exit", None, json.dumps({"status": "blocked_by_entry", "reason": "Web3RPCError"})),
        (tulipa, "entry", chargeable_only, chargeable_only),
        (tulipa, "exit", replacement, replacement),
        (enigma, "entry", None, failed),
        (enigma, "exit", chargeable_only, chargeable_only),
        (other, "entry", incomplete, incomplete),
        (other, "exit", chargeable_only, chargeable_only),
        *((control, direction, None, failed) for control in (ethereum_lagoon, hyperevm_other) for direction in ("entry", "exit")),
    ]
    store = data_dir / DATABASE
    with closing(open_store(store)) as connection, connection:
        connection.executemany(
            "INSERT INTO observation (vault_id, revision, scenario, direction, success, attempt, retry_at, failures) VALUES (?, ?, 'default', ?, ?, ?, ?, 3)",
            [(candidate.vault_id, f"{ROUTE_REVISION}:{candidate.protocol}:", direction, previous_success, attempt, (now + datetime.timedelta(days=1)).isoformat()) for candidate, direction, previous_success, attempt in rows],
        )
    original = store.read_bytes()
    options = {"data_dir": data_dir, "scripts_dir": scripts_dir}
    assert run_pending_migrations(dry_run=True, **options) == [name]
    assert store.read_bytes() == original
    assert not list(data_dir.glob("*.backup"))

    assert run_pending_migrations(dry_run=False, **options) == [name]
    pending = pending_refreshes(data_dir)
    assert pending == {1: 2, hyperevm_chain_id: 2}
    public = read_observations(data_dir, candidates)
    assert set(public[detrade.vault_id]["default"]) == {"entry"}
    assert hyperevm_lagoon.vault_id not in public
    assert enigma.vault_id not in public
    for control in (ethereum_lagoon, hyperevm_other):
        assert set(public[control.vault_id]["default"]) == {"entry", "exit"}
    assert set(public[tulipa.vault_id]["default"]) == {"exit"}
    assert set(public[other.vault_id]["default"]) == {"exit"}
    (backup,) = data_dir.glob("*.backup")
    with closing(sqlite3.connect(backup)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM observation").fetchone() == (len(rows),)

    chargeable_gas = 100

    def measure(candidate: VaultCostCandidate, directions: tuple[str, ...], *, batch_payout: bool) -> dict[str, VaultCostObservation]:
        assert not batch_payout
        step = VaultCostStep("measure", candidate.chain_id, "0x12", 100, 150, chargeable_gas, "2", "200", "ETH")
        return {direction: VaultCostObservation(direction, "direct_investor", now.isoformat() + "Z", 45, "0x12", status=VaultCostStatus.success, steps=[step]) for direction in directions}

    simulator = Mock(spec=VaultCostSimulator, usable=True)
    simulator.simulate.side_effect = measure
    monkeypatch.setattr(cost_worker, "read_json_rpc_url", Mock(return_value="http://localhost:8545"))
    monkeypatch.setattr(VaultCostSimulator, "fetch_fork_point", Mock(return_value=VaultCostForkPoint(45, HexBytes("0x12"), 2, "fork_header")))
    monkeypatch.setattr(VaultCostSimulator, "fork", Mock(return_value=nullcontext(simulator)))
    complete_publication(data_dir, pending, candidates)
    assert simulate_published_vault_costs(data_dir, {1, hyperevm_chain_id}, max_workers=1) == {}
    assert simulator.simulate.call_args_list == [call(detrade, ("exit",), batch_payout=False), call(tulipa, ("entry",), batch_payout=False), call(enigma, ("entry", "exit"), batch_payout=False), call(other, ("entry",), batch_payout=False), call(hyperevm_lagoon, ("entry", "exit"), batch_payout=False)]
    public = read_observations(data_dir, candidates)
    assert public[detrade.vault_id]["default"]["exit"]["last_success"]["totals"][0]["total_cost_raw"] == "200"
    assert public[hyperevm_lagoon.vault_id]["default"]["entry"]["last_success"]["steps"][0]["chargeable_gas"] == chargeable_gas
    assert run_pending_migrations(dry_run=False, **options) == []
