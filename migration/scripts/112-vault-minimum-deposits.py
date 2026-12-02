# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Refresh the reviewed vault deposit minimums in scanner metadata.

Purpose: Publish source-proven deposit floors for existing catalogue rows.
Scope: Minimum deposits and their 30-day observation dates on reviewed rows.
Includes known Hyperliquid and Lighter investor app minimums from saved metadata.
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

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.classification import create_vault_instance
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault import ARBITRUM_MAAT_PUBLIC_VAULT, ARBITRUM_STATIC_ATOKEN_VAULT, ETHEREUM_PEAPODS_FRAXLEND_PAIR, RESERVE_VLRSR_VAULT_ADDRESS, SATOSHI_VAULT_ADDRESS, SATOSHI_VAULT_CHAIN_IDS
from eth_defi.erc_4626.vault_protocol.aave.vault import AAVE_V3_MINIMUM_DEPOSIT_ROUTES, AAVE_V4_MINIMUM_DEPOSIT_ROUTES
from eth_defi.erc_4626.vault_protocol.centrifuge.vault import DESPXA_BASE_VAULT_ADDRESS, SPXA_BASE_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.euler.vault import EVK_MINIMUM_DEPOSIT_DEPLOYMENTS
from eth_defi.erc_4626.vault_protocol.gains.vault import GTRADE_MINIMUM_DEPOSIT_IMPLEMENTATIONS
from eth_defi.erc_4626.vault_protocol.ipor.vault import IPOR_RESTRICTED_USDC_VAULT
from eth_defi.erc_4626.vault_protocol.kiln.vault import KILN_MINIMUM_DEPOSIT_ROUTES
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LAGOON_MINIMUM_DEPOSIT_IMPLEMENTATIONS
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import METAMORPHO_MINIMUM_DEPOSIT_FACTORIES
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MORPHO_V2_MINIMUM_DEPOSIT_FACTORIES
from eth_defi.erc_4626.vault_protocol.nest.vault import NEST_MINIMUM_DEPOSIT_IMPLEMENTATIONS
from eth_defi.erc_4626.vault_protocol.rysk.vault import RYSK_VERIFIED_MINIMUM_DEPOSIT_ROUTES
from eth_defi.erc_4626.vault_protocol.superform.vault import SUPERFORM_BASE_METAVAULT_CODE_HASHES
from eth_defi.erc_4626.vault_protocol.teller.vault import TELLER_MINIMUM_DEPOSIT_BEACONS
from eth_defi.erc_4626.vault_protocol.umami.vault import UMAMI_BTC_USDC_VAULT
from eth_defi.erc_4626.vault_protocol.yearn.vault import YEARN_V3_MINIMUM_DEPOSIT_CLONE_IMPLEMENTATIONS, YEARN_V3_MINIMUM_DEPOSIT_DIRECT_DEPLOYMENTS
from eth_defi.erc_4626.vault_protocol.yieldfi.vault import YIELDFI_MINIMUM_DEPOSIT_ROUTES
from eth_defi.erc_4626.vault_protocol.yo.vault import YOUSD_MINIMUM_DEPOSIT_IMPLEMENTATIONS, YOUSD_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.yuzu_money.vault import YUZU_PROTECTION_POOL_SPEC
from eth_defi.erc_4626.vault_protocol.zerolend.vault import ZEROLEND_ROYCO_USDC_SPEC
from eth_defi.hyperliquid.vault_data_export import get_hyperliquid_vault_minimum_deposit
from eth_defi.lighter.vault_data_export import LIGHTER_PUBLIC_POOL_MINIMUM_DEPOSIT
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import VaultFlag
from eth_defi.vault.rpc_scan_state import is_contract_read_failure
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.vault_onboarding import create_chain_web3

logger = logging.getLogger(__name__)

#: Accountable resolves the amount rule from its strategy on each chain.
REVIEWED_FEATURES = frozenset({ERC4626Feature.accountable_like})

#: Chains with a verified Yearn V3 direct deployment or clone implementation.
YEARN_V3_MINIMUM_DEPOSIT_CHAINS = frozenset(chain_id for chain_id, _ in YEARN_V3_MINIMUM_DEPOSIT_CLONE_IMPLEMENTATIONS | YEARN_V3_MINIMUM_DEPOSIT_DIRECT_DEPLOYMENTS)

#: Verified readers whose deployment evidence is scoped to specific chains.
CHAIN_SPECIFIC_FEATURES = {
    1: frozenset(
        {
            ERC4626Feature.aarna_like,
            ERC4626Feature.aera_like,
            ERC4626Feature.axis_like,
            ERC4626Feature.cap_like,
            ERC4626Feature.csigma_like,
            ERC4626Feature.deltr_like,
            ERC4626Feature.ember_like,
            ERC4626Feature.eth_strategy_like,
            ERC4626Feature.ethena_like,
            ERC4626Feature.flying_tulip_like,
            ERC4626Feature.forgeyields_like,
            ERC4626Feature.frax_like,
            ERC4626Feature.frax_staking_like,
            ERC4626Feature.flying_tulip_stable_like,
            ERC4626Feature.fluid_like,
            ERC4626Feature.frankencoin_fcs_like,
            ERC4626Feature.frankencoin_like,
            ERC4626Feature.gearbox_like,
            ERC4626Feature.infinifi_like,
            ERC4626Feature.inverse_finance_like,
            ERC4626Feature.k3_like,
            ERC4626Feature.llamma_like,
            ERC4626Feature.mainstreet_like,
            ERC4626Feature.maple_like,
            ERC4626Feature.nara_like,
            ERC4626Feature.resolv_like,
            ERC4626Feature.sbold_like,
            ERC4626Feature.secured_finance_like,
            ERC4626Feature.shift_defi_like,
            ERC4626Feature.sky_like,
            ERC4626Feature.spark_like,
            ERC4626Feature.spectra_usdn_wrapper_like,
            ERC4626Feature.symbiotic_like,
            ERC4626Feature.threejane_like,
            ERC4626Feature.tori_like,
            ERC4626Feature.upshift_like,
            ERC4626Feature.usdd_like,
            ERC4626Feature.usdx_money_like,
            ERC4626Feature.vault_morpho_like,
            ERC4626Feature.vault_street_like,
            ERC4626Feature.wildcat_like,
            ERC4626Feature.wstgbp_like,
            ERC4626Feature.yieldnest_like,
        }
    ),
    10: frozenset({ERC4626Feature.arcadia_finance_like, ERC4626Feature.forty_acres_like, ERC4626Feature.llamma_like, ERC4626Feature.panoptic_like}),
    56: frozenset({ERC4626Feature.fluid_like, ERC4626Feature.flying_tulip_like, ERC4626Feature.upshift_like, ERC4626Feature.usdd_like, ERC4626Feature.usdx_money_like}),
    100: frozenset({ERC4626Feature.frankencoin_like}),
    130: frozenset({ERC4626Feature.arcadia_finance_like}),
    137: frozenset({ERC4626Feature.fluid_like, ERC4626Feature.untangled_like}),
    143: frozenset({ERC4626Feature.curvance_like, ERC4626Feature.gearbox_like, ERC4626Feature.spectra_erc4626_wrapper_like, ERC4626Feature.upshift_like}),
    146: frozenset({ERC4626Feature.flying_tulip_like, ERC4626Feature.gearbox_like}),
    # HashKey AoABT is available to direct clients. HashKey has no scanner RPC mapping.
    1868: frozenset({ERC4626Feature.asseto_royalty_like}),
    999: frozenset({ERC4626Feature.altura_like, ERC4626Feature.buoy_like, ERC4626Feature.hyperdrive_hl_like, ERC4626Feature.hyperlend_like, ERC4626Feature.hypurrfi_like, ERC4626Feature.pallas_like, ERC4626Feature.sentiment_like}),
    4663: frozenset({ERC4626Feature.arcadia_finance_like, ERC4626Feature.spark_like}),
    5000: frozenset({ERC4626Feature.brink_like}),
    5042: frozenset({ERC4626Feature.k3_like}),
    8453: frozenset({ERC4626Feature.arcadia_finance_like, ERC4626Feature.basevol_like, ERC4626Feature.domination_finance_like, ERC4626Feature.fluid_like, ERC4626Feature.forty_acres_like, ERC4626Feature.frankencoin_like, ERC4626Feature.harvest_finance, ERC4626Feature.k3_like, ERC4626Feature.panoptic_like, ERC4626Feature.renalta_like, ERC4626Feature.shift_like, ERC4626Feature.singularity_like, ERC4626Feature.veranta_like}),
    9745: frozenset({ERC4626Feature.axis_like, ERC4626Feature.fluid_like, ERC4626Feature.gearbox_like}),
    42161: frozenset(
        {
            ERC4626Feature.autopool_like,
            ERC4626Feature.antarctic_like,
            ERC4626Feature.atoma_like,
            ERC4626Feature.bulla_like,
            ERC4626Feature.d2_like,
            ERC4626Feature.fluid_like,
            ERC4626Feature.frax_like,
            ERC4626Feature.gearbox_like,
            ERC4626Feature.goat_like,
            ERC4626Feature.infinit_like,
            ERC4626Feature.llamma_like,
            ERC4626Feature.nashpoint_like,
            ERC4626Feature.nova_markets_like,
            ERC4626Feature.ostium_like,
            ERC4626Feature.plutus_like,
            ERC4626Feature.shift_like,
            ERC4626Feature.silo_like,
            ERC4626Feature.summer_like,
            ERC4626Feature.truefi_like,
            ERC4626Feature.untangled_like,
            ERC4626Feature.usdai_like,
            ERC4626Feature.usdx_money_like,
        }
    ),
    43111: frozenset({ERC4626Feature.gearbox_like}),
    43114: frozenset({ERC4626Feature.avant_like, ERC4626Feature.forty_acres_like, ERC4626Feature.spark_like, ERC4626Feature.upshift_like}),
    80094: frozenset({ERC4626Feature.liquid_royalty_like}),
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
    """Stage successful minimum deposits and their 30-day observation dates.

    Native vaults reuse saved metadata and do not receive an RPC observation
    date. The changed row count includes onchain rows where only that date changed.

    :param context: Numbered runner context owning preview and persistence.
    :raises ValueError: If a saved identity, configured chain or amount is invalid.
    """
    max_workers = int(os.environ.get("MAX_WORKERS", "4"))
    if max_workers < 1:
        raise ValueError("MAX_WORKERS must be positive")

    database = context.metadata()
    targets: dict[int, list[ERC4262VaultDetection]] = defaultdict(list)
    native_minimums: dict[VaultSpec, Decimal | None] = {}
    for spec, row in database.rows.items():
        detection = row.get("_detection_data")
        if detection is None:
            continue
        is_hyperliquid = ERC4626Feature.hypercore_native in detection.features
        if is_hyperliquid or ERC4626Feature.lighter_native in detection.features:
            if detection.get_spec() != spec:
                raise ValueError(f"Conflicting catalogue identity for {spec.as_string_id()}")
            if is_hyperliquid:
                # Legacy rows can store zero for a missing TVL observation.
                native_minimums[spec] = get_hyperliquid_vault_minimum_deposit(row.get("NAV") or None, is_subvault=VaultFlag.subvault in (row.get("_flags") or ()))
            else:
                native_minimums[spec] = LIGHTER_PUBLIC_POOL_MINIMUM_DEPOSIT
            continue
        reviewed_features = REVIEWED_FEATURES | CHAIN_SPECIFIC_FEATURES.get(spec.chain_id, frozenset())
        aave_route = (spec.chain_id, spec.vault_address)
        if aave_route in AAVE_V3_MINIMUM_DEPOSIT_ROUTES or aave_route in AAVE_V4_MINIMUM_DEPOSIT_ROUTES:
            reviewed_features |= {ERC4626Feature.aave_like}
        # Other protocols reuse the gToken interface and can share gains_like.
        if (spec.chain_id, spec.vault_address.lower()) in GTRADE_MINIMUM_DEPOSIT_IMPLEMENTATIONS:
            reviewed_features |= {ERC4626Feature.gains_like}
        if spec.chain_id == 8453 and spec.vault_address.lower() in (SPXA_BASE_VAULT_ADDRESS, DESPXA_BASE_VAULT_ADDRESS):
            reviewed_features |= {ERC4626Feature.centrifuge_like}
        if spec.chain_id in EVK_MINIMUM_DEPOSIT_DEPLOYMENTS:
            reviewed_features |= {ERC4626Feature.euler_like}
        if spec.chain_id == 1 and spec.vault_address == IPOR_RESTRICTED_USDC_VAULT:
            reviewed_features |= {ERC4626Feature.ipor_like}
        if spec in KILN_MINIMUM_DEPOSIT_ROUTES:
            reviewed_features |= {ERC4626Feature.kiln_metavault_like}
        if spec.chain_id in LAGOON_MINIMUM_DEPOSIT_IMPLEMENTATIONS:
            reviewed_features |= {ERC4626Feature.lagoon_like}
        if spec.chain_id in METAMORPHO_MINIMUM_DEPOSIT_FACTORIES:
            reviewed_features |= {ERC4626Feature.morpho_like}
        if spec.chain_id in MORPHO_V2_MINIMUM_DEPOSIT_FACTORIES:
            reviewed_features |= {ERC4626Feature.morpho_v2_like}
        if (spec.chain_id, spec.vault_address) in NEST_MINIMUM_DEPOSIT_IMPLEMENTATIONS:
            reviewed_features |= {ERC4626Feature.nest_like}
        if (spec.chain_id, spec.vault_address) in RYSK_VERIFIED_MINIMUM_DEPOSIT_ROUTES:
            reviewed_features |= {ERC4626Feature.rysk_premium_like}
        if spec.chain_id == 8453 and spec.vault_address in SUPERFORM_BASE_METAVAULT_CODE_HASHES:
            reviewed_features |= {ERC4626Feature.superform_like}
        if spec.chain_id in TELLER_MINIMUM_DEPOSIT_BEACONS:
            reviewed_features |= {ERC4626Feature.teller_like}
        if spec.chain_id == 42161 and spec.vault_address == UMAMI_BTC_USDC_VAULT:
            reviewed_features |= {ERC4626Feature.umami_like}
        if spec.chain_id in YEARN_V3_MINIMUM_DEPOSIT_CHAINS:
            reviewed_features |= {ERC4626Feature.yearn_v3_like}
        if spec in YIELDFI_MINIMUM_DEPOSIT_ROUTES:
            reviewed_features |= {ERC4626Feature.yieldfi_like}
        if spec.chain_id in YOUSD_MINIMUM_DEPOSIT_IMPLEMENTATIONS and spec.vault_address == YOUSD_VAULT_ADDRESS:
            reviewed_features |= {ERC4626Feature.yo_like}
        if spec == YUZU_PROTECTION_POOL_SPEC:
            reviewed_features |= {ERC4626Feature.yuzu_money_like}
        if spec == ZEROLEND_ROYCO_USDC_SPEC:
            reviewed_features |= {ERC4626Feature.zerolend_like}
        # These exact deployments use the generic adapter and can lack a protocol feature.
        is_reviewed_generic_vault = spec in (ARBITRUM_STATIC_ATOKEN_VAULT, ARBITRUM_MAAT_PUBLIC_VAULT, ETHEREUM_PEAPODS_FRAXLEND_PAIR) or (spec.chain_id in SATOSHI_VAULT_CHAIN_IDS and spec.vault_address == SATOSHI_VAULT_ADDRESS) or (spec.chain_id == 1 and spec.vault_address == RESERVE_VLRSR_VAULT_ADDRESS)
        if reviewed_features.isdisjoint(detection.features) and not is_reviewed_generic_vault:
            continue
        if detection.get_spec() != spec:
            raise ValueError(f"Conflicting catalogue identity for {spec.as_string_id()}")
        targets[spec.chain_id].append(detection)

    updates: dict[VaultSpec, Decimal | None] = {}
    unresolved: list[str] = []
    failed: list[str] = []
    blocks: dict[int, int] = {}
    checked_at = native_datetime_utc_now()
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
            updates[spec] = minimum

    changed_amounts = 0
    for spec, minimum in updates.items():
        row = database.rows[spec]
        if "_minimum_deposit" not in row or row["_minimum_deposit"] != minimum:
            changed_amounts += 1
        row["_minimum_deposit"] = minimum
        row["_slow_metadata_checked_at"] = checked_at
    native_changes = 0
    for spec, minimum in native_minimums.items():
        row = database.rows[spec]
        if minimum is not None and row.get("_minimum_deposit") != minimum:
            row["_minimum_deposit"] = minimum
            native_changes += 1
    context.report(
        inspected_rows=sum(map(len, targets.values())) + len(native_minimums),
        changed_rows=len(updates) + native_changes,
        updated_fields=len(updates) + changed_amounts + native_changes,
        observed_blocks=blocks,
        unresolved_specs=unresolved,
        failed_specs=failed,
    )
    context.commit_metadata()
