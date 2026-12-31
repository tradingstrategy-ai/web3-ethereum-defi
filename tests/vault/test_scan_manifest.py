"""Tests for the cleaned vault scan manifest producer."""

import datetime
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from eth_defi.event_reader.webshare import ProxyRotator, WebshareProxy
from eth_defi.hyperliquid.vault_metrics_db import HyperliquidScanCoverage
from eth_defi.vault import scan_all_chains, scan_manifest
from eth_defi.vault.scan_all_chains import HYPERCORE_SCAN_RETRIES, ChainConfig, ChainResult, run_scan_tick, save_cycle_state
from eth_defi.vault.scan_manifest import _format_utc, _load_price_scan_state, build_vault_scan_manifest


def test_build_manifest_uses_cleaned_snapshot_and_price_state(tmp_path: Path) -> None:
    """Check manifest timestamps come from the uploaded snapshot and price state.

    1. Build a small cleaned parquet with two chain observations.
    2. Write price-only scan provenance, including a skipped chain.
    3. Build the manifest and verify maxima and null semantics.
    """

    # 1. Build a small cleaned parquet with two chain observations.
    parquet_path = tmp_path / "cleaned-vault-prices-1h.parquet"
    pd.DataFrame(
        {
            "chain": [9999, 9999, 1],
            "timestamp": [
                datetime.datetime(2026, 9, 22, 0, 30, tzinfo=datetime.timezone.utc),
                datetime.datetime(2026, 9, 22, 1, 0, tzinfo=datetime.timezone.utc),
                datetime.datetime(2026, 9, 21, 23, 0, tzinfo=datetime.timezone.utc),
            ],
        }
    ).to_parquet(parquet_path)

    # 2. Write price-only scan provenance, including a skipped chain.
    state_path = tmp_path / "vault-price-scan-state.json"
    state_path.write_text(
        json.dumps(
            {
                "items": {
                    "9999": "2026-09-22T02:55:00",
                    "143": "2026-09-21T23:10:00",
                }
            }
        )
    )

    # 3. Build the manifest and verify maxima and null semantics.
    manifest = build_vault_scan_manifest(
        cleaned_price_path=parquet_path,
        price_scan_state_path=state_path,
        price_object_key="cleaned-vault-prices-1h.parquet",
        price_etag="etag-1",
        published_at=datetime.datetime(2026, 9, 22, 3, 20, tzinfo=datetime.timezone.utc),
    )
    assert manifest["chains"]["9999"]["last_candle_at"] == "2026-09-22T01:00:00Z"
    assert manifest["chains"]["9999"]["last_successful_price_scan_ended_at"] == "2026-09-22T02:55:00Z"
    assert manifest["chains"]["143"]["last_candle_at"] is None
    assert manifest["chains"]["1"]["last_successful_price_scan_ended_at"] is None
    assert manifest["price_file"] == {"key": "cleaned-vault-prices-1h.parquet", "etag": "etag-1"}


@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [
        (datetime.datetime(2026, 9, 22), "2026-09-22T00:00:00Z"),
        (datetime.datetime(2026, 9, 22, microsecond=120000), "2026-09-22T00:00:00.12Z"),
        (datetime.datetime(2026, 9, 22, 2, tzinfo=datetime.timezone(datetime.timedelta(hours=2))), "2026-09-22T00:00:00Z"),
    ],
)
def test_manifest_timestamp_format(timestamp: datetime.datetime, expected: str) -> None:
    """Keep producer timestamps comparable across scanner and Arrow inputs.

    Format naive UTC, fractional seconds and offset-aware observations using
    the same wire convention consumed by the readiness client.

    :param timestamp: Input observation or scan completion time.
    :param expected: UTC wire representation.
    :return: None; asserts the exact JSON timestamp string.
    """
    assert _format_utc(timestamp) == expected


def test_price_provenance_missing_and_invalid(tmp_path: Path) -> None:
    """Distinguish first-run unknown provenance from corrupt scan state.

    Missing state is valid during initial deployment; malformed timestamps
    must fail publication instead of silently disappearing from the receipt.

    :param tmp_path: Isolated scanner state directory.
    :return: None; checks initial state and invalid value handling.
    """
    path = tmp_path / "state.json"
    assert _load_price_scan_state(path) == {}
    path.write_text(json.dumps({"items": {"9999": 123}}))
    with pytest.raises(ValueError, match="Invalid price scan timestamp"):
        _load_price_scan_state(path)
    path.write_text(json.dumps({"items": {"9999": "not-a-timestamp"}}))
    with pytest.raises(ValueError):
        _load_price_scan_state(path)
    path.write_text(json.dumps({"items": {"09999": None}}))
    with pytest.raises(ValueError, match="Invalid chain ID"):
        _load_price_scan_state(path)
    save_cycle_state({"9999": "2026-09-22T00:00:00"}, path)
    assert _load_price_scan_state(path) == {"9999": "2026-09-22T00:00:00Z"}


@pytest.mark.parametrize(
    ("native", "scan_prices", "price_ok", "fail_first_attempt", "initial_error_category"),
    [
        (False, True, True, False, None),
        (False, False, True, False, None),
        (False, True, None, False, None),
        (False, True, False, False, None),
        (False, True, True, True, "transient"),
        (False, True, True, True, "internal"),
        (False, True, True, True, None),
        (True, False, True, False, None),
        (True, True, False, False, None),
    ],
)
def test_scanner_price_provenance_callback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, native: bool, scan_prices: bool, price_ok: bool | None, fail_first_attempt: bool, initial_error_category: str | None) -> None:
    """Keep metadata-only and failed scans out of published price provenance.

    Drive the real tick coordinator with EVM and HyperCore collector results,
    including an EVM retry. Internal and unclassified failures must leave
    provenance unchanged and must not consume the queued successful response:
    retrying them would replay expensive scans without evidence of recovery.
    Native collection fetches prices independently of the EVM ``scan_prices`` switch.

    :param tmp_path: Isolated state paths.
    :param monkeypatch: Replace collectors and dashboard, not the coordinator.
    :param native: Exercise HyperCore rather than the EVM collection path.
    :param scan_prices: EVM price scanning switch.
    :param price_ok: Collector's explicit price-success flag.
    :param fail_first_attempt: Queue an EVM failure before a successful response.
    :param initial_error_category: Determines whether the queued failure may be retried.
    :return: None; asserts exactly which chain advances price provenance.
    """
    name = "Hypercore" if native else "Ethereum"
    results = [ChainResult(name=name, status="success", price_scan_ok=price_ok)]
    if fail_first_attempt:
        # The coordinator retries only classified transient failures: an
        # unclassified error cannot justify replaying a potentially costly scan.
        results.insert(0, ChainResult(name=name, status="failed", error="simulated scanner failure", error_category=initial_error_category))
    monkeypatch.setattr(scan_all_chains, "scan_chain", lambda *args, **kwargs: results.pop(0))
    monkeypatch.setattr(scan_all_chains, "scan_hypercore_fn", lambda *args, **kwargs: results.pop(0))
    monkeypatch.setattr(scan_all_chains, "print_dashboard", lambda *args, **kwargs: None)
    saved: list[str] = []
    tick_results = run_scan_tick(
        chains=[] if native else [ChainConfig("Ethereum", "JSON_RPC_ETHEREUM", True)],
        active_protocols=["Hypercore"] if native else [],
        scan_prices=scan_prices,
        scan_hypercore=native,
        scan_grvt=False,
        scan_lighter=False,
        scan_hibachi=False,
        scan_apex=False,
        scan_core3=False,
        scan_currency_rates=False,
        max_workers=1,
        core3_max_workers=1,
        currency_api_max_workers=1,
        frequency="1h",
        retry_count=int(fail_first_attempt),
        skip_post_processing=True,
        skip_cleaning=True,
        skip_top_vaults=True,
        skip_sparklines=True,
        skip_metadata=True,
        skip_data=True,
        skip_samples=True,
        vault_db_path=tmp_path / "vaults.pickle",
        uncleaned_price_path=tmp_path / "raw.parquet",
        reader_state_path=tmp_path / "readers.pickle",
        hyperliquid_db_path=tmp_path / "hyperliquid.duckdb",
        hyperliquid_hf_db_path=tmp_path / "hyperliquid-hf.duckdb",
        grvt_db_path=tmp_path / "grvt.duckdb",
        lighter_db_path=tmp_path / "lighter.duckdb",
        hibachi_db_path=tmp_path / "hibachi.duckdb",
        apex_db_path=tmp_path / "apex.duckdb",
        # xdist workers must not open the same operator accounting database.
        rpc_tracking_database_path=tmp_path / "rpc-tracking.duckdb",
        bkp_files=[],
        bkp_dir=tmp_path,
        on_price_scan_success=saved.append,
    )
    recovered = not fail_first_attempt or initial_error_category == "transient"
    assert saved == (["9999" if native else "1"] if recovered and price_ok and (native or scan_prices) else [])
    assert tick_results[name].status == ("success" if recovered else "failed")
    assert len(results) == (0 if recovered else 1)


@pytest.mark.parametrize(
    ("attempted", "successful", "accepted"),
    [(0, 0, False), (10, 0, False), (10, 8, False), (10, 9, True), (10, 10, True)],
)
def test_hypercore_scan_coverage_gates_schedule_and_provenance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, attempted: int, successful: int, accepted: bool) -> None:
    """A mostly failed HyperCore scan must be retried and must not look fresh.

    On 31 December 2026 a scan that read 0 of 548 vaults counted as a success.
    It postponed the next scan by four hours and advanced the scan time that
    live executors use to accept prices.

    :param tmp_path: Isolated state paths.
    :param monkeypatch: Replace the network scan and metadata merge, not the coordinator.
    :param attempted: Vaults selected for the scan.
    :param successful: Vaults read.
    :param accepted: Whether the scan may advance the schedule and price provenance.
    """
    database = SimpleNamespace(scan_coverage=HyperliquidScanCoverage(attempted=attempted, successful=successful), get_vault_count=lambda: attempted, close=lambda: None)
    merged: list[object] = []
    monkeypatch.delenv("GS_SHEET_URL", raising=False)
    monkeypatch.setattr("eth_defi.event_reader.webshare.load_proxy_rotator", lambda: ProxyRotator(proxies=[WebshareProxy(None, 80, "user", "password", "FI", None)]))
    scans: list[dict] = []
    monkeypatch.setattr("eth_defi.hyperliquid.high_freq_metrics.run_high_freq_scan", lambda **kwargs: scans.append(kwargs) or database)
    monkeypatch.setattr("eth_defi.hyperliquid.vault_data_export.merge_into_vault_database", lambda db, *args, **kwargs: merged.append(db))
    monkeypatch.setattr(scan_all_chains, "print_dashboard", lambda *args, **kwargs: None)
    scheduled: list[str] = []
    provenance: list[str] = []

    results = run_scan_tick(
        chains=[],
        active_protocols=["Hypercore"],
        scan_prices=True,
        scan_hypercore=True,
        hypercore_mode="high_freq",
        scan_grvt=False,
        scan_lighter=False,
        scan_hibachi=False,
        scan_apex=False,
        scan_core3=False,
        scan_currency_rates=False,
        max_workers=1,
        core3_max_workers=1,
        currency_api_max_workers=1,
        frequency="1h",
        retry_count=0,
        skip_post_processing=True,
        skip_cleaning=True,
        skip_top_vaults=True,
        skip_sparklines=True,
        skip_metadata=True,
        skip_data=True,
        skip_samples=True,
        vault_db_path=tmp_path / "vaults.pickle",
        uncleaned_price_path=tmp_path / "raw.parquet",
        reader_state_path=tmp_path / "readers.pickle",
        hyperliquid_db_path=tmp_path / "hyperliquid.duckdb",
        hyperliquid_hf_db_path=tmp_path / "hyperliquid-hf.duckdb",
        grvt_db_path=tmp_path / "grvt.duckdb",
        lighter_db_path=tmp_path / "lighter.duckdb",
        hibachi_db_path=tmp_path / "hibachi.duckdb",
        apex_db_path=tmp_path / "apex.duckdb",
        rpc_tracking_database_path=tmp_path / "rpc-tracking.duckdb",
        bkp_files=[],
        bkp_dir=tmp_path,
        on_item_success=scheduled.append,
        on_price_scan_success=provenance.append,
    )

    session = scans[0]["session"]
    assert session._direct_session is not None, "The scanner must be able to continue without proxies"
    assert session._direct_session.get_adapter("https://api.hyperliquid.xyz").max_retries.total == 0, "Adapter retries bypass the rate limiter"
    assert session.post_info_retry_attempts == HYPERCORE_SCAN_RETRIES
    assert scans[0]["details_time_budget"] + scans[0]["positions_time_budget"] < datetime.timedelta(hours=1)
    assert merged == [database], "What the scan did read must still be merged"
    assert results["Hypercore"].status == ("success" if accepted else "failed")
    assert scheduled == (["Hypercore"] if accepted else [])
    assert provenance == (["9999"] if accepted else [])


def test_publish_manifest_private_object_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the publisher's private object and cache contract without writes.

    Replace only the R2 transport, then build a receipt from real sparse
    parquet rows. This verifies the source HEAD identity and exact upload
    metadata without replacing a production manifest.

    :param tmp_path: Isolated local price snapshot directory.
    :param monkeypatch: Replace environment and R2 transport for this unit test.
    :return: None; asserts the uploaded receipt and storage policy.
    """
    for name, value in {
        "R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME": "private-vault-data",
        "R2_DATA_ACCESS_KEY_ID": "unit-test-key",
        "R2_DATA_SECRET_ACCESS_KEY": "unit-test-secret",
        "R2_DATA_ENDPOINT_URL": "https://r2.invalid",
        "UPLOAD_PREFIX": "staging/",
    }.items():
        monkeypatch.setenv(name, value)
    parquet_path = tmp_path / "cleaned-vault-prices-1h.parquet"
    pd.DataFrame({"chain": [9999, 9999], "timestamp": [datetime.datetime(2026, 9, 21, 20), datetime.datetime(2026, 9, 22)]}).to_parquet(parquet_path)
    client = object()
    monkeypatch.setattr(scan_manifest, "create_r2_client", lambda **kwargs: client)

    def fetch_head(actual_client: object, bucket: str, key: str) -> dict[str, str]:
        """Check the exact private object whose version enters the receipt.

        Called by the publisher in place of the network HEAD transport.

        :param actual_client: Transport client created by the publisher.
        :param bucket: Configured private bucket.
        :param key: Prefixed cleaned price key.
        :return: A multipart-style ETag, deliberately not an MD5 checksum.
        """
        assert actual_client is client
        assert bucket == "private-vault-data"
        assert key == "staging/cleaned-vault-prices-1h.parquet"
        return {"ETag": '"opaque-version-3"'}

    uploaded = {}
    monkeypatch.setattr(scan_manifest, "fetch_r2_object_head", fetch_head)
    monkeypatch.setattr(scan_manifest, "upload_bytes_to_r2", lambda **kwargs: uploaded.update(kwargs))
    assert scan_manifest.publish_vault_scan_manifest(parquet_path, tmp_path / "missing-state.json", published_at=datetime.datetime(2026, 9, 22, 1))
    assert uploaded["bucket_name"] == "private-vault-data"
    assert uploaded["object_name"] == "staging/vault-scan-manifest.json"
    assert uploaded["content_type"] == "application/json"
    assert uploaded["cache_control"] == "no-store"
    manifest = json.loads(uploaded["payload"])
    assert manifest["price_file"]["etag"] == "opaque-version-3"
    assert manifest["chains"]["9999"]["last_candle_at"] == "2026-09-22T00:00:00Z"
    assert manifest["chains"]["9999"]["last_successful_price_scan_ended_at"] is None
    with pytest.raises(ValueError, match="strong opaque price ETag"):
        build_vault_scan_manifest(parquet_path, tmp_path / "missing-state.json", "prices.parquet", 'W/"weak-version"', datetime.datetime(2026, 9, 22, 1))
