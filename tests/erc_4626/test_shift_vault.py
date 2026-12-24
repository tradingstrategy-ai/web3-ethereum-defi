"""Test ShiftVault hardcoded routing and safe public-flow handling."""

import importlib
import pickle  # noqa: S403 - Compatibility test uses a fixed trusted pickle literal.
import shutil
from pathlib import Path
from unittest.mock import Mock

import pytest
from web3 import Web3

from eth_defi.erc_4626.classification import _get_hardcoded_protocol_features  # noqa: PLC2701
from eth_defi.erc_4626.core import ERC4626Feature, get_vault_protocol_name
from eth_defi.erc_4626.discovery_base import DEFAULT_HARDCODED_VAULT_LEAD_SOURCES
from eth_defi.erc_4626.scan import fetch_deposit_permission
from eth_defi.erc_4626.vault_protocol.shift.vault import ShiftVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositPermission
from eth_defi.vault.fee import VaultFeeMode, get_vault_fee_mode
from eth_defi.vault.risk import VaultTechnicalRisk, get_vault_risk
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations

LTLLP_SPEC = VaultSpec(42161, "0x956bdd9c18b786b082fd50c52722d254f0cb6964")


def test_shift_allow_list_note_migration(tmp_path: Path) -> None:
    """Refresh saved notes and preserve the existing admission decisions."""
    spec = next(spec for spec in discover_migrations() if spec.name == "128-shift-allow-list-notes.py")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copyfile(spec.path, scripts / spec.name)
    other_chain = VaultSpec(1, LTLLP_SPEC.vault_address)
    old_note = "Shift membership is unavailable."
    untouched = {"_whitelist_notes": old_note}
    existing = {"_whitelist_notes": old_note, "_deposit_permission": "permissionless"}
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows={LTLLP_SPEC: existing, other_chain: untouched}).write(path)
    before = path.read_bytes()

    assert run_pending_migrations(data_dir=tmp_path, scripts_dir=scripts) == [spec.name]
    assert path.read_bytes() == before
    assert run_pending_migrations(data_dir=tmp_path, scripts_dir=scripts, dry_run=False, provenance={}) == [spec.name]
    assert VaultDatabase.read(path).rows == {
        LTLLP_SPEC: {**existing, "_whitelist_notes": ShiftVault.whitelist_notes},
        other_chain: untouched,
    }


def test_shift_discovery_and_protocol_metadata() -> None:
    """Discover ltLLP on Arbitrum and apply Shift's protocol classifications."""
    shift_leads = dict(DEFAULT_HARDCODED_VAULT_LEAD_SOURCES)["Shift"]
    assert any(lead[:3] == (42161, LTLLP_SPEC.vault_address, 434_181_142) for lead in shift_leads)
    features = _get_hardcoded_protocol_features(LTLLP_SPEC.vault_address, chain_id=42161)
    assert features == {ERC4626Feature.shift_like}
    assert get_vault_protocol_name(features) == "Shift"
    assert get_vault_fee_mode("Shift", LTLLP_SPEC.vault_address) == VaultFeeMode.internalised_minting
    assert get_vault_risk("Shift") == VaultTechnicalRisk.low
    assert ShiftVault(Web3(), LTLLP_SPEC).get_deposit_manager_capability().as_initial_public_schema() == {"can_deposit": False, "can_redeem": False}

    assert _get_hardcoded_protocol_features(LTLLP_SPEC.vault_address, chain_id=1) is None
    with pytest.raises(RuntimeError, match="Unsupported ShiftVault"):
        ShiftVault(Web3(), VaultSpec(1, LTLLP_SPEC.vault_address))


@pytest.mark.parametrize(
    ("paused", "whitelisted", "permission", "deposit_reason", "redemption_reason"),
    [
        pytest.param(False, False, VaultDepositPermission.permissionless, None, None, id="open"),
        pytest.param(False, True, VaultDepositPermission.whitelisted, "Shift deposit allow-list is enabled", None, id="allow-list"),
        pytest.param(True, False, VaultDepositPermission.permissionless, "Shift deposits are paused", "Shift withdrawals are paused", id="paused"),
        pytest.param(True, True, VaultDepositPermission.whitelisted, "Shift deposits are paused", "Shift withdrawals are paused", id="paused-with-allow-list"),
    ],
)
def test_shift_admission_and_closure_reasons(
    monkeypatch: pytest.MonkeyPatch,
    *,
    paused: bool,
    whitelisted: bool,
    permission: VaultDepositPermission,
    deposit_reason: str | None,
    redemption_reason: str | None,
) -> None:
    """Keep investor admission independent of the vault's current availability."""
    shift_vault = ShiftVault(Web3(), LTLLP_SPEC)
    contract = Mock()
    contract.functions.whitelistEnabled().call.return_value = whitelisted
    contract.functions.paused().call.return_value = paused
    monkeypatch.setattr(shift_vault, "shift_contract", contract)
    assert fetch_deposit_permission(shift_vault) == permission
    assert shift_vault.fetch_deposit_closed_reason() == deposit_reason
    assert shift_vault.fetch_redemption_closed_reason() == redemption_reason


@pytest.mark.parametrize(
    ("module_name", "symbol"),
    [
        ("constants", "SHIFT_VAULT_PRODUCTS"),
        ("descriptions", "get_shift_vault_description"),
        ("historical", "ShiftVaultHistoricalReader"),
        ("vault", "ShiftVault"),
    ],
)
def test_shift_legacy_imports_are_identical(module_name: str, symbol: str) -> None:
    """Preserve public compatibility imports and the persisted adapter path."""
    legacy = importlib.import_module(f"eth_defi.tokenised_fund.shift.{module_name}")
    canonical = importlib.import_module(f"eth_defi.erc_4626.vault_protocol.shift.{module_name}")
    assert getattr(legacy, symbol) is getattr(canonical, symbol)
    if module_name == "vault":
        assert legacy.SHIFT_VAULT_READ_ABI is canonical.SHIFT_VAULT_READ_ABI
        assert legacy.SHIFT_TVL_FEED_READ_ABI is canonical.SHIFT_TVL_FEED_READ_ABI
        old_pickle = b"ceth_defi.tokenised_fund.shift.vault\nShiftVault\n."
        assert pickle.loads(old_pickle) is ShiftVault  # noqa: S301 - Fixed trusted legacy global reference.
