# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Refresh the canonical Morpho vault capability in the scanner catalogue.

Purpose: Let existing Morpho V1 and V2 rows qualify for the vault cost simulator.
Scope: Deposit manager capability for rows resolved to the canonical Morpho
    V1 or V2 adapter by the vault factory.
Branch: feat/evm-vault-cost-coverage
PR title: feat: extend cost simulation to supported EVM vaults
PR: Pending, tracked in https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1859
Preserves: Other adapters, access policy, deposit minimums, prices and recorded costs.
Expected: Existing Morpho rows get the static synchronous route capability.

The preview requires only the catalogue. The scanner applies current
liquidity, permission and publication checks when it measures costs.
"""

from eth_defi.erc_4626.classification import get_vault_class
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.vault_protocols.migration import MigrationContext


def migrate(context: MigrationContext) -> None:
    """Refresh capability through the exact adapter selected by the scanner.

    The capability is independent of live state, so no RPC is needed.
    Factory resolution also keeps capped VaultMorpho rows out of this refresh.

    :param context: Guarded migration attempt and staged catalogue.
    """
    database = context.metadata()
    changed_rows = 0
    for spec, row in database.rows.items():
        detection = row.get("_detection_data")
        features = row.get("features") or (detection.features if detection else set())
        adapter = get_vault_class(features)
        if adapter in {MorphoV1Vault, MorphoV2Vault}:
            capability = adapter(None, spec, features=features).get_deposit_manager_capability()
            assert capability is not None
            public = capability.as_initial_public_schema()
            if public != row.get("_deposit_manager"):
                row["_deposit_manager"] = public
                changed_rows += 1
    context.report(changed_rows=changed_rows, changed_fields=["_deposit_manager"] if changed_rows else [])
    context.commit_metadata()
