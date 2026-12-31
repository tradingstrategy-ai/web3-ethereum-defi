"""Transport-level parity and physical request budgets for current batches."""

import datetime
import logging
import pickle
import threading
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import eth_abi
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from requests.exceptions import ConnectionError
from web3 import HTTPProvider, Web3

from eth_defi.abi import ZERO_ADDRESS_STR
from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.classification import create_vault_instance
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.scan import ACTIVITY_STATUS_MIN_NAV
from eth_defi.erc_4626.vault import ERC4626Vault, VaultReaderState
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.event_reader import fast_json_rpc, multicall_batcher
from eth_defi.event_reader.multicall_batcher import MULTICALL_DEPLOY_ADDRESS
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.provider.multi_provider import MultiProviderWeb3Factory
from eth_defi.provider.rpcdb import RPCRequestStats
from eth_defi.token import BRIDGED_USDC_TOKEN, MELLOW_NATIVE_ETH_VAULTS, NATIVE_ASSET_ADDRESS, TokenDetailError, TokenDetails, TokenDiskCache, fetch_erc20_details
from eth_defi.vault import historical, rpc_batch, scan_all_chains
from eth_defi.vault.base import VaultBase, VaultHistoricalRead, VaultSpec
from eth_defi.vault.historical import VaultHistoricalReadMulticaller, scan_historical_prices_to_parquet
from eth_defi.vault.monad_native import MONAD_NATIVE_RELEASE_FILE, MONAD_NATIVE_REPAIR_VAULTS, MONAD_UNVERIFIED_NATIVE_VAULT
from eth_defi.vault.publication_state import write_publication_state
from eth_defi.vault.rpc_scan_state import fetch_reader_publication_progress
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault.rpc_batch import fetch_batched_tvl_probes, fetch_metadata_snapshots, prepare_metadata_batch


@pytest.fixture()
def recording_factory(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]]:
    """Use real Web3/Multicall encoding with an observable fake transport."""
    methods = []
    payload_sizes = []
    call_targets = []
    direct_calls = []
    aggregate_calls = []
    asset = "0x" + "a" * 40
    chain_id = getattr(request, "param", 1)
    malformed_proxy = 2
    multicall_outputs: dict[tuple[str, bytes], tuple[bool, bytes]] = {}
    direct_outputs: dict[tuple[str, bytes], tuple[bool, bytes]] = {}
    direct_errors: dict[tuple[str, bytes], dict] = {}
    if chain_id == 137:
        # A Blue denomination rejects the decimals subcall but returns six
        # decimals when read directly by the adapter.
        multicall_outputs["0x" + "c" * 40, Web3.keccak(text="decimals()")[:4]] = (False, b"")

    def contract_result(address: str, data: bytes) -> tuple[bool, bytes]:
        selector = data[:4]
        if selector in (Web3.keccak(text="symbol()")[:4], Web3.keccak(text="name()")[:4]):
            return True, eth_abi.encode(["string"], ["USDC"])
        if selector == Web3.keccak(text="decimals()")[:4]:
            return True, eth_abi.encode(["uint256"], [6])
        if selector == Web3.keccak(text="managementFee()")[:4]:
            return True, eth_abi.encode(["uint256"], [2 * 10**16])
        if selector in (Web3.keccak(text="performanceFee()")[:4], Web3.keccak(text="fee()")[:4]):
            return True, eth_abi.encode(["uint256"], [3 * 10**16])
        if selector == Web3.keccak(text="asset()")[:4]:
            return True, eth_abi.encode(["address"], [asset])
        if selector == Web3.keccak(text="getAccessor()")[:4]:
            # The second Blue proxy returns a malformed address. Its non-zero
            # padding must prevent a request to the apparent comptroller.
            if int(address, 16) == malformed_proxy:
                return True, b"\xff" * 32
            return True, eth_abi.encode(["address"], ["0x" + "b" * 40])
        if selector == Web3.keccak(text="getDenominationAsset()")[:4]:
            assert address.lower() == "0x" + "b" * 40
            return True, eth_abi.encode(["address"], ["0x" + "c" * 40])
        if selector == Web3.keccak(text="share()")[:4]:
            return False, b""
        raw = (int(address, 16) % 40 + 1) * 2_000_000_000
        return True, eth_abi.encode(["uint256"], [raw])

    def make_request(_self: HTTPProvider, method: str, params: list) -> dict:
        methods.append(method)
        if method == "eth_chainId":
            result = hex(chain_id)
        elif method == "web3_clientVersion":
            result = "geth/test"
        elif method == "eth_blockNumber":
            result = hex(20_000_000)
        elif method == "eth_getCode":
            # Web3 checks the bytecode after an empty eth_call response.
            result = "0x"
        elif method == "eth_call":
            transaction = params[0]
            data = bytes.fromhex(transaction["data"][2:])
            if transaction["to"].lower() == MULTICALL_DEPLOY_ADDRESS.lower():
                _, calls = eth_abi.decode(["bool", "(address,bytes)[]"], data[4:])
                payload_sizes.append(len(calls))
                call_targets.extend(address.lower() for address, _ in calls)
                aggregate_calls.extend((address.lower(), payload[:4], params[1]) for address, payload in calls)
                outputs = [multicall_outputs.get((address.lower(), payload[:4])) or contract_result(address, payload) for address, payload in calls]
                result = "0x" + eth_abi.encode(["uint256", "bytes32", "(bool,bytes)[]"], [20_000_000, bytes(32), outputs]).hex()
            else:
                address = transaction["to"]
                call_targets.append(address.lower())
                direct_calls.append((address.lower(), data[:4], params[1]))
                if error := direct_errors.get((address.lower(), data[:4])):
                    return {"jsonrpc": "2.0", "id": 1, "error": error}
                success, payload = direct_outputs.get((address.lower(), data[:4])) or contract_result(address, data)
                if not success:
                    return {"jsonrpc": "2.0", "id": 1, "error": {"code": 3, "message": "execution reverted"}}
                result = "0x" + payload.hex()
        else:
            raise AssertionError(f"Unexpected physical RPC method: {method}")
        return {"jsonrpc": "2.0", "id": 1, "result": result}

    monkeypatch.setattr(fast_json_rpc, "_make_request", make_request)
    monkeypatch.setattr(HTTPProvider, "make_request", make_request)
    monkeypatch.setattr(multicall_batcher, "_reader_instance", threading.local())
    stats = RPCRequestStats(operation="tvl_admission")
    factory = MultiProviderWeb3Factory("https://rpc.example", retries=0, skip_verification=True, expected_chain_id=chain_id, rpc_request_stats=stats)
    factory.recorded_payload_sizes = payload_sizes
    factory.call_targets = call_targets
    factory.direct_calls = direct_calls
    factory.aggregate_calls = aggregate_calls
    factory.multicall_outputs = multicall_outputs
    factory.direct_outputs = direct_outputs
    factory.direct_errors = direct_errors
    return factory, stats, methods


@pytest.mark.parametrize("batch_size", [None, 7], ids=["default", "explicit-partial-chunk"])
def test_tvl_batch_matches_individual_reads_and_reduces_requests(recording_factory, batch_size: int | None) -> None:
    """TVLs match direct reads using the default or an explicit chunk limit.

    An uneven explicit limit exercises the final partial chunk through real
    Multicall encoding. Request counts prove that the argument controls batching
    without dropping candidates or changing their values.
    """
    factory, stats, methods = recording_factory
    web3 = factory()
    token = SimpleNamespace(symbol="USDC", convert_to_decimals=lambda raw: Decimal(raw) / Decimal(1_000_000))
    vaults = [ERC4626Vault(web3, VaultSpec(1, f"0x{number:040x}"), default_block_identifier=20_000_000) for number in range(1, 41)]
    for vault in vaults:
        vault.__dict__["denomination_token"] = token
        vault.get_historical_reader = lambda stateful, vault=vault: SimpleNamespace(reader_state=VaultReaderState(vault))
    individual = {vault.address: vault.fetch_nav() for vault in vaults}
    before = methods.count("eth_call")
    batch_options = {} if batch_size is None else {"batch_size": batch_size}
    results = list(fetch_batched_tvl_probes(vaults, factory, 20_000_000, max_workers=1, **batch_options))
    expected_requests = 1 if batch_size is None else (len(vaults) + batch_size - 1) // batch_size
    assert {vault.address: amount for vault, amount, unknown in results if not unknown} == individual
    assert before == 40
    assert methods.count("eth_call") - before == expected_requests
    assert "eth_getBlockByNumber" not in methods
    assert stats.calls["rpc.example", "eth_call"] == before + expected_requests


@pytest.mark.parametrize("batch_size", [None, 13], ids=["default", "explicit-split-vault"])
def test_metadata_batches_use_raw_shared_inputs(recording_factory, batch_size: int | None) -> None:
    """Metadata snapshots survive chunk boundaries within a vault's inputs.

    Four inputs per vault cannot align with the explicit 13-subcall limit.
    Exercising real encoding checks that snapshots are assembled correctly
    across chunks and the documented limit counts subcalls rather than vaults.
    """
    factory, stats, methods = recording_factory
    detections = [ERC4262VaultDetection(chain=1, address=f"0x{number:040x}", first_seen_at_block=1, first_seen_at=datetime.datetime(2026, 1, 1), features=set(), updated_at=datetime.datetime(2026, 9, 30), deposit_count=100, redeem_count=0) for number in range(1, 41)]
    batch_options = {} if batch_size is None else {"batch_size": batch_size}
    snapshots = fetch_metadata_snapshots(detections, factory, 20_000_000, max_workers=1, **batch_options)
    assert len(snapshots) == 40
    assert all(snapshot["share_reverted"] for snapshot in snapshots.values())
    assert all(snapshot["block"] == 20_000_000 for snapshot in snapshots.values())
    assert all({"asset", "totalAssets", "totalSupply", "share_reverted", "block"} == snapshot.keys() for snapshot in snapshots.values())
    subcall_count = len(detections) * 4
    limit = multicall_batcher.DEFAULT_MULTICALL_BATCH_SIZE if batch_size is None else batch_size
    expected_requests = (subcall_count + limit - 1) // limit
    assert methods.count("eth_call") == expected_requests
    assert "eth_getBlockByNumber" not in methods


@pytest.mark.parametrize("recording_factory", [137], indirect=True)
@pytest.mark.parametrize("legacy_decimals", [None, 0, 99])
def test_polygon_euler_and_blue_inputs_share_a_fixed_block(recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]], tmp_path: Path, legacy_decimals: int | None) -> None:
    """Resolve Blue denominations through the paired comptroller and Euler directly.

    Real Multicall payloads exercise both stages. A malformed second proxy
    must fall back to its own adapter without borrowing the first fund's token.

    :param recording_factory: Polygon transport recording physical attempts.
    :param tmp_path: Isolated token cache directory.
    :param legacy_decimals: Scale left by a failed or capped bulk read, or
        None to exercise a cold cache.
    :return: None. Matching snapshots must eliminate direct denomination reads.
    """
    factory, _, methods = recording_factory
    now = datetime.datetime.fromisoformat("2026-12-21")
    features = (ERC4626Feature.enzyme_blue_like, ERC4626Feature.enzyme_blue_like, ERC4626Feature.euler_like)
    detections = [ERC4262VaultDetection(chain=137, address=f"0x{number:040x}", first_seen_at_block=1, first_seen_at=now, features={feature}, updated_at=now, deposit_count=100, redeem_count=0) for number, feature in enumerate(features, 1)]
    # Polygon's Multicall deployment starts at block 25,770,160.
    block = 99_449_838
    cache = TokenDiskCache(tmp_path / "tokens.sqlite")
    try:
        snapshots = prepare_metadata_batch(detections, factory, block, 1, cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV)
        assert factory.recorded_payload_sizes[:2] == [9, 1]
        malformed = snapshots[detections[1].address]
        assert "getAccessor" not in malformed and "asset" not in malformed
        web3 = factory()
        before = methods.count("eth_call")
        for detection, expected in ((detections[0], "c"), (detections[2], "a")):
            vault = create_vault_instance(web3, detection.address, detection.features, token_cache=cache, default_block_identifier=block)
            snapshot = snapshots[detection.address]
            assert rpc_batch.is_metadata_snapshot_compatible(vault, snapshot, block)
            assert not rpc_batch.is_metadata_snapshot_compatible(vault, snapshot, block - 1)
            assert not rpc_batch.is_metadata_snapshot_compatible(vault, {**snapshot, "vault": detections[1].address}, block)
            assert not rpc_batch.is_metadata_snapshot_compatible(vault, {"block": block}, block)
            vault._rpc_metadata_snapshot = snapshot
            assert vault.fetch_denomination_token_address().lower() == "0x" + expected * 40
        assert methods.count("eth_call") == before
        # A failed subcall must not seed a persistent zero scale even when
        # symbol() succeeds. The strict Blue reader should retry directly.
        blue = detections[0]
        vault = create_vault_instance(web3, blue.address, blue.features, token_cache=cache, default_block_identifier=block)
        vault._rpc_metadata_snapshot = snapshots[blue.address]
        token_key = TokenDetails.generate_cache_key(137, "0x" + "c" * 40)
        assert cache.get(token_key) is None
        if legacy_decimals is not None:
            cache[token_key] = {"chain_id": 137, "symbol": "USDC", "name": "USDC", "supply": 100_000_000, "decimals": legacy_decimals}
        assert vault.denomination_token.decimals == 6
        assert cache[token_key]["decimals"] == 6
    finally:
        cache.close()


@pytest.mark.parametrize("recording_factory", [8453], indirect=True)
def test_blue_metadata_dispatch_keeps_fallback_local(recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]], tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Keep Blue's two-stage input and direct fallback tied to each proxy.

    :param recording_factory: Transport recording the target, selector and block.
    :param tmp_path: Isolated SQLite token cache directory.
    """
    factory, _, _ = recording_factory
    web3 = factory()
    chain_id = web3.eth.chain_id
    block = 19_000_001
    now = datetime.datetime(2026, 12, 24)
    blue = ERC4626Feature.enzyme_blue_like
    feature_sets = ({blue}, {blue}, {blue}, set(), {blue, ERC4626Feature.euler_like})
    detections = [ERC4262VaultDetection(chain=chain_id, address=f"0x{index:040x}", first_seen_at_block=1, first_seen_at=now, features=features, updated_at=now, deposit_count=100, redeem_count=0) for index, features in enumerate(feature_sets, 1)]
    healthy, bad_accessor, bad_denomination, generic, ambiguous = (detection.address for detection in detections)
    accessor_selector = Web3.keccak(text="getAccessor()")[:4]
    asset_selector = Web3.keccak(text="getDenominationAsset()")[:4]
    supply_selector = Web3.keccak(text="totalSupply()")[:4]
    comptroller1, comptroller2, comptroller3 = ("0x" + char * 40 for char in "bde")
    asset1, asset2, asset3 = ("0x" + char * 40 for char in "cf9")

    # The fixture already gives proxy 2 a malformed accessor in the batch.
    # Its direct read has a different comptroller and denomination from proxy 1.
    factory.direct_outputs[bad_accessor, accessor_selector] = (True, eth_abi.encode(["address"], [comptroller2]))
    factory.direct_outputs[comptroller2, asset_selector] = (True, eth_abi.encode(["address"], [asset2]))
    factory.multicall_outputs[bad_denomination, accessor_selector] = (True, eth_abi.encode(["address"], [comptroller3]))
    factory.multicall_outputs[comptroller3, asset_selector] = (True, b"\xff" * 32)
    factory.direct_outputs[comptroller3, asset_selector] = (True, eth_abi.encode(["address"], [asset3]))

    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        with caplog.at_level(logging.INFO, logger=rpc_batch.__name__):
            snapshots = prepare_metadata_batch(detections, factory, block, 1, cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV)
        expected = f"Enzyme Blue metadata batch chain={chain_id} block={block} candidates=3 accessor_inputs=2 supply_inputs=3 denomination_inputs=1"
        assert expected in caplog.messages
        assert set(snapshots) == {healthy, bad_accessor, bad_denomination, generic}
        assert ambiguous not in factory.call_targets
        assert {address for address, selector, _ in factory.aggregate_calls if selector == accessor_selector} == {healthy, bad_accessor, bad_denomination}
        assert {address for address, selector, _ in factory.aggregate_calls if selector == asset_selector} == {comptroller1, comptroller3}
        assert {source for _, _, source in factory.aggregate_calls} == {hex(block)}
        assert "getAccessor" not in snapshots[bad_accessor]
        assert "asset" not in snapshots[bad_accessor]
        assert "getAccessor" in snapshots[bad_denomination]
        assert "asset" not in snapshots[bad_denomination]

        for detection, expected_asset in zip(detections[:3], (asset1, asset2, asset3), strict=True):
            vault = create_vault_instance(web3, detection.address, detection.features, token_cache=cache, default_block_identifier=block)
            snapshot = snapshots[detection.address]
            assert rpc_batch.is_metadata_snapshot_compatible(vault, snapshot, block)
            vault._rpc_metadata_snapshot = snapshot
            assert vault.fetch_denomination_token_address().lower() == expected_asset
            assert vault.fetch_total_supply(block) == Decimal(2_000 * (int(detection.address, 16) + 1))

        assert factory.direct_calls == [
            (bad_accessor, accessor_selector, hex(block)),
            (comptroller2, asset_selector, hex(block)),
            (comptroller3, asset_selector, hex(block)),
        ]

        vault = create_vault_instance(web3, healthy, {blue}, token_cache=cache, default_block_identifier=block)
        snapshot = snapshots[healthy]
        assert not rpc_batch.is_metadata_snapshot_compatible(vault, snapshot, block - 1)
        assert not rpc_batch.is_metadata_snapshot_compatible(vault, {**snapshot, "chain": 10}, block)
        assert not rpc_batch.is_metadata_snapshot_compatible(vault, {**snapshot, "vault": bad_accessor}, block)
        assert not rpc_batch.is_metadata_snapshot_compatible(vault, {**snapshot, "adapter": "ERC4626Vault"}, block)
        vault._rpc_metadata_snapshot = snapshot
        assert vault.fetch_total_supply(block - 1) == Decimal(4_000)
        assert factory.direct_calls[-1] == (healthy, supply_selector, hex(block - 1))

        # In a later refresh a zero accessor and reverted supply on the
        # same proxy must not reuse values from the previous observation.
        factory.multicall_outputs[healthy, accessor_selector] = (True, bytes(32))
        factory.multicall_outputs[healthy, supply_selector] = (False, b"")
        factory.direct_outputs[healthy, supply_selector] = (True, eth_abi.encode(["uint256"], [7_000_000]))
        later = prepare_metadata_batch(detections[:1], factory, block + 1, 1, cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV)
        updated = create_vault_instance(web3, healthy, {blue}, token_cache=cache, default_block_identifier=block + 1)
        updated._rpc_metadata_snapshot = later[healthy]
        assert updated.fetch_denomination_token_address().lower() == asset1
        assert updated.fetch_total_supply(block + 1) == Decimal(7)
        assert factory.direct_calls[-3:] == [
            (healthy, accessor_selector, hex(block + 1)),
            (comptroller1, asset_selector, hex(block + 1)),
            (healthy, supply_selector, hex(block + 1)),
        ]


@pytest.mark.parametrize("recording_factory", [10], indirect=True)
def test_blue_metadata_excludes_unreviewed_chains(recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]]) -> None:
    """Leave exact Blue detections on other chains to their ordinary adapter.

    :param recording_factory: Transport for an unreviewed chain.
    """
    factory, _, methods = recording_factory
    chain_id = factory().eth.chain_id
    now = datetime.datetime(2026, 12, 24)
    detection = ERC4262VaultDetection(
        chain=chain_id,
        address="0x" + "1" * 40,
        first_seen_at_block=1,
        first_seen_at=now,
        features={ERC4626Feature.enzyme_blue_like},
        updated_at=now,
        deposit_count=100,
        redeem_count=0,
    )
    assert fetch_metadata_snapshots([detection], factory, 19_000_001, max_workers=1) == {}
    assert "eth_call" not in methods


@pytest.mark.parametrize("recording_factory", [42161], indirect=True)
def test_bridged_usdc_keeps_its_symbol_after_warmup(recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]], tmp_path: Path) -> None:
    """Match the direct Arbitrum symbol override even when the contract reports USDC."""
    factory, _, methods = recording_factory
    address = Web3.to_checksum_address(BRIDGED_USDC_TOKEN[42161])
    cache = TokenDiskCache(tmp_path / "tokens.sqlite")
    try:
        cache.load_token_details_with_multicall(42161, factory, [address], max_workers=1, block_identifier=535_449_017, require_complete=True)
        before = methods.count("eth_call")
        token = fetch_erc20_details(factory(), address, chain_id=42161, cache=cache)
        assert token.symbol == "USDC.e"
        assert methods.count("eth_call") == before
    finally:
        cache.close()


@pytest.mark.parametrize(
    ("field", "payload"),
    [("name", b"\x00"), ("symbol", bytes(32)), ("name", (32).to_bytes(32, "big") + b"\xff" * 32)],
    ids=["truncated-string", "invalid-offset", "invalid-length"],
)
def test_metadata_warmup_skips_malformed_token_strings(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
    field: str,
    payload: bytes,
) -> None:
    """Keep good token observations and leave a bad response for a direct read.

    :param recording_factory: Provider that decodes real aggregate calldata.
    :param tmp_path: Isolated SQLite token cache directory.
    :param field: Token string accessor returning malformed data in the batch.
    :param payload: Successful subcall return data that cannot decode as a string.
    """
    factory, _, methods = recording_factory
    malformed, healthy = (Web3.to_checksum_address(f"0x{value:040x}") for value in (1, 2))
    # Multicall's success flag reports whether the EVM call reverted. Here both
    # calls succeed, but only the healthy token supplies a decodable string.
    factory.multicall_outputs[malformed.lower(), Web3.keccak(text=f"{field}()")[:4]] = (True, payload)
    factory.multicall_outputs[healthy.lower(), Web3.keccak(text="decimals()")[:4]] = (True, eth_abi.encode(["uint8"], [0]))

    cache = TokenDiskCache(tmp_path / "tokens.sqlite")
    try:
        cache.load_token_details_with_multicall(1, factory, [malformed, healthy], block_identifier=20_000_000, max_workers=1, require_complete=True)
        assert TokenDetails.generate_cache_key(1, malformed) not in cache
        web3 = factory()
        before = methods.count("eth_call")
        # A known zero still serves directly from the warmed cache.
        assert fetch_erc20_details(web3, healthy, chain_id=1, cache=cache).decimals == 0
        assert methods.count("eth_call") == before
        # The same token has a valid direct response. Its failed warmup must
        # not bring down other reads or suppress the adapter's own request.
        details = fetch_erc20_details(web3, malformed, chain_id=1, cache=cache)
        assert (details.name, details.symbol, details.decimals) == ("USDC", "USDC", 6)
        assert methods.count("eth_call") == before + 4
    finally:
        cache.close()


@pytest.mark.parametrize(("legacy_entry", "decimals"), [(False, 6), (True, 6), (False, 0)], ids=["current-fallback", "legacy-fallback", "genuine-zero"])
def test_strict_token_read_checks_permissive_zero_decimals(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
    legacy_entry: bool,
    decimals: int,
) -> None:
    """Retry a permissive zero and reuse the scale once the token confirms it.

    :param recording_factory: Provider that can switch from a revert to a value.
    :param tmp_path: Isolated SQLite token cache directory.
    :param legacy_entry: Drop the provenance field as in older direct entries.
    :param decimals: Scale from a successful direct read, including genuine zero.
    """
    factory, _, methods = recording_factory
    web3 = factory()
    address = Web3.to_checksum_address("0x" + "a" * 40)
    decimals_call = address.lower(), Web3.keccak(text="decimals()")[:4]
    cache = TokenDiskCache(tmp_path / "tokens.sqlite")
    try:
        # A permissive adapter can still export the token name when decimals
        # reverts. The zero held in its cache row is only a placeholder.
        factory.direct_outputs[decimals_call] = (False, b"")
        assert fetch_erc20_details(web3, address, chain_id=1, cache=cache, raise_on_error=False).decimals == 0
        if legacy_entry:
            key = TokenDetails.generate_cache_key(1, address)
            entry = cache[key]
            entry.pop("decimals_verified", None)
            cache[key] = entry

        before = methods.count("eth_call")
        factory.direct_outputs[decimals_call] = (True, eth_abi.encode(["uint8"], [decimals]))
        assert fetch_erc20_details(web3, address, chain_id=1, cache=cache).decimals == decimals
        assert methods.count("eth_call") == before + 4
        # In particular, a real zero-decimal token should cost no extra RPCs
        # after a successful read has distinguished it from the placeholder.
        assert fetch_erc20_details(web3, address, chain_id=1, cache=cache).decimals == decimals
        assert methods.count("eth_call") == before + 4
    finally:
        cache.close()


@pytest.mark.parametrize("snapshot_reverted", [False, True])
def test_share_snapshot_does_not_override_an_explicit_historical_block(recording_factory, snapshot_reverted: bool) -> None:
    """A metadata default must not change an explicit historical relationship.

    The transport's ordinary vault reverts share(), while a snapshot may hold
    either a later ERC-7575 token or that revert. Matching reads need no RPC;
    a different source block must execute the contract regardless of the cached
    outcome, because a proxy upgrade can change the share-token relationship.
    """
    factory, _, methods = recording_factory
    vault = ERC4626Vault(factory(), VaultSpec(1, "0x" + "1" * 40), default_block_identifier=20_000_000)
    share_token = "0x" + "b" * 40
    vault._rpc_metadata_snapshot = {"block": 20_000_000, **({"share_reverted": True} if snapshot_reverted else {"share": eth_abi.encode(["address"], [share_token])})}
    expected = vault.vault_address if snapshot_reverted else Web3.to_checksum_address(share_token)
    before = methods.count("eth_call")
    assert vault.fetch_share_token_address() == expected
    assert vault.fetch_share_token_address(20_000_000) == expected
    assert methods.count("eth_call") == before
    assert vault.fetch_share_token_address(19_999_999) == vault.vault_address
    assert methods.count("eth_call") == before + 1


def test_current_probe_refreshes_numeric_hyperevm_block(recording_factory, monkeypatch: pytest.MonkeyPatch) -> None:
    """A delayed metadata batch refreshes its numeric block before execution."""
    factory, stats, methods = recording_factory
    call = multicall_batcher.EncodedCall.from_keccak_signature(address="0x" + "1" * 40, function="totalAssets", signature=Web3.keccak(text="totalAssets()")[:4], data=b"", extra_data={})
    result = list(multicall_batcher.read_multicall_chunked(1, factory, [call], block_identifier=19_000_000, max_workers=1, timestamped_results=False, backend="threading", refresh_current_block=True))
    assert result[0].block_identifier == 19_999_990
    assert methods.count("eth_blockNumber") == 1
    assert "eth_getBlockByNumber" not in methods


def test_idle_lending_snapshot_reuses_assets_and_balance(recording_factory) -> None:
    """Morpho/IPOR economics match legacy reads using one idle balance call."""
    factory, _, methods = recording_factory
    web3 = factory()
    vault = ERC4626Vault(web3, VaultSpec(1, "0x" + "2" * 40), default_block_identifier=20_000_000)
    denomination = Web3.to_checksum_address("0x" + "a" * 40)
    token = SimpleNamespace(convert_to_raw=lambda amount: int(amount * Decimal(1_000_000)), convert_to_decimals=lambda raw: Decimal(raw) / Decimal(1_000_000), contract=web3.eth.contract(address=denomination, abi=[{"name": "balanceOf", "type": "function", "inputs": [{"name": "owner", "type": "address"}], "outputs": [{"name": "", "type": "uint256"}], "stateMutability": "view"}]))
    vault.__dict__["denomination_token"] = token
    before = methods.count("eth_call")
    total_assets = Decimal(100_000)
    liquidity, utilisation = vault.fetch_idle_lending_snapshot(total_assets, 20_000_000)
    expected_idle = (int(denomination, 16) % 40 + 1) * 2_000_000_000
    assert liquidity == token.convert_to_decimals(expected_idle)
    assert utilisation == (token.convert_to_raw(total_assets) - expected_idle) / token.convert_to_raw(total_assets)
    assert methods.count("eth_call") - before == 1


@pytest.mark.parametrize("failure", [ConnectionError("provider unavailable"), ExtraValueError({"code": -32090, "message": "request rejected"})])
def test_admission_batch_transport_failure_preserves_candidates(recording_factory, monkeypatch: pytest.MonkeyPatch, failure: BaseException) -> None:
    """A failed shared admission read defers candidates without aborting the chain."""

    factory, _, _ = recording_factory
    vault = ERC4626Vault(factory(), VaultSpec(1, "0x" + "1" * 40))
    vault.__dict__["denomination_token"] = SimpleNamespace(symbol="USDC")
    vault.get_historical_reader = lambda stateful: SimpleNamespace(reader_state=VaultReaderState(vault))

    def fail_batch(*args: object, **kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(rpc_batch, "read_multicall_chunked", fail_batch)
    assert list(fetch_batched_tvl_probes([vault], factory, 20_000_000, max_workers=1)) == [(vault, None, False)]


def test_specialised_admission_failure_keeps_other_candidates(recording_factory) -> None:
    """A HyperEVM candidate outage does not discard another successful probe."""

    factory, _, _ = recording_factory
    vaults = [ERC4626Vault(factory(), VaultSpec(999, "0x" + str(number) * 40)) for number in (1, 2)]
    for vault in vaults:
        vault.__dict__["denomination_token"] = SimpleNamespace(symbol="USDC")
        vault.get_historical_reader = lambda stateful, vault=vault: SimpleNamespace(reader_state=VaultReaderState(vault))

    def unavailable_nav() -> Decimal:
        raise ConnectionError("provider unavailable")

    vaults[0].fetch_nav = unavailable_nav
    vaults[1].fetch_nav = lambda: Decimal(2000)
    results = list(fetch_batched_tvl_probes(vaults, factory, 20_000_000, max_workers=2))
    assert results == [(vaults[0], None, False), (vaults[1], Decimal(2000), False)]


def test_process_task_retains_explicit_operation_label(recording_factory) -> None:
    """A process-style task uses probe provenance instead of its factory label."""
    factory, parent, _ = recording_factory
    parent.operation = "discovery_preparation"
    probes = RPCRequestStats(operation="feature_probe")
    call = multicall_batcher.EncodedCall.from_keccak_signature(address="0x" + "1" * 40, function="totalAssets", signature=Web3.keccak(text="totalAssets()")[:4], data=b"", extra_data={})
    results = list(multicall_batcher.read_multicall_chunked(1, factory, [call], block_identifier=20_000_000, max_workers=1, timestamped_results=False, backend="loky", rpc_request_stats=probes))
    assert len(results) == 1
    assert probes.operation_calls["feature_probe", "rpc.example", "eth_call"] == 1
    assert probes.operation_calls["discovery_preparation", "rpc.example", "eth_call"] == 0


@pytest.mark.parametrize("batch_size", [40, 100])
def test_prepared_metadata_batches_fees_idle_and_warmup(recording_factory, tmp_path, batch_size: int) -> None:
    """Prepared inputs retain provenance and eliminate per-vault lending reads.

    Warm caches isolate the economic-input budget; a separate assertion bounds
    every cold-cache request through the same configured batch size.
    """
    factory, _, methods = recording_factory
    now = datetime.datetime(2026, 1, 1)
    detections = [ERC4262VaultDetection(chain=1, address=f"0x{number:040x}", first_seen_at_block=1, first_seen_at=now, features={ERC4626Feature.morpho_v2_like}, updated_at=now, deposit_count=100, redeem_count=0) for number in range(1, 41)]
    cache = TokenDiskCache(tmp_path / "tokens.sqlite")
    try:
        prepare_metadata_batch(detections, factory, 20_000_000, 1, cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV, batch_size=batch_size)
        assert max(factory.recorded_payload_sizes) <= batch_size
        before = methods.count("eth_call")
        snapshots = prepare_metadata_batch(detections, factory, 20_000_000, 1, cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV, batch_size=batch_size)
        assert methods.count("eth_call") - before == (280 + batch_size - 1) // batch_size + 1
        assert sum("idle_balance" in snapshot for snapshot in snapshots.values()) == 38
        detection = detections[3]
        vault = MorphoV2Vault(factory(), VaultSpec(1, detection.address), default_block_identifier=20_000_000, token_cache=cache)
        snapshot = snapshots[detection.address.lower()]
        vault._rpc_metadata_snapshot = snapshot
        before = methods.count("eth_call")
        assets = vault.fetch_total_assets(20_000_000)
        assert methods.count("eth_call") == before, "assets triggered direct read"
        idle, utilisation = vault.fetch_lending_snapshot(assets, 20_000_000)
        assert methods.count("eth_call") == before, "idle triggered direct read"
        fees = vault.get_fee_data(20_000_000)
        assert idle is not None and utilisation is not None
        assert fees.management == pytest.approx(0.02)
        assert fees.performance == pytest.approx(0.03)
        assert methods.count("eth_call") == before
        assert vault._get_metadata_input("performanceFee", 19_999_999) is None
        assert vault._get_metadata_input("performanceFee", "latest") is None
        vault._rpc_metadata_snapshot = {**snapshot, "chain": 42161}
        assert vault._get_metadata_input("performanceFee", 20_000_000) is None
    finally:
        cache.close()


@pytest.mark.parametrize("decimals", [0, 6])
def test_preparation_reuses_zero_decimals_as_unavailable(recording_factory, tmp_path, decimals: int) -> None:
    """Cached zero decimals skip new enrichment without a cache schema change."""
    factory, _, _ = recording_factory
    now = datetime.datetime(2026, 1, 1)
    detection = ERC4262VaultDetection(chain=1, address="0x" + "4" * 40, first_seen_at_block=1, first_seen_at=now, features={ERC4626Feature.morpho_like}, updated_at=now, deposit_count=100, redeem_count=0)
    cache = TokenDiskCache(tmp_path / "tokens.sqlite")
    asset = "0x" + "a" * 40
    try:
        cache[TokenDetails.generate_cache_key(1, asset)] = {"address": asset, "symbol": "USDC", "name": "USDC", "decimals": decimals, "supply": 0}
        snapshot = prepare_metadata_batch([detection], factory, 20_000_000, 1, cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV)[detection.address.lower()]
        assert ("idle_balance" in snapshot) == (decimals > 0)
    finally:
        cache.close()


@pytest.mark.parametrize("batch_size,expected", [(40, 25), (100, 10)])
def test_regular_batch_physical_budget_and_worker_reuse(recording_factory, batch_size: int, expected: int) -> None:
    """One thousand real encoded subcalls use the configured physical budget.

    Reusing the same factory at another size must not retain the old reader
    limit, including a rollback from 100 to 40.
    """
    factory, _, methods = recording_factory
    calls = [multicall_batcher.EncodedCall.from_keccak_signature(address=f"0x{number:040x}", function="totalAssets", signature=Web3.keccak(text="totalAssets()")[:4], data=b"", extra_data={}) for number in range(1, 1001)]
    for size in (100, batch_size, 40):
        before = methods.count("eth_call")
        factory.recorded_payload_sizes.clear()
        results = list(multicall_batcher.read_multicall_chunked(1, factory, calls, 20_000_000, max_workers=1, chunk_size=size, batch_size=size, backend="threading", timestamped_results=False))
        assert len(results) == len(calls)
        assert [r.call.address for r in results] == [c.address for c in calls]
        assert methods.count("eth_call") - before == (len(calls) + size - 1) // size
        assert max(factory.recorded_payload_sizes) == size
        if size == batch_size:
            assert methods.count("eth_call") - before == expected


@pytest.mark.parametrize("chain_id,requested,expected", [(1, 100, 100), (5000, 100, 16), (100, 100, 16), (999, 100, 40), (5000, 7, 7), (999, 7, 7)])
def test_regular_chain_caps_honour_smaller_overrides(chain_id: int, requested: int, expected: int) -> None:
    """Apply only known constraints without overriding a smaller caller limit."""
    reader = object.__new__(multicall_batcher.MultiprocessMulticallReader)
    reader.batch_size = requested
    assert reader.get_batch_size(chain_id) == expected


def test_phase_limit_reaches_implicit_classification_dispatch(recording_factory) -> None:
    """A scanner phase override also bounds consumers using dispatch defaults.

    Classification deliberately uses the shared dispatch path. Its factory
    carries the phase size without changing classifier provenance or behaviour.
    """
    factory, _, _ = recording_factory
    factory.multicall_batch_size = 7
    calls = [multicall_batcher.EncodedCall.from_keccak_signature(address=f"0x{n:040x}", function="totalAssets", signature=Web3.keccak(text="totalAssets()")[:4], data=b"", extra_data={}) for n in range(1, 22)]
    results = list(multicall_batcher.read_multicall_chunked(1, factory, calls, 20_000_000, max_workers=1, backend="threading", timestamped_results=False))
    assert len(results) == len(calls)
    assert factory.recorded_payload_sizes == [7, 7, 7]


@pytest.mark.parametrize("role", ["share_token", "denomination_token"])
def test_historical_price_token_recovery(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    role: str,
) -> None:
    """Keep live neighbours, overlapping rows and journal state across a revert.

    Replay both failure sites from the production traceback through the
    ordinary ERC-4626 reader and atomic writer. Only the numbered observations
    and RPC transport are supplied locally.

    :param role: Token relationship containing a production-style negative entry.
    """
    factory, _, methods = recording_factory
    web3 = factory()
    broken = ERC4626Vault(web3, VaultSpec(1, "0x7374D20DD9ee046f03Fd67188f7d97cd9500716c"))
    healthy = ERC4626Vault(web3, VaultSpec(1, "0x" + "2" * 40))
    asset = "0x" + "a" * 40
    failed_token = broken.address if role == "share_token" else "0x" + "b" * 40
    states = {}
    for vault in (broken, healthy):
        vault.first_seen_at_block = 1
        states[vault.get_spec()] = {"last_block": 8, "denomination_token_address": asset, "share_token_address": vault.address}
    states[broken.get_spec()][role + "_address"] = failed_token
    original = states[broken.get_spec()].copy()
    # This mixed-case source row is ahead of the persisted cursor, as can
    # happen after a bounded repair. The live scan must leave it untouched.
    path = tmp_path / "prices.parquet"
    journal = tmp_path / "journal.pickle"
    timestamp = datetime.datetime(2026, 12, 1)
    prior = VaultHistoricalRead(broken, 9, timestamp, Decimal("1.5"), Decimal(3000), Decimal(2000), None, None, None).export()
    prior["address"] = Web3.to_checksum_address(broken.address)
    pq.write_table(pa.Table.from_pylist([prior], schema=VaultHistoricalRead.to_pyarrow_schema()), path)

    def numbered(calls: dict, start_block: int, **kwargs: object) -> tuple[multicall_batcher.CombinedEncodedCallResult]:
        """Provide one observation for each reader selected for this pass."""
        now = timestamp + datetime.timedelta(hours=start_block)
        raw = {"total_assets": 2_500_000_000, "total_supply": 2_000_000_000, "convertToAssets": 1_250_000, "maxDeposit": 0}
        results = [multicall_batcher.EncodedCallResult(call, True, raw[call.extra_data["function"]].to_bytes(32), start_block, now, state=state) for call, state in calls.items()]
        return (multicall_batcher.CombinedEncodedCallResult(start_block, now, results),)

    monkeypatch.setattr(historical, "read_multicall_historical_stateful", numbered)
    horizon = SimpleNamespace(eth=SimpleNamespace(chain_id=1, get_block=lambda block: {"timestamp": 1798000000}))
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        key = TokenDetails.generate_cache_key(1, failed_token)
        # Both the old bulk format and permissive direct reads used zero
        # on failure. A recent negative symbol suppresses daily warmup.
        source = {"chain_id": 1} if role == "share_token" else {"decimals_verified": False}
        cache[key] = {**source, "decimals": 0, "name": None, "symbol": None, "supply": None, "checked_at": native_datetime_utc_now().isoformat()}
        decimals = failed_token.lower(), Web3.keccak(text="decimals()")[:4]
        factory.direct_outputs[decimals] = (False, b"")
        factory.direct_outputs[failed_token.lower(), Web3.keccak(text="symbol()")[:4]] = (False, b"")
        options = dict(output_fname=path, web3=horizon, web3factory=factory, token_cache=cache, max_workers=1, step=1, enforce_live_freshness=True, allow_unavailable_price_tokens=True, reader_states=states, reader_state_journal_path=journal, expected_live_vaults={broken.address})
        result = scan_historical_prices_to_parquet(**options, vaults=[broken, healthy], end_block=10)
        assert result["unavailable_price_tokens"] == {broken.address.lower(): {"role": role, "token": failed_token.lower()}}
        assert result["unavailable_price_token_reasons"] == {broken.address.lower(): "contract_execution_failure"}
        assert result["overdue_vaults"][broken.address.lower()] == "reader_unavailable"
        assert result["rows_written_by_vault"] == {healthy.address.lower(): 1}
        assert result["rows_deleted"] == 0
        assert not result["replaced_vault_addresses"]
        rows = pq.read_table(path).to_pylist()
        assert [row["address"] for row in rows] == [prior["address"], healthy.address.lower()]
        assert [row["share_price"] for row in rows] == pytest.approx([1.5, 1.25])
        assert rows[1]["total_assets"] == pytest.approx(2500)
        recovered = fetch_reader_publication_progress(journal, path)
        assert recovered[broken.get_spec()] == original
        assert recovered[healthy.get_spec()]["last_block"] == 9
        assert methods.count("eth_call") == 2  # One cold batch and one targeted retry.

        # Complete loss of coverage and explicit repairs both fail before
        # replacing either file. The next live attempt can retry the token.
        before = path.read_bytes(), journal.read_bytes()
        with pytest.raises(TokenDetailError, match="1 of 1"):
            scan_historical_prices_to_parquet(**options, vaults=[broken], end_block=11)
        with pytest.raises(TokenDetailError, match=role):
            scan_historical_prices_to_parquet(**options, vaults=[broken, healthy], start_block=9, end_block=11)
        assert (path.read_bytes(), journal.read_bytes()) == before

        factory.direct_outputs[decimals] = (True, (6).to_bytes(32))
        result = scan_historical_prices_to_parquet(**options, vaults=[broken, healthy], end_block=11)
        assert result["start_block"] == 10
        assert result["unavailable_price_tokens"] == {}
        assert result["unavailable_price_token_reasons"] == {}
        assert result["reader_states"][broken.get_spec()]["last_block"] == 10
        assert cache[key]["decimals_verified"] and cache[key]["decimals"] == 6
        assert cache[key]["symbol"] is None
        rows = pq.read_table(path).to_pylist()
        history = [r for r in rows if r["address"].lower() == broken.address.lower()]
        assert [r["block_number"] for r in history] == [9, 10]
        assert [r["share_price"] for r in history] == pytest.approx([1.5, 1.25])


def test_historical_first_pass_reuses_verified_zero(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
) -> None:
    """Retain a genuine zero scale across malformed labels and a failed refresh.

    A new reader has no saved token addresses. Two vaults share one asset
    and pay for its metadata only once. An expired negative symbol triggers
    a daily warmup even after another scanner opens the same cache.
    """
    factory, _, methods = recording_factory
    web3 = factory()
    asset = "0x" + "a" * 40
    key = TokenDetails.generate_cache_key(1, asset)
    decimals = asset, Web3.keccak(text="decimals()")[:4]
    factory.multicall_outputs[asset, Web3.keccak(text="symbol()")[:4]] = (False, b"")
    factory.multicall_outputs[asset, Web3.keccak(text="name()")[:4]] = (True, b"\x00")
    factory.multicall_outputs[decimals] = (True, bytes(32))
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        vaults = [ERC4626Vault(web3, VaultSpec(1, f"0x{i:040x}"), token_cache=cache) for i in (1, 2)]
        scanner = VaultHistoricalReadMulticaller(factory, None, max_workers=1, token_cache=cache)
        readers = scanner.prepare_readers(vaults, stateful=True, saved_states={})
        assert factory.recorded_payload_sizes == [12]  # Two shares and one common asset.
        assert all(v.denomination_token.decimals == 0 and v.denomination_token.symbol is None for v in vaults)
        assert cache[key]["decimals_verified"]
        states = {reader.vault.get_spec(): reader.reader_state.save() for reader in readers.values()}
        before = methods.count("eth_call")
        scanner.prepare_readers(vaults, stateful=True, saved_states=states)
        assert methods.count("eth_call") == before
        cache[key] = {**cache[key], "checked_at": "2000-01-01T00:00:00"}

    factory.multicall_outputs[decimals] = (True, b"")
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        scanner = VaultHistoricalReadMulticaller(factory, None, max_workers=1, token_cache=cache)
        scanner.prepare_readers(vaults, stateful=True, saved_states=states)
        assert methods.count("eth_call") == before + 1
        assert factory.recorded_payload_sizes == [12, 4]
        assert cache[key]["decimals_verified"] and cache[key]["decimals"] == 0


@pytest.mark.parametrize("recording_factory", [999, 42161], indirect=True)
def test_historical_denomination_overrides(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
) -> None:
    """Preserve native HYPE units and the Arbitrum bridge symbol on warmup."""
    factory, _, _ = recording_factory
    web3 = factory()
    chain_id = web3.eth.chain_id
    native = chain_id == 999
    asset = NATIVE_ASSET_ADDRESS if native else BRIDGED_USDC_TOKEN[chain_id]
    vault = ERC4626Vault(web3, VaultSpec(chain_id, "0x" + "1" * 40))
    states = {vault.get_spec(): {"share_token_address": vault.address, "denomination_token_address": asset}}
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        scanner = VaultHistoricalReadMulticaller(factory, None, max_workers=1, token_cache=cache)
        scanner.prepare_readers([vault], stateful=True, saved_states=states)
        assert (vault.denomination_token.symbol, vault.denomination_token.decimals) == (("HYPE", 18) if native else ("USDC.e", 6))
        assert factory.recorded_payload_sizes == ([4] if native else [8])


def test_historical_shared_bad_scale_and_provider_failure(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
) -> None:
    """Confirm an ambiguous shared scale once and propagate provider failures.

    A rate limit must reach the scheduler even if it mentions a revert.
    A majority failure aborts before the surviving reader can advance.
    """
    factory, _, methods = recording_factory
    web3 = factory()
    vaults = [ERC4626Vault(web3, VaultSpec(1, f"0x{i:040x}")) for i in range(1, 5)]
    asset = "0x" + "b" * 40
    states = {v.get_spec(): {"share_token_address": v.address, "denomination_token_address": asset if i < 2 else "0x" + "a" * 40} for i, v in enumerate(vaults)}
    decimals = asset, Web3.keccak(text="decimals()")[:4]
    factory.multicall_outputs[decimals] = (True, (256).to_bytes(32))
    factory.direct_outputs[decimals] = (False, b"")
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        scanner = VaultHistoricalReadMulticaller(factory, None, max_workers=1, token_cache=cache, allow_unavailable_price_tokens=True)
        readers = scanner.prepare_readers(vaults, stateful=True, saved_states=states)
        assert set(readers) == {v.address for v in vaults[2:]}
        assert scanner.unavailable_price_token_reasons == {v.address: "contract_execution_failure" for v in vaults[:2]}
        assert methods.count("eth_call") == 2  # One cold batch, one direct confirmation.
        with pytest.raises(TokenDetailError, match="2 of 3"):
            scanner.prepare_readers(vaults[:3], stateful=True, saved_states=states)
        assert methods.count("eth_call") == 3

        factory.direct_errors[decimals] = {"code": -32090, "message": "rate limit after execution reverted"}
        with pytest.raises(ExtraValueError, match="rate limit"):
            scanner.prepare_readers(vaults, stateful=True, saved_states=states)


def test_historical_scale_limits_depend_on_token_role(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
) -> None:
    """Only shares must fit one whole token in the uint256 conversion call.

    Confirm a scale rejected by Multicall directly before reporting it out of
    range. A shared, valid 78-decimal scale can still denominate another vault.
    """
    factory, _, methods = recording_factory
    web3 = factory()
    overflow, denomination, out_of_range, healthy = (ERC4626Vault(web3, VaultSpec(1, f"0x{i:040x}")) for i in range(1, 5))
    asset = "0x" + "a" * 40
    high_scale = "0x" + "b" * 40
    states = {
        overflow.get_spec(): {"share_token_address": overflow.address, "denomination_token_address": asset},
        denomination.get_spec(): {"share_token_address": denomination.address, "denomination_token_address": overflow.address},
        out_of_range.get_spec(): {"share_token_address": out_of_range.address, "denomination_token_address": high_scale},
        healthy.get_spec(): {"share_token_address": healthy.address, "denomination_token_address": asset},
    }
    selector = Web3.keccak(text="decimals()")[:4]
    factory.multicall_outputs[overflow.address, selector] = (True, (78).to_bytes(32))
    factory.multicall_outputs[high_scale, selector] = (False, b"")
    factory.direct_outputs[high_scale, selector] = (True, (100).to_bytes(32))
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        scanner = VaultHistoricalReadMulticaller(factory, None, max_workers=1, token_cache=cache, allow_unavailable_price_tokens=True)
        readers = scanner.prepare_readers([overflow, denomination, out_of_range, healthy], stateful=True, saved_states=states)
        assert set(readers) == {denomination.address, healthy.address}
        assert denomination.denomination_token.decimals == 78
        assert scanner.unavailable_price_token_reasons == {overflow.address: "share_scale_overflow", out_of_range.address: "scale_out_of_range"}
        assert methods.count("eth_call") == 2  # Warmup and the direct confirmation of 100.


@pytest.mark.parametrize(
    ("missing", "reason"),
    [
        (ZERO_ADDRESS_STR, "zero_address"),
        ("0x" + "b" * 40, "undecodable_return_data"),
    ],
)
def test_price_scheduler_reports_unavailable_reader_on_empty_pass(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    missing: str,
    reason: str,
) -> None:
    """Report missing scales in scheduled outcomes even when no reader is due.

    Exercise the scheduler's live opt-in and its stricter manual selection
    through the same writer. An empty successful subcall still needs direct
    confirmation for a nonzero token address.
    """
    factory, _, _ = recording_factory
    web3 = factory()
    now = datetime.datetime(2026, 12, 1)
    detections = [ERC4262VaultDetection(chain=1, address="0x" + digit * 40, features=set(), updated_at=now, first_seen_at_block=1, first_seen_at=now, deposit_count=100, redeem_count=0) for digit in ("1", "2")]
    metadata = tmp_path / "metadata.pickle"
    VaultDatabase(rows={d.get_spec(): {"_detection_data": d} for d in detections}).write(metadata)
    state_path = tmp_path / "readers.pickle"
    bad, good = detections
    states = {d.get_spec(): {"last_block": 8, "share_token_address": d.address, "denomination_token_address": "0x" + "a" * 40} for d in detections}
    states[bad.get_spec()]["denomination_token_address"] = missing
    state_path.write_bytes(pickle.dumps(states))
    decimals = missing, Web3.keccak(text="decimals()")[:4]
    factory.multicall_outputs[decimals] = (True, b"")
    factory.direct_outputs[decimals] = (True, b"")

    monkeypatch.setattr(scan_all_chains, "create_multi_provider_web3", lambda *args, **kwargs: web3)
    monkeypatch.setattr(scan_all_chains, "MultiProviderWeb3Factory", lambda *args, **kwargs: factory)
    monkeypatch.setattr(scan_all_chains, "get_almost_latest_block_number", lambda connection: 10)
    monkeypatch.setattr(web3.eth, "get_block", lambda block: {"timestamp": 1798000000})
    monkeypatch.setattr(scan_all_chains, "configure_hypersync_from_env", lambda *args, **kwargs: SimpleNamespace(hypersync_client=None))
    monkeypatch.setattr(scan_all_chains, "create_vault_instance", lambda connection, address, features, **kwargs: ERC4626Vault(connection, VaultSpec(1, address), **kwargs))
    monkeypatch.setattr(historical, "read_multicall_historical_stateful", lambda **kwargs: ())
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        monkeypatch.setattr(scan_all_chains, "TokenDiskCache", lambda: cache)
        options = dict(rpc_url="https://rpc.example", max_workers=1, frequency="1h", vault_db_path=metadata, reader_state_path=state_path, uncleaned_price_path=tmp_path / "prices.parquet")
        with caplog.at_level(logging.INFO, logger=historical.__name__):
            success, metrics = scan_all_chains.scan_prices_for_chain(**options)
        assert ("Skipped zero-address token probes chain=1" in caplog.messages) == (missing == ZERO_ADDRESS_STR)
        assert success and metrics["rows_written"] == 0
        assert metrics["reader_unavailable"] == [bad.address]
        assert metrics["unavailable_price_tokens"] == {bad.address: {"role": "denomination_token", "token": missing}}
        assert metrics["unavailable_price_token_reasons"] == {bad.address: reason}
        assert factory.call_targets.count(missing) == (0 if missing == ZERO_ADDRESS_STR else 5)
        assert "[9, 10)" in metrics["warning"]
        saved = pickle.loads(state_path.read_bytes())
        assert saved[bad.get_spec()] == states[bad.get_spec()]
        assert saved[good.get_spec()]["last_block"] == 8

        # A manual repair must report incomplete coverage to the operator.
        success, metrics = scan_all_chains.scan_prices_for_chain(**options, vault_addresses={d.address for d in detections})
        assert not success and "Unusable denomination_token scale" in metrics["error"]


@pytest.mark.parametrize("recording_factory", [143], indirect=True)
def test_native_mon_valuation_through_metadata_and_price_writer(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scan native MON from discovery through a restored reader checkpoint.

    Running both cycles on the same Parquet checks the independent share and
    denomination units and proves a poisoned cache and old USD peak cannot
    stop the next hourly observation.
    """
    factory, _, _ = recording_factory
    web3 = factory()
    spec = MONAD_NATIVE_REPAIR_VAULTS[0]
    asset_call = spec.vault_address, Web3.keccak(text="asset()")[:4]
    asset_output = (True, eth_abi.encode(["address"], [NATIVE_ASSET_ADDRESS]))
    factory.direct_outputs[asset_call] = factory.multicall_outputs[asset_call] = asset_output
    stamp = datetime.datetime(2026, 12, 24)
    first = 20_000_000
    detection = ERC4262VaultDetection(chain=143, address=spec.vault_address, features=set(), first_seen_at_block=19_999_900, first_seen_at=stamp, updated_at=stamp, deposit_count=100, redeem_count=0)

    def numbered(calls: dict, start_block: int, **kwargs: object) -> tuple[multicall_batcher.CombinedEncodedCallResult]:
        """Provide a numbered-block payload with independent asset and share units."""
        assert next(iter(calls.values())).get_frequency() == ("unverified_tvl", datetime.timedelta(hours=1))
        observed_at = stamp + datetime.timedelta(hours=start_block - first)
        price = 125 if start_block == first else 150
        values = {"total_assets": 9 * 10**18, "total_supply": 4 * 10**6, "convertToAssets": price * 10**16, "maxDeposit": 20 * 10**18}
        results = []
        for call, state in calls.items():
            name = call.extra_data["function"]
            if name == "convertToAssets":
                assert int.from_bytes(call.data[4:]) == 10**6
            results.append(multicall_batcher.EncodedCallResult(call, True, values[name].to_bytes(32), start_block, observed_at, state=state))
        return (multicall_batcher.CombinedEncodedCallResult(start_block, observed_at, results),)

    monkeypatch.setattr(historical, "read_multicall_historical_stateful", numbered)
    monkeypatch.setattr(historical, "fetch_monad_historical_state_start_block", lambda web3, start_block, end_block: start_block)
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        vault = ERC4626Vault(web3, spec, token_cache=cache)
        vault.first_seen_at_block = detection.first_seen_at_block
        output = tmp_path / "prices.parquet"
        options = dict(web3=web3, web3factory=factory, output_fname=output, token_cache=cache, max_workers=1, step=1)
        initial = scan_historical_prices_to_parquet(**options, vaults=[vault], reader_states={}, start_block=first, end_block=first + 1)

        key = TokenDetails.generate_cache_key(143, NATIVE_ASSET_ADDRESS)
        cache[key] = {"decimals": 0, "name": None, "symbol": None, "supply": None}
        snapshots = prepare_metadata_batch([detection], factory, first, 1, cache, min_lending_nav=ACTIVITY_STATUS_MIN_NAV)
        meta = ERC4626Vault(web3, spec, default_block_identifier=first, token_cache=cache)
        meta._rpc_metadata_snapshot = snapshots[spec.vault_address]
        assert meta.denomination_token.export()["symbol"] == "MON"
        assert meta.denomination_token.decimals == 18
        native_balance_calls = []

        def native_balance(address: str, *, block_identifier: int) -> int:
            """Record the native balance at the metadata valuation block."""
            native_balance_calls.append((address.lower(), block_identifier))
            return 2 * 10**18

        monkeypatch.setattr(web3.eth, "get_balance", native_balance)
        assert meta.fetch_idle_lending_snapshot(Decimal(8), first) == (Decimal(2), 0.75)
        assert native_balance_calls == [(spec.vault_address, first)]

        # Reopen the adapter with the real checkpoint and the stale USD
        # fields a previous scanner could have written for a native asset.
        states = initial["reader_states"]
        states[spec].update(last_tvl=Decimal(10**26), max_tvl=Decimal(10**27), peaked_at=stamp - datetime.timedelta(days=1))
        restored = ERC4626Vault(web3, spec, token_cache=cache)
        restored.first_seen_at_block = detection.first_seen_at_block
        resumed = scan_historical_prices_to_parquet(**options, vaults=[restored], reader_states=states, start_block=first + 1, end_block=first + 2)

        rows = pq.read_table(output).to_pylist()
        assert [row["block_number"] for row in rows] == [first, first + 1]
        assert [row["share_price"] for row in rows] == pytest.approx([1.25, 1.5])
        assert [row["total_assets"] for row in rows] == pytest.approx([9.0, 9.0])
        assert [row["total_supply"] for row in rows] == pytest.approx([4.0, 4.0])
        assert [row["max_deposit"] for row in rows] == pytest.approx([20.0, 20.0])
        state = resumed["reader_states"][spec]
        assert state["last_block"] == first + 1 and state["last_share_price"] == Decimal("1.5")
        assert state["last_tvl"] is None and state["max_tvl"] == 0 and state["peaked_at"] is None
        assert state["unsupported_token"]
        assert NATIVE_ASSET_ADDRESS not in factory.call_targets

        # A share-token read has no native opt-in. The same bytes must still
        # traverse ERC-20 code for that role.
        explicit_share = fetch_erc20_details(web3, NATIVE_ASSET_ADDRESS, chain_id=143, cache=None)
        assert explicit_share.decimals == 6 and NATIVE_ASSET_ADDRESS in factory.call_targets


@pytest.mark.parametrize("recording_factory", [143], indirect=True)
def test_monad_scheduler_preserves_held_and_backfilled_rows(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scan healthy Monad prices through the hold and release transitions."""
    factory, _, _ = recording_factory
    web3 = factory()
    stamp = datetime.datetime(2026, 12, 24)
    first = 20_000_000
    healthy = VaultSpec(143, "0x" + "2" * 40)
    held = (*MONAD_NATIVE_REPAIR_VAULTS, MONAD_UNVERIFIED_NATIVE_VAULT)
    raw_path = tmp_path / "prices.parquet"
    reader_path = tmp_path / "readers.pickle"
    metadata = tmp_path / "metadata.pickle"
    initial_rows = [dict(chain=143, address=spec.vault_address, block_number=first, timestamp=stamp, share_price=1.3, total_assets=100.0, total_supply=10.0) for spec in held]
    pq.write_table(pa.Table.from_pylist(initial_rows, schema=VaultHistoricalRead.to_pyarrow_schema()), raw_path)
    before = pq.read_table(raw_path).to_pylist()
    states = {}
    catalogue = {}
    for spec in (*held, healthy):
        detection = ERC4262VaultDetection(chain=143, address=spec.vault_address, features=set(), first_seen_at_block=first - 200, first_seen_at=stamp, updated_at=stamp, deposit_count=100, redeem_count=0)
        catalogue[spec] = {"_detection_data": detection}
        states[spec] = dict(last_block=first - (1 if spec == healthy else 20), last_call_at=stamp - datetime.timedelta(days=1), share_token_address=spec.vault_address, denomination_token_address="0x" + "a" * 40 if spec == healthy else NATIVE_ASSET_ADDRESS)
    reader_path.write_bytes(pickle.dumps(states))
    VaultDatabase(rows=catalogue).write(metadata)
    scanned = []
    head = first + 1

    def numbered(calls: dict, start_block: int, **kwargs: object) -> tuple[multicall_batcher.CombinedEncodedCallResult]:
        """Return one sample, tracking which reader and block the writer chose."""
        selected = {state.vault.get_spec() for state in calls.values()}
        scanned.append((start_block, selected))
        observed_at = stamp + datetime.timedelta(hours=3 * (start_block - first))
        results = []
        for call, state in calls.items():
            spec = state.vault.get_spec()
            unit = 10**6 if spec == healthy else 10**18
            name = call.extra_data["function"]
            values = {"total_assets": 20_000 * unit, "total_supply": 10_000 * 10**6, "convertToAssets": 2 * unit, "maxDeposit": 20_000 * unit}
            results.append(multicall_batcher.EncodedCallResult(call, True, values[name].to_bytes(32), start_block, observed_at, state=state))
        return (multicall_batcher.CombinedEncodedCallResult(start_block, observed_at, results),)

    monkeypatch.setattr(scan_all_chains, "create_multi_provider_web3", lambda *args, **kwargs: web3)
    monkeypatch.setattr(scan_all_chains, "MultiProviderWeb3Factory", lambda *args, **kwargs: factory)
    monkeypatch.setattr(scan_all_chains, "get_almost_latest_block_number", lambda connection: head)
    monkeypatch.setattr(web3.eth, "get_block", lambda block: {"timestamp": int(stamp.replace(tzinfo=datetime.UTC).timestamp())})
    monkeypatch.setattr(scan_all_chains, "configure_hypersync_from_env", lambda *args, **kwargs: SimpleNamespace(hypersync_client=None))
    monkeypatch.setattr(scan_all_chains, "fetch_monad_historical_state_start_block", lambda web3, start_block, end_block, **kwargs: start_block)
    monkeypatch.setattr(historical, "fetch_monad_historical_state_start_block", lambda web3, start_block, end_block: start_block)
    monkeypatch.setattr(historical, "read_multicall_historical_stateful", numbered)
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        monkeypatch.setattr(scan_all_chains, "TokenDiskCache", lambda: cache)
        options = dict(rpc_url="https://rpc.example", max_workers=1, frequency="1h", vault_db_path=metadata, reader_state_path=reader_path, uncleaned_price_path=raw_path)
        success, metrics = scan_all_chains.scan_prices_for_chain(**options)
        assert success and metrics["rows_written"] == 1
        stage_a = pickle.loads(reader_path.read_bytes())
        assert stage_a[healthy]["last_block"] == first
        assert all(stage_a[spec] == states[spec] for spec in held)
        assert pq.read_table(raw_path, filters=[("address", "in", [spec.vault_address for spec in held])]).to_pylist() == before
        success, rejected = scan_all_chains.scan_prices_for_chain(**options, vault_addresses={held[0].vault_address})
        assert not success and "on hold for the Monad native price repair" in rejected["error"]
        assert scanned == [(first, {healthy})]

        # Backfilled observations are already present at the previous bulk
        # block. Release the two repaired readers with their old cursors.
        released = [spec.as_string_id() for spec in MONAD_NATIVE_REPAIR_VAULTS]
        write_publication_state(tmp_path / MONAD_NATIVE_RELEASE_FILE, {"version": 1, "released": released})
        head += 1
        success, _ = scan_all_chains.scan_prices_for_chain(**options)
        assert success
        assert scanned == [(first, {healthy}), (first + 1, {healthy, *MONAD_NATIVE_REPAIR_VAULTS})]
        stage_b = pickle.loads(reader_path.read_bytes())
        assert all(stage_b[spec]["last_block"] == first + 1 for spec in MONAD_NATIVE_REPAIR_VAULTS)
        assert stage_b[MONAD_UNVERIFIED_NATIVE_VAULT] == states[MONAD_UNVERIFIED_NATIVE_VAULT]
        assert pq.read_table(raw_path, filters=[("address", "in", [spec.vault_address for spec in held]), ("block_number", "=", first)]).to_pylist() == before


def test_mellow_native_eth_cold_and_restored_scan(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Value a reviewed Mellow vault and defer a vault sharing its native marker."""
    caplog.set_level(logging.INFO, logger=historical.__name__)
    factory, _, _ = recording_factory
    web3 = factory()
    reviewed = MELLOW_NATIVE_ETH_VAULTS[0]
    unreviewed = "0x03d0e76fdae41cda3f478b0ee9db64c48c903c2e"
    manager = "0xcd3c0f51798d1daa92fb192e57844ae6cee8a6c7"
    oracle = "0x" + "1" * 40
    fee_manager = "0x" + "2" * 40
    first = 26_639_172
    stamp = datetime.datetime(2026, 12, 24)
    raw_supply = 4 * 10**18
    report = eth_abi.encode(["(uint224,uint32,bool)"], [(8 * 10**17, 1_798_000_000, False)])

    for address in (reviewed, unreviewed):
        for signature, abi_type, value in (
            ("getAssetCount()", "uint256", 1),
            ("assetAt(uint256)", "address", NATIVE_ASSET_ADDRESS),
            ("shareManager()", "address", manager),
            ("oracle()", "address", oracle),
            ("feeManager()", "address", fee_manager),
        ):
            factory.direct_outputs[address, Web3.keccak(text=signature)[:4]] = (True, eth_abi.encode([abi_type], [value]))
    for signature, value in (("decimals()", 18), ("totalSupply()", raw_supply)):
        key = manager, Web3.keccak(text=signature)[:4]
        factory.direct_outputs[key] = factory.multicall_outputs[key] = (True, eth_abi.encode(["uint256"], [value]))
    factory.direct_outputs[oracle, Web3.keccak(text="getReport(address)")[:4]] = (True, report)

    def numbered(calls: dict, start_block: int, **_kwargs: object) -> tuple[multicall_batcher.CombinedEncodedCallResult]:
        """Run the real Mellow decoder on a recorded block payload."""
        observed_at = stamp + datetime.timedelta(hours=start_block - first)
        results = []
        for call, state in calls.items():
            name = call.extra_data["function"]
            assert call.extra_data["vault"].lower() == reviewed
            if name == "oracle_get_report":
                assert call.address.lower() == oracle
                assert eth_abi.decode(["address"], call.data[4:]) == (NATIVE_ASSET_ADDRESS,)
                output = report if start_block == first else eth_abi.encode(["(uint224,uint32,bool)"], [(5 * 10**17, 1_798_003_600, False)])
            elif name == "share_manager_total_supply":
                assert call.address.lower() == manager
                output = raw_supply.to_bytes(32)
            else:
                output = (5_000).to_bytes(32)
            results.append(multicall_batcher.EncodedCallResult(call, True, output, start_block, observed_at, state=state))
        return (multicall_batcher.CombinedEncodedCallResult(start_block, observed_at, results),)

    monkeypatch.setattr(historical, "read_multicall_historical_stateful", numbered)
    monkeypatch.setattr(web3.eth, "get_block", lambda block: {"timestamp": int(stamp.replace(tzinfo=datetime.UTC).timestamp()) + (block - first) * 3600})
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        marker_key = TokenDetails.generate_cache_key(1, NATIVE_ASSET_ADDRESS)
        cache[marker_key] = {"decimals": 6, "decimals_verified": True, "name": "Bad marker cache", "symbol": "USDC", "supply": 1}

        def make_vault(address: str) -> VaultBase:
            """Construct a fresh instance through the scanner's adapter factory."""
            vault = create_vault_instance(web3, address, {ERC4626Feature.mellow_like}, token_cache=cache)
            assert vault is not None
            vault.first_seen_at_block = first
            return vault

        cold = make_vault(reviewed)
        assert cold.fetch_nav(first) == Decimal(5)
        assert cold.denomination_token.export()["symbol"] == "ETH"
        assert cold.share_token.address.lower() == manager
        assert make_vault(unreviewed).denomination_token is None
        output_path = tmp_path / "prices.parquet"
        options = dict(output_fname=output_path, web3=web3, web3factory=factory, token_cache=cache, max_workers=1, step=1, allow_unavailable_price_tokens=True, enforce_live_freshness=True)
        initial = scan_historical_prices_to_parquet(**options, vaults=[make_vault(reviewed), make_vault(unreviewed)], reader_states={}, end_block=first + 1)
        # Mellow persists token addresses and relies on the shared chain
        # cursor. Model another Ethereum reader advancing it in the first run.
        states = initial["reader_states"]
        states[VaultSpec(1, "0x" + "7" * 40)] = {"last_block": first}
        resumed = scan_historical_prices_to_parquet(**options, vaults=[make_vault(reviewed), make_vault(unreviewed)], reader_states=states, end_block=first + 2)

        rows = pq.read_table(output_path).select(["address", "block_number", "share_price", "total_assets", "total_supply", "performance_fee"]).to_pylist()
        assert [row["address"] for row in rows] == [reviewed, reviewed]
        assert [row["block_number"] for row in rows] == [first, first + 1]
        assert [row["share_price"] for row in rows] == pytest.approx([1.25, 2.0])
        assert [row["total_assets"] for row in rows] == pytest.approx([5.0, 8.0])
        assert [row["total_supply"] for row in rows] == pytest.approx([4.0, 4.0])
        assert [row["performance_fee"] for row in rows] == pytest.approx([0.005, 0.005])
        state = resumed["reader_states"][VaultSpec(1, reviewed)]
        assert state["token_symbol"] == "ETH"
        ready = f"Mellow native denomination ready chain=1 vault={reviewed} symbol=ETH decimals=18"
        assert caplog.messages.count(ready) == 2
        assert VaultReaderState(make_vault(reviewed)).exchange_rate == Decimal(3_000)
        assert resumed["unavailable_price_tokens"] == {unreviewed: {"role": "denomination_token", "token": NATIVE_ASSET_ADDRESS}}
        assert manager in factory.call_targets and NATIVE_ASSET_ADDRESS not in factory.call_targets
        assert cache[marker_key]["decimals"] == 6

        # The marker in the share role must follow ERC-20 validation, even for
        # a reviewed deployment whose denomination uses the same address.
        del cache[marker_key]
        decimals = NATIVE_ASSET_ADDRESS, Web3.keccak(text="decimals()")[:4]
        factory.direct_outputs[decimals] = factory.multicall_outputs[decimals] = (False, b"")
        bad_state = {VaultSpec(1, reviewed): dict(state, share_token_address=Web3.to_checksum_address(NATIVE_ASSET_ADDRESS))}
        multicaller = VaultHistoricalReadMulticaller(web3factory=factory, supported_quote_tokens=None, token_cache=cache, max_workers=1)
        with pytest.raises(TokenDetailError, match="Unusable share_token scale"):
            multicaller.prepare_readers([make_vault(reviewed)], stateful=True, saved_states=bad_state)
        assert NATIVE_ASSET_ADDRESS in factory.call_targets


@pytest.mark.parametrize("recording_factory", [42161], indirect=True)
def test_mellow_native_eth_is_deferred_on_arbitrum(
    recording_factory: tuple[MultiProviderWeb3Factory, RPCRequestStats, list[str]],
    tmp_path: Path,
) -> None:
    """Do not resolve the Ethereum deployment's marker on a different chain."""
    factory, _, _ = recording_factory
    web3 = factory()
    address = MELLOW_NATIVE_ETH_VAULTS[0]
    manager = "0xcd3c0f51798d1daa92fb192e57844ae6cee8a6c7"
    factory.direct_outputs[address, Web3.keccak(text="getAssetCount()")[:4]] = (True, eth_abi.encode(["uint256"], [1]))
    factory.direct_outputs[address, Web3.keccak(text="assetAt(uint256)")[:4]] = (True, eth_abi.encode(["address"], [NATIVE_ASSET_ADDRESS]))
    factory.direct_outputs[address, Web3.keccak(text="shareManager()")[:4]] = (True, eth_abi.encode(["address"], [manager]))
    with closing(TokenDiskCache(tmp_path / "tokens.sqlite")) as cache:
        marker_key = TokenDetails.generate_cache_key(42161, NATIVE_ASSET_ADDRESS)
        cache[marker_key] = {"decimals": 18, "decimals_verified": True, "name": "Bad marker cache", "symbol": "ETH", "supply": 1}
        vault = create_vault_instance(web3, address, {ERC4626Feature.mellow_like}, token_cache=cache)
        assert vault is not None
        assert vault.denomination_token is None
        multicaller = VaultHistoricalReadMulticaller(web3factory=factory, supported_quote_tokens=None, token_cache=cache, max_workers=1)
        with pytest.raises(TokenDetailError, match="Unusable denomination_token scale"):
            multicaller.prepare_readers([vault], stateful=True)
    assert NATIVE_ASSET_ADDRESS not in factory.call_targets
