# ruff: noqa: N999
"""Mark saved Pear vaults as unsupported for deposits and withdrawals.

Purpose: Publish Pear's unsupported execution status and reason until the deployed transaction interface is verified.
Scope: _deposit_permission and _deposit_manager on HyperEVM rows classified as Pear.
Branch: plan-deposit-manager-gas-estimate-vault-notebooks-35
PR title: feat: support guarded Shift vault deposits and withdrawals
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1877
Preserves: Valuations, fees, unrelated metadata, prices, leads and reader state.
Expected: Update only the two execution fields on matching rows without RPC calls.

LLM-generated operational migration. Changes require human review.
Run after merge with the scanner stopped using the vault migration runner.
"""

from web3 import Web3

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.scan import fetch_deposit_permission
from eth_defi.erc_4626.vault_protocol.pear.constants import PEAR_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.pear.vault import PearVault
from eth_defi.vault_protocols.migration import MigrationContext


def migrate(context: MigrationContext) -> None:
    """Refresh saved execution status using the adapter's static support decision.

    :param context: Guarded migration attempt and shared staged metadata.
    """
    database = context.metadata()
    web3 = Web3()
    for spec, row in database.rows.items():
        features = getattr(row.get("_detection_data"), "features", None) or ()
        if spec.chain_id != PEAR_CHAIN_ID or ERC4626Feature.pear_like not in features:
            continue
        vault = PearVault(web3, spec)
        row["_deposit_permission"] = fetch_deposit_permission(vault).value
        row["_deposit_manager"] = vault.get_deposit_manager_capability().as_initial_public_schema()
    context.commit_metadata()
