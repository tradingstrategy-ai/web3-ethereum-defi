"""Schedule and store investor cost measurements after a stablecoin inventory is published.

A chain refresh and its upload can finish at different times.
:func:`record_refresh` marks the discovery generation. On successful upload,
:func:`complete_publication` commits that generation's candidate list and
completion time together, even when the list is empty. This gives
:func:`simulate_published_vault_costs` a reproducible set of vaults to resume.

.. code-block:: text

    Scanner process (owns SQLite)                  Worker processes
    -----------------------------                  ----------------
    published candidates for one chain
                 |
         select and reserve due routes  -------->  worker 1 / private Anvil
                 |                                 worker 2 / private Anvil
                 |                                 ... up to max_workers
         commit each completed attempt  <--------  receipts or failure
                 |
         next metadata export reads last_attempt and last_success

The pool processes one chain at a time. Its workers share a source block and
gas quote, and each restores its own fork between vaults. A worker retries a
broken fork once at the same block. SQLite records retry times before dispatch
so an interrupted job can be retried. A failed attempt leaves the previous
successful observation and its measurement time available to the exporter.

A vault's identity determines a stable refresh interval between 30 and 60
days. Eligibility uses the inventory's publication time so restarting the
same inventory does not make more successful measurements fall due.
:func:`inspect_inventory` uses the same scheduler with an in-memory store
for a local preview.
"""

import datetime
import json
import logging
import os
import sqlite3
import traceback
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass, replace
from hashlib import file_digest, sha256
from math import isfinite
from multiprocessing import get_context
from multiprocessing.util import Finalize
from pathlib import Path

from eth_typing import HexAddress, HexStr
from eth_utils import is_address
from tqdm_loggable.auto import tqdm

from eth_defi.chain import CHAIN_GAS_TOKEN_TICKERS
from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.perp_dex.parquet import PERP_DEX_NATIVE_CHAIN_IDS
from eth_defi.provider.anvil import ArchiveNodeRequired
from eth_defi.provider.env import get_json_rpc_env, read_json_rpc_url
from eth_defi.rpc_url import redact_rpc_urls
from eth_defi.solana import SOLANA_CHAIN_ID
from eth_defi.token import is_stablecoin_like
from eth_defi.vault.backup import write_json_atomic
from eth_defi.vault.cost_fee import AVALANCHE_C_CHAIN, complete_reference_totals, has_reference_fee_evidence, receipt_gas_units, retain_complete_reference_fee
from eth_defi.vault.cost_report import SCHEMA_VERSION, summarise_cost_report
from eth_defi.vault.cost_simulation import ROUTE_REVISION, VAULT_COST_FORK_ERRORS, VaultCostCandidate, VaultCostForkPoint, VaultCostObservation, VaultCostSimulator, get_cost_simulation_adapter, get_cost_simulation_routes, normalise_vault_cost_attempt
from eth_defi.vault.cost_status import DIRECTIONS, VaultCostStatus
from eth_defi.vault.deposit_redeem import VaultRequestInvariantViolation
from eth_defi.vault.vaultdb import VaultRow

logger = logging.getLogger(__name__)

#: Shared SQLite filename for published chain inventories, attempts and last successful measurements.
DATABASE: str = "vault-cost-simulations.sqlite"

#: Youngest successful measurement eligible for a refresh.
MIN_REFRESH_AGE: datetime.timedelta = datetime.timedelta(days=30)
#: Upper bound on the freshness period for a successful measurement.
MAX_REFRESH_AGE: datetime.timedelta = datetime.timedelta(days=60)

#: Default number of concurrent Anvil forks. Lower it for constrained RPCs.
DEFAULT_MAX_WORKERS: int = 4


@dataclass(slots=True)
class _ForkResult:
    """Return observations and worker status without serialising provider exceptions."""

    #: Completed direction results from the last attempt.
    observations: dict[str, VaultCostObservation]
    #: Whether a verified local fork was available during the job.
    started: bool
    #: Exception class when the remaining jobs on this chain must stop.
    chain_error: str | None = None


class _ForkWorker:
    """Keep one private Anvil fork alive across jobs on the same chain."""

    def __init__(self) -> None:
        self.stack = ExitStack()
        self.simulator: VaultCostSimulator | None = None
        self.fork_key: tuple[int, VaultCostForkPoint] | None = None

    def close(self) -> None:
        """Release the worker's fork before changing chain or retrying."""
        self.simulator = None
        self.fork_key = None
        self.stack.close()

    def run(self, rpc_url: str, point: VaultCostForkPoint, candidate: VaultCostCandidate, scenario: str, directions: tuple[str, ...]) -> _ForkResult:
        """Measure one route, retrying broken infrastructure once at the same block.

        The second attempt starts from a clean fork. A normal adapter refusal
        leaves a healthy fork available for the next vault.

        :param rpc_url: Upstream RPC configuration used only for chain reads.
        :param point: Common source block and fee quote for this chain.
        :param candidate: Vault to measure.
        :param scenario: Default investor path or third-party batch exit.
        :param directions: Due directions for this scenario.
        :return: Results or a chain-level failure for the scanner to record.
        """
        started = False
        observations = {}
        fork_key = (candidate.chain_id, point)
        try:
            if self.fork_key != fork_key:
                self.close()
            for attempt in range(2):
                if self.simulator is None:
                    try:
                        self.simulator = self.stack.enter_context(VaultCostSimulator.fork(rpc_url, candidate.chain_id, point=point))
                    except (ArchiveNodeRequired, OSError, RuntimeError, ValueError, *VAULT_COST_FORK_ERRORS):
                        if attempt == 1:
                            raise
                        logger.warning("Could not start the Anvil fork for %s. Retrying at block %d.", candidate.vault_id, point.number)
                        continue
                    self.fork_key = fork_key
                started = True
                try:
                    observations = self.simulator.simulate(candidate, directions, batch_payout=scenario == "third_party_batch")
                except VaultRequestInvariantViolation:
                    raise
                except Exception:
                    # The next vault needs a known-good fork even if an adapter
                    # raised outside the simulator's normal failure handling.
                    logger.error("Cost simulation failed for %s\n%s", candidate.vault_id, redact_rpc_urls(traceback.format_exc()))
                    self.close()
                    return _ForkResult({}, started)
                if self.simulator.usable:
                    return _ForkResult(observations, started)
                self.close()
                if attempt == 0:
                    logger.warning("Replacing the unusable Anvil fork for %s and retrying at block %d.", candidate.vault_id, point.number)
                else:
                    logger.error("Anvil fork for %s was unusable after retry at block %d.", candidate.vault_id, point.number)
        except Exception as error:
            logger.error("Cost simulation interrupted for %s\n%s", candidate.vault_id, redact_rpc_urls(traceback.format_exc()))
            return _ForkResult(observations, started, type(error).__name__)
        return _ForkResult(observations, started)


# Each spawned process imports its own fork owner.
_fork_worker = _ForkWorker()


def _initialise_fork_worker(log_level: int) -> None:
    """Close each worker's persistent fork when its process exits."""
    Finalize(None, _fork_worker.close, exitpriority=10)
    logging.basicConfig(level=log_level, format="%(asctime)s %(name)s %(levelname)s %(message)s")


def _simulate_in_worker(rpc_url: str, point: VaultCostForkPoint, candidate: VaultCostCandidate, scenario: str, directions: tuple[str, ...]) -> _ForkResult:
    """Use the pool process's fork. SQLite state stays in the scanner."""
    return _fork_worker.run(rpc_url, point, candidate, scenario, directions)


def make_candidates(records: Iterable[dict], catalogue: dict[str, VaultRow] | None = None) -> list[VaultCostCandidate]:
    """Resolve eligible published rows to simulation identities.

    The publisher can retain previously qualified rows after their TVL falls.
    :func:`~eth_defi.vault.top_vaults_json.main` passes the current catalogue
    so a retained row still has to resolve to the published protocol. Local
    previews from saved JSON can check published flags before scheduling live
    detection on the fork.

    :param records: Published, TVL-qualified vault records.
    :param catalogue: Current stablecoin catalogue keyed by canonical vault ID.
    :return: Unique supported vaults, with scanner features where available.
    """

    candidates = {}
    for record in records:
        slug = record.get("protocol_slug")
        if not isinstance(slug, str) or not is_stablecoin_like(record.get("denomination") or "") or not is_address(record.get("address")) or not get_cost_simulation_routes(slug):
            continue
        # Current exports include the manager capability. Older saved exports
        # can omit it, so let live detection check those rows on the fork.
        if "deposit_manager" in record and not (record["deposit_manager"] or {}).get("can_deposit"):
            continue
        chain_id = int(record["chain_id"])
        if chain_id in PERP_DEX_NATIVE_CHAIN_IDS or chain_id == SOLANA_CHAIN_ID:
            continue
        address = HexAddress(HexStr(record["address"].lower()))
        candidate = VaultCostCandidate(chain_id, address, slug)
        features = None
        if catalogue is not None:
            row = catalogue.get(candidate.vault_id)
            if row is None:
                continue
            detection = row.get("_detection_data")
            features = row.get("features") or getattr(detection, "features", None) or set()
        elif (saved_features := record.get("features")) is not None:
            try:
                features = {ERC4626Feature(feature) for feature in saved_features}
            except (TypeError, ValueError):
                # Older exports can use retired flags. Resolve those on the fork.
                pass
        if features is not None:
            if get_cost_simulation_adapter(slug, features) is None:
                continue
            # Keep catalogue-only flags such as Yearn registry exclusions.
            candidate = VaultCostCandidate(chain_id, address, slug, tuple(sorted(feature.value for feature in features)))
        current_nav = record.get("current_nav")
        if isinstance(current_nav, (int, float)) and not isinstance(current_nav, bool) and isfinite(current_nav) and current_nav >= 0:
            candidate = replace(candidate, current_tvl_usd=float(current_nav))
        candidates[candidate.vault_id] = candidate
    return list(candidates.values())


def record_refresh(data_dir: Path, chain_id: int, *, only_if_missing: bool = False) -> bool:
    """Record a catalogue refresh, or seed a chain's first inventory, as awaiting publication.

    :func:`~eth_defi.vault.scan_all_chains.run_scan_tick` records discovery
    here so a later upload retry can recover the chain with :func:`pending_refreshes`.

    A scan served from the lead discovery cache does not refresh the catalogue,
    so it normally records nothing. Without any inventory, however, the cost
    stage would skip the chain until the cache next expires, up to
    ``LEAD_DISCOVERY_STATE_TIMEOUT`` after a new deployment. The scanner
    therefore calls this with ``only_if_missing=True`` on a cache hit: the
    saved catalogue already holds the chain's vaults, so it seeds the first
    inventory and leaves any existing row, published or pending, untouched.

    :param data_dir: Scanner state directory.
    :param chain_id: Chain whose catalogue was refreshed successfully, or scanned from the lead discovery cache.
    :param only_if_missing: Record a generation only if the chain has no inventory row yet.
    :return: ``True`` if a new generation now awaits publication.
    :raise sqlite3.Error: If the store cannot be written. The scanner catches and logs this, so the decision to continue stays with the caller.
    """
    if only_if_missing:
        statement = "INSERT INTO chain_inventory (chain_id, refreshed) VALUES (?, 1) ON CONFLICT (chain_id) DO NOTHING"
    else:
        statement = "INSERT INTO chain_inventory (chain_id, refreshed) VALUES (?, 1) ON CONFLICT (chain_id) DO UPDATE SET refreshed = refreshed + 1"
    with closing(open_store(data_dir / DATABASE)) as connection, connection:
        # A single statement decides whether the row existed, so no read can race the exporter.
        return connection.execute(statement, (chain_id,)).rowcount == 1


def pending_refreshes(data_dir: Path) -> dict[int, int]:
    """Capture pending chain generations before generating the top-vaults JSON.

    :func:`complete_publication` uses these generation numbers to acknowledge
    exactly the inventories included in that upload.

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

    The exporter passes the generations it captured with :func:`pending_refreshes`
    before generating the JSON. Save the candidates and publication time together, including
    an empty list when a chain has lost its last eligible vault. A repeated
    acknowledgement must preserve the newer inventory and its timestamp.

    :param data_dir: Scanner state directory.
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


def open_store(path: Path | str) -> sqlite3.Connection:
    """Open the cost store and create missing tables without changing existing observations.

    :param path: SQLite store for the scanner, or ``:memory:`` for a disposable preview.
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
    """Price a route from its successful investor receipts.

    Receipts retain gas units even when the chain's chargeable gas or the
    reference price is unknown. A complete Ethereum route gets a native cost
    when every step has an execution cost. Base and Optimism also require an
    L1 data fee for each step. Other chains and partial routes leave the
    total cost unset.

    A complete source or mixed reference estimate is exported separately as
    ``fee_estimate``, with asset precision and an explicit reference block.
    An explicit None records incomplete pricing. This simulator publishes
    single-chain totals, so a route with mixed fee chains or assets retains
    its individual receipts until each fee leg can be priced separately.

    :param observation: One directional simulation attempt.
    :param chain_id: Chain on which the measured transactions ran.
    :return: JSON-ready observation. Native costs are integer strings in the
        chain asset’s smallest units. Unavailable totals are None.
    """
    output = asdict(observation)
    output["status"] = str(observation.status)
    steps = observation.steps
    # Preserve the old totals for consumers that expect fork receipt fields.
    # An upstream estimate and a billed receipt have different meanings.
    fee_asset = steps[0].fee_asset if steps else None
    same_fee_currency = bool(steps) and all(step.chain_id == chain_id and step.fee_asset == fee_asset for step in steps)
    reference_fees = [step.reference_fee for step in steps]
    if any(fee is not None for fee in reference_fees) or (steps and not same_fee_currency):
        output["fee_estimate"] = None
    if observation.status == "success" and same_fee_currency and all(fee is not None and fee.total_raw is not None for fee in reference_fees):
        bases = {fee.basis for fee in reference_fees}
        output["fee_estimate"] = {
            "basis": next(iter(bases)) if len(bases) == 1 else "source_and_fork",
            "block": observation.fork_block,
            "totals": [
                {
                    "chain_id": chain_id,
                    "fee_asset": fee_asset,
                    "fee_decimals": 18,
                    "total_cost_raw": str(sum(fee.total_raw for fee in reference_fees)),
                }
            ],
        }
    for step in output["steps"]:
        fee = step.pop("reference_fee")
        if fee is not None:
            step["reference_fee"] = {**fee, "total_raw": str(fee["total_raw"]) if fee["total_raw"] is not None else None}
    if not same_fee_currency:
        output["totals"] = []
        return output
    native_cost = rollup_fee = total = None
    if observation.status == "success":
        if all(step.gas_cost_raw is not None for step in steps):
            native_cost = sum(int(step.gas_cost_raw) for step in steps)
        if all(step.rollup_data_fee_raw is not None for step in steps):
            rollup_fee = sum(int(step.rollup_data_fee_raw) for step in steps)
        if native_cost is not None:
            if chain_id == 1:
                total = native_cost
            elif rollup_fee is not None:
                total = native_cost + rollup_fee
    output["totals"] = [
        {
            "chain_id": chain_id,
            "fee_asset": fee_asset,
            "gas_used": sum(step.gas_used for step in steps),
            "execution_cost_raw": str(native_cost) if native_cost is not None else None,
            "rollup_data_fee_raw": str(rollup_fee) if rollup_fee is not None else None,
            "total_cost_raw": str(total) if total is not None else None,
        }
    ]
    return output


def _identity(candidate: VaultCostCandidate) -> str:
    """Keep measurements for an earlier adapter or route revision out of the current export."""
    return f"{ROUTE_REVISION}:{candidate.protocol}:{','.join(sorted(candidate.features))}"


def _refresh_age(vault_id: str) -> datetime.timedelta:
    """Keep each vault's refresh age stable across publications and restarts.

    Spread vaults across the refresh window using their canonical IDs so
    inventories measured in one run do not all come due together. Sharing
    the delay between entry and exit lets the worker measure them together
    when their observation dates match.

    :param vault_id: Canonical chain-and-address identity.
    :return: Refresh age from 30 to 60 days, inclusive.
    """
    spread_seconds = (MAX_REFRESH_AGE - MIN_REFRESH_AGE) // datetime.timedelta(seconds=1)
    sample = int.from_bytes(sha256(vault_id.encode()).digest()[:8])
    return MIN_REFRESH_AGE + datetime.timedelta(seconds=sample % (spread_seconds + 1))


def _is_due(success: str | None, retry_at: str | None, now: datetime.datetime, refresh_cutoff: datetime.datetime) -> bool:
    """Check freshness at publication and retry eligibility at execution time.

    A later retry of the same inventory can pick up previously failed work
    as its delay expires. The freshness cutoff is fixed by the inventory
    timestamp and the vault's delay from :func:`_refresh_age`.

    :param success: Last successful observation as JSON, when available.
    :param retry_at: Earliest retry as an ISO timestamp, when set.
    :param now: Current naive UTC time used for retry backoff.
    :param refresh_cutoff: Newest naive UTC observation time eligible for refresh.
    :return: Whether this direction can be measured now.
    """
    if retry_at and datetime.datetime.fromisoformat(retry_at) > now:
        return False
    return success is None or datetime.datetime.fromisoformat(json.loads(success)["observed_at"].removesuffix("Z")) <= refresh_cutoff


def _due_directions(connection: sqlite3.Connection, candidate: VaultCostCandidate, scenario: str, now: datetime.datetime, inventory_time: datetime.datetime) -> dict[str, int]:
    """Schedule entry and exit independently so a failed redemption can retry on its own."""
    due = dict.fromkeys(DIRECTIONS if scenario == "default" else ("exit",), 0)
    vault_id = candidate.vault_id
    refresh_cutoff = inventory_time - _refresh_age(vault_id)
    for direction, success, retry_at, failures in connection.execute(
        "SELECT direction, success, retry_at, failures FROM observation WHERE vault_id=? AND revision=? AND scenario=?",
        (vault_id, _identity(candidate), scenario),
    ):
        if _is_due(success, retry_at, now, refresh_cutoff):
            due[direction] = failures
        else:
            due.pop(direction, None)
    return due


def _measure_batch_route(connection: sqlite3.Connection, candidate: VaultCostCandidate) -> bool:
    """Check whether a batch payout could replace the investor claim observed on the default route."""
    row = connection.execute(
        "SELECT success FROM observation WHERE vault_id=? AND revision=? AND scenario='default' AND direction='exit'",
        (candidate.vault_id, _identity(candidate)),
    ).fetchone()
    return bool(row and row[0] and json.loads(row[0])["route"] == "direct_investor_claim")


def _reserve_attempt(connection: sqlite3.Connection, candidate: VaultCostCandidate, scenario: str, due: dict[str, int]) -> None:
    """Commit the retry deadline before dispatch so interrupted jobs back off."""
    key = (candidate.vault_id, _identity(candidate), scenario)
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


def _store_attempt(connection: sqlite3.Connection, candidate: VaultCostCandidate, scenario: str, results: dict[str, VaultCostObservation]) -> None:
    """Save completed directions while preserving earlier successful measurements."""
    key = (candidate.vault_id, _identity(candidate), scenario)
    with connection:
        for direction, observation in results.items():
            exported = observation_json(observation, candidate.chain_id)
            body = json.dumps(exported)
            if observation.status == "success":
                if not complete_reference_totals(exported):
                    row = connection.execute(
                        "SELECT success FROM observation WHERE vault_id=? AND revision=? AND scenario=? AND direction=?",
                        (*key, direction),
                    ).fetchone()
                    previous = recover_receipt_fee(json.loads(row[0]), candidate.chain_id) if row and row[0] else None
                    if retain_complete_reference_fee(previous, exported):
                        # Keep the new receipt as the latest attempt and
                        # reuse the retry deadline reserved before dispatch.
                        connection.execute("UPDATE observation SET attempt=? WHERE vault_id=? AND revision=? AND scenario=? AND direction=?", (body, *key, direction))
                        logger.warning("Vault %s %s fee refresh is incomplete. Keeping the last complete fee and retrying after backoff.", candidate.vault_id, direction)
                        continue
                connection.execute("UPDATE observation SET attempt=?, success=?, retry_at=NULL, failures=0 WHERE vault_id=? AND revision=? AND scenario=? AND direction=?", (body, body, *key, direction))
            else:
                connection.execute("UPDATE observation SET attempt=? WHERE vault_id=? AND revision=? AND scenario=? AND direction=?", (body, *key, direction))
                logger.warning("Vault %s %s simulation ended with %s (%s). Retrying after backoff.", candidate.vault_id, direction, observation.status, observation.reason)


def read_observations(data_dir: Path, candidates: Iterable[VaultCostCandidate]) -> dict[str, dict]:
    """Read committed costs for the currently eligible vaults in one SQLite snapshot.

    :param data_dir: Scanner state directory.
    :param candidates: Qualified identities from this export, including adapter features.
    :return: Export-ready costs keyed by vault ID. Without a store, only catalogue eligibility decisions are returned.
    """
    path = data_dir / DATABASE
    if not path.exists():
        return _read_observations(None, candidates)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        return _read_observations(connection, candidates)


def _published_candidates(chain_id: int, candidates: str) -> list[VaultCostCandidate]:
    """Decode the candidate list that :func:`complete_publication` stored for a chain."""
    return [VaultCostCandidate(chain_id, row["address"], row["protocol"], tuple(row["features"]), row.get("current_tvl_usd")) for row in json.loads(candidates)]


def summarise_cost_coverage(data_dir: Path, chains: Iterable[int]) -> dict[int, dict]:
    """Count the gas estimates the next export will publish for each chain.

    :func:`~eth_defi.vault.scan_all_chains.run_scan_tick` logs this after the
    cost stage so a chain without estimates is visible in the scanner log
    without querying SQLite. Chains without an inventory are included.

    The counts describe the cost store. The public listing picks them up on
    its next successful upload, because the cost stage runs after the upload.

    :param data_dir: Scanner state directory containing the cost database.
    :param chains: Chain IDs to report.
    :return: Per chain: ``inventory`` (``missing``, ``pending`` until its first
        upload, or ``published``), ``candidates``, vaults with an ``entry_gas``
        and ``exit_gas`` estimate, ``unpriced`` successful latest attempts
        with an incomplete fee estimate, ``failed`` and ``unavailable`` latest
        attempts across both directions, ``too_small_tvl`` excluded vaults, and
        ``not_attempted`` candidates.
        Estimates retained from an earlier success count even when the
        latest attempt failed, as they do in the listing.
    :raise sqlite3.Error: If the store cannot be read.
    :raise ValueError: If a stored candidate list or observation is not valid JSON.
    """
    coverage = {chain_id: {"inventory": "missing", "candidates": 0, "entry_gas": 0, "exit_gas": 0, "failed": 0, "unavailable": 0, "unpriced": 0, "too_small_tvl": 0, "not_attempted": 0} for chain_id in chains}
    path = data_dir / DATABASE
    if not path.exists():
        return coverage
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        inventories = {chain_id: (published, candidates) for chain_id, published, candidates in connection.execute("SELECT chain_id, published, candidates FROM chain_inventory")}
        for chain_id, summary in coverage.items():
            if chain_id not in inventories:
                continue
            published, stored_candidates = inventories[chain_id]
            if not published:
                summary["inventory"] = "pending"
                continue
            summary["inventory"] = "published"
            candidates = _published_candidates(chain_id, stored_candidates)
            summary["candidates"] = len(candidates)
            observations = _read_observations(connection, candidates)
            for candidate in candidates:
                if candidate.low_tvl_reason:
                    summary["too_small_tvl"] += 1
                default = observations.get(candidate.vault_id, {}).get("default", {})
                if not default:
                    summary["not_attempted"] += 1
                for direction, outcome in default.items():
                    success = outcome["last_success"]
                    if success and sum(total["gas_used"] for total in success["totals"]) > 0:
                        summary[f"{direction}_gas"] += 1
                    attempt = outcome["last_attempt"]
                    status = attempt["status"]
                    if status == VaultCostStatus.success and has_reference_fee_evidence(attempt) and not complete_reference_totals(attempt):
                        summary["unpriced"] += 1
                    if status not in {VaultCostStatus.success, VaultCostStatus.too_small_tvl} and not attempt.get("blocked_by_entry"):
                        summary["failed" if status in {VaultCostStatus.unknown_smart_contract_error, VaultCostStatus.unknown_infrastructure_error} else "unavailable"] += 1
    return coverage


def recover_receipt_fee(observation: dict, chain_id: int) -> dict:
    """Reprice saved fork receipts when execution is the whole network fee.

    A read-time estimate preserves the historical receipt and avoids
    resimulating stored Avalanche calls whose source gas price and submitted
    gas limit are already available. Rollup pricing needs the original
    transaction input, which old stored steps did not retain.

    :param observation: Successful direction loaded from the observation store.
    :param chain_id: Fee chain where the receipts were recorded.
    :return: Observation with an additive estimate when recovery is possible.
    """
    if chain_id != AVALANCHE_C_CHAIN or has_reference_fee_evidence(observation) or observation.get("status") != "success":
        return observation
    block = observation.get("fork_block")
    steps = observation.get("steps")
    if type(block) is not int or not steps:
        return observation
    fee_asset = CHAIN_GAS_TOKEN_TICKERS[chain_id]
    total = 0
    for step in steps:
        gas_used, gas_limit, rate = step.get("gas_used"), step.get("gas_limit"), step.get("gas_price_wei")
        if step.get("chain_id") != chain_id or step.get("fee_asset") != fee_asset or type(gas_used) is not int or type(gas_limit) is not int or not 0 <= gas_used <= gas_limit or not isinstance(rate, str) or not rate.isascii() or not rate.isdecimal():
            return observation
        total += receipt_gas_units(chain_id, block, gas_used, gas_limit) * int(rate)
    return {
        **observation,
        "fee_estimate": {
            "basis": "fork_receipt",
            "block": block,
            "totals": [{"chain_id": chain_id, "fee_asset": fee_asset, "fee_decimals": 18, "total_cost_raw": str(total)}],
        },
    }


def _read_observations(connection: sqlite3.Connection | None, candidates: Iterable[VaultCostCandidate]) -> dict[str, dict]:
    """Keep the export and local preview on the same observation schema."""
    candidates = list(candidates)
    inventories = {candidate.vault_id: (_identity(candidate), candidate.chain_id) for candidate in candidates}
    vaults = {}
    if connection is not None and inventories:
        for vault_id, revision, scenario, direction, success, attempt in connection.execute("SELECT vault_id, revision, scenario, direction, success, attempt FROM observation WHERE attempt IS NOT NULL"):
            identity = inventories.get(vault_id)
            if identity is not None and identity[0] == revision:
                directions = vaults.setdefault(vault_id, {}).setdefault(scenario, {})
                directions[direction] = {
                    "last_success": recover_receipt_fee(json.loads(success), identity[1]) if success else None,
                    "last_attempt": normalise_vault_cost_attempt(json.loads(attempt)),
                }
    for candidate in candidates:
        if reason := candidate.low_tvl_reason:
            default = vaults.setdefault(candidate.vault_id, {}).setdefault("default", {})
            for direction in DIRECTIONS:
                # The current catalogue decision supersedes the last attempt.
                # Successful historical measurements remain available to holders.
                observation = VaultCostObservation(
                    direction,
                    "direct_investor",
                    None,
                    None,
                    None,
                    status=VaultCostStatus.too_small_tvl,
                    reason=reason,
                )
                default.setdefault(direction, {"last_success": None})["last_attempt"] = observation_json(observation, candidate.chain_id)
    return vaults


def _due_routes(connection: sqlite3.Connection, candidate: VaultCostCandidate, inventory_time: datetime.datetime) -> Iterator[tuple[str, dict[str, int]]]:
    """Plan a batch payout after its default exit observation has been saved."""
    if candidate.low_tvl_reason:
        return
    for scenario in candidate.routes:
        if scenario == "third_party_batch" and not _measure_batch_route(connection, candidate):
            continue
        if due := _due_directions(connection, candidate, scenario, native_datetime_utc_now(), inventory_time):
            yield scenario, due


def _process_inventory(
    connection: sqlite3.Connection,
    chain_id: int,
    inventory_time: datetime.datetime,
    candidates: list[VaultCostCandidate],
    *,
    forks_started: set[int] | None,
    pool: ProcessPoolExecutor | None,
    worker: _ForkWorker,
    max_workers: int,
) -> str | None:
    """Dispatch one route per vault at a time and commit results as they arrive."""
    active: dict[Future[_ForkResult], tuple[VaultCostCandidate, str, Iterator[tuple[str, dict[str, int]]]]] = {}
    fork: tuple[str, VaultCostForkPoint] | None = None
    chain_error = None
    pool_error: BrokenProcessPool | None = None

    def submit(candidate: VaultCostCandidate, routes: Iterator[tuple[str, dict[str, int]]]) -> None:
        """Pull the next due route only once a worker slot is available."""
        nonlocal fork, pool_error
        if (route := next(routes, None)) is None:
            return
        scenario, due = route
        if fork is None:
            rpc_url = read_json_rpc_url(chain_id)
            fork = rpc_url, VaultCostSimulator.fetch_fork_point(rpc_url, chain_id)
        _reserve_attempt(connection, candidate, scenario, due)
        logger.info("Measuring %s %s for %s", scenario, ", ".join(due), candidate.vault_id)
        if pool is None:
            future: Future[_ForkResult] = Future()
            future.set_result(worker.run(*fork, candidate, scenario, tuple(due)))
        else:
            try:
                future = pool.submit(_simulate_in_worker, *fork, candidate, scenario, tuple(due))
            except BrokenProcessPool as error:
                pool_error = error
                return
        active[future] = candidate, scenario, routes

    with tqdm(candidates, desc=f"Vault cost simulation on chain {chain_id}") as progress:
        inventory = iter(progress)
        while True:
            if chain_error is None:
                while pool_error is None and len(active) < max_workers and (candidate := next(inventory, None)) is not None:
                    submit(candidate, _due_routes(connection, candidate, inventory_time))
            if not active:
                break
            finished, _ = wait(active, timeout=60, return_when=FIRST_COMPLETED)
            if not finished:
                logger.info("Waiting for %d vault simulations on chain %d", len(active), chain_id)
                continue
            continuations = []
            for future in finished:
                candidate, scenario, routes = active.pop(future)
                try:
                    result = future.result()
                except BrokenProcessPool as error:
                    pool_error = error
                    continue
                if result.started and forks_started is not None:
                    forks_started.add(chain_id)
                if result.observations:
                    _store_attempt(connection, candidate, scenario, result.observations)
                if result.chain_error is not None:
                    chain_error = chain_error or result.chain_error
                else:
                    continuations.append((candidate, routes))
            # Stop dispatch on an ambiguous ticket or a crashed worker.
            # Results already received from other forks can still be saved.
            if chain_error is None:
                for candidate, routes in continuations:
                    if pool_error is not None:
                        break
                    submit(candidate, routes)
    if pool_error is not None:
        raise pool_error
    return chain_error


def simulate_published_vault_costs(
    data_dir: Path,
    chains: set[int],
    *,
    max_workers: int | None = None,
) -> dict[int, str]:
    """Measure due vaults on isolated, reusable Anvil workers.

    The scanner holds the pipeline writer lock and owns the SQLite connection.
    Workers fork the same source block and reuse their own snapshots between
    vaults. A worker replaces its fork and retries once after an infrastructure
    failure. The persisted retry schedule still applies to unsuccessful jobs.

    :param data_dir: Scanner state directory containing the cost database.
    :param chains: Configured discovery chain IDs to process.
    :param max_workers: Worker count, defaulting to ``VAULT_COST_MAX_WORKERS``
        or four. A count of one runs the same worker on the current thread.
    :return: Failure type by interrupted chain.
    """
    if not chains or not (data_dir / DATABASE).exists():
        return {}

    with closing(open_store(data_dir / DATABASE)) as connection:

        def load_inventory(chain_id: int) -> tuple[datetime.datetime, list[VaultCostCandidate]] | None:
            row = connection.execute("SELECT completed_at, candidates FROM chain_inventory WHERE chain_id=? AND published > 0", (chain_id,)).fetchone()
            if row is None:
                return None
            completed_at, candidates = row
            return datetime.datetime.fromisoformat(completed_at), _published_candidates(chain_id, candidates)

        return _simulate_inventories(connection, chains, load_inventory, max_workers=max_workers)


def _simulate_inventories(
    connection: sqlite3.Connection,
    chains: Iterable[int],
    load_inventory: Callable[[int], tuple[datetime.datetime, list[VaultCostCandidate]] | None],
    *,
    max_workers: int | None = None,
    forks_started: set[int] | None = None,
) -> dict[int, str]:
    """Run the same scheduler for published inventories and local previews.

    Load each inventory inside its chain's error boundary so one damaged
    record cannot interrupt the rest of the batch.

    :param connection: Caller-owned connection for attempt history.
    :param chains: Chain IDs to measure.
    :param load_inventory: Read the cutoff and eligible vaults for one chain.
    :param max_workers: Pool size override, as in :func:`simulate_published_vault_costs`.
    :param forks_started: Optional set of chains with at least one verified fork.
    :return: Failure type by interrupted chain.
    """
    if max_workers is None:
        max_workers = int(os.environ.get("VAULT_COST_MAX_WORKERS", DEFAULT_MAX_WORKERS))
    if max_workers < 1:
        message = "VAULT_COST_MAX_WORKERS must be a positive integer"
        raise ValueError(message)

    errors = {}
    with ExitStack() as stack:
        worker = _ForkWorker()
        stack.callback(worker.close)
        pool = None
        for chain_id in sorted(chains):
            try:
                if (inventory := load_inventory(chain_id)) is not None:
                    if pool is None and max_workers > 1:
                        # Spawn avoids inheriting DB handles, signals and RPC threads.
                        pool = stack.enter_context(
                            ProcessPoolExecutor(
                                max_workers=max_workers,
                                mp_context=get_context("spawn"),
                                initializer=_initialise_fork_worker,
                                initargs=(logging.getLogger().getEffectiveLevel(),),
                            )
                        )
                    error = _process_inventory(
                        connection,
                        chain_id,
                        *inventory,
                        forks_started=forks_started,
                        pool=pool,
                        worker=worker,
                        max_workers=max_workers,
                    )
                    if error is not None:
                        errors[chain_id] = error
            except Exception as error:
                logger.error("Cost simulation interrupted for chain %d\n%s", chain_id, redact_rpc_urls(traceback.format_exc()))
                errors[chain_id] = type(error).__name__
                if isinstance(error, BrokenProcessPool):
                    stack.close()
                    pool = None
    return errors


def inspect_inventory(data_dir: Path, report_path: Path) -> dict[str, int]:
    """Measure published vaults on disposable forks for local inspection.

    Use the catalogue and cleaned price Parquet to reproduce publisher
    qualification, or read the eligible rows from a saved public export.
    The local report retains the coverage denominator before filters so a
    missing RPC or ineligible group remains visible.

    :param data_dir: Disposable copy of pipeline data.
    :param report_path: Destination for the local JSON inspection report.
    :return: Counts of vaults that completed all expected routes and vaults with a failed or missing result.
    :raises ValueError: If the sample cap is invalid.
    """
    chain_filter = {int(value) for value in os.environ.get("VAULT_COST_CHAINS", "").split()}
    addresses = set(os.environ.get("VAULT_COST_VAULT_IDS", "").lower().split())
    cap_setting = os.environ.get("VAULT_COST_MAX_PER_GROUP", "")
    cap = int(cap_setting) if cap_setting else None
    if cap is not None and cap < 1:
        raise ValueError("VAULT_COST_MAX_PER_GROUP must be a positive integer")

    public_export = data_dir / "top_vaults_by_chain.json"
    catalogue_path = data_dir / "vault-metadata-db.pickle"
    eligible: list[VaultCostCandidate] = []
    if catalogue_path.exists():
        # The exporter imports this module for the normal cost join.
        from eth_defi.vault.top_vaults_json import main as export_vaults  # noqa: PLC0415

        records = export_vaults(data_dir=data_dir, output_path=public_export, simulation_candidates=eligible)["vaults"]
        mode = "catalogue"
    else:
        records = json.loads(public_export.read_text())["vaults"]
        eligible = make_candidates(records)
        mode = "saved_export"

    with public_export.open("rb") as file:
        fingerprint = file_digest(file, "sha256").hexdigest()
    records_by_id = {f"{int(row['chain_id'])}-{row['address'].lower()}": row for row in records}
    eligible_ids = {candidate.vault_id for candidate in eligible}
    evm_chains = set()
    non_evm_chains = Counter()
    inventory = []
    for vault_id, row in sorted(records_by_id.items()):
        chain_id = int(row["chain_id"])
        if chain_id in PERP_DEX_NATIVE_CHAIN_IDS or chain_id == SOLANA_CHAIN_ID:
            non_evm_chains[chain_id] += 1
            continue
        evm_chains.add(chain_id)
        if is_stablecoin_like(row.get("denomination") or ""):
            inventory.append({"vault_id": vault_id, "chain_id": chain_id, "protocol": row.get("protocol_slug") or "(unlabelled)", "eligible": vault_id in eligible_ids})

    candidates = [candidate for candidate in eligible if (not chain_filter or candidate.chain_id in chain_filter) and (not addresses or candidate.vault_id in addresses)]
    capped_out = []
    if cap is not None and not addresses:
        ranked = sorted(
            candidates,
            key=lambda candidate: (
                records_by_id[candidate.vault_id].get("deposit_permission") != "permissionless",
                -(records_by_id[candidate.vault_id].get("current_nav") or 0),
                candidate.vault_id,
            ),
        )
        group_counts = Counter()
        candidates = []
        for candidate in ranked:
            pair = candidate.chain_id, candidate.protocol
            if group_counts[pair] < cap:
                candidates.append(candidate)
                group_counts[pair] += 1
            else:
                capped_out.append(candidate.vault_id)

    selected_ids = {candidate.vault_id for candidate in candidates}
    omitted_ids = {}
    for vault_id in sorted(addresses - selected_ids):
        if vault_id not in records_by_id:
            omitted_ids[vault_id] = "absent"
        elif vault_id not in eligible_ids:
            omitted_ids[vault_id] = "ineligible"
        else:
            omitted_ids[vault_id] = "chain_filter"

    candidates_by_chain = defaultdict(list)
    for candidate in candidates:
        if not candidate.low_tvl_reason:
            candidates_by_chain[candidate.chain_id].append(candidate)

    inventories = {}
    blockers = {}
    preview_time = native_datetime_utc_now()
    for chain_id, group in sorted(candidates_by_chain.items()):
        try:
            rpc_env = get_json_rpc_env(chain_id)
        except AssertionError:
            blockers[chain_id] = {"status": "unsupported_rpc_chain"}
            continue
        try:
            read_json_rpc_url(chain_id)
        except ValueError:
            blockers[chain_id] = {"status": "missing_rpc", "rpc_env": rpc_env}
            logger.warning("Skipping chain %d because %s is missing", chain_id, rpc_env)
        else:
            inventories[chain_id] = preview_time, group

    forks_started = set()
    with closing(open_store(":memory:")) as connection:
        errors = _simulate_inventories(connection, inventories, inventories.get, forks_started=forks_started) if inventories else {}
        costs = _read_observations(connection, candidates)

    for chain_id, error in errors.items():
        blockers[chain_id] = {"status": "interrupted" if chain_id in forks_started else "fork_failed", "error": error}

    details = []
    exports = []
    for candidate in candidates:
        routes = costs.get(candidate.vault_id, {})
        default = routes.get("default", {})
        row = {"vault_id": candidate.vault_id, "protocol": candidate.protocol, "chain_id": candidate.chain_id}
        row.update({direction: outcome["last_attempt"] for direction, outcome in default.items()})
        if batch := routes.get("third_party_batch"):
            row["third_party_batch"] = batch["exit"]["last_attempt"]
        exit_success = default.get("exit", {}).get("last_success")
        row["batch_expected"] = bool(not candidate.low_tvl_reason and exit_success and exit_success["route"] == "direct_investor_claim" and "third_party_batch" in candidate.routes)
        row["round_trip"] = all(row.get(direction, {}).get("status") == "success" for direction in DIRECTIONS)
        if not all(direction in default for direction in DIRECTIONS) or (row["batch_expected"] and not batch):
            blocker = blockers.get(candidate.chain_id, {})
            row["missing_reason"] = blocker.get("status", "missing_measurement")
            row["error"] = blocker.get("error", row["missing_reason"])
        details.append(row)
        exports.append({**records_by_id[candidate.vault_id], "transaction_costs": routes or {"default": {}}})

    report = {
        "schema_version": SCHEMA_VERSION,
        "inventory": {
            "mode": mode,
            "sha256": fingerprint,
            "evm_chain_ids": sorted(evm_chains),
            "non_evm_chains": [{"chain_id": chain_id, "published": count} for chain_id, count in sorted(non_evm_chains.items())],
            "vaults": inventory,
        },
        "filters": {"chains": sorted(chain_filter), "vault_ids": sorted(addresses), "max_per_group": cap, "omitted_ids": omitted_ids},
        "capped_out": sorted(capped_out),
        "chain_errors": [{"chain_id": chain_id, **blocker} for chain_id, blocker in sorted(blockers.items())],
        "observations": details,
        "vaults": exports,
    }
    summarise_cost_report(report)
    write_json_atomic(report_path, report)
    logger.info("Vault cost inspection report saved to %s", report_path)
    return report["counts"]
