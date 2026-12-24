# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Preserve verified metadata deadlines across classifier cache changes.

Purpose: Record independent metadata provenance for observations
    written by the reviewed legacy scanner.
Scope: Metadata RPC scheduling sidecars. Match the exact legacy classifier,
    a version 7 discovery receipt, and the features of the stored row.
Branch: reduce-json-rpc-calls-web3-ethereum-defi
PR title: feat: reduce vault scanner RPC calls and recover rejected Ethereum batches
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1910
Preserves: Metadata values, check times, retry deadlines, pending work, leads,
    prices, reader state and timestamp caches.
Expected: Add adapter identity and version to matching observations. Leave
    ambiguous observations eligible for the regular metadata refresh.

LLM-generated operational migration requiring human review.
"""

import datetime
import shutil

from atomicwrites import atomic_write

from eth_defi.erc_4626.core import ERC4262VaultDetection
from eth_defi.erc_4626.lead_discovery_state import LEGACY_VAULT_CLASSIFIER_SIGNATURE, create_chain_classifier_signature, get_lead_discovery_state_path, load_lead_discovery_state
from eth_defi.erc_4626.lead_scan_core import get_metadata_adapter_identity
from eth_defi.vault.rpc_scan_state import load_rpc_scan_state, save_rpc_scan_state
from eth_defi.vault_protocols.migration import MigrationContext

#: Schema of the reviewed legacy extraction code. Keep this value fixed.
METADATA_VERSION = 7


def migrate(context: MigrationContext) -> None:
    """Enrich verified scheduling hints while retaining their observation times.

    A discovery pass stamps every metadata observation with the same start
    time and writes its receipt after extraction. Match successful observations
    by source block, then use their exact start time for failed observations
    that have no source block. Pending recovery can also complete after the
    receipt. Never promote observations from an earlier pass on age alone.

    :param context: Guarded migration attempt, including preview and journal.
    :return: None. Preview reports the eligible observations without writing.
    """
    catalogue = context.metadata()
    updated = {}
    for chain_id in sorted(catalogue.last_scanned_block):
        state, _reason = load_lead_discovery_state(get_lead_discovery_state_path(context.data_dir, chain_id))
        if state is None or state.chain_id != chain_id or state.completed_block != catalogue.last_scanned_block[chain_id]:
            continue
        configuration = state.signature_configuration
        if configuration.get("vault_classifier_signature") != LEGACY_VAULT_CLASSIFIER_SIGNATURE or configuration.get("vault_metadata_refresh_version") != METADATA_VERSION:
            continue
        # A host may install this migration several releases later. Only use
        # today's adapter mapping when it still matches the reviewed rules.
        if create_chain_classifier_signature(chain_id) != LEGACY_VAULT_CLASSIFIER_SIGNATURE:
            continue
        path = context.data_dir / f"rpc-metadata-{chain_id}.json"
        entries = load_rpc_scan_state(path)
        # A cached success from a previous scan can have the same classifier
        # but different metadata rules. Only this receipt's block identifies
        # the pass that ran with the reviewed metadata version.
        scan_times = {entry["checked_at"] for entry in entries.values() if entry.get("status") == "ok" and entry.get("classifier_version") == LEGACY_VAULT_CLASSIFIER_SIGNATURE and entry.get("source_block") == state.completed_block}
        changed = 0
        for spec, row in catalogue.rows.items():
            if spec.chain_id != chain_id:
                continue
            entry = entries.get(spec.vault_address.lower())
            detection = row.get("_detection_data")
            if entry is None or "metadata_version" in entry or entry.get("status") not in {"ok", "unavailable"} or not isinstance(detection, ERC4262VaultDetection):
                continue
            if entry.get("classifier_version") != LEGACY_VAULT_CLASSIFIER_SIGNATURE or entry.get("features") != sorted(feature.name for feature in detection.features):
                continue
            if entry["status"] == "ok":
                same_scan = entry.get("source_block") == state.completed_block
            else:
                # Keep the original negative retry deadline. The old scanner
                # recorded no block on a failed metadata read.
                same_scan = entry["checked_at"] in scan_times
            if not same_scan and datetime.datetime.fromisoformat(entry["checked_at"]) < state.completed_at:
                continue
            # A broken classification can produce an empty row without an
            # adapter. Record that explicitly. The scheduler binds these
            # observations to the original classifier like other negatives.
            entry.update(metadata_version=METADATA_VERSION, adapter=get_metadata_adapter_identity(detection.features))
            changed += 1
        if changed:
            updated[str(chain_id)] = changed
            if not context.dry_run:
                # Preserve the original across a partial apply and retry.
                backup = path.with_suffix(".before-144.json")
                if not backup.exists():
                    # Atomically publish the backup before the updated sidecar.
                    with atomic_write(str(backup), mode="wb", overwrite=False) as destination, path.open("rb") as source:
                        shutil.copyfileobj(source, destination)
                context.record_modified_file(backup, backup=True)
                save_rpc_scan_state(path, entries)
                context.record_modified_file(path)
    context.report(changed_rows=sum(updated.values()), chains=updated)
