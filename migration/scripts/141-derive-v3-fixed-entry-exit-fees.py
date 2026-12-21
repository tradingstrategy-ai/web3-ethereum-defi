# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Fill missing fixed deposit and withdrawal fees for Derive v3.

Purpose: Derive v3 charges no separate fixed deposit or withdrawal fee. Earlier
    exports left these rates unset, which prevented share-price net returns.
Scope: Native Derive v3 mainnet catalogue rows with internalised fee schedules.
Branch: fix/orderx-derive-vault-fee-data
PR title: fix: report Derive v3 fixed entry and exit fees
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1907
Preserves: Configured management and performance fees, any explicit transaction
    rates, unrelated metadata, historical prices and scanner state.
Expected: Missing transaction rates become zero in both fee representations.
    No price backfill is required.

LLM-generated operational migration; changes require human review.
"""

from dataclasses import replace

from eth_defi.derive.v3_constants import DERIVE_V3_CHAIN_ID, DERIVE_V3_FIXED_ENTRY_EXIT_FEE
from eth_defi.vault.fee import VaultFeeMode
from eth_defi.vault_protocols.migration import MigrationContext


def migrate(context: MigrationContext) -> None:
    """Stage zero fixed fees for existing native Derive vaults.

    :param context: Guarded runner context owning metadata persistence.
    :return: None after the runner stages or commits the metadata.
    """
    for spec, row in context.metadata().rows.items():
        if spec.chain_id != DERIVE_V3_CHAIN_ID or not spec.vault_address.startswith("derive-v3-vault-"):
            continue
        fees = row.get("_fees")
        if fees is None or fees.fee_mode != VaultFeeMode.internalised_minting:
            continue
        deposit = fees.deposit if fees.deposit is not None else DERIVE_V3_FIXED_ENTRY_EXIT_FEE
        withdraw = fees.withdraw if fees.withdraw is not None else DERIVE_V3_FIXED_ENTRY_EXIT_FEE
        row["_fees"] = replace(fees, deposit=deposit, withdraw=withdraw)
        row["Deposit fee"] = deposit
        row["Withdraw fee"] = withdraw
    context.commit_metadata()
