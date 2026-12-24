# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Reclassify the Pallas Arbitrum vaults and record the Pallas fee high-water mark.

Purpose: Pallas deployed USDC vaults on Arbitrum after the original Pallas
    integration listed only its HyperEVM addresses. Discovery therefore stored
    Basis & Funding as an unknown ERC-7575 vault with no fees or fee mode.
    Rebuild the Arbitrum rows through the Pallas adapter. The adapter now also
    declares the shared performance-fee high-water mark, so set that field on
    the existing HyperEVM Pallas rows.
Scope: Two exact Arbitrum deployments, Basis & Funding and Alpha Factor, are
    rebuilt from the current block. A row that discovery has not created yet is
    reported and left for the hardcoded Pallas lead to add. Two exact HyperEVM
    deployments, Basis Trading HIP-3 and Directional Volatility, get only
    ``_high_water_mark``, without RPC reads.
Branch: find-pallas-curator-protocol-pr
PR title: fix: classify Pallas Arbitrum vaults and read their fees
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1894
Preserves: Leads, first-seen data, deposit and redemption counts, saved
    strategy tags, other HyperEVM Pallas fields, unrelated rows, price history,
    reader state and caches. Existing prices stay valid because the Pallas
    adapter uses the generic share price reader.
Expected: Basis & Funding rebuilt as Pallas with its management fee,
    performance fee, minted-share fee mode and shared high-water mark. Alpha
    Factor, which has had no deposits, is normally reported missing. Up to two
    HyperEVM rows change one field. The migration fails without staging
    anything if a rebuilt row lacks its fees. A rerun produces the same result
    from the current block.

LLM-generated operational migration; changes require human review.
Run after merge through vault-migrate with the scanner stopped.
"""

import dataclasses
from pathlib import Path
from tempfile import TemporaryDirectory

from web3 import Web3

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.classification import detect_vault_features
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.scan import create_vault_scan_record
from eth_defi.erc_4626.vault_protocol.pallas.constants import (
    ARBITRUM_CHAIN_ID,
    HYPERLIQUID_CHAIN_ID,
    PALLAS_ALPHA_FACTOR_VAULT,
    PALLAS_BASIS_FUNDING_VAULT,
    PALLAS_BASIS_TRADING_HIP_3_VAULT,
    PALLAS_DIRECTIONAL_VOLATILITY_VAULT,
)
from eth_defi.erc_4626.vault_protocol.pallas.vault import PallasVault
from eth_defi.token import TokenDiskCache
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.fee import FeeData, VaultFeeMode
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs import vault_onboarding

#: Reviewed Pallas deployments on Arbitrum, rebuilt through the adapter.
ARBITRUM_TARGETS = (
    VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT),
    VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_ALPHA_FACTOR_VAULT),
)

#: Reviewed Pallas deployments on HyperEVM, which only gain the high-water mark.
HYPERLIQUID_TARGETS = (
    VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT),
    VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_DIRECTIONAL_VOLATILITY_VAULT),
)


def fetch_pallas_row(web3: Web3, detection: ERC4262VaultDetection, block: int) -> dict:
    """Classify one stored vault again and build its scanner metadata row.

    The classifier must map the address to Pallas through the reviewed
    deployment list, which proves the deployed code and this migration agree.
    The new detection keeps the stored first-seen data and activity counts.
    Token metadata goes to a temporary cache, so a preview writes no provider
    cache.

    :param web3: Arbitrum archive connection.
    :param detection: Stored detection of the vault.
    :param block: Metadata source block.
    :return: Scanner metadata row, including ``_detection_data``.
    :raise ValueError: If the classifier does not identify the vault as Pallas.
    """
    features = detect_vault_features(web3, detection.address, verbose=False)
    if features != {ERC4626Feature.pallas_like}:
        message = f"{detection.address} classified as {features}, expected Pallas"
        raise ValueError(message)
    detection = dataclasses.replace(detection, features=features, updated_at=native_datetime_utc_now())
    with TemporaryDirectory(prefix="migration-pallas-") as directory:
        token_cache = TokenDiskCache(Path(directory) / "tokens.sqlite")
        try:
            return create_vault_scan_record(web3, detection, block, token_cache)
        finally:
            token_cache.close()


def validate_pallas_row(spec: VaultSpec, row: dict) -> None:
    """Fail unless a rebuilt row is a readable Pallas vault with its fees.

    :py:func:`eth_defi.erc_4626.scan.create_vault_scan_record` replaces fees
    with empty data when a fee getter returns malformed data, without marking
    an RPC failure. Fees are the main reason for this repair, so a row without
    them must stop the migration rather than be recorded as fixed.

    :param spec: Vault being rebuilt.
    :param row: Rebuilt scanner metadata row.
    :raise ValueError: If the protocol, RPC status, fees, fee mode or high-water mark is wrong.
    """
    fees = row.get("_fees")
    problems = []
    if row.get("Protocol") != "Pallas":
        problems.append(f"protocol {row.get('Protocol')!r}")
    if row.get("_rpc_failure_category"):
        problems.append(f"RPC failure {row.get('_rpc_failure_category')!r}")
    if not isinstance(fees, FeeData) or fees.fee_mode is not VaultFeeMode.internalised_minting or fees.management is None or fees.performance is None:
        problems.append(f"fees {fees!r}")
    if row.get("_high_water_mark") != PallasVault.high_water_mark:
        problems.append(f"high-water mark {row.get('_high_water_mark')!r}")
    if problems:
        message = f"Could not read {spec.as_string_id()} as Pallas: {', '.join(problems)}; retry the migration"
        raise ValueError(message)


def migrate(context: MigrationContext) -> None:
    """Rebuild the Pallas Arbitrum rows and mark the shared high-water mark.

    Build and validate every Arbitrum row and check every HyperEVM row before
    staging any change, so an RPC or fee read failure leaves the staged
    database untouched. Rebuilt rows go through the scanner's own merge, which
    retains saved strategy tags exactly as an ordinary metadata refresh does.

    :param context: Guarded migration attempt and shared metadata database.
    :return: None after reporting and committing or previewing the rows.
    :raise ValueError: If the RPC is on the wrong chain, a rebuilt row is not a
        readable Pallas vault with fees, or a HyperEVM row is not Pallas.
    """
    database = context.metadata()
    present = [spec for spec in ARBITRUM_TARGETS if spec in database.rows]
    rows = {}
    if present:
        web3 = vault_onboarding.create_chain_web3(ARBITRUM_CHAIN_ID)
        if web3.eth.chain_id != ARBITRUM_CHAIN_ID:
            message = f"Expected an Arbitrum RPC, got chain {web3.eth.chain_id}"
            raise ValueError(message)
        block = web3.eth.block_number
        for spec in present:
            row = fetch_pallas_row(web3, database.rows[spec]["_detection_data"], block)
            validate_pallas_row(spec, row)
            rows[spec] = row

    hyperliquid_rows = {spec: database.rows[spec] for spec in HYPERLIQUID_TARGETS if spec in database.rows}
    for spec, row in hyperliquid_rows.items():
        if row.get("Protocol") != "Pallas" or ERC4626Feature.pallas_like not in row["_detection_data"].features:
            message = f"{spec.as_string_id()} is not a stored Pallas vault: protocol {row.get('Protocol')!r}"
            raise ValueError(message)

    previous_protocols = {spec.as_string_id(): database.rows[spec].get("Protocol") for spec in rows}
    database._merge_rows(rows)  # noqa: SLF001 - the scanner's own merge rules apply to the rebuilt rows
    high_water_mark_changes = 0
    for spec, row in hyperliquid_rows.items():
        high_water_mark_changes += row.get("_high_water_mark") != PallasVault.high_water_mark
        database.rows[spec] = row | {"_high_water_mark": PallasVault.high_water_mark}
    context.report(
        rebuilt_rows=len(rows),
        missing_specs=[spec.as_string_id() for spec in ARBITRUM_TARGETS + HYPERLIQUID_TARGETS if spec not in database.rows],
        previous_protocols=previous_protocols,
        rebuilt_vaults={spec.as_string_id(): {"name": row.get("Name"), "protocol": row.get("Protocol"), "mgmt_fee": row["_fees"].management, "perf_fee": row["_fees"].performance, "link": row.get("Link")} for spec, row in rows.items()},
        high_water_mark_changes=high_water_mark_changes,
    )
    context.commit_metadata()
