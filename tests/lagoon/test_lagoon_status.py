"""Lagoon listing, closure and pause status, from adapter rules to the repairs."""

import datetime
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.lagoon import offchain_metadata, rescan
from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_CLOSED_REASON, LAGOON_CLOSING_REASON, LAGOON_HIDDEN_NOTE, LAGOON_NOT_FOUND_NOTE, LAGOON_PAUSED_NOTE
from eth_defi.erc_4626.vault_protocol.lagoon.rescan import LagoonRescanSettings, check_lagoon_row, check_published_records, run_lagoon_rescan
from eth_defi.erc_4626.vault_protocol.lagoon.status import resolve_lagoon_status
from eth_defi.vault.base import DEPOSIT_CLOSED_PAUSED, REDEMPTION_CLOSED_PAUSED, VaultSpec
from eth_defi.vault.flag import BROKEN_VAULT, MISSING_IN_PROTOCOL_FRONTEND, VaultFlag
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations
from eth_defi.vault_protocols.repairs import lagoon as repair

HIDDEN = VaultSpec(1, "0x1111111111111111111111111111111111111111")
CLOSED = VaultSpec(1, "0x2222222222222222222222222222222222222222")
PAUSED = VaultSpec(1, "0x3333333333333333333333333333333333333333")
FAILING = VaultSpec(1, "0x4444444444444444444444444444444444444444")

#: Kamui's Stable Vault, hidden and reviewed.
REVIEWED = VaultSpec(1, "0xcda323c2df692d989b24ba51d0acca924cf9a344")

#: Excellion USDC, blacklisted by hand as illiquid.
MANUAL = VaultSpec(43114, "0xb8a14b03900828f863aedd9dd905363863bc31f4")

#: A vault of another protocol, which nothing here may change.
OTHER = VaultSpec(1, "0x5555555555555555555555555555555555555555")


def make_row(spec: VaultSpec, **fields: object) -> dict:
    """Build a stored Lagoon row as an earlier release left it.

    :param spec: Chain and address.
    :param fields: Values to override.
    :return: Metadata row.
    """
    return {
        "Name": f"Vault {spec.vault_address[:4]}",
        "Address": spec.vault_address,
        "Protocol": "Lagoon Finance",
        "features": {ERC4626Feature.lagoon_like},
        "NAV": Decimal(50_000),
        "_detection_data": SimpleNamespace(chain=spec.chain_id, address=spec.vault_address),
        "_flags": set(),
        "_notes": None,
        "_description": None,
        "_short_description": None,
        "_deposits_open": None,
        "_deposit_closed_reason": None,
        "_redemption_closed_reason": None,
    } | fields


def raw_answer(spec: VaultSpec, *, visible: bool = False, state: str = "Open", description: str | None = None) -> offchain_metadata.LagoonDetailResponse:
    """Build Lagoon's answer for one vault.

    :param spec: Chain and address.
    :param visible: Whether the app shows it.
    :param state: Provider's lifecycle state.
    :param description: Long description.
    :return: Successful response.
    """
    raw = {"chain": {"id": spec.chain_id}, "address": spec.vault_address, "name": "Example", "description": description, "shortDescription": None, "state": {"state": state}, "isVisible": visible, "curators": []}
    return offchain_metadata.LagoonDetailResponse(raw, "success")


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> dict[str, offchain_metadata.LagoonDetailResponse]:
    """Serve Lagoon answers by address, without live requests or pauses.

    :return: Mutable answers. A missing address is a provider failure.
    """
    responses: dict[str, offchain_metadata.LagoonDetailResponse] = {}
    monkeypatch.setattr(offchain_metadata, "_cached_vaults", {})
    monkeypatch.setattr(offchain_metadata, "_fetch_detail_response", lambda _chain, address, *_args: responses.get(address.lower(), offchain_metadata.LagoonDetailResponse()))
    monkeypatch.setattr(offchain_metadata.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(repair, "REQUEST_INTERVAL", 0)
    return responses


@pytest.mark.parametrize(
    ("listing", "state", "paused", "flags", "note", "deposit_reason", "redemption_reason"),
    [
        ("visible", "open", False, set(), None, None, None),
        ("visible", "closing", False, {"deposits_closed"}, None, LAGOON_CLOSING_REASON, None),
        ("hidden", "closed", False, {"deposits_closed", "unlisted"}, LAGOON_HIDDEN_NOTE, LAGOON_CLOSED_REASON, None),
        ("visible", "open", True, {"paused"}, LAGOON_PAUSED_NOTE, DEPOSIT_CLOSED_PAUSED, REDEMPTION_CLOSED_PAUSED),
        ("not_found", None, True, {"paused", "unlisted"}, f"{LAGOON_PAUSED_NOTE} {LAGOON_NOT_FOUND_NOTE}", DEPOSIT_CLOSED_PAUSED, REDEMPTION_CLOSED_PAUSED),
        ("hidden", "closed", True, {"paused", "deposits_closed", "unlisted"}, f"{LAGOON_PAUSED_NOTE} {LAGOON_HIDDEN_NOTE}", LAGOON_CLOSED_REASON, REDEMPTION_CLOSED_PAUSED),
        (None, None, None, set(), None, None, None),
    ],
)
def test_status_combinations(listing: str | None, state: str | None, paused: bool | None, flags: set[str], note: str | None, deposit_reason: str | None, redemption_reason: str | None) -> None:
    """Warnings add up, old ``unofficial`` flags go and unrelated flags stay."""
    status = resolve_lagoon_status(HIDDEN.chain_id, HIDDEN.vault_address, {VaultFlag.unofficial, VaultFlag.subvault}, listing, state, paused)
    assert status.flags == {VaultFlag(flag) for flag in flags} | {VaultFlag.subvault}
    assert status.note == note
    assert status.deposits_open is (False if deposit_reason else None)
    assert status.deposit_closed_reason == deposit_reason
    assert status.redemption_closed_reason == redemption_reason


def test_failed_reads_keep_stored_warnings_until_observed_otherwise() -> None:
    """An outage cannot lift a pause, reopen a vault or restore ``unofficial``."""
    stored = make_row(HIDDEN, _flags={VaultFlag.unofficial, VaultFlag.unlisted, VaultFlag.deposits_closed, VaultFlag.paused}, _notes=LAGOON_NOT_FOUND_NOTE, _deposits_open=False, _deposit_closed_reason=LAGOON_CLOSING_REASON, _redemption_closed_reason=REDEMPTION_CLOSED_PAUSED)
    database = VaultDatabase(rows={HIDDEN: stored})
    unknown = {"_lagoon_metadata_outcome": "unavailable", "_lagoon_metadata_fetched_at": None, "_lagoon_listing": None, "_lagoon_state": None, "_lagoon_paused": None}
    for _ in range(2):
        # A second failed scan must still remember what the first one kept.
        database._merge_rows({HIDDEN: make_row(HIDDEN, **unknown)})
        row = database.rows[HIDDEN]
        assert row["_flags"] == {VaultFlag.unlisted, VaultFlag.deposits_closed, VaultFlag.paused}
        assert row["_notes"] == f"{LAGOON_PAUSED_NOTE} {LAGOON_NOT_FOUND_NOTE}"
        assert row["_deposits_open"] is False
        assert row["_deposit_closed_reason"] == LAGOON_CLOSING_REASON
        assert row["_redemption_closed_reason"] == REDEMPTION_CLOSED_PAUSED

    database._merge_rows({HIDDEN: make_row(HIDDEN, _lagoon_metadata_outcome="success", _lagoon_metadata_fetched_at=None, _lagoon_listing="visible", _lagoon_state="open", _lagoon_paused=False)})
    assert database.rows[HIDDEN]["_flags"] == set()
    assert database.rows[HIDDEN]["_notes"] is None
    assert database.rows[HIDDEN]["_deposits_open"] is None


@pytest.mark.parametrize(
    ("stored", "scanned", "flags", "deposit_reason", "redemption_reason"),
    [
        # The pause was lifted, but Lagoon did not answer about the closure.
        (("closing", True), (None, False), {"deposits_closed"}, LAGOON_CLOSING_REASON, None),
        # Lagoon reopened the vault, but ``paused()`` could not be read.
        (("closed", True), ("open", None), {"paused"}, DEPOSIT_CLOSED_PAUSED, REDEMPTION_CLOSED_PAUSED),
        # A new pause on a vault whose closure could not be confirmed.
        (("closed", False), (None, True), {"deposits_closed", "paused"}, LAGOON_CLOSED_REASON, REDEMPTION_CLOSED_PAUSED),
    ],
)
def test_partly_failed_scan_combines_old_and_new_status(stored: tuple, scanned: tuple, flags: set[str], deposit_reason: str, redemption_reason: str | None) -> None:
    """A reason disappears with the status that caused it, and only then."""

    def scan(state: str | None, paused: bool | None) -> dict:
        """Build the row of one scan."""
        status = resolve_lagoon_status(HIDDEN.chain_id, HIDDEN.vault_address, (), "visible", state, paused)
        return make_row(HIDDEN, _flags=status.flags, _notes=status.note, _deposits_open=status.deposits_open, _deposit_closed_reason=status.deposit_closed_reason, _redemption_closed_reason=status.redemption_closed_reason, _lagoon_metadata_outcome="success", _lagoon_metadata_fetched_at=None, _lagoon_listing="visible", _lagoon_state=state, _lagoon_paused=paused)

    database = VaultDatabase(rows={HIDDEN: scan(*stored)})
    database._merge_rows({HIDDEN: scan(*scanned)})
    row = database.rows[HIDDEN]
    assert row["_flags"] == {VaultFlag(flag) for flag in flags}
    assert row["_deposits_open"] is False
    assert row["_deposit_closed_reason"] == deposit_reason
    assert row["_redemption_closed_reason"] == redemption_reason


def test_repair_keeps_closing_vault_that_lagoon_no_longer_knows() -> None:
    """A 404 has no lifecycle state, so the stored one stands."""
    row = make_row(CLOSED, _flags={VaultFlag.deposits_closed}, _deposits_open=False, _deposit_closed_reason=LAGOON_CLOSING_REASON)
    snapshot = offchain_metadata.LagoonMetadataSnapshot(None, None, "not_found", None, listing="not_found")
    assert repair.resolve_lagoon_status_updates(CLOSED, row, snapshot) == {"_flags": {VaultFlag.deposits_closed, VaultFlag.unlisted}, "_notes": LAGOON_NOT_FOUND_NOTE}


def test_migration_replaces_automatic_blacklists(tmp_path: Path, answers: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """Repair only status fields, abort on a missing answer and repeat cleanly."""
    path = next(migration.path for migration in discover_migrations() if migration.name.startswith("160-"))
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / path.name).write_text(path.read_text())
    database_path = tmp_path / "vault-metadata-db.pickle"
    rows = {
        HIDDEN: make_row(HIDDEN, _flags={VaultFlag.unofficial}, _notes=MISSING_IN_PROTOCOL_FRONTEND, _description="Kept text."),
        CLOSED: make_row(CLOSED, _flags={VaultFlag.unofficial}, _notes="Written by a person."),
        REVIEWED: make_row(REVIEWED, _flags={VaultFlag.paused}),
        MANUAL: make_row(MANUAL, _flags={VaultFlag.illiquid}),
        OTHER: make_row(OTHER, Protocol="Morpho", features=set(), _flags={VaultFlag.unofficial}, _notes=MISSING_IN_PROTOCOL_FRONTEND),
    }
    VaultDatabase(rows=rows).write(database_path)
    original = database_path.read_bytes()
    answers.update({HIDDEN.vault_address: raw_answer(HIDDEN), CLOSED.vault_address: raw_answer(CLOSED, visible=True, state="Closed"), REVIEWED.vault_address: raw_answer(REVIEWED)})

    def run() -> None:
        """Apply as production does, ignoring an earlier recorded success."""
        (tmp_path / "migration.json").unlink(missing_ok=True)
        run_pending_migrations(dry_run=False, data_dir=tmp_path, scripts_dir=scripts, provenance={"git_commit_hash": "0" * 40})

    with pytest.raises(RuntimeError, match="nothing was changed"):
        run()
    assert database_path.read_bytes() == original

    # An answer without visibility would remove a blacklist and warn of nothing.
    for field in ("isVisible", "state"):
        answers[MANUAL.vault_address] = raw_answer(MANUAL)
        answers[MANUAL.vault_address].raw[field] = None
        with pytest.raises(RuntimeError, match="no usable visibility or state"):
            run()
        assert database_path.read_bytes() == original

    answers[MANUAL.vault_address] = raw_answer(MANUAL)
    run()
    repaired = VaultDatabase.read(database_path).rows
    assert repaired[HIDDEN]["_flags"] == {VaultFlag.unlisted}
    assert repaired[HIDDEN]["_notes"] == LAGOON_HIDDEN_NOTE
    assert repaired[HIDDEN]["_description"] == "Kept text."
    assert repaired[CLOSED]["_flags"] == {VaultFlag.deposits_closed}
    assert repaired[CLOSED]["_notes"] == "Written by a person."
    assert (repaired[CLOSED]["_deposits_open"], repaired[CLOSED]["_deposit_closed_reason"]) == (False, LAGOON_CLOSED_REASON)
    assert repaired[REVIEWED]["_flags"] == {VaultFlag.paused}
    assert repaired[REVIEWED]["_notes"] == LAGOON_PAUSED_NOTE
    assert repaired[MANUAL]["_flags"] == {VaultFlag.illiquid, VaultFlag.unlisted}
    assert repaired[OTHER]["_flags"] == {VaultFlag.unofficial}
    assert repaired[OTHER]["_notes"] == MISSING_IN_PROTOCOL_FRONTEND

    run()
    assert VaultDatabase.read(database_path).rows == repaired


def test_migration_applies_reviewed_list_manual_flags_and_copy(tmp_path: Path, answers: dict) -> None:
    """Migration 162 updates warnings, manual flags, tags and copy on frozen vaults."""
    path = next(migration.path for migration in discover_migrations() if migration.name.startswith("162-"))
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / path.name).write_text(path.read_text())
    database_path = tmp_path / "vault-metadata-db.pickle"
    removed = VaultSpec(1, "0x22f99228f3ba7cfc7189ddf14366970fe0cef0cb")
    added = VaultSpec(1, "0x8e58388e11edda9a4ae40181f44763c1cfdd5355")
    custom = VaultSpec(1, "0xf10801bcc3deaf467fb8b3dbb7430111822e6dab")
    flagged = VaultSpec(42161, "0xc55c9be465a44717062669d9ebef4a7785cfc2a3")
    described = VaultSpec(56, "0x2795f40bf9a20575125a8f42daa6461b4c0e5615")
    detection = ERC4262VaultDetection(chain=56, address=described.vault_address, first_seen_at_block=1, first_seen_at=datetime.datetime(2026, 1, 1), features={ERC4626Feature.lagoon_like}, updated_at=datetime.datetime(2026, 1, 1), deposit_count=0, redeem_count=0)
    rows = {
        removed: make_row(removed),
        custom: make_row(custom, _notes="Written by a person."),
        added: make_row(added, _flags={VaultFlag.unlisted}, _notes=LAGOON_HIDDEN_NOTE),
        flagged: make_row(flagged, _flags={VaultFlag.unlisted}, _notes=LAGOON_HIDDEN_NOTE),
        described: make_row(described, _description="Provider text.", _detection_data=detection, _strategy_tags={StrategyTag.staff_pick}),
        HIDDEN: make_row(HIDDEN, _description="Unrelated text."),
    }
    VaultDatabase(rows=rows).write(database_path)
    original = database_path.read_bytes()

    def run() -> None:
        """Apply as production does, ignoring an earlier recorded success."""
        (tmp_path / "migration.json").unlink(missing_ok=True)
        run_pending_migrations(dry_run=False, data_dir=tmp_path, scripts_dir=scripts, provenance={"git_commit_hash": "0" * 40})

    # The last answer is missing, after copy and tags were already worked out.
    answers.update({spec.vault_address: raw_answer(spec) for spec in (removed, added, custom)})
    with pytest.raises(RuntimeError, match="nothing was changed"):
        run()
    assert database_path.read_bytes() == original

    answers[flagged.vault_address] = raw_answer(flagged)
    run()
    repaired = VaultDatabase.read(database_path).rows
    assert (repaired[removed]["_flags"], repaired[removed]["_notes"]) == ({VaultFlag.unlisted}, LAGOON_HIDDEN_NOTE)
    assert (repaired[added]["_flags"], repaired[added]["_notes"]) == (set(), None)
    assert repaired[flagged]["_flags"] == {VaultFlag.broken, VaultFlag.unlisted}
    assert repaired[flagged]["_notes"] == BROKEN_VAULT
    assert (repaired[custom]["_flags"], repaired[custom]["_notes"]) == ({VaultFlag.unlisted}, "Written by a person.")
    assert repaired[described]["_short_description"]
    assert repaired[described]["_description"].startswith("#### Vault's trading strategy\n\n")
    assert repaired[described]["_strategy_tags"] == {StrategyTag.staff_pick, StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending}
    assert repaired[HIDDEN] == rows[HIDDEN]

    run()
    assert VaultDatabase.read(database_path).rows == repaired


@pytest.fixture
def rescan_database(tmp_path: Path, answers: dict, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Store four vaults on a copy, with a scanner that needs no RPC.

    The simulated scan applies the same status rules as the adapter. It reports
    :data:`PAUSED` as paused and cannot read :data:`FAILING`.

    :return: Database path.
    """
    path = tmp_path / "copy" / "vault-metadata-db.pickle"
    path.parent.mkdir()
    rows = {
        HIDDEN: make_row(HIDDEN, _description="Old text."),
        CLOSED: make_row(CLOSED),
        PAUSED: make_row(PAUSED),
        FAILING: make_row(FAILING, _manager_name="Kept manager"),
        OTHER: make_row(OTHER, Protocol="Morpho", features=set()),
    }
    database = VaultDatabase(rows=rows)
    database.last_scanned_block[1] = 123
    database.write(path)
    answers.update({HIDDEN.vault_address: raw_answer(HIDDEN, description="New text."), CLOSED.vault_address: raw_answer(CLOSED, visible=True, state="Closed"), PAUSED.vault_address: raw_answer(PAUSED, visible=True), FAILING.vault_address: raw_answer(FAILING, visible=True)})

    def scan(_factory: object, detection: SimpleNamespace, _block: int, *, lagoon_snapshot: offchain_metadata.LagoonMetadataSnapshot, token_cache_path: Path | None, **_kwargs: object) -> dict:
        """Return the row a metadata scan would produce."""
        assert token_cache_path is not None, "Only a production run may open the shared token cache"
        spec = VaultSpec(detection.chain, detection.address)
        paused = None if spec == FAILING else spec == PAUSED
        listing, state = lagoon_snapshot.resolve_listing(), lagoon_snapshot.resolve_state()
        status = resolve_lagoon_status(spec.chain_id, spec.vault_address, (), listing, state, paused)
        return make_row(spec, _flags=status.flags, _notes=status.note, _deposits_open=status.deposits_open, _description=lagoon_snapshot.metadata["description"], _lagoon_metadata_outcome="success", _lagoon_metadata_fetched_at=None, _lagoon_listing=listing, _lagoon_state=state, _lagoon_paused=paused)

    monkeypatch.setattr(rescan, "fetch_vault_scan_record_in_worker", scan)
    monkeypatch.setattr(rescan, "read_json_rpc_url", lambda _chain: "http://localhost")
    monkeypatch.setattr(rescan, "MultiProviderWeb3Factory", lambda _url: lambda: SimpleNamespace(eth=SimpleNamespace(chain_id=1, block_number=456)))
    return path


def test_rescan_preview_then_save(rescan_database: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """A preview writes only its report, and saving leaves a failed vault alone."""
    queue = rescan_database.parent / "metadata-queue.json"
    queue.write_text("{}")
    original = rescan_database.read_bytes()
    environment = {"VAULT_DB_PATH": str(rescan_database), "OUTPUT_DIR": str(tmp_path / "report")}
    assert run_lagoon_rescan(LagoonRescanSettings.from_environment(environment)) is False
    assert rescan_database.read_bytes() == original
    assert {file.name for file in rescan_database.parent.iterdir()} == {rescan_database.name, queue.name}
    report = (tmp_path / "report" / "lagoon-rescan.md").read_text()
    assert "Old text." in report
    assert "New text." in report
    assert "Scan could not read paused()" in capsys.readouterr().out

    assert run_lagoon_rescan(LagoonRescanSettings.from_environment(environment | {"DRY_RUN": "false"})) is False
    saved = VaultDatabase.read(rescan_database)
    assert saved.rows[HIDDEN]["_description"] == "New text."
    assert saved.rows[HIDDEN]["_flags"] == {VaultFlag.unlisted}
    assert saved.rows[CLOSED]["_flags"] == {VaultFlag.deposits_closed}
    assert saved.rows[PAUSED]["_flags"] == {VaultFlag.paused}
    before = VaultDatabase.read(next(rescan_database.parent.glob("*.bak-lagoon-rescan-*")))
    assert saved.rows[FAILING] == before.rows[FAILING]
    assert saved.rows[OTHER] == before.rows[OTHER]
    assert saved.last_scanned_block == {1: 123}
    assert queue.read_text() == "{}"


def test_rescan_rejects_rpc_of_another_chain(rescan_database: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A mixed-up RPC URL must not store another chain's vault."""
    monkeypatch.setattr(rescan, "MultiProviderWeb3Factory", lambda _url: lambda: SimpleNamespace(eth=SimpleNamespace(chain_id=8453, block_number=456)))
    rows = VaultDatabase.read(rescan_database).rows
    assert run_lagoon_rescan(LagoonRescanSettings(rescan_database, dry_run=False, output_dir=tmp_path / "report")) is False
    assert VaultDatabase.read(rescan_database).rows == rows
    assert "RPC for chain 1 is connected to chain 8453" in (tmp_path / "report" / "lagoon-rescan.csv").read_text()


def test_rescan_repeats_fresh_cached_answer(rescan_database: Path, answers: dict, tmp_path: Path) -> None:
    """A vault hidden minutes ago must not pass on Lagoon's earlier answer."""
    settings = LagoonRescanSettings(rescan_database, dry_run=False, vault_ids=(CLOSED.as_string_id(),), output_dir=tmp_path / "report")
    assert run_lagoon_rescan(settings) is True
    answers[CLOSED.vault_address] = raw_answer(CLOSED, state="Closed")
    assert run_lagoon_rescan(settings) is True
    assert VaultDatabase.read(rescan_database).rows[CLOSED]["_flags"] == {VaultFlag.deposits_closed, VaultFlag.unlisted}


def test_rescan_refuses_unsafe_or_unknown_input(rescan_database: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject a second file beside production data, a bad switch and a wrong ID."""
    with pytest.raises(ValueError, match="Not stored Lagoon vaults"):
        run_lagoon_rescan(LagoonRescanSettings(rescan_database, vault_ids=(OTHER.as_string_id(),)))
    with pytest.raises(ValueError, match="maybe"):
        LagoonRescanSettings.from_environment({"VAULT_DB_PATH": str(rescan_database), "DRY_RUN": "maybe"})
    monkeypatch.setenv("PIPELINE_DATA_DIR", str(rescan_database.parent))
    copy = rescan_database.with_name("copy.pickle")
    copy.write_bytes(rescan_database.read_bytes())
    with pytest.raises(ValueError, match="own directory"):
        LagoonRescanSettings.from_environment({"VAULT_DB_PATH": str(copy)})


def make_result(row: dict, listing: offchain_metadata.LagoonListing = "hidden", state: str = "open") -> rescan.LagoonRescanResult:
    """Build a checked vault whose stored row may be wrong.

    :param row: Row after the merge.
    :param listing: Lagoon's listing answer.
    :param state: Lagoon's lifecycle state.
    :return: Result to check.
    """
    metadata = {"description": "Lagoon text.", "short_description": None, "state": state}
    snapshot = offchain_metadata.LagoonMetadataSnapshot(metadata, None, "success", datetime.datetime(2027, 1, 1).isoformat(), listing=listing)
    return rescan.LagoonRescanResult(HIDDEN, row, row, snapshot)


@pytest.mark.parametrize(
    ("fields", "state", "failure"),
    [
        ({}, "open", None),
        ({"_flags": {VaultFlag.unlisted, VaultFlag.unofficial}}, "open", "unofficial"),
        ({"_flags": set()}, "open", "unlisted is missing"),
        ({"_flags": {VaultFlag.unlisted, VaultFlag.paused}}, "open", "paused is set"),
        ({"_deposits_open": False}, "closed", "deposits_closed is missing"),
        ({"_flags": {VaultFlag.unlisted, VaultFlag.deposits_closed}}, "closed", "Deposit status is None"),
        ({"_description": "Old text."}, "open", "description differs"),
    ],
)
def test_rescan_check_finds_wrong_row(fields: dict, state: str, failure: str | None) -> None:
    """Each database check reports the row it is meant to catch."""
    row = make_row(HIDDEN, _flags={VaultFlag.unlisted}, _description="Lagoon text.", _lagoon_paused=False) | fields
    failures = check_lagoon_row(make_result(row, state=state))
    assert failures == [] if failure is None else any(failure in text for text in failures)


@pytest.mark.parametrize(
    ("stored", "published", "expected"),
    [
        ("Paused.", "Paused.", []),
        ("Paused.", "Paused.; Broken share price.", ["Added to the note: Broken share price."]),
        ("Paused.", "Broken share price.", ["Note replaced by: Broken share price."]),
        ("Paused.", None, ["Stored note not published"]),
    ],
)
def test_rescan_reports_how_published_note_differs(stored: str, published: str | None, expected: list[str]) -> None:
    """Attribute only the added text to the export."""
    result = make_result(make_row(HIDDEN, _notes=stored))
    check_published_records([result], [{"id": HIDDEN.as_string_id(), "protocol": "Lagoon Finance", "risk": "Low", "flags": [], "notes": published}])
    assert result.published_differences == expected


def test_rescan_reports_reopened_vault_as_changed() -> None:
    """``False`` and a lone reason are values, while missing and empty text match."""
    old = make_row(HIDDEN, _deposits_open=False, _description="", _redemption_closed_reason=REDEMPTION_CLOSED_PAUSED)
    assert rescan.LagoonRescanResult(HIDDEN, old, make_row(HIDDEN)).changed_fields == ["_deposits_open", "_redemption_closed_reason"]


@pytest.mark.parametrize(
    ("fields", "failure"),
    [
        ({"flags": ["abnormal_share_price", "unlisted"], "notes": "Broken share price."}, None),
        ({"risk": "Blacklisted"}, "do not support"),
        ({"flags": []}, "unlisted differs"),
        ({"description": "Old text."}, "description differs"),
    ],
)
def test_rescan_checks_published_record(fields: dict, failure: str | None) -> None:
    """A blacklist needs a manual entry; export-only warnings are expected."""
    result = make_result(make_row(HIDDEN, _flags={VaultFlag.unlisted}, _description="Lagoon text."))
    record = {"id": HIDDEN.as_string_id(), "protocol": "Lagoon Finance", "risk": "Low", "flags": ["unlisted"], "description": "Lagoon text.", "short_description": None} | fields
    assert check_published_records([result], json.loads(json.dumps([record]))) == 1
    assert result.failures == [] if failure is None else any(failure in text for text in result.failures)
    assert result.published_differences == (["Flags: abnormal_share_price", "Note: Broken share price."] if "notes" in fields else [])
