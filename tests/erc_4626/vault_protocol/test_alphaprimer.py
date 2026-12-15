"""AlphaPrimer vault adapter, classification and migration tests.

The guarded deposit and redemption lifecycle is covered by the ``alphaprimer``
profile in ``tests/guard/test_guard_simple_vault_standard_erc4626.py``.
"""

import datetime
import os
import runpy
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

from eth_defi.erc_4626.classification import _get_hardcoded_protocol_features, create_vault_instance_autodetect  # noqa: PLC2701
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.scan import fetch_deposit_permission
from eth_defi.erc_4626.vault_protocol.alphaprimer import vault as alphaprimer_module
from eth_defi.erc_4626.vault_protocol.alphaprimer.constants import ALPHAPRIMER_CHAIN_ID, ALPHAPRIMER_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.alphaprimer.vault import AlphaPrimerVault
from eth_defi.provider.anvil import AnvilLaunch, set_balance
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.testing.fork_blocks import ATOMA_LIFECYCLE_FORK_BLOCK
from eth_defi.trace import assert_transaction_success_with_explanation
from eth_defi.vault.base import DEPOSIT_CLOSED_PAUSED, VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositPermission, VaultFlowUnavailable
from eth_defi.vault.fee import FeeData, HighWaterMark, VaultFeeMode
from eth_defi.vault.risk import VaultTechnicalRisk
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext, discover_migrations
from eth_defi.vault_protocols.repairs import vault_onboarding

JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")

#: The vault was deployed after the canonical Arbitrum block, so reuse this
#: later block, which already has a committed RPC cache seed.
FORK_BLOCK = ATOMA_LIFECYCLE_FORK_BLOCK

#: Migration that reclassifies the stored vault.
MIGRATION_NAME = "135-alphaprimer-vault-metadata.py"

TARGET = VaultSpec(ALPHAPRIMER_CHAIN_ID, ALPHAPRIMER_VAULT_ADDRESS)

pytestmark = pytest.mark.xdist_group(f"fork:arbitrum:{FORK_BLOCK}")

needs_rpc = pytest.mark.skipif(JSON_RPC_ARBITRUM is None, reason="JSON_RPC_ARBITRUM needed to run this test")


@pytest.fixture
def anvil_fork(anvil_fork_pool: AnvilForkPool) -> Iterator[AnvilLaunch]:
    """Share one Arbitrum fork and undo each test's changes.

    :param anvil_fork_pool: Session pool owning the fixed-block forks.
    :return: Iterator yielding the pooled Anvil launch.
    """
    launch = anvil_fork_pool.get_launch(JSON_RPC_ARBITRUM, FORK_BLOCK)
    for _ in evm_snapshot_revert(launch):
        yield launch


@pytest.fixture
def vault(anvil_fork: AnvilLaunch, anvil_fork_pool: AnvilForkPool) -> AlphaPrimerVault:
    """Autodetect the vault on the shared fork.

    :param anvil_fork: Snapshot-isolated fork.
    :param anvil_fork_pool: Session pool supplying the connection.
    :return: AlphaPrimer adapter.
    """
    del anvil_fork
    vault = create_vault_instance_autodetect(anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, FORK_BLOCK), ALPHAPRIMER_VAULT_ADDRESS)
    assert isinstance(vault, AlphaPrimerVault)
    return vault


def test_alphaprimer_classification_is_chain_scoped() -> None:
    """Classify the address only on Arbitrum, as another chain may reuse it."""
    assert _get_hardcoded_protocol_features(ALPHAPRIMER_VAULT_ADDRESS, ALPHAPRIMER_CHAIN_ID) == {ERC4626Feature.alphaprimer_like}
    assert _get_hardcoded_protocol_features(ALPHAPRIMER_VAULT_ADDRESS, 1) is None


@needs_rpc
def test_alphaprimer_vault(vault: AlphaPrimerVault, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read the vault's fees, limits and metadata at a fixed block.

    :param vault: Autodetected AlphaPrimer adapter.
    :param monkeypatch: Simulates a later proxy upgrade.
    """
    assert vault.features == {ERC4626Feature.alphaprimer_like}
    assert vault.get_protocol_name() == "AlphaPrimer"
    assert vault.get_risk() is VaultTechnicalRisk.severe
    assert vault.name == "AlphaPrimer USDC Vault"
    assert vault.symbol == "apUSDC"
    assert vault.denomination_token.symbol == "USDC"
    assert vault.fetch_total_assets(FORK_BLOCK) == Decimal("50046.65206")
    assert vault.fetch_share_price(FORK_BLOCK) == pytest.approx(Decimal("3.014614"), abs=Decimal("0.000001"))

    assert vault.get_fee_data(FORK_BLOCK) == FeeData(fee_mode=VaultFeeMode.internalised_skimming, management=0.01, performance=0.1, deposit=0.0, withdraw=0.0)
    assert vault.get_high_water_mark() is HighWaterMark.vault_shared
    assert vault.get_estimated_lock_up() == datetime.timedelta(0)
    assert vault.get_strategy_tags() == {StrategyTag.algorithmic_trading, StrategyTag.lending, StrategyTag.lending_optimisation}
    assert vault.description.startswith("#### Vault's trading strategy\n\n")
    assert vault.short_description.startswith("The vault lends deposits on Aave, Compound or Fluid")

    assert vault.fetch_deposit_closed_reason() is None
    assert vault.fetch_minimum_deposit(FORK_BLOCK) == Decimal(1)
    assert fetch_deposit_permission(vault) is VaultDepositPermission.permissionless

    # An upgrade can add account checks or another minimum, so report both as unknown.
    monkeypatch.setattr(alphaprimer_module, "fetch_eip1967_implementation", lambda *_: "0x0000000000000000000000000000000000000001")
    assert vault.fetch_minimum_deposit(FORK_BLOCK) is None
    assert fetch_deposit_permission(vault) is VaultDepositPermission.unknown


@needs_rpc
def test_alphaprimer_paused_deposits(vault: AlphaPrimerVault) -> None:
    """Refuse a deposit as paused, not as a reached cap, after a real pause.

    :param vault: Autodetected AlphaPrimer adapter.
    """
    web3: Web3 = vault.web3
    guardian = vault.vault_contract.functions.guardian().call()
    set_balance(web3, guardian, Web3.to_wei(1, "ether"))
    web3.provider.make_request("anvil_impersonateAccount", [guardian])
    tx_hash = vault.vault_contract.functions.setDepositsPaused(True).transact({"from": guardian})
    assert_transaction_success_with_explanation(web3, tx_hash)

    assert vault.fetch_deposit_closed_reason() == DEPOSIT_CLOSED_PAUSED
    with pytest.raises(VaultFlowUnavailable) as exc_info:
        vault.get_deposit_manager().create_deposit_request(guardian, amount=Decimal(10))
    assert exc_info.value.preflight_result == "deposit_paused"


def _prepare_migration(data_dir: Path, monkeypatch: pytest.MonkeyPatch, fees: FeeData) -> object:
    """Write the generic production row and load the migration with an offline reader.

    The real classifier still has to map the address to AlphaPrimer.

    :param data_dir: Disposable pipeline data directory.
    :param monkeypatch: Restores the replaced functions.
    :param fees: Fee data returned by the fake scan record reader.
    :return: The migration's ``migrate()`` function.
    """
    detection = ERC4262VaultDetection(
        chain=ALPHAPRIMER_CHAIN_ID,
        address=ALPHAPRIMER_VAULT_ADDRESS,
        features=set(),
        first_seen_at_block=514_173_950,
        first_seen_at=datetime.datetime(2026, 10, 12, 16, 59, 49),
        updated_at=datetime.datetime(2026, 12, 14),
        deposit_count=53,
        redeem_count=40,
    )
    unrelated = VaultSpec(1, ALPHAPRIMER_VAULT_ADDRESS)
    VaultDatabase(rows={TARGET: {"Name": "AlphaPrimer USDC Vault", "Protocol": "ERC-4626", "features": set(), "_detection_data": detection}, unrelated: {"Name": "Unrelated"}}).write(data_dir / "vault-metadata-db.pickle")

    def create_scan_record(_web3: object, detection: ERC4262VaultDetection, _block: int, _token_cache: object) -> dict:
        return {"Name": "AlphaPrimer USDC Vault", "Protocol": "AlphaPrimer", "features": detection.features, "_detection_data": detection, "_fees": fees, "_deposit_permission": "permissionless", "_description": "Full", "_short_description": "Short."}

    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=ALPHAPRIMER_CHAIN_ID, block_number=533_500_000))
    monkeypatch.setattr(vault_onboarding, "create_chain_web3", lambda _chain_id: web3)
    script = next(spec for spec in discover_migrations() if spec.name == MIGRATION_NAME)
    migrate = runpy.run_path(str(script.path))["migrate"]
    monkeypatch.setitem(migrate.__globals__, "create_vault_scan_record", create_scan_record)
    return migrate


def test_alphaprimer_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reclassify the stored row and keep its discovery data.

    :param tmp_path: Disposable pipeline data directory.
    :param monkeypatch: Replaces the RPC connection and scan record reader.
    """
    fees = FeeData(fee_mode=VaultFeeMode.internalised_skimming, management=0.01, performance=0.1, deposit=0.0, withdraw=0.0)
    migrate = _prepare_migration(tmp_path, monkeypatch, fees)
    path = tmp_path / "vault-metadata-db.pickle"
    original = path.read_bytes()

    migrate(MigrationContext(tmp_path, True, script_name=MIGRATION_NAME))
    assert path.read_bytes() == original

    migrate(MigrationContext(tmp_path, False, script_name=MIGRATION_NAME))
    rows = VaultDatabase.read(path).rows
    detection = rows[TARGET]["_detection_data"]
    assert rows[TARGET]["Protocol"] == "AlphaPrimer"
    assert rows[TARGET]["_fees"] == fees
    assert detection.features == {ERC4626Feature.alphaprimer_like}
    assert (detection.first_seen_at_block, detection.deposit_count, detection.redeem_count) == (514_173_950, 53, 40)
    assert rows[VaultSpec(1, ALPHAPRIMER_VAULT_ADDRESS)] == {"Name": "Unrelated"}


def test_alphaprimer_migration_fails_without_fees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stage nothing when the scan record lost its fees to a failed read.

    :param tmp_path: Disposable pipeline data directory.
    :param monkeypatch: Replaces the RPC connection and scan record reader.
    """
    migrate = _prepare_migration(tmp_path, monkeypatch, FeeData(fee_mode=None, management=None, performance=None, deposit=None, withdraw=None))
    context = MigrationContext(tmp_path, False, script_name=MIGRATION_NAME)
    with pytest.raises(ValueError, match="fees"):
        migrate(context)
    assert context.metadata().rows[TARGET]["Protocol"] == "ERC-4626"
