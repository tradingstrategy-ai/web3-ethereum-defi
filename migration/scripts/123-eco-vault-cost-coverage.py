# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Refresh the catalogue fields used by the ECO vault cost simulator.

Purpose: Put existing HYPE++ and Yearn compounders into cost candidate
    selection and persist the reviewed Vectis UltraX redemption minimum.
Scope: Deposit manager capability for the exact Yearn Compounder adapter and
    D2 HYPE++ on Arbitrum, and the redemption minimum for Vectis UltraX.
Branch: feat/evm-vault-cost-coverage
PR title: feat: extend cost simulation to supported EVM vaults
PR: Pending, tracked in https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1859
Preserves: Price history, reader state, leads, other metadata and all cost observations.
Expected: Existing rows change only where their values differ from the current
    adapters. A Vectis refresh requires the configured Ethereum RPC.

Review the metadata-only vault-migrate preview before applying with the
scanner writers stopped. The next scanner export publishes these changes.
"""

from eth_defi.erc_4626.classification import get_vault_class
from eth_defi.erc_4626.vault_protocol.accountable.vault import VECTIS_ULTRAX_SPEC, AccountableVault
from eth_defi.erc_4626.vault_protocol.d2.vault import D2Vault
from eth_defi.erc_4626.vault_protocol.yearn.compounder import YearnCompounderVault
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.vault_onboarding import create_chain_web3


def migrate(context: MigrationContext) -> None:
    """Stage capability and minimum refreshes before committing catalogue changes.

    Resolve the same exact adapter as the scanner so overlapping features do
    not overwrite another manager's capabilities. The Vectis threshold is
    read from Ethereum since the reviewed strategy can change its loan terms.

    :param context: Guarded migration attempt and staged catalogue.
    """
    database = context.metadata()
    changed_rows = 0
    changed_fields: set[str] = set()
    for spec, row in database.rows.items():
        detection = row.get("_detection_data")
        features = row.get("features") or (detection.features if detection else set())
        adapter = get_vault_class(features)
        if adapter in {D2Vault, YearnCompounderVault}:
            capability = adapter(None, spec, features=features).get_deposit_manager_capability()
            if capability is not None:
                public = capability.as_initial_public_schema()
                if public != row.get("_deposit_manager"):
                    row["_deposit_manager"] = public
                    changed_fields.add("_deposit_manager")
                    changed_rows += 1
        elif spec == VECTIS_ULTRAX_SPEC and adapter is AccountableVault:
            minimum = adapter(create_chain_web3(spec.chain_id), spec, features=features).fetch_minimum_redemption()
            if minimum is not None and minimum != row.get("_minimum_redemption"):
                row["_minimum_redemption"] = minimum
                changed_fields.add("_minimum_redemption")
                changed_rows += 1

    context.report(changed_rows=changed_rows, changed_fields=sorted(changed_fields))
    context.commit_metadata()
