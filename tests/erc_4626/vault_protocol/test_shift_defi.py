"""Exercise Shift DeFi catalogue export and onchain settlement pricing."""

import datetime
import math
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from eth_abi import encode
from web3.exceptions import BadFunctionCallOutput

from eth_defi.erc_4626.classification import detect_vault_features
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature, passes_price_scan_activity_filter
from eth_defi.erc_4626.discovery_base import DEFAULT_HARDCODED_VAULT_LEAD_SOURCES
from eth_defi.erc_4626.scan import create_vault_scan_record, fetch_deposit_permission
from eth_defi.erc_4626.vault_protocol.shift.constants import SHIFT_VAULT_PRODUCTS
from eth_defi.erc_4626.vault_protocol.shift_defi import historical
from eth_defi.erc_4626.vault_protocol.shift_defi import vault as vault_module
from eth_defi.erc_4626.vault_protocol.shift_defi.constants import SHIFT_DEFI_DEPLOYED_AT, SHIFT_DEFI_DEPLOYMENT_BLOCK, SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK, SHIFT_DEFI_HARDCODED_LEADS, SHIFT_DEFI_IMPLEMENTATION, SHIFT_DEFI_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.shift_defi.vault import ShiftDeFiVault
from eth_defi.hypersync import hypersync_timestamp
from eth_defi.hypersync import utils as hypersync_utils
from eth_defi.provider import broken_provider
from eth_defi.research.vault_metrics import calculate_vault_record, export_lifetime_row, slugify_vaults
from eth_defi.research.wrangle_vault_prices import add_denormalised_vault_data
from eth_defi.vault import scan_all_chains
from eth_defi.vault.base import VaultHistoricalRead, VaultSpec
from eth_defi.vault.deposit_redeem import VaultDepositPermission, VaultFlowUnavailable
from eth_defi.vault.historical import scan_historical_prices_to_parquet
from eth_defi.vault.protocol_metadata import build_metadata_json
from eth_defi.vault.publication_state import NATIVE_REVISIONS_KEY
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations
from eth_defi.vault_protocols.repairs import vault_onboarding

SPEC = VaultSpec(1, SHIFT_DEFI_VAULT_ADDRESS)
BLOCK = SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK
BLOCK_TIME = datetime.datetime(2026, 8, 1, tzinfo=datetime.UTC).replace(tzinfo=None)


def make_log(block: int, index: int, minted: int, delta: int, nav: int) -> SimpleNamespace:
    """Encode representative raw settlement log data with 18-decimal amounts."""
    payload = encode(["uint256"] * 4, [1, minted * 10**18, delta * 10**18, nav * 10**18])
    return SimpleNamespace(block_number=block, log_index=index, data="0x" + payload.hex())


@pytest.fixture
def settlement() -> historical.ShiftDeFiSettlement:
    """Decode a batch issuing 80 shares against 100 USDC of additional NAV."""
    observation = historical.decode_shift_defi_settlement(make_log(BLOCK, 5, 80, 100, 1100))
    assert observation is not None
    return observation


@pytest.fixture
def web3() -> Mock:
    """Stub only the contract reads needed by the real scanner adapter."""
    web3 = Mock()
    web3.eth.chain_id = 1
    web3.eth.block_number = BLOCK
    web3.eth.get_block.return_value = {"timestamp": int(BLOCK_TIME.replace(tzinfo=datetime.UTC).timestamp())}
    web3.eth.get_storage_at.return_value = bytes.fromhex("00" * 12 + SHIFT_DEFI_IMPLEMENTATION[2:])
    return web3


def test_shift_defi_discovery_and_export(web3: Mock, settlement: historical.ShiftDeFiSettlement, monkeypatch: pytest.MonkeyPatch) -> None:
    """Route zero-event Vault V1 through metadata, price and individual JSON export."""
    features = detect_vault_features(web3, SHIFT_DEFI_VAULT_ADDRESS)
    assert features == {ERC4626Feature.shift_defi_like}
    assert ("Shift DeFi", SHIFT_DEFI_HARDCODED_LEADS) in DEFAULT_HARDCODED_VAULT_LEAD_SOURCES
    old_product = next(iter(SHIFT_VAULT_PRODUCTS.values()))
    assert detect_vault_features(SimpleNamespace(eth=SimpleNamespace(chain_id=old_product.chain_id)), old_product.vault_address) == {ERC4626Feature.shift_like}

    detection = ERC4262VaultDetection(chain=1, address=SHIFT_DEFI_VAULT_ADDRESS, features=features, first_seen_at_block=SHIFT_DEFI_DEPLOYMENT_BLOCK, first_seen_at=SHIFT_DEFI_DEPLOYED_AT, updated_at=BLOCK_TIME, deposit_count=0, redeem_count=0)
    assert passes_price_scan_activity_filter(detection, min_deposit_threshold=5)
    contract = Mock()
    contract.functions.lastResolvedDepositBatchBlock.return_value.call.return_value = BLOCK
    contract.functions.notion.return_value.call.return_value = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
    contract.functions.totalSupply.return_value.call.return_value = 10**18
    contract.functions.minDepositAmount.return_value.call.return_value = 100_000_000
    contract.functions.maxDepositBatchSize.return_value.call.return_value = 200_000_000
    contract.functions.bufferedDeposits.return_value.call.return_value = 0
    contract.functions.paused.return_value.call.return_value = False
    contract.functions.isReshuffling.return_value.call.return_value = False
    contract.functions.getContainers.return_value.call.return_value = (
        [
            "0xaba01d24e219f1b15c2207bd316bd3850eaf9850",
            "0x291eb8ed7d75c43d584d4fefb5f61ef06c32276c",
        ],
        [7000, 3000],
    )
    principal, local, agent = Mock(), Mock(), Mock()
    principal.functions.remoteChainId.return_value.call.return_value = 8453
    principal.functions.peerContainer.return_value.call.return_value = "0x0f3da7758e87d22533ad369d3ab86fbe2ac5954f"
    local.functions.feePct.return_value.call.return_value = 10**17
    agent.functions.feePct.return_value.call.return_value = 10**17
    contracts = {
        "shift_defi/Vault.json": contract,
        "shift_defi/ContainerPrincipal.json": principal,
        "shift_defi/ContainerLocal.json": local,
        "shift_defi/ContainerAgent.json": agent,
    }
    monkeypatch.setattr(vault_module, "get_deployed_contract", lambda _web3, abi, _address: contracts[abi])
    monkeypatch.setattr(vault_module, "read_json_rpc_url", Mock(return_value="https://base.example.invalid"))
    monkeypatch.setattr(vault_module, "create_multi_provider_web3", Mock(return_value=Mock()))

    def fetch_token(_web3: Mock, address: str, **_kwargs: object) -> Mock:
        is_share_token = address.lower() == SPEC.vault_address
        decimals = 18 if is_share_token else 6
        symbol = "sdUSDC-vault" if is_share_token else "USDC"
        token = Mock(symbol=symbol, decimals=decimals)
        token.convert_to_decimals.side_effect = lambda raw: Decimal(raw).scaleb(-decimals)
        token.export.return_value = {"symbol": symbol, "decimals": decimals, "address": address, "chain_id": 1}
        return token

    monkeypatch.setattr(vault_module, "configure_hypersync_from_env", Mock(return_value=SimpleNamespace(hypersync_client=Mock())))
    fetch_settlements = Mock(return_value=(settlement,))
    monkeypatch.setattr(vault_module, "fetch_shift_defi_settlements", fetch_settlements)
    monkeypatch.setattr(vault_module, "fetch_erc20_details", fetch_token)
    row = create_vault_scan_record(web3, detection, BLOCK, token_cache=None)
    assert row["Protocol"] == "Shift DeFi"
    assert row["Denomination"] == "USDC"
    assert row["NAV"] == Decimal(1100)
    assert row["Perf fee"] == pytest.approx(0.1)
    assert row["Mgmt fee"] == pytest.approx(0.0)
    fetch_settlements.assert_called_once()
    assert fetch_settlements.call_args.args[1:] == (BLOCK, BLOCK + 1)
    assert row["_deposit_permission"] == "permissionless"
    assert row["_nav_timestamp"] == BLOCK_TIME
    assert row["_deposit_manager"] == {"can_deposit": False, "can_redeem": False}
    assert row["_strategy_tags"] == {StrategyTag.discretionary_trading, StrategyTag.multistrategy, StrategyTag.lending, StrategyTag.liquidity_provider, StrategyTag.market_making_amm, StrategyTag.amm_stablecoin}
    assert "Morpho" in row["_description"] and "\n\n" in row["_description"]
    assert "\n" not in row["_short_description"]

    price = settlement.as_historical_read(ShiftDeFiVault(web3, SPEC), BLOCK_TIME).export()
    prices = pd.DataFrame([price]).set_index("timestamp").assign(id=SPEC.as_string_id())
    metadata_rows = {SPEC: row}
    slugify_vaults(metadata_rows)
    add_denormalised_vault_data(metadata_rows, prices)
    exported = export_lifetime_row(calculate_vault_record(prices, metadata_rows))
    assert exported["protocol_slug"] == "shift-defi"
    assert exported["description"] == row["_description"]
    assert exported["short_description"] == row["_short_description"]
    assert exported["share_price_source"] == "smart-contract-event"
    assert exported["link"] == row["Link"]
    assert exported["risk"] == "High"
    assert exported["gross_fees"]["fee_mode"] == "internalised_skimming"
    assert exported["gross_fees"]["performance"] == pytest.approx(0.1)
    assert exported["net_fees"]["performance"] == pytest.approx(0.0)

    agent.functions.feePct.return_value.call.return_value = 15 * 10**16
    vault = ShiftDeFiVault(web3, SPEC)
    assert vault.get_performance_fee("latest") is None
    assert vault.get_performance_fee(BLOCK) is None


def test_shift_defi_admission(web3: Mock) -> None:
    """Verify admission requires the reviewed implementation and readable proxy state."""
    vault = ShiftDeFiVault(web3, SPEC, default_block_identifier=BLOCK)
    assert fetch_deposit_permission(vault) is VaultDepositPermission.permissionless
    with pytest.raises(VaultFlowUnavailable, match="batch settlement"):
        vault.get_deposit_manager()

    web3.eth.get_storage_at.return_value = b"\0" * 32
    assert fetch_deposit_permission(ShiftDeFiVault(web3, SPEC)) is VaultDepositPermission.unknown

    web3.eth.get_storage_at.side_effect = BadFunctionCallOutput("Unavailable implementation slot")
    assert fetch_deposit_permission(ShiftDeFiVault(web3, SPEC)) is VaultDepositPermission.unknown
    with pytest.raises(ValueError, match="Unreviewed Shift DeFi deployment"):
        ShiftDeFiVault(web3, VaultSpec(8453, SHIFT_DEFI_VAULT_ADDRESS))


def test_shift_defi_current_price_skips_unpriced_batch(web3: Mock, settlement: historical.ShiftDeFiSettlement, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the previous issuance price when the newest batch mints zero shares."""
    vault = ShiftDeFiVault(web3, SPEC)
    vault.historical_hypersync_client = Mock()
    vault.__dict__["share_token"] = Mock(decimals=18)
    contract = Mock()
    contract.functions.lastResolvedDepositBatchBlock.return_value.call.side_effect = [BLOCK + 10, BLOCK]
    vault.__dict__["vault_contract"] = contract
    fetch_settlements = Mock(side_effect=[(), (settlement,)])
    monkeypatch.setattr(vault_module, "fetch_shift_defi_settlements", fetch_settlements)

    assert vault.fetch_share_price() == Decimal("1.25")
    assert [call.args[1:] for call in fetch_settlements.call_args_list] == [(BLOCK + 10, BLOCK + 11), (BLOCK, BLOCK + 1)]
    assert contract.functions.lastResolvedDepositBatchBlock.return_value.call.call_args.kwargs == {"block_identifier": BLOCK + 9}


def test_shift_defi_price_reader(web3: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Decode raw logs and write the final funded settlement per source block."""
    logs = [make_log(BLOCK, 5, 80, 100, 1100), make_log(BLOCK, 7, 40, 50, 1150), make_log(BLOCK + 1, 8, 0, 0, 1150)]
    stream = Mock()
    stream.recv = AsyncMock(side_effect=[SimpleNamespace(next_block=BLOCK + 2, data=SimpleNamespace(logs=logs)), None])
    monkeypatch.setattr(historical, "open_hypersync_stream", AsyncMock(return_value=stream))
    exact_stamps = Mock()
    exact_stamps.__getitem__ = Mock(return_value=pd.Timestamp(BLOCK_TIME))
    timestamp_lookup = Mock(return_value=exact_stamps)
    monkeypatch.setattr(historical, "fetch_exact_block_timestamps_using_hypersync_cached", timestamp_lookup)

    vault = ShiftDeFiVault(web3, SPEC)
    vault.first_seen_at_block = SHIFT_DEFI_DEPLOYMENT_BLOCK
    vault.historical_hypersync_client = Mock()
    vault.__dict__["share_token"] = Mock(decimals=18)
    contract = Mock()
    contract.functions.notion.return_value.call.return_value = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
    vault.__dict__["vault_contract"] = contract
    output = tmp_path / "settlements.parquet"
    result = scan_historical_prices_to_parquet(
        output_fname=output,
        web3=web3,
        web3factory=None,
        vaults=[vault],
        token_cache=Mock(filename=tmp_path / "tokens.sqlite"),
        start_block=BLOCK,
        end_block=BLOCK + 2,
        step=1,
    )
    assert result["rows_written"] == 1
    (row,) = pq.read_table(output).to_pylist()
    assert row["block_number"] == BLOCK
    assert row["timestamp"] == row["nav_timestamp"] == BLOCK_TIME
    assert row["share_price"] == pytest.approx(1.25)
    assert row["total_assets"] == pytest.approx(1150)
    assert math.isnan(row["total_supply"])
    timestamp_lookup.assert_called_once()
    assert timestamp_lookup.call_args.kwargs["block_numbers"] == [BLOCK]
    stream.close.assert_called_once()
    exact_stamps.close.assert_called_once()


def test_shift_defi_incomplete_stream_rejects_range(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent advancing the shared price cursor over missing indexed blocks."""
    stream = Mock()
    stream.recv = AsyncMock(side_effect=[SimpleNamespace(next_block=BLOCK + 1, data=SimpleNamespace(logs=[])), None])
    monkeypatch.setattr(historical, "open_hypersync_stream", AsyncMock(return_value=stream))
    with pytest.raises(RuntimeError, match="Incomplete Shift DeFi settlement range"):
        historical.fetch_shift_defi_settlements(Mock(), BLOCK, BLOCK + 2)
    stream.close.assert_called_once()


def test_shift_defi_retry_uses_its_last_settlement_block(web3: Mock, settlement: historical.ShiftDeFiSettlement, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep Ethereum scanning during an indexer failure and recover the missed range."""
    other = VaultSpec(1, "0x0000000000000000000000000000000000000001")
    eth_head = BLOCK + 100
    indexed_head = BLOCK + 3
    web3.eth.block_number = eth_head
    database = VaultDatabase()
    for spec, feature in ((SPEC, ERC4626Feature.shift_defi_like), (other, ERC4626Feature.shift_like)):
        detection = ERC4262VaultDetection(chain=1, address=spec.vault_address, features={feature}, first_seen_at_block=BLOCK, first_seen_at=BLOCK_TIME, updated_at=BLOCK_TIME, deposit_count=100, redeem_count=0)
        database.rows[spec] = {"_detection_data": detection}
    db_path = tmp_path / "metadata.pickle"
    database.write(db_path)

    shift_vault = ShiftDeFiVault(web3, SPEC)
    shift_vault.__dict__["share_token"] = Mock(decimals=18)
    other_vault = Mock(address=other.vault_address)
    other_vault.get_spec.return_value = other
    price_path = tmp_path / "prices.parquet"
    saved = settlement.as_historical_read(shift_vault, BLOCK_TIME).export()
    pq.write_table(pa.Table.from_pylist([saved], schema=VaultHistoricalRead.to_pyarrow_schema()), price_path)

    monkeypatch.setattr(scan_all_chains, "create_multi_provider_web3", Mock(return_value=web3))
    monkeypatch.setattr(scan_all_chains, "TokenDiskCache", Mock())
    monkeypatch.setattr(scan_all_chains, "create_vault_instance", Mock(side_effect=lambda _web3, address, *_args, **_kwargs: shift_vault if address == SPEC.vault_address else other_vault))
    monkeypatch.setattr(scan_all_chains, "configure_hypersync_from_env", Mock(return_value=SimpleNamespace(hypersync_client=Mock())))
    monkeypatch.setattr(scan_all_chains, "get_hypersync_block_height_with_retries", Mock(return_value=indexed_head))
    monkeypatch.setattr(scan_all_chains, "get_almost_latest_block_number", Mock(return_value=eth_head))
    fetch = Mock(side_effect=[scan_all_chains.HypersyncFlaky("Indexer unavailable"), (replace(settlement, block_number=BLOCK + 2),)])
    monkeypatch.setattr(scan_all_chains, "fetch_shift_defi_settlements", fetch)
    writer = Mock(return_value={"rows_written": 1, "reader_states": {}, "freshness_rows_written": 0, "freshness_eligible_vaults": 0, "overdue_vaults": {}, "unknown_conversion_vaults": [], "start_block": BLOCK, "end_block": eth_head})
    monkeypatch.setattr(scan_all_chains, "scan_historical_prices_to_parquet", writer)

    assert scan_all_chains.scan_prices_for_chain("https://ethereum.example", 1, "1h", db_path, price_path, tmp_path / "readers.pickle")[0]
    writer.assert_called_once()
    assert writer.call_args.kwargs["vault_addresses"] == {other.vault_address}
    assert writer.call_args.kwargs["end_block"] == eth_head

    ok, result = scan_all_chains.scan_prices_for_chain("https://ethereum.example", 1, "1h", db_path, price_path, tmp_path / "readers.pickle")
    assert ok
    assert result["changed_price_vaults"] == {SPEC.as_string_id()}
    assert [call.args[1:] for call in fetch.call_args_list] == [(BLOCK + 1, indexed_head + 1)] * 2
    recovery = writer.call_args_list[1].kwargs
    assert recovery["vault_addresses"] == {SPEC.vault_address}
    assert (recovery["start_block"], recovery["end_block"]) == (BLOCK + 1, indexed_head + 1)


def test_shift_defi_catalogue_assets() -> None:
    """Resolve the packaged migration and theme-specific protocol logo URLs."""
    assert "111-shift-defi-liquid-usdc.py" in {spec.name for spec in discover_migrations()}
    metadata = build_metadata_json(Path("eth_defi/data/vaults/metadata/shift-defi.yaml"), "https://example.invalid")
    assert metadata["name"] == "Shift DeFi"
    assert metadata["logos"]["light"].endswith("/shift-defi/light.png")
    assert metadata["logos"]["dark"].endswith("/shift-defi/dark.png")


def test_shift_defi_migration_retains_saved_prices(web3: Mock, settlement: historical.ShiftDeFiSettlement, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Preview and apply the numbered migration on an isolated mixed-chain dataset."""
    migration = next(spec for spec in discover_migrations() if spec.name == "111-shift-defi-liquid-usdc.py")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / migration.name).write_bytes(migration.source)

    metadata_path = tmp_path / "vault-metadata-db.pickle"
    database = VaultDatabase()
    for address in ("0x8fcc3aac6b16dc821b7e4a2841b2db3a9c999b4c", "0x8fcc3aacb16dc821b7e4a2841b2db3a9c999b4c"):
        database.rows[VaultSpec(1, address)] = {"Protocol": "Shift DeFi", "Name": "Institutional Private"}
    database.write(metadata_path)
    original_metadata = metadata_path.read_bytes()
    cache_path = tmp_path / "timestamps"
    cache_path.mkdir()
    (cache_path / "1-timestamps.duckdb").touch()
    monkeypatch.setenv("TIMESTAMP_CACHE", str(cache_path))

    retained = historical.decode_shift_defi_settlement(make_log(BLOCK + 100, 6, 80, 100, 1200))
    assert retained is not None
    web3.eth.block_number = retained.block_number + 15
    vault = ShiftDeFiVault(web3, SPEC)
    vault.__dict__["share_token"] = Mock(decimals=18)
    row = retained.as_historical_read(vault, BLOCK_TIME).export()
    unrelated = row | {"chain": 8453}
    path = tmp_path / "vault-prices-1h.parquet"
    pq.write_table(pa.Table.from_pylist([row, unrelated], schema=VaultHistoricalRead.to_pyarrow_schema().with_metadata({NATIVE_REVISIONS_KEY: b"{}"})), path)
    original_prices = path.read_bytes()

    detection = ERC4262VaultDetection(chain=1, address=SHIFT_DEFI_VAULT_ADDRESS, features={ERC4626Feature.shift_defi_like}, first_seen_at_block=SHIFT_DEFI_DEPLOYMENT_BLOCK, first_seen_at=SHIFT_DEFI_DEPLOYED_AT, updated_at=BLOCK_TIME, deposit_count=0, redeem_count=0)
    monkeypatch.setattr(vault_onboarding, "create_chain_web3", Mock(return_value=web3))
    monkeypatch.setattr(broken_provider, "get_almost_latest_block_number", Mock(return_value=web3.eth.block_number - 1))
    monkeypatch.setattr(vault_onboarding, "build_vault_row", Mock(return_value={"Protocol": "Shift DeFi", "Denomination": "USDC", "NAV": 1, "_detection_data": detection}))
    monkeypatch.setattr(hypersync_utils, "configure_hypersync_from_env", Mock(return_value=SimpleNamespace(hypersync_client=Mock())))
    monkeypatch.setattr(hypersync_timestamp, "get_hypersync_block_height_with_retries", Mock(return_value=web3.eth.block_number))
    history_reader = Mock(
        side_effect=[
            [settlement.as_historical_read(vault, BLOCK_TIME)],
            [point.as_historical_read(vault, BLOCK_TIME) for point in (settlement, retained, replace(retained, block_number=retained.block_number + 1))],
        ]
    )
    monkeypatch.setattr(historical.ShiftDeFiHistoricalReader, "fetch_contextual_historical_reads", history_reader)

    monkeypatch.setenv("MIGRATION_BACKFILL_BLOCKS", "1")
    assert run_pending_migrations(dry_run=True, data_dir=tmp_path, scripts_dir=scripts) == [migration.name]
    history_reader.assert_called_once_with(BLOCK, BLOCK + 1, step=1)
    assert path.read_bytes() == original_prices
    assert metadata_path.read_bytes() == original_metadata

    monkeypatch.delenv("MIGRATION_BACKFILL_BLOCKS")
    assert run_pending_migrations(dry_run=False, data_dir=tmp_path, scripts_dir=scripts) == [migration.name]
    assert history_reader.call_args.args == (BLOCK, web3.eth.block_number - 1)
    assert pq.read_schema(path).metadata[NATIVE_REVISIONS_KEY] == b"{}"
    assert pq.read_table(path, columns=["chain", "block_number"]).to_pylist() == [
        {"chain": 1, "block_number": retained.block_number},
        {"chain": 8453, "block_number": retained.block_number},
        {"chain": 1, "block_number": settlement.block_number},
        {"chain": 1, "block_number": retained.block_number + 1},
    ]
    database = VaultDatabase.read(metadata_path)
    assert set(database.rows) == {SPEC}
    assert historical.read_shift_defi_history_start(path) == retained.block_number + 2
    assert database.rows[SPEC]["protocol_slug"] == "shift-defi"
    assert database.leads[SPEC].first_seen_at_block == SHIFT_DEFI_DEPLOYMENT_BLOCK
    assert run_pending_migrations(dry_run=False, data_dir=tmp_path, scripts_dir=scripts) == []
