"""Repair stored Lagoon listing and status fields from the live API.

Shared by the numbered Lagoon migrations. Reads are paced and complete: one
unanswered vault stops the migration before anything is committed, because a
successful migration never runs again and a partial one would leave old
blacklists in place.
"""

import logging
import time
from collections.abc import Iterable, Iterator
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from tqdm_loggable.auto import tqdm

from eth_defi.erc_4626.scan import ACTIVITY_STATUS_MIN_NAV
from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_HIDDEN_NOTE, LAGOON_NOT_FOUND_NOTE, LAGOON_PAUSED_NOTE, LAGOON_PROTOCOL_NAME
from eth_defi.erc_4626.vault_protocol.lagoon.offchain_metadata import DEFINITE_OUTCOMES, PRIVATE_LAGOON_VAULT_NOTE, LagoonMetadataSnapshot, fetch_lagoon_metadata_snapshot
from eth_defi.erc_4626.vault_protocol.lagoon.status import recall_lagoon_closure, resolve_lagoon_status
from eth_defi.vault.base import VaultSpec, flatten_vault_text
from eth_defi.vault.flag import MISSING_IN_PROTOCOL_FRONTEND, UNCONFIRMED_PROTOCOL_LISTING, VaultFlag, get_vault_special_flags
from eth_defi.vault.vaultdb import VaultRow

logger = logging.getLogger(__name__)

#: Requests per vault before the migration gives up.
MAX_ATTEMPTS = 3

#: Smallest gap between requests, in seconds.
REQUEST_INTERVAL = 1.0

#: Notes that an adapter generated, in this or an earlier release. Anything else
#: in a stored row was written by a person and is kept.
GENERATED_NOTES = frozenset(
    {
        MISSING_IN_PROTOCOL_FRONTEND,
        UNCONFIRMED_PROTOCOL_LISTING,
        PRIVATE_LAGOON_VAULT_NOTE,
        LAGOON_PAUSED_NOTE,
        LAGOON_HIDDEN_NOTE,
        LAGOON_NOT_FOUND_NOTE,
        f"{LAGOON_PAUSED_NOTE} {LAGOON_HIDDEN_NOTE}",
        f"{LAGOON_PAUSED_NOTE} {LAGOON_NOT_FOUND_NOTE}",
    }
)


def fetch_lagoon_answers(specs: Iterable[VaultSpec]) -> Iterator[tuple[VaultSpec, LagoonMetadataSnapshot]]:
    """Ask Lagoon about each vault, one request per second.

    Uses a temporary cache, so neither preview nor apply changes the scanner's.

    :param specs: Vaults to look up.
    :return: Each vault with its definite answer. "Not found" is an answer. A
        found vault always comes with its visibility and lifecycle state.
    :raises RuntimeError: If Lagoon gives no answer for a vault after
        :data:`MAX_ATTEMPTS`, asks for a wait of more than one minute, or leaves
        out the visibility or state. Without them the migration would remove the
        old blacklist and not add the warning that replaces it.
    """
    previous_request = 0.0
    with TemporaryDirectory(prefix="lagoon-status-migration-") as temporary:
        for spec in tqdm(list(specs), desc="Checking Lagoon status"):
            time.sleep(max(0.0, previous_request + REQUEST_INTERVAL - time.monotonic()))
            previous_request = time.monotonic()
            snapshot = fetch_lagoon_metadata_snapshot(spec.chain_id, spec.vault_address, cache_path=Path(temporary), refresh_listing=False, attempts=MAX_ATTEMPTS)
            if snapshot.outcome not in DEFINITE_OUTCOMES:
                raise RuntimeError(f"Lagoon gave no answer for {spec.as_string_id()}; nothing was changed. Earliest new preview {snapshot.retry_at} UTC")
            if snapshot.outcome == "success" and (snapshot.resolve_listing() is None or snapshot.resolve_state() is None):
                raise RuntimeError(f"Lagoon's answer for {spec.as_string_id()} has no usable visibility or state; nothing was changed")
            yield spec, snapshot


def resolve_lagoon_status_updates(spec: VaultSpec, row: VaultRow, snapshot: LagoonMetadataSnapshot) -> dict[str, object]:
    """Work out which status fields of a stored row are wrong.

    The stored ``paused`` flag stands in for ``paused()``, which this makes no
    RPC request for. The next metadata scan reads it again.

    :param spec: Chain and address of the row.
    :param row: Stored row. Not changed.
    :param snapshot: Definite Lagoon answer.
    :return: Changed fields only, from ``_flags``, ``_notes``,
        ``_deposits_open``, ``_deposit_closed_reason`` and
        ``_redemption_closed_reason``.
    """
    old_flags = {VaultFlag(flag) for flag in row.get("_flags") or ()}
    # A vault that Lagoon no longer knows has no state, which does not reopen it.
    state = snapshot.resolve_state() or recall_lagoon_closure(row)
    # A manual flag added since the last scan is not in the stored row yet.
    manual_flags = get_vault_special_flags(spec.vault_address, LAGOON_PROTOCOL_NAME)
    status = resolve_lagoon_status(spec.chain_id, spec.vault_address, old_flags | manual_flags, snapshot.resolve_listing(), state, VaultFlag.paused in old_flags)
    fields: dict[str, object] = {}
    if status.flags != old_flags:
        fields["_flags"] = status.flags

    old_note = row.get("_notes") or None
    repeats_description = old_note is not None and flatten_vault_text(old_note) in {flatten_vault_text(row.get(field)) for field in ("_description", "_short_description")}
    if old_note is None or old_note in GENERATED_NOTES or repeats_description:
        fields["_notes"] = status.note

    if status.deposits_open is False:
        fields["_deposits_open"] = False
        nav = row.get("NAV")
        # The scanner reads reasons only above this size.
        if nav is not None and Decimal(nav) > ACTIVITY_STATUS_MIN_NAV:
            fields["_deposit_closed_reason"] = status.deposit_closed_reason
            fields["_redemption_closed_reason"] = status.redemption_closed_reason
    elif row.get("_deposits_open") is False:
        fields.update(_deposits_open=None, _deposit_closed_reason=None, _redemption_closed_reason=None)
    return {key: value for key, value in fields.items() if row.get(key) != value}
