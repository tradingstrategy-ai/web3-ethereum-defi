"""Tests for GMX catalogue reconciliation into the common metadata database."""

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import logging
import eth_abi
import pytest
from eth_typing import HexAddress
from eth_utils import to_checksum_address
from requests.exceptions import ConnectionError as RequestsConnectionError
from web3 import HTTPProvider, Web3

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.classification import create_vault_instance
from eth_defi.erc_4626.scan import create_vault_scan_record
from eth_defi.event_reader.multicall_batcher import MULTICALL_DEPLOY_ADDRESS, MulticallStateProblem
from eth_defi.gmx import vault_sync
from eth_defi.gmx.contracts import get_contract_addresses
from eth_defi.gmx.keys import is_glv_market_disabled_key, is_market_disabled_key
from eth_defi.gmx.vault_catalog import GMXVaultProduct
from eth_defi.gmx.vault_sync import fetch_and_sync_gmx_vault_catalogue, mark_gmx_vault_rows_amm_pool_like
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.flag import GMX_SINGLE_SIDED_USDC_NOTE
from eth_defi.vault.rpc_batch import is_metadata_snapshot_compatible
from eth_defi.vault.vaultdb import VaultDatabase

GM_TOKEN = to_checksum_address("0x1000000000000000000000000000000000000001")
INDEX_TOKEN = to_checksum_address("0x2000000000000000000000000000000000000001")
LONG_TOKEN = to_checksum_address("0x2000000000000000000000000000000000000002")
SHORT_TOKEN = to_checksum_address("0x2000000000000000000000000000000000000003")
FIRST_CATALOGUE_BLOCK = 123
RETAINED_GMX_ROWS = 2


def test_fetch_and_sync_gmx_vault_catalogue_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Repeated catalogue refreshes preserve the original first-seen block."""

    product = GMXVaultProduct(
        chain_id=42161,
        token_address=GM_TOKEN,
        product_type="gm",
        symbol="GM",
        name="GMX market",
        decimals=18,
        component_addresses=(GM_TOKEN, INDEX_TOKEN, LONG_TOKEN, SHORT_TOKEN),
        accepted_deposit_tokens=(LONG_TOKEN, SHORT_TOKEN),
        is_enabled=True,
    )
    web3 = SimpleNamespace(
        eth=SimpleNamespace(
            chain_id=42161,
            block_number=456,
            get_block=lambda block_number: {"timestamp": 1_700_000_000 + block_number},
        ),
    )
    monkeypatch.setattr(vault_sync, "fetch_gmx_v2_vault_products", lambda *_args, **_kwargs: iter((product,)))
    monkeypatch.setattr(
        vault_sync,
        "_fetch_token_symbol",
        lambda _web3, _chain_id, address, _token_cache: {
            INDEX_TOKEN: "DOGE",
            LONG_TOKEN: "WBTC",
            SHORT_TOKEN: "USDC",
        }[address],
    )
    monkeypatch.setattr(vault_sync, "get_tokens_metadata_dict", lambda _chain: {INDEX_TOKEN: {"symbol": "DOGE"}})
    monkeypatch.setattr(
        vault_sync,
        "create_vault_scan_record",
        lambda _web3, detection, _block_number, _token_cache, **_kwargs: {
            "_detection_data": detection,
            "features": set(detection.features),
            "Name": "GMX market",
            "Protocol": "GMX",
            "Denomination": "USD",
        },
    )
    glv = replace(product, product_type="glv")
    assert (
        vault_sync._format_gmx_product_name(
            glv,
            long_token_symbol="WBTC",
            short_token_symbol="USDC",
            market_labels={GM_TOKEN.lower(): "DOGE/USD"},
        )
        == "GLV [WBTC-USDC]"
    )
    assert vault_sync._features_for_product(glv) == {
        ERC4626Feature.gmx_glv,
        ERC4626Feature.amm_pool_like,
        ERC4626Feature.share_price_equivalence,
    }
    vault_db = VaultDatabase()

    first = fetch_and_sync_gmx_vault_catalogue(web3=web3, vault_db=vault_db, token_cache={}, block_number=FIRST_CATALOGUE_BLOCK)
    legacy_detection = replace(
        vault_db.rows[VaultSpec(42161, GM_TOKEN)]["_detection_data"],
        features={ERC4626Feature.gmx_gm, ERC4626Feature.share_price_equivalence},
    )
    vault_db.rows[VaultSpec(42161, GM_TOKEN)]["_detection_data"] = legacy_detection
    vault_db.rows[VaultSpec(42161, GM_TOKEN)]["features"] = set(legacy_detection.features)
    vault_db.rows[VaultSpec(42161, GM_TOKEN)]["_manual_enrichment"] = "keep me"
    vault_db.rows[VaultSpec(42161, GM_TOKEN)]["_short_description"] = "Remove me"
    vault_db.rows[VaultSpec(42161, GM_TOKEN)]["_notes"] = "Replace me"
    vault_db.rows[VaultSpec(42161, GM_TOKEN)]["_deposits_open"] = False
    monkeypatch.setattr(
        vault_sync,
        "create_vault_scan_record",
        lambda _web3, detection, _block_number, _token_cache, **_kwargs: {
            "_detection_data": detection,
            "features": set(detection.features),
            "Name": "<broken: temporary RPC failure>",
            "Protocol": "<unknown>",
            "Denomination": None,
        },
    )
    second = fetch_and_sync_gmx_vault_catalogue(web3=web3, vault_db=vault_db, token_cache={}, block_number=456)
    row_after_failed_refresh = vault_db.rows[VaultSpec(42161, GM_TOKEN)]
    assert row_after_failed_refresh["Name"] == "GM DOGE [WBTC-USDC]"
    assert row_after_failed_refresh["Protocol"] == "GMX"
    assert row_after_failed_refresh["Denomination"] == "USDC"
    assert row_after_failed_refresh["Link"] == f"https://app.gmx.io/#/pools/details?market={GM_TOKEN.lower()}&operation=Deposit&chainId=42161"
    assert row_after_failed_refresh["_notes"] == GMX_SINGLE_SIDED_USDC_NOTE
    assert row_after_failed_refresh["_short_description"] is None
    description = row_after_failed_refresh["_description"]
    assert "**Index market:** DOGE/USD" in description
    assert "**Long backing token:** WBTC" in description
    assert "**Short backing token:** USDC" in description
    assert row_after_failed_refresh["_deposits_open"] is None
    assert row_after_failed_refresh["_manual_enrichment"] == "keep me"
    assert row_after_failed_refresh["features"] == {
        ERC4626Feature.gmx_gm,
        ERC4626Feature.amm_pool_like,
        ERC4626Feature.share_price_equivalence,
    }

    monkeypatch.setattr(vault_sync, "fetch_gmx_v2_vault_products", lambda *_args, **_kwargs: iter((replace(product, is_enabled=False),)))
    monkeypatch.setattr(
        vault_sync,
        "create_vault_scan_record",
        lambda _web3, detection, _block_number, _token_cache, **_kwargs: {
            "_detection_data": detection,
            "features": set(detection.features),
            "Name": "GMX market refreshed",
            "Protocol": "GMX",
            "Denomination": "USD",
        },
    )
    third = fetch_and_sync_gmx_vault_catalogue(web3=web3, vault_db=vault_db, token_cache={}, block_number=789)

    row = vault_db.rows[VaultSpec(42161, GM_TOKEN)]
    detection = row["_detection_data"]
    assert first.inserted == 1
    assert second.inserted == 0
    assert second.updated == 1
    assert third.inserted == 0
    assert third.updated == 1
    assert row["_manual_enrichment"] == "keep me"
    assert detection.first_seen_at_block == FIRST_CATALOGUE_BLOCK
    assert detection.address == GM_TOKEN.lower()
    assert detection.features == {
        ERC4626Feature.gmx_gm,
        ERC4626Feature.amm_pool_like,
        ERC4626Feature.share_price_equivalence,
    }
    assert row["_gmx_component_addresses"] == tuple(address.lower() for address in product.component_addresses)
    assert row["_gmx_enabled"] is False
    assert row["_deposit_closed_reason"] == "GMX product disabled"
    assert row["_deposits_open"] is False

    healthy_name = row["Name"]
    healthy_description = row["_description"]
    registry_reads = (Mock(side_effect=ValueError("temporary GMX API outage")), Mock(return_value={}))
    for block_number, read_registry in enumerate(registry_reads, start=790):
        monkeypatch.setattr(vault_sync, "get_tokens_metadata_dict", read_registry)
        refreshed = fetch_and_sync_gmx_vault_catalogue(web3=web3, vault_db=vault_db, token_cache={}, block_number=block_number)
        assert refreshed.updated == 1
        refreshed_row = vault_db.rows[VaultSpec(42161, GM_TOKEN)]
        assert refreshed_row["Name"] == healthy_name
        assert refreshed_row["_description"] == healthy_description


def test_disambiguate_gmx_product_names_adds_short_stable_suffix() -> None:
    """Duplicate index-plus-backing-pair labels remain unique and compact."""

    second_market = to_checksum_address("0x1000000000000000000000000000000000000002")
    names = vault_sync._disambiguate_gmx_product_names(
        {
            GM_TOKEN.lower(): "GM DOGE [WETH-USDC]",
            second_market.lower(): "GM DOGE [WETH-USDC]",
        }
    )

    assert names == {
        GM_TOKEN.lower(): "GM DOGE [WETH-USDC] · 0001",
        second_market.lower(): "GM DOGE [WETH-USDC] · 0002",
    }


def test_mark_gmx_vault_rows_amm_pool_like_updates_retained_products() -> None:
    """Retained and legacy GMX rows receive the shared feature without Reader access."""

    first_seen_at = vault_sync.native_datetime_utc_now()
    gm_detection = vault_sync.ERC4262VaultDetection(
        chain=42161,
        address=GM_TOKEN.lower(),
        first_seen_at_block=FIRST_CATALOGUE_BLOCK,
        first_seen_at=first_seen_at,
        features={ERC4626Feature.gmx_gm, ERC4626Feature.share_price_equivalence},
        updated_at=first_seen_at,
        deposit_count=0,
        redeem_count=0,
    )
    glv_token = to_checksum_address("0x1000000000000000000000000000000000000004")
    glv_detection = replace(
        gm_detection,
        address=glv_token.lower(),
        features={ERC4626Feature.gmx_glv, ERC4626Feature.share_price_equivalence},
    )
    non_gmx_detection = replace(
        gm_detection,
        address=to_checksum_address("0x1000000000000000000000000000000000000005").lower(),
        features={ERC4626Feature.erc_7540_like},
    )
    vault_db = VaultDatabase(
        rows={
            VaultSpec(42161, GM_TOKEN): {"Protocol": "GMX", "features": set(gm_detection.features), "_detection_data": gm_detection},
            VaultSpec(42161, glv_token): {"Protocol": "GMX", "features": set(glv_detection.features), "_detection_data": glv_detection},
            VaultSpec(42161, non_gmx_detection.address): {"Protocol": "Other", "features": set(non_gmx_detection.features), "_detection_data": non_gmx_detection},
        }
    )

    assert mark_gmx_vault_rows_amm_pool_like(vault_db, chain_ids={42161}) == RETAINED_GMX_ROWS
    assert mark_gmx_vault_rows_amm_pool_like(vault_db, chain_ids={42161}) == 0
    for spec in (VaultSpec(42161, GM_TOKEN), VaultSpec(42161, glv_token)):
        row = vault_db.rows[spec]
        assert ERC4626Feature.amm_pool_like in row["features"]
        assert row["features"] == row["_detection_data"].features
    assert ERC4626Feature.amm_pool_like not in vault_db.rows[VaultSpec(42161, non_gmx_detection.address)]["features"]


def test_format_gmx_glv_description_explains_all_supported_markets() -> None:
    """GLV descriptions identify the aggregate's markets and both backing tokens."""

    second_market = to_checksum_address("0x1000000000000000000000000000000000000002")
    product = GMXVaultProduct(
        chain_id=42161,
        token_address=GM_TOKEN,
        product_type="glv",
        symbol="GLV",
        name="GMX liquidity vault",
        decimals=18,
        component_addresses=(GM_TOKEN, LONG_TOKEN, SHORT_TOKEN, GM_TOKEN, second_market),
        accepted_deposit_tokens=(LONG_TOKEN, SHORT_TOKEN),
        is_enabled=True,
    )

    description = vault_sync._format_gmx_product_description(
        product,
        long_token_symbol="WETH",
        short_token_symbol="USDC",
        market_labels={GM_TOKEN.lower(): "ETH/USD", second_market.lower(): "DOGE/USD"},
    )

    assert "Liquidity providers supply WETH and USDC" in description
    assert "allocates the supplied liquidity across its compatible GM markets" in description
    assert "- **Supported index markets:** ETH/USD, DOGE/USD" in description
    assert "- **Long backing token:** WETH — backs and settles profitable long positions." in description
    assert "- **Short backing token:** USDC — backs and settles profitable short positions." in description


def test_format_gmx_tradfi_description_explains_synthetic_exposure() -> None:
    """TradFi pools make clear that they do not custody the referenced asset."""

    product = GMXVaultProduct(
        chain_id=42161,
        token_address=GM_TOKEN,
        product_type="gm",
        symbol="GM",
        name="GMX gold market",
        decimals=18,
        component_addresses=(GM_TOKEN, INDEX_TOKEN, LONG_TOKEN, SHORT_TOKEN),
        accepted_deposit_tokens=(LONG_TOKEN, SHORT_TOKEN),
        is_enabled=True,
    )

    description = vault_sync._format_gmx_product_description(
        product,
        long_token_symbol="WETH",
        short_token_symbol="USDC",
        market_labels={GM_TOKEN.lower(): "GOLD/USD"},
    )

    assert "synthetic exposure to the GOLD/USD reference price" in description
    assert "does not hold the underlying real-world asset or financial instrument" in description


def test_format_gmx_single_token_description_explains_shared_backing_token() -> None:
    """Single-token pools do not misleadingly describe the same token twice."""

    product = GMXVaultProduct(
        chain_id=42161,
        token_address=GM_TOKEN,
        product_type="gm",
        symbol="GM",
        name="GMX ETH market",
        decimals=18,
        component_addresses=(GM_TOKEN, INDEX_TOKEN, LONG_TOKEN, LONG_TOKEN),
        accepted_deposit_tokens=(LONG_TOKEN, LONG_TOKEN),
        is_enabled=True,
    )

    description = vault_sync._format_gmx_product_description(
        product,
        long_token_symbol="WETH",
        short_token_symbol="WETH",
        market_labels={GM_TOKEN.lower(): "ETH/USD"},
    )

    assert "Liquidity providers supply WETH to provide liquidity" in description
    assert "- **Long and short backing token:** WETH" in description
    assert "Long backing token" not in description
    assert (
        vault_sync._format_gmx_product_name(
            product,
            long_token_symbol="WETH",
            short_token_symbol="WETH",
            market_labels={GM_TOKEN.lower(): "ETH/USD"},
        )
        == "GM ETH [WETH-WETH]"
    )


def test_format_gmx_swap_pool_has_no_fabricated_index_market() -> None:
    """Swap-only GM pools use token roles rather than perpetual-market roles."""

    product = GMXVaultProduct(
        chain_id=42161,
        token_address=GM_TOKEN,
        product_type="gm",
        symbol="GM",
        name="GMX swap pool",
        decimals=18,
        component_addresses=(GM_TOKEN, vault_sync.GMX_ZERO_ADDRESS, LONG_TOKEN, SHORT_TOKEN),
        accepted_deposit_tokens=(LONG_TOKEN, SHORT_TOKEN),
        is_enabled=True,
    )

    description = vault_sync._format_gmx_product_description(
        product,
        long_token_symbol="USDC",
        short_token_symbol="USDT",
        market_labels={},
    )

    assert description.startswith("Liquidity providers supply USDC and USDT to provide liquidity for GMX token swaps.")
    assert "- **Activity:** Swap-only market — this pool has no index market and does not back perpetual positions." in description
    assert "- **First pool token:** USDC" in description
    assert "- **Second pool token:** USDT" in description
    assert "Index market" not in description
    assert (
        vault_sync._format_gmx_product_name(
            product,
            long_token_symbol="USDC",
            short_token_symbol="USDT",
            market_labels={},
        )
        == "GM swap [USDC-USDT]"
    )


def test_build_market_labels_uses_onchain_index_symbols_without_sdk_suffix() -> None:
    """Single-token GM pools retain their actual index symbol in catalogue names."""

    product = GMXVaultProduct(
        chain_id=42161,
        token_address=GM_TOKEN,
        product_type="gm",
        symbol="GM",
        name="GMX single-token ETH market",
        decimals=18,
        component_addresses=(GM_TOKEN, INDEX_TOKEN, LONG_TOKEN, LONG_TOKEN),
        accepted_deposit_tokens=(LONG_TOKEN, LONG_TOKEN),
        is_enabled=True,
    )

    assert vault_sync._build_market_labels((product,), {INDEX_TOKEN.lower(): {"symbol": "ETH"}}) == {GM_TOKEN.lower(): "ETH/USD"}


def test_build_market_labels_preserves_wsteth_market_identity() -> None:
    """The wstETH/USDe GM market is not published as an ETH market."""

    product = GMXVaultProduct(
        chain_id=42161,
        token_address="0x0Cf1fb4d1FF67A3D8Ca92c9d6643F8F9be8e03E5",
        product_type="gm",
        symbol="GM",
        name="GMX wstETH market",
        decimals=18,
        component_addresses=("0x0Cf1fb4d1FF67A3D8Ca92c9d6643F8F9be8e03E5", INDEX_TOKEN, LONG_TOKEN, SHORT_TOKEN),
        accepted_deposit_tokens=(LONG_TOKEN, SHORT_TOKEN),
        is_enabled=True,
    )

    assert vault_sync._build_market_labels((product,), {INDEX_TOKEN.lower(): {"symbol": "ETH"}}) == {product.token_address.lower(): "wstETH/USD"}


def test_unresolved_index_label_preserves_existing_perpetual_metadata() -> None:
    """A partial registry result does not make a perpetual GM pool look like a swap pool."""

    perpetual = GMXVaultProduct(
        chain_id=42161,
        token_address=GM_TOKEN,
        product_type="gm",
        symbol="GM",
        name="GMX market",
        decimals=18,
        component_addresses=(GM_TOKEN, INDEX_TOKEN, LONG_TOKEN, SHORT_TOKEN),
        accepted_deposit_tokens=(LONG_TOKEN, SHORT_TOKEN),
        is_enabled=True,
    )
    swap = replace(perpetual, component_addresses=(GM_TOKEN, vault_sync.GMX_ZERO_ADDRESS, LONG_TOKEN, SHORT_TOKEN))

    assert vault_sync._has_unresolved_index_label(perpetual, {GM_TOKEN.lower(): None})
    assert not vault_sync._has_unresolved_index_label(swap, {})


BATCH_BLOCK = 536_147_188
NEXT_BATCH_BLOCK = 536_247_486
GM_TOKEN_2 = to_checksum_address("0x1000000000000000000000000000000000000002")
NEW_GM_TOKEN = to_checksum_address("0x1000000000000000000000000000000000000003")
GLV_TOKEN = to_checksum_address("0x3000000000000000000000000000000000000004")
EMPTY_GLV_TOKEN = to_checksum_address("0x3000000000000000000000000000000000000005")
TOTAL_SUPPLY = Web3.keccak(text="totalSupply()")[:4]
GET_BOOL = Web3.keccak(text="getBool(bytes32)")[:4]
MULTICALL = Web3.keccak(text="tryBlockAndAggregate(bool,(address,bytes)[])")[:4]


@pytest.fixture
def recording_catalogue_rpc(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Serve two Arbitrum catalogue states and record physical calls and subcalls."""
    provider = HTTPProvider("https://rpc.example")
    state = SimpleNamespace(web3=Web3(provider), aggregates=[], direct=[], failure=None)
    addresses = get_contract_addresses("arbitrum")
    market_flag = is_market_disabled_key(GM_TOKEN)
    glv_flag = is_glv_market_disabled_key(GLV_TOKEN, GM_TOKEN)
    disabled_glv_flag = is_glv_market_disabled_key(GLV_TOKEN, GM_TOKEN_2)

    def serve_call(address: HexAddress, data: bytes, block: str) -> bytes:
        """Encode a Reader, DataStore or ERC-20 response for the requested state."""
        selector = data[:4]
        if selector == Web3.keccak(text="getMarkets(address,uint256,uint256)")[:4]:
            assert address.lower() == addresses.syntheticsreader.lower()
            datastore, start, end = eth_abi.decode(["address", "uint256", "uint256"], data[4:])
            assert datastore == addresses.datastore.lower()
            markets = [GM_TOKEN, GM_TOKEN_2] if block == hex(BATCH_BLOCK) else [GM_TOKEN, GM_TOKEN_2, NEW_GM_TOKEN]
            return eth_abi.encode(["(address,address,address,address)[]"], [[(market, INDEX_TOKEN, LONG_TOKEN, SHORT_TOKEN) for market in markets[start:end]]])
        if selector == Web3.keccak(text="getGlvInfoList(address,uint256,uint256)")[:4]:
            assert address.lower() == addresses.glvreader.lower()
            datastore, start, end = eth_abi.decode(["address", "uint256", "uint256"], data[4:])
            assert datastore == addresses.datastore.lower()
            glvs = [((GLV_TOKEN, LONG_TOKEN, SHORT_TOKEN), [GM_TOKEN, GM_TOKEN_2]), ((EMPTY_GLV_TOKEN, LONG_TOKEN, SHORT_TOKEN), [])]
            return eth_abi.encode(["((address,address,address),address[])[]"], [glvs[start:end]])
        if selector == GET_BOOL:
            assert address.lower() == addresses.datastore.lower()
            disabled = data[4:] == disabled_glv_flag or (block == hex(NEXT_BATCH_BLOCK) and data[4:] in {market_flag, glv_flag})
            return eth_abi.encode(["bool"], [disabled])
        if selector == TOTAL_SUPPLY:
            quantities = {hex(BATCH_BLOCK): 11, hex(NEXT_BATCH_BLOCK): 21, "latest": 999}
            units = 0 if address.lower() == EMPTY_GLV_TOKEN.lower() else quantities[block] + int(address[-1], 16)
            return eth_abi.encode(["uint256"], [units * 10**6])
        if selector == Web3.keccak(text="decimals()")[:4]:
            return eth_abi.encode(["uint8"], [6])
        assert selector in {Web3.keccak(text="symbol()")[:4], Web3.keccak(text="name()")[:4]}
        symbol = "WBTC" if address.lower() == LONG_TOKEN.lower() else "USDC" if address.lower() == SHORT_TOKEN.lower() else f"GMX-{address[-1]}"
        return eth_abi.encode(["string"], [symbol])

    def make_request(method: str, params: list) -> dict:
        """Return JSON-RPC envelopes and inject failures into selected aggregates."""
        if method == "eth_chainId":
            result = hex(42161)
        elif method == "eth_getBlockByNumber":
            result = {"timestamp": hex(1_700_000_000 + int(params[0], 16))}
        else:
            assert method == "eth_call"
            transaction, block = params
            address = transaction["to"].lower()
            data = bytes.fromhex(transaction["data"][2:])
            if address == MULTICALL_DEPLOY_ADDRESS.lower():
                assert data[:4] == MULTICALL
                require_success, calls = eth_abi.decode(["bool", "(address,bytes)[]"], data[4:])
                assert require_success is False
                state.aggregates.append((block, calls))
                outputs = [(True, serve_call(target, calldata, block)) for target, calldata in calls]
                for i, (target, calldata) in enumerate(calls):
                    if calldata == GET_BOOL + is_market_disabled_key(GM_TOKEN_2):
                        outputs[i] = (True, eth_abi.encode(["uint256"], [2]))
                    if calldata == TOTAL_SUPPLY and target == GM_TOKEN_2.lower():
                        outputs[i] = (False, b"")
                    if calldata == TOTAL_SUPPLY and target == GLV_TOKEN.lower():
                        outputs[i] = (True, b"")
                if calls[-1] == (EMPTY_GLV_TOKEN.lower(), TOTAL_SUPPLY):
                    if state.failure == "transport":
                        message = "GMX supply aggregate connection lost"
                        raise RequestsConnectionError(message)
                    if state.failure == "truncated":
                        outputs.pop()
                # Arbitrum's EVM block.number can be an unrelated L1 block.
                payload = eth_abi.encode(["uint256", "bytes32", "(bool,bytes)[]"], [25_000_000, bytes(32), outputs])
            else:
                state.direct.append((block, address, data))
                payload = serve_call(address, data, block)
            result = "0x" + payload.hex()
        return {"jsonrpc": "2.0", "id": 1, "result": result}

    monkeypatch.setattr(provider, "make_request", make_request)
    monkeypatch.setattr(vault_sync, "get_tokens_metadata_dict", lambda _chain: {INDEX_TOKEN: {"symbol": "DOGE"}})
    monkeypatch.setenv("MULTICALL_BATCH_SIZE", "2")
    return state


def test_catalogue_batches_pinned_flags_and_supply_across_refreshes(recording_catalogue_rpc: SimpleNamespace, caplog: pytest.LogCaptureFixture) -> None:
    """Keep disabled, zero-supply and new products while refreshing at each block."""
    rpc = recording_catalogue_rpc
    db = VaultDatabase()
    cache = {}

    with caplog.at_level(logging.INFO, logger="eth_defi.gmx"):
        first = fetch_and_sync_gmx_vault_catalogue(web3=rpc.web3, vault_db=db, token_cache=cache, block_number=BATCH_BLOCK, max_workers=1)
    assert f"GMX catalogue batch chain=42161 block={BATCH_BLOCK} method=getBool subcalls=2 usable=1 direct_fallbacks=1" in caplog.messages
    assert f"GMX V2 catalogue sync chain=42161 block={BATCH_BLOCK} products=4 inserted=4 updated=0 batched_supplies=2" in caplog.messages

    assert (first.products, first.inserted, first.updated) == (4, 4, 0)
    assert [len(calls) for _, calls in rpc.aggregates] == [2, 2, 2]
    assert {block for block, _ in rpc.aggregates} == {hex(BATCH_BLOCK)}
    assert [(address, data) for block, address, data in rpc.direct if block != "latest" and data[:4] == TOTAL_SUPPLY] == [(GM_TOKEN_2.lower(), TOTAL_SUPPLY), (GLV_TOKEN.lower(), TOTAL_SUPPLY)]
    assert [data[4:] for _, _, data in rpc.direct if data[:4] == GET_BOOL] == [is_market_disabled_key(GM_TOKEN_2), is_glv_market_disabled_key(GLV_TOKEN, GM_TOKEN)]
    assert ("latest", GM_TOKEN.lower(), TOTAL_SUPPLY) in rpc.direct  # Cold token metadata supplies different units.
    gm_row = db.rows[VaultSpec(42161, GM_TOKEN)]
    assert gm_row["Shares"] == Decimal(12)
    assert gm_row["_gmx_enabled"] is True
    assert db.rows[VaultSpec(42161, GLV_TOKEN)]["Shares"] == Decimal(15)
    empty_glv = db.rows[VaultSpec(42161, EMPTY_GLV_TOKEN)]
    assert empty_glv["Shares"] == Decimal(0)
    assert empty_glv["_gmx_enabled"] is False

    rpc.direct.clear()
    rpc.aggregates.clear()
    second = fetch_and_sync_gmx_vault_catalogue(web3=rpc.web3, vault_db=db, token_cache=cache, block_number=NEXT_BATCH_BLOCK, max_workers=1)

    assert (second.inserted, second.updated) == (1, 4)
    assert [len(calls) for _, calls in rpc.aggregates] == [2, 1, 2, 2, 1]
    assert {block for block, _ in rpc.aggregates} == {hex(NEXT_BATCH_BLOCK)}
    assert {block for block, _, _ in rpc.direct} == {"latest", hex(NEXT_BATCH_BLOCK)}
    gm_row = db.rows[VaultSpec(42161, GM_TOKEN)]
    assert gm_row["Shares"] == Decimal(22)
    assert gm_row["_deposit_closed_reason"] == "GMX product disabled"
    assert gm_row["_detection_data"].first_seen_at_block == BATCH_BLOCK
    glv_row = db.rows[VaultSpec(42161, GLV_TOKEN)]
    assert glv_row["Shares"] == Decimal(25)
    assert glv_row["_gmx_enabled"] is False
    new_row = db.rows[VaultSpec(42161, NEW_GM_TOKEN)]
    assert new_row["Shares"] == Decimal(24)
    assert new_row["_detection_data"].first_seen_at_block == NEXT_BATCH_BLOCK


@pytest.mark.parametrize(("failure", "error"), [("truncated", MulticallStateProblem), ("transport", RequestsConnectionError)])
def test_bad_supply_aggregate_aborts_before_row_updates(recording_catalogue_rpc: SimpleNamespace, failure: str, error: type[Exception]) -> None:
    """Reject the entire refresh if an aggregate cannot identify each result."""
    rpc = recording_catalogue_rpc
    rpc.failure = failure
    db = VaultDatabase()

    with pytest.raises(error):
        fetch_and_sync_gmx_vault_catalogue(web3=rpc.web3, vault_db=db, token_cache={}, block_number=BATCH_BLOCK, max_workers=1)

    assert db.rows == {}
    assert [len(calls) for _, calls in rpc.aggregates] == [2, 2, 2]
    assert not any(block == hex(BATCH_BLOCK) and data == TOTAL_SUPPLY for block, _, data in rpc.direct)


def test_scan_record_ignores_supply_from_different_source(recording_catalogue_rpc: SimpleNamespace) -> None:
    """Check snapshot identity, then exercise the stale-block fallback."""
    now = native_datetime_utc_now()
    detection = vault_sync.ERC4262VaultDetection(
        chain=42161,
        address=GM_TOKEN.lower(),
        first_seen_at_block=BATCH_BLOCK,
        first_seen_at=now,
        features={ERC4626Feature.gmx_gm},
        updated_at=now,
        deposit_count=0,
        redeem_count=0,
    )
    snapshot = {"chain": 42161, "vault": GM_TOKEN.lower(), "adapter": "GMXMarketVault", "block": BATCH_BLOCK, "totalSupply": 777_000_000}
    rpc = recording_catalogue_rpc
    vault = create_vault_instance(rpc.web3, detection.address, detection.features, token_cache={})
    assert is_metadata_snapshot_compatible(vault, snapshot, BATCH_BLOCK)
    assert not is_metadata_snapshot_compatible(vault, {**snapshot, "chain": 43114}, BATCH_BLOCK)
    assert not is_metadata_snapshot_compatible(vault, {**snapshot, "vault": GM_TOKEN_2.lower()}, BATCH_BLOCK)
    assert not is_metadata_snapshot_compatible(vault, {**snapshot, "adapter": "GMXLiquidityVault"}, BATCH_BLOCK)
    assert not is_metadata_snapshot_compatible(vault, {**snapshot, "block": float(BATCH_BLOCK)}, BATCH_BLOCK)

    record = create_vault_scan_record(rpc.web3, detection, BATCH_BLOCK, {}, metadata_snapshot={**snapshot, "block": NEXT_BATCH_BLOCK})

    assert record["Shares"] == Decimal(12)
    assert (hex(BATCH_BLOCK), GM_TOKEN.lower(), TOTAL_SUPPLY) in rpc.direct
