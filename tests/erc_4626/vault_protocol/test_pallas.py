"""Pallas vault characterisation tests."""

import datetime
import os
import runpy
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

from eth_defi.erc_4626.classification import _get_hardcoded_protocol_features, create_vault_instance_autodetect  # noqa: PLC2701
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature, get_vault_protocol_name
from eth_defi.erc_4626.discovery_base import DEFAULT_HARDCODED_VAULT_LEAD_SOURCES
from eth_defi.erc_4626.vault_protocol.pallas.constants import (
    ARBITRUM_CHAIN_ID,
    HYPERLIQUID_CHAIN_ID,
    PALLAS_ALPHA_FACTOR_VAULT,
    PALLAS_BASIS_FUNDING_VAULT,
    PALLAS_BASIS_TRADING_HIP_3_VAULT,
    PALLAS_DIRECTIONAL_VOLATILITY_VAULT,
    PALLAS_HARDCODED_LEADS,
)
from eth_defi.erc_4626.vault_protocol.pallas.vault import PallasVault
from eth_defi.provider.env import read_json_rpc_url
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import HYPERLIQUID_MIDNIGHT_BLOCK
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.fee import FeeData, HighWaterMark, VaultFeeMode
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.protocol_metadata import build_metadata_json
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext, discover_migrations
from eth_defi.vault_protocols.repairs import vault_onboarding

#: Migration that reclassifies the stored Pallas Arbitrum rows.
MIGRATION_NAME = "133-pallas-vault-metadata.py"

#: Migration that publishes the Basis & Funding descriptions and strategy tags.
METADATA_MIGRATION_NAME = "143-pallas-basis-funding-metadata.py"

#: Reviewed strategy tags of Pallas Basis & Funding on Arbitrum, as exported.
#: The source mapping's basis trade alias resolves to carry trade.
BASIS_FUNDING_STRATEGY_TAGS = {
    StrategyTag.algorithmic_trading,
    StrategyTag.arbitrage,
    StrategyTag.carry_trade,
    StrategyTag.delta_neutral,
    StrategyTag.funding_rate_arbitrage,
    StrategyTag.leveraged_portfolio,
    StrategyTag.long_short_portfolio,
    StrategyTag.perpetual_futures,
    StrategyTag.portfolio_3x,
}

JSON_RPC_HYPERLIQUID = os.environ.get("JSON_RPC_HYPERLIQUID")

pytestmark = [
    # Shared with other Hyperliquid characterisation tests at the canonical block.
    pytest.mark.xdist_group("fork:hyperliquid:midnight"),
]


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Return Web3 backed by the shared read-only HyperEVM fork.

    The Basis Trading HIP-3 vault existed at the canonical shared block. The
    Directional Volatility deployment is newer, so its hardcoded chain-aware
    classification is checked without trying to read code before deployment.

    :param anvil_fork_pool:
        Session-scoped shared Anvil fork registry.
    :return:
        Web3 client connected to the shared HyperEVM fork.
    """
    return anvil_fork_pool.get_web3(JSON_RPC_HYPERLIQUID, HYPERLIQUID_MIDNIGHT_BLOCK)


@pytest.mark.parametrize(
    "chain_id,address,other_chain_id",
    [
        (HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT, ARBITRUM_CHAIN_ID),
        (HYPERLIQUID_CHAIN_ID, PALLAS_DIRECTIONAL_VOLATILITY_VAULT, ARBITRUM_CHAIN_ID),
        (ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT, HYPERLIQUID_CHAIN_ID),
        (ARBITRUM_CHAIN_ID, PALLAS_ALPHA_FACTOR_VAULT, HYPERLIQUID_CHAIN_ID),
    ],
)
def test_pallas_hardcoded_addresses_are_chain_aware(chain_id: int, address: str, other_chain_id: int) -> None:
    """Classify each reviewed Pallas address only on its deployment chain.

    Address-only detection would allow a same-address contract on another
    network to be incorrectly labelled as Pallas. Pallas now deploys on both
    HyperEVM and Arbitrum, so each address is also checked against the other
    Pallas chain.

    :param chain_id:
        Deployment chain of the reviewed vault.
    :param address:
        Reviewed vault address.
    :param other_chain_id:
        Pallas chain on which this address is not deployed.
    :return:
        ``None``. Assertions validate the address registry.
    """
    assert _get_hardcoded_protocol_features(address, chain_id=chain_id) == {ERC4626Feature.pallas_like}
    assert _get_hardcoded_protocol_features(address, chain_id=other_chain_id) is None
    assert _get_hardcoded_protocol_features(address, chain_id=1) is None


def test_pallas_protocol_metadata() -> None:
    """Validate the documented Pallas protocol metadata and logo export.

    :return:
        ``None``. Assertions validate the public metadata payload.
    """
    metadata = build_metadata_json(Path("eth_defi/data/vaults/metadata/pallas.yaml"), "https://example.invalid")

    assert metadata["name"] == "Pallas"
    assert metadata["slug"] == "pallas"
    assert metadata["logos"]["generic"] == "https://example.invalid/vault-protocol-metadata/pallas/generic.png"


@pytest.mark.skipif(JSON_RPC_HYPERLIQUID is None, reason="JSON_RPC_HYPERLIQUID needed to run this test")
def test_pallas_basis_trading_hip_3(web3: Web3) -> None:
    """Read the Pallas Basis Trading HIP-3 vault at the fixed shared fork block.

    This confirms the hardcoded deployment receives the Pallas adapter while
    preserving the contract's asynchronous lifecycle: no generic synchronous
    deposit or redemption capability is advertised.

    :param web3:
        Web3 client connected to the fixed HyperEVM fork.
    :return:
        ``None``. Assertions validate adapter metadata and public capability.
    """
    vault = create_vault_instance_autodetect(web3, vault_address=PALLAS_BASIS_TRADING_HIP_3_VAULT)

    assert isinstance(vault, PallasVault)
    assert vault.features == {ERC4626Feature.pallas_like}
    assert vault.get_protocol_name() == "Pallas"
    assert vault.name == "Pallas Vault Share"
    assert vault.symbol == "PALLAS"
    assert vault.denomination_token.symbol == "USD₮0"
    assert vault.fetch_minimum_deposit(HYPERLIQUID_MIDNIGHT_BLOCK) == Decimal(50)
    assert vault.get_management_fee(HYPERLIQUID_MIDNIGHT_BLOCK) == pytest.approx(0.0145)
    assert vault.get_performance_fee(HYPERLIQUID_MIDNIGHT_BLOCK) == pytest.approx(0.17)
    assert vault.get_fee_mode() is VaultFeeMode.internalised_minting
    assert vault.get_high_water_mark() is HighWaterMark.vault_shared
    assert vault.get_estimated_lock_up() is None
    assert vault.erc_7540 is False
    assert vault.get_deposit_manager_capability() is None
    assert vault.get_link() == "https://app.pallas.fund/vault/basis-trading-hip-3"
    # Handwritten copy is address-scoped; this vault has none yet.
    assert vault.description is None
    assert vault.short_description is None


def test_pallas_hardcoded_leads_are_enabled_for_default_discovery() -> None:
    """Keep reviewed Pallas deployments available to default lead discovery.

    Hardcoded leads keep the reviewed deployments available without relying on
    prior ERC-4626 activity or Pallas' custom request events.

    :return:
        ``None``. Assertion validates default discovery source registration.
    """

    assert ("Pallas", PALLAS_HARDCODED_LEADS) in DEFAULT_HARDCODED_VAULT_LEAD_SOURCES


@pytest.mark.skipif(JSON_RPC_HYPERLIQUID is None, reason="JSON_RPC_HYPERLIQUID archive provider needed")
def test_pallas_directional_vault_minimum_deposit() -> None:
    """Read the reviewed Directional request floor after its deployment."""
    web3 = create_multi_provider_web3(read_json_rpc_url(HYPERLIQUID_CHAIN_ID))
    vault = create_vault_instance_autodetect(web3, PALLAS_DIRECTIONAL_VOLATILITY_VAULT)

    assert isinstance(vault, PallasVault)
    assert vault.fetch_minimum_deposit(HYPERLIQUID_MIDNIGHT_BLOCK) is None
    assert vault.fetch_minimum_deposit(52_799_144) == Decimal(50)


def _write_pallas_migration_database(data_dir: Path) -> tuple[VaultSpec, VaultSpec, VaultSpec]:
    """Write the production-shaped rows that migration 133 repairs.

    Basis & Funding is stored as production discovered it, an unknown
    ERC-7575 vault with a saved strategy tag. Basis Trading HIP-3 is an
    existing Pallas row without the high-water-mark field. Alpha Factor has
    no row because it has had no deposits.

    :param data_dir: Disposable pipeline data directory.
    :return: Basis & Funding, Basis Trading HIP-3 and an unrelated vault.
    """
    basis_funding = VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT)
    basis_hip_3 = VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT)
    unrelated = VaultSpec(ARBITRUM_CHAIN_ID, "0x0000000000000000000000000000000000000001")
    stored_detection = ERC4262VaultDetection(
        chain=ARBITRUM_CHAIN_ID,
        address=PALLAS_BASIS_FUNDING_VAULT,
        features={ERC4626Feature.erc_7575_like},
        first_seen_at_block=515_800_000,
        first_seen_at=datetime.datetime(2026, 10, 18),
        updated_at=datetime.datetime(2026, 11, 1),
        deposit_count=42,
        redeem_count=3,
    )
    hip_3_detection = ERC4262VaultDetection(
        chain=HYPERLIQUID_CHAIN_ID,
        address=PALLAS_BASIS_TRADING_HIP_3_VAULT,
        features={ERC4626Feature.pallas_like},
        first_seen_at_block=30_253_028,
        first_seen_at=datetime.datetime(2026, 3, 20, 12, 59),
        updated_at=datetime.datetime(2026, 11, 1),
        deposit_count=7,
        redeem_count=2,
    )
    database = VaultDatabase(
        rows={
            basis_funding: {"Name": "Pallas Basis & Funding", "Protocol": "<unknown ERC-7575>", "features": {ERC4626Feature.erc_7575_like}, "_detection_data": stored_detection, "_strategy_tags": {StrategyTag.arbitrage}},
            basis_hip_3: {"Name": "Pallas Vault Share", "Protocol": "Pallas", "features": {ERC4626Feature.pallas_like}, "_detection_data": hip_3_detection, "_high_water_mark": None, "Mgmt fee": 0.0145},
            unrelated: {"Name": "Unrelated", "Protocol": "Other"},
        }
    )
    database.write(data_dir / "vault-metadata-db.pickle")
    return basis_funding, basis_hip_3, unrelated


def _load_pallas_migration(monkeypatch: pytest.MonkeyPatch, fees: FeeData) -> object:
    """Load migration 133 from the packaged inventory with an offline Arbitrum reader.

    Only the RPC connection and the scanner record reader are replaced. The
    real classifier still has to map the address to Pallas.

    :param monkeypatch: Fixture that restores the replaced functions.
    :param fees: Fee data returned by the fake scanner record reader.
    :return: The migration's ``migrate()`` function.
    """

    def create_scan_record(web3: object, detection: ERC4262VaultDetection, block: int, token_cache: object) -> dict:
        # The adapter supplies no strategy tags; the scanner merge must keep the saved ones.
        return {"Name": "Pallas Basis & Funding", "Protocol": get_vault_protocol_name(detection.features), "features": set(detection.features), "_detection_data": detection, "_strategy_tags": None, "_fees": fees, "_high_water_mark": PallasVault.high_water_mark}

    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=ARBITRUM_CHAIN_ID, block_number=532_000_000))
    monkeypatch.setattr(vault_onboarding, "create_chain_web3", lambda chain_id: web3)
    script = next(spec for spec in discover_migrations() if spec.name == MIGRATION_NAME)
    migrate = runpy.run_path(str(script.path))["migrate"]
    monkeypatch.setitem(migrate.__globals__, "create_vault_scan_record", create_scan_record)
    return migrate


def test_pallas_migration_reclassifies_arbitrum_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Rebuild a stored unknown Basis & Funding row as Pallas without losing discovery data.

    Production discovered Basis & Funding before Pallas' Arbitrum addresses
    were listed, so its row carried only ``erc_7575_like``. The migration must
    classify it as Pallas with its fees, keep the stored first-seen data and
    activity counts, retain saved strategy tags, add the shared high-water
    mark to the HyperEVM row and leave unrelated rows alone. Alpha Factor is
    reported missing rather than created.

    :param tmp_path:
        Disposable pipeline data directory.
    :param monkeypatch:
        Replaces the Arbitrum connection and the scanner record reader.
    :return:
        ``None``. Assertions validate the staged and persisted metadata.
    """
    basis_funding, basis_hip_3, unrelated = _write_pallas_migration_database(tmp_path)
    fees = FeeData(fee_mode=VaultFeeMode.internalised_minting, management=0.015, performance=0.17, deposit=0.0, withdraw=0.0)
    migrate = _load_pallas_migration(monkeypatch, fees)

    original = (tmp_path / "vault-metadata-db.pickle").read_bytes()
    preview = MigrationContext(tmp_path, True, script_name=MIGRATION_NAME)
    migrate(preview)
    assert (tmp_path / "vault-metadata-db.pickle").read_bytes() == original
    assert preview.other_data["rebuilt_rows"] == 1
    assert preview.other_data["high_water_mark_changes"] == 1
    assert preview.other_data["missing_specs"] == [
        VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_ALPHA_FACTOR_VAULT).as_string_id(),
        VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_DIRECTIONAL_VOLATILITY_VAULT).as_string_id(),
    ]
    assert preview.other_data["previous_protocols"] == {basis_funding.as_string_id(): "<unknown ERC-7575>"}

    migrate(MigrationContext(tmp_path, False, script_name=MIGRATION_NAME))
    persisted = VaultDatabase.read(tmp_path / "vault-metadata-db.pickle")
    row = persisted.rows[basis_funding]
    detection = row["_detection_data"]
    assert row["Protocol"] == "Pallas"
    assert row["features"] == {ERC4626Feature.pallas_like}
    assert row["_fees"] == fees
    assert row["_high_water_mark"] is HighWaterMark.vault_shared
    assert row["_strategy_tags"] == {StrategyTag.arbitrage}
    assert detection.features == {ERC4626Feature.pallas_like}
    assert (detection.first_seen_at_block, detection.first_seen_at, detection.deposit_count, detection.redeem_count) == (515_800_000, datetime.datetime(2026, 10, 18), 42, 3)
    assert persisted.rows[basis_hip_3]["_high_water_mark"] is HighWaterMark.vault_shared
    assert persisted.rows[basis_hip_3]["Mgmt fee"] == 0.0145
    assert persisted.rows[basis_hip_3]["_detection_data"].deposit_count == 7
    assert persisted.rows[unrelated] == {"Name": "Unrelated", "Protocol": "Other"}
    assert VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_ALPHA_FACTOR_VAULT) not in persisted.rows


def test_pallas_migration_fails_without_fees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop the migration when the rebuilt row lost its fees to a malformed read.

    The scanner substitutes empty fee data for a fee getter that returns
    malformed data, without flagging an RPC failure. Recording that row as
    repaired would leave the vault showing no fees, so the migration must fail
    and stage nothing.

    :param tmp_path:
        Disposable pipeline data directory.
    :param monkeypatch:
        Replaces the Arbitrum connection and the scanner record reader.
    :return:
        ``None``. Assertions validate the failure and unchanged staging.
    """
    _write_pallas_migration_database(tmp_path)
    broken_fees = FeeData(fee_mode=None, management=None, performance=None, deposit=None, withdraw=None)
    migrate = _load_pallas_migration(monkeypatch, broken_fees)
    original = (tmp_path / "vault-metadata-db.pickle").read_bytes()
    context = MigrationContext(tmp_path, False, script_name=MIGRATION_NAME)

    with pytest.raises(ValueError, match="fees"):
        migrate(context)

    assert (tmp_path / "vault-metadata-db.pickle").read_bytes() == original
    assert context.metadata().rows[VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT)]["Protocol"] == "<unknown ERC-7575>"
    assert context.metadata().rows[VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT)]["_high_water_mark"] is None


def _pallas_basis_funding_detection(features: set[ERC4626Feature]) -> ERC4262VaultDetection:
    """Build the stored detection record of the Basis & Funding row.

    :param features: Classifier features saved on the row.
    :return: Detection record as persisted in the metadata pickle.
    """
    return ERC4262VaultDetection(
        chain=ARBITRUM_CHAIN_ID,
        address=PALLAS_BASIS_FUNDING_VAULT,
        features=features,
        first_seen_at_block=515_742_013,
        first_seen_at=datetime.datetime(2026, 10, 17, 17, 55, 28),
        updated_at=datetime.datetime(2026, 12, 15),
        deposit_count=42,
        redeem_count=3,
    )


def test_pallas_strategy_tags() -> None:
    """Classify only the reviewed Basis & Funding deployment.

    The other Pallas vaults and a same-address contract on another chain have
    no reviewed classification and must report missing tags.

    :return:
        ``None``. Assertions validate the adapter's tag lookup.
    """
    for spec, expected in (
        (VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT), BASIS_FUNDING_STRATEGY_TAGS),
        (VaultSpec(ARBITRUM_CHAIN_ID, Web3.to_checksum_address(PALLAS_BASIS_FUNDING_VAULT)), BASIS_FUNDING_STRATEGY_TAGS),
        (VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT), None),
        (VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_ALPHA_FACTOR_VAULT), None),
        (VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT), None),
    ):
        vault = object.__new__(PallasVault)
        vault.spec = spec
        assert vault.get_strategy_tags() == expected


def test_pallas_metadata_migration_publishes_copy_and_tags(tmp_path: Path) -> None:
    """Publish the Basis & Funding copy and tags as the scanner would, and nothing else.

    The stored row must end up with exactly the normalised text and the tags
    that the Pallas adapter supplies on a metadata refresh, so a later scan
    does not rewrite them. Other fields and rows stay untouched, including
    the saved tags of an unreviewed Pallas vault, and a rerun changes nothing.

    :param tmp_path:
        Disposable pipeline data directory.
    :return:
        ``None``. Assertions validate the preview, the persisted row and the rerun.
    """
    basis_funding = VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT)
    hip_3 = VaultSpec(HYPERLIQUID_CHAIN_ID, PALLAS_BASIS_TRADING_HIP_3_VAULT)
    detection = _pallas_basis_funding_detection({ERC4626Feature.pallas_like})
    stored = {"Name": "Pallas Basis & Funding", "Protocol": "Pallas", "NAV": 225_794, "_detection_data": detection, "_description": None, "_short_description": None, "_strategy_tags": None}
    hip_3_row = {"Name": "Pallas Vault Share", "Protocol": "Pallas", "_description": None, "_strategy_tags": {StrategyTag.arbitrage}}
    VaultDatabase(rows={basis_funding: dict(stored), hip_3: dict(hip_3_row)}).write(tmp_path / "vault-metadata-db.pickle")
    script = next(spec for spec in discover_migrations() if spec.name == METADATA_MIGRATION_NAME)
    migrate = runpy.run_path(str(script.path))["migrate"]

    original = (tmp_path / "vault-metadata-db.pickle").read_bytes()
    preview = MigrationContext(tmp_path, True, script_name=METADATA_MIGRATION_NAME)
    migrate(preview)
    assert (tmp_path / "vault-metadata-db.pickle").read_bytes() == original
    assert preview.other_data["missing_specs"] == []
    assert preview.other_data["changed_fields"] == 3

    migrate(MigrationContext(tmp_path, False, script_name=METADATA_MIGRATION_NAME))
    persisted = VaultDatabase.read(tmp_path / "vault-metadata-db.pickle")
    row = persisted.rows[basis_funding]
    metadata = get_handwritten_vault_metadata(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT)
    assert row["_description"] == normalise_vault_description(metadata.description)
    assert row["_description"].startswith("#### Vault's trading strategy\n\n")
    assert row["_short_description"] == normalise_vault_short_description(metadata.short_description)
    assert "\n" not in row["_short_description"]
    assert row["_strategy_tags"] == BASIS_FUNDING_STRATEGY_TAGS
    changed = {"_description", "_short_description", "_strategy_tags"}
    assert {key: value for key, value in row.items() if key not in changed} == {key: value for key, value in stored.items() if key not in changed}
    assert persisted.rows[hip_3] == hip_3_row

    rerun = MigrationContext(tmp_path, False, script_name=METADATA_MIGRATION_NAME)
    migrate(rerun)
    assert rerun.other_data["changed_fields"] == 0


def test_pallas_metadata_migration_requires_pallas_row(tmp_path: Path) -> None:
    """Refuse to update a row that migration 133 has not reclassified yet.

    :param tmp_path:
        Disposable pipeline data directory.
    :return:
        ``None``. Assertions validate the failure and the unchanged file.
    """
    spec = VaultSpec(ARBITRUM_CHAIN_ID, PALLAS_BASIS_FUNDING_VAULT)
    detection = _pallas_basis_funding_detection({ERC4626Feature.erc_7575_like})
    VaultDatabase(rows={spec: {"Name": "Pallas Basis & Funding", "Protocol": "<unknown ERC-7575>", "_detection_data": detection}}).write(tmp_path / "vault-metadata-db.pickle")
    original = (tmp_path / "vault-metadata-db.pickle").read_bytes()
    script = next(spec for spec in discover_migrations() if spec.name == METADATA_MIGRATION_NAME)
    migrate = runpy.run_path(str(script.path))["migrate"]

    with pytest.raises(ValueError, match="run migration 133 first"):
        migrate(MigrationContext(tmp_path, False, script_name=METADATA_MIGRATION_NAME))

    assert (tmp_path / "vault-metadata-db.pickle").read_bytes() == original
