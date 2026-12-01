# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Register Shift DeFi Liquid USDC and import its available earlier prices.

Purpose: Add a separate Shift DeFi scanner identity and backfill its onchain settlements.
Scope: Ethereum Liquid USDC and any prerelease Institutional Private catalogue row.
Branch: add-shiftdefi-protocol-scanner
PR title: feat: add onchain settlement pricing for Shift DeFi Liquid USDC
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1836
Preserves: Existing raw price observations, unrelated metadata, reader state and timestamp caches.
Expected: One successful catalogue row and the priced deposit settlements through the indexed head.

The migration reads indexed Ethereum settlement logs and exact cached block
timestamps. Preview isolates the timestamp cache. The numbered runner owns
writer exclusion and backups.

LLM-generated operational migration. Review before applying.
"""

import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.discovery_base import PotentialVaultMatch
from eth_defi.erc_4626.vault_protocol.shift_defi.constants import SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_DEPLOYED_AT, SHIFT_DEFI_DEPLOYMENT_BLOCK, SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK, SHIFT_DEFI_PRIVATE_ADDRESS, SHIFT_DEFI_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.shift_defi.historical import ShiftDeFiHistoricalReader
from eth_defi.erc_4626.vault_protocol.shift_defi.vault import ShiftDeFiVault
from eth_defi.event_reader.timestamp_cache import DEFAULT_TIMESTAMP_CACHE_FOLDER
from eth_defi.hypersync.hypersync_timestamp import get_hypersync_block_height_with_retries
from eth_defi.hypersync.utils import configure_hypersync_from_env
from eth_defi.provider.broken_provider import get_almost_latest_block_number
from eth_defi.vault.base import VaultHistoricalRead, VaultSpec
from eth_defi.vault.publication_state import NATIVE_REVISIONS_KEY
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.price_backfill import PRICE_FILE_NAME, publish_staged_price_backfill, read_backfill_block_limit
from eth_defi.vault_protocols.repairs.vault_onboarding import VaultOnboardingTarget, build_vault_row, create_chain_web3

#: Only this reviewed public vault is eligible for the migration.
TARGET = VaultOnboardingTarget(SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_VAULT_ADDRESS, SHIFT_DEFI_DEPLOYMENT_BLOCK, SHIFT_DEFI_DEPLOYED_AT, "Shift DeFi")

#: Draft catalogues may contain the actual account or the original mistyped key.
_DRAFT_PRIVATE_SPECS = (
    VaultSpec(SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_PRIVATE_ADDRESS),
    VaultSpec(SHIFT_DEFI_CHAIN_ID, "0x8fcc3aacb16dc821b7e4a2841b2db3a9c999b4c"),
)


def migrate(context: MigrationContext) -> None:  # noqa: PLR0914 - Coordinate staging and publication.
    """Stage a scanner metadata row and import the available missing history.

    Existing blocks win on retry, including when a previous run published
    prices just before failing to record its metadata update.

    :param context: Numbered runner context owning preview and persistence.
    :raises ValueError: If the vault or settlement history cannot be verified.
    """
    limit = read_backfill_block_limit(dry_run=context.dry_run)
    path = context.data_dir / PRICE_FILE_NAME
    existing = pq.read_table(path) if path.exists() else VaultHistoricalRead.to_pyarrow_schema().empty_table()
    native_revisions = (existing.schema.metadata or {}).get(NATIVE_REVISIONS_KEY)
    existing = VaultHistoricalRead.migrate_parquet_schema(existing)
    if native_revisions is not None:
        # Native rows are preserved, so their incremental merge receipts still apply.
        existing = existing.replace_schema_metadata((existing.schema.metadata or {}) | {NATIVE_REVISIONS_KEY: native_revisions})

    spec = TARGET.as_spec()
    web3 = create_chain_web3(spec.chain_id)
    head = get_almost_latest_block_number(web3)
    client = configure_hypersync_from_env(spec.chain_id).hypersync_client
    if client is None:
        msg = "Shift DeFi backfill requires Ethereum Hypersync"
        raise ValueError(msg)
    indexed_end = min(head, get_hypersync_block_height_with_retries(client) + 1)

    database = context.metadata()
    previous = database.rows.get(spec, {})
    row = build_vault_row(web3, TARGET, head)
    if row.get("Protocol") != TARGET.expected_protocol or row.get("_rpc_failure_category") or row.get("Denomination") != "USDC" or row.get("NAV") is None:
        raise ValueError(f"Could not read the reviewed {TARGET.expected_protocol} vault at block {head}")

    lead = database.leads.get(spec)
    if lead is None:
        old_detection = previous.get("_detection_data")
        lead = PotentialVaultMatch(
            chain=spec.chain_id,
            address=spec.vault_address,
            first_seen_at_block=TARGET.first_seen_at_block,
            first_seen_at=TARGET.first_seen_at,
            deposit_count=getattr(old_detection, "deposit_count", 0),
            withdrawal_count=getattr(old_detection, "redeem_count", 0),
            configuration_count=getattr(old_detection, "configuration_count", 0),
        )
    # Keep any activity already discovered independently of this migration.
    row["_detection_data"] = replace(
        row["_detection_data"],
        deposit_count=lead.deposit_count,
        redeem_count=lead.withdrawal_count,
        configuration_count=getattr(lead, "configuration_count", 0),
    )
    row["protocol_slug"] = "shift-defi"

    saved = existing.filter((pc.field("chain") == spec.chain_id) & (pc.field("address") == spec.vault_address))
    saved_blocks = set(saved["block_number"].to_pylist())
    # Existing rows may be sparse. Continue through the indexed head so an
    # earlier saved price cannot hide later gaps before the scanner takes over.
    end = indexed_end
    if limit is not None:
        end = min(end, SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK + limit)

    vault = ShiftDeFiVault(web3, spec)
    now = native_datetime_utc_now()
    additions = []
    if SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK < end:
        with TemporaryDirectory(prefix="shift-defi-history-", dir=context.data_dir) as directory:
            scratch = Path(directory)
            # A preview fills only its bounded window in scratch. Copying the
            # shared dense Ethereum database would consume production disk space.
            cache_path = scratch / "block-timestamp" if context.dry_run else Path(os.environ.get("TIMESTAMP_CACHE", DEFAULT_TIMESTAMP_CACHE_FOLDER)).expanduser()
            reader = ShiftDeFiHistoricalReader(vault, client=client, cache_path=cache_path)
            observations = reader.fetch_contextual_historical_reads(SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK, end, step=1)
            additions = [observation.export() | {"written_at": now} for observation in observations if observation.block_number not in saved_blocks]
            if additions:
                staged = scratch / path.name
                table = pa.Table.from_pylist(additions, schema=existing.schema)
                VaultHistoricalRead.write_uncleaned_arrow_table(pa.concat_tables([existing, table]), staged)
                if not context.dry_run:
                    publish_staged_price_backfill(context, path, staged)

    removed_private = [draft for draft in _DRAFT_PRIVATE_SPECS if database.rows.get(draft, {}).get("Protocol") == TARGET.expected_protocol]
    for draft in removed_private:
        del database.rows[draft]
        database.leads.pop(draft, None)

    database.leads[spec] = lead
    database.rows[spec] = previous | row
    context.report(
        vault=spec.as_string_id(),
        first_priced_settlement_block=SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK,
        exclusive_end_block=end,
        imported_rows=len(additions),
        removed_draft_private_rows=len(removed_private),
        backfill_block_limit=limit,
        prices_published=bool(additions) and not context.dry_run,
    )
    context.commit_metadata()
