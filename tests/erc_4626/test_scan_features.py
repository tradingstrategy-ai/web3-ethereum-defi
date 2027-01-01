"""Tests for ERC-4626 scan-record feature persistence."""

import datetime
import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
from eth_typing import HexAddress
from requests.exceptions import ReadTimeout

import eth_defi.erc_4626.scan as scan_module
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.lagoon import offchain_metadata
from eth_defi.erc_4626.vault_protocol.lagoon import vault as lagoon
from eth_defi.erc_4626.vault_protocol.morpho.offchain_metadata import MorphoVaultAPIStatus
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.erc_4626.vault_protocol.yearn.vault import YearnV3Vault
from eth_defi.research.vault_metrics import calculate_lifetime_metrics, export_lifetime_row
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, VaultSpec, WithdrawalDelayType, WithdrawalPeriod
from eth_defi.vault.deposit_redeem import VaultDepositManagerCapability
from eth_defi.vault.fee import FeeData, HighWaterMark, VaultFeeMode
from eth_defi.vault.flag import VaultFlag
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.price_source import PriceSource
from eth_defi.vault.rpc_scan_state import is_metadata_due
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.top_vaults_json import add_exported_vault
from eth_defi.vault.vaultdb import VaultDatabase


class _FakeToken:
    """Minimal token object for scan-record tests."""

    symbol = "USDC"

    def export(self) -> dict:
        """Return token metadata."""
        return {"symbol": self.symbol}


class _FakeVault:
    """Minimal vault object for scan-record tests."""

    address = "0x0000000000000000000000000000000000000001"
    symbol = "fvUSDC"
    name = "Feature Vault"
    denomination_token = _FakeToken()
    share_token = _FakeToken()
    description = "Feature vault description"
    short_description = "Feature vault"
    manager_name = "Feature Labs"
    morpho_offchain_data = None

    @staticmethod
    def get_fee_data() -> FeeData:
        """Return fee data."""
        return FeeData(
            fee_mode=VaultFeeMode.internalised_skimming,
            management=0.0,
            performance=0.0,
            deposit=0.0,
            withdraw=0.0,
        )

    @staticmethod
    def get_high_water_mark() -> HighWaterMark | None:
        """Return the default unclassified fee scope."""
        return None

    @staticmethod
    def fetch_total_assets(_block_identifier: int) -> float:
        """Return a small TVL so open/closed status checks are skipped."""
        return 100.0

    @staticmethod
    def fetch_total_supply(_block_identifier: int) -> float:
        """Return share supply."""
        return 100.0

    @staticmethod
    def get_estimated_lock_up() -> None:
        """Return no lock-up."""
        return None

    @staticmethod
    def get_withdrawal_period() -> WithdrawalPeriod:
        """Return withdrawal period metadata."""
        return WithdrawalPeriod(
            min_period=datetime.timedelta(days=1),
            max_period=datetime.timedelta(days=2),
            delay_type=WithdrawalDelayType.delay,
        )

    @staticmethod
    def get_flags() -> set:
        """Return no flags."""
        return set()

    @staticmethod
    def get_strategy_tags() -> None:
        """Report missing strategy classification."""
        return None

    @staticmethod
    def get_link() -> str:
        """Return vault link."""
        return "https://example.com/vault"

    @staticmethod
    def get_notes() -> None:
        """Return no vault notes."""
        return None

    @staticmethod
    def get_share_price_source() -> PriceSource:
        """Return the standard contract-state source."""
        return PriceSource.smart_contract_state

    @staticmethod
    def fetch_minimum_deposit(_block_identifier: int) -> Decimal:
        """Return a source-proven denomination-token minimum."""
        return Decimal("12.5")

    @staticmethod
    def fetch_minimum_redemption(_block_identifier: int) -> Decimal:
        """Return a source-proven absence of a redemption minimum."""
        return Decimal(0)

    @staticmethod
    def fetch_scan_record_extra_data() -> dict:
        """Return no protocol-specific scan fields."""
        return {}

    @staticmethod
    def is_whitelisted_deposit() -> bool:
        """Report that this generic fake has no permission-policy accessor."""
        raise NotImplementedError()


class _PermissionedFakeVault(_FakeVault):
    """Minimal vault with an explicit refusing manager capability."""

    @staticmethod
    def get_deposit_manager_capability() -> VaultDepositManagerCapability:
        """Return a manager capability with both public actions disabled."""
        return VaultDepositManagerCapability(can_deposit=False, can_redeem=False)

    @staticmethod
    def is_whitelisted_deposit() -> bool:
        """Report that deposits require account permission."""
        return True

    @staticmethod
    def get_whitelist_notes() -> str:
        """Return a classification caveat."""
        return "No permissioned hook checks were performed"


class _TaggedFakeVault(_FakeVault):
    """Minimal vault exposing the optional strategy-tag hook."""

    @staticmethod
    def get_strategy_tags() -> set[StrategyTag]:
        """Return one maintained strategy tag."""
        return {StrategyTag.algorithmic_trading}


class _BrokenStrategyTagFakeVault(_FakeVault):
    """Minimal vault whose optional strategy-tag hook fails."""

    @staticmethod
    def get_strategy_tags() -> set[StrategyTag]:
        """Raise a representative lookup error."""
        error_message = "classification mapping is unavailable"
        raise KeyError(error_message)


class _LegacyInstantFakeVault(_FakeVault):
    """Legacy adapter that explicitly reported a zero lock-up."""

    @staticmethod
    def get_estimated_lock_up() -> datetime.timedelta:
        """Return the old zero-duration lock-up representation."""
        return datetime.timedelta(0)

    @staticmethod
    def get_withdrawal_period() -> None:
        """Report no structured withdrawal timing metadata."""
        return None


class _ExplicitInstantFakeVault(_LegacyInstantFakeVault):
    """Legacy zero-lockup adapter that explicitly declares direct redemption."""

    @staticmethod
    def get_withdrawal_period() -> WithdrawalPeriod:
        """Return the adapter's explicit direct-redemption timing."""
        return INSTANT_WITHDRAWAL_PERIOD


def _create_detection(features: set[ERC4626Feature]) -> ERC4262VaultDetection:
    """Create a detection object."""
    timestamp = datetime.datetime(2026, 7, 3, tzinfo=datetime.UTC).replace(tzinfo=None)
    return ERC4262VaultDetection(
        chain=42161,
        address="0x0000000000000000000000000000000000000001",
        first_seen_at_block=1,
        first_seen_at=timestamp,
        features=features,
        updated_at=timestamp,
        deposit_count=1,
        redeem_count=1,
    )


def test_scan_record_does_not_read_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Normal metadata refresh leaves capacity to its independent loop."""
    # Use the existing fake adapter to detect any metadata-to-capacity dispatch.
    vault = _FakeVault()
    vault.fetch_withdrawal_capacity_limit = lambda *args, **kwargs: pytest.fail("Metadata read capacity")
    vault.fetch_withdrawal_capacity_observation = lambda *args, **kwargs: pytest.fail("Metadata read capacity")
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *args, **kwargs: vault)
    record = scan_module.create_vault_scan_record(None, _create_detection({ERC4626Feature.morpho_like}), block_identifier=123, token_cache={})
    assert record["Name"] == "Feature Vault"
    assert "_withdrawal_capacity_observation" not in record


@pytest.mark.parametrize("same_protocol", [False, True])
def test_metadata_merge_preserves_independent_capacity(same_protocol: bool) -> None:
    """A metadata replacement retains capacity only for an unchanged adapter identity."""
    database = VaultDatabase()
    detection = _create_detection({ERC4626Feature.morpho_like})
    spec = detection.get_spec()
    observation = {"status": "measured", "current_tvl": "10000", "refresh_interval_seconds": 86400}
    database.rows[spec] = {"Name": "Before", "NAV": Decimal(10000), "Denomination": "USDC", "features": detection.features, "_withdrawal_capacity_observation": observation}
    replacement = {"Name": "After", "NAV": Decimal(20000), "Denomination": "USDC", "features": detection.features if same_protocol else {ERC4626Feature.ipor_like}}
    database.update_leads_and_rows(detection.chain, 123, {}, {spec: replacement})
    assert database.rows[spec]["Name"] == "After"
    assert ("_withdrawal_capacity_observation" in database.rows[spec]) is same_protocol
    if same_protocol:
        assert database.rows[spec]["_withdrawal_capacity_observation"] == observation
    assert "_withdrawal_capacity_observation" not in replacement


def test_create_vault_scan_record_persists_machine_readable_features(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scan records persist feature flags both for humans and machines."""

    features = {ERC4626Feature.usdai_like, ERC4626Feature.erc_7540_like, ERC4626Feature.erc_7575_like}
    detection = _create_detection(features)

    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: _FakeVault())

    record = scan_module.create_vault_scan_record(
        web3=None,
        detection=detection,
        block_identifier=1,
        token_cache={},
    )

    assert record["features"] == features
    assert record["features"] is not record["_detection_data"].features
    assert record["_detection_data"].features == features
    assert "erc_7575_like" in record["Features"]
    assert record["_deposit_manager"] is None
    assert record["_withdrawal_period"] == WithdrawalPeriod(
        min_period=datetime.timedelta(days=1),
        max_period=datetime.timedelta(days=2),
        delay_type=WithdrawalDelayType.delay,
    )
    assert record["_lockup"] == datetime.timedelta(days=2)
    assert record["_share_price_source"] is PriceSource.smart_contract_state
    assert record["_minimum_deposit"] == Decimal("12.5")
    assert "_slow_metadata_checked_at" not in record
    assert record["_minimum_redemption"] == Decimal(0)


def test_scan_record_refreshes_minimum_deposit_after_30_days(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the saved minimum until due and retry a failed refresh on the next rebuild."""
    first_checked_at = datetime.datetime(2026, 9, 30)
    clock = SimpleNamespace(now=first_checked_at)
    monkeypatch.setattr(scan_module, "native_datetime_utc_now", lambda: clock.now)
    vault = _FakeVault()
    fetch_minimum = Mock(side_effect=[Decimal(100), ReadTimeout("Deposit floor RPC timeout"), None])
    monkeypatch.setattr(vault, "fetch_minimum_deposit", fetch_minimum)
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: vault)
    detection = _create_detection({ERC4626Feature.usdai_like})

    row = scan_module.create_vault_scan_record(None, detection, 123, {}, slow_metadata_cache={})
    assert row["_minimum_deposit"] == Decimal(100)
    assert row["_slow_metadata_checked_at"] == first_checked_at

    clock.now += datetime.timedelta(days=29)
    row = scan_module.create_vault_scan_record(None, detection, 124, {}, slow_metadata_cache=row)
    assert row["_minimum_deposit"] == Decimal(100)
    assert row["_slow_metadata_checked_at"] == first_checked_at
    fetch_minimum.assert_called_once_with(123)

    clock.now += datetime.timedelta(days=1)
    row = scan_module.create_vault_scan_record(None, detection, 125, {}, slow_metadata_cache=row)
    assert row["_minimum_deposit"] == Decimal(100)
    assert row["_slow_metadata_checked_at"] == first_checked_at
    fetch_minimum.assert_called_with(125)
    assert fetch_minimum.call_count == 2

    clock.now += datetime.timedelta(days=1)
    row = scan_module.create_vault_scan_record(None, detection, 126, {}, slow_metadata_cache=row)
    assert row["_minimum_deposit"] is None
    assert row["_slow_metadata_checked_at"] == clock.now

    clock.now += datetime.timedelta(days=1)
    row = scan_module.create_vault_scan_record(None, detection, 127, {}, slow_metadata_cache=row)
    assert row["_minimum_deposit"] is None
    fetch_minimum.assert_called_with(126)
    assert fetch_minimum.call_count == 3


@pytest.mark.parametrize(
    ("changes", "force_refresh"),
    [
        ({"features": set()}, False),
        ({"_denomination_token": {"address": "0x" + "1" * 40, "decimals": 6}}, False),
        ({}, True),
    ],
    ids=["features", "denomination", "forced"],
)
def test_scan_record_refreshes_slow_metadata_before_expiry(monkeypatch: pytest.MonkeyPatch, changes: dict, force_refresh: bool) -> None:
    """Refresh after a vault identity change or an explicit repair."""
    now = datetime.datetime(2026, 9, 30)
    monkeypatch.setattr(scan_module, "native_datetime_utc_now", lambda: now)
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: _FakeVault())
    detection = _create_detection({ERC4626Feature.usdai_like})
    previous = {"features": detection.features, "_minimum_deposit": Decimal(100), "_slow_metadata_checked_at": now - datetime.timedelta(days=1), **changes}

    row = scan_module.create_vault_scan_record(None, detection, 123, {}, slow_metadata_cache=previous, force_slow_metadata_refresh=force_refresh)

    assert row["_minimum_deposit"] == Decimal("12.5")
    assert row["_slow_metadata_checked_at"] == now


def test_scan_record_retries_failed_forced_minimum_deposit_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the saved floor while making a failed forced refresh due again."""
    now = datetime.datetime(2026, 9, 30)
    monkeypatch.setattr(scan_module, "native_datetime_utc_now", lambda: now)
    vault = _FakeVault()
    fetch_minimum = Mock(side_effect=[ReadTimeout("Deposit floor RPC timeout"), Decimal(50)])
    monkeypatch.setattr(vault, "fetch_minimum_deposit", fetch_minimum)
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: vault)
    detection = _create_detection({ERC4626Feature.usdai_like})
    previous = {"features": detection.features, "_minimum_deposit": Decimal(100), "_slow_metadata_checked_at": now - datetime.timedelta(days=1)}

    row = scan_module.create_vault_scan_record(None, detection, 123, {}, slow_metadata_cache=previous, force_slow_metadata_refresh=True)
    assert row["_minimum_deposit"] == Decimal(100)
    assert "_slow_metadata_checked_at" not in row

    row = scan_module.create_vault_scan_record(None, detection, 124, {}, slow_metadata_cache=row)
    assert row["_minimum_deposit"] == Decimal(50)
    assert row["_slow_metadata_checked_at"] == now
    assert fetch_minimum.call_count == 2


def test_morpho_lookup_status_reaches_scan_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a deferred API read distinct from successful empty warnings.

    The merge layer needs the actual result status to preserve old warnings.

    :param monkeypatch: Replace the adapter and network dependencies.
    """
    vault = _FakeVault()
    vault.morpho_api_result = SimpleNamespace(status=MorphoVaultAPIStatus.transient_error)
    monkeypatch.setattr(scan_module, "MorphoV1Vault", _FakeVault)
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: vault)
    record = scan_module.create_vault_scan_record(web3=None, detection=_create_detection({ERC4626Feature.morpho_like}), block_identifier=1, token_cache={})
    assert record["_morpho_api_status"] == "transient_error"
    spec = record["_detection_data"].get_spec()
    database = VaultDatabase(rows={spec: record})
    prices = pd.DataFrame({"id": spec.as_string_id(), "chain": 42161, "address": spec.vault_address, "block_number": [1, 2, 3], "share_price": [1.0, 1.01, 1.02], "total_assets": 100.0, "total_supply": 100.0, "event_count": 1, "returns_1h": [0.0, 0.01, 0.00990099]}, index=pd.date_range("2026-11-01", periods=3, freq="D"))
    exported = export_lifetime_row(calculate_lifetime_metrics(prices, database).iloc[0])
    assert "_morpho_api_status" not in exported


def test_create_vault_scan_record_normalises_descriptions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Persist normalised Markdown descriptions even when an adapter returns raw text.

    Paragraph breaks survive, literal escapes become real line breaks and the
    summary is flattened to one sentence. The scanner boundary also drops a
    note that duplicates the normalised description.

    :param monkeypatch:
        Fixture replacing the adapter factory with a metadata-only vault.
    """
    vault = _FakeVault()
    vault.description = "First paragraph.\r\n\r\n\r\nSecond  paragraph."
    vault.short_description = r"Short\nsummary. More details belong in the full description."
    monkeypatch.setattr(vault, "get_notes", lambda: vault.description)
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: vault)

    record = scan_module.create_vault_scan_record(
        web3=None,
        detection=_create_detection({ERC4626Feature.usdai_like}),
        block_identifier=1,
        token_cache={},
    )

    assert record["_description"] == "First paragraph.\n\nSecond paragraph."
    assert record["_short_description"] == "Short summary."
    assert record["_notes"] is None


def test_create_vault_scan_record_persists_deposit_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    """Persist permission policy beside an explicitly refusing manager."""
    detection = _create_detection({ERC4626Feature.usdai_like})

    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: _PermissionedFakeVault())

    record = scan_module.create_vault_scan_record(
        web3=None,
        detection=detection,
        block_identifier=1,
        token_cache={},
    )

    assert record["_deposit_manager"] == {
        "can_deposit": False,
        "can_redeem": False,
    }
    assert record["_deposit_permission"] == "whitelisted"
    assert record["_whitelist_notes"] == "No permissioned hook checks were performed"


def test_create_vault_scan_record_persists_strategy_tags(monkeypatch: pytest.MonkeyPatch) -> None:
    """Persist strategy tags returned by the VaultBase strategy hook."""
    detection = _create_detection({ERC4626Feature.usdai_like})
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: _TaggedFakeVault())

    record = scan_module.create_vault_scan_record(
        web3=None,
        detection=detection,
        block_identifier=1,
        token_cache={},
    )

    assert record["_strategy_tags"] == {StrategyTag.algorithmic_trading}


def test_create_vault_scan_record_treats_strategy_tag_errors_as_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A broken optional hook leaves strategy information explicitly missing."""
    detection = _create_detection({ERC4626Feature.usdai_like})
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: _BrokenStrategyTagFakeVault())

    record = scan_module.create_vault_scan_record(
        web3=None,
        detection=detection,
        block_identifier=1,
        token_cache={},
    )

    assert record["_strategy_tags"] is None


def test_vault_database_merge_preserves_existing_strategy_tags() -> None:
    """A rescan without a classification does not erase persisted tags."""
    spec = VaultSpec(1, "0x0000000000000000000000000000000000000001")
    database = VaultDatabase(
        rows={
            spec: {
                "Name": "Existing vault",
                "_strategy_tags": {StrategyTag.algorithmic_trading},
            }
        }
    )

    database._merge_rows(
        {
            spec: {
                "Name": "Fresh vault",
                "Denomination": "USDC",
                "_strategy_tags": None,
            }
        }
    )

    assert database.rows[spec]["_strategy_tags"] == {StrategyTag.algorithmic_trading}


def test_create_vault_scan_record_does_not_infer_instant_from_legacy_zero_lockup(monkeypatch: pytest.MonkeyPatch) -> None:
    """A legacy lock-up estimate cannot establish a withdrawal lifecycle."""
    detection = _create_detection({ERC4626Feature.usdai_like})
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: _LegacyInstantFakeVault())

    record = scan_module.create_vault_scan_record(
        web3=None,
        detection=detection,
        block_identifier=1,
        token_cache={},
    )

    assert record["_withdrawal_period"] is None
    assert record["_lockup"] == datetime.timedelta(0)


def test_create_vault_scan_record_exports_explicit_instant_period(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only an adapter's explicit direct-redemption declaration exports ``instant``."""
    detection = _create_detection({ERC4626Feature.usdai_like})
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: _ExplicitInstantFakeVault())

    record = scan_module.create_vault_scan_record(
        web3=None,
        detection=detection,
        block_identifier=1,
        token_cache={},
    )

    assert record["_withdrawal_period"] == WithdrawalPeriod(
        min_period=datetime.timedelta(0),
        max_period=datetime.timedelta(0),
        delay_type=WithdrawalDelayType.instant,
    )


def test_vault_database_dataframe_falls_back_to_detection_features() -> None:
    """Old pickles without top-level ``features`` still display protocol names."""

    features = {ERC4626Feature.usdai_like, ERC4626Feature.erc_7540_like, ERC4626Feature.erc_7575_like}
    detection = _create_detection(features)
    row = {
        "Name": "Staked USDai",
        "Denomination": "USDai",
        "NAV": 100.0,
        "_detection_data": detection,
    }

    df = VaultDatabase.to_dataframe([row])

    assert df.iloc[0]["protocol"] == "USDai"
    assert df.iloc[0]["vault_address"] == detection.address


def test_existing_unlisted_lagoon_text_reaches_scan_and_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A due metadata read updates an existing vault without approving listing.

    Use real Lagoon snapshot/accessor code through scanner row construction,
    database merge, lifetime metrics and the JSON serialiser. Only onchain
    inputs and public provider responses are replaced.
    """

    detection = _create_detection({ERC4626Feature.lagoon_like})
    clock = datetime.datetime(2026, 11, 10)
    raw = {"chain": {"id": 42161}, "address": detection.address, "name": "Unlisted vault", "description": "First paragraph.\n\nSecond paragraph.", "shortDescription": "New summary. Extra sentence.", "curators": [{"id": "example", "name": "Example Manager"}]}
    monkeypatch.setattr(offchain_metadata, "_fetch_vault_listing_page", lambda *args, **kwargs: {"vaults": [], "hasNextPage": False})
    monkeypatch.setattr(offchain_metadata, "_fetch_detail_response", lambda *args: offchain_metadata.LagoonDetailResponse(raw, "success"))
    real_fetch = offchain_metadata.fetch_lagoon_metadata_snapshot
    monkeypatch.setattr(lagoon, "fetch_lagoon_metadata_snapshot", lambda chain, address: real_fetch(chain, address, clock, tmp_path))
    monkeypatch.setattr(scan_module, "LagoonVault", _FakeVault)
    for name in ("fetch_metadata_snapshot_for_scan", "lagoon_metadata_snapshot", "lagoon_metadata", "description", "short_description", "manager_name", "fetch_scan_record_extra_data", "fetch_lagoon_status"):
        monkeypatch.setattr(_FakeVault, name, lagoon.LagoonVault.__dict__[name], raising=False)
    monkeypatch.setattr(_FakeVault, "get_high_water_mark", lagoon.LagoonVault.get_high_water_mark)
    monkeypatch.setattr(_FakeVault, "high_water_mark", lagoon.LagoonVault.high_water_mark, raising=False)
    monkeypatch.setattr(_FakeVault, "chain_id", 42161, raising=False)
    monkeypatch.setattr(_FakeVault, "vault_address", detection.address, raising=False)
    monkeypatch.setattr(_FakeVault, "get_flags", lambda self: self.fetch_lagoon_status().flags)
    monkeypatch.setattr(_FakeVault, "_fetch_paused", lambda self: False, raising=False)
    vault = _FakeVault()
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *args, **kwargs: vault)
    old_row = {"Name": "Existing", "features": detection.features, "_description": None, "_short_description": None}
    database = VaultDatabase(rows={detection.get_spec(): old_row})
    assert is_metadata_due({"checked_at": (clock - datetime.timedelta(days=7)).isoformat(), "next_attempt_at": clock.isoformat(), "features": ["lagoon_like"], "classifier_version": "fixed"}, ["lagoon_like"], "fixed", clock)
    record = scan_module.create_vault_scan_record(None, detection, 1, token_cache={})
    database._merge_rows({detection.get_spec(): record})
    assert record["_manager_name"] == "Example Manager"
    assert record["_flags"] == {VaultFlag.unlisted}
    prices = pd.DataFrame({"id": detection.get_spec().as_string_id(), "chain": 42161, "address": detection.address, "block_number": [1, 2, 3], "share_price": [1.0, 1.01, 1.02], "total_assets": 100.0, "total_supply": 100.0, "event_count": 1, "returns_1h": [0.0, 0.01, 0.00990099]}, index=pd.date_range("2026-11-01", periods=3, freq="D"))
    exported = export_lifetime_row(calculate_lifetime_metrics(prices, database).iloc[0])
    parsed = json.loads(json.dumps(exported, allow_nan=False))
    assert parsed["high_water_mark"] == "vault_shared"
    assert parsed["short_description"] == "New summary."
    assert parsed["description"] == "First paragraph.\n\nSecond paragraph."
    assert parsed["flags"] == ["unlisted"]
    assert "_lagoon_scan_snapshot" not in vault.__dict__
    raw["description"] = "Later strategy."
    clock += datetime.timedelta(days=1)
    assert vault.description == "Later strategy."


@pytest.mark.parametrize("address,yearn", [("0xb038cf3e233b78225f6d350ac8319bec8457db4a", False), ("0xa5afd3a598ef000a5edd96ed65929ac7a6feea39", True)])
def test_birch_hill_descriptions_scan_and_export(monkeypatch: pytest.MonkeyPatch, address: HexAddress, *, yearn: bool) -> None:
    """Carry maintained adapter copy into scan rows and individual JSON records.

    Replace unrelated chain reads while using each real adapter's description
    accessors. The public exporter must preserve paragraphs and plain summaries.

    :param monkeypatch: Replace the scanner's network-bound adapter factory.
    :param address: Reviewed Base deployment.
    :param yearn: Select the Flagship adapter rather than Morpho V2.
    """
    adapter = YearnV3Vault(None, VaultSpec(8453, address)) if yearn else MorphoV2Vault(None, VaultSpec(8453, address))
    metadata = get_handwritten_vault_metadata(8453, address)
    vault = _FakeVault()
    vault.description = adapter.description
    vault.short_description = adapter.short_description
    assert vault.description == metadata.description
    assert vault.short_description == metadata.short_description
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: vault)
    record = scan_module.create_vault_scan_record(None, _create_detection({ERC4626Feature.yearn_v3_like if yearn else ERC4626Feature.morpho_v2_like}), 1, {})
    assert record["_description"] == metadata.description
    assert record["_short_description"] == metadata.short_description
    exported = {}
    add_exported_vault(exported, address, 1, {"description": record["_description"], "short_description": record["_short_description"]})
    decoded = json.loads(json.dumps(exported[address][1]))
    assert decoded["description"] == metadata.description
    assert decoded["short_description"] == metadata.short_description
    assert "\n\n" in decoded["description"]
    assert all(char not in decoded["short_description"] for char in ("\n", "*", "["))
    assert get_handwritten_vault_metadata(1, address) is None


def test_metadata_scan_adds_chain_scoped_podcast_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Include the interview tag alongside protocol tags in a normal scan.

    A contract at the same address on another chain keeps its own tags.

    :param monkeypatch: Use a local adapter double to avoid RPC reads.
    """
    vault = _FakeVault()
    vault.get_strategy_tags = lambda: {StrategyTag.lending}
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: vault)
    detection = replace(_create_detection({ERC4626Feature.euler_like}), chain=143, address="0x438CedCe647491b1D93a73d491eC19A50194c222")
    monad_row = scan_module.create_vault_scan_record(None, detection, block_identifier=123, token_cache={})
    other_row = scan_module.create_vault_scan_record(None, replace(detection, chain=1), block_identifier=123, token_cache={})
    assert monad_row["_strategy_tags"] == {StrategyTag.lending, StrategyTag.podcast_available}
    assert other_row["_strategy_tags"] == {StrategyTag.lending}


def test_metadata_rescan_preserves_tags_when_only_podcast_coverage_is_available(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retain saved classifications when a reviewed vault has no adapter tags.

    :param monkeypatch: Use a local adapter with no strategy classifications.
    """
    monkeypatch.setattr(scan_module, "create_vault_instance", lambda *_args, **_kwargs: _FakeVault())
    detection = replace(_create_detection({ERC4626Feature.ember_like}), chain=1, address="0x9be9294722f8aad37b11a9792be2c782182cafa2")
    spec = detection.get_spec()
    database = VaultDatabase(rows={spec: {"Name": "Ember Earn", "_strategy_tags": {StrategyTag.lending}}})
    record = scan_module.create_vault_scan_record(None, detection, block_identifier=123, token_cache={})
    assert record["_strategy_tags"] == {StrategyTag.podcast_available}
    database.update_leads_and_rows(detection.chain, 123, {}, {spec: record})
    assert database.rows[spec]["_strategy_tags"] == {StrategyTag.lending, StrategyTag.podcast_available}
