"""Offline coverage of real vault price-row freshness decisions."""

import datetime
import logging
import pickle
import runpy
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from eth_typing import HexAddress
from web3 import Web3

from eth_defi.compat import native_datetime_utc_fromtimestamp
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault import ERC4626Vault, VaultReaderState
from eth_defi.event_reader import multicall_batcher
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.hyperliquid.constants import HYPEREVM_MULTICALL_GREYLIST
from eth_defi.token import NATIVE_ASSET_ADDRESS, TokenDetails
from eth_defi.vault import historical
from eth_defi.vault.base import VaultHistoricalRead, VaultSpec
from eth_defi.vault.historical import VaultHistoricalReadMulticaller, scan_historical_prices_to_parquet
from eth_defi.vault.rpc_scan_state import fetch_reader_publication_progress
from eth_defi.vault.scan_all_chains import fetch_current_vault_tvl_usd


@dataclass(slots=True)
class DummyToken:
    """Supply one denomination symbol to the existing TVL converter."""

    symbol: str = "USDC"


@dataclass(slots=True)
class DummyVault:
    """Supply the identity and denomination used by a historical reader."""

    spec: VaultSpec
    denomination_token: DummyToken
    first_seen_at_block: int = 1
    preserve_unavailable_price_history: bool = False

    @property
    def address(self) -> str:
        """Return the scanner address."""
        return self.spec.vault_address

    @property
    def vault_address(self) -> str:
        """Return the scanner address."""
        return self.spec.vault_address

    @property
    def chain_id(self) -> int:
        """Return the scanner chain ID."""
        return self.spec.chain_id

    def get_spec(self) -> VaultSpec:
        """Return the identity used by persisted reader states."""
        return self.spec


class DummyReader:
    """Produce fixed genuine source observations without a network provider."""

    def __init__(self, vault: DummyVault, timestamps: list[datetime.datetime], *, contextual: bool = False) -> None:
        """Create a static or contextual reader with constant values.

        :param vault:
            Vault used for identity and USD conversion.
        :param timestamps:
            Real source observation times to offer the sparse filter.
        :param contextual:
            Select the contextual branch when true.
        """
        self.vault = vault
        self.address = vault.address
        self.timestamps = timestamps
        self.uses_contextual_history = contextual
        self.uses_share_price_equivalence = False
        self.write_all_samples = False
        self.first_block = None
        self.reader_state = None if contextual else VaultReaderState(vault)
        if self.reader_state is not None and timestamps:
            self.reader_state.peaked_at = timestamps[0]

    def make_read(self, block_number: int, timestamp: datetime.datetime) -> VaultHistoricalRead:
        """Create a valid constant-value row at the supplied source block.

        :param block_number:
            Actual sampled block number.
        :param timestamp:
            Actual block timestamp.
        :return:
            A genuine historical observation.
        """
        if self.reader_state is not None:
            result = SimpleNamespace(block_identifier=block_number, timestamp=timestamp)
            self.reader_state.on_called(result, total_assets=Decimal(2_000), share_price=Decimal(1))
        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=Decimal(1),
            total_assets=Decimal(2_000),
            total_supply=Decimal(2_000),
            performance_fee=None,
            management_fee=None,
            errors=None,
        )

    def process_result(self, block_number: int, timestamp: datetime.datetime, results: list[object]) -> VaultHistoricalRead:
        """Convert one fake static multicall to a genuine observation.

        :param block_number:
            Sampled block.
        :param timestamp:
            Sampled source timestamp.
        :param results:
            The fake multicall result list.
        :return:
            Constant-value historical row.
        """
        assert len(results) == 1
        return self.make_read(block_number, timestamp)

    def fetch_contextual_historical_reads(self, start_block: int, end_block: int, step: int):
        """Yield event-context observations over the requested range.

        :param start_block:
            Inclusive block boundary.
        :param end_block:
            Exclusive block boundary.
        :param step:
            Unused grid spacing.
        :return:
            Iterator of genuine contextual rows.
        """
        _ = step
        return (self.make_read(block, timestamp) for block, timestamp in enumerate(self.timestamps, start=1) if start_block <= block < end_block)


def make_offline_scan(monkeypatch: pytest.MonkeyPatch, reader: DummyReader) -> VaultHistoricalReadMulticaller:
    """Install a fixed reader and source results on the common scanner.

    :param monkeypatch:
        Pytest patcher for the external reader preparation.
    :param reader:
        Static or contextual dummy reader.
    :return:
        A scanner using no RPC or token-cache network reads.
    """
    scanner = VaultHistoricalReadMulticaller(web3factory=None, supported_quote_tokens=None, enforce_live_freshness=True, greylist=HYPEREVM_MULTICALL_GREYLIST)
    call = EncodedCall(func_name="price", address=reader.address, data=b"", extra_data={"vault": reader.address})
    monkeypatch.setattr(scanner, "prepare_readers", lambda *_, **__: {reader.address: reader})
    monkeypatch.setattr(scanner, "generate_vault_historical_calls", lambda *_: () if reader.uses_contextual_history else ((call, reader.reader_state),))
    return scanner


def test_low_activity_tvl_probe_uses_reader_conversion() -> None:
    """A low-deposit-count ETH vault can qualify at $1,500 converted TVL."""
    vault = SimpleNamespace(address="0x0000000000000000000000000000000000000005", denomination_token=DummyToken("ETH"), first_seen_at_block=1)
    vault.spec = VaultSpec(1, vault.address)
    vault.vault_address = vault.address

    def make_reader(*, stateful: bool) -> SimpleNamespace:
        """Supply the same conversion state as the live reader."""
        assert stateful
        return SimpleNamespace(reader_state=VaultReaderState(vault))

    vault.get_historical_reader = make_reader
    vault.fetch_nav = lambda: Decimal("0.5")

    assert fetch_current_vault_tvl_usd(vault) == (Decimal(1_500), False)

    vault.denomination_token = DummyToken("UNRECOGNISED")
    assert fetch_current_vault_tvl_usd(vault) == (None, True)


def test_real_consumer_updates_daily_reader_before_next_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Process a real daily reader state before selecting another sample block.

    Only provider execution and reader preparation are replaced. The production
    consumer must decode the observation and call on_called before resuming the
    production scheduler, including when it yields a row to its own caller.
    """
    origin = datetime.datetime(2026, 1, 1)
    timestamps = MagicMock()
    timestamps.get_last_block.return_value = 10
    timestamps.__getitem__.side_effect = lambda block: origin + datetime.timedelta(hours=block - 1)
    monkeypatch.setattr(multicall_batcher, "fetch_block_timestamps_multiprocess_auto_backend", lambda **kwargs: timestamps)
    monkeypatch.setattr(multicall_batcher, "Parallel", lambda **kwargs: lambda tasks: (function(*args, **options) for function, args, options in tasks))
    vault = DummyVault(VaultSpec(1, "0x0000000000000000000000000000000000000001"), DummyToken())
    reader = DummyReader(vault, [origin])
    reader.reader_state.peaked_at = None
    scanner = make_offline_scan(monkeypatch, reader)
    scanner.web3factory = lambda: None
    dispatched = []

    def execute(task: multicall_batcher.MulticallHistoricalTask) -> multicall_batcher.CombinedEncodedCallResult:
        """Supply encoded observations to the unchanged historical consumer."""
        dispatched.append(task.block_number)
        results = [EncodedCallResult(call, True, bytes(32), task.block_number, task.timestamp) for call in task.calls]
        return multicall_batcher.CombinedEncodedCallResult(task.block_number, task.timestamp, results)

    monkeypatch.setattr(multicall_batcher, "_execute_multicall_in_worker", execute)
    rows = list(scanner.read_historical([vault], 1, 10, 1, reader_func=multicall_batcher.read_multicall_historical_stateful))
    assert dispatched == [1]
    assert [row.block_number for row in rows] == [1]
    assert reader.reader_state.last_call_at == origin
    assert reader.reader_state.last_block == 1
    assert reader.reader_state.last_tvl == Decimal(2_000)


@pytest.mark.parametrize("write_all_samples", [False, True])
def test_weekly_static_reader_retains_unchanged_real_rows(monkeypatch: pytest.MonkeyPatch, write_all_samples: bool) -> None:
    """Keep weekly freshness rows, or all samples when requested by the adapter."""
    start = datetime.datetime.fromisoformat("2026-01-01T00:00:00")
    days = (0, 6, 7, 14)
    timestamps = [start + datetime.timedelta(days=day) for day in days]
    vault = DummyVault(VaultSpec(1, "0x0000000000000000000000000000000000000001"), DummyToken())
    reader = DummyReader(vault, timestamps)
    reader.write_all_samples = write_all_samples
    scanner = make_offline_scan(monkeypatch, reader)
    calls = [EncodedCall(func_name="price", address=vault.address, data=b"", extra_data={"vault": vault.address})]

    def fake_read_multicall(**_: object):
        """Yield one actual sampled block for each supplied timestamp."""
        for block, timestamp in enumerate(timestamps, start=1):
            result = SimpleNamespace(call=calls[0], block_identifier=block, timestamp=timestamp, unavailable_error=None)
            yield SimpleNamespace(block_number=block, timestamp=timestamp, results=[result])

    rows = list(scanner.read_historical([vault], 1, 5, 1, reader_func=fake_read_multicall))

    assert [row.timestamp for row in rows] == (timestamps if write_all_samples else [timestamps[0], timestamps[2], timestamps[3]])
    assert scanner.freshness_rows_written == (1 if write_all_samples else len(rows) - 1)


def test_contextual_reader_retains_unchanged_real_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Apply the seven-day fallback to contextual prices with meaningful TVL."""
    start = datetime.datetime.fromisoformat("2026-01-01T00:00:00")
    timestamps = [start + datetime.timedelta(days=day) for day in (0, 6, 7)]
    vault = DummyVault(VaultSpec(1, "0x0000000000000000000000000000000000000002"), DummyToken())
    reader = DummyReader(vault, timestamps, contextual=True)
    scanner = make_offline_scan(monkeypatch, reader)

    rows = list(scanner.read_historical([vault], 1, 4, 1))

    assert [row.timestamp for row in rows] == [timestamps[0], timestamps[2]]
    assert scanner.freshness_rows_written == 1


def test_live_parquet_scan_seeds_prior_timestamp_and_preserves_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An overlapping live rescan keeps older rows and seeds only prior time."""
    vault = DummyVault(VaultSpec(1, "0x0000000000000000000000000000000000000003"), DummyToken())
    start = datetime.datetime.fromisoformat("2026-01-01T00:00:00")
    seen_baselines: list[dict[str, datetime.datetime]] = []

    def fake_read_historical(self: VaultHistoricalReadMulticaller, vaults: list[DummyVault], start_block: int, end_block: int, **_: object):
        """Yield real-looking constant values while recording the prior row."""
        assert vaults == [vault]
        seen_baselines.append(dict(self.last_retained_at))
        reader = DummyReader(vault, [])
        self.readers = {vault.address: reader}
        for block in range(start_block, end_block):
            timestamp = start + datetime.timedelta(days=block - 1)
            row = reader.make_read(block, timestamp)
            self.last_retained_at[vault.address] = timestamp
            yield row

    monkeypatch.setattr(VaultHistoricalReadMulticaller, "read_historical", fake_read_historical)
    web3 = SimpleNamespace(
        eth=SimpleNamespace(chain_id=1, get_block=lambda block: {"timestamp": int((start + datetime.timedelta(days=block - 1)).replace(tzinfo=datetime.UTC).timestamp())}),
    )
    path = tmp_path / "prices.parquet"
    token_cache = SimpleNamespace(filename=tmp_path / "tokens.sqlite")
    kwargs = {
        "output_fname": path,
        "web3": web3,
        "web3factory": None,
        "vaults": [vault],
        "token_cache": token_cache,
        "step": 1,
        "reader_states": {},
        "enforce_live_freshness": True,
    }
    scan_historical_prices_to_parquet(**kwargs, start_block=1, end_block=3)
    scan_historical_prices_to_parquet(**kwargs, start_block=2, end_block=4)

    assert seen_baselines == [{}, {vault.address: start}]
    table = pq.read_table(path, columns=["block_number", "timestamp"])
    assert table["block_number"].to_pylist() == [1, 2, 3]
    assert table["timestamp"].to_pylist() == [start + datetime.timedelta(days=day) for day in range(3)]


def test_stateful_quiet_scan_preserves_last_retained_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Advancing from saved state never deletes an unread continuation block."""
    vault = DummyVault(VaultSpec(1, "0x0000000000000000000000000000000000000004"), DummyToken())
    start = datetime.datetime.fromisoformat("2026-01-01T00:00:00")

    def fake_read_historical(self: VaultHistoricalReadMulticaller, vaults: list[DummyVault], start_block: int, end_block: int, saved_states: dict | None = None, **_: object) -> Iterator[VaultHistoricalRead]:
        """Prepare available readers before streaming initial observations."""
        assert vaults == [vault]
        reader = DummyReader(vault, [])
        if saved_states and vault.spec in saved_states:
            reader.reader_state.load(saved_states[vault.spec])
        self.readers = {vault.address: reader}

        def observations() -> Iterator[VaultHistoricalRead]:
            """Yield the initial range and leave subsequent live intervals empty."""
            for block in range(start_block, min(end_block, 3)):
                timestamp = start + datetime.timedelta(days=block - 1)
                row = reader.make_read(block, timestamp)
                self.last_retained_at[vault.address] = timestamp
                yield row

        return observations()

    monkeypatch.setattr(VaultHistoricalReadMulticaller, "read_historical", fake_read_historical)
    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=1, get_block=lambda block: {"timestamp": int((start + datetime.timedelta(days=block - 1)).replace(tzinfo=datetime.UTC).timestamp())}))
    path = tmp_path / "prices.parquet"
    kwargs = {
        "output_fname": path,
        "web3": web3,
        "web3factory": None,
        "vaults": [vault],
        "token_cache": SimpleNamespace(filename=tmp_path / "tokens.sqlite"),
        "step": 1,
        "enforce_live_freshness": True,
    }
    first = scan_historical_prices_to_parquet(**kwargs, start_block=1, end_block=3, reader_states={})
    second = scan_historical_prices_to_parquet(**kwargs, end_block=3, reader_states=first["reader_states"])
    stale = scan_historical_prices_to_parquet(**kwargs, end_block=20, reader_states=first["reader_states"], expected_live_vaults={vault.address})

    assert second["start_block"] == first["end_block"]
    assert second["rows_deleted"] == 0
    assert stale["overdue_vaults"] == {vault.address: "no_valid_source_observation"}
    assert pq.read_table(path, columns=["block_number"])["block_number"].to_pylist() == [1, 2]

    # An operator's address-scoped repair must fail before the blacklist drops
    # its reader. Otherwise this unchanged input history could be deleted by
    # the replacement window despite no replacement observations being read.
    previous_bytes = path.read_bytes()
    monkeypatch.setattr("eth_defi.vault.historical.BROKEN_VAULT_CONTRACTS", {vault.address})
    with pytest.raises(ValueError, match="blacklisted; refusing bounded deletion"):
        scan_historical_prices_to_parquet(**kwargs, start_block=1, end_block=20, vault_addresses={vault.address})
    assert path.read_bytes() == previous_bytes

    # The same deletion hazard exists if a caller's activity or adapter filter
    # supplies no vault while retaining its requested address. Exercise the
    # direct writer boundary, as scan-prices.py bypasses the all-chain selector.
    monkeypatch.setattr("eth_defi.vault.historical.BROKEN_VAULT_CONTRACTS", set())
    with pytest.raises(ValueError, match="no supplied reader; refusing bounded deletion"):
        scan_historical_prices_to_parquet(**{**kwargs, "vaults": []}, start_block=1, end_block=20, vault_addresses={vault.address})
    assert path.read_bytes() == previous_bytes


def test_live_scan_preserves_and_audits_absent_reader_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """Publish two live scans with unavailable readers and overlapping saved rows."""
    horizon = datetime.datetime(2026, 12, 24)
    one_day = datetime.timedelta(days=1)
    active = DummyVault(VaultSpec(1, "0x" + "ab" * 20), DummyToken())
    absent = [f"0x{digit * 40}" for digit in "abcdef1"]
    recent, boundary, stale_nav, future_nav, missing_assets, invalid_price, future_sample = absent
    deferred = DummyVault(VaultSpec(1, recent), DummyToken())

    def saved_row(address: str, block: int, age: int, *, chain: int = 1, nav_age: int | None = None) -> dict:
        """Create a saved raw observation with independently dated NAV and write time."""
        vault = DummyVault(VaultSpec(chain, address.lower()), DummyToken())
        row = DummyReader(vault, [], contextual=True).make_read(block, horizon - age * one_day).export()
        row["address"] = address
        row["nav_timestamp"] = None if nav_age is None else horizon - nav_age * one_day
        row["written_at"] = horizon
        return row

    prior = [
        saved_row("0x" + recent[2:].upper(), 12, 9),
        saved_row(boundary, 10, 14),
        saved_row(stale_nav, 19, 1, nav_age=15),
        saved_row(stale_nav, 19, 1, chain=8453),
        saved_row(future_nav, 9, 15, nav_age=1),
        {**saved_row(missing_assets, 19, 1), "total_assets": None},
        {**saved_row(missing_assets, 20, 0), "total_assets": float("inf")},
        {**saved_row(invalid_price, 20, 0), "share_price": float("nan")},
        saved_row(future_sample, 22, -2, nav_age=0),
    ]
    path = tmp_path / "prices.parquet"
    journal = tmp_path / "publication.pickle"
    # A repair wrote one row for an active reader at each upcoming endpoint.
    # The live writer should replace these while retaining the absent keys.
    active_prior = [{**saved_row(active.address, block, 20 - block), "share_price": 2.0} for block in (20, 21)]
    pq.write_table(pa.Table.from_pylist(prior + active_prior, schema=VaultHistoricalRead.to_pyarrow_schema()), path)

    def prepare(_scanner: VaultHistoricalReadMulticaller, vaults: list[DummyVault], stateful: bool, saved_states: dict) -> dict[str, DummyReader]:
        """Load only the available reader's state before the replacement mask is built."""
        assert vaults == [active, deferred] and stateful
        reader = DummyReader(active, [])
        reader.reader_state.load(saved_states[active.spec])
        return {active.address: reader}

    def numbered(*, calls: dict[EncodedCall, VaultReaderState], end_block: int, **_: object) -> tuple[multicall_batcher.CombinedEncodedCallResult]:
        """Serve the active vault's encoded observation at the scan horizon."""
        (call,) = calls
        block = end_block - 1
        timestamp = horizon + (block - 20) * one_day
        result = EncodedCallResult(call, True, bytes(32), block, timestamp)
        return (multicall_batcher.CombinedEncodedCallResult(block, timestamp, [result]),)

    monkeypatch.setattr(VaultHistoricalReadMulticaller, "prepare_readers", prepare)
    monkeypatch.setattr(DummyReader, "construct_multicalls", lambda reader: [EncodedCall("price", reader.address, b"", extra_data={"vault": reader.address})], raising=False)
    monkeypatch.setattr(historical, "read_multicall_historical_stateful", numbered)
    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=1, get_block=lambda block: {"timestamp": int((horizon + (block - 20) * one_day).replace(tzinfo=datetime.UTC).timestamp())}))
    options = dict(
        output_fname=path,
        web3=web3,
        web3factory=None,
        vaults=[active, deferred],
        token_cache=SimpleNamespace(filename=tmp_path / "tokens.sqlite"),
        step=1,
        enforce_live_freshness=True,
        expected_live_vaults={"0x" + address[2:].upper() for address in absent},
        reader_state_journal_path=journal,
    )
    absent_state = {"last_block": 8, "last_call_at": horizon - 9 * one_day}
    states = {active.spec: {"last_block": 10}, deferred.spec: absent_state.copy()}

    with caplog.at_level(logging.INFO, logger=historical.__name__):
        first = scan_historical_prices_to_parquet(**options, end_block=21, reader_states=states)
    assert "missing_readers=7, fresh_without_reader=2, overdue_without_reader=5" in caplog.text
    assert first["start_block"] == 11
    assert first["audit_error"] is None
    assert first["freshness_eligible_vaults"] == 8
    overdue = dict.fromkeys(absent[2:], "reader_unavailable")
    assert first["overdue_vaults"] == overdue
    assert any(recent in message and "has no historical reader" in message for message in caplog.messages)
    assert first["replaced_vault_addresses"] == {active.address}
    assert fetch_reader_publication_progress(journal, path)[deferred.spec] == absent_state

    # The scheduler restricts replacement to the supplied vaults, even when
    # other previously qualified vaults still need a freshness decision.
    second = scan_historical_prices_to_parquet(**options, end_block=22, reader_states=first["reader_states"], vault_addresses={active.address, deferred.address})
    assert second["start_block"] == 21
    assert second["audit_error"] is None
    assert second["overdue_vaults"] == overdue | {boundary: "reader_unavailable"}
    assert second["rows_deleted"] == 1
    assert second["reader_states"][active.spec]["last_block"] == 21
    assert second["reader_states"][deferred.spec] == absent_state
    assert fetch_reader_publication_progress(journal, path) == second["reader_states"]

    rows = pq.read_table(path).to_pandas()
    untouched = rows[rows.address != active.address].reset_index(drop=True)
    original = pa.Table.from_pylist(prior, schema=VaultHistoricalRead.to_pyarrow_schema()).to_pandas()
    assert untouched.equals(original)
    active_rows = rows[rows.address == active.address].sort_values("block_number")
    assert active_rows.block_number.tolist() == [20, 21]
    assert active_rows.share_price.tolist() == pytest.approx([1.0, 1.0])


def test_audit_failure_keeps_published_prices_and_continuation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A deterministic final audit failure cannot replay committed samples.

    Save source rows and progress despite an audit-only exception, then resume
    from the returned state and retain every previously published row.
    """
    vault = DummyVault(VaultSpec(1, "0x0000000000000000000000000000000000000005"), DummyToken())
    start = datetime.datetime(2026, 1, 1)

    def fake_read(self: VaultHistoricalReadMulticaller, vaults: list[DummyVault], start_block: int, end_block: int, **_: object):
        reader = DummyReader(vault, [])
        self.readers = {vault.address: reader}
        for block in range(start_block, end_block):
            timestamp = start + datetime.timedelta(days=block - 1)
            self.last_retained_at[vault.address] = timestamp
            yield reader.make_read(block, timestamp)

    def failed_audit(_state: VaultReaderState) -> bool:
        raise AttributeError("injected final audit failure")

    monkeypatch.setattr(VaultHistoricalReadMulticaller, "read_historical", fake_read)
    monkeypatch.setattr(VaultReaderState, "freshness_qualified", property(failed_audit))
    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=1, get_block=lambda block: {"timestamp": int((start + datetime.timedelta(days=block - 1)).replace(tzinfo=datetime.UTC).timestamp())}))
    path = tmp_path / "prices.parquet"
    kwargs = dict(output_fname=path, web3=web3, web3factory=None, vaults=[vault], token_cache=SimpleNamespace(filename=tmp_path / "tokens.sqlite"), step=1, enforce_live_freshness=True)
    first = scan_historical_prices_to_parquet(**kwargs, start_block=1, end_block=3, reader_states={})
    assert first["audit_error"] == "AttributeError: injected final audit failure"
    assert first["reader_states"][vault.spec]["last_block"] == 2
    # A routine end block held back from the chain head can fall behind the
    # saved cursor. Scan an empty range instead of failing on a reversed one.
    # Pass a copy: this fake replaces read_historical, so its readers are not
    # restored from the saved states as production readers are.
    behind = scan_historical_prices_to_parquet(**kwargs, end_block=2, reader_states=dict(first["reader_states"]))
    assert (behind["start_block"], behind["end_block"], behind["rows_written"], behind["rows_deleted"]) == (3, 3, 0, 0)
    assert pq.read_table(path, columns=["block_number"])["block_number"].to_pylist() == [1, 2]
    second = scan_historical_prices_to_parquet(**kwargs, end_block=4, reader_states=first["reader_states"])
    assert second["start_block"] == 3
    assert pq.read_table(path, columns=["block_number"])["block_number"].to_pylist() == [1, 2, 3]


def test_exhausted_multicall_keeps_published_rows_and_reader_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A later failed batch must discard even a fully written temporary chunk."""
    vault = DummyVault(VaultSpec(1, "0x0000000000000000000000000000000000000005"), DummyToken())
    start = datetime.datetime.fromisoformat("2026-01-01T00:00:00")
    prices = tmp_path / "prices.parquet"
    receipt = tmp_path / "publication.pickle"
    fail_at = None

    def read_blocks(self: VaultHistoricalReadMulticaller, start_block: int, end_block: int, **_: object) -> Iterator[VaultHistoricalRead]:
        """Simulate the historical consumer boundary after physical retries."""
        reader = DummyReader(vault, [])
        self.readers = {vault.address: reader}
        for block in range(start_block, end_block):
            if block == fail_at:
                message = "Multicall physical-batch retries exhausted"
                raise multicall_batcher.MulticallRetryExhausted(message)
            yield reader.make_read(block, start + datetime.timedelta(hours=block))

    monkeypatch.setattr(VaultHistoricalReadMulticaller, "read_historical", read_blocks)
    options = {
        "output_fname": prices,
        "web3": SimpleNamespace(eth=SimpleNamespace(chain_id=1)),
        "web3factory": None,
        "vaults": [vault],
        "token_cache": SimpleNamespace(filename=tmp_path / "tokens.sqlite"),
        "step": 1,
        "chunk_size": 1,
        "reader_state_journal_path": receipt,
    }
    first = scan_historical_prices_to_parquet(**options, start_block=1, end_block=3, reader_states={})
    states = first["reader_states"]
    saved = prices.read_bytes(), receipt.read_bytes()
    fail_at = 4
    with pytest.raises(multicall_batcher.MulticallRetryExhausted):
        scan_historical_prices_to_parquet(**options, end_block=5, reader_states=states)
    assert (prices.read_bytes(), receipt.read_bytes()) == saved
    assert states[vault.spec]["last_block"] == first["end_block"] - 1

    fail_at = None
    resumed = scan_historical_prices_to_parquet(**options, end_block=5, reader_states=states)
    assert (resumed["start_block"], resumed["reader_states"][vault.spec]["last_block"]) == (3, 4)
    assert pq.read_table(prices, columns=["block_number"])["block_number"].to_pylist() == [1, 2, 3, 4]


@pytest.mark.parametrize("chain_id,entrypoint", [(1, "library"), (999, "library"), (999, "standalone")])
@pytest.mark.parametrize("adapter_policy", [False, True])
def test_greylisted_failed_rescan_preserves_saved_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chain_id: int, entrypoint: str, adapter_policy: bool) -> None:
    """An injected policy retains unavailable rows independently of the chain.

    A file-backed production-schema Parquet exercises the actual atomic writer.
    The second scan has one replacement, one missing block, and one partial
    observation. Only the replacement may retire its saved source row, while
    ordinary vault rows still follow the existing range replacement rules.
    """
    # Exercise an archive-readable target with a batching restriction. HYPED
    # now uses the current-state pass and cannot supply replacement archive rows.
    grey_address = "0x00000000000000000000000000000000000000ab"
    grey = DummyVault(VaultSpec(chain_id, grey_address), DummyToken(), preserve_unavailable_price_history=adapter_policy)
    normal = DummyVault(VaultSpec(chain_id, "0x0000000000000000000000000000000000000001"), DummyToken())
    start = datetime.datetime(2026, 10, 3)
    rescan = False

    def observations(self: VaultHistoricalReadMulticaller, vaults: list, start_block: int, end_block: int, **_: object):
        """Exercise successful, unsampled and partially unavailable source keys."""
        self.readers = {}
        for vault in vaults:
            reader = DummyReader(vault, [], contextual=True)
            for block in range(start_block, end_block):
                if rescan and vault is grey and block == 2:
                    continue
                row = reader.make_read(block, start + datetime.timedelta(hours=block))
                row.total_assets = Decimal(3_000 if rescan else 2_000)
                if rescan and vault is grey and block == 1 and not adapter_policy:
                    # Ordinary greylisting permits optional capacity errors
                    # when all required valuation fields are still valid.
                    row.errors = ["Optional capacity probe reverted"]
                if rescan and vault is grey and block == 3:
                    row.share_price = None
                    if adapter_policy:
                        row.errors = ["Inconsistent published accounting"]
                yield row

    monkeypatch.setattr(VaultHistoricalReadMulticaller, "read_historical", observations)
    path = tmp_path / "prices.parquet"
    kwargs = dict(output_fname=path, web3=SimpleNamespace(eth=SimpleNamespace(chain_id=chain_id)), web3factory=None, vaults=[grey, normal], greylist=frozenset() if adapter_policy else frozenset({grey.address}), token_cache=SimpleNamespace(filename=tmp_path / "tokens.sqlite"), start_block=1, end_block=4, step=1)
    if entrypoint == "standalone":
        # Run the real legacy CLI boundary against the actual atomic writer. Only
        # discovery/connection preparation is replaced, so dropping policy from
        # the CLI would delete these saved unavailable keys and fail below.
        monkeypatch.setenv("JSON_RPC_URL", "https://recorded.invalid")
        monkeypatch.setenv("START_BLOCK", "1")
        monkeypatch.setenv("END_BLOCK", "4")
        monkeypatch.setenv("READER_STATE_DATABASE", str(tmp_path / "reader-state.pickle"))
        monkeypatch.setenv("UNCLEANED_PRICE_DATABASE", str(path))
        monkeypatch.delenv("VAULT_ID", raising=False)
        monkeypatch.setenv("PROFILE", "false")
        run_scan = runpy.run_path(str(Path(__file__).parents[2] / "scripts/erc-4626/scan-prices.py"))["_run_scan"]
        namespace = run_scan.__globals__
        monkeypatch.setitem(namespace, "HYPEREVM_MULTICALL_GREYLIST", kwargs["greylist"])
        metadata_path = tmp_path / "metadata.pickle"
        metadata = SimpleNamespace(rows={vault.get_spec(): {"_detection_data": SimpleNamespace(chain=chain_id, address=vault.address, features=set(), first_seen_at_block=1)} for vault in [grey, normal]})
        metadata_path.write_bytes(pickle.dumps(metadata))
        cache = MagicMock(filename=tmp_path / "tokens.sqlite")
        cache.get_file_size.return_value = 0
        monkeypatch.setitem(namespace, "DEFAULT_VAULT_DATABASE", metadata_path)
        monkeypatch.setitem(namespace, "TokenDiskCache", lambda: cache)
        monkeypatch.setitem(namespace, "create_multi_provider_web3", lambda *_, **__: kwargs["web3"])
        monkeypatch.setitem(namespace, "MultiProviderWeb3Factory", lambda *_, **__: None)
        monkeypatch.setitem(namespace, "get_provider_name", lambda _: "recorded.invalid")
        kwargs["web3"].provider = object()
        monkeypatch.setitem(namespace, "setup_console_logging", lambda **_: None)
        monkeypatch.setitem(namespace, "configure_hypersync_from_env", lambda _: SimpleNamespace(scan_backend="recorded", hypersync_url="recorded.invalid", hypersync_client=None))
        monkeypatch.setitem(namespace, "passes_price_scan_activity_filter", lambda *_: True)
        monkeypatch.setitem(namespace, "create_vault_instance", lambda _web3, address, *_args, **_kwargs: next(vault for vault in [grey, normal] if vault.address == address))
        reports = []

        def publish(**arguments: object) -> dict:
            """Keep CLI policy while fixing the tiny fixture's sampling grid."""
            assert arguments["greylist"] == kwargs["greylist"]
            result = scan_historical_prices_to_parquet(**arguments, step=1)
            reports.append(result)
            return result

        monkeypatch.setitem(namespace, "scan_historical_prices_to_parquet", publish)

        def scan() -> dict:
            """Exercise the standalone application boundary and its real writer."""
            run_scan(SimpleNamespace(), {})
            return reports[-1]
    else:

        def scan() -> dict:
            """Exercise caller-supplied policy independently of chain selection."""
            return scan_historical_prices_to_parquet(**kwargs)

    scan()
    table = pq.read_table(path)
    original = table.to_pandas()
    legacy_address = "0x" + grey_address[2:].upper()
    table = table.set_column(table.schema.get_field_index("address"), "address", pa.array([legacy_address if address == grey_address else address for address in original.address]))
    pq.write_table(table, path)
    rescan = True
    report = scan()
    updated = pq.read_table(path).to_pandas().sort_values("block_number")
    assert len(updated) == 6
    assert not updated.assign(address=updated.address.str.lower()).duplicated(["chain", "address", "block_number"]).any()
    grey_rows = updated[updated.address.str.lower() == grey_address]
    assert list(grey_rows.address) == [grey_address, legacy_address, legacy_address]
    assert list(grey_rows.total_assets) == [3_000, 2_000, 2_000]
    assert list(updated[updated.address == normal.address].total_assets) == [3_000] * 3
    retained = grey_rows[grey_rows.block_number.isin([2, 3])]
    old = original[(original.address == grey_address) & original.block_number.isin([2, 3])]
    assert list(retained.timestamp) == list(old.timestamp)
    assert list(retained.written_at) == list(old.written_at)
    assert report["rows_deleted"] == 4


def test_hypercore_unavailable_subcall_does_not_decode_or_advance_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """One missing method invalidates the whole vault observation before decoding."""
    address = "0x4d0ff6a0dd9f7316b674fb37993a3ce28bea340e"
    timestamp = datetime.datetime(2026, 10, 3)
    vault = DummyVault(VaultSpec(999, address), DummyToken())
    reader = DummyReader(vault, [timestamp])
    scanner = make_offline_scan(monkeypatch, reader)
    inputs = [EncodedCall("price", address, b"", extra_data={"vault": address}), EncodedCall("assets", address, b"", extra_data={"vault": address})]

    def unavailable(**_: object):
        """Serve one method but report provider unavailability for the other."""
        results = [EncodedCallResult(inputs[0], True, bytes(32), 1, timestamp), EncodedCallResult(inputs[1], False, b"", 1, timestamp, unavailable_error="gas accounting unavailable")]
        yield SimpleNamespace(block_number=1, timestamp=timestamp, results=results)

    before = reader.reader_state.last_block
    assert list(scanner.read_historical([vault], 1, 2, 1, reader_func=unavailable)) == []
    assert reader.reader_state.last_block == before
    assert reader.reader_state.last_rpc_error == "gas accounting unavailable"
    assert scanner.latest_observed_at == {}


@pytest.mark.parametrize("selector", ["01e1d114", "07a2d13a", "18160ddd"])
def test_hypercore_required_revert_does_not_claim_freshness(monkeypatch: pytest.MonkeyPatch, selector: str) -> None:
    """Required valuation fields differ from optional reverted capacity probes."""
    address = "0x4d0ff6a0dd9f7316b674fb37993a3ce28bea340e"
    timestamp = datetime.datetime(2026, 10, 3)
    vault = DummyVault(VaultSpec(999, address), DummyToken())
    reader = DummyReader(vault, [timestamp])
    scanner = make_offline_scan(monkeypatch, reader)
    call = EncodedCall("required", address, bytes.fromhex(selector), extra_data={"vault": address})

    def source(**_: object):
        """Serve a Solidity revert, with no transport unavailable marker."""
        result = EncodedCallResult(call, False, b"revert", 1, timestamp)
        yield SimpleNamespace(block_number=1, timestamp=timestamp, results=[result])

    before = reader.reader_state.last_block
    assert list(scanner.read_historical([vault], 1, 2, 1, reader_func=source)) == []
    assert reader.reader_state.last_block == before
    assert scanner.latest_observed_at == {}
    assert reader.reader_state.last_rpc_error == "greylisted vault observation unavailable"


def test_greylisted_helper_cannot_discard_unlisted_vault_history(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject a deferred helper result unless the writer can preserve its vault key."""
    address = "0x0000000000000000000000000000000000000001"
    timestamp = datetime.datetime(2026, 10, 3)
    vault = DummyVault(VaultSpec(999, address), DummyToken())
    reader = DummyReader(vault, [timestamp])
    scanner = make_offline_scan(monkeypatch, reader)
    call = EncodedCall("helper", "0x4d0ff6a0dd9f7316b674fb37993a3ce28bea340e", b"", extra_data={"vault": address})

    def source(**_: object):
        """Route an isolated helper's failed transport to an ordinary vault."""
        result = EncodedCallResult(call, False, b"", 1, timestamp, unavailable_error="gas accounting unavailable")
        yield SimpleNamespace(block_number=1, timestamp=timestamp, results=[result])

    with pytest.raises(AssertionError, match="aborting to preserve its saved rows"):
        list(scanner.read_historical([vault], 1, 2, 1, reader_func=source))


@pytest.mark.parametrize("partial", [False, True], ids=["optional-revert", "partial-valuation"])
def test_hypercore_optional_revert_and_partial_freshness(monkeypatch: pytest.MonkeyPatch, partial: bool) -> None:
    """Optional reverts retain valid NAV; incomplete decoded NAV never claims freshness."""
    address = "0x4d0ff6a0dd9f7316b674fb37993a3ce28bea340e"
    timestamp = datetime.datetime(2026, 10, 3)
    vault = DummyVault(VaultSpec(999, address), DummyToken())
    reader = DummyReader(vault, [timestamp])
    scanner = make_offline_scan(monkeypatch, reader)
    inputs = [EncodedCall("convertToAssets", address, bytes.fromhex("07a2d13a"), extra_data={"vault": address}), EncodedCall("maxDeposit", address, bytes.fromhex("402d267d"), extra_data={"vault": address})]

    def source(**_: object):
        """Serve valuation but revert the optional maxDeposit method."""
        results = [EncodedCallResult(inputs[0], True, bytes(32), 1, timestamp), EncodedCallResult(inputs[1], False, b"revert", 1, timestamp)]
        yield SimpleNamespace(block_number=1, timestamp=timestamp, results=results)

    def decode(_block: int, _timestamp: datetime.datetime, _results: list) -> VaultHistoricalRead:
        """Model normal decoding and partial TVL discovered after state update."""
        reader.reader_state.on_called(SimpleNamespace(timestamp=_timestamp, block_identifier=_block), Decimal(2_000), Decimal(1))
        row = reader.make_read(_block, _timestamp)
        if partial:
            row.total_assets = None
        return row

    monkeypatch.setattr(reader, "process_result", decode)
    before = reader.reader_state.last_block
    rows = list(scanner.read_historical([vault], 1, 2, 1, reader_func=source))
    if partial:
        assert rows == []
        assert scanner.last_retained_at == {}
        assert scanner.latest_observed_at == {}
        assert reader.reader_state.last_block == before
        assert reader.reader_state.write_done == 0
    else:
        assert len(rows) == 1
        assert scanner.last_retained_at[address] == timestamp


@pytest.mark.parametrize(
    ("address", "features"),
    [
        ("0x" + "34" * 20, {ERC4626Feature.pear_like}),  # future factory deployment
        ("0x4d0ff6a0dd9f7316b674fb37993a3ce28bea340e", {ERC4626Feature.hyperdrive_hl_like}),  # HYPED only
    ],
)
def test_hyperevm_latest_and_numbered_prices_share_the_writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, address: HexAddress, features: set[ERC4626Feature]) -> None:
    """Keep the latest observation independent of the archive cursor and protect it during replay.

    Exercise the ordinary ERC-4626 call builder, decoder, adaptive state and
    Parquet writer. Only token warmup and the two RPC transports are substituted.
    """
    offline = Web3()
    live = ERC4626Vault(offline, VaultSpec(999, address), features=features)
    ordinary = ERC4626Vault(offline, VaultSpec(999, "0x" + "12" * 20), features={ERC4626Feature.hyperdrive_hl_like})
    for vault in (live, ordinary):
        vault.first_seen_at_block = 10
        token = TokenDetails(vault.vault_contract, symbol="USDC", decimals=6)
        vault.__dict__.update(share_token=token, denomination_token=token)

    def prepare(_scanner: VaultHistoricalReadMulticaller, vaults: list[ERC4626Vault], stateful: bool, saved_states: dict | None) -> dict:
        """Use the real readers and restore the supplied state without network warmup."""
        readers = {}
        for vault in vaults:
            reader = vault.get_historical_reader(stateful)
            if saved_states and vault.get_spec() in saved_states:
                reader.reader_state.load(saved_states[vault.get_spec()])
            readers[vault.address] = reader
        return readers

    def numbered(calls: dict[EncodedCall, object], start_block: int, **_kwargs: object) -> tuple:
        """Check that only the ordinary vault owns the historical cursor."""
        assert start_block == 91
        assert {call.address for call in calls} == {ordinary.address}
        return ()

    monkeypatch.setattr(VaultHistoricalReadMulticaller, "prepare_readers", prepare)
    monkeypatch.setattr(historical, "read_multicall_historical_stateful", numbered)
    multicall = Mock()
    monkeypatch.setattr(historical, "get_multicall_contract", lambda _web3: multicall)
    request = multicall.functions.tryBlockAndAggregate.return_value.call
    epoch = 1760000000
    outputs = [(True, value.to_bytes(32)) for value in (epoch, 12_500_000_000, 10_000_000_000, 1_250_000, 0)]
    request.return_value = (110, bytes(32), outputs)
    path = tmp_path / "prices.parquet"
    options = dict(output_fname=path, web3=SimpleNamespace(eth=SimpleNamespace(chain_id=999)), web3factory=None, token_cache=SimpleNamespace(filename=tmp_path / "tokens"), max_workers=1, step=1)
    states = {ordinary.get_spec(): {"last_block": 90}}
    scan = scan_historical_prices_to_parquet(**options, vaults=[live, ordinary], end_block=100, reader_states=states, include_latest=True)
    request.assert_called_once_with(block_identifier="latest")
    (row,) = pq.read_table(path).to_pylist()
    assert (row["block_number"], row["timestamp"]) == (110, native_datetime_utc_fromtimestamp(epoch))
    assert row["vault_poll_frequency"] == "latest"
    assert (row["share_price"], row["total_assets"], row["total_supply"]) == (1.25, 12_500, 10_000)
    states = scan["reader_states"]
    assert states[live.get_spec()]["last_block"] == 110
    assert states[ordinary.get_spec()]["last_block"] == 90

    # A missing cursor must not duplicate a committed block. A new head just
    # one second later is a new observation, even inside the archive cadence.
    scan = scan_historical_prices_to_parquet(**options, vaults=[live], end_block=115, include_latest=True)
    assert scan["rows_written"] == 0
    request.return_value = (111, bytes(32), [(True, (epoch + 1).to_bytes(32)), *outputs[1:]])
    scan = scan_historical_prices_to_parquet(**options, vaults=[live, ordinary], end_block=105, reader_states=states, include_latest=True)
    assert scan["rows_written"] == 1
    assert scan["reader_states"][live.get_spec()]["last_block"] == 111
    request.return_value = (120, bytes(32), [(True, (epoch + 7200).to_bytes(32)), (False, b""), *outputs[2:]])
    scan = scan_historical_prices_to_parquet(**options, vaults=[live, ordinary], end_block=116, reader_states=states, include_latest=True)
    assert scan["rows_written"] == 0
    assert scan["reader_states"][live.get_spec()]["last_block"] == 111

    assert scan["reader_states"][live.get_spec()]["rpc_error_count"] == 1
    request.return_value = (121, bytes(32), [(False, b""), *outputs[1:]])
    scan = scan_historical_prices_to_parquet(**options, vaults=[live, ordinary], end_block=117, reader_states=states, include_latest=True)
    assert scan["rows_written"] == 0
    assert scan["reader_states"][live.get_spec()]["last_block"] == 111
    assert "timestamp" in scan["reader_states"][live.get_spec()]["last_rpc_error"]

    # A bounded replay covers the observed block. It cannot recreate the snapshot.
    request.reset_mock()
    scan_historical_prices_to_parquet(**options, vaults=[live], start_block=10, end_block=150)
    # A chain-wide replay may omit the live adapter entirely. New factory
    # deployments are then protected by the saved row's provenance marker.
    scan_historical_prices_to_parquet(**options, vaults=[ordinary], start_block=91, end_block=150, reader_states=states)
    request.assert_not_called()
    assert pq.read_table(path).select(["block_number", "share_price"]).to_pylist() == [{"block_number": 110, "share_price": 1.25}, {"block_number": 111, "share_price": 1.25}]


def test_native_hype_vault_values_override_legacy_zero_decimals(monkeypatch: pytest.MonkeyPatch) -> None:
    """Value native HYPE in wei even when a restored ERC-20 cache has recorded zero decimals."""
    web3 = Web3()
    asset = Web3.to_checksum_address(NATIVE_ASSET_ADDRESS)
    cache = {TokenDetails.generate_cache_key(999, asset): {"decimals": 0, "symbol": None}}
    vault = ERC4626Vault(web3, VaultSpec(999, "0x4d0ff6a0dd9f7316b674fb37993a3ce28bea340e"), token_cache=cache, default_block_identifier="latest")
    monkeypatch.setattr(vault, "fetch_denomination_token_address", lambda: asset)
    denomination = vault.denomination_token
    assert denomination.address == asset
    assert denomination.symbol == "HYPE"
    assert denomination.convert_to_decimals(1_029_250_700_170_993_035) == Decimal("1.029250700170993035")


def test_cached_nav_polling_does_not_refresh_valuation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the real NAV time when unchanged cached storage is polled again.

    A new publication at unchanged price must still survive sparse retention,
    while reading the same publication two weeks later cannot create freshness.

    :param monkeypatch: Replace only provider execution and reader construction.
    """
    origin = datetime.datetime(2026, 1, 1)
    times = [origin + datetime.timedelta(days=day) for day in (0, 8, 16, 17)]
    vault = DummyVault(VaultSpec(999, "0x0000000000000000000000000000000000000009"), DummyToken())
    reader = DummyReader(vault, times)
    original = reader.make_read

    def make_read(block_number: int, timestamp: datetime.datetime) -> VaultHistoricalRead:
        """Attach an old publication until the last observed block.

        :param block_number: Actual read block.
        :param timestamp: Actual chain read timestamp.
        :return: Observation with independently dated NAV.
        """
        row = original(block_number, timestamp)
        row.nav_timestamp = origin if block_number < 4 else timestamp
        return row

    monkeypatch.setattr(reader, "make_read", make_read)
    scanner = make_offline_scan(monkeypatch, reader)
    call = EncodedCall(func_name="price", address=vault.address, data=b"", extra_data={"vault": vault.address})

    def read_multicall(**_: object):
        """Emit four real storage observations without calling a provider."""
        for block, timestamp in enumerate(times, start=1):
            result = SimpleNamespace(call=call, block_identifier=block, timestamp=timestamp, unavailable_error=None)
            yield SimpleNamespace(block_number=block, timestamp=timestamp, results=[result])

    rows = list(scanner.read_historical([vault], 1, 5, 1, reader_func=read_multicall))
    assert [row.block_number for row in rows] == [1, 4]
    assert rows[0].nav_timestamp == origin
    assert rows[1].nav_timestamp == times[-1]
    assert scanner.freshness_rows_written == 0
    assert scanner.last_retained_at[vault.address] == times[-1]


@pytest.mark.parametrize("include_end, end_block, expected", [(True, 11, [2, 7, 10]), (True, 13, [2, 7, 12]), (False, 11, [2, 7])])
def test_published_nav_reader_retains_final_partial_interval(monkeypatch: pytest.MonkeyPatch, include_end: bool, end_block: int, expected: list[int]) -> None:
    """Retain first publication after the hourly grid without changing other readers.

    The extra read uses the same multicall/timestamp path at the real endpoint.
    An endpoint already on the grid is never repeated.

    :param monkeypatch: Replace only provider execution and reader preparation.
    :param include_end: Reader's explicit endpoint policy.
    :param end_block: Exclusive historical range boundary.
    :param expected: Actual source blocks dispatched.
    :return: None after checking block coverage and priced observation.
    """
    vault = DummyVault(VaultSpec(999, "0x" + "66" * 20), DummyToken())
    reader = DummyReader(vault, [])
    reader.reader_state = None
    reader.include_historical_end_sample = include_end
    scanner = make_offline_scan(monkeypatch, reader)
    dispatched = []
    origin = datetime.datetime(2026, 11, 14)

    def source(*, calls: list[EncodedCall], start_block: int, end_block: int, step: int, **kwargs: object) -> Iterator[SimpleNamespace]:
        """Execute the requested source grid with its genuine block identity."""
        for block in range(start_block, end_block, step):
            dispatched.append(block)
            timestamp = origin + datetime.timedelta(seconds=block)
            yield SimpleNamespace(block_number=block, timestamp=timestamp, results=[EncodedCallResult(call, True, bytes(32), block, timestamp) for call in calls])

    def decode(block: int, timestamp: datetime.datetime, results: list) -> VaultHistoricalRead:
        """Publish the first real investment price at the final block."""
        row = reader.make_read(block, timestamp)
        if block != end_block - 1:
            row.share_price = None
            row.total_supply = Decimal(0)
        else:
            row.nav_timestamp = timestamp
        return row

    monkeypatch.setattr(historical, "read_multicall_historical", source)
    monkeypatch.setattr(reader, "process_result", decode)
    rows = list(scanner.read_historical([vault], 2, end_block, 5, reader_func=source))
    assert dispatched == expected
    if include_end:
        assert rows[-1].block_number == end_block - 1
        assert rows[-1].share_price == Decimal(1)
        assert rows[-1].nav_timestamp == origin + datetime.timedelta(seconds=end_block - 1)
    assert scanner.unavailable_observations == 0
