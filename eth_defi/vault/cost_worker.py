"""Publish vault cost work and persist resumable simulation results."""

import datetime
import hashlib
import json
import logging
import os
import sqlite3
import time
import traceback
from collections import Counter
from collections.abc import Iterable
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from eth_typing import HexAddress, HexStr
from tabulate import tabulate
from tqdm_loggable.auto import tqdm

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.core import get_vault_protocol_name
from eth_defi.provider.env import get_json_rpc_env, read_json_rpc_url
from eth_defi.research.vault_metrics import slugify_protocol
from eth_defi.rpc_url import redact_rpc_urls
from eth_defi.token import is_stablecoin_like
from eth_defi.utils import wait_other_writers
from eth_defi.vault.cost_simulation import DIRECTIONS, PROTOCOLS, ROUTE_REVISION, VaultCostCandidate, VaultCostObservation, VaultCostSimulator
from eth_defi.vault.vaultdb import VaultRow

logger = logging.getLogger(__name__)
OBSERVATIONS = "vault-cost-observations.json"
DATABASE = "vault-cost-simulations.sqlite"
INVENTORY = "vault-cost-inventory"
REFRESH_AGE = datetime.timedelta(days=30)
SCHEMA_VERSION = 1


def write_json_atomic(path: Path, payload: dict) -> None:
    """Replace a complete JSON document so readers see one generation.

    :param path: Destination on the same filesystem as the temporary file.
    :param payload: JSON-safe document to publish.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(payload, handle, allow_nan=False, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def read_json(path: Path) -> dict:
    """Load an optional local document, preserving errors in existing files.

    :param path: Local JSON file.
    :return: Parsed document, or an empty mapping for a missing file.
    """
    try:
        document = json.loads(path.read_text())
        if not isinstance(document, dict):
            message = f"Expected a JSON object in {path.name}"
            raise ValueError(message)
        return document
    except FileNotFoundError:
        return {}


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
        if slug not in PROTOCOLS or not is_stablecoin_like(record.get("denomination") or ""):
            continue
        address = HexAddress(HexStr(record["address"].lower()))
        candidate = VaultCostCandidate(int(record["chain_id"]), address, slug)
        if catalogue is not None:
            row = catalogue.get(candidate.vault_id)
            if row is None:
                continue
            detection = row.get("_detection_data")
            features = row.get("features") or (detection.features if detection else set())
            if PROTOCOLS[slug][0] not in features or slugify_protocol(get_vault_protocol_name(features)) != slug:
                continue
            candidate = VaultCostCandidate(candidate.chain_id, candidate.address, slug, tuple(sorted(feature.value for feature in features)))
        candidates[candidate.vault_id] = candidate
    return list(candidates.values())


def record_refresh(data_dir: Path, chain_id: int) -> None:
    """Remember completed discovery before acknowledging the scanner cycle.

    :param data_dir: Scanner state directory.
    :param chain_id: Chain whose catalogue was refreshed successfully.
    """
    try:
        write_json_atomic(data_dir / INVENTORY / f"{chain_id}.pending", {"generation": uuid4().hex})
    except OSError:
        # The cost daemon handoff must not interrupt scanner bookkeeping.
        logger.exception("Could not record vault cost refresh for chain %d", chain_id)


def pending_refreshes(data_dir: Path) -> dict[int, str]:
    """Recover discovery generations independently of the current scan tick.

    :param data_dir: Scanner state directory.
    :return: Pending generation IDs keyed by chain ID.
    """
    pending = {}
    for path in (data_dir / INVENTORY).glob("*.pending"):
        try:
            generation = read_json(path)["generation"]
            if not isinstance(generation, str) or not generation:
                message = f"Invalid cost generation in {path.name}"
                raise ValueError(message)
            pending[int(path.stem)] = generation
        except (OSError, ValueError, KeyError):
            logger.exception("Ignoring invalid pending vault cost receipt %s", path.name)
    return pending


def complete_publication(data_dir: Path, pending: dict[int, str], candidates: list[VaultCostCandidate]) -> None:
    """Expose the completed inventory after the stablecoin upload succeeds.

    :param data_dir: Scanner state directory shared with the daemon.
    :param pending: Chain IDs and generations included in the publication.
    :param candidates: Qualified vaults attached to this successful export.
    """
    directory = data_dir / INVENTORY
    for chain_id, generation in pending.items():
        path = directory / f"{chain_id}.json"
        rows = [asdict(candidate) for candidate in candidates if candidate.chain_id == chain_id]
        receipt = {"generation": generation, "completed_at": native_datetime_utc_now().isoformat() + "Z", "candidates": rows, "digest": candidate_digest(rows)}
        if read_json(path).get("generation") != generation:
            write_json_atomic(path, receipt)
        pending_path = directory / f"{chain_id}.pending"
        if read_json(pending_path).get("generation") == generation:
            pending_path.unlink(missing_ok=True)


def candidate_digest(rows: list[dict]) -> str:
    """Hash canonical candidate bytes for validation by the worker.

    :param rows: JSON-ready candidates in the order stored in the receipt.
    :return: SHA-256 digest in hexadecimal.
    """
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def open_store(path: Path) -> sqlite3.Connection:
    """Open or initialise the additive worker-owned simulation store.

    :param path: SQLite store path under the worker's writer lock.
    :return: Open database connection. The caller must close it.
    """
    connection = sqlite3.connect(path)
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
    cost_present = bool(steps) and all(step.gas_cost_raw is not None for step in steps)
    native_cost = sum(int(step.gas_cost_raw) for step in steps) if cost_present else None
    rollup_fee = None
    if steps and all(step.rollup_data_fee_raw is not None for step in steps):
        rollup_fee = sum(int(step.rollup_data_fee_raw) for step in steps)
    total = None
    if native_cost is not None and observation.status == "success":
        if chain_id == 1:
            total = native_cost
        elif rollup_fee is not None:
            total = native_cost + rollup_fee
    output["totals"] = (
        [
            {
                "chain_id": chain_id,
                "fee_asset": steps[0].fee_asset,
                "gas_used": sum(step.gas_used for step in steps),
                "execution_cost_raw": str(native_cost) if native_cost is not None else None,
                "rollup_data_fee_raw": str(rollup_fee) if rollup_fee is not None else None,
                "total_cost_raw": str(total) if total is not None else None,
            }
        ]
        if steps
        else []
    )
    return output


def _identity(candidate: VaultCostCandidate) -> str:
    """Invalidate observations when the route revision or adapter features change."""
    return f"{ROUTE_REVISION}:{candidate.protocol}:{','.join(sorted(candidate.features))}"


def _is_due(success: str | None, retry_at: str | None, now: datetime.datetime, inventory_time: datetime.datetime) -> bool:
    """Require expired backoff and an observation missing or old at inventory publication."""
    if retry_at and datetime.datetime.fromisoformat(retry_at) > now:
        return False
    return success is None or datetime.datetime.fromisoformat(json.loads(success)["observed_at"].removesuffix("Z")) <= inventory_time - REFRESH_AGE


def _due_directions(connection: sqlite3.Connection, candidate: VaultCostCandidate, scenario: str, now: datetime.datetime, inventory_time: datetime.datetime) -> tuple[str, ...]:
    """Find due investor directions for one route against stored UTC timestamps."""
    key = (candidate.vault_id, _identity(candidate), scenario)
    existing = {
        direction: (success, retry_at)
        for direction, success, retry_at in connection.execute(
            "SELECT direction, success, retry_at FROM observation WHERE vault_id=? AND revision=? AND scenario=?",
            key,
        )
    }
    possible_directions = DIRECTIONS if scenario == "default" else ("exit",)
    return tuple(direction for direction in possible_directions if _is_due(*existing.get(direction, (None, None)), now, inventory_time))


def _measure_batch_route(connection: sqlite3.Connection, candidate: VaultCostCandidate) -> bool:
    """Measure Upshift batch payout once the default queued exit has succeeded."""
    if candidate.protocol != "upshift":
        return False
    row = connection.execute(
        "SELECT success FROM observation WHERE vault_id=? AND revision=? AND scenario='default' AND direction='exit'",
        (candidate.vault_id, _identity(candidate)),
    ).fetchone()
    return bool(row and row[0] and json.loads(row[0])["route"] == "direct_investor_claim")


def _run_candidate(connection: sqlite3.Connection, simulator: VaultCostSimulator, candidate: VaultCostCandidate, scenario: str, now: datetime.datetime, inventory_time: datetime.datetime) -> None:
    """Commit a retry deadline before execution, then persist the resulting attempt.

    Backoff starts at five minutes and doubles up to one day. A failed
    attempt retains the previous successful observation and its timestamp.
    """
    revision = _identity(candidate)
    key = (candidate.vault_id, revision, scenario)
    existing = {
        direction: (success, retry_at, failures)
        for direction, success, retry_at, failures in connection.execute(
            "SELECT direction, success, retry_at, failures FROM observation WHERE vault_id=? AND revision=? AND scenario=?",
            key,
        )
    }
    due = _due_directions(connection, candidate, scenario, now, inventory_time)
    if not due:
        return
    # The daemon holds a process-wide filesystem lock. A crash releases it
    # and leaves a bounded retry delay, while no replacement writer can race
    # a commit from the current attempt.
    with connection:
        for direction in due:
            failures = existing.get(direction, (None, None, 0))[2] + 1
            retry_at = native_datetime_utc_now() + min(datetime.timedelta(minutes=5 * 2 ** min(failures - 1, 12)), datetime.timedelta(days=1))
            connection.execute(
                """
                INSERT INTO observation (vault_id, revision, scenario, direction, retry_at, failures)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (vault_id, revision, scenario, direction) DO UPDATE SET retry_at=excluded.retry_at, failures=excluded.failures
            """,
                (*key, direction, retry_at.isoformat(), failures),
            )
    results = simulator.simulate(candidate, due, batch_payout=scenario == "third_party_batch")
    with connection:
        for direction, observation in results.items():
            body = json.dumps(observation_json(observation, candidate.chain_id))
            connection.execute("UPDATE observation SET attempt=? WHERE vault_id=? AND revision=? AND scenario=? AND direction=?", (body, *key, direction))
            if observation.status == "success":
                connection.execute("UPDATE observation SET success=?, retry_at=NULL, failures=0 WHERE vault_id=? AND revision=? AND scenario=? AND direction=?", (body, *key, direction))
            else:
                logger.warning("Vault %s %s simulation ended with %s (%s). Retrying after backoff.", candidate.vault_id, direction, observation.status, observation.reason)


def _export_snapshot(connection: sqlite3.Connection, data_dir: Path, active: dict[str, VaultCostCandidate]) -> None:
    """Publish a complete JSON view of attempts for the current inventory."""
    vaults = {}
    for vault_id, revision, scenario, direction, success, attempt in connection.execute("SELECT vault_id, revision, scenario, direction, success, attempt FROM observation WHERE attempt IS NOT NULL"):
        candidate = active.get(vault_id)
        if candidate is None or revision != _identity(candidate):
            continue
        leaf = vaults.setdefault(vault_id, {}).setdefault(scenario, {})
        leaf[direction] = {"last_success": json.loads(success) if success else None, "last_attempt": json.loads(attempt)}
    write_json_atomic(data_dir / OBSERVATIONS, {"schema_version": SCHEMA_VERSION, "vaults": vaults})


def _inventory(data_dir: Path) -> tuple[dict[str, VaultCostCandidate], dict[int, datetime.datetime]]:
    """Recover candidate identities and UTC completion times from valid receipts."""
    active = {}
    published = {}
    for path in (data_dir / INVENTORY).glob("*.json"):
        try:
            receipt = read_json(path)
            rows = receipt["candidates"]
            chain_id = int(path.stem)
            if receipt["digest"] != candidate_digest(rows):
                raise ValueError("Invalid candidate digest")
            candidates = [VaultCostCandidate(**row) for row in rows]
            if any(row.chain_id != chain_id for row in candidates):
                raise ValueError("Candidate belongs to another chain")
            published[chain_id] = datetime.datetime.fromisoformat(receipt["completed_at"].removesuffix("Z"))
        except (OSError, KeyError, TypeError, ValueError):
            logger.exception("Ignoring invalid vault cost inventory %s", path.name)
            continue
        active.update((candidate.vault_id, candidate) for candidate in candidates)
    return active, published


def run_worker(data_dir: Path, *, chains: set[int], poll_seconds: float, once: bool = False) -> None:
    """Poll completed inventories and process due vaults serially per chain.

    The lifetime lock provides exclusive ownership of transactions and fork
    processes, including across restart. Each result commits independently.

    :param data_dir: Absolute path to the inventory and observation store.
    :param chains: Allowed chain IDs. An empty set allows every chain.
    :param poll_seconds: Delay in seconds between inventory checks.
    :param once: Process due work once and return.
    """
    with wait_other_writers(data_dir / DATABASE, timeout=1), closing(open_store(data_dir / DATABASE)) as connection:
        while True:
            active, published = _inventory(data_dir)
            _export_snapshot(connection, data_dir, active)
            tick = native_datetime_utc_now()
            due_by_chain = {}
            for candidate in active.values():
                if chains and candidate.chain_id not in chains:
                    continue
                inventory_time = published[candidate.chain_id]
                due = _due_directions(connection, candidate, "default", tick, inventory_time)
                if due or (_measure_batch_route(connection, candidate) and _due_directions(connection, candidate, "third_party_batch", tick, inventory_time)):
                    due_by_chain.setdefault(candidate.chain_id, []).append(candidate)
            logger.info("Vault cost inventory contains %d vaults, with work due on %d chains", len(active), len(due_by_chain))
            for chain_id, candidates in due_by_chain.items():
                if not os.environ.get(get_json_rpc_env(chain_id)):
                    logger.warning("Missing configured RPC for simulation chain %d", chain_id)
                    continue
                try:
                    with VaultCostSimulator.fork(read_json_rpc_url(chain_id), chain_id) as simulator:
                        for index, candidate in enumerate(tqdm(candidates, desc=f"Vault cost simulation on chain {chain_id}"), 1):
                            logger.info("Vault cost simulation chain %d candidate %d/%d (%s)", chain_id, index, len(candidates), candidate.vault_id)
                            current, _ = _inventory(data_dir)
                            if current.get(candidate.vault_id) != candidate:
                                continue
                            _run_candidate(connection, simulator, candidate, "default", tick, published[chain_id])
                            if simulator.usable and _measure_batch_route(connection, candidate):
                                _run_candidate(connection, simulator, candidate, "third_party_batch", tick, published[chain_id])
                            _export_snapshot(connection, data_dir, _inventory(data_dir)[0])
                            if not simulator.usable:
                                break
                except Exception:
                    # Isolate a failing chain and keep private RPC URLs out of logs.
                    logger.error("Chain %d cost simulation interrupted\n%s", chain_id, redact_rpc_urls(traceback.format_exc()))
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
        records = read_json(public_export)["vaults"]
        candidates = make_candidates(records)

    addresses = set(os.environ.get("VAULT_COST_VAULT_IDS", "").lower().split())
    grouped: dict[int, list[VaultCostCandidate]] = {}
    counts = Counter()
    details = []
    for candidate in candidates:
        if chain_filter and candidate.chain_id not in chain_filter:
            continue
        if addresses and candidate.vault_id not in addresses:
            continue
        grouped.setdefault(candidate.chain_id, []).append(candidate)
    for chain_id, group in grouped.items():
        try:
            with VaultCostSimulator.fork(read_json_rpc_url(chain_id), chain_id) as simulator:
                for candidate in tqdm(group, desc=f"Vault cost preview on chain {chain_id}"):
                    logger.info("Inspecting %s %s", candidate.protocol, candidate.vault_id)
                    results = simulator.simulate(candidate)
                    directions = {key: observation_json(value, chain_id) for key, value in results.items()}
                    good = all(item["status"] == "success" for item in directions.values())
                    counts["succeeded" if good else "failed"] += 1
                    row = {"vault_id": candidate.vault_id, "protocol": candidate.protocol, "chain_id": chain_id, **directions}
                    if simulator.usable and candidate.protocol == "upshift" and results["exit"].route == "direct_investor_claim":
                        batch = simulator.simulate(candidate, ("exit",), batch_payout=True)["exit"]
                        row["third_party_batch"] = observation_json(batch, chain_id)
                        if batch.status != "success":
                            counts["failed"] += 1
                    details.append(row)
                    if not simulator.usable:
                        raise RuntimeError("Anvil snapshot restoration failed")
        except Exception as error:
            logger.error("Chain %d inspection stopped\n%s", chain_id, redact_rpc_urls(traceback.format_exc()))
            completed = {row["vault_id"] for row in details}
            for candidate in group:
                if candidate.vault_id not in completed:
                    counts["failed"] += 1
                    details.append({"vault_id": candidate.vault_id, "protocol": candidate.protocol, "chain_id": chain_id, "error": type(error).__name__})
    records_by_id = {f"{r['chain_id']}-{r['address'].lower()}": r for r in records}
    exports = []
    for row in details:
        record = records_by_id.get(row["vault_id"])
        if record:
            costs = {direction: {"last_success": row[direction] if row[direction]["status"] == "success" else None, "last_attempt": row[direction]} for direction in DIRECTIONS if direction in row}
            routes = {"default": costs}
            if batch := row.get("third_party_batch"):
                routes["third_party_batch"] = {"exit": {"last_success": batch if batch["status"] == "success" else None, "last_attempt": batch}}
            exports.append({**record, "transaction_costs": routes})
    protocol_counts = {protocol: sum(row["protocol"] == protocol for row in details) for protocol in PROTOCOLS}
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
