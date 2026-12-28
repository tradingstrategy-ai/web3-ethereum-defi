# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Register the unfunded HGB deployment on HyperEVM.

Purpose: Add HGB from its EpochStarted event because it emitted no Deposit or Withdraw.
Scope: HyperEVM HGB only, from block 3,009,362. Requires JSON_RPC_HYPERLIQUID.
Branch: audit-d2-vaults-descriptions-export-names
PR title: feat: use D2 Finance catalogue names, refresh vault descriptions and discover HGB
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1940
Preserves: Existing metadata, flow counts, scanner cursors, prices and reader state.
Expected: Insert at most one lead and metadata row. Zero shares and no deposits
    through block 54,924,705 mean there is no funded history to backfill.

LLM-generated operational migration; changes require human review.
"""

import dataclasses
import datetime

from eth_typing import HexAddress

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.discovery_base import PotentialVaultMatch
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.vault_onboarding import VaultOnboardingTarget, build_vault_row, create_chain_web3

#: Hypersync EpochStarted at the configuration block, timestamp in UTC.
HGB = VaultOnboardingTarget(999, HexAddress("0x0f00008223b4d4c2c466b4456df1d483743cbd60"), 3_009_362, datetime.datetime(2025, 4, 26, 13, 53, tzinfo=datetime.UTC).replace(tzinfo=None), "D2 Finance")


def migrate(context: MigrationContext) -> None:
    """Classify HGB and seed its configuration without manufacturing flows.

    The ordinary deposit-based onboarding helper requires an event after the
    discovery cursor. This older lead instead comes from a verified epoch.

    :param context: Runner-owned metadata and preview state.
    :raises ValueError: Classification or metadata contradicts the reviewed deployment.
    :return: None after staging or persisting the reviewed deployment.
    """
    database = context.metadata()
    spec = HGB.as_spec()
    row = database.rows.get(spec)
    existing_row = row is not None
    existing_lead = spec in database.leads
    if row is None:
        web3 = create_chain_web3(HGB.chain_id)
        row = build_vault_row(web3, HGB, web3.eth.block_number)
    if row.get("Protocol") != HGB.expected_protocol:
        raise ValueError(f"HGB has unexpected protocol {row.get('Protocol')!r}")
    if row.get("_rpc_failure_category") or row.get("Shares") != 0 or row.get("NAV") != 0:
        message = "HGB unreadable or now funded. Recheck deposits and price history before onboarding."
        raise ValueError(message)
    detection = row.get("_detection_data")
    if detection is None or ERC4626Feature.d2_like not in detection.features:
        message = "HGB did not pass D2 classification"
        raise ValueError(message)
    if not existing_row:
        row["_detection_data"] = dataclasses.replace(detection, configuration_count=1)
        database.rows[spec] = row
    if not existing_lead:
        database.leads[spec] = PotentialVaultMatch(HGB.chain_id, HGB.vault_address, HGB.first_seen_at_block, HGB.first_seen_at, configuration_count=1)
    context.report(existing_row=existing_row, existing_lead=existing_lead)
    context.commit_metadata()
