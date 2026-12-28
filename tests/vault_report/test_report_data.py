"""Offline tests for report downloads, cached images and benchmark data."""

import datetime
import io
import os
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
import requests

from eth_defi.vault_report import benchmarks
from eth_defi.vault_report import data as report_data
from eth_defi.vault_report.benchmarks import BTC, ETH, fetch_crypto_prices
from eth_defi.vault_report.logos import fetch_chain_logo_uri


def test_sparkline_availability_checks_exact_table_asset(monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing table PNG stays empty even when the legacy square PNG exists.

    Check the exact requested URL and deduplication, and simulate an unavailable
    table asset and a request failure alongside a successful response.

    :param monkeypatch:
        HTTP session override keeping the check offline.
    """
    session = Mock()
    urls: list[str] = []

    def head(url: str, **_kwargs: object) -> Mock:
        urls.append(url)
        if "failed" in url:
            message = "test connection failure"
            raise requests.ConnectionError(message)
        return Mock(status_code=200 if "available" in url else 404)

    session.head.side_effect = head
    monkeypatch.setattr(report_data.requests, "Session", lambda: session)
    assert report_data.fetch_available_sparklines(["available", "missing", "failed", "available"], max_workers=1) == {"available"}
    assert sorted(urls) == [f"https://vault-sparklines.tradingstrategy.ai/sparkline-table-90d-{vault_id}.png" for vault_id in ["available", "failed", "missing"]]


def test_chain_logo_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject an HTML response and share the SVG cache across Hypercore aliases."""
    html = Mock(status_code=200, headers={"content-type": "text/html"}, content=b"<html/>")
    svg = Mock(status_code=200, headers={"content-type": "image/svg+xml"}, content=b"<svg/>")
    get = Mock(side_effect=[html, svg])
    monkeypatch.setattr(requests, "get", get)
    assert fetch_chain_logo_uri("Hypercore", tmp_path) is None
    logo = fetch_chain_logo_uri("Hypercore", tmp_path)
    assert logo == "data:image/svg+xml;base64,PHN2Zy8+"
    assert get.call_args.args[0].endswith("/logos/blockchains/hyperliquid")
    assert fetch_chain_logo_uri("Hyperliquid", tmp_path) == logo


def test_crypto_benchmark_closes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ordered daily closes, deduplicate page overlaps and cache each asset separately."""
    monkeypatch.setattr(benchmarks, "COINBASE_MAX_CANDLES", 2)
    start = pd.Timestamp("2026-01-01").to_pydatetime()
    end = start + datetime.timedelta(days=2)
    # Coinbase returns newest first with low, high, open, close and volume after the UTC timestamp.
    first = [1767225600, 80, 120, 90, 100, 4]
    overlap = [1767312000, 85, 125, 100, 110, 2]
    last = [1767398400, 95, 140, 110, 130, 9]
    get = Mock(
        side_effect=[
            Mock(status_code=200, json=lambda: [overlap, first]),
            Mock(status_code=200, json=lambda: [last, overlap]),
            Mock(status_code=200, json=lambda: [[1767225600, 5, 9, 8, 7, 42]]),
            Mock(status_code=200, json=lambda: [[1767398400, 6, 11, 7, 9, 40]]),
        ]
    )
    monkeypatch.setattr(requests, "get", get)
    prices = fetch_crypto_prices(BTC, start, end, tmp_path)
    assert prices.index.tolist() == pd.date_range(start, end).tolist()
    assert prices.tolist() == pytest.approx([100, 110, 130])
    # The CSV cache can use a finer timestamp resolution.
    cached = fetch_crypto_prices(BTC, start, end, tmp_path)
    assert cached.index.tolist() == prices.index.tolist()
    assert cached.tolist() == pytest.approx(prices.tolist())
    assert fetch_crypto_prices(ETH, start, end, tmp_path).tolist() == pytest.approx([7, 9])
    assert [call.args[0].split("/")[-2] for call in get.call_args_list] == ["BTC-USD", "BTC-USD", "ETH-USD", "ETH-USD"]
    assert get.call_args_list[1].kwargs["params"]["start"] == end.isoformat()


def make_streaming_body(payload: bytes) -> Mock:
    """Supply a closable byte stream without requiring the optional R2 SDK.

    CI runs these cache tests without the Cloudflare extra; the real R2
    integration test separately exercises boto3's response body.

    :param payload:
        Bytes supplied by the simulated production object.
    :return:
        Body exposing the S3 streaming and close methods.
    """
    stream = io.BytesIO(payload)
    body = Mock()
    body.iter_chunks.side_effect = lambda chunk_size: iter(lambda: stream.read(chunk_size), b"")
    body.close.side_effect = stream.close
    return body


@pytest.fixture
def r2_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure a private test bucket without using local credentials.

    Clears preferred and fallback credentials so tests exercise the same
    configuration regardless of the operator's secrets file.

    :param monkeypatch:
        Environment isolation fixture.
    """
    for name in (
        "R2_DATA_ENDPOINT_URL",
        "R2_DATA_ACCESS_KEY_ID",
        "R2_DATA_SECRET_ACCESS_KEY",
        "R2_VAULT_METADATA_ENDPOINT_URL",
        "R2_VAULT_METADATA_ACCESS_KEY_ID",
        "R2_VAULT_METADATA_SECRET_ACCESS_KEY",
        "UPLOAD_PREFIX",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME", "private-production")
    monkeypatch.setenv("R2_VAULT_METADATA_ENDPOINT_URL", "https://example.r2.cloudflarestorage.com")
    monkeypatch.setenv("R2_VAULT_METADATA_ACCESS_KEY_ID", "test-id")
    monkeypatch.setenv("R2_VAULT_METADATA_SECRET_ACCESS_KEY", "test-secret")


@pytest.mark.parametrize("age_hours, refreshed", [(23, False), (24, True), (25, True), (-1, True)])
def test_r2_report_cache_expires_daily(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, age_hours: int, refreshed: bool) -> None:
    """Refresh at the one-day boundary and reject future cache timestamps.

    An old file must never be selected just because it exists. Fresh downloads
    are reusable throughout the day; the remote modification time is unrelated.

    :param tmp_path:
        Isolated download directory.
    :param monkeypatch:
        Clock isolation fixture.
    :param age_hours:
        Cache age relative to the fixed clock.
    :param refreshed:
        Whether a production download is expected.
    """
    now = datetime.datetime(2026, 10, 1, 12)
    monkeypatch.setattr(report_data, "native_datetime_utc_now", lambda: now)
    path = tmp_path / "prices.parquet"
    path.write_bytes(b"old")
    timestamp = (now - datetime.timedelta(hours=age_hours)).replace(tzinfo=datetime.timezone.utc).timestamp()
    os.utime(path, (timestamp, timestamp))
    client = Mock()
    client.get_object.return_value = {"Body": make_streaming_body(b"new"), "ContentLength": 3}

    assert report_data.fetch_r2_report_file(client, "private", "prices.parquet", path) == path
    assert path.read_bytes() == (b"new" if refreshed else b"old")
    assert client.get_object.call_count == int(refreshed)


def test_r2_report_failed_refresh_preserves_cache(tmp_path: Path) -> None:
    """A truncated refresh aborts instead of generating charts from stale data.

    The old cache remains intact for diagnosis, and the partial download is
    removed so it cannot be mistaken for a complete production snapshot.

    :param tmp_path:
        Isolated download directory.
    """
    path = tmp_path / "prices.parquet"
    path.write_bytes(b"old")
    body = make_streaming_body(b"partial")
    client = Mock()
    client.get_object.return_value = {"Body": body, "ContentLength": 100}

    with pytest.raises(RuntimeError, match="Incomplete production download"):
        report_data.fetch_r2_report_file(client, "private", "prices.parquet", path, max_age=datetime.timedelta())
    assert path.read_bytes() == b"old"
    assert not path.with_suffix(".parquet.tmp").exists()
    body.close.assert_called_once()


def test_r2_report_inputs_are_isolated_by_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2_configuration: None) -> None:
    """Download both inputs privately and never reuse another source's cache.

    Legacy HTTP caches, another bucket and a test object prefix must not supply
    production charts, even when their files are younger than one day.

    :param tmp_path:
        Isolated download directory.
    :param monkeypatch:
        Client and loader isolation fixture.
    :param r2_configuration:
        Private bucket and fallback credential fixture.
    """
    (tmp_path / "top_vaults_by_chain.json").write_bytes(b"old public metrics")
    monkeypatch.delenv("TOP_VAULTS_JSON", raising=False)
    monkeypatch.delenv("VAULT_PRICES_PARQUET", raising=False)
    client = Mock()

    def fetch_object(**params: str) -> dict:
        payload = f"{params['Bucket']}/{params['Key']}".encode()
        return {"Body": make_streaming_body(payload), "ContentLength": len(payload)}

    client.get_object.side_effect = fetch_object
    create_client = Mock(return_value=client)
    loader = Mock()
    monkeypatch.setattr(report_data, "create_r2_client", create_client)
    monkeypatch.setattr(report_data, "load_vault_report_data", loader)

    report_data.fetch_vault_report_data(tmp_path)
    first_paths = loader.call_args.kwargs
    create_client.assert_called_with(endpoint_url="https://example.r2.cloudflarestorage.com", access_key_id="test-id", secret_access_key="test-secret")
    assert first_paths["top_vaults_json_path"].read_bytes() == b"private-production/top_vaults_by_chain.json"
    assert first_paths["prices_path"].read_bytes() == b"private-production/cleaned-vault-prices-1h.parquet"

    client.get_object.reset_mock()
    report_data.fetch_vault_report_data(tmp_path)
    client.get_object.assert_not_called()
    monkeypatch.setenv("UPLOAD_PREFIX", "test-")
    report_data.fetch_vault_report_data(tmp_path)
    assert loader.call_args.kwargs["prices_path"].read_bytes() == b"private-production/test-cleaned-vault-prices-1h.parquet"
    assert loader.call_args.kwargs["prices_path"] != first_paths["prices_path"]
    monkeypatch.setenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME", "another-private-bucket")
    report_data.fetch_vault_report_data(tmp_path)
    assert loader.call_args.kwargs["prices_path"].read_bytes() == b"another-private-bucket/test-cleaned-vault-prices-1h.parquet"
    assert first_paths["prices_path"].read_bytes() == b"private-production/cleaned-vault-prices-1h.parquet"


def test_r2_report_requires_private_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, r2_configuration: None) -> None:
    """Missing production configuration fails before contacting another source.

    The generator must not silently fall back to public data or a local
    scanner file when its private bucket is unavailable.

    :param tmp_path:
        Isolated download directory.
    :param monkeypatch:
        Environment and client isolation fixture.
    :param r2_configuration:
        Private bucket and fallback credential fixture.
    """
    monkeypatch.delenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME")
    create_client = Mock()
    monkeypatch.setattr(report_data, "create_r2_client", create_client)
    with pytest.raises(RuntimeError, match="R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME"):
        report_data.fetch_vault_report_data_from_r2(tmp_path)
    create_client.assert_not_called()
