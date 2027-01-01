# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Replace automatic Lagoon blacklists with listing and status warnings.

Purpose: Lagoon vaults that a curator hid, or that closed, were stored as
    ``unofficial``, which blacklists them. Store ``unlisted`` and
    ``deposits_closed`` instead, and the matching notes and deposit status.
Scope: Every stored Lagoon Finance row. Only _flags, _notes, _deposits_open,
    _deposit_closed_reason and _redemption_closed_reason.
Branch: fix/lagoon-listing-status
PR title: fix: stop blacklisting hidden, closed and paused Lagoon vaults
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pulls?q=head%3Afix%2Flagoon-listing-status
Preserves: Manual flags, custom notes, pauses, descriptions, curators, prices,
    leads, reader state, timestamp caches and every other protocol.
Expected: About 714 rows inspected, 635 automatic unofficial flags removed.

LLM-generated operational migration. Changes require human review.

Reads Lagoon's public API at one request per second, so a preview or apply takes
about 12 minutes. A missing or incomplete answer aborts before the commit.
Applying it again to its own output changes nothing.

Before restarting the scanner, export once with every Lagoon vault recalculated:

    docker compose run --rm --no-deps -e FORCE_EXPORT_PROTOCOLS=lagoon-finance --entrypoint python vault-scanner-oneshot scripts/erc-4626/vault-analysis-json.py
"""

from collections import Counter

from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_PROTOCOL_NAMES
from eth_defi.vault.flag import VaultFlag
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.lagoon import fetch_lagoon_answers, resolve_lagoon_status_updates


def migrate(context: MigrationContext) -> None:
    """Check every vault before staging any change.

    :param context: Runner-owned staged database, report and atomic commit.
    :return: None after a complete preview or apply.
    :raises RuntimeError: If Lagoon leaves a vault unanswered.
    """
    database = context.metadata()
    rows = {spec: row for spec, row in database.rows.items() if row.get("Protocol") in LAGOON_PROTOCOL_NAMES}
    updates = {}
    answers: Counter[str] = Counter()
    for spec, snapshot in fetch_lagoon_answers(rows):
        answers[f"listing_{snapshot.resolve_listing() or 'unknown'}"] += 1
        answers[f"state_{snapshot.resolve_state() or 'unknown'}"] += 1
        updates[spec] = resolve_lagoon_status_updates(spec, rows[spec], snapshot)

    removed = sum(VaultFlag.unofficial in (rows[spec].get("_flags") or ()) and VaultFlag.unofficial not in fields["_flags"] for spec, fields in updates.items() if "_flags" in fields)
    for spec, fields in updates.items():
        database.rows[spec].update(fields)
    context.report(inspected_rows=len(rows), lagoon_answers=dict(answers), unofficial_removed=removed, updated_fields=sum(len(fields) for fields in updates.values()))
    context.commit_metadata()
