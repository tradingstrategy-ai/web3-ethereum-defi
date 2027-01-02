"""Infinite Trading attribution, catalogue metadata and historical USD accounting."""

import asyncio
import datetime
import importlib
import os
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, PropertyMock

import eth_abi
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import pytest
import requests
from eth_typing import HexAddress
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput

from eth_defi.compat import native_datetime_utc_fromtimestamp
from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.discovery_base import LeadScanReport, PotentialVaultMatch
from eth_defi.erc_4626.hypersync_discovery import HypersyncVaultDiscover
from eth_defi.erc_4626.lead_scan_core import scan_leads
from eth_defi.erc_4626.scan import create_vault_scan_record, fetch_deposit_permission
from eth_defi.erc_4626.vault_protocol.infinite_trading import offchain_metadata
from eth_defi.erc_4626.vault_protocol.infinite_trading.constants import FACTORIES
from eth_defi.erc_4626.vault_protocol.infinite_trading.offchain_metadata import InfiniteTradingMetadata
from eth_defi.erc_4626.vault_protocol.infinite_trading.vault import InfiniteTradingVault, decode_fund_totals
from eth_defi.event_reader.multicall_batcher import EncodedCallResult
from eth_defi.middleware import ProbablyNodeHasNoBlock, SomeCrappyRPCProviderException
from eth_defi.research import vault_metrics
from eth_defi.research.vault_metrics import calculate_lifetime_metrics, export_lifetime_row
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.fork_blocks import BASE_MIDNIGHT_BLOCK
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.fee import VaultFeeMode, get_vault_fee_mode
from eth_defi.vault.rpc_scan_state import load_rpc_scan_state, save_rpc_scan_state
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.price_backfill import PriceBackfillTarget

CHAIN = 8453
POOL = HexAddress("0xb1569ec05aba57fd9256ba3816ae9221f23306ee")
UNRELATED_POOL = HexAddress("0x1111111111111111111111111111111111111111")
FEATURES = {ERC4626Feature.infinite_trading_like}
JSON_RPC_BASE = os.environ.get("JSON_RPC_BASE")


def test_infinite_trading_hypersync_attribution(monkeypatch: pytest.MonkeyPatch) -> None:
    """Creation and cash-flow events are accepted only for registered DAO pools."""
    web3 = Web3()
    monkeypatch.setattr(type(web3.eth), "chain_id", PropertyMock(return_value=CHAIN))
    registry_block = 50
    monkeypatch.setattr(type(web3.eth), "block_number", PropertyMock(return_value=registry_block))
    fetch_registry = Mock(return_value={POOL})
    monkeypatch.setattr("eth_defi.erc_4626.hypersync_discovery.fetch_managed_pools", fetch_registry)
    discovery = HypersyncVaultDiscover(web3, Mock(), Mock())
    end_block = 40
    query = discovery.build_query(20, end_block)
    fetch_registry.assert_called_once_with(web3, CHAIN, registry_block)
    factory = FACTORIES[CHAIN].lower()
    assert any(selection.address == [factory] and selection.topics == [list(discovery.chamber_creation_topics)] for selection in query.logs)
    assert any(selection.address == [POOL] and selection.topics == [list(discovery.chamber_flow_topics)] for selection in query.logs)

    report = LeadScanReport(backend=discovery, start_block=20, end_block=40)
    leads = {}
    seen = set()
    timestamp = native_datetime_utc_fromtimestamp(1_798_761_600)
    types = ["address", "bool", "string", "string", "address", "uint256", "uint256", "uint256", "uint256"]
    created_block = 21
    for address in (UNRELATED_POOL, POOL):
        data = eth_abi.encode(types, [address, False, "Bitcoin Yield", "DAO", factory, 1_798_761_600, 0, 0, 10_000])
        log = SimpleNamespace(address=factory, topics=[discovery.chamber_creation_topics[0]], data="0x" + data.hex(), block_number=created_block, transaction_hash="0xabc")
        discovery.process_log(report, leads, {}, CHAIN, log, timestamp, seen)

    log = SimpleNamespace(address=POOL, topics=[discovery.chamber_flow_topics[0]], block_number=24)
    discovery.process_log(report, leads, {}, CHAIN, log, timestamp, seen)
    assert set(leads) == {POOL}
    assert leads[POOL].first_seen_at_block == created_block
    assert query.to_block == end_block + 1
    assert leads[POOL].deposit_count == 1
    assert leads[POOL].withdrawal_count == 0


@pytest.mark.parametrize("failure", [BadFunctionCallOutput(), requests.ReadTimeout(), ProbablyNodeHasNoBlock(), SomeCrappyRPCProviderException()])
def test_infinite_trading_incremental_registry(monkeypatch: pytest.MonkeyPatch, failure: Exception) -> None:
    """Recover a transfer without recent flows and recount after a registry outage."""
    web3 = Web3()
    monkeypatch.setattr(type(web3.eth), "chain_id", PropertyMock(return_value=CHAIN))
    monkeypatch.setattr(type(web3.eth), "block_number", PropertyMock(return_value=100))
    registry = Mock(return_value={POOL})
    monkeypatch.setattr("eth_defi.erc_4626.hypersync_discovery.fetch_managed_pools", registry)
    discovery = HypersyncVaultDiscover(web3, Mock(), Mock())
    factory = FACTORIES[CHAIN].lower()
    legacy = eth_abi.encode(["address", "bool", "string", "string", "address", "uint256", "uint256", "uint256"], [POOL, False, "Bitcoin Yield", "DAO", factory, 1_798_761_600, 0, 10_000])
    creation = SimpleNamespace(address=factory, topics=[discovery.chamber_creation_topics[1]], data="0x" + legacy.hex(), block_number=10)
    deposit = SimpleNamespace(address=POOL, topics=[discovery.chamber_flow_topics[0]], block_number=15)
    withdrawal = SimpleNamespace(address=POOL, topics=[discovery.chamber_flow_topics[1]], block_number=60)

    def stream(*logs: SimpleNamespace) -> SimpleNamespace:
        blocks = [SimpleNamespace(number=log.block_number, timestamp=1_798_761_600 + log.block_number) for log in logs]
        response = SimpleNamespace(next_block=100, archive_height=100, data=SimpleNamespace(blocks=blocks, logs=logs))
        return SimpleNamespace(recv=AsyncMock(side_effect=[response, None]))

    missed = SimpleNamespace(address=POOL, topics=[discovery.chamber_flow_topics[0]], block_number=70)
    open_stream = AsyncMock(side_effect=[stream(creation, deposit), stream(), stream(withdrawal), stream(), stream(creation, deposit, withdrawal, missed), stream()])
    monkeypatch.setattr("eth_defi.erc_4626.hypersync_discovery.open_hypersync_stream", open_stream)
    initial_end = 40
    report = asyncio.run(discovery.scan_potential_vaults(20, initial_end, display_progress=False))
    assert [(call.args[1].from_block, call.args[1].to_block) for call in open_stream.await_args_list] == [(0, 20), (20, 41)]
    assert report.leads[POOL].first_seen_at_block == creation.block_number
    assert report.leads[POOL].deposit_count == 1
    assert report.leads[POOL].infinite_trading_last_block == initial_end

    discovery.seed_existing_leads(report.leads)
    resumed = asyncio.run(discovery.scan_potential_vaults(41, 60, display_progress=False))
    assert resumed.leads[POOL].deposit_count == 1
    assert resumed.leads[POOL].withdrawal_count == 1
    assert report.leads[POOL].withdrawal_count == 0

    discovery.seed_existing_leads(resumed.leads)
    registry.side_effect = failure
    deferred = asyncio.run(discovery.scan_potential_vaults(61, 80, display_progress=False))
    assert not deferred.former_infinite_trading_pools
    assert deferred.leads[POOL].infinite_trading_last_block == withdrawal.block_number

    discovery.seed_existing_leads(deferred.leads)
    registry.side_effect = None
    recovered = asyncio.run(discovery.scan_potential_vaults(81, 100, display_progress=False))
    assert (recovered.leads[POOL].deposit_count, recovered.leads[POOL].withdrawal_count) == (2, 1)
    assert [(call.args[1].from_block, call.args[1].to_block) for call in open_stream.await_args_list[2:]] == [(41, 61), (61, 81), (0, 81), (81, 101)]


def test_infinite_trading_transfer_publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A transfer must remove the persisted attribution even when no new logs arrive."""
    path = tmp_path / "vault-metadata-db.pickle"
    spec = VaultSpec(CHAIN, POOL)
    timestamp = native_datetime_utc_fromtimestamp(1_798_761_600)
    lead = PotentialVaultMatch(chain=CHAIN, address=POOL, first_seen_at_block=10, first_seen_at=timestamp, deposit_count=1, infinite_trading_last_block=40)
    detection = ERC4262VaultDetection(chain=CHAIN, address=POOL, features=FEATURES, first_seen_at_block=10, first_seen_at=timestamp, updated_at=timestamp, deposit_count=1, redeem_count=0)
    row = {"Protocol": "Infinite Trading", "features": FEATURES, "_detection_data": detection}
    retained = VaultSpec(CHAIN, HexAddress("0x54db076bfac96c02e9a2a66410d69f35ac481fe6"))
    unrelated = VaultSpec(CHAIN, UNRELATED_POOL)
    rows = {
        spec: row,
        retained: row | {"_detection_data": replace(detection, address=retained.vault_address)},
        unrelated: {"Protocol": "Morpho", "features": {ERC4626Feature.morpho_like}, "_detection_data": replace(detection, address=UNRELATED_POOL, features={ERC4626Feature.morpho_like})},
    }
    VaultDatabase(rows=rows, leads={spec: lead, retained: replace(lead, address=retained.vault_address)}, last_scanned_block={CHAIN: 40}).write(path)
    classifications = tmp_path / f"rpc-classification-{CHAIN}.json"
    save_rpc_scan_state(classifications, {POOL: {"features": ["infinite_trading_like"], "classifier_version": "old"}})

    web3 = Web3()
    monkeypatch.setattr(type(web3.eth), "chain_id", PropertyMock(return_value=CHAIN))
    monkeypatch.setattr(type(web3.eth), "block_number", PropertyMock(return_value=60))
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.get_provider_name", lambda _: "Test RPC")
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.configure_hypersync_from_env", Mock(return_value=SimpleNamespace(hypersync_client=Mock(), hypersync_url="https://hypersync.example")))
    monkeypatch.setattr("eth_defi.erc_4626.hypersync_discovery.get_hypersync_block_height_with_retries", Mock(return_value=60))
    monkeypatch.setattr("eth_defi.erc_4626.lead_scan_core.is_metadata_due", Mock(return_value=False))
    monkeypatch.setattr("eth_defi.erc_4626.hypersync_discovery.fetch_managed_pools", Mock(return_value={retained.vault_address}))
    monkeypatch.setattr("eth_defi.erc_4626.hypersync_discovery.open_hypersync_stream", AsyncMock(return_value=SimpleNamespace(recv=AsyncMock(return_value=None))))
    report = scan_leads("https://rpc.example", path, web3=web3, max_workers=1, end_block=60, printer=lambda _: None)
    saved = VaultDatabase.read(path)
    assert POOL not in report.detections
    assert set(saved.leads) == {retained}
    assert set(saved.rows) == {retained, unrelated}
    assert set(load_rpc_scan_state(classifications)) == {retained.vault_address}
    assert saved.last_scanned_block == {CHAIN: 60}


def test_infinite_trading_backfill_handoff() -> None:
    """Stop at the earliest existing price or the reader cursor and skip completed history."""
    plan = importlib.import_module("migration.scripts.164-infinite-trading-chamber").plan_chain_backfill
    prices = ds.dataset(pa.table({"chain": [CHAIN, CHAIN, 10], "address": [POOL, POOL, POOL], "block_number": [45, 40, 25]}))
    assert plan(prices, CHAIN, {POOL: 20, UNRELATED_POOL: 30}, 50) == [PriceBackfillTarget(CHAIN, POOL, 20, 40), PriceBackfillTarget(CHAIN, UNRELATED_POOL, 30, 50)]
    assert plan(prices, CHAIN, {POOL: 40}, 50) == []


def test_infinite_trading_backfill_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Resume a failed price backfill without rereading or rolling back complete rows."""
    migration = importlib.import_module("migration.scripts.164-infinite-trading-chamber")
    spec = VaultSpec(CHAIN, POOL)
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase().write(path)
    pd.DataFrame({"chain": [CHAIN], "address": [POOL], "block_number": [40]}).to_parquet(tmp_path / migration.PRICE_FILE_NAME)
    monkeypatch.setattr(migration, "REVIEWED", {CHAIN: [(POOL, 10, 1_798_761_600, 1, 0, 20)]})
    monkeypatch.setattr(migration, "REVIEW_BLOCKS", {CHAIN: 50})
    web3 = SimpleNamespace(eth=SimpleNamespace(block_number=60))
    monkeypatch.setattr(migration, "read_json_rpc_url", Mock(return_value="https://rpc.example"))
    monkeypatch.setattr(migration, "create_multi_provider_web3", Mock(return_value=web3))
    monkeypatch.setattr(migration, "read_price_cursor", Mock(return_value=45))
    registry = Mock(return_value={POOL})
    monkeypatch.setattr(migration, "fetch_managed_pools", registry)
    scan = Mock(return_value={"Protocol": "Infinite Trading", "features": FEATURES, "NAV": Decimal(1200), "_share_token": {"address": POOL}})
    monkeypatch.setattr(migration, "create_vault_scan_record", scan)
    backfill = Mock(side_effect=[requests.ReadTimeout(), None])
    monkeypatch.setattr(migration, "run_price_backfill", backfill)
    with pytest.raises(requests.ReadTimeout):
        migration.migrate(MigrationContext(tmp_path, dry_run=False))
    assert scan.call_args.args[2] == migration.REVIEW_BLOCKS[CHAIN]
    saved = VaultDatabase.read(path)
    saved.rows[spec]["NAV"] = Decimal(1300)
    saved.write(path)
    scan.side_effect = AssertionError("A complete row cannot depend on a new NAV observation")
    retry = MigrationContext(tmp_path, dry_run=False)
    migration.migrate(retry)
    registry.assert_called_with(web3, CHAIN, web3.eth.block_number)
    backfill.assert_called_with(retry, [PriceBackfillTarget(CHAIN, POOL, 20, 40)])
    assert VaultDatabase.read(path).rows[spec]["NAV"] == Decimal(1300)
    assert retry.other_data["seeded_vaults"] == 0


def test_infinite_trading_historical_summary() -> None:
    """Decode Polygon HETHS before Chamber added entry fees to the summary."""
    # getFundSummary() on 0xe8f78aaa6ac51db0ea5fe64340cbe724c2fa0079 at block 38,245,227.
    raw = bytes.fromhex(
        "0000000000000000000000000000000000000000000000000000000000000020"
        "0000000000000000000000000000000000000000000000000000000000000180"
        "00000000000000000000000000000000000000000000001b1b1a214e96f18000"
        "00000000000000000000000000000000000000000000001b1166d63c32951386"
        "0000000000000000000000003cef74f9eda6cf5ae028499be4b8b50d1b7fc295"
        "00000000000000000000000000000000000000000000000000000000000001c0"
        "0000000000000000000000000000000000000000000000000000000063c85b25"
        "0000000000000000000000000000000000000000000000000000000000000001"
        "00000000000000000000000000000000000000000000000000000000000003e8"
        "00000000000000000000000000000000000000000000000000000000000000c8"
        "0000000000000000000000000000000000000000000000000000000000002710"
        "0000000000000000000000000000000000000000000000000000000000000005"
        "00000000000000000000000000000000000000000000000000000000000003e8"
        "0000000000000000000000000000000000000000000000000000000000000005"
        "4845544853000000000000000000000000000000000000000000000000000000"
        "000000000000000000000000000000000000000000000000000000000000000b"
        "457468657250696c6c6564000000000000000000000000000000000000000000"
    )
    assert decode_fund_totals(raw) == (500_015_000_000_000_000_000, 499_316_015_090_462_167_942)
    with pytest.raises(ValueError, match="Unrecognised"):
        decode_fund_totals(raw[:-32])


def test_infinite_trading_net_fees(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only cash-flow charges remain to be applied to Chamber share returns."""
    manager = Mock()
    manager.functions.getFee.return_value.call.return_value = (200, 15, 2, 3, 1_000)
    monkeypatch.setattr(InfiniteTradingVault, "_fetch_manager_contract", Mock(return_value=manager))
    vault = InfiniteTradingVault(Web3(), VaultSpec(CHAIN, POOL), features=FEATURES)
    fees = vault.get_fee_data(123)
    assert fees.fee_mode == get_vault_fee_mode("Infinite Trading", POOL) == VaultFeeMode.internalised_minting
    assert fees.performance == pytest.approx(0.20)
    assert fees.management == pytest.approx(0.015)
    net = fees.get_net_fees()
    assert net.performance == net.management == 0
    assert net.deposit == pytest.approx(0.002)
    assert net.withdraw == pytest.approx(0.003)

    manager.functions.getFee.return_value.call.side_effect = BadFunctionCallOutput()
    assert not vault.get_fee_data(124).can_calculate_investor_net_performance()


@pytest.mark.parametrize(("private", "permission"), [(False, "permissionless"), (True, "whitelisted"), (BadFunctionCallOutput(), "unknown")])
def test_infinite_trading_admission(monkeypatch: pytest.MonkeyPatch, private: bool | Exception, permission: str) -> None:  # noqa: FBT001 - Parametrised receiver policy.
    """Only the deployed receiver policy determines permission classification."""
    contract = Mock()
    if isinstance(private, Exception):
        contract.functions.privatePool.return_value.call.side_effect = private
    else:
        contract.functions.privatePool.return_value.call.return_value = private
    monkeypatch.setattr(InfiniteTradingVault, "vault_contract", PropertyMock(return_value=contract))
    vault = InfiniteTradingVault(Web3(), VaultSpec(CHAIN, POOL), features=FEATURES, default_block_identifier=123)
    assert fetch_deposit_permission(vault).value == permission
    contract.functions.privatePool.return_value.call.assert_called_once_with(block_identifier=123)


def test_infinite_trading_metadata_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Normalise matched HTML and retain it across a failed refresh or wrong-chain reply."""
    now = native_datetime_utc_fromtimestamp(1_798_761_600)
    monkeypatch.setattr(offchain_metadata, "native_datetime_utc_now", lambda: now)
    response = Mock()
    reply = {"address": POOL, "blockchainCode": "BASE", "poolDetails": "<h3><img src='data:image/png;base64,abc'></h3><h3>Strategy</h3><p>Provides liquidity for Bitcoin wrappers. The vault reinvests fees.</p><script>hidden</script><h4>Historical performance</h4><p><img src='chart'></p>"}
    response.json.return_value = {"data": {"fund": reply}}
    post = Mock(return_value=response)
    monkeypatch.setattr(requests, "post", post)
    expected = InfiniteTradingMetadata("#### Strategy\n\nProvides liquidity for Bitcoin wrappers. The vault reinvests fees.", "Provides liquidity for Bitcoin wrappers.")
    assert offchain_metadata.fetch_infinite_trading_metadata(CHAIN, POOL, cache_path=tmp_path) == expected
    assert offchain_metadata.fetch_infinite_trading_metadata(CHAIN, POOL, cache_path=tmp_path) == expected
    assert post.call_count == 1

    now += datetime.timedelta(days=2)
    reply["blockchainCode"] = "OPTIMISM"
    assert offchain_metadata.fetch_infinite_trading_metadata(CHAIN, POOL, cache_path=tmp_path) == expected
    post.side_effect = requests.Timeout()
    now += datetime.timedelta(hours=2)
    assert offchain_metadata.fetch_infinite_trading_metadata(CHAIN, POOL, cache_path=tmp_path) == expected


def test_infinite_trading_metadata_outage_retains_published_text() -> None:
    """A first cache miss cannot erase descriptions published by a prior scan."""
    spec = VaultSpec(CHAIN, POOL)
    previous = {"Protocol": "Infinite Trading", "Name": "Bitcoin Yield", "NAV": Decimal(1000), "Denomination": "USD", "features": FEATURES, "_description": "Provides liquidity for Bitcoin wrappers."}
    db = VaultDatabase(rows={spec: previous})
    refreshed = previous | {"NAV": Decimal(1100), "_description": None, "_infinite_trading_metadata_available": False}
    db.update_leads_and_rows(CHAIN, 40, {}, {spec: refreshed})
    assert db.rows[spec]["NAV"] == Decimal(1100)
    assert db.rows[spec]["_description"] == previous["_description"]

    observed_empty = refreshed | {"_infinite_trading_metadata_available": True}
    db.update_leads_and_rows(CHAIN, 50, {}, {spec: observed_empty})
    assert db.rows[spec]["_description"] is None


@pytest.mark.skipif(not JSON_RPC_BASE, reason="JSON_RPC_BASE required for the fixed Base fork")
@pytest.mark.xdist_group("fork:base:midnight")
def test_infinite_trading_scan_and_historical_valuation(anvil_fork_pool: AnvilForkPool, monkeypatch: pytest.MonkeyPatch) -> None:
    """Classify a real pool and carry source-block USD data through scan and export."""
    web3 = anvil_fork_pool.get_web3(JSON_RPC_BASE, BASE_MIDNIGHT_BLOCK)
    vault = create_vault_instance_autodetect(web3, POOL)
    assert isinstance(vault, InfiniteTradingVault)
    assert vault.is_valid()
    assert not vault.supports_generic_deposit_manager()
    assert vault.get_deposit_manager() is None
    assert vault.get_deposit_manager_capability() is None
    assert vault.denomination_token is None
    assert vault.get_strategy_tags() == {StrategyTag.btc_only, StrategyTag.amm, StrategyTag.liquidity_provider, StrategyTag.market_making_amm}
    unknown = InfiniteTradingVault(web3, VaultSpec(CHAIN, UNRELATED_POOL), features=FEATURES)
    assert unknown.get_strategy_tags() is None

    block = BASE_MIDNIGHT_BLOCK
    timestamp = native_datetime_utc_fromtimestamp(web3.eth.get_block(block)["timestamp"])
    reader = vault.get_historical_reader(stateful=True)
    calls = list(reader.construct_multicalls())
    results = [
        EncodedCallResult(
            call=call,
            success=True,
            result=bytes(web3.eth.call({"to": call.address, "data": call.data}, block_identifier=block)),
            block_identifier=block,
            timestamp=timestamp,
        )
        for call in calls
    ]
    failed = reader.process_result(block, timestamp, results[:1])
    assert failed.share_price is None
    assert failed.errors
    assert reader.reader_state.last_block is None
    observation = reader.process_result(block, timestamp, results)
    assert observation.share_price == Decimal("0.855988775017968741")
    assert observation.total_assets == Decimal("1697.856101856240237689")
    assert observation.total_supply == Decimal("1973.234002706038817638")
    assert reader.reader_state.last_block == block
    assert reader.reader_state.exchange_rate == 1

    description = InfiniteTradingMetadata("Provides liquidity for Bitcoin wrappers.\n\nThe vault reinvests fees.", "Provides liquidity for Bitcoin wrappers.")
    monkeypatch.setattr("eth_defi.erc_4626.vault_protocol.infinite_trading.vault.fetch_infinite_trading_metadata", lambda *_: description)
    detection = ERC4262VaultDetection(chain=CHAIN, address=POOL, features=FEATURES, first_seen_at_block=22_801_971, first_seen_at=native_datetime_utc_fromtimestamp(1_732_393_289), updated_at=timestamp, deposit_count=4, redeem_count=1)
    row = create_vault_scan_record(web3, detection, block, token_cache=None)
    assert row["NAV"] == observation.total_assets
    assert row["Denomination"] == "USD"
    assert row["_denomination_token"]["address"] is None
    assert row["_deposit_permission"] == "permissionless"
    assert row["_deposits_open"] is True
    assert row["_fees"].management == pytest.approx(0.01)
    assert row["_fees"].performance == 0.0
    assert "Aerodrome Slipstream" in row["_description"]
    assert row["_short_description"] == "Automated tBTC/cbBTC concentrated liquidity on Aerodrome Slipstream"
    assert unknown.description == description.description
    assert unknown.short_description == description.short_description

    prices = pd.read_parquet(Path(__file__).parents[2] / "research" / "chain-hemi-prices-1h.parquet")
    prices = prices.loc[prices["id"] == "43111-0x614eb485de3c6c49701b40806ac1b985ad6f0a2f"].copy()
    prices.index += pd.Timestamp(timestamp) - prices.index.max()
    prices["id"] = vault.get_spec().as_string_id()
    prices["chain"] = CHAIN
    prices["address"] = POOL
    monkeypatch.setattr(vault_metrics, "native_datetime_utc_now", lambda: timestamp)
    exported = export_lifetime_row(calculate_lifetime_metrics(prices, {vault.get_spec(): row}).iloc[0])
    assert exported["description"] == row["_description"]
    assert exported["short_description"] == row["_short_description"]
