"""Preservation and failure boundaries of the targeted FCS backfill."""

# Test fixtures use fixed event counts and explicit boolean modes.

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from web3 import Web3

from eth_defi.abi import get_topic_signature_from_event
from eth_defi.erc_4626.vault_protocol.frankencoin import backfill
from eth_defi.erc_4626.vault_protocol.frankencoin.constants import FRANKENCOIN_SHARES_ADDRESS, FRANKENCOIN_SHARES_DEPLOYMENT_BLOCK, FRANKENCOIN_SHARES_DEPLOYMENT_TIME
from eth_defi.erc_4626.vault_protocol.frankencoin.shares import FrankencoinSharesVault
from eth_defi.vault.flow_events import normalise_event_topic
from eth_defi.vault.vaultdb import VaultDatabase


@pytest.fixture
def vault() -> FrankencoinSharesVault:
    """Create an offline reviewed adapter for migration boundary tests.

    Its ABI binding needs no provider. Network reads are replaced only in
    tests of migration scope and publication ordering.

    :return: Ethereum FCS adapter.
    """
    return FrankencoinSharesVault(Web3(), backfill.FRANKENCOIN_SHARES_SPEC)


def test_fcs_seed_separates_wraps_from_zchf_flows(vault: FrankencoinSharesVault, monkeypatch: pytest.MonkeyPatch) -> None:
    """Count wrapping separately when seeding an absent FCS lead.

    Use verified ABI topics with controlled event observations to distinguish
    fresh ZCHF deposits from migrations of existing FPS capital.

    :param vault: Offline Ethereum FCS adapter.
    :param monkeypatch: Replacement for the Hypersync event fetcher.
    :return: ``None`` after checking discovery counts and scope.
    """
    events = vault.vault_contract.events
    topics = [normalise_event_topic(get_topic_signature_from_event(event)) for event in (events.Deposit, events.Withdraw, events.Wrapped, events.Unwrapped)]
    fetch = Mock(return_value=[SimpleNamespace(topics=[topics[index]]) for index in (0, 0, 1, 2, 2, 3)])
    monkeypatch.setattr(backfill, "fetch_vault_flow_logs_hypersync", fetch)
    db = VaultDatabase()
    result = backfill.fetch_frankencoin_shares_detection(vault, db, Mock(), FRANKENCOIN_SHARES_DEPLOYMENT_BLOCK + 200)
    assert (result.deposit_count, result.redeem_count, result.configuration_count) == (2, 1, 3)
    assert result.first_seen_at_block == FRANKENCOIN_SHARES_DEPLOYMENT_BLOCK
    assert result.first_seen_at == FRANKENCOIN_SHARES_DEPLOYMENT_TIME
    assert fetch.call_args.kwargs["vault_address"] == FRANKENCOIN_SHARES_ADDRESS
    assert fetch.call_args.kwargs["start_block"] == FRANKENCOIN_SHARES_DEPLOYMENT_BLOCK
    assert db.rows == db.leads == db.last_scanned_block == {}


@pytest.mark.parametrize("invalid_column", ["share_price", "total_assets", "total_supply"])
def test_fcs_prices_are_stateless_and_address_scoped(vault: FrankencoinSharesVault, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invalid_column: str) -> None:
    """Require dense timestamps and restrict price replacement to FCS.

    Check missing and incomplete file-backed caches before invoking the writer,
    and reject empty results without changing scheduled reader state.

    :param vault: Offline Ethereum FCS adapter.
    :param tmp_path: Isolated timestamp and staged-output directory.
    :param monkeypatch: Replacement for the common Parquet writer.
    :param invalid_column: Accounting field with a simulated failed RPC read.
    :return: ``None`` after checking cache and writer boundaries.
    """
    writer = Mock(return_value={"price_rows_written_by_vault": {FRANKENCOIN_SHARES_ADDRESS: 1}})
    monkeypatch.setattr(backfill, "scan_historical_prices_to_parquet", writer)
    kwargs = {"rpc_url": "https://example.invalid", "output_path": tmp_path / "staged.parquet", "token_cache": Mock(), "hypersync_client": Mock(), "timestamp_cache_path": tmp_path, "start_block": FRANKENCOIN_SHARES_DEPLOYMENT_BLOCK, "end_block": FRANKENCOIN_SHARES_DEPLOYMENT_BLOCK + 1000, "max_workers": 1}
    with pytest.raises(ValueError, match="dense Ethereum timestamp cache"):
        backfill.fetch_frankencoin_shares_prices(vault, **kwargs)
    writer.assert_not_called()
    cache_path = tmp_path / "1-timestamps.duckdb"
    connection = duckdb.connect(str(cache_path))
    try:
        connection.execute("CREATE TABLE block_timestamps AS SELECT range AS block_number, 1790583671 AS timestamp FROM range(?, ?)", [kwargs["start_block"], kwargs["end_block"]])
    finally:
        connection.close()
    with pytest.raises(ValueError, match="Prepopulate dense Ethereum timestamp coverage"):
        backfill.fetch_frankencoin_shares_prices(vault, **kwargs)
    writer.assert_not_called()
    connection = duckdb.connect(str(cache_path))
    try:
        connection.execute("INSERT INTO block_timestamps VALUES (?, 1790583671)", [kwargs["end_block"]])
    finally:
        connection.close()
    observation = {"chain": [1], "address": [FRANKENCOIN_SHARES_ADDRESS], "block_number": [kwargs["start_block"]], "share_price": [3.0], "total_assets": [0.0], "total_supply": [0.0]}
    pq.write_table(pa.table(observation), kwargs["output_path"])
    backfill.fetch_frankencoin_shares_prices(vault, **kwargs)
    assert writer.call_args.kwargs["vault_addresses"] == {FRANKENCOIN_SHARES_ADDRESS}
    assert writer.call_args.kwargs["vaults"] == [vault]
    assert writer.call_args.kwargs["reader_states"] is None
    assert writer.call_args.kwargs["require_multicall_result"] is True
    observation[invalid_column] = [float("nan")]
    pq.write_table(pa.table(observation), kwargs["output_path"])
    with pytest.raises(RuntimeError, match="failed accounting reads"):
        backfill.fetch_frankencoin_shares_prices(vault, **kwargs)
    writer.return_value = {"price_rows_written_by_vault": {}}
    with pytest.raises(RuntimeError, match="no valid prices"):
        backfill.fetch_frankencoin_shares_prices(vault, **kwargs)
