"""Exercise the Liquid USDC scanner from indexed settlements to public JSON."""

import datetime
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import hypersync
import pandas as pd
import pyarrow.parquet as pq
import pytest
from eth_abi import encode
from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.shift_defi import historical
from eth_defi.erc_4626.vault_protocol.shift_defi import vault as vault_module
from eth_defi.erc_4626.vault_protocol.shift_defi.constants import (
    SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK,
    SHIFT_DEFI_IMPLEMENTATION,
    SHIFT_DEFI_PRIVATE_ADDRESS,
    SHIFT_DEFI_VAULT_ADDRESS,
)
from eth_defi.hypersync import hypersync_timestamp
from eth_defi.hypersync import utils as hypersync_utils
from eth_defi.provider import broken_provider
from eth_defi.vault import flow_events, scan_all_chains, top_vaults_json
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.post_processing import clean_prices
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations
from eth_defi.vault_protocols.repairs import vault_onboarding

SPEC = VaultSpec(1, SHIFT_DEFI_VAULT_ADDRESS)
FIRST_BLOCK = SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK
SECOND_BLOCK = FIRST_BLOCK + 7_200
LATEST_BLOCK = SECOND_BLOCK + 7_200
FIRST_TIMESTAMP = datetime.datetime(2026, 8, 1, tzinfo=datetime.UTC).replace(tzinfo=None)


def make_log(block: int, delta_nav: int, total_nav: int) -> SimpleNamespace:
    """Encode the batch's onchain amounts in 18-decimal units."""
    scale = 10**18
    payload = encode(["uint256"] * 4, [1, 1000 * scale, delta_nav * scale, total_nav * scale])
    return SimpleNamespace(
        address=SPEC.vault_address,
        block_number=block,
        log_index=1,
        data="0x" + payload.hex(),
        topics=[],
        transaction_hash="0x" + "1" * 64,
    )


@pytest.fixture
def web3(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Provide recorded contract values while keeping the real vault adapter."""
    connection = Mock()
    connection.eth.chain_id = 1
    connection.eth.block_number = SECOND_BLOCK + 1
    connection.eth.get_storage_at.return_value = bytes.fromhex("00" * 12 + SHIFT_DEFI_IMPLEMENTATION[2:])

    vault, principal, local, agent = Mock(), Mock(), Mock(), Mock()
    vault.functions.lastResolvedDepositBatchBlock.return_value.call.return_value = SECOND_BLOCK
    vault.functions.notion.return_value.call.return_value = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
    vault.functions.totalSupply.return_value.call.return_value = 1_000_000 * 10**18
    vault.functions.minDepositAmount.return_value.call.return_value = 100_000_000
    vault.functions.maxDepositBatchSize.return_value.call.return_value = 200_000_000
    vault.functions.bufferedDeposits.return_value.call.return_value = 0
    vault.functions.paused.return_value.call.return_value = False
    vault.functions.isReshuffling.return_value.call.return_value = False
    vault.functions.getContainers.return_value.call.return_value = (
        ["0xaba01d24e219f1b15c2207bd316bd3850eaf9850", "0x291eb8ed7d75c43d584d4fefb5f61ef06c32276c"],
        [7000, 3000],
    )
    principal.functions.remoteChainId.return_value.call.return_value = 8453
    principal.functions.peerContainer.return_value.call.return_value = "0x0f3da7758e87d22533ad369d3ab86fbe2ac5954f"
    local.functions.feePct.return_value.call.return_value = 10**17
    agent.functions.feePct.return_value.call.return_value = 10**17
    contracts = {
        "shift_defi/Vault.json": vault,
        "shift_defi/ContainerPrincipal.json": principal,
        "shift_defi/ContainerLocal.json": local,
        "shift_defi/ContainerAgent.json": agent,
    }

    def fetch_token(_web3: Mock, address: HexAddress, **_kwargs: object) -> Mock:
        is_share = address.lower() == SPEC.vault_address
        decimals, symbol = (18, "sdUSDC-vault") if is_share else (6, "USDC")
        token = Mock(symbol=symbol, decimals=decimals)
        token.convert_to_decimals.side_effect = lambda raw: Decimal(raw).scaleb(-decimals)
        token.export.return_value = {"symbol": symbol, "decimals": decimals, "address": address, "chain_id": 1}
        return token

    monkeypatch.setattr(vault_module, "get_deployed_contract", lambda _web3, abi, _address: contracts[abi])
    monkeypatch.setattr(vault_module, "read_json_rpc_url", Mock(return_value="https://base.example.invalid"))
    monkeypatch.setattr(vault_module, "create_multi_provider_web3", Mock(return_value=Mock()))
    monkeypatch.setattr(vault_module, "fetch_erc20_details", fetch_token)
    return connection


def test_shift_defi_backfill_scan_and_export(web3: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Backfill historical settlements, collect the next batch and publish the vault."""
    timestamps = {
        FIRST_BLOCK: FIRST_TIMESTAMP,
        SECOND_BLOCK: FIRST_TIMESTAMP + datetime.timedelta(days=1),
        LATEST_BLOCK: FIRST_TIMESTAMP + datetime.timedelta(days=2),
    }
    logs = [
        make_log(FIRST_BLOCK, 1000, 1_100_000),
        make_log(SECOND_BLOCK, 1001, 1_101_000),
        make_log(LATEST_BLOCK, 1002, 1_102_000),
    ]
    completed_streams = []

    def open_stream(_client: object, query: hypersync.Query) -> Mock:
        selected = [log for log in logs if query.from_block <= log.block_number < query.to_block]
        stream = Mock(
            recv=AsyncMock(side_effect=[SimpleNamespace(next_block=query.to_block, data=SimpleNamespace(blocks=[], logs=selected)), None]),
            close=AsyncMock(),
        )
        completed_streams.append(stream)
        return stream

    exact_stamps = Mock()
    exact_stamps.__getitem__ = Mock(side_effect=lambda block: pd.Timestamp(timestamps[block]))
    config = Mock(return_value=SimpleNamespace(hypersync_client=Mock()))
    safe_head = Mock(side_effect=lambda _web3: web3.eth.block_number)
    indexed_head = Mock(side_effect=lambda _client: web3.eth.block_number)

    web3.eth.get_block.side_effect = lambda block: {"timestamp": int(timestamps[block].replace(tzinfo=datetime.UTC).timestamp())}
    monkeypatch.setattr(flow_events, "open_hypersync_stream", AsyncMock(side_effect=open_stream))
    monkeypatch.setattr(historical, "fetch_exact_block_timestamps_using_hypersync_cached", Mock(return_value=exact_stamps))
    monkeypatch.setattr(vault_onboarding, "create_chain_web3", Mock(return_value=web3))
    monkeypatch.setattr(broken_provider, "get_almost_latest_block_number", safe_head)
    monkeypatch.setattr(hypersync_timestamp, "get_hypersync_block_height_with_retries", indexed_head)
    for consumer in (hypersync_utils, vault_module, scan_all_chains):
        monkeypatch.setattr(consumer, "configure_hypersync_from_env", config)
    monkeypatch.setattr(scan_all_chains, "get_almost_latest_block_number", safe_head)
    monkeypatch.setattr(scan_all_chains, "get_hypersync_block_height_with_retries", indexed_head)
    monkeypatch.setattr(scan_all_chains, "create_multi_provider_web3", Mock(return_value=web3))
    monkeypatch.setattr(scan_all_chains, "TokenDiskCache", Mock(return_value=Mock(filename=tmp_path / "tokens.sqlite")))
    monkeypatch.setattr(top_vaults_json, "native_datetime_utc_now", Mock(return_value=timestamps[LATEST_BLOCK] + datetime.timedelta(hours=1)))
    monkeypatch.setenv("PIPELINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VAULT_EXPORT_STATE_PATH", str(tmp_path / "export-state.json"))
    monkeypatch.setenv("VAULT_METRICS_STATE_PATH", str(tmp_path / "metrics-state.json"))
    monkeypatch.delenv("MIGRATION_BACKFILL_BLOCKS", raising=False)

    migration = next(item for item in discover_migrations() if item.name == "111-shift-defi-liquid-usdc.py")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / migration.name).write_bytes(migration.source)
    catalogue_path = tmp_path / "vault-metadata-db.pickle"
    raw_path = tmp_path / "vault-prices-1h.parquet"
    database = VaultDatabase()
    database.rows[VaultSpec(1, SHIFT_DEFI_PRIVATE_ADDRESS)] = {"Protocol": "Shift DeFi", "Name": "Institutional Private"}
    database.write(catalogue_path)

    assert run_pending_migrations(dry_run=False, data_dir=tmp_path, scripts_dir=scripts) == [migration.name]
    assert set(VaultDatabase.read(catalogue_path).rows) == {SPEC}
    assert pq.read_table(raw_path, columns=["block_number"])["block_number"].to_pylist() == [FIRST_BLOCK, SECOND_BLOCK]

    web3.eth.block_number = LATEST_BLOCK + 1
    success, result = scan_all_chains.scan_prices_for_chain("https://ethereum.example.invalid", 1, "1h", catalogue_path, raw_path, tmp_path / "reader-state.pickle")
    assert success
    assert (result["items_scanned"], result["rows_written"]) == (1, 1)
    assert result["changed_price_vaults"] == {SPEC.as_string_id()}
    assert pq.read_table(raw_path, columns=["block_number"])["block_number"].to_pylist() == list(timestamps)
    assert completed_streams and all(stream.close.await_count == 1 for stream in completed_streams)

    assert clean_prices(catalogue_path, raw_path, tmp_path / "cleaned-vault-prices-1h.parquet", tmp_path / "settlements.duckdb")
    top_vaults_json.main(
        data_dir=tmp_path,
        core3_db_path=tmp_path / "core3.duckdb",
        xerberus_db_path=tmp_path / "xerberus.duckdb",
        feed_db_path=tmp_path / "feed.duckdb",
    )

    (vault,) = json.loads((tmp_path / top_vaults_json.DEFAULT_OUTPUT_FILENAME).read_text())["vaults"]
    assert vault["id"] == SPEC.as_string_id()
    assert (vault["name"], vault["protocol_slug"], vault["denomination"]) == ("Liquid USDC", "shift-defi", "USDC")
    assert vault["last_updated_at"] == timestamps[LATEST_BLOCK].isoformat()
    assert vault["last_share_price"] == pytest.approx(1.002)
    assert vault["current_nav"] == pytest.approx(1_102_000)
    assert vault["share_price_source"] == "smart-contract-event"
    assert vault["risk"] == "High"
    assert vault["deposit_permission"] == "permissionless"
    assert vault["minimum_deposit"] == pytest.approx(100.0)
    assert vault["deposit_manager"]["min_deposit"] == pytest.approx(100.0)
    assert vault["deposit_manager"]["can_deposit"] is False
    assert vault["gross_fees"]["fee_mode"] == "internalised_skimming"
    assert vault["gross_fees"]["performance"] == pytest.approx(0.1)
    assert vault["net_fees"]["performance"] == pytest.approx(0.0)
    assert vault["description"].startswith("#### Vault's trading strategy\n")
    assert vault["short_description"] and "\n" not in vault["short_description"]
