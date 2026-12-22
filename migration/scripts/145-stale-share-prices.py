# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Refresh the reviewed Ember Third Eye and Mantle Index Four warnings.

Purpose: Exclude two stale valuations from investable rankings.
Scope: Only _flags and _notes for Ethereum eTHIRD and Mantle MI4.
Branch: notes/ember-third-eye-and-vault-pricing
PR title: notes: blacklist stale Ember Third Eye and MI4 prices and correct mWIN returns
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1911
Preserves: Other flags, metadata, raw prices, leads, reader state and timestamp caches.
Expected: Two reviewed deployments and at most four changed fields. Safe to retry.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags
from eth_defi.vault_protocols.migration import MigrationContext

#: Fixed inventory from docs/protocol-research/stale-share-prices-2026-12-22.md.
TARGETS = (
    (VaultSpec(1, "0xf3190a3ecc109f88e7947b849b281918c798a0c4"), "Ember"),
    (VaultSpec(5000, "0x671642ac281c760e34251d51bc9eef27026f3b7a"), "Securitize"),
)


def migrate(context: MigrationContext) -> None:
    """Persist the reviewed warnings while retaining independent scanner flags.

    Validate both deployments before staging changes. The runner owns the
    metadata backup and only writes the staged rows on apply.

    :param context: Guarded migration attempt and shared metadata database.
    :raises ValueError: If a reviewed deployment or warning is missing.
    """
    rows = context.metadata().rows
    changes = {}
    for spec, protocol in TARGETS:
        row = rows.get(spec)
        if row is None or row.get("Protocol") != protocol:
            raise ValueError(f"Expected a {protocol} vault row for {spec}")
        flags = get_vault_special_flags(spec.vault_address, protocol)
        notes = get_notes(spec.vault_address, chain_id=spec.chain_id, protocol_name=protocol, include_defaults=False)
        if VaultFlag.stale_share_price not in flags or not notes:
            raise ValueError(f"Expected a stale share price flag and note for {spec}")

        updates = {"_flags": set(row.get("_flags") or ()) | flags, "_notes": notes}
        changed = {key: value for key, value in updates.items() if row.get(key) != value}
        if changed:
            changes[spec] = changed

    for spec, fields in changes.items():
        rows[spec].update(fields)
    context.report(inspected_rows=len(TARGETS), changed_rows=len(changes), updated_fields=sum(map(len, changes.values())))
    context.commit_metadata()
