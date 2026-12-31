"""Keep researched curator-vault copy through adapters, scans and export."""

import datetime
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from eth_defi.erc_4626 import scan
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.lagoon.offchain_metadata import LagoonMetadataSnapshot
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.research.vault_metrics import calculate_hourly_returns_for_all_vaults, calculate_lifetime_metrics, export_lifetime_row
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.fee import FeeData, VaultFeeMode
from eth_defi.vault.handwritten_metadata import LAGOON_CURATOR_VAULT_METADATA, get_handwritten_vault_metadata

#: Representative deployments for curated description lookups.
LAGOON_SPEC = VaultSpec(1, "0x7d2c2f54792ad72cb834d298f542145b06b703cb")
MORPHO_SPEC = VaultSpec(1, "0x845339546d90e6e21fdb9638cc7d8d15ebb5e4ac")

#: Reviewed deployment without substantive individual strategy evidence.
UNDESCRIBED_SPEC = VaultSpec(1, "0x10dbaf26e61db145c9af764fcd3bdd3993e3ce8a")


@pytest.mark.parametrize("spec", [LAGOON_SPEC, MORPHO_SPEC])
def test_reviewed_copy_precedes_provider(spec: VaultSpec, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep reviewed Lagoon and Morpho overrides available without provider reads.

    A failing provider property detects accidental ordering regressions. Both
    Morpho versions must retain the same maintained copy.

    :param spec: Reviewed chain and address.
    :param monkeypatch: Prevent provider text reads for overridden Lagoon rows.
    :return: None after testing accessor precedence and output formatting.
    """
    metadata = LAGOON_CURATOR_VAULT_METADATA[spec.chain_id, spec.vault_address]
    classes = (MorphoV1Vault, MorphoV2Vault) if spec == MORPHO_SPEC else (LagoonVault,)
    monkeypatch.setattr(LagoonVault, "lagoon_metadata", property(Mock(side_effect=AssertionError("Override should not fetch provider text"))))
    for cls in classes:
        vault = cls.__new__(cls)
        vault.spec = spec
        assert vault.description == metadata.description
        assert vault.short_description == metadata.short_description
    assert metadata.description.startswith("#### Vault's trading strategy\n\n")
    assert normalise_vault_description(metadata.description) == metadata.description
    assert normalise_vault_short_description(metadata.short_description) == metadata.short_description
    assert not metadata.link or metadata.link.startswith("https://tradingstrategy.ai/vaults/")


def test_wrong_chain_retains_provider_copy() -> None:
    """Do not apply an override to an unrelated same-address deployment.

    The normal Lagoon cache still supplies both fields when no exact match exists.

    :return: None after verifying the independent provider descriptions.
    """
    vault = LagoonVault.__new__(LagoonVault)
    vault.spec = VaultSpec(8453, LAGOON_SPEC.vault_address)
    vault.__dict__["_lagoon_scan_snapshot"] = LagoonMetadataSnapshot({"description": "Provider strategy.", "short_description": "Provider summary. Extra sentence."}, True, "success", None)
    assert vault.description == "Provider strategy."
    assert vault.short_description == "Provider summary."


@pytest.mark.parametrize("spec", [LAGOON_SPEC, UNDESCRIBED_SPEC])
def test_copy_reaches_scanner_and_public_json(spec: VaultSpec, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pass real adapter text through the scanner and individual vault JSON.

    Only unrelated RPC-backed properties are stubbed. Daily synthetic prices
    supply the lifetime exporter with its required metrics and timestamps.

    :param spec: Lagoon deployment with or without reviewed strategy copy.
    :param monkeypatch: Replace RPC reads while retaining text accessors.
    :return: None after confirming both fields survive the publication path.
    """
    vault = LagoonVault.__new__(LagoonVault)
    vault.spec = spec
    vault.__dict__["share_token"] = SimpleNamespace(name="Original share name", symbol="SHARE", export=Mock(return_value={"symbol": "SHARE"}))
    vault.__dict__["denomination_token"] = SimpleNamespace(symbol="USDC", export=Mock(return_value={"symbol": "USDC"}))
    monkeypatch.setattr(LagoonVault, "manager_name", property(lambda _self: "Previous manager"))
    monkeypatch.setattr(vault, "fetch_metadata_snapshot_for_scan", Mock())
    vault.__dict__["_lagoon_scan_snapshot"] = LagoonMetadataSnapshot(None, False, "success", None)
    monkeypatch.setattr(scan, "create_vault_instance", Mock(return_value=vault))
    monkeypatch.setattr(scan, "_fetch_activity_status", Mock(return_value={}))
    monkeypatch.setattr(scan, "_fetch_lending_stats", Mock(return_value={}))
    methods = {
        "get_fee_data": FeeData(fee_mode=VaultFeeMode.internalised_skimming, management=0.0, performance=0.1, deposit=0.0, withdraw=0.0),
        "fetch_total_assets": Decimal(100_000),
        "fetch_total_supply": Decimal(100_000),
        "get_withdrawal_period": None,
        "get_estimated_lock_up": None,
        "get_flags": set(),
        "get_strategy_tags": None,
        "get_link": "https://example.invalid",
        "get_notes": "Preserve operator note",
        "get_deposit_manager_capability": None,
        "get_whitelist_notes": None,
        "fetch_minimum_deposit": None,
        "fetch_minimum_redemption": None,
        "fetch_scan_record_extra_data": {},
    }
    for method, value in methods.items():
        monkeypatch.setattr(vault, method, Mock(return_value=value))
    monkeypatch.setattr(scan, "fetch_deposit_permission", Mock(return_value=SimpleNamespace(value="unknown")))
    first_seen = datetime.datetime(2026, 9, 1)  # noqa: DTZ001 - Repository timestamps are naive UTC.
    detection = ERC4262VaultDetection(chain=spec.chain_id, address=spec.vault_address, first_seen_at_block=1, first_seen_at=first_seen, updated_at=first_seen, features={ERC4626Feature.lagoon_like}, deposit_count=10, redeem_count=10)
    record = scan.create_vault_scan_record(web3=None, detection=detection, block_identifier=1, token_cache={})
    metadata = get_handwritten_vault_metadata(spec.chain_id, spec.vault_address)
    expected_long = metadata.description if metadata else None
    expected_short = metadata.short_description if metadata else None
    assert record["_description"] == expected_long
    assert record["_short_description"] == expected_short
    prices = pd.DataFrame({"id": spec.as_string_id(), "address": spec.vault_address, "chain": spec.chain_id, "block_number": range(35), "share_price": [1 + i * 0.0001 for i in range(35)], "total_assets": 100_000.0, "total_supply": 100_000.0, "event_count": 20}, index=pd.date_range(first_seen, periods=35, freq="D"))
    metrics = calculate_lifetime_metrics(calculate_hourly_returns_for_all_vaults(prices), {spec: record})
    exported = json.loads(json.dumps(export_lifetime_row(metrics.iloc[0]), allow_nan=False))
    assert exported["description"] == expected_long
    assert exported["short_description"] == expected_short
    assert exported["name"] == "Original share name"


@pytest.mark.parametrize("provider_copy", [None, "The vault lends stablecoins to earn borrower interest."])
def test_missing_copy_remains_empty_and_allows_future_provider_text(provider_copy: str | None) -> None:
    """Keep missing descriptions empty without suppressing future genuine copy.

    An absent handwritten entry must use normal provider fallback, so a later
    source update can fill either field without another override change.

    :param provider_copy: Missing or subsequently published provider description.
    :return: None after confirming both accessors reflect source availability.
    """
    assert (UNDESCRIBED_SPEC.chain_id, UNDESCRIBED_SPEC.vault_address) not in LAGOON_CURATOR_VAULT_METADATA
    vault = LagoonVault.__new__(LagoonVault)
    vault.spec = UNDESCRIBED_SPEC
    vault.__dict__["_lagoon_scan_snapshot"] = LagoonMetadataSnapshot({"description": provider_copy, "short_description": provider_copy}, False, "success", None)
    assert vault.description == provider_copy
    assert vault.short_description == provider_copy
