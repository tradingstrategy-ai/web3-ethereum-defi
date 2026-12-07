# ruff: noqa: N999
"""Refresh the published admission note for reviewed Shift vaults.

Purpose: Describe the allow-list requirements for both deposit and withdrawal requests.
Scope: Only _whitelist_notes for the three reviewed Shift vaults on Base and Arbitrum.
Branch: plan-deposit-manager-gas-estimate-vault-notebooks-35
PR title: feat: support Shift deposit manager and vault gas estimates
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1877
Preserves: Permissions, capability, other metadata, prices, leads and reader state.
Expected: Update at most three rows without RPC calls. Missing vaults are reported.

LLM-generated operational migration. Changes require human review.
Run after merge with the scanner stopped using the vault migration runner.
"""

from eth_defi.erc_4626.vault_protocol.shift.vault import ShiftVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault_protocols.migration import MigrationContext

TARGETS = (
    VaultSpec(8453, "0x4ce3ec1b7b4ffb33a0b70c64a0560a3f341aa2e1"),
    VaultSpec(8453, "0xaf69bf9ea9e0166498c0502af5b5945980ed1e0e"),
    VaultSpec(42161, "0x956bdd9c18b786b082fd50c52722d254f0cb6964"),
)


def migrate(context: MigrationContext) -> None:
    """Stage the maintained note for each reviewed deployment present in the database.

    :param context: Guarded migration attempt and shared staged metadata.
    """
    database = context.metadata()
    updated = 0
    missing_specs = []
    for spec in TARGETS:
        row = database.rows.get(spec)
        if row is None:
            missing_specs.append(spec.as_string_id())
        elif row.get("_whitelist_notes") != ShiftVault.whitelist_notes:
            row["_whitelist_notes"] = ShiftVault.whitelist_notes
            updated += 1
    context.report(updated_rows=updated, missing_specs=missing_specs)
    context.commit_metadata()
