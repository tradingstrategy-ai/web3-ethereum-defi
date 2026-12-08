"""Refresh TokenizedAccount and LendingPool Upshift fees in persisted metadata."""

import copy
import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from eth_typing import HexAddress
from web3 import Web3

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.upshift import vault as upshift_vault
from eth_defi.erc_4626.vault_protocol.upshift.vault import UpshiftVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.fee import FeeData, VaultFeeMode
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols import migration as runner
from eth_defi.vault_protocols.repairs import upshift

#: Upshift Edge USDC on reviewed TokenizedAccount 0xa47e4dc2, 50 bps.
REVIEWED = VaultSpec(1, "0xeaa3b922e9febca37d1c02d2142a59595094c605")
#: Upshift AZT, mocked behind an implementation outside the reviewed list.
UNREVIEWED = VaultSpec(1, "0x69fc3f84fd837217377d9dae0212068ceb65818e")
#: Multi-asset vault whose fees the old adapter already read.
MULTI_ASSET = VaultSpec(1, "0x74ad2f789ed583dbd141bbdafc673fe1f033718b")
#: Upshift deployment on a chain without reviewed implementations.
OTHER_CHAIN = VaultSpec(999, "0xcfe06d2499ae635830d11859941e76354d5717cc")

IMPLEMENTATIONS = {
    REVIEWED.vault_address: "0xa47e4dc22857a30b5ca3851a80d1852b6b94ae13",
    UNREVIEWED.vault_address: "0x0000000000000000000000000000000000000001",
}

UNKNOWN_FEES = FeeData(fee_mode=None, management=None, performance=None, deposit=0.0, withdraw=0.0)


@pytest.fixture
def fee_database() -> VaultDatabase:
    """Create rows as the previous adapter persisted them.

    :return: Isolated database with legacy, multi-asset and other-chain Upshift rows.
    """
    rows = {}
    for spec in (REVIEWED, UNREVIEWED, MULTI_ASSET, OTHER_CHAIN):
        features = {ERC4626Feature.upshift_like}
        if spec == MULTI_ASSET:
            features.add(ERC4626Feature.upshift_multi_asset_like)
        detection = ERC4262VaultDetection(spec.chain_id, spec.vault_address, 42, datetime.datetime(2026, 9, 1), features, datetime.datetime(2026, 10, 1), 27, 1)
        rows[spec] = {
            "Address": spec.vault_address,
            "_detection_data": detection,
            "_fees": UNKNOWN_FEES,
            "Mgmt fee": None,
            "Perf fee": None,
            "Deposit fee": 0.0,
            "Withdraw fee": 0.0,
            "Protocol fee": None,
            "_notes": "Keep existing note",
        }
    return VaultDatabase(rows=rows, last_scanned_block={1: 1234})


@pytest.fixture
def fee_provider(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace RPC-owned reads around the real adapter.

    :param monkeypatch: Replaces the vault factory and implementation read.
    :return: Ethereum provider with a fixed head.
    """
    provider = MagicMock()
    provider.eth.chain_id = 1
    provider.eth.block_number = 123
    provider.block_tip_latency = 0

    def create_vault(web3: Web3, address: HexAddress, **kwargs: object) -> UpshiftVault:
        """Bind the real fee accessors to fixed contract observations.

        :param web3: Provider selected by the repair.
        :param address: Vault address from the persisted detection.
        :param kwargs: Features and block pin forwarded to the adapter.
        :return: Real adapter with its contract proxy replaced.
        """
        vault = UpshiftVault(Web3(), VaultSpec(web3.eth.chain_id, address), **kwargs)
        contract = MagicMock()
        contract.functions.managementFeePercent.return_value.call.return_value = 50
        contract.functions.withdrawalFee.return_value.call.return_value = 0
        vault.__dict__["vault_contract"] = contract
        return vault

    monkeypatch.setattr(upshift, "create_vault_instance", create_vault)
    monkeypatch.setattr(upshift_vault, "fetch_eip1967_implementation", lambda web3, address, block: IMPLEMENTATIONS[address.lower()])
    return provider


def test_upshift_fee_refresh(fee_database: VaultDatabase, fee_provider: MagicMock) -> None:
    """Fill fees for reviewed implementations and leave every other row alone.

    :param fee_database: Rows with the previous adapter's unknown fees.
    :param fee_provider: Mocked Ethereum provider.
    """
    before = copy.deepcopy(fee_database.rows)
    result = upshift.refresh_upshift_fees(fee_database, lambda chain: fee_provider)

    assert result["inspected_rows"] == 2
    assert result["changed_rows"] == 1
    assert result["read_blocks"] == {"1": 123}
    reviewed = fee_database.rows[REVIEWED]
    assert reviewed["_fees"] == FeeData(fee_mode=VaultFeeMode.internalised_skimming, management=0.005, performance=0.0, deposit=0.0, withdraw=0.0)
    assert reviewed["Mgmt fee"] == pytest.approx(0.005)
    assert reviewed["Perf fee"] == 0.0
    assert reviewed["_notes"] == "Keep existing note"
    for spec in (UNREVIEWED, MULTI_ASSET, OTHER_CHAIN):
        assert fee_database.rows[spec] == before[spec]

    assert upshift.refresh_upshift_fees(fee_database, lambda chain: fee_provider)["changed_rows"] == 0


def test_upshift_fee_refresh_failed_read_is_atomic(fee_database: VaultDatabase, fee_provider: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """A later failed read leaves the earlier vault's proposed update unstaged.

    :param fee_database: Rows with the previous adapter's unknown fees.
    :param fee_provider: Mocked Ethereum provider.
    :param monkeypatch: Makes the second vault's withdrawal-fee read fail.
    """
    before = copy.deepcopy(fee_database.rows)
    create_vault = upshift.create_vault_instance

    def fail_later(*args: object, **kwargs: object) -> UpshiftVault:
        """Simulate a provider outage after the reviewed vault was read.

        :param args: Adapter constructor arguments.
        :param kwargs: Features and block pin.
        :return: Real adapter whose withdrawal-fee read fails for the second vault.
        """
        vault = create_vault(*args, **kwargs)
        if vault.spec == UNREVIEWED:
            vault.vault_contract.functions.withdrawalFee.return_value.call.side_effect = ConnectionError("RPC unavailable")
        return vault

    monkeypatch.setattr(upshift, "create_vault_instance", fail_later)
    with pytest.raises(ConnectionError):
        upshift.refresh_upshift_fees(fee_database, lambda chain: fee_provider)
    assert fee_database.rows == before


def test_upshift_fee_migration_preview_apply(tmp_path: Path, fee_database: VaultDatabase, fee_provider: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the packaged migration through preview and apply.

    :param tmp_path: Disposable data and scripts directories.
    :param fee_database: Rows with the previous adapter's unknown fees.
    :param fee_provider: Mocked Ethereum provider.
    :param monkeypatch: Routes the repair's provider factory to the mock.
    """
    for name in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(upshift, "read_json_rpc_url", lambda chain: "unused")
    monkeypatch.setattr(upshift, "create_multi_provider_web3", lambda url: fee_provider)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    metadata = data_dir / "vault-metadata-db.pickle"
    fee_database.write(metadata)
    before = metadata.read_bytes()
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = next(spec for spec in runner.discover_migrations() if spec.number == 132)
    (scripts_dir / script.name).write_bytes(script.source)

    assert runner.run_pending_migrations(data_dir=data_dir, scripts_dir=scripts_dir, dry_run=True) == [script.name]
    assert metadata.read_bytes() == before
    assert runner.run_pending_migrations(data_dir=data_dir, scripts_dir=scripts_dir, dry_run=False) == [script.name]
    assert VaultDatabase.read(metadata).rows[REVIEWED]["Mgmt fee"] == pytest.approx(0.005)
