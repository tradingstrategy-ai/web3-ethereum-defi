# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Refresh the reviewed vault deposit minimums in scanner metadata.

Purpose: Publish source-proven deposit floors for existing catalogue rows.
Scope: Rows with the reviewed detection features and the _minimum_deposit field.
Branch: feat/vault-protocol-minimum-deposits
PR title: feat: expose source-proven minimum deposits across vault protocols
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1841
Preserves: Price history, reader state, leads and all unrelated metadata.
Expected: Publish readable amounts, including confirmed zeros. Clear stale
values for unresolved routes and preserve values when a read fails.

LLM-generated operational migration. Review before applying.
Preview and apply through vault-migrate with the scanner writers stopped.
"""

import logging
import os
from collections import defaultdict
from decimal import Decimal

from joblib import Parallel, delayed
from tqdm_loggable.auto import tqdm
from web3 import Web3
from web3.exceptions import Web3Exception

from eth_defi.erc_4626.classification import create_vault_instance
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.rpc_scan_state import is_contract_read_failure
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.vault_onboarding import create_chain_web3

logger = logging.getLogger(__name__)

#: Accountable resolves the amount rule from its strategy on each chain.
REVIEWED_FEATURES = frozenset({ERC4626Feature.accountable_like})

#: Verified readers whose deployment evidence is scoped to specific chains.
CHAIN_SPECIFIC_FEATURES = {
    1: frozenset(
        {
            ERC4626Feature.aarna_like,
            ERC4626Feature.aave_like,
            ERC4626Feature.csigma_like,
            ERC4626Feature.ember_like,
            ERC4626Feature.ethena_like,
            ERC4626Feature.euler_like,
            ERC4626Feature.fluid_like,
            ERC4626Feature.gearbox_like,
            ERC4626Feature.infinifi_like,
            ERC4626Feature.inverse_finance_like,
            ERC4626Feature.lagoon_like,
            ERC4626Feature.maple_like,
            ERC4626Feature.morpho_like,
            ERC4626Feature.morpho_v2_like,
            ERC4626Feature.shift_defi_like,
            ERC4626Feature.sky_like,
            ERC4626Feature.spark_like,
            ERC4626Feature.upshift_like,
            ERC4626Feature.wildcat_like,
            ERC4626Feature.wstgbp_like,
            ERC4626Feature.yearn_v3_like,
        }
    ),
    10: frozenset({ERC4626Feature.panoptic_like}),
    137: frozenset({ERC4626Feature.yearn_v3_like}),
    999: frozenset({ERC4626Feature.altura_like, ERC4626Feature.buoy_like, ERC4626Feature.hypurrfi_like}),
    8453: frozenset({ERC4626Feature.arcadia_finance_like, ERC4626Feature.euler_like, ERC4626Feature.lagoon_like, ERC4626Feature.morpho_like, ERC4626Feature.shift_like, ERC4626Feature.yearn_v3_like}),
    42161: frozenset(
        {
            ERC4626Feature.autopool_like,
            ERC4626Feature.antarctic_like,
            ERC4626Feature.atoma_like,
            ERC4626Feature.d2_like,
            ERC4626Feature.goat_like,
            ERC4626Feature.infinit_like,
            ERC4626Feature.lagoon_like,
            ERC4626Feature.morpho_like,
            ERC4626Feature.shift_like,
            ERC4626Feature.silo_like,
            ERC4626Feature.untangled_like,
            ERC4626Feature.usdai_like,
            ERC4626Feature.yearn_v3_like,
        }
    ),
    43114: frozenset({ERC4626Feature.avant_like}),
}


def fetch_minimum(web3: Web3, detection: ERC4262VaultDetection, block: int) -> tuple[Decimal | None, bool]:
    """Read the scanned deployment's minimum at the chain's chosen block.

    :param web3: Configured RPC connection for the detection chain.
    :param detection: Persisted identity and classified adapter features.
    :param block: Block at which to read the denomination and deposit rule.
    :return: The Decimal denomination-token amount or None, and whether the
        reader completed. A failed read leaves the existing observation intact.
    :raises Web3Exception: Provider failures propagate so the runner can retry.
    """
    try:
        vault = create_vault_instance(
            web3,
            detection.address,
            features=detection.features,
            token_cache={},
            default_block_identifier=block,
            current_deposit_permission=getattr(detection, "current_deposit_permission", None),
        )
        if vault is None:
            return None, False
        return vault.fetch_minimum_deposit(block), True
    except (Web3Exception, ExtraValueError) as error:
        if not is_contract_read_failure(error):
            raise
        logger.warning("Deposit minimum unavailable for %s at block %d", detection.get_spec().as_string_id(), block)
        return None, False


def migrate(context: MigrationContext) -> None:
    """Stage successful observations and commit only the reviewed metadata field.

    :param context: Numbered runner context owning preview and persistence.
    :raises ValueError: If a saved identity, configured chain or amount is invalid.
    """
    max_workers = int(os.environ.get("MAX_WORKERS", "4"))
    if max_workers < 1:
        raise ValueError("MAX_WORKERS must be positive")

    database = context.metadata()
    targets: dict[int, list[ERC4262VaultDetection]] = defaultdict(list)
    for spec, row in database.rows.items():
        detection = row.get("_detection_data")
        reviewed_features = REVIEWED_FEATURES | CHAIN_SPECIFIC_FEATURES.get(spec.chain_id, frozenset())
        if detection is None or reviewed_features.isdisjoint(detection.features):
            continue
        if detection.get_spec() != spec:
            raise ValueError(f"Conflicting catalogue identity for {spec.as_string_id()}")
        targets[spec.chain_id].append(detection)

    updates: dict[VaultSpec, Decimal | None] = {}
    unresolved: list[str] = []
    failed: list[str] = []
    blocks: dict[int, int] = {}
    for chain_id, detections in sorted(targets.items()):
        web3 = create_chain_web3(chain_id)
        if web3.eth.chain_id != chain_id:
            raise ValueError(f"Wrong RPC chain for chain {chain_id}")
        block = web3.eth.block_number
        blocks[chain_id] = block
        observations = Parallel(n_jobs=max_workers, backend="threading", return_as="generator")(delayed(fetch_minimum)(web3, detection, block) for detection in detections)
        observed = tqdm(observations, total=len(detections), desc=f"Reading deposit minimums on {chain_id}")
        for detection, (minimum, readable) in zip(detections, observed, strict=True):
            spec = detection.get_spec()
            if not readable:
                failed.append(spec.as_string_id())
                continue
            if minimum is None:
                unresolved.append(spec.as_string_id())
            elif not isinstance(minimum, Decimal) or not minimum.is_finite() or minimum < 0:
                raise ValueError(f"Invalid minimum deposit for {spec.as_string_id()}: {minimum!r}")
            if database.rows[spec].get("_minimum_deposit") != minimum:
                updates[spec] = minimum

    for spec, minimum in updates.items():
        database.rows[spec]["_minimum_deposit"] = minimum
    context.report(
        inspected_rows=sum(map(len, targets.values())),
        changed_rows=len(updates),
        updated_fields=len(updates),
        observed_blocks=blocks,
        unresolved_specs=unresolved,
        failed_specs=failed,
    )
    context.commit_metadata()
