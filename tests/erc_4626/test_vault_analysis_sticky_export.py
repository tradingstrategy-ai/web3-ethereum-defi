"""Tests for sticky vault export state in the top-vaults JSON exporter."""

from __future__ import annotations

import datetime
import json
import re
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from eth_typing import HexAddress

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.vault import top_vaults_json
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.cost_simulation import ROUTE_REVISION, VaultCostStatus
from eth_defi.vault.cost_worker import DATABASE, open_store
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.flag import ABNORMAL_TVL, VaultFlag
from eth_defi.vault.strategy_tag import STRATEGY_TAG_METADATA, StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.version_info import VersionInfo


def get_top_vaults_json_module():
    """Return the importable top-vaults JSON exporter module."""
    return top_vaults_json


def test_explicit_data_dir_anchors_default_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An in-process export keeps its paths together despite process overrides.

    :param tmp_path: Explicit pipeline directory.
    :param monkeypatch: Set unrelated standalone path overrides.
    :return: ``None`` after checking all default paths.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "other"))
    monkeypatch.setenv("OUTPUT_JSON", str(tmp_path / "other.json"))

    paths = top_vaults_json._resolve_default_paths(tmp_path)

    assert paths == {
        "data_dir": tmp_path,
        "vault_db_path": tmp_path / "vault-metadata-db.pickle",
        "parquet_path": tmp_path / "cleaned-vault-prices-1h.parquet",
        "output_path": tmp_path / "stablecoin-vault-metrics.json",
    }
    standalone_paths = top_vaults_json._resolve_default_paths()
    assert standalone_paths["data_dir"] == tmp_path / "other"
    assert standalone_paths["output_path"] == tmp_path / "other.json"


def make_metrics_row(
    *,
    chain_id: int = 1,
    address: str = "0xAbCd000000000000000000000000000000000001",
    name: str = "Sticky USDC",
    peak_nav: float = 10_000.0,
    last_updated_at: object | None = None,
    risk: object | None = None,
    risk_numeric: int | None = None,
    protocol_slug: str | None = "morpho",
    curator_slug: str | None = "gauntlet",
) -> dict:
    """Build a minimal lifetime metrics row for sticky export tests."""
    if last_updated_at is None:
        last_updated_at = datetime.datetime(2026, 6, 24, 12, 0, 0)
    return {
        "id": f"{chain_id}-{address}",
        "chain_id": chain_id,
        "address": address,
        "name": name,
        "chain": "Ethereum",
        "protocol_slug": protocol_slug,
        "curator_slug": curator_slug,
        "peak_nav": peak_nav,
        "current_nav": peak_nav,
        "last_updated_at": last_updated_at,
        "risk": risk,
        "risk_numeric": risk_numeric,
    }


def make_lifetime_df(*rows: dict) -> pd.DataFrame:
    """Build a lifetime metrics dataframe from row dictionaries."""
    return pd.DataFrame(list(rows))


def make_export_record(module, **kwargs) -> dict:
    """Build a JSON-safe exported row for state seeding."""
    return module.export_lifetime_row(pd.Series(make_metrics_row(**kwargs)))


def test_export_closes_detrade_on_valuation_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: PLR0914 - Exercise the export through closure and recovery with a shared store.
    """Retain the DeTrade closure until both directions have recovered."""
    monkeypatch.delenv("VAULT_EXPORT_STATE_PATH", raising=False)
    monkeypatch.delenv("VAULT_METRICS_STATE_PATH", raising=False)
    now = datetime.datetime.fromisoformat("2026-12-07T08:40:11")
    monkeypatch.setattr(top_vaults_json, "native_datetime_utc_now", lambda: now)
    detrade = VaultSpec(1, HexAddress("0x7d2c2f54792ad72cb834d298f542145b06b703cb"))
    other_lagoon = VaultSpec(1, HexAddress("0x845339546d90e6e21fdb9638cc7d8d15ebb5e4ac"))
    vaults = (detrade, other_lagoon)
    VaultDatabase(
        rows={
            spec: {
                "Denomination": "USDC",
                "Protocol": "Lagoon Finance",
                "features": {ERC4626Feature.lagoon_like},
                "_detection_data": SimpleNamespace(chain=1, address=spec.vault_address),
            }
            for spec in vaults
        }
    ).write(tmp_path / "vault-metadata-db.pickle")
    pd.DataFrame([{"id": spec.as_string_id(), "chain": 1, "address": spec.vault_address, "share_price": 1.0, "total_assets": 20_000.0, "timestamp": now - datetime.timedelta(days=days), "block_number": 26_578_131 - days} for spec in vaults for days in (1, 0)]).set_index("timestamp").to_parquet(tmp_path / "cleaned-vault-prices-1h.parquet")
    rows = [
        {
            **make_metrics_row(address=spec.vault_address, protocol_slug="lagoon-finance", last_updated_at=now, peak_nav=20_000.0),
            "denomination": "USDC",
            "deposits_open": True,
            "deposit_closed_reason": None,
            "deposit_permission": "permissionless",
            "whitelist": {"status": "permissionless", "notes": None},
            "deposit_manager": {"can_deposit": True, "deposit_permission": "permissionless"},
        }
        for spec in vaults
    ]
    monkeypatch.setattr(top_vaults_json, "run_vault_export_post_processors", Mock(return_value=set()))
    metrics = Mock(return_value=make_lifetime_df(*rows))
    monkeypatch.setattr(top_vaults_json, "calculate_lifetime_metrics", metrics)
    store = tmp_path / DATABASE
    success = json.dumps({"status": VaultCostStatus.success, "fork_block": 26_578_131})
    rejected = json.dumps({"status": VaultCostStatus.deposit_closed_when_underwater, "fork_block": 26_578_131})
    with closing(open_store(store)) as connection, connection:
        connection.executemany(
            "INSERT INTO observation (vault_id, revision, scenario, direction, success, attempt) VALUES (?, ?, 'default', ?, ?, ?)",
            [(spec.as_string_id(), f"{ROUTE_REVISION}:lagoon-finance:lagoon_like", direction, previous, attempt) for spec in vaults for direction, previous, attempt in (("entry", success, success), ("exit", None, rejected))],
        )

    def publish() -> dict[str, dict]:
        output = top_vaults_json.main(data_dir=tmp_path, core3_db_path=tmp_path / "absent-core3.duckdb", feed_db_path=tmp_path / "absent-feed.duckdb")
        on_disk = json.loads((tmp_path / top_vaults_json.DEFAULT_OUTPUT_FILENAME).read_text())
        assert on_disk["vaults"] == output["vaults"]
        return {record["id"]: record for record in on_disk["vaults"]}

    published = publish()
    record = published[detrade.as_string_id()]
    assert record["deposits_open"] is False
    assert record["deposit_closed_reason"] == "Deposits are closed while the vault awaits a valuation that meets Lagoon's settlement rules."
    assert record["deposit_next_open"] is None
    assert record["deposit_permission"] == record["whitelist"]["status"] == "permissionless"
    assert record["deposit_manager"]["can_deposit"] is True
    assert record["transaction_costs"]["default"]["entry"]["last_success"]["status"] == "success"
    assert published[other_lagoon.as_string_id()]["deposits_open"] is True
    assert published[other_lagoon.as_string_id()]["deposit_closed_reason"] is None

    with closing(open_store(store)) as connection, connection:
        connection.execute("DELETE FROM observation WHERE vault_id=? AND direction='exit'", (detrade.as_string_id(),))
    pending = publish()[detrade.as_string_id()]
    assert "exit" not in pending["transaction_costs"]["default"]
    assert pending["deposits_open"] is False
    assert pending["deposit_closed_reason"] == record["deposit_closed_reason"]

    metrics.return_value = pd.DataFrame()
    fallback = publish()[detrade.as_string_id()]
    assert fallback["stale_export"] is True
    assert "transaction_costs" not in fallback
    assert fallback["deposits_open"] is False
    assert fallback["deposit_closed_reason"] == record["deposit_closed_reason"]

    scheduled_open = "2026-12-08T08:40:11Z"
    metrics.return_value = make_lifetime_df({**rows[0], "deposits_open": False, "deposit_closed_reason": "The deposit window is closed.", "deposit_next_open": scheduled_open}, rows[1])
    independently_closed = publish()[detrade.as_string_id()]
    assert independently_closed["deposit_closed_reason"] == "The deposit window is closed."
    assert independently_closed["deposit_next_open"] == scheduled_open

    metrics.return_value = make_lifetime_df(*rows)
    with closing(open_store(store)) as connection, connection:
        connection.execute(
            "INSERT INTO observation (vault_id, revision, scenario, direction, success, attempt) VALUES (?, ?, 'default', 'exit', ?, ?)",
            (detrade.as_string_id(), f"{ROUTE_REVISION}:lagoon-finance:lagoon_like", success, success),
        )
    reopened = publish()[detrade.as_string_id()]
    assert reopened["deposits_open"] is True
    assert reopened["deposit_closed_reason"] is None


#: A Lagoon vault without a manual entry or a reviewed curator.
LAGOON_VAULT = VaultSpec(1, HexAddress("0x1111111111111111111111111111111111111111"))


def make_lagoon_row(**fields: object) -> dict:
    """Build a repaired Lagoon metadata row.

    :param fields: Values to override.
    :return: Row for :data:`LAGOON_VAULT`.
    """
    return {"Name": "Example", "Denomination": "USDC", "Protocol": "Lagoon Finance", "features": {ERC4626Feature.lagoon_like}, "_detection_data": SimpleNamespace(chain=1, address=LAGOON_VAULT.vault_address), "_flags": {VaultFlag.unlisted}, "_notes": "Not shown.", "_description": "New text."} | fields


def test_lagoon_fallback_record_takes_repaired_status() -> None:
    """Replace the old blacklist, and keep metrics, stale marker and bad TVL.

    The broken TVL was found by the earlier export, so the database has no
    record of it.
    """
    record = {"chain_id": 1, "address": LAGOON_VAULT.vault_address, "protocol_slug": "lagoon-finance", "risk": "Blacklisted", "risk_numeric": 999, "flags": ["abnormal_tvl", "unofficial"], "notes": "Old", "description": "Old text.", "curator_slug": "wrong", "strategy_tags": None, "stale_export": True, "peak_nav": 123.0, "other_data": {"vault_display_flags": [{"type": "unofficial", "source": "lagoon"}]}}
    top_vaults_json.refresh_lagoon_fallback_record(record, make_lagoon_row(_manager_name="Gauntlet", _strategy_tags={StrategyTag.trend_following, StrategyTag.algorithmic_trading}))
    assert record["risk"] != "Blacklisted"
    assert record["flags"] == ["abnormal_tvl", "unlisted"]
    assert record["notes"] == ABNORMAL_TVL
    assert record["description"] == "New text."
    assert record["curator_slug"] == "gauntlet"
    assert record["strategy_tags"] == ["algorithmic_trading", "trend_following"]
    assert (record["stale_export"], record["peak_nav"]) == (True, 123.0)
    assert {entry["type"] for entry in record["other_data"]["vault_display_flags"]} == {"abnormal_tvl", "unlisted"}


def test_changed_lagoon_row_is_recalculated_once() -> None:
    """Stop recalculating once the export shows the stored flags and text.

    ``abnormal_tvl`` exists only in the export, so it must not count as a change.
    """
    vault_id = LAGOON_VAULT.as_string_id()
    database = VaultDatabase(rows={LAGOON_VAULT: make_lagoon_row()})
    record = {"description": "New text.", "short_description": None, "flags": ["unofficial"]}
    state = {"vaults": {vault_id: {"last_exported_record": record}}}
    assert top_vaults_json._find_stale_post_processed_vault_ids(database, set(), state) == {vault_id}
    record["flags"] = ["abnormal_tvl", "unlisted"]
    assert top_vaults_json._find_stale_post_processed_vault_ids(database, set(), state) == set()
    record["description"] = "Old text."
    assert top_vaults_json._find_stale_post_processed_vault_ids(database, set(), state) == {vault_id}


def test_forced_protocol_export(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select every vault of the named protocol, and reject a typo."""
    database = VaultDatabase(rows={LAGOON_VAULT: make_lagoon_row(Protocol="Lagoon"), VaultSpec(1, "0x2222222222222222222222222222222222222222"): {"Protocol": "Morpho"}})
    assert top_vaults_json.resolve_forced_protocol_vault_ids(database) == set()
    monkeypatch.setenv("FORCE_EXPORT_PROTOCOLS", "lagoon-finance")
    assert top_vaults_json.resolve_forced_protocol_vault_ids(database) == {LAGOON_VAULT.as_string_id()}
    monkeypatch.setenv("FORCE_EXPORT_PROTOCOLS", "lagoon-finanse")
    with pytest.raises(ValueError, match="lagoon-finanse"):
        top_vaults_json.resolve_forced_protocol_vault_ids(database)


def test_d2_replay_preserves_routes_and_uses_catalogue_names() -> None:
    """Refresh historical D2 records even when no metrics were recomputed."""
    now = datetime.datetime.fromisoformat("2026-12-26T00:00:00")
    state = top_vaults_json.make_empty_sticky_export_state(now)
    options = {"now": now, "threshold_tvl": 5000.0, "stale_warning_age_days": 14}
    alpha = make_metrics_row(chain_id=42161, address="0x75288264FDFEA8ce68e6D852696aB1cE2f3E5004", protocol_slug="d2-finance", name="HYPE++", last_updated_at=now)
    alpha.update(vault_slug="hype", short_description="Old summary", description="Old copy")
    unknown = make_metrics_row(protocol_slug="d2-finance", name="Original", last_updated_at=now)
    unknown["short_description"] = "Strategy details are unavailable for this vault."
    fresh = top_vaults_json.apply_sticky_export_state(make_lifetime_df(alpha, unknown), state, **options)
    replay = top_vaults_json.apply_sticky_export_state(make_lifetime_df(), fresh.state, **options)
    for result in (fresh, replay):
        records = {row["name"]: row for row in result.vaults}
        assert records["Alpha Strategies"]["vault_slug"] == "hype"
        assert "Derive" in records["Alpha Strategies"]["short_description"]
        assert records["Alpha Strategies"]["description"].startswith("#### Vault's trading strategy")
        assert records["Original"]["short_description"] is None
    assert replay.stats.sticky_fallback_exports == len(fresh.vaults)


def test_pear_export_removes_name_prefix_and_preserves_route() -> None:
    """Shorten published Pear names on both fresh export and cached replay.

    The route still uses the original slug. An unrelated protocol with the
    same prefix keeps its full display name.
    """
    now = datetime.datetime.fromisoformat("2026-06-24T12:00:00")
    state = top_vaults_json.make_empty_sticky_export_state(now)
    name = "Pear Vault Agent Pear"
    pear = make_metrics_row(chain_id=999, protocol_slug="pear", name=name)
    pear["vault_slug"] = "pear-vault-agent-pear"
    unrelated = make_metrics_row(name=name)
    options = {"now": now, "threshold_tvl": 5_000.0, "stale_warning_age_days": 14}

    first = top_vaults_json.apply_sticky_export_state(make_lifetime_df(pear, unrelated), state, **options)
    replay = top_vaults_json.apply_sticky_export_state(make_lifetime_df(), first.state, **options)

    for result in (first, replay):
        by_protocol = {record["protocol_slug"]: record for record in result.vaults}
        assert by_protocol["pear"]["name"] == "Agent Pear"
        assert by_protocol["pear"]["vault_slug"] == "pear-vault-agent-pear"
        assert by_protocol["morpho"]["name"] == name
    assert replay.stats.sticky_fallback_exports == 2


def test_strategy_category_export_includes_labels_and_tvl_weighted_one_month_apy() -> None:
    """Export every category with two-sentence rules and additive aggregates.

    A vault with more than one maintained tag contributes to each category,
    while an unrecognised historical tag is not exposed without catalogue
    metadata. The one-month APY uses only finite current-TVL weights and finite
    complete annualised one-month returns.
    """
    small_vault_tvl = 100.0
    large_vault_tvl = 200.0
    categories = top_vaults_json.build_strategy_categories_for_export(
        [
            {
                "strategy_tags": ["lending", "algorithmic_trading", "lending"],
                "current_nav": small_vault_tvl,
                "one_month_cagr": 0.20,
                "one_month_cagr_net": 0.10,
                "one_month_start": "2026-08-01T00:00:00Z",
                "one_month_end": "2026-09-01T00:00:00Z",
                "one_month_samples": 31,
            },
            {
                "strategy_tags": ["lending", "not_a_category"],
                "current_nav": large_vault_tvl,
                "one_month_cagr": 0.20,
                "one_month_start": "2026-08-01T00:00:00Z",
                "one_month_end": "2026-09-01T00:00:00Z",
                "one_month_samples": 31,
            },
            {
                "strategy_tags": ["unknown"],
                "current_nav": None,
                "one_month_cagr": 0.50,
            },
        ]
    )

    assert set(categories) == {tag.value for tag in StrategyTag} | {"basis_trade"}
    assert categories["lending"] == {
        "label": "Lending",
        "description": STRATEGY_TAG_METADATA[StrategyTag.lending]["description"],
        "vault_count": 2,
        "tvl_usd": 300.0,
        "one_month_apy": pytest.approx(1 / 6),
    }
    assert categories["algorithmic_trading"]["vault_count"] == 1
    assert categories["algorithmic_trading"]["tvl_usd"] == small_vault_tvl
    assert categories["unknown"]["vault_count"] == 0
    assert categories["unknown"]["tvl_usd"] == 0.0
    assert categories["unknown"]["one_month_apy"] is None


def test_strategy_category_export_excludes_blacklisted_and_invalid_tvl() -> None:
    """Do not let rejected records distort public category aggregates."""
    valid_tvl = 100.0
    valid_return = 0.10
    categories = top_vaults_json.build_strategy_categories_for_export(
        [
            {
                "strategy_tags": ["lending"],
                "current_nav": valid_tvl,
                "one_month_cagr": valid_return,
                "one_month_start": "2026-08-01T00:00:00Z",
                "one_month_end": "2026-09-01T00:00:00Z",
                "one_month_samples": 31,
            },
            {
                "strategy_tags": ["lending"],
                "current_nav": 1_000_000_000_000.0,
                "one_month_cagr": 100.0,
                "risk": top_vaults_json.BLACKLISTED_RISK_LABEL,
                "one_month_start": "2026-08-01T00:00:00Z",
                "one_month_end": "2026-09-01T00:00:00Z",
                "one_month_samples": 31,
            },
            {
                "strategy_tags": ["lending"],
                "current_nav": 100_000_000_001.0,
                "one_month_cagr": 100.0,
                "one_month_start": "2026-08-01T00:00:00Z",
                "one_month_end": "2026-09-01T00:00:00Z",
                "one_month_samples": 31,
            },
        ]
    )

    assert categories["lending"]["vault_count"] == 1
    assert categories["lending"]["tvl_usd"] == valid_tvl
    assert categories["lending"]["one_month_apy"] == valid_return


def test_strategy_category_export_averages_only_rankable_vaults() -> None:
    """Count a paused vault's TVL, but not its return."""
    period = {"strategy_tags": ["lending"], "current_nav": 100.0, "one_month_start": "2026-08-01T00:00:00Z", "one_month_end": "2026-09-01T00:00:00Z", "one_month_samples": 31}
    vaults = [period | {"one_month_cagr_net": 0.10, "flags": ["unlisted"]}, period | {"one_month_cagr_net": 0.50, "flags": ["paused"]}]
    category = top_vaults_json.build_strategy_categories_for_export(vaults)["lending"]
    assert category["vault_count"] == 2
    assert category["tvl_usd"] == 200.0
    assert category["one_month_apy"] == pytest.approx(0.10)


def test_strategy_category_export_requires_complete_bounded_one_month_metric() -> None:
    """Ignore sentinels, partial periods, and outliers in 1M weighting."""
    valid_return = 0.10
    expected_tvl = 3_100.0
    expected_vault_count = 4
    categories = top_vaults_json.build_strategy_categories_for_export(
        [
            {
                "strategy_tags": ["lending"],
                "current_nav": 100.0,
                "one_month_cagr_net": valid_return,
                "one_month_start": "2026-08-01T00:00:00Z",
                "one_month_end": "2026-09-01T00:00:00Z",
                "one_month_samples": 31,
            },
            {
                "strategy_tags": ["lending"],
                "current_nav": 1_000.0,
                "one_month_cagr": 0.0,
            },
            {
                "strategy_tags": ["lending"],
                "current_nav": 1_000.0,
                "one_month_cagr": 5.0,
                "one_month_start": "2026-08-01T00:00:00Z",
                "one_month_end": "2026-09-01T00:00:00Z",
                "one_month_samples": 31,
            },
            {
                "strategy_tags": ["lending"],
                "current_nav": 1_000.0,
                "one_month_cagr": 0.20,
                "one_month_start": "2026-08-29T00:00:00Z",
                "one_month_end": "2026-09-01T00:00:00Z",
                "one_month_samples": 4,
            },
        ]
    )

    assert categories["lending"]["vault_count"] == expected_vault_count
    assert categories["lending"]["tvl_usd"] == expected_tvl
    assert categories["lending"]["one_month_apy"] == valid_return


def test_strategy_category_export_excludes_stale_records() -> None:
    """Do not describe replayed or old metrics as current aggregates."""
    current_tvl = 100.0
    records = [
        {
            "strategy_tags": ["lending"],
            "current_nav": current_tvl,
            "one_month_cagr": 0.10,
            "one_month_start": "2026-08-01T00:00:00Z",
            "one_month_end": "2026-09-01T00:00:00Z",
            "one_month_samples": 31,
        },
        {
            "strategy_tags": ["lending"],
            "current_nav": 1_000_000.0,
            "one_month_cagr": 1.0,
            "one_month_start": "2026-08-01T00:00:00Z",
            "one_month_end": "2026-09-01T00:00:00Z",
            "one_month_samples": 31,
            "stale_export": True,
        },
        {
            "strategy_tags": ["lending"],
            "current_nav": 1_000_000.0,
            "one_month_cagr": 1.0,
            "one_month_start": "2026-08-01T00:00:00Z",
            "one_month_end": "2026-09-01T00:00:00Z",
            "one_month_samples": 31,
            "stale_current_row": True,
        },
    ]

    categories = top_vaults_json.build_strategy_categories_for_export(records)

    assert categories["lending"]["vault_count"] == 1
    assert categories["lending"]["tvl_usd"] == current_tvl
    assert categories["lending"]["one_month_apy"] == 0.10


def test_strategy_tag_metadata_covers_every_tag_with_short_descriptions() -> None:
    """Keep the public category catalogue complete and concise."""
    max_description_length = 100

    assert set(STRATEGY_TAG_METADATA) == set(StrategyTag)
    assert all(metadata["label"] and "[" not in metadata["label"] for metadata in STRATEGY_TAG_METADATA.values())
    descriptions_by_tag = {tag: re.sub(r"\]\([^)]*\)", "]", metadata["description"]) for tag, metadata in STRATEGY_TAG_METADATA.items()}
    #: These categories include fuller risk explanations, linked examples or related categories.
    detailed_tags = {StrategyTag.staff_pick, StrategyTag.high_frequency_high_win_rate, StrategyTag.risk_premium_harvest, StrategyTag.amm_stablecoin, StrategyTag.long_short_portfolio, StrategyTag.diversified_low_exposure_long_short_portfolio, StrategyTag.leveraged_portfolio, StrategyTag.portfolio_2x, StrategyTag.portfolio_3x, StrategyTag.unlevered_portfolio}
    short_descriptions = [description for tag, description in descriptions_by_tag.items() if tag not in detailed_tags]
    #: Bitcoin-only copy retains the maintainer's exact text without a final stop.
    assert all(description.count(".") == (0 if tag == StrategyTag.btc_only else 1) for tag, description in descriptions_by_tag.items() if tag not in detailed_tags)
    assert all(len(description) <= max_description_length for description in short_descriptions)
    descriptions = descriptions_by_tag.values()
    assert all("the vault" not in description.lower() and "this vault" not in description.lower() for description in descriptions)
    assert all("we " not in description.lower() for description in descriptions)
    assert all("documented assets" not in description.lower() for description in descriptions)


def test_long_short_category_links_in_public_export() -> None:
    """Keep the parent, subtype and example navigable in the exported Markdown."""
    categories = top_vaults_json.build_strategy_categories_for_export([])
    parent = categories["long_short_portfolio"]["description"]
    subtype = categories["diversified_low_exposure_long_short_portfolio"]["description"]
    assert "(https://tradingstrategy.ai/vaults/strategies/diversified-low-exposure-long-short-portfolio)" in parent
    assert "(https://tradingstrategy.ai/vaults/strategies/long-short-portfolio)" in subtype
    assert "[HyperNeutral #1](https://tradingstrategy.ai/vaults/hyperneutral-1)" in subtype


@pytest.mark.parametrize("has_vault", [False, True], ids=["empty-category", "tagged-vault"])
def test_high_frequency_high_win_rate_category_export(has_vault: bool) -> None:
    """Export the full category metadata even without a participating vault.

    The public string identifier remains stable and the risk description is
    preserved without truncation in both empty and populated exports.

    :param has_vault: Whether to supply a vault carrying the new tag.
    :return: ``None`` after checking the exported category record.
    """
    tag = StrategyTag.high_frequency_high_win_rate
    assert tag.value == "high_frequency_high_win_rate"
    vaults = [{"strategy_tags": [tag.value], "current_nav": 100.0}] if has_vault else []

    categories = top_vaults_json.build_strategy_categories_for_export(vaults)

    assert categories[tag.value] == {
        "label": "High-frequency, high-win-rate trading",
        "description": "High-frequency trading, market making, grid strategies or similar approaches. Usually produces multiple small winning trades, but may suffer severe drawdowns if trapped in a position it cannot close profitably.",
        "vault_count": 1 if has_vault else 0,
        "tvl_usd": 100.0 if has_vault else 0.0,
        "one_month_apy": None,
    }


@pytest.mark.parametrize("has_vault", [False, True], ids=["empty-category", "tagged-vault"])
def test_risk_premium_harvest_category_export(has_vault: bool) -> None:
    """Preserve the category explanation and linked example in JSON exports.

    The category must be published before a tagged vault qualifies for the
    export, and its count must reflect participating vaults once present.

    :param has_vault: Whether an eligible record carries the new category.
    :return: ``None`` after checking serialisation and category aggregation.
    """
    tag = StrategyTag("risk_premium_harvest")
    vaults = [{"strategy_tags": [tag.value], "current_nav": 100.0}] if has_vault else []
    categories = json.loads(json.dumps(top_vaults_json.build_strategy_categories_for_export(vaults)))
    category = categories[tag.value]
    assert category["label"] == "Risk premium harvesting"
    assert category["description"] == STRATEGY_TAG_METADATA[tag]["description"]
    assert "https://app.k3.capital/earn/0x56fb80282BB565dE67c196924dda0138e30323BE?chainId=5042" in category["description"]
    assert category["one_month_apy"] is None
    assert category["vault_count"] == int(has_vault)
    assert category["tvl_usd"] == (100.0 if has_vault else 0.0)


@pytest.mark.parametrize("has_vault", [False, True], ids=["empty-category", "tagged-vault"])
def test_amm_stablecoin_category_export(has_vault: bool) -> None:
    """Publish the stablecoin AMM category with its linked GLV example.

    :param has_vault: Whether an eligible record carries the new category.
    :return: ``None`` after checking serialisation and category aggregation.
    """
    tag = StrategyTag("amm_stablecoin")
    vaults = [{"strategy_tags": [tag.value], "current_nav": 100.0}] if has_vault else []
    categories = json.loads(json.dumps(top_vaults_json.build_strategy_categories_for_export(vaults)))
    category = categories[tag.value]
    assert category["label"] == "Stablecoin AMM market making"
    assert category["description"] == STRATEGY_TAG_METADATA[tag]["description"]
    assert "https://tradingstrategy.ai/vaults/glv-usdg-usdg" in category["description"]
    assert category["vault_count"] == int(has_vault)
    assert category["tvl_usd"] == (100.0 if has_vault else 0.0)


def test_strategy_category_export_skips_a_tag_without_current_catalogue_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a local export readable during an enum-and-catalogue rollout.

    The catalogue coverage test above still prevents releasing an incomplete
    registry. This fallback only protects existing sticky rows while a newer
    persisted enum value is being reconciled with its public description.
    """
    monkeypatch.delitem(STRATEGY_TAG_METADATA, StrategyTag.lending)

    categories = top_vaults_json.build_strategy_categories_for_export([{"strategy_tags": [StrategyTag.lending.value], "current_nav": 100.0, "one_month_cagr": 0.10}])

    assert StrategyTag.lending.value not in categories


def test_strategy_category_failure_does_not_block_vault_export(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A category failure logs an error without adding a partial JSON key."""

    def fail_category_build(_: list[dict]) -> dict:
        raise RuntimeError("broken category input")

    monkeypatch.setattr(top_vaults_json, "build_strategy_categories_for_export", fail_category_build)
    output_data = {"vaults": []}

    with caplog.at_level("ERROR"):
        success = top_vaults_json.append_strategy_categories_to_export(output_data, [])

    assert success is False
    assert "categories" not in output_data
    assert "Strategy category export failed" in caplog.text


@pytest.mark.parametrize("use_fallback", [False, True])
def test_sticky_export_shortens_fresh_and_stored_summaries(*, use_fallback: bool) -> None:
    """Publish one sentence even when a summary comes from older stored state.

    Replayed records and native vault records use the same final export gate
    as freshly calculated ERC-4626 metrics.

    :param use_fallback:
        Reuse the stored record instead of supplying a current metrics row.
    """
    row = make_metrics_row()
    row.update(
        description="Full strategy.\n\nKeep every sentence.",
        short_description=r"Earn 4.5% in money markets.\nMore details.",
        notes="Preserved\nnotes.",
    )
    now = datetime.datetime(2026, 10, 28, 12, 0, 0, tzinfo=datetime.UTC).replace(tzinfo=None)
    result = top_vaults_json.apply_sticky_export_state(
        make_lifetime_df(row),
        top_vaults_json.make_empty_sticky_export_state(now),
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=3,
    )
    if use_fallback:
        result = top_vaults_json.apply_sticky_export_state(
            make_lifetime_df(),
            result.state,
            now=now + datetime.timedelta(days=1),
            threshold_tvl=5_000.0,
            stale_warning_age_days=3,
        )

    assert result.vaults[0]["description"] == "Full strategy.\n\nKeep every sentence."
    assert result.vaults[0]["short_description"] == "Earn 4.5% in money markets."
    assert result.vaults[0]["notes"] == "Preserved\nnotes."


def test_systemic_descriptions_survive_public_export() -> None:
    """Publish the individual vault's Markdown and one-sentence listing copy.

    Exercise the final export path separately from the native row builder so
    normal publication cannot truncate the maintained long description.

    :return: ``None`` after checking the JSON serialised vault record.
    """
    address = "0x07fd993f0fa3a185f7207adccd29f7a87404689d"
    metadata = get_handwritten_vault_metadata(9999, address)
    assert metadata is not None
    row = make_metrics_row(chain_id=9999, address=address, name=metadata.name)
    row.update(description=metadata.description, short_description=metadata.short_description)
    now = datetime.datetime(2026, 11, 6)
    result = top_vaults_json.apply_sticky_export_state(
        make_lifetime_df(row),
        top_vaults_json.make_empty_sticky_export_state(now),
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )
    exported = json.loads(json.dumps(result.vaults))[0]
    assert exported["description"] == metadata.description
    assert exported["short_description"] == metadata.short_description
    assert exported["address"].lower() == address


def test_sticky_export_first_qualification_creates_state():
    """A first qualifying vault is exported and persisted.

    1. Build a current metrics row above the peak TVL filter
    2. Apply sticky export state to an empty state
    3. Assert the row is exported
    4. Assert state keeps a lower-case canonical vault key
    """
    # 1. Build a current metrics row above the peak TVL filter
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    df = make_lifetime_df(make_metrics_row())

    # 2. Apply sticky export state to an empty state
    result = module.apply_sticky_export_state(
        df,
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 3. Assert the row is exported
    assert len(result.vaults) == 1
    assert result.vaults[0]["name"] == "Sticky USDC"

    # 4. Assert state keeps a lower-case canonical vault key
    assert "1-0xabcd000000000000000000000000000000000001" in result.state["vaults"]
    entry = result.state["vaults"]["1-0xabcd000000000000000000000000000000000001"]
    assert entry["status"] == "active"
    assert entry["last_exported_record"]["address"] == "0xAbCd000000000000000000000000000000000001"


def test_sticky_export_apex_protocol_threshold_override():
    """A per-protocol override lets ApeX vaults qualify below the global bar.

    1. Build an ApeX row and a control row, both with peak NAV below the
       global threshold but above the ApeX override
    2. Apply sticky export state with the global threshold
    3. Assert only the ApeX row qualifies for export
    """
    # 1. Build an ApeX row and a control row below the global bar
    module = get_top_vaults_json_module()
    assert module.PROTOCOL_MIN_TVL_OVERRIDES["apex"] < 5_000.0
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    apex_row = make_metrics_row(
        address="0xAbCd000000000000000000000000000000000010",
        name="ApeX Vault",
        peak_nav=600.0,
        protocol_slug="apex",
    )
    control_row = make_metrics_row(
        address="0xAbCd000000000000000000000000000000000011",
        name="Morpho Vault",
        peak_nav=600.0,
        protocol_slug="morpho",
    )

    # 2. Apply sticky export state with the global threshold
    result = module.apply_sticky_export_state(
        make_lifetime_df(apex_row, control_row),
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 3. Assert only the ApeX row qualifies for export
    exported_names = {vault["name"] for vault in result.vaults}
    assert exported_names == {"ApeX Vault"}


def test_sticky_export_converts_decimal_current_row_values() -> None:
    """Persist current Decimal metrics as JSON-safe sticky state values."""
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    row = make_metrics_row()
    row["deposit_fee"] = Decimal("0.015")

    result = module.apply_sticky_export_state(
        make_lifetime_df(row),
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    assert result.vaults[0]["deposit_fee"] == pytest.approx(0.015)
    assert isinstance(result.vaults[0]["deposit_fee"], float)
    assert result.state["vaults"]["1-0xabcd000000000000000000000000000000000001"]["last_exported_record"]["deposit_fee"] == pytest.approx(0.015)
    module.validate_strict_json_serialisable(result.state)


def test_sticky_export_missing_current_metrics_use_fallback():
    """A previously qualified vault remains exported when current metrics disappear.

    1. Seed state with a previous exported row
    2. Apply sticky export state with no current rows
    3. Assert the fallback row is exported as stale
    4. Assert stale state timestamps do not move backwards
    """
    # 1. Seed state with a previous exported row
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    key = "1-0xabcd000000000000000000000000000000000001"
    state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "active",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_at": "2026-06-20T00:00:00Z",
        "last_fresh_row_at": "2026-06-20T00:00:00Z",
        "stale_since": None,
        "qualification": {"min_tvl": 5000.0, "peak_nav": 10_000.0},
        "last_exported_record": make_export_record(module, address="0xabcd000000000000000000000000000000000001"),
    }
    df = make_lifetime_df()

    # 2. Apply sticky export state with no current rows
    result = module.apply_sticky_export_state(
        df,
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 3. Assert the fallback row is exported as stale
    assert len(result.vaults) == 1
    assert result.vaults[0]["stale_export"] is True
    assert result.vaults[0]["risk_possibly_stale"] is True
    assert result.vaults[0]["deposit_permission"] == "unknown"
    assert result.vaults[0]["whitelist"] == {"status": "unknown", "notes": None}

    # 4. Assert stale state timestamps do not move backwards
    entry = result.state["vaults"][key]
    assert entry["stale_since"] == "2026-06-24T12:00:00Z"
    assert entry["last_fresh_row_at"] == "2026-06-20T00:00:00Z"


def test_sticky_export_structurally_unsafe_current_row_falls_back():
    """A sticky vault with incomplete current metadata replays its stored row.

    1. Seed state with a valid previous export
    2. Run with the same vault missing a non-key current metadata field
    3. Assert the stored row is exported instead of dropping the vault
    4. Assert the fallback reason is annotated
    """
    # 1. Seed state with a valid previous export
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    key = "1-0xabcd000000000000000000000000000000000001"
    state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "active",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_at": "2026-06-20T00:00:00Z",
        "last_fresh_row_at": "2026-06-20T00:00:00Z",
        "stale_since": None,
        "qualification": {"min_tvl": 5000.0, "peak_nav": 10_000.0},
        "last_exported_record": make_export_record(module, address="0xabcd000000000000000000000000000000000001", name="Stored name"),
    }
    current = make_metrics_row(address="0xabcd000000000000000000000000000000000001", name="Broken name")
    del current["name"]
    df = make_lifetime_df(current)

    # 2. Run with the same vault missing a non-key current metadata field
    result = module.apply_sticky_export_state(
        df,
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 3. Assert the stored row is exported instead of dropping the vault
    assert len(result.vaults) == 1
    assert result.vaults[0]["name"] == "Stored name"

    # 4. Assert the fallback reason is annotated
    assert result.vaults[0]["fallback_reason"] == "current_row_structurally_unsafe"
    assert result.stats.current_row_structural_fallbacks == 1


def test_sticky_export_null_current_metadata_falls_back():
    """A sticky vault with null current metadata replays its stored row.

    1. Seed state with a valid previous export
    2. Run with the same vault carrying a null required metadata value
    3. Assert the stored row is exported instead of replacing it with null data
    4. Assert nullable curator_slug alone does not make the row unsafe
    """
    # 1. Seed state with a valid previous export
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    key = "1-0xabcd000000000000000000000000000000000001"
    state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "active",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_at": "2026-06-20T00:00:00Z",
        "last_fresh_row_at": "2026-06-20T00:00:00Z",
        "stale_since": None,
        "qualification": {"min_tvl": 5000.0, "peak_nav": 10_000.0},
        "last_exported_record": make_export_record(module, address="0xabcd000000000000000000000000000000000001", name="Stored name"),
    }
    current = make_metrics_row(address="0xabcd000000000000000000000000000000000001", name=None)
    df = make_lifetime_df(current)

    # 2. Run with the same vault carrying a null required metadata value
    result = module.apply_sticky_export_state(
        df,
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 3. Assert the stored row is exported instead of replacing it with null data
    assert len(result.vaults) == 1
    assert result.vaults[0]["name"] == "Stored name"
    assert result.vaults[0]["fallback_reason"] == "current_row_structurally_unsafe"

    # 4. Assert nullable curator_slug alone does not make the row unsafe
    safe, reason = module.is_current_record_export_safe(make_export_record(module, curator_slug=None))
    assert safe is True
    assert reason is None


def test_sticky_export_below_threshold_current_row_stays_exported():
    """A sticky vault remains exported when current peak TVL is below threshold.

    1. Seed state with a previously qualified vault
    2. Run with a fresh current row below the current threshold
    3. Assert the vault remains exported as sticky
    4. Assert it does not update last_qualified_at
    """
    # 1. Seed state with a previously qualified vault
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    key = "1-0xabcd000000000000000000000000000000000001"
    state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "active",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_at": "2026-06-20T00:00:00Z",
        "last_fresh_row_at": "2026-06-20T00:00:00Z",
        "stale_since": None,
        "qualification": {"min_tvl": 5000.0, "peak_nav": 10_000.0},
        "last_exported_record": make_export_record(module, address="0xabcd000000000000000000000000000000000001"),
    }
    current = make_metrics_row(address="0xabcd000000000000000000000000000000000001", peak_nav=1_000.0)
    df = make_lifetime_df(current)

    # 2. Run with a fresh current row below the current threshold
    result = module.apply_sticky_export_state(
        df,
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 3. Assert the vault remains exported as sticky
    assert len(result.vaults) == 1
    assert result.vaults[0]["sticky_export"] is True
    assert result.vaults[0]["stale_export"] is False
    assert result.vaults[0]["peak_nav"] == 1_000.0

    # 4. Assert it does not update last_qualified_at
    assert result.state["vaults"][key]["last_qualified_at"] == "2026-06-20T00:00:00Z"
    assert result.state["vaults"][key]["qualification"] == {"min_tvl": 5000.0, "peak_nav": 10_000.0}


def test_sticky_export_below_threshold_unsafe_current_row_falls_back():
    """A below-threshold sticky vault with unsafe current metadata replays fallback.

    1. Seed state with a previously qualified vault
    2. Run with a below-threshold current row missing required metadata
    3. Assert fallback export and structural fallback counter
    4. Assert original qualification proof is preserved
    """
    # 1. Seed state with a previously qualified vault
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    key = "1-0xabcd000000000000000000000000000000000001"
    state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "active",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_at": "2026-06-20T00:00:00Z",
        "last_fresh_row_at": "2026-06-20T00:00:00Z",
        "stale_since": None,
        "qualification": {"min_tvl": 5000.0, "peak_nav": 10_000.0},
        "last_exported_record": make_export_record(module, address="0xabcd000000000000000000000000000000000001", name="Stored name"),
    }
    current = make_metrics_row(
        address="0xabcd000000000000000000000000000000000001",
        peak_nav=1_000.0,
        name=None,
    )
    df = make_lifetime_df(current)

    # 2. Run with a below-threshold current row missing required metadata
    result = module.apply_sticky_export_state(
        df,
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 3. Assert fallback export and structural fallback counter
    assert len(result.vaults) == 1
    assert result.vaults[0]["name"] == "Stored name"
    assert result.vaults[0]["stale_export"] is True
    assert result.vaults[0]["fallback_reason"] == "current_row_structurally_unsafe"
    assert result.stats.current_row_structural_fallbacks == 1

    # 4. Assert original qualification proof is preserved
    assert result.state["vaults"][key]["qualification"] == {"min_tvl": 5000.0, "peak_nav": 10_000.0}


def test_sticky_export_structural_suppression_recovers_on_clean_current_row():
    """A structurally suppressed vault recovers when clean current data qualifies.

    1. Seed state with a structurally suppressed vault
    2. Run with a clean current row above the threshold
    3. Assert the row is exported
    4. Assert suppression fields are cleared
    """
    # 1. Seed state with a structurally suppressed vault
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    key = "1-0xabcd000000000000000000000000000000000001"
    state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "suppressed",
        "suppression_reason": "invalid_last_exported_record",
        "suppressed_at": "2026-06-20T00:00:00Z",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_record": {},
    }
    df = make_lifetime_df(make_metrics_row(address="0xabcd000000000000000000000000000000000001"))

    # 2. Run with a clean current row above the threshold
    result = module.apply_sticky_export_state(
        df,
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 3. Assert the row is exported
    assert len(result.vaults) == 1
    assert result.vaults[0]["name"] == "Sticky USDC"

    # 4. Assert suppression fields are cleared
    entry = result.state["vaults"][key]
    assert entry["status"] == "active"
    assert "suppression_reason" not in entry
    assert "suppressed_at" not in entry


def test_sticky_export_blacklisted_rows_are_exported():
    """Blacklisted rows are exported using the real exported risk label.

    1. Run a current qualifying row with the blacklist enum
    2. Assert it is exported immediately
    3. Seed a clean fallback row and current below-threshold blacklisted row
    4. Assert current blacklist replaces the clean fallback
    5. Seed a legacy suppressed blacklist state with a current blacklisted row
    6. Assert legacy blacklist suppression recovers
    7. Seed a legacy stale blacklist suppression with no current row
    8. Assert legacy stale blacklist suppression recovers
    9. Seed a stale fallback row with the serialised Blacklisted label
    10. Assert stale blacklisted fallback remains visible
    """
    # 1. Run a current qualifying row with the blacklist enum
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    key = "1-0xabcd000000000000000000000000000000000001"
    assert module.VaultTechnicalRisk.blacklisted.value == 999
    df = make_lifetime_df(
        make_metrics_row(
            risk=module.VaultTechnicalRisk.blacklisted,
            risk_numeric=module.VaultTechnicalRisk.blacklisted.value,
        )
    )

    first = module.apply_sticky_export_state(
        df,
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 2. Assert it is exported immediately
    assert len(first.vaults) == 1
    assert first.vaults[0]["risk"] == "Blacklisted"
    assert first.vaults[0]["risk_numeric"] == module.VaultTechnicalRisk.blacklisted.value
    assert first.state["vaults"][key]["status"] == "active"
    assert "suppression_reason" not in first.state["vaults"][key]

    # 3. Seed a clean fallback row and current below-threshold blacklisted row
    below_threshold_state = module.make_empty_sticky_export_state(now)
    below_threshold_state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "active",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_record": make_export_record(module, address="0xabcd000000000000000000000000000000000001", risk=module.VaultTechnicalRisk.low),
    }
    below_threshold = module.apply_sticky_export_state(
        make_lifetime_df(
            make_metrics_row(
                address="0xabcd000000000000000000000000000000000001",
                peak_nav=1_000.0,
                risk=module.VaultTechnicalRisk.blacklisted,
                risk_numeric=module.VaultTechnicalRisk.blacklisted.value,
            )
        ),
        below_threshold_state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 4. Assert current blacklist replaces the clean fallback
    assert len(below_threshold.vaults) == 1
    assert below_threshold.vaults[0]["risk"] == "Blacklisted"
    assert below_threshold.vaults[0]["stale_export"] is False

    # 5. Seed a legacy suppressed blacklist state with a current blacklisted row
    legacy_state = module.make_empty_sticky_export_state(now)
    legacy_state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "suppressed",
        "suppression_reason": "current_blacklisted_record",
        "suppressed_at": "2026-06-20T00:00:00Z",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
    }
    legacy = module.apply_sticky_export_state(
        make_lifetime_df(
            make_metrics_row(
                address="0xabcd000000000000000000000000000000000001",
                peak_nav=1_000.0,
                risk=module.VaultTechnicalRisk.blacklisted,
                risk_numeric=module.VaultTechnicalRisk.blacklisted.value,
            )
        ),
        legacy_state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 6. Assert legacy blacklist suppression recovers
    assert len(legacy.vaults) == 1
    assert legacy.vaults[0]["risk"] == "Blacklisted"
    assert legacy.state["vaults"][key]["status"] == "active"
    assert "suppression_reason" not in legacy.state["vaults"][key]

    # 7. Seed a legacy stale blacklist suppression with no current row
    legacy_stale_state = module.make_empty_sticky_export_state(now)
    legacy_stale_state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "suppressed",
        "suppression_reason": "stale_blacklisted_record",
        "suppressed_at": "2026-06-20T00:00:00Z",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_record": make_export_record(
            module,
            address="0xabcd000000000000000000000000000000000001",
            risk="Blacklisted",
            risk_numeric=module.VaultTechnicalRisk.blacklisted.value,
        ),
    }
    legacy_stale = module.apply_sticky_export_state(
        make_lifetime_df(),
        legacy_stale_state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 8. Assert legacy stale blacklist suppression recovers
    assert len(legacy_stale.vaults) == 1
    assert legacy_stale.vaults[0]["risk"] == "Blacklisted"
    assert legacy_stale.vaults[0]["risk_numeric"] == module.VaultTechnicalRisk.blacklisted.value
    assert legacy_stale.vaults[0]["fallback_reason"] == "legacy_blacklist_suppression_recovered"
    assert legacy_stale.state["vaults"][key]["status"] == "active"
    assert "suppression_reason" not in legacy_stale.state["vaults"][key]

    # 9. Seed a stale fallback row with the serialised Blacklisted label
    fallback_state = module.make_empty_sticky_export_state(now)
    fallback_state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "active",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_record": make_export_record(
            module,
            address="0xabcd000000000000000000000000000000000001",
            risk="Blacklisted",
            risk_numeric=module.VaultTechnicalRisk.blacklisted.value,
        ),
    }

    # 10. Assert stale blacklisted fallback remains visible
    second = module.apply_sticky_export_state(
        make_lifetime_df(),
        fallback_state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )
    assert len(second.vaults) == 1
    assert second.vaults[0]["risk"] == "Blacklisted"
    assert second.vaults[0]["risk_numeric"] == module.VaultTechnicalRisk.blacklisted.value
    assert second.vaults[0]["stale_export"] is True
    assert second.state["vaults"][key]["status"] == "active"


def test_sticky_export_uses_single_state_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Default sticky state path is shared by all output filenames.

    1. Resolve state path for production output
    2. Resolve state path for standalone output
    3. Assert default paths are the same
    4. Assert explicit override is honoured
    """
    # 1. Resolve state path for production output
    module = get_top_vaults_json_module()
    production_path = module.resolve_sticky_export_state_path(tmp_path)

    # 2. Resolve state path for standalone output
    standalone_path = module.resolve_sticky_export_state_path(tmp_path)

    # 3. Assert default paths are the same
    assert production_path.name == "vault-export-state.json"
    assert standalone_path.name == "vault-export-state.json"
    assert production_path == standalone_path

    # 4. Assert explicit override is honoured
    override = tmp_path / "shared-state.json"
    monkeypatch.setenv("VAULT_EXPORT_STATE_PATH", str(override))
    assert module.resolve_sticky_export_state_path(tmp_path) == override


def test_sticky_export_state_accepts_provenance_metadata(tmp_path: Path):
    """Sticky export state keeps the exporter commit stamp when persisted."""
    module = get_top_vaults_json_module()
    state = module.make_empty_sticky_export_state(datetime.datetime(2026, 7, 11, 12, 0, 0))
    version = VersionInfo(tag="v0.31", commit_message="fix: stamp JSON", commit_hash="4cea3aa3deadbeef")
    state["metadata"] = module.build_export_metadata(version)
    path = tmp_path / "vault-export-state.json"

    module.save_sticky_export_state(state, path)

    loaded = module.load_sticky_export_state(path, datetime.datetime(2026, 7, 11, 12, 0, 0))
    assert loaded["updated_at"] == "2026-07-11T12:00:00Z"
    assert loaded["metadata"]["version"] == version.as_dict()


def test_sticky_export_timestamp_normalisation_uses_utc_before_dropping_timezone():
    """Tz-aware timestamps are converted to UTC before naive comparison.

    1. Create a non-UTC timestamp
    2. Normalise it through the exporter helper
    3. Assert the result is naive UTC
    4. Assert stale current rows remain exported with warning annotations
    """
    # 1. Create a non-UTC timestamp
    module = get_top_vaults_json_module()
    aware_timestamp = pd.Timestamp("2026-06-24T15:00:00+03:00")

    # 2. Normalise it through the exporter helper
    normalised = module.normalise_datetime_to_naive_utc(aware_timestamp)

    # 3. Assert the result is naive UTC
    assert normalised == datetime.datetime(2026, 6, 24, 12, 0, 0)
    assert normalised.tzinfo is None

    # 4. Assert stale current rows remain exported with warning annotations
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    state = module.make_empty_sticky_export_state(now)
    stale_timestamp = pd.Timestamp("2026-05-01T15:00:00+03:00")
    df = make_lifetime_df(make_metrics_row(last_updated_at=stale_timestamp))
    result = module.apply_sticky_export_state(
        df,
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )
    assert len(result.vaults) == 1
    assert result.vaults[0]["stale_current_row"] is True
    assert result.vaults[0]["risk_possibly_stale"] is True


def test_sticky_export_invalid_fallback_record_is_suppressed():
    """A sticky vault with no safe current row or fallback record is suppressed.

    1. Seed state with an active vault carrying an empty fallback record
    2. Run with no current metrics row
    3. Assert no vault is exported
    4. Assert structural suppression is persisted
    """
    # 1. Seed state with an active vault carrying an empty fallback record
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 6, 24, 12, 0, 0)
    key = "1-0xabcd000000000000000000000000000000000001"
    state = module.make_empty_sticky_export_state(now)
    state["vaults"][key] = {
        "chain_id": 1,
        "address": "0xabcd000000000000000000000000000000000001",
        "status": "active",
        "first_qualified_at": "2026-06-20T00:00:00Z",
        "last_qualified_at": "2026-06-20T00:00:00Z",
        "last_exported_record": {},
    }

    # 2. Run with no current metrics row
    result = module.apply_sticky_export_state(
        make_lifetime_df(),
        state,
        now=now,
        threshold_tvl=5_000.0,
        stale_warning_age_days=14,
    )

    # 3. Assert no vault is exported
    assert result.vaults == []

    # 4. Assert structural suppression is persisted
    assert result.state["vaults"][key]["status"] == "suppressed"
    assert result.state["vaults"][key]["suppression_reason"] == "invalid_last_exported_record"


def test_validate_strict_json_serialisable_rejects_non_finite_floats() -> None:
    """Non-finite floats are reported by the path walker with their paths.

    1. A NaN and an infinity nested inside the document are both reported.
    2. A clean document passes without raising.
    """
    module = get_top_vaults_json_module()
    dirty = {
        "vaults": [
            {"id": "1-0xa", "cagr": float("nan")},
            {"id": "1-0xb", "period_results": [{"tvl_end": float("inf")}]},
        ]
    }

    # 1
    with pytest.raises(ValueError, match="Non-serializable values found"):
        module.validate_strict_json_serialisable(dirty)
    paths = module.find_non_serializable_paths(dirty)
    assert len(paths) == 2
    assert any("nan" in issue for _, issue in paths)
    assert any("inf" in issue for _, issue in paths)

    # 2
    module.validate_strict_json_serialisable({"vaults": [{"id": "1-0xa", "cagr": 0.05}]})


@pytest.mark.parametrize("invalid", [float("nan"), Decimal("1"), datetime.datetime(2026, 1, 1)])
def test_strict_json_writer_preserves_file_on_invalid_value(tmp_path: Path, caplog: pytest.LogCaptureFixture, invalid: object) -> None:
    """Rejected nested values retain the previous public file.

    :param tmp_path: Isolated output directory.
    :param caplog: Capture the path-aware validation message.
    :param invalid: Value rejected by the existing strict validator.
    :return: ``None`` after checking atomic failure behaviour.
    """
    output_path = tmp_path / "top-vaults.json"
    output_path.write_text("previous output", encoding="utf-8")

    with pytest.raises(ValueError, match="Non-serializable values found"):
        top_vaults_json.write_strict_json(output_path, {"vaults": [{"value": invalid}]})

    assert "vaults -> 0 -> value" in caplog.text
    assert output_path.read_text(encoding="utf-8") == "previous output"


def test_strict_json_writer_rejects_nested_non_string_key(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A non-string key retains the old path-aware validation error."""
    output_path = tmp_path / "top-vaults.json"
    output_path.write_text("previous output", encoding="utf-8")

    with pytest.raises(ValueError, match="Non-serializable values found"):
        top_vaults_json.write_strict_json(output_path, {"vaults": [{1: "invalid"}]})

    assert "vaults -> 0 -> 1" in caplog.text
    assert output_path.read_text(encoding="utf-8") == "previous output"


@pytest.mark.parametrize("value", [2**80, -(2**63), np.float64(0.125), "NUL:\x00 separator:\u2028 delete:\x7f"])
def test_strict_json_writer_preserves_accepted_values(tmp_path: Path, value: object) -> None:
    """The fast encoder and fallback retain standard JSON values."""
    output_path = tmp_path / "top-vaults.json"
    document = {"vaults": [{"value": value}]}

    top_vaults_json.write_strict_json(output_path, document)

    expected = json.loads(json.dumps(document, ensure_ascii=False, allow_nan=False))
    assert json.loads(output_path.read_text(encoding="utf-8")) == expected


def test_strict_json_writer_preserves_file_for_invalid_unicode(tmp_path: Path) -> None:
    """A lone surrogate fails as before without replacing the public file."""
    output_path = tmp_path / "top-vaults.json"
    output_path.write_text("previous output", encoding="utf-8")

    with pytest.raises(UnicodeEncodeError):
        top_vaults_json.write_strict_json(output_path, {"vaults": [{"name": "broken\ud800"}]})

    assert output_path.read_text(encoding="utf-8") == "previous output"


def test_sticky_state_writer_rejects_non_finite_value(tmp_path: Path) -> None:
    """Standalone state writes retain strict NaN rejection."""
    path = tmp_path / "vault-export-state.json"
    path.write_text("previous state", encoding="utf-8")

    with pytest.raises(ValueError, match="Non-serializable values found"):
        top_vaults_json.save_sticky_export_state({"vaults": {"bad": {"value": float("nan")}}}, path)

    assert path.read_text(encoding="utf-8") == "previous state"


def test_sticky_export_buoy_five_hundred_dollar_threshold() -> None:
    """Index Buoy at $500 while keeping smaller and ordinary vaults excluded.

    The real sticky export path applies protocol thresholds before building
    persisted state, so a global $5,000 bar must not hide qualifying Buoy rows.

    :return: None after checking the inclusive protocol-specific threshold.
    """
    module = get_top_vaults_json_module()
    now = datetime.datetime(2026, 11, 14)
    rows = [make_metrics_row(address="0x" + f"{number:040x}", name=name, peak_nav=tvl, protocol_slug=protocol) for number, name, tvl, protocol in ((1, "Buoy eligible", 500, "buoy"), (2, "Buoy too small", 499, "buoy"), (3, "Control", 500, "morpho"))]
    result = module.apply_sticky_export_state(make_lifetime_df(*rows), module.make_empty_sticky_export_state(now), now=now, threshold_tvl=5_000.0, stale_warning_age_days=14)
    assert {row["name"] for row in result.vaults} == {"Buoy eligible"}


def test_basis_trade_alias_in_public_export() -> None:
    """Publish both labels for carry vaults, with matching category metrics."""
    records = [
        {"strategy_tags": ["carry_trade", "delta_neutral"], "current_nav": 100.0},
        {"strategy_tags": ["carry_trade"], "current_nav": 200.0, "stale_export": True},
        {"strategy_tags": ["lending"], "current_nav": 300.0},
        {"strategy_tags": None},
    ]
    top_vaults_json.add_strategy_tag_aliases(records)
    top_vaults_json.add_strategy_tag_aliases(records)

    assert [record["strategy_tags"] for record in records] == [
        ["carry_trade", "delta_neutral", "basis_trade"],
        ["carry_trade", "basis_trade"],
        ["lending"],
        None,
    ]
    categories = top_vaults_json.build_strategy_categories_for_export(records)
    basis = categories["basis_trade"]
    assert basis["label"] == "Basis trade"
    assert basis["vault_count"] == categories["carry_trade"]["vault_count"] == 1
    assert basis["tvl_usd"] == categories["carry_trade"]["tvl_usd"] == 100.0
