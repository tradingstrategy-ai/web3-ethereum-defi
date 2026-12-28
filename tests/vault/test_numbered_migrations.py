"""Exercise the complete October repair batch on isolated persisted metadata."""

import datetime
import os
import pickle
import runpy
from collections.abc import Callable, Sequence
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from eth_typing import HexAddress
from web3 import Web3

from eth_defi.derive.v3_constants import DERIVE_V3_CHAIN_ID, make_derive_v3_vault_address
from eth_defi.erc_4626 import classification
from eth_defi.erc_4626 import scan as vault_scan
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.arcadia import offchain_metadata as arcadia
from eth_defi.erc_4626.vault_protocol.buoy.deployments import BUOY_REVIEW_BLOCK, BUOY_REVIEWED_LEADS
from eth_defi.erc_4626.vault_protocol.buoy.vault import BuoyVault
from eth_defi.erc_4626.vault_protocol.ember.vault import EmberVault
from eth_defi.erc_4626.vault_protocol.flying_tulip.constants import FLYING_TULIP_SSFTUSD_DESCRIPTION, FLYING_TULIP_SSFTUSD_NOTES, FLYING_TULIP_SSFTUSD_SHORT_DESCRIPTION
from eth_defi.erc_4626.vault_protocol.gains.metadata import REVIEWED_GAINS_VAULTS
from eth_defi.erc_4626.vault_protocol.gains.vault import BASE_GTRADE_USDC, GainsHistoricalReader, GainsVault
from eth_defi.erc_4626.vault_protocol.ipor.vault import IPORVault
from eth_defi.erc_4626.vault_protocol.nova_markets.constants import NOVA_POOL_ADDRESS
from eth_defi.erc_4626.vault_protocol.nova_markets.vault import NovaMarketsVault
from eth_defi.erc_4626.vault_protocol.plutus.vault import PlutusVault
from eth_defi.erc_4626.vault_protocol.shift_defi.constants import SHIFT_DEFI_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.shift_defi.historical import ShiftDeFiHistoricalReader
from eth_defi.erc_4626.vault_protocol.upshift.vault import UpshiftVault
from eth_defi.erc_4626.vault_protocol.veranta.constants import VERANTA_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.veranta.vault import VerantaVault
from eth_defi.hyperliquid import tags as hyperliquid_tags
from eth_defi.hypersync import hypersync_timestamp
from eth_defi.hypersync import utils as hypersync_utils
from eth_defi.lighter import tags as lighter_tags
from eth_defi.neutral_trade import metrics as neutral_trade_metrics
from eth_defi.neutral_trade.api import parse_vault
from eth_defi.provider import broken_provider, multi_provider
from eth_defi.provider import env as provider_env
from eth_defi.testing.mellow_native import CURSOR as MELLOW_CURSOR
from eth_defi.testing.mellow_native import LAST as MELLOW_LAST_BLOCK
from eth_defi.testing.mellow_native import build_legacy_mellow_native_eth_rows
from eth_defi.token import NATIVE_ASSET_ADDRESS
from eth_defi.vault import post_processing
from eth_defi.vault.base import RedemptionRequestObservation, VaultBase, VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.flag import BAD_FLAGS, MISSING_IN_PROTOCOL_FRONTEND, VaultFlag, get_notes
from eth_defi.vault.handwritten_metadata import ACCOUNTABLE_HANDWRITTEN_VAULT_METADATA, ALPHAPING_IPOR_VAULT_METADATA, ALPHAPING_VAULT_METADATA, NEUTRAL_AUTOPILOT_NOTE, NEUTRAL_AUTOPILOT_VAULT_METADATA, TRAVESSIA_TAURI_VAULT_METADATA
from eth_defi.vault.monad_native import MONAD_NATIVE_REPAIR_VAULTS, MONAD_UNVERIFIED_NATIVE_VAULT, monad_native_price_holds
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols import migration as runner
from eth_defi.vault_protocols.repairs import dense_timestamps, flying_tulip, price_backfill, timestamp_storage, vault_onboarding, veranta, wildcat

FT = VaultSpec(1, "0x232128844e5af56fd4b3f8bf97e08ab477282ab5")
NOVA = VaultSpec(42161, NOVA_POOL_ADDRESS)
WRAPPED = VaultSpec(999, "0x06fd9d03b3d0f18e4919919b72d30c582f0a97e5")
ARCADIA = VaultSpec(4663, "0xa5e1e1f92a244f192943899eb5810e2bab372ea4")
#: Gearbox deployment required by migration 025.
EDGE_ULTRAYIELD = VaultSpec(143, "0x6b343f7b797f1488aa48c49d540690f2b2c89751")
#: Lagoon test deployment excluded by migration 153.
LAGOON_BASE_TEST = VaultSpec(8453, "0xd8c01557b5a3565a3a188474c54f6d38d243a732")
#: 3Jane tranche deployments reviewed by migrations 029 and 146.
THREEJANE_TRANCHES = (VaultSpec(1, "0x056b269eb1f75477a8666ae8c7fe01b64dd55ecc"), VaultSpec(1, "0xf689555121e529ff0463e191f9bd9d1e496164a7"))
#: Centrifuge route with the stale JAAA price reviewed by migration 147.
STALE_JAAA_ROUTE = VaultSpec(1, "0xe9d1f733f406d4bbbdfac6d4cfcd2e13a6ee1d01")
#: Plutus vault reviewed by migration 108.
PLUTUS_HEDGE = VaultSpec(42161, "0x58bfc95a864e18e8f3041d2fcd3418f48393fe6a")
#: Native perp DEX vaults reviewed by migration 071.
MARTINGALE_HYPERCORE = VaultSpec(9999, "0x490af7d4a048a81db0f677517ed6373565b42349")
MARTINGALE_LIGHTER = VaultSpec(9998, "lighter-pool-281474976552443")
PMALT_LIGHTER = VaultSpec(9998, "lighter-pool-281474976552918")


#: Peapods deployments required by migration 036.
PEAPODS_USDC = tuple(VaultSpec(8453, address) for address in ("0x2e5109aa82a4ebcc776e89abeb68f5d0b91ccea1", "0x53ce611b5477997972dad83585a0ad5cb56f433b"))

#: Peapods metavault deployment required by migration 105.
PEAPODS_USDC_METAVAULT = VaultSpec(8453, "0x0887354c58af4392f6012c8cb96354342912902c")
PEAPODS_USDC_73 = VaultSpec(8453, "0xf0de996292a195dbb5fc94ff1899781c874a9750")
PEAPODS_USDC_200 = VaultSpec(8453, "0x3e681f4a56c10d98757af0ead523978cbd25c841")


#: Llama Lend market onboarded by migration 082.
LLAMA_LEND_WSTGBP = VaultSpec(1, "0xe279c1c1c246b6f8f32c55b7820c2164151c5570")

#: Liquid USDC deployment onboarded by migration 111.
SHIFT_DEFI_LIQUID_USDC = VaultSpec(1, SHIFT_DEFI_VAULT_ADDRESS)

#: Euler deployment required by migration 040.
K3_CLUSTER = VaultSpec(43114, "0x6fc9b3a52944a577cd8971fd8fde0819001bc595")

#: Reviewed underlying identities for the fixed valuation-warning migration.
VALUATION_TARGETS = runpy.run_path(str(Path(__file__).parents[2] / "migration/scripts/049-reviewed-vault-valuations.py"))["TARGETS"]

#: Existing Lagoon and Morpho deployments required by the Sigma Labs backfill.
SIGMA_BACKFILL_SPECS = {target.as_spec() for target in runpy.run_path(str(Path(__file__).parents[2] / "migration/scripts/104-sigma-labs-price-backfill.py"))["TARGETS"]}

#: The seven previously unidentified vaults refreshed by migration 114.
EMBER_RECLASSIFICATION_SPECS = runpy.run_path(str(Path(__file__).parents[2] / "migration/scripts/114-ember-vault-classification.py"))["TARGETS"]


def test_reviewed_valuation_refresh(tmp_path: Path) -> None:
    """Persist exclusions and non-blacklisting reviews without touching other data.

    Exercise preview isolation, preservation of existing warnings and cached
    fields, case-insensitive underlying matching and apply idempotence.

    :param tmp_path: Isolated pipeline directory.
    :return: ``None`` after verifying staged and persisted classifications.
    """
    rows = {spec: {"Protocol": "ERC-4626", "_denomination_token": {"address": asset.upper()}, "_flags": {VaultFlag.deposit}, "_notes": "Old note", "custom": 123} for spec, asset in VALUATION_TARGETS}
    other = VaultSpec(8453, VALUATION_TARGETS[0][0].vault_address)
    rows[other] = {"_notes": "Preserve unrelated chain", "custom": 456}
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows).write(path)
    original = path.read_bytes()
    migration = next(spec for spec in runner.discover_migrations() if spec.number == 49)
    context = runner.MigrationContext(tmp_path, True, script_name=migration.name)
    runner._execute(migration, context)
    updated = context.metadata().rows
    reviews = {"0x182b06a514c29d07384838883efc02c8f0431b42", "0x7437ac81457fa98ffb2d0c8f9943ecfe4813e2f1"}
    for spec, _ in VALUATION_TARGETS:
        expected = VaultFlag.review_needed if spec.vault_address in reviews else VaultFlag.misleading_valuation
        assert updated[spec]["_flags"] == {VaultFlag.deposit, expected}
        assert bool(updated[spec]["_flags"] & BAD_FLAGS) == (spec.vault_address not in reviews)
        assert updated[spec]["_notes"] == get_notes(spec.vault_address, chain_id=spec.chain_id)
        assert {key: value for key, value in updated[spec].items() if key not in {"_flags", "_notes"}} == {key: value for key, value in rows[spec].items() if key not in {"_flags", "_notes"}}
    assert updated[other] == rows[other]
    assert context.other_data["changed_rows"] == len(VALUATION_TARGETS)
    assert context.other_data["updated_fields"] == 2 * len(VALUATION_TARGETS)
    assert path.read_bytes() == original
    applied = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, applied)
    assert VaultDatabase.read(path).rows == context.metadata().rows
    repeated = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, repeated)
    assert repeated.other_data["changed_rows"] == 0
    assert repeated.other_data["updated_fields"] == 0


@pytest.mark.parametrize("problem", ["missing", "wrong_address", "missing_token", "null_address"])
def test_reviewed_valuation_refresh_rejects_conflicting_inventory(tmp_path: Path, problem: str) -> None:
    """Validate the complete inventory before changing any staged row.

    A missing final deployment or conflicting underlying must fail without
    partially updating earlier targets or their persisted metadata.

    :param tmp_path: Isolated pipeline directory.
    :param problem: Missing target, conflicting address or malformed token data.
    :return: ``None`` after verifying validation and unchanged data.
    """
    rows = {spec: {"_denomination_token": {"address": asset}} for spec, asset in VALUATION_TARGETS}
    last = VALUATION_TARGETS[-1][0]
    if problem == "missing":
        del rows[last]
    elif problem == "wrong_address":
        rows[last]["_denomination_token"]["address"] = "0x0000000000000000000000000000000000000001"
    elif problem == "missing_token":
        rows[last]["_denomination_token"] = None
    else:
        rows[last]["_denomination_token"]["address"] = None
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows).write(path)
    original = path.read_bytes()
    migration = next(spec for spec in runner.discover_migrations() if spec.number == 49)
    context = runner.MigrationContext(tmp_path, True, script_name=migration.name)
    with pytest.raises(ValueError, match="missing|Unexpected underlying"):
        runner._execute(migration, context)
    assert context.metadata().rows == rows
    assert path.read_bytes() == original


def detection(spec: VaultSpec, feature: ERC4626Feature) -> ERC4262VaultDetection:
    """Build stable discovery evidence for scanner compatibility assertions.

    :param spec: Deployment identity.
    :param feature: Original detected feature.
    :return: Detection with preserved counters and start boundary.
    """
    return ERC4262VaultDetection(spec.chain_id, spec.vault_address, 42, datetime.datetime(2026, 9, 1), {feature}, datetime.datetime(2026, 10, 1), 27, 1)


def test_systemic_strategy_tag_refresh(tmp_path: Path) -> None:
    """Refresh only the reviewed native row and preserve preview isolation.

    Exercise persistence and idempotence without RPC access, including a
    same-address EVM row outside the synthetic Hypercore chain.

    :param tmp_path: Isolated pipeline directory.
    :return: ``None`` after checking the staged and persisted rows.
    """
    target = VaultSpec(9999, "0x07fd993f0fa3a185f7207adccd29f7a87404689d")
    other_chain = VaultSpec(999, target.vault_address)
    old_tags = {StrategyTag.directional_trading, StrategyTag.grid_trading, StrategyTag.perpetual_futures}
    original_row = {"Protocol": "Hyperliquid", "_strategy_tags": old_tags, "_notes": "Preserve notes", "_detection_data": detection(target, ERC4626Feature.hypercore_native)}
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows={target: original_row, other_chain: {"_strategy_tags": old_tags}}).write(path)
    original_bytes = path.read_bytes()
    migration = next(spec for spec in runner.discover_migrations() if spec.number == 41)
    context = runner.MigrationContext(tmp_path, True, script_name=migration.name)
    runner._execute(migration, context)
    # An installation replaying migration 041 uses the current tag registry.
    expected_row = original_row | {"_strategy_tags": old_tags | {StrategyTag.algorithmic_trading, StrategyTag.high_frequency_high_win_rate, StrategyTag.long_short_portfolio, StrategyTag.leveraged_portfolio, StrategyTag.portfolio_3x}}
    assert context.metadata().rows[target] == expected_row
    assert context.metadata().rows[other_chain] == {"_strategy_tags": old_tags}
    assert context.other_data["changed_rows"] == 1
    assert path.read_bytes() == original_bytes
    applied = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, applied)
    assert VaultDatabase.read(path).rows == context.metadata().rows
    repeated = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, repeated)
    assert repeated.other_data["changed_rows"] == 0


@pytest.mark.parametrize("missing", [True, False])
def test_systemic_strategy_tag_refresh_guards(tmp_path: Path, missing: bool) -> None:
    """Report an absent target and reject conflicting detection without writes.

    The migration must not invent a missing vault or reclassify an EVM row.

    :param tmp_path: Isolated pipeline directory.
    :param missing: Whether the target is absent rather than misclassified.
    :return: ``None`` after checking the report or validation error.
    """
    target = VaultSpec(9999, "0x07fd993f0fa3a185f7207adccd29f7a87404689d")
    rows = {} if missing else {target: {"_detection_data": detection(target, ERC4626Feature.threejane_like)}}
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows).write(path)
    original = path.read_bytes()
    migration = next(spec for spec in runner.discover_migrations() if spec.number == 41)
    context = runner.MigrationContext(tmp_path, True, script_name=migration.name)
    if missing:
        runner._execute(migration, context)
        assert context.other_data["missing_specs"] == [target.as_string_id()]
        assert context.other_data["changed_rows"] == 0
    else:
        with pytest.raises(ValueError, match="not a native Hyperliquid vault"):
            runner._execute(migration, context)
    assert path.read_bytes() == original


def test_steady_wealth_builder_grid_tag_removal(tmp_path: Path) -> None:
    """Remove Grid trading from the Lighter pool and preserve its other tags.

    Exercise the numbered migration against a stored row that still has the
    obsolete tag.

    :param tmp_path: Isolated pipeline directory.
    :return: None after checking the staged and persisted metadata.
    """
    expected_tags = lighter_tags.get_strategy_tags(MARTINGALE_LIGHTER.vault_address)
    old_tags = expected_tags | {StrategyTag.grid_trading}
    target_row = {
        "Protocol": "Lighter",
        "_detection_data": detection(MARTINGALE_LIGHTER, ERC4626Feature.lighter_native),
        "_strategy_tags": old_tags,
        "_notes": "Preserve notes",
    }
    other_row = {"_strategy_tags": {StrategyTag.grid_trading}}
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows={MARTINGALE_LIGHTER: target_row, PMALT_LIGHTER: other_row}).write(path)
    original = path.read_bytes()
    migration = next(spec for spec in runner.discover_migrations() if spec.number == 95)
    context = runner.MigrationContext(tmp_path, True, script_name=migration.name)
    runner._execute(migration, context)

    expected_rows = {MARTINGALE_LIGHTER: target_row | {"_strategy_tags": expected_tags}, PMALT_LIGHTER: other_row}
    assert context.metadata().rows == expected_rows
    assert context.other_data["changed_rows"] == 1
    assert path.read_bytes() == original
    applied = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, applied)
    assert VaultDatabase.read(path).rows == context.metadata().rows
    repeated = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, repeated)
    assert repeated.other_data["changed_rows"] == 0


#: Both the full batch and individual previews need every reviewed deployment.
ILLIQUID_VAULT_MIGRATIONS = (
    (
        "136-lista-vaults-illiquid.py",
        (
            (VaultSpec(56, "0x02a5ca3a749855d1002a78813e679584a96646d0"), "Euler", "99.9%"),
            (VaultSpec(56, "0x6402d64f035e18f9834591d3b994dfe41a0f162d"), "Euler", "0.20 USDT"),
        ),
        {VaultFlag.deposit},
    ),
    (
        "137-reviewed-lending-vaults-illiquid.py",
        (
            (VaultSpec(8453, "0x3ec4a293fb906dd2cd440c20decb250def141df1"), "Arcadia Finance", "owed by borrowers"),
            (VaultSpec(10, "0x3ec4a293fb906dd2cd440c20decb250def141df1"), "Arcadia Finance", "owed by borrowers"),
            (VaultSpec(143, "0xad4aa2a713fb86fbb6b60de2af9e32a11db6abf2"), "Curvance", "80,085 AUSD"),
        ),
        {VaultFlag.deposit},
    ),
    (
        "138-alphagrowth-base-rwa-illiquid.py",
        ((VaultSpec(8453, "0x4c1aeda9b43efcf1da1d1755b18802aabe90f61e"), "Euler", "466,557 USDC"),),
        {VaultFlag.deposit, VaultFlag.review_needed},
    ),
    (
        "150-euler-earn-illiquid.py",
        (
            (VaultSpec(146, "0x94e84f3a18a9f318a2915058d4f49c3565bc935e"), "Euler", "589 USDC"),
            (VaultSpec(43114, "0xddee006f6f0b2eab40531b82be9e5c7cf7ec4ca9"), "Euler", "Silo market 138"),
        ),
        {VaultFlag.deposit},
    ),
)


@pytest.fixture
def batch_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create reviewed inventories and unrelated records without real provider calls."""
    monkeypatch.delenv("VAULT_DB", raising=False)
    monkeypatch.delenv("VAULT_DB_PATH", raising=False)
    rows = {VaultSpec(chain, address): {"Protocol": "Gains Network", "_detection_data": detection(VaultSpec(chain, address), ERC4626Feature.gains_like)} for chain, address in REVIEWED_GAINS_VAULTS}
    for spec, asset in VALUATION_TARGETS:
        rows[spec] = {"Protocol": "ERC-4626", "_denomination_token": {"address": asset}}
    rows[NOVA] = {"Protocol": "Gains Network", "_detection_data": detection(NOVA, ERC4626Feature.gains_like), "_manager_name": "Preserve manager", "NAV": 123}
    rows[FT] = {"Protocol": "ERC-4626", "_detection_data": detection(FT, ERC4626Feature.flying_tulip_like), "manual_enrichment": "keep", "_external_reward_token": "stale"}
    for chain, address in ALPHAPING_VAULT_METADATA:
        rows[VaultSpec(chain, address)] = {"Protocol": "IPOR Fusion" if (chain, address) in ALPHAPING_IPOR_VAULT_METADATA else "Morpho", "_notes": "Keep warning"}
    for chain, address in TRAVESSIA_TAURI_VAULT_METADATA | ACCOUNTABLE_HANDWRITTEN_VAULT_METADATA:
        rows[VaultSpec(chain, address)] = {"Protocol": "Accountable", "_manager_name": "Existing attribution", "_detection_data": detection(VaultSpec(chain, address), ERC4626Feature.accountable_like)}
    rows[WRAPPED] = {"Protocol": "Hyperlend", "_flags": {VaultFlag.paused}, "_notes": "old"}
    for spec in (*PEAPODS_USDC, PEAPODS_USDC_METAVAULT, PEAPODS_USDC_73, PEAPODS_USDC_200):
        rows[spec] = {"Protocol": "Peapods", "_flags": {VaultFlag.paused}, "_notes": "old"}
    rows[K3_CLUSTER] = {"Protocol": "Euler", "_flags": {VaultFlag.paused}, "_notes": "old"}
    rows[EDGE_ULTRAYIELD] = {"Protocol": "Gearbox", "_flags": {VaultFlag.paused}, "_notes": "old"}
    rows[LAGOON_BASE_TEST] = {"Protocol": "Lagoon Finance", "Name": "test", "_flags": {VaultFlag.deposit}}
    for _, targets, previous_flags in ILLIQUID_VAULT_MIGRATIONS:
        for spec, protocol, _ in targets:
            rows[spec] = {"Protocol": protocol, "_flags": previous_flags.copy(), "_notes": "old"}
    rows[VaultSpec(5000, "0x671642ac281c760e34251d51bc9eef27026f3b7a")] = {"Protocol": "Securitize", "_flags": {VaultFlag.deposit}}
    # Migration 116 also needs Third Eye's original Ember classification.
    third_eye = VaultSpec(1, "0xf3190a3ecc109f88e7947b849b281918c798a0c4")
    rows[third_eye] = {"Protocol": "Ember", "_detection_data": detection(third_eye, ERC4626Feature.ember_like)}
    for tranche in THREEJANE_TRANCHES:
        rows[tranche] = {"Protocol": "3Jane", "_detection_data": detection(tranche, ERC4626Feature.threejane_like), "_strategy_tags": None}
    rows[STALE_JAAA_ROUTE] = {"Protocol": "Centrifuge", "_flags": {VaultFlag.deposit}}
    rows[MARTINGALE_HYPERCORE] = {"Protocol": "Hyperliquid", "_detection_data": detection(MARTINGALE_HYPERCORE, ERC4626Feature.hypercore_native), "_strategy_tags": {StrategyTag.perpetual_futures}}
    rows[MARTINGALE_LIGHTER] = {"Protocol": "Lighter", "_detection_data": detection(MARTINGALE_LIGHTER, ERC4626Feature.lighter_native), "_strategy_tags": {StrategyTag.perpetual_futures}}
    rows[PMALT_LIGHTER] = {"Protocol": "Lighter", "_detection_data": detection(PMALT_LIGHTER, ERC4626Feature.lighter_native), "_strategy_tags": {StrategyTag.algorithmic_trading, StrategyTag.high_frequency_high_win_rate, StrategyTag.pair_trading, StrategyTag.perpetual_futures}}
    rows[VaultSpec(1, "0xa6f6887ed116f3c41497a837a0319264a2eef3fa")] = {"Protocol": "Silo Finance"}
    rows[VaultSpec(1, "0xff5b00730ba463994fe0dbf574c538da258bc2ca")] = {"Protocol": "Euler"}
    rows[VaultSpec(146, "0x17271da949bbd4713c7c599759e2bf30604fc8da")] = {"Protocol": "Euler"}
    for chain_id, address in (
        (8453, "0xb99b6df96d4d5448cc0a5b3e0ef7896df9507cf5"),
        (10, "0x08dcdbf7bade91ccd42cb2a4ea8e5d199d285957"),
        (43114, "0x124d00b1ce4453ffc5a5f65ce83af13a7709bac7"),
        (43114, "0xc0485c4bafb594ae1457820fb6e5b67e8a04bcfd"),
    ):
        rows[VaultSpec(chain_id, address)] = {"Protocol": "40acres"}
    # Migration 024 requires these reviewed deployments; 022 handles 40acres.
    rows[PLUTUS_HEDGE] = {"Protocol": "Plutus"}
    rows[VaultSpec(1868, "0x2ba3fc5bdbbe7be2630fb71e759739625246bcd9")] = {"Protocol": "Asseto"}
    rows[VaultSpec(1, "0xb250c9e0f7be4cff13f94374c993ac445a1385fe")] = {"Protocol": "ETH Strategy"}
    rows[VaultSpec(42161, "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004")] = {"Protocol": "D2 Finance"}
    veranta_spec = VaultSpec(8453, VERANTA_VAULT_ADDRESS)
    rows[veranta_spec] = {"Protocol": "<protocol not yet identified>", "_detection_data": detection(veranta_spec, ERC4626Feature.gains_tranche_like)}
    rows[ARCADIA] = {"Protocol": "Arcadia Finance", "Name": "Senior ArcadiaV2 Global Dollar", "Denomination": "USDG", "_description": "Arcadia USDG Pool"}
    rows[VaultSpec(1, WRAPPED.vault_address)] = {"Protocol": "Different deployment", "_flags": set(), "_notes": "untouched"}
    rows[VaultSpec(1, "0x0000000000000000000000000000000000000001")] = {"_description": "First.\r\n\r\n\r\nSecond.", "_short_description": "First. Second.", "custom": 123}
    for spec in SIGMA_BACKFILL_SPECS:
        morpho = spec.vault_address == "0x6b833881a9f083ad2ccacf8c10abc0dc151cbf32"
        feature = ERC4626Feature.morpho_v2_like if morpho else ERC4626Feature.lagoon_like
        rows[spec] = {"Protocol": "Morpho" if morpho else "Lagoon Finance", "_detection_data": detection(spec, feature)}
    for spec in EMBER_RECLASSIFICATION_SPECS:
        rows[spec] = {"Protocol": "<unknown>", "_detection_data": detection(spec, ERC4626Feature.broken)}
    zodiac = VaultSpec(143, "0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a")
    rows[zodiac].update(_description="Previously published description.", _strategy_tags={StrategyTag.podcast_available})
    VaultDatabase(rows=rows, last_scanned_block={1: 12345, 42161: 67890}).write(tmp_path / "vault-metadata-db.pickle")
    return tmp_path


def test_complete_batch_preview_apply_and_scanner_semantics(batch_database: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """All numbered repairs compose while preserving unrelated history and cursors."""

    def rebuild(web3: object, discovery: ERC4262VaultDetection, block: int, cache: object) -> dict:
        return {"Protocol": "Flying Tulip", "Name": "ssftUSD", "Denomination": "ftUSD", "NAV": 1, "_detection_data": discovery, "_description": "Compounded yield.\nSecond sentence."}

    # Timestamp file replacement has dedicated file-backed recovery tests.
    monkeypatch.setattr(timestamp_storage, "compact_timestamp_caches", lambda context: None)
    monkeypatch.setattr(dense_timestamps, "repair_dense_timestamp_caches", lambda _context: None)
    monkeypatch.setattr(flying_tulip, "read_json_rpc_url", lambda _: "unused")
    monkeypatch.setattr(flying_tulip, "create_multi_provider_web3", lambda _: SimpleNamespace(eth=SimpleNamespace(block_number=123)))
    monkeypatch.setattr(flying_tulip, "create_vault_scan_record", rebuild)
    monkeypatch.setattr(arcadia, "fetch_arcadia_vaults", lambda *args, **kwargs: None)
    # Price backfills need archive RPC access; their helper has dedicated tests.
    backfilled = []

    def record_backfill(_context: runner.MigrationContext, targets: Sequence[price_backfill.PriceBackfillTarget], **_kwargs: object) -> list[price_backfill.PriceBackfillOutcome]:
        """Record requested ranges and represent successful native provider reads."""
        backfilled.extend(targets)
        return [
            price_backfill.PriceBackfillOutcome(
                vault=target.as_spec().as_string_id(),
                status="written",
                planned_start_block=target.start_block,
                planned_end_block=target.end_block,
                scanned_start_block=target.start_block,
                rows_deleted=0,
                rows_written=1,
                price_rows_written=1,
                preserved_later_rows=0,
                first_written_at=None,
                last_written_at=None,
            )
            for target in targets
            if target.as_spec() in MONAD_NATIVE_REPAIR_VAULTS or target.as_spec() in mellow_metadata
        ]

    monkeypatch.setattr(price_backfill, "run_price_backfill", record_backfill)

    # Native source reads and Parquet preservation have dedicated integration
    # tests. Keep this batch composition test independent of partner secrets.
    def collect_native(db: neutral_trade_metrics.NeutralTradeDatabase, _key: str, *, vault_ids: set[str], **_kwargs: object) -> neutral_trade_metrics.ScanResult:
        """Populate the requested public inventory without provider reads."""
        for address in vault_ids:
            db.save_lead(parse_vault({"bundleKey": address, "chain": "solana", "name": "Fixture", "visible": True, "private": False, "asset": {"mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "symbol": "USDC", "decimals": 6}}))
        return neutral_trade_metrics.ScanResult(leads=len(vault_ids))

    monkeypatch.setenv("NEUTRAL_TRADE_API_KEY", "synthetic-test-key")
    monkeypatch.setattr(neutral_trade_metrics, "run_scan", collect_native)
    monkeypatch.setattr(post_processing, "merge_native_protocols", lambda **_kwargs: {"neutral-trade-price-merge": True})
    # Wildcat registry and scanner reads are covered by tests/vault/test_wildcat_migration.py.
    monkeypatch.setattr(wildcat, "create_ethereum_web3", lambda: None)
    monkeypatch.setattr(wildcat, "check_registry_coverage", lambda web3, cursor_block: None)
    monkeypatch.setattr(wildcat, "build_market_rows", lambda web3, candidates, block: {VaultSpec(c.chain, c.address): {"Protocol": "Wildcat", "_detection_data": c} for c in candidates})
    monkeypatch.setattr(wildcat, "read_price_cursor", lambda data_dir, chain_id: 26_000_000)
    # Vault onboarding and migration 112 share chain connections. Their dedicated
    # tests cover provider reads. Supply one known minimum for batch composition.
    onboarding_providers: dict[int, SimpleNamespace] = {}
    classify_vault = classification.create_vault_instance
    detect_features = classification.detect_vault_features
    minimum_deposit_vault = Mock(spec=VaultBase)
    minimum_deposit_vault.fetch_minimum_deposit.return_value = Decimal("12.5")

    def create_onboarding_web3(chain_id: int) -> SimpleNamespace:
        """Provide chain identity and a fixed head without a network connection."""
        return onboarding_providers.setdefault(chain_id, SimpleNamespace(eth=SimpleNamespace(chain_id=chain_id, block_number=26_500_000)))

    def classify_batch_vault(web3: Web3, address: HexAddress, *args: object, **kwargs: object) -> VaultBase | None:
        """Resolve the controlled minimum on the batch's mock chain connection."""
        if any(web3 is provider for provider in onboarding_providers.values()):
            return minimum_deposit_vault if address == NOVA.vault_address else None
        return classify_vault(web3, address, *args, **kwargs)

    monkeypatch.setattr(vault_onboarding, "create_chain_web3", create_onboarding_web3)
    monkeypatch.setattr(classification, "create_vault_instance", classify_batch_vault)

    def detect_batch_features(web3: Web3, address: HexAddress, **kwargs: object) -> set[ERC4626Feature]:
        """Return the reviewed Ember classification on the fixture chains."""
        if VaultSpec(web3.eth.chain_id, address) in EMBER_RECLASSIFICATION_SPECS:
            return {ERC4626Feature.ember_like}
        return detect_features(web3, address, **kwargs)

    monkeypatch.setattr(classification, "detect_vault_features", detect_batch_features)

    hgb = VaultSpec(999, "0x0f00008223b4d4c2c466b4456df1d483743cbd60")

    def build_onboarded_vault(_web3: object, target: vault_onboarding.VaultOnboardingTarget, _block: int) -> dict:
        """Return the reviewed catalogue rows required by the onboarding migrations."""
        if target.as_spec() == hgb:
            return {"Protocol": "D2 Finance", "Shares": 0, "NAV": 0, "_detection_data": detection(hgb, ERC4626Feature.d2_like)}
        if target.as_spec() == SHIFT_DEFI_LIQUID_USDC:
            return {"Protocol": "Shift DeFi", "Denomination": "USDC", "NAV": 1, "_detection_data": detection(target.as_spec(), ERC4626Feature.shift_defi_like)}
        return {"Protocol": target.expected_protocol, "_detection_data": detection(target.as_spec(), ERC4626Feature.llamma_like)}

    monkeypatch.setattr(vault_onboarding, "build_vault_row", build_onboarded_vault)
    monkeypatch.setattr(vault_onboarding, "read_price_cursor", lambda data_dir, chain_id: 26_500_000)
    # Migration 111 has dedicated raw settlement tests. Keep the batch price
    # file unchanged by supplying a quiet indexed range.
    monkeypatch.setattr(broken_provider, "get_almost_latest_block_number", lambda web3: web3.eth.block_number)
    monkeypatch.setattr(hypersync_utils, "configure_hypersync_from_env", lambda *_args, **_kwargs: SimpleNamespace(hypersync_client=object()))
    monkeypatch.setattr(hypersync_timestamp, "get_hypersync_block_height_with_retries", lambda _client: 26_500_000)
    monkeypatch.setattr(ShiftDeFiHistoricalReader, "fetch_contextual_historical_reads", lambda *_args, **_kwargs: ())
    # Veranta live reads are separately fork-tested; the batch checks composition.
    provider = Mock()
    provider.eth.chain_id = 8453
    provider.eth.block_number = 123
    provider.eth.get_storage_at.side_effect = lambda address, *args, **kwargs: bytes.fromhex("00" * 12 + ("f0207407beb82902186321e3dd84a7050add275a" if address.lower() == "0xe9fb8c70af1b99f2baaa07aa926fcf3d237348dd" else "e79184763b27fa8bb0eb2d6af1f0123d43af0e89"))
    contract = Mock()
    contract.functions.asset.return_value.call.return_value = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
    contract.functions.feesOn.return_value.call.return_value = False
    contract.functions.vaultManager.return_value.call.return_value = "0xe9fb8c70af1b99f2baaa07aa926fcf3d237348dd"
    monkeypatch.setattr(veranta, "read_json_rpc_url", lambda _: "unused")
    monkeypatch.setattr(veranta, "create_multi_provider_web3", lambda _: provider)
    monkeypatch.setattr(VerantaVault, "vault_contract", property(lambda _: contract))
    # Supply protocol observations at the RPC boundary so the batch exercises
    # migration composition without depending on live redemption or NAV state.
    buoy_provider = SimpleNamespace(eth=SimpleNamespace(block_number=BUOY_REVIEW_BLOCK))
    gains_provider = SimpleNamespace(eth=SimpleNamespace(chain_id=BASE_GTRADE_USDC.chain_id))
    plutus_provider = SimpleNamespace(eth=SimpleNamespace(chain_id=PLUTUS_HEDGE.chain_id))
    gains_observation = RedemptionRequestObservation(block_number=26_500_000, observed_at=datetime.datetime(2026, 11, 20), request_open=True)
    plutus_observation = RedemptionRequestObservation(block_number=518876926, observed_at=datetime.datetime(2026, 11, 20), request_open=False, closed_reason="Requests paused")
    read_rpc_url = provider_env.read_json_rpc_url
    connect = multi_provider.create_multi_provider_web3
    scan_record = vault_scan.create_vault_scan_record

    fixture_urls = {999: "buoy-fixture", BASE_GTRADE_USDC.chain_id: "gains-fixture", PLUTUS_HEDGE.chain_id: "plutus-fixture"}
    fixture_providers = {"buoy-fixture": buoy_provider, "gains-fixture": gains_provider, "plutus-fixture": plutus_provider}

    def batch_rpc_url(chain: int) -> str:
        return fixture_urls[chain] if chain in fixture_urls else read_rpc_url(chain)

    def connect_batch_provider(url: str, *args: object, **kwargs: object) -> Web3 | SimpleNamespace:
        return fixture_providers[url] if url in fixture_providers else connect(url, *args, **kwargs)

    def rebuild_batch_row(web3: object, detection: ERC4262VaultDetection, block: int | str, token_cache: object, **kwargs: object) -> dict:
        """Supply Buoy and Ember observations while routing other adapters normally."""
        if web3 is buoy_provider:
            return {"Protocol": "Buoy", "Name": "Buoy fixture", "_denomination_token": {"symbol": "USDC"}, "_detection_data": detection}
        if detection.get_spec() in EMBER_RECLASSIFICATION_SPECS:
            return {"Protocol": "Ember", "Name": "Ember fixture", "_detection_data": detection}
        return scan_record(web3, detection, block, token_cache, **kwargs)

    monkeypatch.setattr(provider_env, "read_json_rpc_url", batch_rpc_url)
    monkeypatch.setattr(multi_provider, "create_multi_provider_web3", connect_batch_provider)
    monkeypatch.setattr(vault_scan, "create_vault_scan_record", rebuild_batch_row)
    monkeypatch.setattr(BuoyVault, "fetch_accounting", lambda *_args: SimpleNamespace(nav_timestamp=1, supply=100))
    monkeypatch.setattr(GainsVault, "fetch_redemption_request_observation", lambda *_args: gains_observation)
    monkeypatch.setattr(PlutusVault, "fetch_redemption_request_observation", lambda *_args: plutus_observation)
    path = batch_database / "vault-metadata-db.pickle"
    prices_path = batch_database / price_backfill.PRICE_FILE_NAME
    reader_path = batch_database / price_backfill.READER_STATE_FILE_NAME
    # Migration 148 needs the reviewed raw observations. Migration 149
    # borrows the most recent committed block from a healthy Monad reader.
    database = VaultDatabase.read(path)
    for spec in MONAD_NATIVE_REPAIR_VAULTS:
        database.rows[spec] = {"Protocol": "ERC-4626", "NAV": Decimal(100 * 10**18), "Denomination": None, "_denomination_token": {"address": NATIVE_ASSET_ADDRESS, "decimals": 0}}
    mellow_metadata, mellow_states, mellow_prices = build_legacy_mellow_native_eth_rows()
    database.rows.update(mellow_metadata)
    database.write(path)
    # Migration 018 validates the price file even when no reviewed vault has rows.
    unrelated_price = dict(chain=1, address="0x0000000000000000000000000000000000000001", block_number=12345, timestamp=datetime.datetime(2026, 11, 20), share_price=1.25, total_assets=125.0, available_liquidity=123.0, max_deposit=0.0, total_supply=None, utilisation=None, max_redeem=None)
    legacy_mon_prices = [{**unrelated_price, "chain": spec.chain_id, "address": spec.vault_address, "block_number": 132_700_000, "share_price": 1.1e18, "total_assets": 100e18, "available_liquidity": None} for spec in MONAD_NATIVE_REPAIR_VAULTS]
    prices = pa.Table.from_pylist([unrelated_price, *legacy_mon_prices, *mellow_prices])
    timestamp_column = prices.schema.get_field_index("timestamp")
    pq.write_table(prices.set_column(timestamp_column, "timestamp", prices["timestamp"].cast(pa.timestamp("ms"))), prices_path)
    reader_states = {
        VaultSpec(999, BUOY_REVIEWED_LEADS[0][0]): {"last_block": BUOY_REVIEW_BLOCK - 1},
        EDGE_ULTRAYIELD: {"last_block": 133_250_000},
        **{spec: {"last_block": 133_070_208, "denomination_token_address": NATIVE_ASSET_ADDRESS} for spec in MONAD_NATIVE_REPAIR_VAULTS},
        VaultSpec(1, unrelated_price["address"]): {"last_block": MELLOW_CURSOR},
        **mellow_states,
    }
    reader_path.write_bytes(pickle.dumps(reader_states))
    (batch_database / "timestamps.duckdb").write_bytes(b"unrecoverable history")
    original = {p.name: p.read_bytes() for p in batch_database.iterdir()}
    version = {"in_docker": False, "git_commit_hash": "a" * 40}
    expected_migrations = [spec.name for spec in runner.discover_migrations()]
    assert "010-flying-tulip-strategy-descriptions.py" in expected_migrations
    assert runner.run_pending_migrations(data_dir=batch_database, dry_run=True, provenance=version) == expected_migrations
    assert {p.name: p.read_bytes() for p in batch_database.iterdir()} == original
    assert runner.run_pending_migrations(data_dir=batch_database, dry_run=False, provenance=version) == expected_migrations
    database = VaultDatabase.read(path)
    assert database.last_scanned_block == {1: 12345, 42161: 67890}
    assert database.rows[NOVA]["Protocol"] == "Nova Markets"
    assert database.rows[NOVA]["_manager_name"] == "Preserve manager"
    assert database.rows[NOVA]["_minimum_deposit"] == Decimal("12.5")
    minimum_deposit_vault.fetch_minimum_deposit.assert_called_with(26_500_000)
    adapter = NovaMarketsVault(web3=Web3(), spec=NOVA, features={ERC4626Feature.nova_markets_like})
    assert database.rows[NOVA]["_strategy_tags"] == adapter.get_strategy_tags()
    assert database.rows[NOVA]["_notes"] == adapter.get_notes()
    assert database.rows[NOVA]["_description"] == normalise_vault_description(adapter.description)
    assert database.rows[NOVA]["_short_description"] == normalise_vault_short_description(adapter.short_description)
    assert database.rows[FT]["manual_enrichment"] == "keep"
    assert "_external_reward_token" not in database.rows[FT]
    assert database.rows[FT]["_description"] == FLYING_TULIP_SSFTUSD_DESCRIPTION
    assert database.rows[FT]["_short_description"] == FLYING_TULIP_SSFTUSD_SHORT_DESCRIPTION
    assert database.rows[FT]["_notes"] == FLYING_TULIP_SSFTUSD_NOTES
    for chain_id, address in NEUTRAL_AUTOPILOT_VAULT_METADATA:
        autopilot = database.rows[VaultSpec(chain_id, address)]
        assert autopilot["_description"] == NEUTRAL_AUTOPILOT_VAULT_METADATA[chain_id, address].description
        assert autopilot["_notes"] == NEUTRAL_AUTOPILOT_NOTE
        assert autopilot["_strategy_tags"] == {StrategyTag.multistrategy, StrategyTag.delta_neutral, StrategyTag.arbitrage, StrategyTag.funding_rate_arbitrage, StrategyTag.market_making, StrategyTag.perpetual_futures, StrategyTag.options, StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.trend_following}
        assert autopilot["_manager_name"] == "Existing attribution"
    assert database.rows[WRAPPED]["_flags"] == {VaultFlag.paused, VaultFlag.illiquid}
    assert database.rows[WRAPPED]["_notes"] == get_notes(WRAPPED.vault_address, chain_id=999, protocol_name="Hyperlend")
    assert database.rows[EDGE_ULTRAYIELD]["_flags"] == {VaultFlag.paused, VaultFlag.illiquid}
    assert database.rows[EDGE_ULTRAYIELD]["_notes"] == "EDGE UltraYield USDC is illiquid."
    assert database.rows[LAGOON_BASE_TEST] == {
        "Protocol": "Lagoon Finance",
        "Name": "test",
        "_flags": {VaultFlag.deposit, VaultFlag.unofficial},
        "_notes": "This appears to be a test vault and should not be shown to end users.",
    }
    assert database.rows[LAGOON_BASE_TEST]["_flags"] & BAD_FLAGS
    assert database.rows[K3_CLUSTER]["_flags"] == {VaultFlag.paused, VaultFlag.illiquid}
    assert database.rows[K3_CLUSTER]["_notes"] == "This vault is illiquid."
    for spec in PEAPODS_USDC:
        assert database.rows[spec]["_flags"] == {VaultFlag.paused, VaultFlag.illiquid}
        assert database.rows[spec]["_notes"] == "Peapods vault is illiquid"
    assert database.rows[PEAPODS_USDC_METAVAULT] == {"Protocol": "Peapods", "_flags": {VaultFlag.paused, VaultFlag.illiquid}, "_notes": "This vault is illiquid."}
    assert database.rows[PEAPODS_USDC_73] == {"Protocol": "Peapods", "_flags": {VaultFlag.paused, VaultFlag.illiquid}, "_notes": "This vault has been flagged as illiquid."}
    assert database.rows[PEAPODS_USDC_200] == {"Protocol": "Peapods", "_flags": {VaultFlag.paused, VaultFlag.illiquid}, "_notes": "This vault has been flagged as illiquid."}
    senior, junior = THREEJANE_TRANCHES
    tranche_tags = {StrategyTag.lending, StrategyTag.rwa, StrategyTag.rwa_lending, StrategyTag.inventory_financing, StrategyTag.multistrategy}
    assert database.rows[senior]["_strategy_tags"] == tranche_tags
    assert database.rows[junior]["_strategy_tags"] == tranche_tags | {StrategyTag.podcast_available}
    assert database.rows[STALE_JAAA_ROUTE]["_flags"] == {VaultFlag.deposit, VaultFlag.stale_share_price}
    assert database.rows[BASE_GTRADE_USDC]["_redemption_request_observation"] == gains_observation.export()
    assert database.rows[PLUTUS_HEDGE]["_redemption_request_observation"] == plutus_observation.export()
    assert database.rows[PLUTUS_HEDGE]["_redemption_closed_reason"] == "Requests paused"
    assert database.rows[MARTINGALE_HYPERCORE]["_strategy_tags"] == hyperliquid_tags.get_strategy_tags(MARTINGALE_HYPERCORE.vault_address)
    assert database.rows[MARTINGALE_LIGHTER]["_strategy_tags"] == lighter_tags.get_strategy_tags(MARTINGALE_LIGHTER.vault_address)
    assert StrategyTag.martingale_like in database.rows[MARTINGALE_LIGHTER]["_strategy_tags"]
    assert database.rows[PMALT_LIGHTER]["_strategy_tags"] == {StrategyTag.algorithmic_trading, StrategyTag.discretionary_trading, StrategyTag.pair_trading, StrategyTag.perpetual_futures}
    assert database.rows[VaultSpec(1, WRAPPED.vault_address)]["_flags"] == set()
    for spec, row in database.rows.items():
        if row.get("_description"):
            assert row["_description"] == normalise_vault_description(row["_description"])
        if (spec.chain_id, spec.vault_address) in ALPHAPING_VAULT_METADATA:
            assert row["_notes"] == "Keep warning"
    assert database.rows[VaultSpec(1, "0x0000000000000000000000000000000000000001")]["_description"] == "First.\n\nSecond."
    assert all((batch_database / name).read_bytes() == payload for name, payload in original.items() if name not in {path.name, prices_path.name, reader_path.name})
    repaired_prices = pq.read_table(prices_path).to_pylist()
    assert repaired_prices[0] == unrelated_price
    assert [row["share_price"] for row in repaired_prices[1 : 1 + len(legacy_mon_prices)]] == pytest.approx([1.1, 1.1])
    assert all(database.rows[spec]["Denomination"] == "ETH" for spec in mellow_metadata)
    assert all(database.rows[spec]["Denomination"] == "MON" for spec in MONAD_NATIVE_REPAIR_VAULTS)
    repaired_states = pickle.loads(reader_path.read_bytes())
    assert {spec: state["last_block"] for spec, state in repaired_states.items()} == {spec: state["last_block"] for spec, state in reader_states.items()}
    assert monad_native_price_holds(batch_database) == {MONAD_UNVERIFIED_NATIVE_VAULT}
    applied = path.read_bytes()
    # No reviewed Wildcat market is registered by the batch's lead cursor at block 12,345
    buoy_specs = {VaultSpec(999, address) for address, _, _ in BUOY_REVIEWED_LEADS}
    assert {target.as_spec() for target in backfilled} == {VaultSpec(chain_id, address) for chain_id, address in NEUTRAL_AUTOPILOT_VAULT_METADATA} | {LLAMA_LEND_WSTGBP} | buoy_specs | SIGMA_BACKFILL_SPECS | set(EMBER_RECLASSIFICATION_SPECS) | set(MONAD_NATIVE_REPAIR_VAULTS) | set(mellow_metadata)
    assert {(target.start_block, target.end_block) for target in backfilled if target.as_spec() in mellow_metadata} == {(MELLOW_LAST_BLOCK + 1, MELLOW_CURSOR + 1)}
    assert all(database.rows[spec]["Protocol"] == "Ember" and database.rows[spec]["_detection_data"].features == {ERC4626Feature.ember_like} for spec in EMBER_RECLASSIFICATION_SPECS)
    zodiac = VaultSpec(143, "0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a")
    assert {(target.start_block, target.end_block) for target in backfilled if target.as_spec() == zodiac} == {(109_915_307, 112_802_140)}
    assert database.rows[zodiac]["_strategy_tags"] == {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending, StrategyTag.podcast_available}
    assert database.rows[zodiac]["_description"] == "Previously published description."
    assert set(database.leads) == {LLAMA_LEND_WSTGBP, SHIFT_DEFI_LIQUID_USDC, hgb} | buoy_specs
    hgb_epoch_started_block = 3_009_362
    assert database.leads[hgb].first_seen_at_block == hgb_epoch_started_block
    assert database.leads[hgb].deposit_count == 0
    assert database.leads[hgb].is_candidate()
    assert database.rows[hgb]["_detection_data"].configuration_count == 1
    assert database.rows[SHIFT_DEFI_LIQUID_USDC]["protocol_slug"] == "shift-defi"
    assert all(database.rows[spec]["Protocol"] == "Buoy" for spec in buoy_specs)
    assert runner.run_pending_migrations(data_dir=batch_database, dry_run=False, provenance=version) == []
    assert path.read_bytes() == applied
    state = runner.load_state(batch_database / "migration.json")
    assert set(state) == set(expected_migrations)
    assert all(entry["success"] for entry in state.values())


def test_nova_reader_retains_existing_cursor() -> None:
    """Reclassification uses the compatible inherited reader, never a reset cursor."""
    adapter = NovaMarketsVault(web3=Web3(), spec=NOVA, features={ERC4626Feature.nova_markets_like})
    reader = adapter.get_historical_reader(stateful=True)
    assert isinstance(reader, GainsHistoricalReader)
    saved = reader.reader_state.save()
    saved["last_block"] = 518876926
    reader.reader_state.load(saved)
    assert reader.reader_state.last_block == 518876926


@pytest.mark.parametrize("number,target", [(1, FT), (2, NOVA), (7, WRAPPED), (40, K3_CLUSTER), (105, PEAPODS_USDC_METAVAULT), (114, EMBER_RECLASSIFICATION_SPECS[0]), (120, PEAPODS_USDC_73), *((36, spec) for spec in PEAPODS_USDC)])
def test_missing_required_single_target_fails(batch_database: Path, tmp_path: Path, number: int, target: VaultSpec) -> None:
    """Absent reviewed targets remain pending instead of being marked complete."""
    path = batch_database / "vault-metadata-db.pickle"
    database = VaultDatabase.read(path)
    del database.rows[target]
    database.write(path)
    directory = tmp_path / "selected-test-resource"
    directory.mkdir()
    spec = next(s for s in runner.discover_migrations() if s.number == number)
    (directory / spec.name).write_bytes(spec.source)
    with pytest.raises(ValueError, match="missing"):
        runner.run_pending_migrations(data_dir=batch_database, scripts_dir=directory, dry_run=False, provenance={"in_docker": False})
    assert not runner.load_state(batch_database / "migration.json")[spec.name]["success"]


@pytest.mark.skipif(os.environ.get("RUN_MIGRATION_LIVE_TEST") != "1", reason="Set RUN_MIGRATION_LIVE_TEST=1 and supply JSON_RPC_ETHEREUM for isolated real-provider previews")
def test_live_flying_tulip_and_arcadia_preview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read real Ethereum and Arcadia providers through the numbered preview path."""
    assert os.environ.get("JSON_RPC_ETHEREUM"), "Supply JSON_RPC_ETHEREUM through .local-test.env"
    for name in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    VaultDatabase(rows={FT: {"Protocol": "ERC-4626", "_detection_data": detection(FT, ERC4626Feature.flying_tulip_like)}, ARCADIA: {"Protocol": "Arcadia Finance", "Name": "Senior ArcadiaV2 Global Dollar", "Denomination": "USDG"}}).write(tmp_path / "vault-metadata-db.pickle")
    directory = tmp_path / "resources"
    directory.mkdir()
    for spec in runner.discover_migrations():
        if spec.number in {1, 6}:
            (directory / spec.name).write_bytes(spec.source)
    original = (tmp_path / "vault-metadata-db.pickle").read_bytes()
    # Assert a successful real API response independently of the repair's fallback.
    with TemporaryDirectory() as cache:
        metadata = arcadia.fetch_arcadia_vaults(4663, cache_path=Path(cache))
        assert metadata and ARCADIA.vault_address in metadata
    assert len(runner.run_pending_migrations(data_dir=tmp_path, scripts_dir=directory, dry_run=True)) == 2
    assert (tmp_path / "vault-metadata-db.pickle").read_bytes() == original
    assert not (tmp_path / "migration.json").exists()


@pytest.mark.parametrize("number", [3, 4, 5])
def test_reviewed_inventory_missing_rows_are_reported(number: int, batch_database: Path) -> None:
    """Partial historical inventories are allowed without inserting absent rows."""
    spec = next(s for s in runner.discover_migrations() if s.number == number)
    context = runner.MigrationContext(batch_database, True, script_name=spec.name)
    database = context.metadata()
    # Keep one reviewed row, exercising the documented partial-inventory policy.
    protocols = {3: {"Gains Network"}, 4: {"Morpho", "IPOR Fusion"}, 5: {"Accountable"}}
    target = next(key for key, row in database.rows.items() if row["Protocol"] in protocols[number] and key != NOVA)
    database.rows = {target: database.rows[target]}
    runner._execute(spec, context)
    assert context.other_data["missing_count"] > 0
    assert set(database.rows) == {target}


@pytest.mark.parametrize("number", [3, 4, 5])
def test_absent_reviewed_inventory_fails(number: int, tmp_path: Path) -> None:
    """An entirely absent required inventory must never be recorded as applied."""
    VaultDatabase(rows={}).write(tmp_path / "vault-metadata-db.pickle")
    spec = next(s for s in runner.discover_migrations() if s.number == number)
    with pytest.raises(ValueError):
        runner._execute(spec, runner.MigrationContext(tmp_path, True, script_name=spec.name))


def test_empty_arcadia_inventory_is_noop(tmp_path: Path) -> None:
    """Arcadia's row-based scope explicitly permits an empty population."""
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows={}).write(path)
    before = path.read_bytes()
    spec = next(s for s in runner.discover_migrations() if s.number == 6)
    context = runner.MigrationContext(tmp_path, True, script_name=spec.name)
    runner._execute(spec, context)
    assert context.other_data["changed_rows"] == 0
    assert context.other_data["chains"] == []
    assert path.read_bytes() == before


def test_hibachi_grvt_strategy_tag_refresh(tmp_path: Path) -> None:
    """Refresh only the reviewed native row and preserve preview isolation.

    Exercise persistence and idempotence without RPC access, including a
    same-address EVM row outside the synthetic Hibachi chain.

    :param tmp_path: Isolated pipeline directory.
    :return: ``None`` after checking the staged and persisted rows.
    """
    target = VaultSpec(9997, "hibachi-vault-4")
    other_chain = VaultSpec(999, target.vault_address)
    old_tags = {StrategyTag.perpetual_futures}
    original_row = {"Protocol": "Hibachi", "_strategy_tags": old_tags, "_notes": "Preserve notes", "_detection_data": detection(target, ERC4626Feature.hibachi_native)}
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows={target: original_row, other_chain: {"_strategy_tags": old_tags}}).write(path)
    credit = VaultSpec(325, "vlt:3eexdzmz72tqcinpbu4f4i0dm2z")
    db = VaultDatabase.read(path)
    db.rows[credit] = {"_strategy_tags": {StrategyTag.perpetual_futures, StrategyTag.arbitrage}, "_detection_data": detection(credit, ERC4626Feature.grvt_native)}
    db.write(path)
    original_bytes = path.read_bytes()
    migration = next(spec for spec in runner.discover_migrations() if spec.number == 48)
    context = runner.MigrationContext(tmp_path, True, script_name=migration.name)
    runner._execute(migration, context)
    expected_row = original_row | {"_strategy_tags": old_tags | {StrategyTag.market_making, StrategyTag.market_making_clob, StrategyTag.liquidity_provider}}
    assert context.metadata().rows[target] == expected_row
    assert context.metadata().rows[other_chain] == {"_strategy_tags": old_tags}
    assert context.other_data["changed_rows"] == 2
    assert "325-vlt:2zqosukicgltfcjdet4kpmecvfg" in context.other_data["missing_specs"]
    assert credit.as_string_id() not in context.other_data["missing_specs"]
    assert context.metadata().rows[credit]["_strategy_tags"] == {StrategyTag.discretionary_trading, StrategyTag.rwa, StrategyTag.rwa_credit}
    assert path.read_bytes() == original_bytes
    applied = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, applied)
    assert VaultDatabase.read(path).rows == context.metadata().rows
    repeated = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, repeated)
    assert repeated.other_data["changed_rows"] == 0


@pytest.mark.parametrize("missing", [True, False])
def test_hibachi_grvt_strategy_tag_refresh_guards(tmp_path: Path, missing: bool) -> None:
    """Report an absent target and reject conflicting detection without writes.

    The migration must not invent a missing vault or reclassify an EVM row.

    :param tmp_path: Isolated pipeline directory.
    :param missing: Whether the target is absent rather than misclassified.
    :return: ``None`` after checking the report or validation error.
    """
    target = VaultSpec(9997, "hibachi-vault-4")
    rows = {} if missing else {target: {"_detection_data": detection(target, ERC4626Feature.threejane_like)}}
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows).write(path)
    original = path.read_bytes()
    migration = next(spec for spec in runner.discover_migrations() if spec.number == 48)
    context = runner.MigrationContext(tmp_path, True, script_name=migration.name)
    if missing:
        runner._execute(migration, context)
        assert len(context.other_data["missing_specs"]) == 33
        assert context.other_data["changed_rows"] == 0
    else:
        with pytest.raises(ValueError, match="not a Hibachi/GRVT vault"):
            runner._execute(migration, context)
    assert path.read_bytes() == original


def test_staff_pick_refresh_preserves_other_candle_effect_versions(tmp_path: Path) -> None:
    """Apply the editorial selection to Candle Effect v2 on Lighter Core.

    The closely named v1 pool must retain its stored tags, even when the other
    staff picks are missing from the database.

    :param tmp_path: Isolated metadata and migration storage.
    :return: ``None`` after verifying the saved rows.
    """
    selected = VaultSpec(9998, "lighter-pool-281474976543116")
    other = VaultSpec(9998, "lighter-pool-281474976620676")
    path = tmp_path / "vault-metadata-db.pickle"
    rows = {spec: {"Protocol": "Lighter", "_strategy_tags": {StrategyTag.perpetual_futures}, "_detection_data": detection(spec, ERC4626Feature.lighter_native)} for spec in (selected, other)}
    VaultDatabase(rows=rows).write(path)
    migration = next(spec for spec in runner.discover_migrations() if spec.number == 93)
    runner._execute(migration, runner.MigrationContext(tmp_path, False, script_name=migration.name))
    updated = VaultDatabase.read(path)
    assert updated.rows[other] == rows[other]
    assert {StrategyTag.staff_pick, StrategyTag.algorithmic_trading, StrategyTag.perpetual_futures} <= updated.rows[selected]["_strategy_tags"]


def test_podcast_available_migration_preserves_saved_tags(tmp_path: Path) -> None:
    """Refresh podcast coverage even when older rows lack detection metadata.

    Exercise the metadata preview, chain scoping and retry path on an isolated
    database containing old-style tags.

    :param tmp_path: Isolated metadata directory.
    """
    featured = VaultSpec(1, "0x9be9294722f8aad37b11a9792be2c782182cafa2")
    other = VaultSpec(8453, featured.vault_address)
    path = tmp_path / "vault-metadata-db.pickle"
    original = {"_strategy_tags": {"lending"}, "_notes": "Keep notes"}
    VaultDatabase(rows={featured: original, other: original.copy()}).write(path)
    saved_bytes = path.read_bytes()
    migration = next(spec for spec in runner.discover_migrations() if spec.number == 94)
    preview = runner.MigrationContext(tmp_path, True, script_name=migration.name)
    runner._execute(migration, preview)
    assert path.read_bytes() == saved_bytes
    assert preview.other_data["updated_fields"] == 1

    context = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, context)
    expected = original | {"_strategy_tags": {StrategyTag.lending, StrategyTag.podcast_available}}
    assert VaultDatabase.read(path).rows == {featured: expected, other: original}

    repeated = runner.MigrationContext(tmp_path, False, script_name=migration.name)
    runner._execute(migration, repeated)
    assert repeated.other_data["updated_fields"] == 0


type MetadataMigration = Callable[[dict[VaultSpec, dict], list[str]], dict[VaultSpec, dict]]


@pytest.fixture
def migrate_metadata(tmp_path: Path) -> MetadataMigration:
    """Run selected packaged migrations through discovery, preview, apply and retry.

    :param tmp_path: Isolated script inventory and scanner data directory.
    :return: A runner accepting initial rows and ordered script names, returning the persisted rows.
    """

    def apply(rows: dict[VaultSpec, dict], names: list[str]) -> dict[VaultSpec, dict]:
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        path = data_dir / "vault-metadata-db.pickle"
        VaultDatabase(rows=rows).write(path)
        original = path.read_bytes()
        inventory = {spec.name: spec for spec in runner.discover_migrations()}
        scripts = tmp_path / "scripts"
        scripts.mkdir()
        for name in names:
            (scripts / name).write_bytes(inventory[name].source)

        assert runner.run_pending_migrations(dry_run=True, data_dir=data_dir, scripts_dir=scripts) == names
        assert path.read_bytes() == original
        assert runner.run_pending_migrations(dry_run=False, data_dir=data_dir, scripts_dir=scripts) == names
        saved = path.read_bytes()
        assert runner.run_pending_migrations(dry_run=False, data_dir=data_dir, scripts_dir=scripts) == []
        assert path.read_bytes() == saved
        return VaultDatabase.read(path).rows

    return apply


def test_threejane_multistrategy_refresh(migrate_metadata: MetadataMigration) -> None:
    """Upgrade the original lending tags on both tranches without losing other tags.

    :param migrate_metadata: Preview and apply the selected scripts to an isolated database.
    :return: None after checking preview, persistence and repeat execution.
    """
    senior, junior = THREEJANE_TRANCHES
    other = VaultSpec(8453, senior.vault_address)
    previous = {StrategyTag.lending, StrategyTag.rwa, StrategyTag.rwa_lending, StrategyTag.inventory_financing}
    rows = {spec: {"Protocol": "3Jane", "_detection_data": detection(spec, ERC4626Feature.threejane_like), "_strategy_tags": previous.copy()} for spec in (senior, junior, other)}
    rows[senior]["_strategy_tags"].add(StrategyTag.podcast_available)

    updated = migrate_metadata(rows, ["146-threejane-multistrategy.py"])
    # The senior tranche has an independent editorial tag. The junior
    # tranche receives the same tag from the current podcast registry.
    for spec in THREEJANE_TRANCHES:
        assert updated[spec] == rows[spec] | {"_strategy_tags": previous | {StrategyTag.multistrategy, StrategyTag.podcast_available}}
    assert updated[other] == rows[other]


def test_reviewed_looping_tag_refresh(migrate_metadata: MetadataMigration) -> None:
    """Preview and apply the looping tag through the numbered migration runner.

    Verify that the same six deployments receive the tag through the public
    adapters. The persisted refresh preserves existing tags and unrelated rows.

    :param migrate_metadata: Preview and apply the selected scripts to an isolated database.
    :return: None after verifying preview, persistence and repeat execution.
    """
    targets = (
        (VaultSpec(1, "0xf373a4d4d200d709aa73d4e0be49b822b0cc866d"), "IPOR Fusion", IPORVault, ERC4626Feature.ipor_like),
        (VaultSpec(1, "0xf8f226da66244f89e70c5b5d1a5c5b0d505eb1d8"), "IPOR Fusion", IPORVault, ERC4626Feature.ipor_like),
        (VaultSpec(143, "0x42b3b62a6685e3a3f93483715ef4300f5e7336cc"), "Upshift", UpshiftVault, ERC4626Feature.upshift_like),
        (VaultSpec(1, "0xd000e6bcad5457e8f4de67eddefe50bcc4b3d743"), "Upshift", UpshiftVault, ERC4626Feature.upshift_like),
        (VaultSpec(1, "0xda89af5bf2eb0b225d787abfa9095610f2e79e7d"), "Upshift", UpshiftVault, ERC4626Feature.upshift_like),
        (VaultSpec(1, "0x373152feef81cc59502da2c8de877b3d5ae2e342"), "Ember", EmberVault, ERC4626Feature.ember_like),
    )
    looping_tags = {StrategyTag.lending_looping}
    unspecified = VaultSpec(1, "0x0000000000000000000000000000000000000001")
    web3 = Web3()
    for spec, _, adapter, feature in targets:
        expected = looping_tags | {StrategyTag.arbitrage, StrategyTag.carry_trade, StrategyTag.lending, StrategyTag.multistrategy} if feature == ERC4626Feature.ember_like else looping_tags
        assert adapter(web3, spec, features={feature}).get_strategy_tags() == expected
        assert adapter(web3, unspecified, features={feature}).get_strategy_tags() is None

    rows = {spec: {"Protocol": protocol, "_detection_data": detection(spec, feature), "_strategy_tags": None, "_notes": "Preserve this note"} for spec, protocol, _, feature in targets}
    first = targets[0][0]
    rows[first]["_strategy_tags"] = {StrategyTag.carry_trade}
    other_chain = VaultSpec(8453, first.vault_address)
    rows[other_chain] = {"Protocol": "IPOR Fusion", "_detection_data": detection(other_chain, ERC4626Feature.ipor_like), "_strategy_tags": None}

    updated = migrate_metadata(rows, ["109-reviewed-looping-vault-tags.py"])
    for spec, _, _, _ in targets:
        assert updated[spec] == rows[spec] | {"_strategy_tags": (rows[spec]["_strategy_tags"] or set()) | looping_tags}
    assert updated[other_chain] == rows[other_chain]


@pytest.mark.parametrize(("name", "targets", "previous_flags"), ILLIQUID_VAULT_MIGRATIONS)
def test_illiquid_vault_metadata_refresh(migrate_metadata: MetadataMigration, name: str, targets: tuple[tuple[VaultSpec, str, str], ...], previous_flags: set[VaultFlag]) -> None:
    """Preview and persist reviewed illiquid flags for just their chain-scoped rows."""
    other_chain = VaultSpec(1, targets[0][0].vault_address)
    original_row = {"_flags": previous_flags, "_notes": "Old note", "_description": "Lending vault"}
    rows = {spec: original_row | {"Protocol": protocol} for spec, protocol, _ in targets}
    rows[other_chain] = original_row | {"Protocol": targets[0][1]}
    updated = migrate_metadata(rows, [name])
    for spec, protocol, evidence in targets:
        note = get_notes(spec.vault_address, chain_id=spec.chain_id, protocol_name=protocol, include_defaults=False)
        assert evidence in note
        assert updated[spec] == rows[spec] | {"_flags": {VaultFlag.deposit, VaultFlag.illiquid}, "_notes": note}
    assert updated[other_chain] == rows[other_chain]


def test_stale_price_metadata_refresh(migrate_metadata: MetadataMigration) -> None:
    """Persist both warnings without overwriting existing flags or other deployments.

    :param migrate_metadata: Preview and apply the selected scripts to an isolated database.
    :return: None after preview, apply and retry.
    """
    ember = VaultSpec(1, "0xf3190a3ecc109f88e7947b849b281918c798a0c4")
    mi4 = VaultSpec(5000, "0x671642ac281c760e34251d51bc9eef27026f3b7a")
    other = VaultSpec(8453, ember.vault_address)
    rows = {
        ember: {"Protocol": "Ember", "_flags": {VaultFlag.deposit}, "_notes": None},
        mi4: {"Protocol": "Securitize", "_flags": {VaultFlag.tokenised_fund}, "_notes": "Old note"},
        other: {"Protocol": "Ember", "_flags": set(), "_notes": None},
    }
    updated = migrate_metadata(rows, ["145-stale-share-prices.py"])
    for spec in (ember, mi4):
        note = get_notes(spec.vault_address, chain_id=spec.chain_id, protocol_name=rows[spec]["Protocol"], include_defaults=False)
        assert note and note != rows[spec]["_notes"]
        assert updated[spec] == rows[spec] | {"_flags": rows[spec]["_flags"] | {VaultFlag.stale_share_price}, "_notes": note}
    assert updated[other] == rows[other]


def test_jaaa_stale_price_metadata_refresh(migrate_metadata: MetadataMigration) -> None:
    """Preview and persist the warning for the single reviewed Ethereum route."""
    spec = STALE_JAAA_ROUTE
    other = VaultSpec(1, "0x4880799ee5200fc58da299e965df644fbf46780b")
    rows = {key: {"Protocol": "Centrifuge", "_flags": {VaultFlag.deposit}} for key in (spec, other)}
    updated = migrate_metadata(rows, ["147-centrifuge-jaaa-stale-share-price.py"])
    note = get_notes(spec.vault_address, chain_id=spec.chain_id, protocol_name="Centrifuge", include_defaults=False)
    assert note
    assert updated[spec] == rows[spec] | {"_flags": {VaultFlag.deposit, VaultFlag.stale_share_price}, "_notes": note}
    assert updated[other] == rows[other]


def test_derive_vault_metadata_refresh(migrate_metadata: MetadataMigration) -> None:
    """Preview and apply the scoped Derive metadata refresh through discovery.

    :param migrate_metadata: Preview and apply the selected scripts to an isolated database.
    :return: None after verifying the stored descriptions and strategy tags.
    """
    reviewed = VaultSpec(DERIVE_V3_CHAIN_ID, make_derive_v3_vault_address(123282))
    unreviewed = VaultSpec(DERIVE_V3_CHAIN_ID, make_derive_v3_vault_address(12345))
    rows = {
        spec: {
            "Protocol": "Derive",
            "_detection_data": detection(spec, ERC4626Feature.derive_v3_native),
            "_strategy_tags": None,
            "_description": "Original description",
            "_notes": "Original notes",
        }
        for spec in (reviewed, unreviewed)
    }
    updated = migrate_metadata(rows, ["113-derive-vault-metadata.py"])
    row = updated[reviewed]
    assert row["_strategy_tags"] == {StrategyTag.options, StrategyTag.btc_only, StrategyTag.negative_convexity}
    assert row["_short_description"] == "The vault holds wrapped bitcoin and seeks additional income by selling short-dated bitcoin calls and puts."
    assert row["_description"].startswith("#### Vault's trading strategy\n\n")
    assert "https://app.derive.xyz/vaults/123282" in row["_description"]
    assert row["_notes"] == "Original notes"
    assert updated[unreviewed] == rows[unreviewed]


def test_regime_vault_metadata_migrations(migrate_metadata: MetadataMigration) -> None:
    """Preview and apply the reviewed metadata for this exact deployment."""
    reviewed = VaultSpec(8453, "0x87b433543660001cf64ad50afc51cc2a27e73e1d")
    other_chain = VaultSpec(1, reviewed.vault_address)
    rows = {
        spec: {
            "Protocol": "Lagoon Finance",
            "Link": f"https://app.lagoon.finance/vault/{spec.chain_id}/{spec.vault_address}",
            "_flags": {VaultFlag.unofficial, VaultFlag.illiquid},
            "_notes": MISSING_IN_PROTOCOL_FRONTEND,
            "_description": "Reviewed operator strategy.",
            "_detection_data": detection(spec, ERC4626Feature.lagoon_like),
            "_strategy_tags": {StrategyTag.algorithmic_trading, StrategyTag.directional_trading, StrategyTag.lending, StrategyTag.multistrategy},
        }
        for spec in (reviewed, other_chain)
    }
    updated = migrate_metadata(rows, ["117-regime-vault-verification.py", "118-regime-vault-strategy-tags.py"])
    row = updated[reviewed]
    assert row["Link"] == "https://regimevault.com"
    assert row["_flags"] == {VaultFlag.illiquid}
    assert row["_description"].startswith("#### Vault's trading strategy\n\n")
    assert row["_short_description"] == "The vault uses Bitcoin network data to adjust its bitcoin exposure weekly and lends idle USDC on Aave."
    assert row["_notes"] == row["_description"]
    assert row["_strategy_tags"] == rows[reviewed]["_strategy_tags"] | {StrategyTag.btc_only, StrategyTag.discretionary_trading}
    assert updated[other_chain] == rows[other_chain]
