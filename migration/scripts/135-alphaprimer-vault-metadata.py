# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Reclassify the AlphaPrimer USDC vault and store its fees and descriptions.

Purpose: Discovery found the AlphaPrimer USDC Vault before its protocol was
    supported, so the stored row is a generic ERC-4626 vault without fees, fee
    mode, deposit permission, descriptions or strategy tags. Rebuild the row
    through the AlphaPrimer adapter.
Scope: One exact Arbitrum deployment,
    0x87ef5c25203886b1026ad907e7f84fbaabdf1fa9, read at the current block. If
    discovery has not stored the vault, it is reported missing and left for
    discovery, which now classifies it correctly.
Branch: add-vault-protocol-alphaprimer-defi-autopilot
PR title: feat: add AlphaPrimer vault protocol
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1900
Preserves: The lead, first-seen data, deposit and redemption counts, unrelated
    rows, prices, reader state and caches. Existing prices stay valid because
    the adapter uses the generic share price reader. No price backfill: the
    public export of 2026-12-15 starts at 2026-10-16, three days after the last
    restart of the vault. Earlier prices are distorted by rounding; see
    eth_defi/erc_4626/vault_protocol/alphaprimer/vault.py.
Expected: One rebuilt row with a 1% management fee and a 10% performance fee.
    The migration fails without staging anything if the rebuilt row lacks its
    fees, permission or descriptions. It is safe to rerun.

LLM-generated operational migration; changes require human review.
Run after merge through vault-migrate with the scanner stopped. Requires
``JSON_RPC_ARBITRUM``.
"""

import dataclasses
from pathlib import Path
from tempfile import TemporaryDirectory

from web3 import Web3

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.classification import detect_vault_features
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.scan import create_vault_scan_record
from eth_defi.erc_4626.vault_protocol.alphaprimer.constants import ALPHAPRIMER_CHAIN_ID, ALPHAPRIMER_VAULT_ADDRESS
from eth_defi.token import TokenDiskCache
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositPermission
from eth_defi.vault.fee import FeeData, VaultFeeMode
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs import vault_onboarding

#: The reviewed AlphaPrimer deployment.
TARGET = VaultSpec(ALPHAPRIMER_CHAIN_ID, ALPHAPRIMER_VAULT_ADDRESS)


def fetch_alphaprimer_row(web3: Web3, detection: ERC4262VaultDetection, block: int) -> dict:
    """Classify the stored vault again and build its scanner metadata row.

    The new detection keeps the stored first-seen data and activity counts.
    Token metadata goes to a temporary cache, so a preview writes no provider
    cache.

    :param web3: Arbitrum connection.
    :param detection: Stored detection of the vault.
    :param block: Metadata source block.
    :return: Scanner metadata row, including ``_detection_data``.
    :raise ValueError: If the classifier does not identify the vault as AlphaPrimer.
    """
    features = detect_vault_features(web3, detection.address, verbose=False)
    if features != {ERC4626Feature.alphaprimer_like}:
        message = f"{detection.address} classified as {features}, expected AlphaPrimer"
        raise ValueError(message)
    detection = dataclasses.replace(detection, features=features, updated_at=native_datetime_utc_now())
    with TemporaryDirectory(prefix="migration-alphaprimer-") as directory:
        token_cache = TokenDiskCache(Path(directory) / "tokens.sqlite")
        try:
            return create_vault_scan_record(web3, detection, block, token_cache)
        finally:
            token_cache.close()


def validate_alphaprimer_row(row: dict) -> None:
    """Fail unless the rebuilt row has every field this migration repairs.

    The scan record replaces unreadable fees and permissions with empty
    values without marking an RPC failure, so check them here.

    :param row: Rebuilt scanner metadata row.
    :raise ValueError: If the protocol, RPC status, fees, permission or descriptions are wrong.
    """
    fees = row.get("_fees")
    problems = []
    if row.get("Protocol") != "AlphaPrimer":
        problems.append(f"protocol {row.get('Protocol')!r}")
    if row.get("_rpc_failure_category"):
        problems.append(f"RPC failure {row.get('_rpc_failure_category')!r}")
    if not isinstance(fees, FeeData) or fees.fee_mode is not VaultFeeMode.internalised_skimming or fees.management is None or fees.performance is None:
        problems.append(f"fees {fees!r}")
    if row.get("_deposit_permission") != VaultDepositPermission.permissionless.value:
        problems.append(f"deposit permission {row.get('_deposit_permission')!r}")
    if not row.get("_description") or not row.get("_short_description"):
        problems.append("missing description")
    if problems:
        message = f"Could not read {TARGET.as_string_id()} as AlphaPrimer: {', '.join(problems)}; retry the migration"
        raise ValueError(message)


def migrate(context: MigrationContext) -> None:
    """Rebuild the stored AlphaPrimer row through its adapter.

    Validate the row before staging it, so a failed read leaves the staged
    database untouched. The row goes through the scanner's own merge rules.

    :param context: Guarded migration attempt and shared metadata database.
    :return: None after reporting and committing or previewing the row.
    :raise ValueError: If the RPC is on the wrong chain or the rebuilt row is incomplete.
    """
    database = context.metadata()
    stored = database.rows.get(TARGET)
    if stored is None:
        context.report(rebuilt_rows=0, missing_specs=[TARGET.as_string_id()])
        context.commit_metadata()
        return

    web3 = vault_onboarding.create_chain_web3(ALPHAPRIMER_CHAIN_ID)
    if web3.eth.chain_id != ALPHAPRIMER_CHAIN_ID:
        message = f"Expected an Arbitrum RPC, got chain {web3.eth.chain_id}"
        raise ValueError(message)
    row = fetch_alphaprimer_row(web3, stored["_detection_data"], web3.eth.block_number)
    validate_alphaprimer_row(row)

    previous_protocol = stored.get("Protocol")
    database._merge_rows({TARGET: row})
    context.report(
        rebuilt_rows=1,
        missing_specs=[],
        previous_protocol=previous_protocol,
        management_fee=row["_fees"].management,
        performance_fee=row["_fees"].performance,
    )
    context.commit_metadata()
