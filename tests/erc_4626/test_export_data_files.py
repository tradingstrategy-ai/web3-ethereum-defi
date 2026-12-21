"""Test data file export wiring."""

import datetime
import io
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
import zstandard
from botocore.exceptions import ClientError

from eth_defi.currency_api.database import CurrencyRateDatabase
from eth_defi.vault import data_file_export
from eth_defi.vault.settlement_data import VAULT_SETTLEMENT_DATABASE_FILENAME, VaultSettlementDatabase


@pytest.fixture
def scheduled_backups(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Capture delegation of DuckDB files to the separately tested scheduler."""
    calls = []

    def fake_backup_databases(client, bucket, registry, **_kwargs):
        calls.extend((bucket, entry.path.name) for entry in registry)
        return {entry.name: "uploaded" for entry in registry}

    monkeypatch.setattr(data_file_export, "backup_databases", fake_backup_databases)
    monkeypatch.setattr(data_file_export, "_publish_pickle_pair", lambda *args, **kwargs: None)
    return calls


def test_pickle_exports_resume_from_the_original_daily_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the original readable when compression fails and the flat file changes."""
    path = tmp_path / "vault-reader-state-1h.pickle"
    monkeypatch.setenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME", "private")
    monkeypatch.setenv("R2_DAILY_BACKUP", "true")
    monkeypatch.setenv("UPLOAD_PREFIX", "test-")
    monkeypatch.setattr(data_file_export, "get_pipeline_data_dir", lambda: tmp_path)
    monkeypatch.setattr(data_file_export, "get_data_file_paths", lambda *args, **kwargs: [path])
    monkeypatch.setattr(data_file_export, "database_registry", lambda *args: [])
    monkeypatch.setattr(data_file_export, "backup_databases", lambda *args, **kwargs: {})
    monkeypatch.setattr(data_file_export, "native_datetime_utc_now", lambda: datetime.datetime(2026, 12, 21))
    client = Mock()
    monkeypatch.setattr(data_file_export, "create_r2_client", lambda **kwargs: client)
    objects = {}
    source_key = "test-" + path.name
    dated_key = "daily/2026-12-21/" + source_key
    fail_daily_archive = True

    def put_object(Key: str, Body: bytes, Metadata: dict[str, str], **kwargs: Any) -> None:
        if Key == dated_key + ".zst" and fail_daily_archive:
            raise ClientError({"Error": {"Code": "InternalError"}}, "PutObject")
        if kwargs.get("IfNoneMatch") == "*":
            assert Key not in objects
        if "IfMatch" in kwargs:
            assert kwargs["IfMatch"] == objects[Key][1]["ETag"]
        objects[Key] = (Body, {"ETag": str(id(Body)), "Metadata": Metadata, "ContentLength": len(Body)})

    def get_object(Key: str, IfMatch: str | None = None, **kwargs: Any) -> dict:
        body, head = objects[Key]
        assert IfMatch is None or IfMatch == head["ETag"]
        return {**head, "Body": io.BytesIO(body)}

    def publish_original(file_path: Path, object_name: str, **kwargs: Any) -> bool:
        data = file_path.read_bytes()
        put_object(object_name, data, data_file_export.calculate_bytes_digest(data).as_metadata())
        return True

    client.get_object.side_effect = get_object
    client.put_object.side_effect = put_object
    monkeypatch.setattr(data_file_export, "fetch_r2_object_head", lambda client, bucket, key: objects[key][1] if key in objects else None)
    monkeypatch.setattr(data_file_export, "upload_file_to_r2", publish_original)
    first, second = b"first" * 100, b"second" * 100
    path.write_bytes(first)
    data_file_export.main(exchange_rate_parquet_path=tmp_path / "unused.parquet")
    assert objects[dated_key][0] == first
    assert dated_key + ".zst" not in objects

    fail_daily_archive = False
    path.write_bytes(second)
    data_file_export.main(exchange_rate_parquet_path=tmp_path / "unused.parquet")
    assert objects[source_key][0] == second
    assert objects[dated_key][0] == first
    assert zstandard.decompress(objects[source_key + ".zst"][0]) == second
    assert zstandard.decompress(objects[dated_key + ".zst"][0]) == first

    del objects[dated_key]
    data_file_export.main(exchange_rate_parquet_path=tmp_path / "unused.parquet")
    assert objects[dated_key][0] == first


def write_export_test_file(path: Path) -> None:
    """Create a valid export fixture file.

    Most export files can be byte placeholders because upload tests mock the
    R2 calls. Settlement data is checkpointed and exchange rates are converted
    to Parquet before export, so both need valid DuckDB files.

    :param path:
        File path to create.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.name == VAULT_SETTLEMENT_DATABASE_FILENAME:
        db = VaultSettlementDatabase(path)
        try:
            db.save()
        finally:
            db.close()
    elif path.name == data_file_export.EXCHANGE_RATE_DATABASE_FILENAME:
        db = CurrencyRateDatabase(path)
        db.close()
    else:
        path.write_bytes(b"data")


def test_core3_duckdb_is_in_data_file_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Core3 DuckDB is part of the R2 data file export list."""
    core3_path = tmp_path / "core3" / "core3.duckdb"
    monkeypatch.setenv("CORE3_DATABASE_PATH", str(core3_path))

    paths = data_file_export.get_data_file_paths(tmp_path)

    assert core3_path in paths


def test_exchange_rate_duckdb_is_in_data_file_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Exchange-rate DuckDB is part of the R2 data file export list."""
    exchange_rate_path = tmp_path / "exchange" / "exchange-rates.duckdb"
    monkeypatch.setenv("CURRENCY_API_DB_PATH", str(exchange_rate_path))

    paths = data_file_export.get_data_file_paths(tmp_path)

    assert exchange_rate_path in paths


def test_exchange_rate_duckdb_defaults_to_pipeline_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Exchange-rate DuckDB defaults to the active pipeline data directory."""
    monkeypatch.delenv("CURRENCY_API_DB_PATH", raising=False)
    monkeypatch.delenv("CURRENCY_API_DATABASE_PATH", raising=False)

    paths = data_file_export.get_data_file_paths(tmp_path)

    assert tmp_path / "exchange-rates.duckdb" in paths


def test_exchange_rate_parquet_defaults_to_pipeline_data_dir(tmp_path: Path) -> None:
    """Cleaned exchange-rate Parquet uses the stable flat data-export name."""
    paths = data_file_export.get_data_file_paths(tmp_path)

    assert tmp_path / "exchange-rates.parquet" in paths


def test_exchange_rate_duckdb_path_accepts_currency_api_database_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Exchange-rate DuckDB upload follows the currency API scanner path contract."""
    exchange_rate_path = tmp_path / "rates.duckdb"
    monkeypatch.delenv("CURRENCY_API_DB_PATH", raising=False)
    monkeypatch.setenv("CURRENCY_API_DATABASE_PATH", str(exchange_rate_path))

    paths = data_file_export.get_data_file_paths(tmp_path)

    assert exchange_rate_path in paths


def test_sticky_export_state_files_are_in_data_file_paths(tmp_path: Path):
    """Sticky export state files are part of the R2 data file export list.

    Steps:

    1. Create the sticky export state file.
    2. Create an unrelated JSON file in the same directory.
    3. Build the R2 data file path list.
    4. Assert sticky state file is included and unrelated JSON is ignored.
    """
    # 1. Create the sticky export state file.
    sticky_state = tmp_path / "vault-export-state.json"
    sticky_state.write_text("{}", encoding="utf-8")

    # 2. Create an unrelated JSON file in the same directory.
    unrelated_json = tmp_path / "top_vaults_by_chain.json"
    unrelated_json.write_text("{}", encoding="utf-8")

    # 3. Build the R2 data file path list.
    paths = data_file_export.get_data_file_paths(tmp_path)

    # 4. Assert sticky state file is included and unrelated JSON is ignored.
    assert sticky_state in paths
    assert unrelated_json not in paths


def test_missing_core3_duckdb_is_skipped_without_failure(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """Missing Core3 DuckDB follows existing missing-file skip behaviour."""
    uploaded = data_file_export.upload_files_to_r2(
        file_paths=[tmp_path / "core3.duckdb"],
        bucket_name="bucket",
        endpoint_url="https://example.invalid",
        access_key_id="access",
        secret_access_key="secret",
    )

    assert uploaded == 0
    assert "File does not exist, skipping" in caplog.text


def test_data_file_export_requires_private_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pro data cannot fall back to the public vault-data bucket.

    :param monkeypatch:
        Pytest environment-variable fixture.
    :return:
        ``None``.
    """
    monkeypatch.setenv("R2_DATA_BUCKET_NAME", "public-bucket")
    monkeypatch.delenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME", raising=False)

    with pytest.raises(AssertionError, match="R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME"):
        data_file_export.main()


def test_core3_duckdb_upload_targets_private_bucket_and_gets_daily_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scheduled_backups: list[tuple[str, str]],
):
    """Core3 DuckDB uploads and backs up only in the private bucket.

    Steps:

    1. Create all data export files, including the Core3 DuckDB.
    2. Mock R2 upload and daily backup calls.
    3. Assert Core3 uploads and daily backup only run in the private bucket.
    """
    core3_path = tmp_path / "core3" / "core3.duckdb"
    core3_path.parent.mkdir(parents=True)

    for path in data_file_export.get_data_file_paths(tmp_path, core3_db_path=core3_path):
        write_export_test_file(path)

    monkeypatch.setenv("PIPELINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CORE3_DATABASE_PATH", str(core3_path))
    monkeypatch.setenv("R2_DATA_ACCESS_KEY_ID", "access")
    monkeypatch.setenv("R2_DATA_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("R2_DATA_ENDPOINT_URL", "https://example.invalid")
    monkeypatch.setenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME", "private-bucket")
    monkeypatch.setenv("R2_DAILY_BACKUP", "true")

    uploaded: list[tuple[str, str]] = []
    backups: list[tuple[str, str]] = []

    def fake_upload_file_to_r2(*, bucket_name: str, object_name: str, **_: object) -> bool:
        uploaded.append((bucket_name, object_name))
        return True

    def fake_copy_r2_object_daily_backup(_s3_client: object, bucket_name: str, source_key: str) -> bool:
        backups.append((bucket_name, source_key))
        return True

    monkeypatch.setattr(data_file_export, "create_r2_client", lambda **_: object())
    monkeypatch.setattr(data_file_export, "upload_file_to_r2", fake_upload_file_to_r2)
    monkeypatch.setattr(data_file_export, "copy_r2_object_daily_backup", fake_copy_r2_object_daily_backup)

    data_file_export.main()
    assert ("private-bucket", "core3.duckdb") in scheduled_backups
    assert ("private-bucket", "core3.duckdb") not in uploaded
    assert ("private-bucket", "core3.duckdb") not in backups
    assert all(bucket == "private-bucket" for bucket, _ in uploaded)
    assert all(bucket == "private-bucket" for bucket, _ in backups)


def test_exchange_rate_duckdb_upload_targets_private_bucket_and_gets_daily_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scheduled_backups: list[tuple[str, str]],
):
    """Exchange-rate DuckDB uploads and backs up only in the private bucket.

    Steps:

    1. Create all data export files, including the exchange-rate DuckDB.
    2. Mock R2 upload and daily backup calls.
    3. Assert exchange rates upload and daily backup only run in the private
       bucket.
    """
    core3_path = tmp_path / "core3" / "core3.duckdb"
    exchange_rate_path = tmp_path / "exchange" / "exchange-rates.duckdb"

    for path in data_file_export.get_data_file_paths(
        tmp_path,
        core3_db_path=core3_path,
        exchange_rate_db_path=exchange_rate_path,
    ):
        write_export_test_file(path)

    monkeypatch.setenv("PIPELINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CORE3_DATABASE_PATH", str(core3_path))
    monkeypatch.setenv("CURRENCY_API_DB_PATH", str(exchange_rate_path))
    monkeypatch.setenv("R2_DATA_ACCESS_KEY_ID", "access")
    monkeypatch.setenv("R2_DATA_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("R2_DATA_ENDPOINT_URL", "https://example.invalid")
    monkeypatch.setenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME", "private-bucket")
    monkeypatch.setenv("R2_DAILY_BACKUP", "true")

    uploaded: list[tuple[str, str]] = []
    backups: list[tuple[str, str]] = []

    def fake_upload_file_to_r2(*, bucket_name: str, object_name: str, **_: object) -> bool:
        uploaded.append((bucket_name, object_name))
        return True

    def fake_copy_r2_object_daily_backup(_s3_client: object, bucket_name: str, source_key: str) -> bool:
        backups.append((bucket_name, source_key))
        return True

    monkeypatch.setattr(data_file_export, "create_r2_client", lambda **_: object())
    monkeypatch.setattr(data_file_export, "upload_file_to_r2", fake_upload_file_to_r2)
    monkeypatch.setattr(data_file_export, "copy_r2_object_daily_backup", fake_copy_r2_object_daily_backup)

    data_file_export.main()
    assert ("private-bucket", "exchange-rates.duckdb") in scheduled_backups
    assert ("private-bucket", "exchange-rates.duckdb") not in uploaded
    assert ("private-bucket", "exchange-rates.duckdb") not in backups
    assert all(bucket == "private-bucket" for bucket, _ in uploaded)
    assert all(bucket == "private-bucket" for bucket, _ in backups)


def test_exchange_rate_parquet_upload_targets_private_bucket_and_gets_daily_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scheduled_backups: list[tuple[str, str]],
) -> None:
    """The verified Parquet snapshot is only uploaded and backed up privately."""
    exchange_rate_parquet_path = tmp_path / "exchange-rates.parquet"
    exchange_rate_parquet_path.write_bytes(b"verified rate snapshot")
    core3_path = tmp_path / "core3" / "core3.duckdb"
    for path in data_file_export.get_data_file_paths(
        tmp_path,
        core3_db_path=core3_path,
        exchange_rate_parquet_path=exchange_rate_parquet_path,
    ):
        if path != exchange_rate_parquet_path:
            write_export_test_file(path)

    monkeypatch.setenv("PIPELINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("R2_DATA_ACCESS_KEY_ID", "access")
    monkeypatch.setenv("R2_DATA_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("R2_DATA_ENDPOINT_URL", "https://example.invalid")
    monkeypatch.setenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME", "private-bucket")
    monkeypatch.setenv("R2_DAILY_BACKUP", "true")

    uploaded: list[tuple[str, str]] = []
    backups: list[tuple[str, str]] = []

    def fake_upload_file_to_r2(*, bucket_name: str, object_name: str, **_: object) -> bool:
        uploaded.append((bucket_name, object_name))
        return True

    def fake_copy_r2_object_daily_backup(_s3_client: object, bucket_name: str, source_key: str) -> bool:
        backups.append((bucket_name, source_key))
        return True

    monkeypatch.setattr(data_file_export, "create_r2_client", lambda **_: object())
    monkeypatch.setattr(data_file_export, "upload_file_to_r2", fake_upload_file_to_r2)
    monkeypatch.setattr(data_file_export, "copy_r2_object_daily_backup", fake_copy_r2_object_daily_backup)

    data_file_export.main(exchange_rate_parquet_path=exchange_rate_parquet_path)
    assert ("private-bucket", "exchange-rates.parquet") in uploaded
    assert ("private-bucket", "exchange-rates.parquet") in backups
    assert all(bucket == "private-bucket" for bucket, _ in uploaded)


def test_backup_failure_does_not_fail_successful_price_export(tmp_path, monkeypatch):
    """An incomplete backup batch has its own status and keeps price readiness."""
    monkeypatch.setenv("PIPELINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME", "private-bucket")
    monkeypatch.setenv("R2_DATA_ENDPOINT_URL", "https://example.invalid")
    monkeypatch.setenv("R2_DATA_ACCESS_KEY_ID", "access")
    monkeypatch.setenv("R2_DATA_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("R2_DAILY_BACKUP", "false")
    monkeypatch.setattr(data_file_export, "create_r2_client", lambda **kwargs: object())
    calls = []

    def upload(**kwargs):
        calls.append("prices")
        return 1

    def broken_backup(*args, **kwargs):
        calls.append("backup")
        raise data_file_export.DuckDBBackupError({"busy-db": "failed"})

    monkeypatch.setattr(data_file_export, "upload_files_to_r2", upload)
    monkeypatch.setattr(data_file_export, "backup_databases", broken_backup)
    result = data_file_export.main(exchange_rate_parquet_path=tmp_path / "exchange-rates.parquet")
    assert result == {"busy-db": "failed"}
    assert calls == ["prices", "backup"]
    assert (tmp_path / "duckdb-backup-status.json").exists()


@pytest.mark.parametrize("registry_config", ["not-json", '[{"name":"missing-path"}]'])
def test_invalid_backup_registry_cannot_block_price_publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, registry_config: str) -> None:
    """Malformed backup configuration is reported after publishing current prices.

    Exercise the real registry parser so both invalid JSON and missing fields
    cannot prevent ordinary data publication or the backup status receipt.

    :param tmp_path: Isolated pipeline directory.
    :param monkeypatch: Supply configuration and replace only upload transport.
    :param registry_config: Invalid explicit database registry definition.
    :return: ``None`` after checking publication and separate backup failure.
    """
    monkeypatch.setenv("PIPELINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME", "private-bucket")
    monkeypatch.setenv("R2_DATA_ENDPOINT_URL", "https://example.invalid")
    monkeypatch.setenv("R2_DATA_ACCESS_KEY_ID", "fixture-access")
    monkeypatch.setenv("R2_DATA_SECRET_ACCESS_KEY", "fixture-secret")
    monkeypatch.setenv("R2_DAILY_BACKUP", "false")
    monkeypatch.setenv("DUCKDB_EXTRA_BACKUPS", registry_config)
    uploaded = []
    monkeypatch.setattr(data_file_export, "upload_files_to_r2", lambda **kwargs: uploaded.append(kwargs["file_paths"]))
    result = data_file_export.main(exchange_rate_parquet_path=tmp_path / "exchange-rates.parquet")
    assert uploaded
    assert result == {"registry": "failed"}
    assert (tmp_path / "duckdb-backup-status.json").exists()
