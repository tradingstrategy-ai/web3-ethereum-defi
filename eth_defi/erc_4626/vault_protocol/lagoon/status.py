"""Lagoon listing, lifecycle and pause status.

Turns what Lagoon and the contract report into our flags, note and status
fields. The adapter, the metadata merge, numbered migration 160 and the manual
rescan share these functions, so all of them reach the same answer.

- Lagoon's app visibility and lifecycle state come from its
  `detail API <https://app.lagoon.finance/api/vault>`__.
- The pause comes from ``paused()`` on the
  `vault contract <https://github.com/hopperlabsxyz/lagoon-v0>`__.

None of these blacklists a Lagoon vault. Only a manual entry in
:py:mod:`eth_defi.vault.flag` does.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass

from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_CLOSED_REASON, LAGOON_CLOSING_REASON, LAGOON_HIDDEN_NOTE, LAGOON_NOT_FOUND_NOTE, LAGOON_PAUSED_NOTE, LAGOON_PROTOCOL_NAME, LAGOON_VERIFIED_OPERATOR_SITES
from eth_defi.erc_4626.vault_protocol.lagoon.offchain_metadata import LagoonListing, LagoonVaultState, is_lagoon_hidden_vault_reviewed
from eth_defi.vault.base import DEPOSIT_CLOSED_PAUSED, REDEMPTION_CLOSED_PAUSED, VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags

logger = logging.getLogger(__name__)

#: Flags this module sets and clears. ``unofficial`` is here only to clear it:
#: older scans added it to every vault missing from Lagoon's catalogue.
LAGOON_AUTOMATIC_FLAGS: frozenset[VaultFlag] = frozenset({VaultFlag.unofficial, VaultFlag.unlisted, VaultFlag.deposits_closed, VaultFlag.paused})


@dataclass(slots=True)
class LagoonStatus:
    """Warnings and availability resolved for one Lagoon vault."""

    #: All flags of the vault, including unrelated ones passed in.
    flags: set[VaultFlag]

    #: Manual note, or the pause and listing warnings. None when there is nothing to warn about.
    note: str | None

    #: False when closing, closed or paused. None otherwise, because an open
    #: contract can still refuse an account.
    deposits_open: bool | None

    #: Why new deposits are refused, or None.
    deposit_closed_reason: str | None

    #: Why withdrawals are refused, or None. A closed vault still pays out.
    redemption_closed_reason: str | None


def is_lagoon_operator_known(chain_id: int, vault_address: HexAddress | str) -> bool:
    """Check whether we have evidence of who runs the vault.

    :param chain_id: EVM chain ID.
    :param vault_address: Vault address in any casing.
    :return: ``True`` for a reviewed hidden vault or a verified operator site.
    """
    return is_lagoon_hidden_vault_reviewed(chain_id, vault_address) or (chain_id, HexAddress(vault_address.lower())) in LAGOON_VERIFIED_OPERATOR_SITES


def resolve_lagoon_status(
    chain_id: int,
    vault_address: HexAddress | str,
    flags: Iterable[VaultFlag | str],
    listing: LagoonListing | None,
    state: LagoonVaultState | None,
    paused: bool | None,
) -> LagoonStatus:
    """Resolve flags, note and status fields from one set of observations.

    An unknown observation (``None``) adds no warning. A caller holding a stored
    row must first fill in what that row knew, see
    :func:`retain_lagoon_observations`.

    :param chain_id: EVM chain ID.
    :param vault_address: Vault address in any casing.
    :param flags: Existing flags. Unrelated ones are kept and the input is not changed.
    :param listing: Whether Lagoon's app shows the vault.
    :param state: Lifecycle state.
    :param paused: Result of ``paused()``.
    :return: Combined status. Flags add up, so a paused, hidden vault has both.
    """
    manual_flags = get_vault_special_flags(vault_address, LAGOON_PROTOCOL_NAME)
    resolved = {VaultFlag(flag) for flag in flags} - (LAGOON_AUTOMATIC_FLAGS - manual_flags)
    warnings = []
    deposit_reason = redemption_reason = None

    if paused:
        resolved.add(VaultFlag.paused)
        warnings.append(LAGOON_PAUSED_NOTE)
        deposit_reason, redemption_reason = DEPOSIT_CLOSED_PAUSED, REDEMPTION_CLOSED_PAUSED

    if state in {"closing", "closed"}:
        resolved.add(VaultFlag.deposits_closed)
        # A closure outlasts a pause, so it is the more useful deposit reason.
        deposit_reason = LAGOON_CLOSED_REASON if state == "closed" else LAGOON_CLOSING_REASON

    if listing in {"hidden", "not_found"} and not is_lagoon_operator_known(chain_id, vault_address):
        resolved.add(VaultFlag.unlisted)
        warnings.append(LAGOON_HIDDEN_NOTE if listing == "hidden" else LAGOON_NOT_FOUND_NOTE)

    return LagoonStatus(
        flags=resolved,
        note=get_notes(vault_address, chain_id=chain_id, protocol_name=LAGOON_PROTOCOL_NAME) or " ".join(warnings) or None,
        deposits_open=False if deposit_reason else None,
        deposit_closed_reason=deposit_reason,
        redemption_closed_reason=redemption_reason,
    )


def recall_lagoon_closure(stored_row: dict) -> LagoonVaultState | None:
    """Recover the closure that a stored row already knew about.

    Used when Lagoon gives no usable state. Rows from before ``_lagoon_state``
    existed show only by their reason that a vault was still closing.

    :param stored_row: Previously stored row.
    :return: ``closing`` or ``closed``, or ``None`` if the row had no closure.
    """
    if VaultFlag.deposits_closed not in {VaultFlag(flag) for flag in stored_row.get("_flags") or ()}:
        return None
    closing = stored_row.get("_lagoon_state") == "closing" or stored_row.get("_deposit_closed_reason") == LAGOON_CLOSING_REASON
    return "closing" if closing else "closed"


def retain_lagoon_observations(spec: VaultSpec, new_row: dict, existing: dict) -> None:
    """Keep stored warnings that a scan could neither confirm nor clear.

    Called by :py:meth:`eth_defi.vault.vaultdb.VaultDatabase.update_leads_and_rows`.
    A failed Lagoon request or ``paused()`` read says nothing about the vault, so
    an outage must not lift a pause, reopen a closed vault or drop the listing
    warning. An old automatic ``unofficial`` flag is not restored.

    :param spec: Chain and address of the row.
    :param new_row: Newly scanned row, updated in place. The caller passes a copy.
    :param existing: Previously stored row.
    """
    listing, state, paused = (new_row.get(key) for key in ("_lagoon_listing", "_lagoon_state", "_lagoon_paused"))
    stored_flags = {VaultFlag(flag) for flag in existing.get("_flags") or ()}
    retained = []

    if listing is None and VaultFlag.unlisted in stored_flags:
        stored_note = existing.get("_notes") or ""
        listing = existing.get("_lagoon_listing") or ("not_found" if LAGOON_NOT_FOUND_NOTE in stored_note else "hidden")
        retained.append("listing")
    if state is None and (closure := recall_lagoon_closure(existing)):
        state = closure
        retained.append("state")
    if paused is None and VaultFlag.paused in stored_flags:
        paused = True
        retained.append("pause")
    if not retained:
        return

    logger.warning("Keeping the stored Lagoon %s for %s, because this scan could not read it", ", ".join(retained), spec)
    status = resolve_lagoon_status(spec.chain_id, spec.vault_address, new_row.get("_flags") or (), listing, state, paused)
    new_row.update(_flags=status.flags, _notes=status.note, _lagoon_listing=listing, _lagoon_state=state, _lagoon_paused=paused)
    if status.deposits_open is False:
        new_row["_deposits_open"] = False
        # Take the reasons from the combined status. Copying the stored ones
        # would bring back a pause that this scan saw lifted. A reason the scan
        # found itself, such as a full cap, still counts. Reasons are read only
        # above the activity threshold, so a small vault's row has none.
        if new_row.get("_deposit_closed_reason") or existing.get("_deposit_closed_reason"):
            new_row["_deposit_closed_reason"] = status.deposit_closed_reason
            new_row["_redemption_closed_reason"] = status.redemption_closed_reason or new_row.get("_redemption_closed_reason")
