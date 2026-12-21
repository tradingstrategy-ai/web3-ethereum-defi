"""Recalculate persisted strategy tags for every vault metadata row.

Numbered migrations call the in-memory transformation helpers in this module.
The old filesystem wrappers remain for regression compatibility; production
uses ``vault-migrate`` through ``scripts/run-vault-migrations.sh`` as described
in ``.claude/docs/migration-scripts.md``. The former standalone entrypoint is
retired. Helpers used by numbered scripts must not acquire locks or write files.
"""

import logging
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from eth_typing import HexAddress
from tabulate import tabulate

from eth_defi.apex.tags import get_strategy_tags as get_apex_strategy_tags
from eth_defi.derive.tags import get_strategy_tags as get_derive_v3_strategy_tags
from eth_defi.enzyme.tags import get_strategy_tags as get_enzyme_strategy_tags
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature, get_vault_protocol_name
from eth_defi.erc_4626.tags import lookup_erc4626_strategy_tags
from eth_defi.erc_4626.vault_protocol.aave.tags import get_strategy_tags as get_aave_strategy_tags
from eth_defi.erc_4626.vault_protocol.accountable.tags import get_strategy_tags as get_accountable_strategy_tags
from eth_defi.erc_4626.vault_protocol.arcus.tags import get_strategy_tags as get_arcus_strategy_tags
from eth_defi.erc_4626.vault_protocol.alphaprimer.tags import STRATEGY_TAGS as ALPHAPRIMER_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.atoma.tags import STRATEGY_TAGS as ATOMA_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.autopool.tags import STRATEGY_TAGS as AUTOPOOL_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.axis.tags import STRATEGY_TAGS as AXIS_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.barker.tags import get_strategy_tags as get_barker_strategy_tags
from eth_defi.erc_4626.vault_protocol.centrifuge.tags import STRATEGY_TAGS as CENTRIFUGE_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.ember.tags import get_strategy_tags as get_ember_strategy_tags
from eth_defi.erc_4626.vault_protocol.ethena.tags import STRATEGY_TAGS as ETHENA_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.euler.tags import get_strategy_tags as get_euler_strategy_tags
from eth_defi.erc_4626.vault_protocol.fluid.tags import STRATEGY_TAGS as FLUID_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.forty_acres.tags import STRATEGY_TAGS as FORTY_ACRES_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.gains.tags import STRATEGY_TAGS as GAINS_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.gains.tags import get_strategy_tags as get_gains_strategy_tags
from eth_defi.erc_4626.vault_protocol.ipor.tags import STRATEGY_TAGS as IPOR_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.kiloex.tags import STRATEGY_TAGS as KILOEX_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.lagoon.tags import lookup_lagoon_strategy_tags
from eth_defi.erc_4626.vault_protocol.liquid_royalty.tags import STRATEGY_TAGS as LIQUID_ROYALTY_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.morpho.tags import get_strategy_tags as get_morpho_strategy_tags
from eth_defi.erc_4626.vault_protocol.nova_markets.constants import NOVA_MARKETS_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.nova_markets.tags import STRATEGY_TAGS as NOVA_MARKETS_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.pallas.tags import get_strategy_tags as get_pallas_strategy_tags
from eth_defi.erc_4626.vault_protocol.panoptic.tags import STRATEGY_TAGS as PANOPTIC_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.pear.tags import get_pear_strategy_tags
from eth_defi.erc_4626.vault_protocol.plutus.tags import STRATEGY_TAGS as PLUTUS_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.symbiotic.tags import STRATEGY_TAGS as SYMBIOTIC_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.threejane.tags import STRATEGY_TAGS as THREEJANE_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.tori.tags import STRATEGY_TAGS as TORI_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.upshift.tags import STRATEGY_TAGS as UPSHIFT_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.veranta.constants import VERANTA_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.veranta.tags import STRATEGY_TAGS as VERANTA_STRATEGY_TAGS
from eth_defi.erc_4626.vault_protocol.wildcat.tags import get_strategy_tags as get_wildcat_strategy_tags
from eth_defi.erc_4626.vault_protocol.yearn.tags import get_strategy_tags as get_yearn_strategy_tags
from eth_defi.erc_4626.vault_protocol.yieldnest.tags import STRATEGY_TAGS as YIELDNEST_STRATEGY_TAGS
from eth_defi.gmx.tags import STRATEGY_TAGS as GMX_STRATEGY_TAGS
from eth_defi.grvt.tags import get_strategy_tags as get_grvt_strategy_tags
from eth_defi.hibachi.tags import get_strategy_tags as get_hibachi_strategy_tags
from eth_defi.hyperliquid.tags import get_strategy_tags as get_hyperliquid_strategy_tags
from eth_defi.lighter.tags import get_strategy_tags as get_lighter_strategy_tags
from eth_defi.neutral_trade.tags import get_strategy_tags as get_neutral_trade_strategy_tags
from eth_defi.tokenised_fund.securitize.tags import STRATEGY_TAGS as SECURITIZE_STRATEGY_TAGS
from eth_defi.tokenised_fund.spiko.tags import STRATEGY_TAGS as SPIKO_STRATEGY_TAGS
from eth_defi.utils import setup_console_logging
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.podcast_tags import add_podcast_available_tag
from eth_defi.vault.strategy_tag import StrategyTag, lookup_curator_strategy_tags, lookup_strategy_tags
from eth_defi.vault.vaultdb import DEFAULT_VAULT_DATABASE, VaultDatabase, VaultRow
from eth_defi.vault_protocols.migration import MigrationContext

logger = logging.getLogger(__name__)

StrategyTagResolver = Callable[[HexAddress], set[StrategyTag] | None]
NativeStrategyTagResolver = Callable[[str], set[StrategyTag] | None]

# These protocols do not use VaultBase adapters. Their native exporters own
# strategy classifications, including any protocol-specific defaults.
NATIVE_STRATEGY_TAG_RESOLVERS: dict[ERC4626Feature, NativeStrategyTagResolver] = {
    ERC4626Feature.apex_native: get_apex_strategy_tags,
    ERC4626Feature.derive_v3_native: get_derive_v3_strategy_tags,
    ERC4626Feature.grvt_native: get_grvt_strategy_tags,
    ERC4626Feature.hibachi_native: get_hibachi_strategy_tags,
    ERC4626Feature.hypercore_native: get_hyperliquid_strategy_tags,
    ERC4626Feature.lighter_native: get_lighter_strategy_tags,
    ERC4626Feature.neutral_trade_native: get_neutral_trade_strategy_tags,
}

# VaultBase adapters expose the same hook, but some constructors perform
# onchain probes. Resolve their maintained address mappings directly from the
# persisted feature flag instead of constructing an adapter in this metadata
# migration. This order mirrors the branches in
# :func:`eth_defi.erc_4626.classification.create_vault_instance`: an
# unsupported higher-priority adapter must prevent a later resolver from
# classifying the row differently from the scanner.
EVM_ADAPTER_FEATURE_PRIORITY: tuple[ERC4626Feature, ...] = (
    ERC4626Feature.mellow_like,
    ERC4626Feature.enzyme_onyx_like,
    ERC4626Feature.enzyme_blue_like,
    ERC4626Feature.wildcat_like,
    ERC4626Feature.symbiotic_like,
    ERC4626Feature.securitize_like,
    ERC4626Feature.usyc_like,
    ERC4626Feature.franklin_like,
    ERC4626Feature.superstate_like,
    ERC4626Feature.broken,
    ERC4626Feature.ipor_like,
    ERC4626Feature.lagoon_like,
    ERC4626Feature.t3tris_like,
    ERC4626Feature.arcus_like,
    ERC4626Feature.oda_fact_like,
    ERC4626Feature.shift_like,
    ERC4626Feature.midas_like,
    ERC4626Feature.fdit_like,
    ERC4626Feature.kaio_like,
    ERC4626Feature.openeden_like,
    ERC4626Feature.asseto_like,
    ERC4626Feature.ondo_like,
    ERC4626Feature.centrifuge_tranche_like,
    ERC4626Feature.wisdomtree_like,
    ERC4626Feature.libeara_like,
    ERC4626Feature.spiko_like,
    ERC4626Feature.sygnum_like,
    ERC4626Feature.theo_itoken_like,
    ERC4626Feature.wstgbp_like,
    ERC4626Feature.gmx_gm,
    ERC4626Feature.gmx_glv,
    ERC4626Feature.vault_street_like,
    ERC4626Feature.morpho_like,
    ERC4626Feature.morpho_v2_like,
    ERC4626Feature.panoptic_like,
    ERC4626Feature.euler_earn_like,
    ERC4626Feature.euler_like,
    ERC4626Feature.domination_finance_like,
    ERC4626Feature.kiloex_like,
    ERC4626Feature.kiln_metavault_like,
    ERC4626Feature.nova_markets_like,
    ERC4626Feature.gains_like,
    ERC4626Feature.veranta_like,
    ERC4626Feature.ostium_like,
    ERC4626Feature.umami_like,
    ERC4626Feature.plutus_like,
    ERC4626Feature.bulla_like,
    ERC4626Feature.harvest_finance,
    ERC4626Feature.d2_like,
    ERC4626Feature.untangled_like,
    ERC4626Feature.threejane_like,
    ERC4626Feature.pallas_like,
    ERC4626Feature.atoma_like,
    ERC4626Feature.cap_like,
    ERC4626Feature.foxify_like,
    ERC4626Feature.liquid_royalty_like,
    ERC4626Feature.csigma_like,
    ERC4626Feature.spark_like,
    ERC4626Feature.frankencoin_like,
    ERC4626Feature.term_finance_like,
    ERC4626Feature.yearn_morpho_compounder_like,
    ERC4626Feature.yearn_v3_like,
    ERC4626Feature.yearn_tokenised_strategy,
    ERC4626Feature.yearn_compounder_like,
    ERC4626Feature.goat_like,
    ERC4626Feature.aave_like,
    ERC4626Feature.usdai_like,
    ERC4626Feature.autopool_like,
    ERC4626Feature.nashpoint_like,
    ERC4626Feature.alphaprimer_like,
    ERC4626Feature.barker_like,
    ERC4626Feature.llamma_like,
    ERC4626Feature.summer_like,
    ERC4626Feature.silo_like,
    ERC4626Feature.truefi_like,
    ERC4626Feature.superform_like,
    ERC4626Feature.teller_like,
    ERC4626Feature.deltr_like,
    ERC4626Feature.upshift_like,
    ERC4626Feature.sky_like,
    ERC4626Feature.maple_like,
    ERC4626Feature.maple_aqru_like,
    ERC4626Feature.centrifuge_like,
    ERC4626Feature.ethena_like,
    ERC4626Feature.tori_like,
    ERC4626Feature.usdd_like,
    ERC4626Feature.zerolend_like,
    ERC4626Feature.royco_tranche_like,
    ERC4626Feature.royco_like,
    ERC4626Feature.eth_strategy_like,
    ERC4626Feature.yuzu_money_like,
    ERC4626Feature.altura_like,
    ERC4626Feature.spectra_usdn_wrapper_like,
    ERC4626Feature.spectra_erc4626_wrapper_like,
    ERC4626Feature.gearbox_like,
    ERC4626Feature.mainstreet_like,
    ERC4626Feature.yieldfi_like,
    ERC4626Feature.resolv_like,
    ERC4626Feature.curvance_like,
    ERC4626Feature.singularity_like,
    ERC4626Feature.brink_like,
    ERC4626Feature.accountable_like,
    ERC4626Feature.yieldnest_like,
    ERC4626Feature.nest_like,
    ERC4626Feature.secured_finance_like,
    ERC4626Feature.dolomite_like,
    ERC4626Feature.hypurrfi_like,
    ERC4626Feature.fluid_like,
    ERC4626Feature.usdx_money_like,
    ERC4626Feature.nara_like,
    ERC4626Feature.hyperlend_like,
    ERC4626Feature.sentiment_like,
    ERC4626Feature.infinifi_like,
    ERC4626Feature.renalta_like,
    ERC4626Feature.avant_like,
    ERC4626Feature.aarna_like,
    ERC4626Feature.aera_like,
    ERC4626Feature.yo_like,
    ERC4626Feature.frax_staking_like,
    ERC4626Feature.frax_like,
    ERC4626Feature.axis_like,
    ERC4626Feature.hyperdrive_hl_like,
    ERC4626Feature.basevol_like,
    ERC4626Feature.sbold_like,
    ERC4626Feature.ember_like,
    ERC4626Feature.inverse_finance_like,
    ERC4626Feature.forty_acres_like,
    ERC4626Feature.forgeyields_like,
    ERC4626Feature.crystalclear_like,
    ERC4626Feature.pear_like,
)

EVM_STRATEGY_TAG_RESOLVERS: dict[ERC4626Feature, StrategyTagResolver] = {
    ERC4626Feature.alphaprimer_like: partial(lookup_strategy_tags, ALPHAPRIMER_STRATEGY_TAGS),
    ERC4626Feature.veranta_like: partial(lookup_strategy_tags, VERANTA_STRATEGY_TAGS),
    ERC4626Feature.tori_like: partial(lookup_strategy_tags, TORI_STRATEGY_TAGS),
    ERC4626Feature.autopool_like: partial(lookup_strategy_tags, AUTOPOOL_STRATEGY_TAGS),
    ERC4626Feature.fluid_like: partial(lookup_strategy_tags, FLUID_STRATEGY_TAGS),
    ERC4626Feature.forty_acres_like: partial(lookup_strategy_tags, FORTY_ACRES_STRATEGY_TAGS),
    ERC4626Feature.plutus_like: partial(lookup_strategy_tags, PLUTUS_STRATEGY_TAGS),
    ERC4626Feature.gmx_gm: partial(lookup_strategy_tags, GMX_STRATEGY_TAGS),
    ERC4626Feature.gmx_glv: partial(lookup_strategy_tags, GMX_STRATEGY_TAGS),
    ERC4626Feature.arcus_like: get_arcus_strategy_tags,
    ERC4626Feature.symbiotic_like: partial(lookup_strategy_tags, SYMBIOTIC_STRATEGY_TAGS),
    ERC4626Feature.securitize_like: partial(lookup_strategy_tags, SECURITIZE_STRATEGY_TAGS),
    ERC4626Feature.ipor_like: partial(lookup_strategy_tags, IPOR_STRATEGY_TAGS),
    ERC4626Feature.spiko_like: partial(lookup_strategy_tags, SPIKO_STRATEGY_TAGS),
    ERC4626Feature.morpho_like: get_morpho_strategy_tags,
    ERC4626Feature.morpho_v2_like: get_morpho_strategy_tags,
    ERC4626Feature.panoptic_like: partial(lookup_strategy_tags, PANOPTIC_STRATEGY_TAGS),
    ERC4626Feature.euler_earn_like: get_euler_strategy_tags,
    ERC4626Feature.euler_like: get_euler_strategy_tags,
    ERC4626Feature.domination_finance_like: partial(lookup_strategy_tags, GAINS_STRATEGY_TAGS),
    ERC4626Feature.kiloex_like: partial(lookup_strategy_tags, KILOEX_STRATEGY_TAGS),
    ERC4626Feature.nova_markets_like: partial(lookup_strategy_tags, NOVA_MARKETS_STRATEGY_TAGS),
    ERC4626Feature.gains_like: partial(lookup_strategy_tags, GAINS_STRATEGY_TAGS),
    ERC4626Feature.ostium_like: partial(lookup_strategy_tags, GAINS_STRATEGY_TAGS),
    ERC4626Feature.atoma_like: partial(lookup_strategy_tags, ATOMA_STRATEGY_TAGS),
    ERC4626Feature.liquid_royalty_like: partial(lookup_strategy_tags, LIQUID_ROYALTY_STRATEGY_TAGS),
    ERC4626Feature.threejane_like: partial(lookup_strategy_tags, THREEJANE_STRATEGY_TAGS),
    ERC4626Feature.aave_like: get_aave_strategy_tags,
    ERC4626Feature.upshift_like: partial(lookup_strategy_tags, UPSHIFT_STRATEGY_TAGS),
    ERC4626Feature.centrifuge_like: partial(lookup_strategy_tags, CENTRIFUGE_STRATEGY_TAGS),
    ERC4626Feature.ethena_like: partial(lookup_strategy_tags, ETHENA_STRATEGY_TAGS),
    ERC4626Feature.axis_like: partial(lookup_strategy_tags, AXIS_STRATEGY_TAGS),
    ERC4626Feature.yieldnest_like: partial(lookup_strategy_tags, YIELDNEST_STRATEGY_TAGS),
    ERC4626Feature.enzyme_onyx_like: get_enzyme_strategy_tags,
    ERC4626Feature.enzyme_blue_like: get_enzyme_strategy_tags,
    ERC4626Feature.wildcat_like: get_wildcat_strategy_tags,
}

#: Newly supported address-only mappings must preserve other persisted rows.
REVIEWED_ADDRESS_STRATEGY_FEATURES: frozenset[ERC4626Feature] = frozenset(
    {
        ERC4626Feature.veranta_like,
        ERC4626Feature.autopool_like,
        ERC4626Feature.fluid_like,
        ERC4626Feature.forty_acres_like,
        ERC4626Feature.plutus_like,
        ERC4626Feature.gmx_gm,
        ERC4626Feature.gmx_glv,
        ERC4626Feature.threejane_like,
    }
)


@dataclass(slots=True, frozen=True)
class StrategyTagUpdate:
    """Describe one changed persisted strategy-tag set."""

    #: Vault identity in the metadata pickle.
    spec: VaultSpec

    #: Protocol display name stored in the row.
    protocol: str

    #: Tags before the migration, or ``None`` when missing.
    old_tags: frozenset[StrategyTag] | None

    #: Tags returned by the current adapter or native resolver.
    new_tags: frozenset[StrategyTag] | None

    #: Resolver source used to calculate the new value.
    source: str


@dataclass(slots=True, frozen=True)
class StrategyTagMigrationResult:
    """Summarise a strategy-tag migration run."""

    #: Number of metadata rows examined.
    inspected_rows: int

    #: Number of rows that were or would be changed.
    updated_rows: int

    #: Rows that could not be resolved because required persisted metadata was missing or invalid.
    skipped_rows: int

    #: Rows containing legacy or malformed persisted tag values.
    invalid_tag_rows: int

    #: Detailed changed rows in database iteration order.
    updates: tuple[StrategyTagUpdate, ...]

    #: Backup made before an apply run, if any.
    backup_path: Path | None


def parse_boolean_env(value: str | None, *, default: bool) -> bool:
    """Parse a strict boolean environment value.

    :param value:
        Environment value, or ``None`` when unset.
    :param default:
        Value used when the variable is unset.
    :return:
        Parsed boolean value.
    :raises ValueError:
        If a configured value is not recognised.
    """

    if value is None:
        return default
    normalised = value.strip().casefold()
    if normalised in {"1", "true", "yes", "on"}:
        return True
    if normalised in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Expected a boolean environment value, got {value!r}")


def create_backup_path(vault_db_path: Path) -> Path:
    """Choose an unused sibling path for a metadata-pickle backup.

    :param vault_db_path:
        Existing metadata pickle to protect before writing.
    :return:
        Non-existing sibling backup path.
    """

    backup_path = vault_db_path.with_suffix(".pickle.bak-strategy-tags")
    if not backup_path.exists():
        return backup_path

    backup_index = 1
    while True:
        indexed_backup_path = Path(f"{backup_path}.{backup_index}")
        if not indexed_backup_path.exists():
            return indexed_backup_path
        backup_index += 1


def normalise_persisted_strategy_tags(value: object) -> tuple[set[StrategyTag] | None, bool]:
    """Convert a legacy persisted tag collection to enum members.

    :param value:
        Value read from ``VaultRow['_strategy_tags']``.
    :return:
        A normalised mutable set (or ``None`` for missing strategy information)
        and a flag indicating whether the persisted value already uses the
        canonical ``set[StrategyTag]`` schema.
    """

    if value is None:
        return None, True
    if not isinstance(value, (set, frozenset, list, tuple)):
        return None, False

    tags: set[StrategyTag] = set()
    canonical = isinstance(value, set)
    for tag in value:
        if isinstance(tag, StrategyTag):
            tags.add(tag)
            continue
        canonical = False
        try:
            tags.add(StrategyTag(str(tag)))
        except (TypeError, ValueError):
            # The caller reports and rewrites non-canonical rows when a
            # maintained resolver is available.
            continue
    return tags, canonical


def resolve_strategy_tags(spec: VaultSpec, row: VaultRow) -> tuple[set[StrategyTag] | None, str] | None:
    """Resolve current strategy tags from one persisted vault row.

    :param spec:
        Vault identity from the database mapping.
    :param row:
        Persisted metadata row.
    :return:
        ``(tags, source)`` when the row can be resolved, or ``None`` when the
        row lacks usable detection metadata or a maintained resolver.
    """

    curator_tags = lookup_curator_strategy_tags(spec.chain_id, spec.vault_address)
    detection = row.get("_detection_data")
    if not isinstance(detection, ERC4262VaultDetection):
        return None

    protocol_name = get_vault_protocol_name(detection.features)
    native_feature = next((feature for feature in NATIVE_STRATEGY_TAG_RESOLVERS if feature in detection.features), None)
    native_resolver = NATIVE_STRATEGY_TAG_RESOLVERS.get(native_feature) if native_feature is not None else None
    if native_resolver is not None:
        native_tags = native_resolver(spec.vault_address)
        # Derive's mapping covers reviewed vaults only. Preserve tags on other rows.
        if native_feature == ERC4626Feature.derive_v3_native and native_tags is None and curator_tags is None:
            return None
        tags = native_tags | (curator_tags or set()) if native_tags is not None else curator_tags
        return tags, f"{protocol_name} native resolver"

    evm_feature = next((feature for feature in EVM_ADAPTER_FEATURE_PRIORITY if feature in detection.features), None)
    if evm_feature is None:
        generic_tags = lookup_erc4626_strategy_tags(spec.chain_id, spec.vault_address)
        if generic_tags is not None:
            return generic_tags | (curator_tags or set()), f"{protocol_name} generic wrapper resolver"
        if curator_tags is not None:
            return curator_tags, f"{protocol_name} curator tag resolver"
        # Do not clear a manually persisted classification merely because this
        # migration has not yet learned about the adapter.
        return None

    if evm_feature == ERC4626Feature.lagoon_like:
        lagoon_tags = lookup_lagoon_strategy_tags(spec.chain_id, spec.vault_address)
        if lagoon_tags is None and curator_tags is None:
            return None
        return (lagoon_tags or set()) | (curator_tags or set()), f"{protocol_name} chain-aware tag resolver"

    if evm_feature == ERC4626Feature.accountable_like:
        accountable_tags = get_accountable_strategy_tags(spec.chain_id, spec.vault_address)
        if accountable_tags is None and curator_tags is None:
            return None
        return (accountable_tags or set()) | (curator_tags or set()), f"{protocol_name} chain-aware tag resolver"

    if evm_feature == ERC4626Feature.ember_like:
        ember_tags = get_ember_strategy_tags(spec.chain_id, spec.vault_address)
        if ember_tags is None and curator_tags is None:
            return None
        return (ember_tags or set()) | (curator_tags or set()), f"{protocol_name} chain-aware tag resolver"

    if evm_feature == ERC4626Feature.barker_like:
        adapter_tags = get_barker_strategy_tags(spec.chain_id, spec.vault_address)
        if adapter_tags is None and curator_tags is None:
            return None
        return (adapter_tags or set()) | (curator_tags or set()), f"{protocol_name} chain-aware tag resolver"

    if evm_feature == ERC4626Feature.pallas_like:
        pallas_tags = get_pallas_strategy_tags(spec.chain_id, spec.vault_address)
        # Only reviewed deployments are mapped. Preserve tags on other Pallas rows.
        if pallas_tags is None and curator_tags is None:
            return None
        return (pallas_tags or set()) | (curator_tags or set()), f"{protocol_name} chain-aware tag resolver"

    if evm_feature == ERC4626Feature.pear_like:
        pear_tags = get_pear_strategy_tags(spec.chain_id, spec.vault_address)
        if pear_tags is None and curator_tags is None:
            return None
        return (pear_tags or set()) | (curator_tags or set()), f"{protocol_name} chain-aware tag resolver"

    if evm_feature == ERC4626Feature.yearn_v3_like:
        yearn_tags = get_yearn_strategy_tags(spec.chain_id, spec.vault_address) or lookup_erc4626_strategy_tags(spec.chain_id, spec.vault_address)
        if yearn_tags is None and curator_tags is None:
            return None
        return (yearn_tags or set()) | (curator_tags or set()), f"{protocol_name} chain-aware tag resolver"

    evm_resolver = EVM_STRATEGY_TAG_RESOLVERS.get(evm_feature)
    if evm_resolver is None:
        if evm_feature == ERC4626Feature.yearn_compounder_like:
            generic_tags = lookup_erc4626_strategy_tags(spec.chain_id, spec.vault_address)
            if generic_tags is not None:
                return generic_tags | (curator_tags or set()), f"{protocol_name} generic wrapper resolver"
        if curator_tags is not None:
            return curator_tags, f"{protocol_name} curator tag resolver"
        # The scanner will instantiate the higher-priority adapter, but this
        # migration deliberately does not construct adapters or make RPC calls.
        # Preserve any existing manual tags until a direct resolver is added.
        return None

    if evm_feature in {ERC4626Feature.gains_like, ERC4626Feature.ostium_like, ERC4626Feature.domination_finance_like}:
        adapter_tags = get_gains_strategy_tags(spec.chain_id, spec.vault_address)
    elif evm_feature in {ERC4626Feature.morpho_like, ERC4626Feature.morpho_v2_like}:
        adapter_tags = get_morpho_strategy_tags(spec.vault_address, spec.chain_id)
    elif evm_feature == ERC4626Feature.veranta_like:
        adapter_tags = evm_resolver(spec.vault_address) if spec.chain_id == VERANTA_CHAIN_ID else None
    elif evm_feature == ERC4626Feature.nova_markets_like:
        adapter_tags = evm_resolver(spec.vault_address) if spec.chain_id == NOVA_MARKETS_CHAIN_ID else None
    else:
        adapter_tags = evm_resolver(spec.vault_address)
    if adapter_tags is None and curator_tags is None and evm_feature in REVIEWED_ADDRESS_STRATEGY_FEATURES:
        # No classification was reviewed for this address. Adding a resolver
        # must not erase independently maintained historical metadata.
        return None
    if curator_tags is not None:
        adapter_tags = (adapter_tags or set()) | curator_tags
    return adapter_tags, f"{protocol_name} tag resolver"


def collect_strategy_tag_updates(vault_db: VaultDatabase) -> tuple[tuple[StrategyTagUpdate, ...], int, int]:
    """Find rows whose persisted tags differ from current adapter classifications.

    :param vault_db:
        Loaded vault metadata database.
    :return:
        Changed rows, unresolved rows, and rows containing legacy tag values.
    """

    updates: list[StrategyTagUpdate] = []
    skipped_rows = 0
    invalid_tag_rows = 0
    for spec, row in vault_db.rows.items():
        try:
            current_tags, persisted_tags_canonical = normalise_persisted_strategy_tags(row.get("_strategy_tags"))
            if not persisted_tags_canonical:
                invalid_tag_rows += 1
                logger.warning("Found legacy or malformed strategy tags for %s", spec.as_string_id())
            resolved = resolve_strategy_tags(spec, row)
        except (AttributeError, ImportError, KeyError, TypeError, ValueError, RuntimeError) as error:
            logger.warning("Could not resolve strategy tags for %s: %s", spec.as_string_id(), error)
            skipped_rows += 1
            continue

        if resolved is None:
            logger.debug("Skipping %s: strategy-tag resolver is unavailable", spec.as_string_id())
            skipped_rows += 1
            continue

        new_tags, source = resolved
        new_tags = add_podcast_available_tag(spec.chain_id, spec.vault_address, new_tags)
        normalised_new_tags = None if new_tags is None else set(new_tags)
        if persisted_tags_canonical and current_tags == normalised_new_tags:
            continue

        updates.append(
            StrategyTagUpdate(
                spec=spec,
                protocol=row.get("Protocol", ""),
                old_tags=None if current_tags is None else frozenset(current_tags),
                new_tags=None if normalised_new_tags is None else frozenset(normalised_new_tags),
                source=source,
            )
        )

    return tuple(updates), skipped_rows, invalid_tag_rows


def stage_hyperliquid_strategy_tags(context: MigrationContext, targets: tuple[VaultSpec, ...]) -> None:
    """Stage current strategy tags for reviewed Hyperliquid deployments.

    Validate the protocol evidence for every present target before staging tag
    changes. The runner manages preview, backups and atomic persistence.

    :param context: Guarded migration attempt and shared metadata database.
    :param targets: Fixed Hypercore deployments listed by the numbered migration.
    :return: ``None`` after staging changes and reporting missing deployments.
    :raises ValueError: If a target lacks Hyperliquid identity or resolvable tags.
    """
    database = context.metadata()
    target_rows = {spec: database.rows[spec] for spec in targets if spec in database.rows}
    for spec, row in target_rows.items():
        detection = row.get("_detection_data")
        if row.get("Protocol") != "Hyperliquid" or not isinstance(detection, ERC4262VaultDetection) or ERC4626Feature.hypercore_native not in detection.features:
            raise ValueError(f"Target {spec.as_string_id()} is not classified as Hyperliquid native")

    updates, skipped, invalid = collect_strategy_tag_updates(VaultDatabase(rows=target_rows))
    if skipped or any(update.new_tags is None for update in updates):
        message = "Could not resolve strategy tags for all reviewed Hyperliquid vaults"
        raise ValueError(message)

    for update in updates:
        database.rows[update.spec]["_strategy_tags"] = set(update.new_tags)

    context.report(
        inspected_rows=len(target_rows),
        missing_specs=[spec.as_string_id() for spec in targets if spec not in target_rows],
        updated_fields=len(updates),
        legacy_tag_rows=invalid,
    )


def migrate_vault_strategy_tags(
    vault_db_path: Path = DEFAULT_VAULT_DATABASE,
    *,
    dry_run: bool,
) -> StrategyTagMigrationResult:
    """Recalculate strategy tags across the persisted vault metadata database.

    The migration is idempotent. It updates only ``_strategy_tags`` and makes
    a non-overwriting sibling backup before the first apply write.

    :param vault_db_path:
        Existing vault metadata pickle to inspect and optionally update.
    :param dry_run:
        Report changes without modifying the pickle when ``True``.
    :return:
        Counts, changed rows, and backup information.
    """

    vault_db = VaultDatabase.read(vault_db_path)
    updates, skipped_rows, invalid_tag_rows = collect_strategy_tag_updates(vault_db)
    backup_path: Path | None = None

    if not dry_run and updates:
        backup_path = create_backup_path(vault_db_path)
        logger.info("Creating vault metadata backup at %s", backup_path)
        shutil.copy2(vault_db_path, backup_path)
        for update in updates:
            vault_db.rows[update.spec]["_strategy_tags"] = None if update.new_tags is None else set(update.new_tags)
        vault_db.write(vault_db_path)
        logger.info("Updated %d strategy-tag rows in %s", len(updates), vault_db_path)

    return StrategyTagMigrationResult(
        inspected_rows=len(vault_db.rows),
        updated_rows=len(updates),
        skipped_rows=skipped_rows,
        invalid_tag_rows=invalid_tag_rows,
        updates=updates,
        backup_path=backup_path,
    )


def _format_tags(tags: frozenset[StrategyTag] | None) -> str:
    """Format tags for the operator-facing migration table."""

    if tags is None:
        return "<missing>"
    return ", ".join(sorted(tag.value for tag in tags)) or "<none>"


def main() -> None:
    """Run the strategy-tag migration from environment configuration."""

    setup_console_logging(default_log_level=os.environ.get("LOG_LEVEL", "info"))
    vault_db_path = Path(os.environ.get("VAULT_DB_PATH", str(DEFAULT_VAULT_DATABASE))).expanduser()
    dry_run = parse_boolean_env(os.environ.get("DRY_RUN"), default=True)
    if not vault_db_path.exists():
        raise FileNotFoundError(f"Vault database not found: {vault_db_path}")

    result = migrate_vault_strategy_tags(vault_db_path, dry_run=dry_run)
    if result.updates:
        print(
            tabulate(
                [
                    [
                        update.spec.chain_id,
                        update.spec.vault_address,
                        update.protocol,
                        _format_tags(update.old_tags),
                        _format_tags(update.new_tags),
                        update.source,
                    ]
                    for update in result.updates
                ],
                headers=["chain", "address", "protocol", "old tags", "new tags", "source"],
                tablefmt="simple",
            )
        )

    print(f"Inspected {result.inspected_rows:,} vault rows, updated {result.updated_rows:,}, skipped {result.skipped_rows:,} unresolved rows, encountered {result.invalid_tag_rows:,} legacy-tag rows.")
    if dry_run:
        print("Dry run - no changes written.")
    elif result.backup_path:
        print(f"Backup: {result.backup_path}")
