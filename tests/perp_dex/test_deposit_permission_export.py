"""Perp DEX native vault deposit-permission export metadata."""

import datetime
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from eth_defi.apex.vault_data_export import create_apex_vault_row
from eth_defi.grvt.vault_data_export import create_grvt_vault_row
from eth_defi.hibachi.vault_data_export import create_hibachi_vault_row
from eth_defi.hyperliquid.vault_data_export import LEADER_FRACTION_DEPOSIT_WARNING, create_hyperliquid_vault_row, normalise_hyperliquid_deposit_permissions
from eth_defi.hyperliquid.vault_data_export import merge_into_vault_database as merge_hyperliquid_vault_database
from eth_defi.lighter.vault_data_export import create_lighter_pool_row
from eth_defi.perp_dex.vault import PERP_VAULT_PUBLIC_DEPOSITS_CLOSED_NOTE, classify_perp_vault_deposit_access
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositPermission
from eth_defi.vault.vaultdb import VaultDatabase, VaultRow

PerpVaultRowFactory = Callable[[], tuple[VaultSpec, VaultRow]]
FIRST_SEEN = datetime.datetime.fromisoformat("2026-01-01T00:00:00")
LEGACY_HYPERLIQUID_VAULT_COUNT = 2


@pytest.mark.parametrize(
    "create_row",
    (
        lambda: create_hyperliquid_vault_row(
            vault_address="0x1111111111111111111111111111111111111111",
            name="Hyperliquid test vault",
            description="Public Hyperliquid native vault.",
            tvl=1_000_000.0,
            create_time=FIRST_SEEN,
            is_closed=False,
            allow_deposits=True,
        ),
        lambda: create_hyperliquid_vault_row(
            vault_address="0x2222222222222222222222222222222222222222",
            name="Hyperliquid protocol vault",
            description="Public HLP parent vault.",
            tvl=1_000_000.0,
            create_time=FIRST_SEEN,
            is_closed=False,
            allow_deposits=False,
            relationship_type="parent",
        ),
        lambda: create_lighter_pool_row(
            account_index=1,
            name="Lighter test pool",
            description="Public Lighter pool.",
            tvl=1_000_000.0,
            created_at=FIRST_SEEN,
            status=0,
        ),
        lambda: create_grvt_vault_row(
            vault_id="VLT:test",
            chain_vault_id=1,
            name="GRVT test vault",
            description="Public GRVT strategy vault.",
            tvl=1_000_000.0,
            discoverable=True,
            status="active",
        ),
        lambda: create_apex_vault_row(
            vault_id="1",
            name="ApeX test vault",
            description="Public ApeX vault.",
            tvl=1_000_000.0,
            share_count=1_000.0,
            created_at=FIRST_SEEN,
            first_seen=FIRST_SEEN,
            status="VAULT_IN_PROCESS",
        ),
    ),
)
def test_native_perp_dex_rows_export_permissionless_deposit_policy(create_row: PerpVaultRowFactory) -> None:
    """Publicly open native perp DEX rows export as permissionless.

    :param create_row:
        Protocol-specific public vault row factory supplied by pytest.
    """
    _spec, row = create_row()

    assert row["_deposit_permission"] == VaultDepositPermission.permissionless.value
    assert row.get("_whitelist_notes") is None


@pytest.mark.parametrize(
    "create_row",
    (
        lambda: create_hyperliquid_vault_row(
            vault_address="0x1111111111111111111111111111111111111111",
            name="Closed Hyperliquid vault",
            description=None,
            tvl=1_000_000.0,
            create_time=FIRST_SEEN,
            is_closed=True,
        ),
        lambda: create_hyperliquid_vault_row(
            vault_address="0x2222222222222222222222222222222222222222",
            name="Deposit-disabled Hyperliquid vault",
            description=None,
            tvl=1_000_000.0,
            create_time=FIRST_SEEN,
            allow_deposits=False,
        ),
        lambda: create_lighter_pool_row(
            account_index=2,
            name="Inactive Lighter pool",
            description=None,
            tvl=1_000_000.0,
            created_at=FIRST_SEEN,
            status=1,
        ),
        lambda: create_grvt_vault_row(
            vault_id="VLT:closed",
            chain_vault_id=2,
            name="Closed GRVT vault",
            description=None,
            tvl=1_000_000.0,
            discoverable=False,
            status="active",
        ),
        lambda: create_apex_vault_row(
            vault_id="2",
            name="Finished ApeX vault",
            description=None,
            tvl=1_000_000.0,
            share_count=1_000.0,
            created_at=FIRST_SEEN,
            first_seen=FIRST_SEEN,
            status="VAULT_FINISHED",
        ),
    ),
)
def test_closed_native_perp_dex_rows_export_whitelisted_deposit_policy(create_row: PerpVaultRowFactory) -> None:
    """Vaults not open to public deposits export as whitelisted.

    :param create_row:
        Protocol-specific closed vault row factory supplied by pytest.
    """
    _spec, row = create_row()

    assert row["_deposit_permission"] == VaultDepositPermission.whitelisted.value
    assert PERP_VAULT_PUBLIC_DEPOSITS_CLOSED_NOTE in row["_whitelist_notes"]


def test_grvt_missing_public_status_exports_unknown() -> None:
    """Legacy GRVT rows without access metadata do not claim public access.

    Both source fields are omitted to verify that the exporter preserves an
    inconclusive access state.
    """
    _spec, row = create_grvt_vault_row(
        vault_id="VLT:legacy",
        chain_vault_id=3,
        name="Legacy GRVT vault",
        description=None,
        tvl=1_000_000.0,
    )

    assert row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert row["_deposit_closed_reason"] is None
    assert row["_whitelist_notes"] is None


def test_grvt_unrecognised_status_exports_unknown() -> None:
    """A future GRVT lifecycle state does not imply closed public access.

    The GraphQL status field has no repository-maintained exhaustive enum, so
    only the explicitly mapped active state may establish open access.
    """
    _spec, row = create_grvt_vault_row(
        vault_id="VLT:future",
        chain_vault_id=4,
        name="Future GRVT vault",
        description=None,
        tvl=1_000_000.0,
        discoverable=True,
        status="future_status",
    )

    assert row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert row["_deposit_closed_reason"] is None
    assert row["_whitelist_notes"] is None


def test_lighter_missing_public_status_exports_unknown() -> None:
    """Missing Lighter status does not inherit the historical active default.

    A partial source row cannot establish whether the public pool is active.
    """
    _spec, row = create_lighter_pool_row(
        account_index=3,
        name="Legacy Lighter pool",
        description=None,
        tvl=1_000_000.0,
        created_at=FIRST_SEEN,
    )

    assert row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert row["_deposit_closed_reason"] is None


def test_lighter_unrecognised_public_status_exports_unknown() -> None:
    """A future Lighter status does not imply closed public access.

    The public schema does not define an exhaustive status enum, so an
    unfamiliar integer must be mapped explicitly before affecting exports.
    """
    _spec, row = create_lighter_pool_row(
        account_index=4,
        name="Future Lighter pool",
        description=None,
        tvl=1_000_000.0,
        created_at=FIRST_SEEN,
        status=99,
    )

    assert row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert row["_deposit_closed_reason"] is None
    assert row["_whitelist_notes"] is None


def test_hibachi_without_public_deposit_status_exports_unknown() -> None:
    """Hibachi does not expose a source field proving public deposit access.

    Public metadata discovery alone is insufficient evidence for either
    permissionless or qualified closed-public access.
    """
    _spec, row = create_hibachi_vault_row(
        vault_id=1,
        symbol="HBT",
        name="Hibachi test vault",
        description=None,
        tvl=1_000_000.0,
    )

    assert row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert row["_whitelist_notes"] is None


def test_hyperliquid_missing_public_status_exports_unknown() -> None:
    """Missing Hyperliquid source flags do not imply public availability.

    Both canonical API flags are absent, so the row has no closure reason and
    exports ``unknown`` rather than inventing open permission.
    """
    _spec, row = create_hyperliquid_vault_row(
        vault_address="0x6666666666666666666666666666666666666666",
        name="Legacy Hyperliquid vault",
        description=None,
        tvl=1_000_000.0,
        create_time=FIRST_SEEN,
        is_closed=None,
        allow_deposits=None,
    )

    assert row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert row["_deposit_closed_reason"] is None
    assert row["_hyperliquid_deposits_open"] is None
    assert row["_whitelist_notes"] is None


def test_hyperliquid_merge_keeps_missing_deposit_metadata_unknown(tmp_path: Path) -> None:
    """Missing source flags and TVL stay unknown at the metadata merge boundary.

    :param tmp_path:
        Temporary location for the merged metadata pickle.
    """
    metrics_db = SimpleNamespace(
        get_all_vault_metadata=lambda: pd.DataFrame(
            [
                {
                    "vault_address": "0x7777777777777777777777777777777777777777",
                    "name": "Incomplete Hyperliquid vault",
                    "description": None,
                    "tvl": float("nan"),
                    "create_time": FIRST_SEEN,
                    "follower_count": None,
                    "is_closed": float("nan"),
                    "allow_deposits": float("nan"),
                    "relationship_type": "normal",
                }
            ]
        ),
        get_latest_leader_fractions=lambda: {},
    )

    vault_db = merge_hyperliquid_vault_database(metrics_db, tmp_path / "vaults.pickle")
    row = next(iter(vault_db.rows.values()))

    assert row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert row["_deposit_closed_reason"] is None
    assert row["_hyperliquid_deposits_open"] is None
    assert row["NAV"] == 0
    assert row["_minimum_deposit"] is None


def test_unknown_apex_status_exports_unknown() -> None:
    """Unrecognised ApeX lifecycle states do not invent deposit availability.

    Future source values require an explicit mapping before they affect the
    shared permission export.
    """
    _spec, row = create_apex_vault_row(
        vault_id="3",
        name="Unknown ApeX vault",
        description=None,
        tvl=1_000_000.0,
        share_count=1_000.0,
        created_at=FIRST_SEEN,
        first_seen=FIRST_SEEN,
        status="VAULT_FUTURE_STATUS",
    )

    assert row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert row["_whitelist_notes"] is None


def test_closed_perp_vault_access_requires_qualification() -> None:
    """The compatibility whitelist value cannot omit its semantic caveat.

    Every closed-public mapping must explain both its source reason and why the
    shared ``whitelisted`` value does not prove an account allow-list.
    """
    with pytest.raises(ValueError, match="closed_reason is required"):
        classify_perp_vault_deposit_access(public_deposits_open=False)

    access = classify_perp_vault_deposit_access(public_deposits_open=False, closed_reason="Deposits paused")

    assert access.permission is VaultDepositPermission.whitelisted
    assert PERP_VAULT_PUBLIC_DEPOSITS_CLOSED_NOTE in access.whitelist_notes


def test_legacy_hyperliquid_rows_migrate_from_last_observed_deposit_state() -> None:
    """Retained Hyperliquid rows use only source-backed permission evidence.

    The normaliser repairs rows omitted from a later source scan and remains
    idempotent after the first correction.
    """
    open_spec, open_row = create_hyperliquid_vault_row(
        vault_address="0x3333333333333333333333333333333333333333",
        name="Legacy open vault",
        description=None,
        tvl=1_000_000.0,
        create_time=FIRST_SEEN,
    )
    closed_spec, closed_row = create_hyperliquid_vault_row(
        vault_address="0x4444444444444444444444444444444444444444",
        name="Legacy closed vault",
        description=None,
        tvl=1_000_000.0,
        create_time=FIRST_SEEN,
        is_closed=True,
    )
    open_row.pop("_deposit_permission")
    open_row.pop("_hyperliquid_deposits_open")
    closed_row.pop("_deposit_permission")
    closed_row.pop("_hyperliquid_deposits_open")
    vault_db = VaultDatabase()
    vault_db.rows[open_spec] = open_row
    vault_db.rows[closed_spec] = closed_row

    changed = normalise_hyperliquid_deposit_permissions(vault_db)

    assert changed == LEGACY_HYPERLIQUID_VAULT_COUNT
    assert open_row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert closed_row["_deposit_permission"] == VaultDepositPermission.whitelisted.value
    assert PERP_VAULT_PUBLIC_DEPOSITS_CLOSED_NOTE in closed_row["_whitelist_notes"]
    assert normalise_hyperliquid_deposit_permissions(vault_db) == 0


@pytest.mark.parametrize("legacy_warning", [False, True])
def test_hyperliquid_open_row_stays_permissionless_after_normalisation(legacy_warning: bool) -> None:
    """A source-open metadata row must not become unknown on the merge pass.

    1. Build an open row, optionally reverting it to the old low-share warning.
    2. Run the same normaliser used by the production metadata merge.
    3. Verify the persisted source marker keeps permissionless classification.
    """
    # 1. Low share concerns amount policy, not API deposit permission.
    spec, row = create_hyperliquid_vault_row(
        vault_address="0x8888888888888888888888888888888888888888",
        name="Open low-share vault",
        description=None,
        tvl=1_000_000.0,
        create_time=FIRST_SEEN,
        is_closed=False,
        allow_deposits=True,
        leader_fraction=0.05,
    )
    vault_db = VaultDatabase()
    vault_db.rows[spec] = row
    if legacy_warning:
        row.pop("_hyperliquid_deposits_open")
        row["_deposit_closed_reason"] = LEADER_FRACTION_DEPOSIT_WARNING

    # 2. This pass follows every scanner metadata merge.
    assert normalise_hyperliquid_deposit_permissions(vault_db) == int(legacy_warning)

    # 3. The same row can be reloaded and normalised without losing evidence.
    assert row["_hyperliquid_deposits_open"] is True
    assert row["_deposit_closed_reason"] is None
    assert row["_deposit_permission"] == VaultDepositPermission.permissionless.value
    assert normalise_hyperliquid_deposit_permissions(vault_db) == 0


def test_legacy_hyperliquid_unknown_reason_does_not_claim_public_access() -> None:
    """Future retained closure reasons remain unknown until classified.

    An unrecognised persisted reason cannot be treated as either open or a
    source-proven closed-public state.
    """
    spec, row = create_hyperliquid_vault_row(
        vault_address="0x5555555555555555555555555555555555555555",
        name="Future state vault",
        description=None,
        tvl=1_000_000.0,
        create_time=FIRST_SEEN,
    )
    row["_deposit_closed_reason"] = "Future source status"
    row.pop("_hyperliquid_deposits_open")
    row["_deposit_permission"] = VaultDepositPermission.permissionless.value
    vault_db = VaultDatabase()
    vault_db.rows[spec] = row

    assert normalise_hyperliquid_deposit_permissions(vault_db) == 1
    assert row["_deposit_permission"] == VaultDepositPermission.unknown.value
    assert row["_whitelist_notes"] is None
