"""Manual rescan of stored Lagoon vaults.

Asks `Lagoon <https://app.lagoon.finance/>`__ about every stored vault again,
runs the normal metadata scan on it, and checks whether our descriptions and
status are right. ``scripts/lagoon/rescan-lagoon-vaults.py`` is the entry point.

This is a targeted run of the recurring scan, not a data repair. Numbered
migrations fix production data. It leaves the scanner's queue alone, because the
queue tracks discovery and does not report a result per vault.
"""

import datetime
import json
import logging
import shutil
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from joblib import Parallel, delayed
from requests.exceptions import RequestException
from tabulate import tabulate
from tqdm_loggable.auto import tqdm

from eth_defi.chain import get_chain_name
from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.scan import ROW_READ_EXCEPTIONS, fetch_vault_scan_record_in_worker
from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_PROTOCOL_NAME, LAGOON_PROTOCOL_NAMES
from eth_defi.erc_4626.vault_protocol.lagoon.offchain_metadata import DEFAULT_CACHE_PATH, DEFINITE_OUTCOMES, LagoonMetadataSnapshot, fetch_lagoon_metadata_snapshot
from eth_defi.erc_4626.vault_protocol.lagoon.status import LAGOON_AUTOMATIC_FLAGS, is_lagoon_operator_known, resolve_lagoon_status
from eth_defi.provider.env import read_json_rpc_url
from eth_defi.provider.multi_provider import MultiProviderWeb3Factory
from eth_defi.rpc_url import redact_rpc_urls
from eth_defi.utils import wait_other_writers
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.flag import BAD_FLAGS, VaultFlag, get_vault_special_flags
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.risk import VaultTechnicalRisk, get_vault_risk
from eth_defi.vault.scanner_lock import acquire_scanner_lifecycle_guard
from eth_defi.vault.vaultdb import VaultDatabase, VaultRow, _is_broken_row, get_pipeline_data_dir
from eth_defi.vault_protocols.repairs.strategy_tags import parse_boolean_env

logger = logging.getLogger(__name__)

#: Requests per vault before it is reported as not checked.
LAGOON_ATTEMPTS = 3

#: Metadata database file name inside the pipeline data directory.
DATABASE_FILE_NAME = "vault-metadata-db.pickle"

#: How long a saving run waits for another pipeline writer, in seconds.
WRITER_LOCK_TIMEOUT = 60

#: Stored description fields with their normaliser and Lagoon's field name.
DESCRIPTION_FIELDS = {
    "_short_description": ("short_description", normalise_vault_short_description),
    "_description": ("description", normalise_vault_description),
}


@dataclass(slots=True)
class LagoonRescanResult:
    """What one vault looked like before and after the rescan."""

    #: Chain and address.
    spec: VaultSpec

    #: Stored row before the rescan.
    old_row: VaultRow

    #: Stored row after the merge. The old row when the vault was not checked.
    new_row: VaultRow

    #: Lagoon's answer, or None when the vault was never asked about.
    snapshot: LagoonMetadataSnapshot | None = None

    #: Why the vault was not checked, or None when it was.
    not_checked: str | None = None

    #: Failed checks, in plain words.
    failures: list[str] = field(default_factory=list)

    #: Flags and notes that the published JSON adds, replaces or leaves out.
    #: Not failures.
    published_differences: list[str] = field(default_factory=list)

    @property
    def changed_fields(self) -> list[str]:
        """Names of the reported fields that the rescan changed."""
        fields = ("_flags", "_notes", "_deposits_open", "_deposit_closed_reason", "_redemption_closed_reason", *DESCRIPTION_FIELDS)
        # Missing and empty text are the same. False is not: it means closed.
        old, new = ([None if row.get(name) in (None, "", set()) else row[name] for name in fields] for row in (self.old_row, self.new_row))
        return [name for name, before, after in zip(fields, old, new, strict=True) if before != after]


def select_lagoon_rows(database: VaultDatabase, chain_id: int | None = None, vault_ids: Iterable[str] = ()) -> dict[VaultSpec, VaultRow]:
    """Select stored Lagoon vaults, optionally limited to a chain or exact vaults.

    :param database: Loaded metadata database.
    :param chain_id: Limit to this chain.
    :param vault_ids: Limit to these ``chain-address`` IDs.
    :return: Rows by vault.
    :raises ValueError: If a requested vault is not a stored Lagoon vault.
    """
    rows = {spec: row for spec, row in database.rows.items() if row.get("Protocol") in LAGOON_PROTOCOL_NAMES}
    wanted = {vault_id.lower() for vault_id in vault_ids}
    if unknown := wanted - {spec.as_string_id().lower() for spec in rows}:
        raise ValueError(f"Not stored Lagoon vaults: {', '.join(sorted(unknown))}")
    return {spec: row for spec, row in rows.items() if (chain_id is None or spec.chain_id == chain_id) and (not wanted or spec.as_string_id().lower() in wanted)}


def _fetch_answer(spec: VaultSpec, cache_path: Path, started_at: datetime.datetime) -> tuple[LagoonMetadataSnapshot, str | None]:
    """Ask Lagoon about one vault, ignoring a fresh cached answer.

    :param spec: Vault to look up.
    :param cache_path: Lagoon cache directory.
    :param started_at: Start of this run, naive UTC.
    :return: Lagoon's answer, and why it does not count as fresh, if it does not.
    """
    snapshot = fetch_lagoon_metadata_snapshot(spec.chain_id, spec.vault_address, cache_path=cache_path, refresh_listing=False, force=True, attempts=LAGOON_ATTEMPTS)
    fresh = snapshot.attempted_at is not None and datetime.datetime.fromisoformat(snapshot.attempted_at) >= started_at
    if snapshot.outcome not in DEFINITE_OUTCOMES or not fresh:
        return snapshot, f"Lagoon gave no fresh answer, next attempt {snapshot.retry_at or 'unknown'} UTC"
    if snapshot.outcome == "success" and (snapshot.resolve_listing() is None or snapshot.resolve_state() is None):
        return snapshot, "Lagoon's answer has no usable visibility or state"
    return snapshot, None


def _scan_row(factory: MultiProviderWeb3Factory, block: int, row: VaultRow, snapshot: LagoonMetadataSnapshot, token_cache_path: Path | None) -> tuple[VaultRow | None, str | None]:
    """Run the normal metadata scan with Lagoon's fresh answer.

    :param factory: Connection factory of the vault's chain.
    :param block: Block to read at.
    :param row: Stored row, which also supplies values from slower refresh tiers.
    :param snapshot: Fresh Lagoon answer.
    :param token_cache_path: Token cache file, or None for the shared one.
    :return: New row, or why it must not be merged. A partly read row can clear
        the stored manager name or deposit details.
    """
    try:
        new_row = fetch_vault_scan_record_in_worker(factory, row["_detection_data"], block, current_state=True, slow_metadata_cache=row, lagoon_snapshot=snapshot, token_cache_path=token_cache_path)
    except (*ROW_READ_EXCEPTIONS, RequestException) as error:
        return None, f"Scan failed: {type(error).__name__}: {redact_rpc_urls(str(error))[:120]}"
    if _is_broken_row(new_row):
        return None, f"Scan failed: {new_row.get('Name') or 'no vault data'}"
    if new_row.get("NAV") is None:
        return None, "Scan could not read the TVL"
    if new_row.get("_lagoon_paused") is None:
        return None, "Scan could not read paused()"
    return new_row, None


def rescan_lagoon_vaults(database: VaultDatabase, rows: dict[VaultSpec, VaultRow], lagoon_cache_path: Path, token_cache_path: Path | None, max_workers: int = 4) -> list[LagoonRescanResult]:
    """Rescan the selected vaults and merge the good rows into ``database``.

    Changes only the in-memory database. The caller decides whether to save it.
    A vault that was not fully checked keeps its stored row untouched, and the
    chain's discovery progress does not move.

    :param database: Loaded metadata database, updated in place.
    :param rows: Selected rows from :func:`select_lagoon_rows`.
    :param lagoon_cache_path: Lagoon cache directory. Use a temporary one for previews.
    :param token_cache_path: Token cache file, or None for the shared one.
    :param max_workers: Parallel reads.
    :return: One result per selected vault.
    """
    started_at = native_datetime_utc_now()
    results = {spec: LagoonRescanResult(spec, row.copy(), row) for spec, row in rows.items()}
    for result in results.values():
        if result.old_row.get("_detection_data") is None:
            result.not_checked = "Stored row has no detection data"

    pending = [result for result in results.values() if result.not_checked is None]
    answers = Parallel(n_jobs=max_workers, backend="threading")(delayed(_fetch_answer)(result.spec, lagoon_cache_path, started_at) for result in tqdm(pending, desc="Asking Lagoon"))
    by_chain: dict[int, list[LagoonRescanResult]] = defaultdict(list)
    for result, (snapshot, problem) in zip(pending, answers, strict=True):
        result.snapshot, result.not_checked = snapshot, problem
        if problem is None:
            by_chain[result.spec.chain_id].append(result)

    for chain_id, chain_results in sorted(by_chain.items()):
        try:
            factory = MultiProviderWeb3Factory(read_json_rpc_url(chain_id))
            web3 = factory()
            connected_chain_id, block = web3.eth.chain_id, web3.eth.block_number
        except (*ROW_READ_EXCEPTIONS, RequestException) as error:
            for result in chain_results:
                result.not_checked = f"No working RPC connection: {type(error).__name__}"
            continue
        # The scan trusts the connection, and the same address can hold another
        # vault on the wrong chain.
        if connected_chain_id != chain_id:
            for result in chain_results:
                result.not_checked = f"RPC for chain {chain_id} is connected to chain {connected_chain_id}"
            continue
        scans = Parallel(n_jobs=max_workers, backend="threading")(delayed(_scan_row)(factory, block, result.old_row, result.snapshot, token_cache_path) for result in tqdm(chain_results, desc=f"Scanning {get_chain_name(chain_id)}"))
        merged = {}
        for result, (new_row, problem) in zip(chain_results, scans, strict=True):
            result.not_checked = problem
            if new_row is not None:
                merged[result.spec] = new_row
        # Pass the existing block and no leads, so discovery does not advance.
        known_block = database.last_scanned_block.get(chain_id)
        database.update_leads_and_rows(chain_id, known_block or 0, {}, merged)
        if known_block is None:
            del database.last_scanned_block[chain_id]
        for result in chain_results:
            result.new_row = database.rows[result.spec]

    for result in results.values():
        result.failures = [result.not_checked] if result.not_checked else check_lagoon_row(result)
    return list(results.values())


def check_lagoon_row(result: LagoonRescanResult) -> list[str]:
    """Compare the merged row with Lagoon and the contract.

    :param result: Checked vault with its fresh answer.
    :return: Failed checks. Missing text is not one.
    """
    spec, row, snapshot = result.spec, result.new_row, result.snapshot
    flags = {VaultFlag(flag) for flag in row.get("_flags") or ()}
    manual = get_vault_special_flags(spec.vault_address, LAGOON_PROTOCOL_NAME)
    expected = resolve_lagoon_status(spec.chain_id, spec.vault_address, manual, snapshot.resolve_listing(), snapshot.resolve_state(), row.get("_lagoon_paused"))
    failures = []
    if VaultFlag.unofficial in flags - manual:
        failures.append("Automatic unofficial flag remains")
    for flag in sorted(LAGOON_AUTOMATIC_FLAGS - {VaultFlag.unofficial}):
        if (flag in flags) != (flag in expected.flags):
            failures.append(f"Flag {flag.value} is {'set' if flag in flags else 'missing'}, but Lagoon or the contract says otherwise")
    if row.get("_deposits_open") != expected.deposits_open:
        failures.append(f"Deposit status is {row.get('_deposits_open')}, expected {expected.deposits_open}")
    for name in DESCRIPTION_FIELDS:
        text, source = resolve_description_source(spec, row, snapshot, name)
        if source in {"handwritten", "Lagoon"} and (row.get(name) or None) != text:
            failures.append(f"Stored {name.strip('_').replace('_', ' ')} differs from its source: {source}")
    return failures


def resolve_description_source(spec: VaultSpec, row: VaultRow, snapshot: LagoonMetadataSnapshot | None, name: str) -> tuple[str | None, str]:
    """Find the text a stored description should match.

    :param spec: Chain and address.
    :param row: Stored row after the rescan.
    :param snapshot: Lagoon's answer.
    :param name: ``_short_description`` or ``_description``.
    :return: Expected text and its source: ``handwritten``, ``Lagoon``, ``kept``
        from an earlier scan, or ``none``.
    """
    provider_name, normalise = DESCRIPTION_FIELDS[name]
    if handwritten := get_handwritten_vault_metadata(spec.chain_id, spec.vault_address):
        return normalise(getattr(handwritten, provider_name)) or None, "handwritten"
    metadata = (snapshot.metadata if snapshot and snapshot.outcome == "success" else None) or {}
    if text := normalise(metadata.get(provider_name)):
        return text, "Lagoon"
    return (row.get(name), "kept") if row.get(name) else (None, "none")


def check_published_records(results: list[LagoonRescanResult], records: Iterable[dict]) -> int:
    """Compare the published JSON with the database and the manual tables.

    Adds to each result's failures. The export adds warnings of its own, such as
    a broken share price. Those go to ``published_differences`` and are not failures.

    :param results: Rescanned vaults.
    :param records: ``vaults`` of ``top_vaults_by_chain.json``.
    :return: How many of the vaults are published.
    """
    published = {str(record.get("id", "")).lower(): record for record in records if record.get("protocol") in LAGOON_PROTOCOL_NAMES}
    found = 0
    for result in results:
        record = published.get(result.spec.as_string_id().lower())
        if record is None:
            continue
        found += 1
        row = result.new_row
        risk = get_vault_risk(LAGOON_PROTOCOL_NAME, result.spec.vault_address)
        blacklisted = VaultTechnicalRisk.blacklisted.get_risk_level_name()
        if (record.get("risk") == blacklisted) != (risk is VaultTechnicalRisk.blacklisted):
            result.failures.append(f"Published risk is {record.get('risk')}, which the manual entries do not support")
        for flag in sorted(LAGOON_AUTOMATIC_FLAGS):
            if (flag in (row.get("_flags") or ())) != (flag in (record.get("flags") or ())):
                result.failures.append(f"Published flag {flag.value} differs from the database")
        if extra_flags := {str(flag) for flag in record.get("flags") or ()} - {VaultFlag(flag).value for flag in row.get("_flags") or ()} - {flag.value for flag in LAGOON_AUTOMATIC_FLAGS}:
            result.published_differences.append(f"Flags: {', '.join(sorted(extra_flags))}")
        # The export either adds to the stored note or puts another in its place.
        stored_note, published_note = row.get("_notes") or "", record.get("notes") or ""
        if stored_note and published_note.startswith(stored_note):
            if added := published_note.removeprefix(stored_note).strip("; \n"):
                result.published_differences.append(f"Added to the note: {added}")
        elif stored_note and published_note:
            result.published_differences.append(f"Note replaced by: {published_note}")
        elif published_note:
            result.published_differences.append(f"Note: {published_note}")
        elif stored_note:
            result.published_differences.append("Stored note not published")
        for name in DESCRIPTION_FIELDS:
            if (record.get(name.removeprefix("_")) or None) != (row.get(name) or None):
                result.failures.append(f"Published {name.strip('_').replace('_', ' ')} differs from the database")
    return found


def _format_flags(row: VaultRow) -> str:
    """List a row's flags in a stable order."""
    return ", ".join(sorted(VaultFlag(flag).value for flag in row.get("_flags") or ())) or "-"


def _describe_text(result: LagoonRescanResult, name: str) -> str:
    """Summarise what happened to one description and where it comes from."""
    old, new = result.old_row.get(name), result.new_row.get(name)
    _, source = resolve_description_source(result.spec, result.new_row, result.snapshot, name)
    if not new:
        return "missing"
    change = "unchanged" if old == new else "updated" if old else "added"
    return f"{change} ({source})"


def build_report_table(results: list[LagoonRescanResult]) -> pd.DataFrame:
    """Build the result table, with failing and changed vaults first.

    :param results: Rescanned vaults.
    :return: One text row per vault, except for the numeric ``TVL``.
    """
    rows = []
    for result in sorted(results, key=lambda r: (not r.failures, not r.changed_fields, -float(r.new_row.get("NAV") or 0))):
        spec, row, snapshot = result.spec, result.new_row, result.snapshot
        listing = snapshot.resolve_listing() if snapshot else None
        state = snapshot.resolve_state() if snapshot else None
        manual_bad = get_vault_special_flags(spec.vault_address, LAGOON_PROTOCOL_NAME) & BAD_FLAGS
        blacklisted = get_vault_risk(LAGOON_PROTOCOL_NAME, spec.vault_address) is VaultTechnicalRisk.blacklisted
        old_flags, new_flags = _format_flags(result.old_row), _format_flags(row)
        rows.append(
            {
                "Vault": row.get("Name"),
                "Chain": get_chain_name(spec.chain_id),
                "Address": spec.vault_address,
                "TVL": float(row.get("NAV") or 0),
                "Result": f"Not checked: {result.not_checked}" if result.not_checked else "Scanned",
                "Listing": f"{(listing or 'unknown').replace('_', ' ')}{', reviewed' if is_lagoon_operator_known(spec.chain_id, spec.vault_address) else ''}",
                "Status": f"{state or 'unknown'}{', paused' if VaultFlag.paused in (row.get('_flags') or ()) else ''}",
                "Blacklisted": f"yes: {', '.join(sorted(flag.value for flag in manual_bad)) or 'manual risk'}" if blacklisted else "no",
                "Warnings": new_flags if old_flags == new_flags else f"{old_flags} → {new_flags}",
                "Short description": _describe_text(result, "_short_description"),
                "Long description": _describe_text(result, "_description"),
                "Published JSON differences": "; ".join(result.published_differences),
                "Failed checks": "; ".join(result.failures),
            }
        )
    return pd.DataFrame(rows)


def write_report(results: list[LagoonRescanResult], output_dir: Path) -> tuple[pd.DataFrame, Path, Path]:
    """Write the table as CSV and the full old and new texts as Markdown.

    :param results: Rescanned vaults.
    :param output_dir: Existing or new directory for the two files.
    :return: Table, CSV path and Markdown path.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    table = build_report_table(results)
    csv_path, markdown_path = output_dir / "lagoon-rescan.csv", output_dir / "lagoon-rescan.md"
    table.to_csv(csv_path, index=False)
    lines = ["# Lagoon rescan", ""]
    for result in sorted(results, key=lambda r: -float(r.new_row.get("NAV") or 0)):
        lines += [f"## {result.new_row.get('Name')}", "", f"`{result.spec.as_string_id()}`", ""]
        for name in ("_short_description", "_description", "_notes"):
            old, new = result.old_row.get(name), result.new_row.get(name)
            label = name.strip("_").replace("_", " ").capitalize()
            if old == new:
                lines += [f"**{label}, unchanged**", "", new or "_None_", ""]
            else:
                lines += [f"**{label}, before**", "", old or "_None_", "", f"**{label}, after**", "", new or "_None_", ""]
        if result.published_differences:
            lines += ["**Differences in the published JSON**", "", *(f"- {text}" for text in result.published_differences), ""]
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    return table, csv_path, markdown_path


def format_report(table: pd.DataFrame, results: list[LagoonRescanResult]) -> str:
    """Render the terminal report: table, totals and every failed check.

    :param table: Table from :func:`build_report_table`.
    :param results: The same vaults.
    :return: Multi-line text.
    """
    shown = table.drop(columns=["Published JSON differences", "Failed checks"]).assign(Vault=table["Vault"].astype(str).str.slice(0, 32), TVL=table["TVL"].map("{:,.0f}".format))
    checked = [result for result in results if not result.not_checked]
    failed = [result for result in results if result.failures]
    lines = [
        tabulate(shown, headers="keys", tablefmt="simple", showindex=False),
        "",
        f"Vaults: {len(results)}. Scanned: {len(checked)}. Changed: {sum(bool(r.changed_fields) for r in checked)}. Not checked: {len(results) - len(checked)}.",
        f"Blacklisted by hand: {int(table['Blacklisted'].str.startswith('yes').sum())}. No short description: {int((table['Short description'] == 'missing').sum())}. No long description: {int((table['Long description'] == 'missing').sum())}.",
        "",
        f"Failed checks: {len(failed)} vaults" if failed else "All checks passed",
    ]
    lines += [f"- {result.new_row.get('Name')} ({result.spec.as_string_id()}): {'; '.join(result.failures)}" for result in failed]
    return "\n".join(lines)


@dataclass(slots=True)
class LagoonRescanSettings:
    """Settings of one rescan, see ``scripts/lagoon/rescan-lagoon-vaults.py``."""

    #: Metadata database to read, and to write when ``dry_run`` is off.
    database_path: Path

    #: Report without saving.
    dry_run: bool = True

    #: Limit the run to this chain.
    chain_id: int | None = None

    #: Limit the run to these ``chain-address`` IDs.
    vault_ids: tuple[str, ...] = ()

    #: Published ``top_vaults_by_chain.json`` to check as well.
    top_vaults_json: Path | None = None

    #: Report directory, or None for a new temporary one.
    output_dir: Path | None = None

    #: Parallel reads.
    max_workers: int = 4

    @property
    def is_production(self) -> bool:
        """Whether the database is the one the scanner uses."""
        return self.database_path.resolve() == (get_pipeline_data_dir() / DATABASE_FILE_NAME).resolve()

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> "LagoonRescanSettings":
        """Read and validate the settings before anything is fetched.

        :param environ: Environment variables.
        :return: Validated settings.
        :raises ValueError: If a value is malformed, or the database is another
            file inside the production directory.
        :raises FileNotFoundError: If an input file is missing.
        """

        def get_path(name: str) -> Path | None:
            """Read an optional path, treating an empty value as unset."""
            return Path(environ[name]).expanduser() if environ.get(name) else None

        settings = cls(
            database_path=get_path("VAULT_DB_PATH") or get_pipeline_data_dir() / DATABASE_FILE_NAME,
            dry_run=parse_boolean_env(environ.get("DRY_RUN") or None, default=True),
            chain_id=int(environ["CHAIN_ID"]) if environ.get("CHAIN_ID") else None,
            vault_ids=tuple(vault_id.strip() for vault_id in environ.get("VAULT_IDS", "").split(",") if vault_id.strip()),
            top_vaults_json=get_path("TOP_VAULTS_JSON"),
            output_dir=get_path("OUTPUT_DIR"),
            max_workers=int(environ.get("MAX_WORKERS") or 4),
        )
        if settings.max_workers < 1:
            raise ValueError("MAX_WORKERS must be at least 1")
        if not settings.is_production and settings.database_path.resolve().parent == get_pipeline_data_dir().resolve():
            raise ValueError(f"Put a copy of the database in its own directory, not in {get_pipeline_data_dir()}")
        for file in (settings.database_path, settings.top_vaults_json):
            if file is not None and not file.is_file():
                raise FileNotFoundError(file)
        return settings


@contextmanager
def _hold_writer_locks(data_dir: Path) -> Iterator[None]:
    """Keep the looped scanner and other pipeline writers out while saving.

    :param data_dir: Directory of the database.
    :raises ScannerDaemonRunning: If the looped scanner is running.
    """
    with acquire_scanner_lifecycle_guard(data_dir), wait_other_writers(data_dir / "scan-pipeline", timeout=WRITER_LOCK_TIMEOUT):
        yield


def _save_database(database: VaultDatabase, path: Path) -> Path:
    """Back up the stored database and replace it once.

    :param database: Updated database.
    :param path: File to replace.
    :return: Backup path.
    """
    backup = path.with_name(f"{path.name}.bak-lagoon-rescan-{native_datetime_utc_now():%Y%m%d-%H%M%S}")
    shutil.copy2(path, backup)
    database.write(path)
    return backup


def run_lagoon_rescan(settings: LagoonRescanSettings) -> bool:
    """Rescan, report and, unless this is a preview, save.

    A preview uses temporary Lagoon and token caches and writes only the report,
    so it can run while the scanner does. A saving run holds the writer locks
    from before the database is read until it is written. Vaults that fail a
    check do not stop the others from being saved.

    :param settings: Validated settings.
    :return: True when every check passed.
    """
    output_dir = settings.output_dir or Path(tempfile.mkdtemp(prefix="lagoon-rescan-"))
    data_dir = settings.database_path.resolve().parent
    if settings.dry_run:
        with tempfile.TemporaryDirectory(prefix="lagoon-rescan-cache-") as scratch:
            return _run(settings, output_dir, Path(scratch) / "lagoon", Path(scratch) / "tokens.sqlite")
    with _hold_writer_locks(data_dir):
        if settings.is_production:
            return _run(settings, output_dir, DEFAULT_CACHE_PATH, None)
        return _run(settings, output_dir, data_dir / "lagoon-cache", data_dir / "tokens.sqlite")


def _run(settings: LagoonRescanSettings, output_dir: Path, lagoon_cache_path: Path, token_cache_path: Path | None) -> bool:
    """Do the work of :func:`run_lagoon_rescan` with the chosen caches."""
    database = VaultDatabase.read(settings.database_path)
    rows = select_lagoon_rows(database, settings.chain_id, settings.vault_ids)
    if not rows:
        raise ValueError("No stored Lagoon vault matches the selection")
    print(f"{'Preview of' if settings.dry_run else 'Rescanning'} {len(rows)} Lagoon vaults in {settings.database_path}")
    results = rescan_lagoon_vaults(database, rows, lagoon_cache_path, token_cache_path, settings.max_workers)
    published = None
    if settings.top_vaults_json:
        published = check_published_records(results, json.loads(settings.top_vaults_json.read_text(encoding="utf-8"))["vaults"])
    table, csv_path, markdown_path = write_report(results, output_dir)
    print(format_report(table, results))
    if published is not None:
        print(f"Published in {settings.top_vaults_json}: {published} of {len(results)}")
    print(f"Table: {csv_path}\nDescriptions and notes: {markdown_path}")
    if settings.dry_run:
        print("Preview only, nothing saved. Set DRY_RUN=false to save.")
    else:
        print(f"Saved {settings.database_path}, backup {_save_database(database, settings.database_path)}")
    return not any(result.failures for result in results)
