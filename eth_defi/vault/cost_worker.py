"""Publish vault cost work and persist resumable simulation results."""

import datetime
import json
import logging
import os
import sqlite3
import time
import traceback
from collections import Counter
from collections.abc import Iterable
from contextlib import ExitStack, closing
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from eth_typing import HexAddress, HexStr
from eth_utils import is_address
from tabulate import tabulate
from tqdm_loggable.auto import tqdm

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.classification import get_cost_simulation_adapters, get_vault_class
from eth_defi.erc_4626.core import ERC4626Feature, get_vault_protocol_name
from eth_defi.provider.env import read_json_rpc_url
from eth_defi.research.vault_metrics import slugify_protocol
from eth_defi.rpc_url import redact_rpc_urls
from eth_defi.token import is_stablecoin_like
from eth_defi.utils import wait_other_writers
from eth_defi.vault.backup import write_json_atomic
from eth_defi.vault.cost_simulation import DIRECTIONS, ROUTE_REVISION, VaultCostCandidate, VaultCostObservation, VaultCostSimulator
from eth_defi.vault.vaultdb import VaultRow

logger = logging.getLogger(__name__)

#: Shared SQLite filename for published chain inventories, attempts and last successful measurements.
DATABASE: str = "vault-cost-simulations.sqlite"

#: A measurement is due when its age at inventory publication reaches this interval.
REFRESH_AGE: datetime.timedelta = datetime.timedelta(days=30)

#: Format version of the JSON report written by :py:func:`inspect_inventory`.
SCHEMA_VERSION: int = 1


def make_candidates(records: Iterable[dict], catalogue: dict[str, VaultRow] | None = None) -> list[VaultCostCandidate]:
    """Resolve eligible published rows to simulation identities.

    Pass the current stablecoin catalogue during scanner publication to
    prevent sticky records for removed or reclassified vaults entering work.

    :param records: Published, TVL-qualified vault records.
    :param catalogue: Current stablecoin catalogue keyed by canonical vault ID.
    :return: Unique supported vaults, with scanner features where available.
    """

    candidates = {}
    for record in records:
        slug = record.get("protocol_slug")
        if not slug or not is_stablecoin_like(record.get("denomination") or "") or not is_address(record.get("address")):
            continue
        address = HexAddress(HexStr(record["address"].lower()))
        candidate = VaultCostCandidate(int(record["chain_id"]), address, slug)
        if catalogue is not None:
            row = catalogue.get(candidate.vault_id)
            if row is None:
                continue
            detection = row.get("_detection_data")
            features = row.get("features") or (detection.features if detection else set())
            adapter = get_vault_class(features)
            if adapter is None or adapter.cost_simulation_protocol != slug or slugify_protocol(get_vault_protocol_name(features)) != slug:
                continue
            candidate = VaultCostCandidate(candidate.chain_id, candidate.address, slug, tuple(sorted(feature.value for feature in features)))
        elif slug not in get_cost_simulation_adapters():
            continue
        candidates[candidate.vault_id] = candidate
    return list(candidates.values())


def record_refresh(data_dir: Path, chain_id: int) -> None:
    """Remember completed discovery before acknowledging the scanner cycle.

    :param data_dir: Scanner state directory.
    :param chain_id: Chain whose catalogue was refreshed successfully.
    """
    try:
        with closing(open_store(data_dir / DATABASE)) as connection, connection:
            connection.execute(
                """
                INSERT INTO chain_inventory (chain_id, refreshed) VALUES (?, 1)
                ON CONFLICT (chain_id) DO UPDATE SET refreshed = refreshed + 1
            """,
                (chain_id,),
            )
    except (OSError, sqlite3.Error):
        # The cost daemon handoff must not interrupt scanner bookkeeping.
        logger.exception("Could not record vault cost refresh for chain %d", chain_id)


def pending_refreshes(data_dir: Path) -> dict[int, int]:
    """Recover discovery generations independently of the current scan tick.

    :param data_dir: Scanner state directory.
    :return: Unpublished generation numbers keyed by chain ID.
    """
    if not (data_dir / DATABASE).exists():
        return {}
    try:
        with closing(open_store(data_dir / DATABASE)) as connection:
            return dict(connection.execute("SELECT chain_id, refreshed FROM chain_inventory WHERE refreshed > published"))
    except sqlite3.Error:
        # Keep the public metadata upload available. The next publication can retry the handoff.
        logger.exception("Could not read pending vault cost inventories")
        return {}


def complete_publication(data_dir: Path, pending: dict[int, int], candidates: list[VaultCostCandidate]) -> None:
    """Commit each uploaded inventory together with its completion time.

    An upload can finish after a later refresh. Advance only to the generation
    captured before upload, leaving newer work pending and ignoring repeated
    or superseded completions.

    :param data_dir: Scanner state directory shared with the daemon.
    :param pending: Chain IDs and generations included in the publication.
    :param candidates: Qualified vaults attached to this successful export.
    """
    completed_at = native_datetime_utc_now().isoformat()
    with closing(open_store(data_dir / DATABASE)) as connection, connection:
        for chain_id, generation in pending.items():
            rows = [asdict(candidate) for candidate in candidates if candidate.chain_id == chain_id]
            connection.execute(
                """
                UPDATE chain_inventory SET published=?, completed_at=?, candidates=?
                WHERE chain_id=? AND ? BETWEEN published + 1 AND refreshed
            """,
                (generation, completed_at, json.dumps(rows), chain_id, generation),
            )


def open_store(path: Path) -> sqlite3.Connection:
    """Open the cost store and create missing tables without changing existing observations.

    :param path: SQLite store shared by the publishing scanner and the simulation worker.
    :return: Open database connection. The caller must close it.
    """
    connection = sqlite3.connect(path)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS chain_inventory (
            chain_id INTEGER PRIMARY KEY, refreshed INTEGER NOT NULL,
            published INTEGER NOT NULL DEFAULT 0, completed_at TEXT, candidates TEXT
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS observation (
            vault_id TEXT NOT NULL, revision TEXT NOT NULL, scenario TEXT NOT NULL,
            direction TEXT NOT NULL, success TEXT, attempt TEXT,
            retry_at TEXT, failures INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (vault_id, revision, scenario, direction)
        )
    """)
    return connection


def observation_json(observation: VaultCostObservation, chain_id: int) -> dict:
    """Serialise exact integer gas costs and mark incomplete totals.

    :param observation: One directional simulation attempt.
    :param chain_id: Chain on which the measured transactions ran.
    :return: JSON-ready observation. Native costs are integer strings in the
        chain asset’s smallest units. Unavailable totals are None.
    """
    output = asdict(observation)
    steps = observation.steps
    if not steps:
        output["totals"] = []
        return output
    native_cost = sum(int(step.gas_cost_raw) for step in steps) if all(step.gas_cost_raw is not None for step in steps) else None
    rollup_fee = None
    if all(step.rollup_data_fee_raw is not None for step in steps):
        rollup_fee = sum(int(step.rollup_data_fee_raw) for step in steps)
    total = None
    if native_cost is not None and observation.status == "success":
        if chain_id == 1:
            total = native_cost
        elif rollup_fee is not None:
            total = native_cost + rollup_fee
    output["totals"] = [
        {
            "chain_id": chain_id,
            "fee_asset": steps[0].fee_asset,
            "gas_used": sum(step.gas_used for step in steps),
            "execution_cost_raw": str(native_cost) if native_cost is not None else None,
            "rollup_data_fee_raw": str(rollup_fee) if rollup_fee is not None else None,
            "total_cost_raw": str(total) if total is not None else None,
        }
    ]
    return output


def _identity(candidate: VaultCostCandidate) -> str:
    """Invalidate observations when the route revision or adapter features change."""
    return f"{ROUTE_REVISION}:{candidate.protocol}:{','.join(sorted(candidate.features))}"


def _is_due(success: str | None, retry_at: str | None, now: datetime.datetime, inventory_time: datetime.datetime) -> bool:
    """Require expired backoff and an observation missing or old at inventory publication."""
    if retry_at and datetime.datetime.fromisoformat(retry_at) > now:
        return False
    return success is None or datetime.datetime.fromisoformat(json.loads(success)["observed_at"].removesuffix("Z")) <= inventory_time - REFRESH_AGE


def _due_directions(connection: sqlite3.Connection, candidate: VaultCostCandidate, scenario: str, now: datetime.datetime, inventory_time: datetime.datetime) -> dict[str, int]:
    """Return each due direction and its previous failure count for retry backoff."""
    due = dict.fromkeys(DIRECTIONS if scenario == "default" else ("exit",), 0)
    for direction, success, retry_at, failures in connection.execute(
        "SELECT direction, success, retry_at, failures FROM observation WHERE vault_id=? AND revision=? AND scenario=?",
        (candidate.vault_id, _identity(candidate), scenario),
    ):
        if _is_due(success, retry_at, now, inventory_time):
            due[direction] = failures
        else:
            due.pop(direction, None)
    return due


def _measure_batch_route(connection: sqlite3.Connection, candidate: VaultCostCandidate) -> bool:
    """Measure Upshift batch payout once the default queued exit has succeeded."""
    row = connection.execute(
        "SELECT success FROM observation WHERE vault_id=? AND revision=? AND scenario='default' AND direction='exit'",
        (candidate.vault_id, _identity(candidate)),
    ).fetchone()
    return bool(row and row[0] and json.loads(row[0])["route"] == "direct_investor_claim")


def _run_candidate(connection: sqlite3.Connection, simulator: VaultCostSimulator, candidate: VaultCostCandidate, scenario: str, due: dict[str, int]) -> None:
    """Commit a retry deadline before execution, then persist the resulting attempt.

    Backoff starts at five minutes and doubles up to one day. A failed
    attempt retains the previous successful observation and its timestamp.
    """
    key = (candidate.vault_id, _identity(candidate), scenario)
    # The daemon holds a process-wide filesystem lock. A crash releases it
    # and leaves a bounded retry delay, while no replacement writer can race
    # a commit from the current attempt.
    with connection:
        for direction, previous_failures in due.items():
            retry_at = native_datetime_utc_now() + min(datetime.timedelta(minutes=5 * 2 ** min(previous_failures, 9)), datetime.timedelta(days=1))
            connection.execute(
                """
                INSERT INTO observation (vault_id, revision, scenario, direction, retry_at, failures)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (vault_id, revision, scenario, direction) DO UPDATE SET retry_at=excluded.retry_at, failures=excluded.failures
            """,
                (*key, direction, retry_at.isoformat(), previous_failures + 1),
            )
    results = simulator.simulate(candidate, tuple(due), batch_payout=scenario == "third_party_batch")
    with connection:
        for direction, observation in results.items():
            body = json.dumps(observation_json(observation, candidate.chain_id))
            if observation.status == "success":
                connection.execute("UPDATE observation SET attempt=?, success=?, retry_at=NULL, failures=0 WHERE vault_id=? AND revision=? AND scenario=? AND direction=?", (body, body, *key, direction))
            else:
                connection.execute("UPDATE observation SET attempt=? WHERE vault_id=? AND revision=? AND scenario=? AND direction=?", (body, *key, direction))
                logger.warning("Vault %s %s simulation ended with %s (%s). Retrying after backoff.", candidate.vault_id, direction, observation.status, observation.reason)


def read_observations(data_dir: Path, candidates: Iterable[VaultCostCandidate]) -> dict[str, dict]:
    """Read committed costs for the currently eligible vaults in one SQLite snapshot.

    :param data_dir: Scanner state directory shared with the daemon.
    :param candidates: Qualified identities from this export, including adapter features.
    :return: Export-ready costs keyed by vault ID. A missing store yields an empty mapping.
    """
    path = data_dir / DATABASE
    revisions = {candidate.vault_id: _identity(candidate) for candidate in candidates}
    vaults = {}
    if path.exists() and revisions:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            for vault_id, revision, scenario, direction, success, attempt in connection.execute("SELECT vault_id, revision, scenario, direction, success, attempt FROM observation WHERE attempt IS NOT NULL"):
                if revisions.get(vault_id) == revision:
                    directions = vaults.setdefault(vault_id, {}).setdefault(scenario, {})
                    directions[direction] = {"last_success": json.loads(success) if success else None, "last_attempt": json.loads(attempt)}
    return vaults


def _process_inventory(connection: sqlite3.Connection, chain_id: int, generation: int, inventory_time: datetime.datetime, rows: list[dict]) -> None:
    """Process a committed generation, opening a fork only for due work."""
    with ExitStack() as stack:
        simulator = None
        for row in tqdm(rows, desc=f"Vault cost simulation on chain {chain_id}"):
            current = connection.execute("SELECT published FROM chain_inventory WHERE chain_id=?", (chain_id,)).fetchone()
            if current != (generation,):
                break
            candidate = VaultCostCandidate(chain_id, row["address"], row["protocol"], tuple(row["features"]))
            adapter = get_vault_class({ERC4626Feature(feature) for feature in candidate.features}) if candidate.features else get_cost_simulation_adapters().get(candidate.protocol)
            if adapter is None or adapter.cost_simulation_protocol != candidate.protocol:
                continue
            for scenario in adapter.cost_simulation_routes:
                if scenario == "third_party_batch" and not _measure_batch_route(connection, candidate):
                    continue
                due = _due_directions(connection, candidate, scenario, native_datetime_utc_now(), inventory_time)
                if not due:
                    continue
                if simulator is None:
                    simulator = stack.enter_context(VaultCostSimulator.fork(read_json_rpc_url(chain_id), chain_id))
                logger.info("Measuring %s %s for %s", scenario, ", ".join(due), candidate.vault_id)
                _run_candidate(connection, simulator, candidate, scenario, due)
                if not simulator.usable:
                    raise RuntimeError("Anvil snapshot restoration failed")


def _process_inventories(connection: sqlite3.Connection, chains: set[int]) -> dict[int, str]:
    """Run each requested chain independently and return errors safe for local reports."""
    errors = {}
    # Finish the read before opening a fork so uploads can commit during simulation.
    inventories = connection.execute("SELECT chain_id, published, completed_at, candidates FROM chain_inventory WHERE published > 0").fetchall()
    for chain_id, generation, completed_at, candidates in inventories:
        if chains and chain_id not in chains:
            continue
        try:
            _process_inventory(connection, chain_id, generation, datetime.datetime.fromisoformat(completed_at), json.loads(candidates))
        except Exception as error:
            logger.error("Cost simulation interrupted for chain %d\n%s", chain_id, redact_rpc_urls(traceback.format_exc()))
            errors[chain_id] = type(error).__name__
    return errors


def run_worker(data_dir: Path, *, chains: set[int], poll_seconds: float, once: bool = False) -> None:
    """Poll completed inventories and process due vaults serially per chain.

    The lifetime lock admits one simulation worker. The scanner can publish
    through its own connection while a fork runs. Each result commits independently.

    :param data_dir: Absolute path to the inventory and observation store.
    :param chains: Allowed chain IDs. An empty set allows every chain.
    :param poll_seconds: Delay in seconds between inventory checks.
    :param once: Process due work once and return.
    """
    with wait_other_writers(data_dir / DATABASE, timeout=1), closing(open_store(data_dir / DATABASE)) as connection:
        while True:
            logger.info("Checking published vault cost inventories in %s", data_dir)
            _process_inventories(connection, chains)
            if once:
                return
            time.sleep(poll_seconds)


def inspect_inventory(data_dir: Path, report_path: Path) -> dict[str, int]:
    """Run all eligible local candidates and write an inspection report.

    Reuse the normal export's qualification with a catalogue and cleaned
    Parquet. An existing public export can also serve as a smoke-test input.

    :param data_dir: Disposable copy of pipeline data.
    :param report_path: Destination for the local JSON inspection report.
    :return: Counts of successful and failed measurements.
    """

    chain_filter = {int(value) for value in os.environ.get("VAULT_COST_CHAINS", "").split()}
    public_export = data_dir / "top_vaults_by_chain.json"
    catalogue_path = data_dir / "vault-metadata-db.pickle"
    candidates: list[VaultCostCandidate] = []
    if catalogue_path.exists():
        # The exporter imports this module for the normal cost join.
        from eth_defi.vault.top_vaults_json import main as export_vaults  # noqa: PLC0415

        records = export_vaults(data_dir=data_dir, output_path=public_export, simulation_candidates=candidates)["vaults"]
    else:
        records = json.loads(public_export.read_text())["vaults"]
        candidates = make_candidates(records)

    addresses = set(os.environ.get("VAULT_COST_VAULT_IDS", "").lower().split())
    candidates = [candidate for candidate in candidates if (not chain_filter or candidate.chain_id in chain_filter) and (not addresses or candidate.vault_id in addresses)]
    # A fresh store makes every selected direction due and keeps repeated
    # previews independent of the production daemon's progress.
    chains = {candidate.chain_id for candidate in candidates}
    with TemporaryDirectory(prefix="vault-cost-store-") as directory:
        scratch = Path(directory)
        for chain_id in chains:
            record_refresh(scratch, chain_id)
        complete_publication(scratch, pending_refreshes(scratch), candidates)
        with closing(open_store(scratch / DATABASE)) as connection:
            errors = _process_inventories(connection, chains)
        costs = read_observations(scratch, candidates)

    details = []
    exports = []
    counts = Counter()
    records_by_id = {f"{r['chain_id']}-{r['address'].lower()}": r for r in records}
    for candidate in candidates:
        routes = costs.get(candidate.vault_id, {})
        default = routes.get("default", {})
        row = {"vault_id": candidate.vault_id, "protocol": candidate.protocol, "chain_id": candidate.chain_id}
        row.update({direction: outcome["last_attempt"] for direction, outcome in default.items()})
        if batch := routes.get("third_party_batch"):
            row["third_party_batch"] = batch["exit"]["last_attempt"]
        exit_success = default.get("exit", {}).get("last_success")
        queued_exit = "third_party_batch" in get_cost_simulation_adapters()[candidate.protocol].cost_simulation_routes and exit_success and exit_success["route"] == "direct_investor_claim"
        if not all(direction in default for direction in DIRECTIONS) or (queued_exit and not batch):
            row["error"] = errors.get(candidate.chain_id, "Missing measurement")
        succeeded = "error" not in row and all(outcome["last_success"] for route in routes.values() for outcome in route.values())
        counts["succeeded" if succeeded else "failed"] += 1
        details.append(row)
        if record := records_by_id.get(candidate.vault_id):
            exports.append({**record, "transaction_costs": routes or {"default": {}}})

    protocol_counts = {protocol: sum(row["protocol"] == protocol for row in details) for protocol in get_cost_simulation_adapters()}
    write_json_atomic(report_path, {"schema_version": SCHEMA_VERSION, "counts": dict(counts), "protocol_counts": protocol_counts, "observations": details, "vaults": exports})
    logger.info("\n%s", tabulate(list(protocol_counts.items()), headers=["Protocol", "Eligible vaults"]))
    logger.info(
        "\n%s",
        tabulate(
            [
                (
                    row["protocol"],
                    row["vault_id"],
                    *[f"{item['status']} ({sum(step['gas_used'] for step in item['steps']):,} gas)" if (item := row.get(direction)) else row.get("error", "") for direction in DIRECTIONS],
                )
                for row in details
            ],
            headers=["Protocol", "Vault", "Entry", "Exit"],
        ),
    )
    logger.info("Vault cost inspection report saved to %s", report_path)
    return dict(counts)
