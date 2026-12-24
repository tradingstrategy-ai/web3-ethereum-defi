# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Refresh ABRC and ASY after checking the underlying Silo withdrawal limits.

Purpose: Persist the manual illiquidity flags and public withdrawal notes.
Scope: Only _flags and _notes on ABRC on Sonic and ASY on Avalanche.
Branch: reproduce-non-newsletter-vault-charts-pr-comment
PR title: feat: chart vault curators with at least $10,000 in stablecoin TVL and reproduce market charts
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1902
Preserves: Independent flags, other vaults, price history and reader state.
Expected: Up to four changed fields in two rows. Safe to retry.

LLM-generated operational migration. Changes require human review.
"""

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag, get_notes, get_vault_special_flags
from eth_defi.vault_protocols.migration import MigrationContext

#: Reviewed deployments and their scanner protocol labels.
TARGETS = {
    VaultSpec(146, "0x94e84f3a18a9f318a2915058d4f49c3565bc935e"): "Euler",
    VaultSpec(43114, "0xddee006f6f0b2eab40531b82be9e5c7cf7ec4ca9"): "Euler",
}


def migrate(context: MigrationContext) -> None:
    """Stage the two Euler Earn warnings.

    Validate all targets before editing shared metadata. Preserve unrelated
    flags and let the runner own backups, preview staging and persistence.

    :param context: Guarded migration attempt and shared metadata database.
    :raises ValueError: If a reviewed target or its manual warning is missing.
    """
    database = context.metadata()
    changes = {}
    for spec, protocol in TARGETS.items():
        row = database.rows.get(spec)
        if row is None or row.get("Protocol") != protocol:
            raise ValueError(f"Expected protocol {protocol} for {spec}, found {row.get('Protocol') if row else 'missing row'}")
        flags = get_vault_special_flags(spec.vault_address, protocol)
        notes = get_notes(spec.vault_address, chain_id=spec.chain_id, protocol_name=protocol, include_defaults=False)
        if VaultFlag.illiquid not in flags or not notes:
            raise ValueError(f"Expected a manual illiquidity flag and note for {spec}")
        updates = {"_flags": set(row.get("_flags") or ()) | flags, "_notes": notes}
        changes[spec] = {key: value for key, value in updates.items() if row.get(key) != value}

    for spec, fields in changes.items():
        database.rows[spec].update(fields)
    context.report(inspected_rows=len(TARGETS), changed_rows=sum(bool(fields) for fields in changes.values()), updated_fields=sum(map(len, changes.values())))
    context.commit_metadata()
