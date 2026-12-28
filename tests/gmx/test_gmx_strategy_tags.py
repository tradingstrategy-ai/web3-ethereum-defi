"""Stablecoin AMM classifications for GMX pools, their migration and the GLV [USDG-USDG] copy."""

import datetime
import json
from types import SimpleNamespace

import pandas as pd
import pytest
from eth_typing import HexAddress
from eth_utils import to_checksum_address

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.gmx import vault_sync
from eth_defi.gmx.vault import GMXLiquidityVault, GMXMarketVault
from eth_defi.gmx.vault_catalog import GMXVaultProduct
from eth_defi.gmx.vault_sync import fetch_and_sync_gmx_vault_catalogue
from eth_defi.research.vault_metrics import calculate_hourly_returns_for_all_vaults, calculate_lifetime_metrics, export_lifetime_row
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.fee import FeeData, VaultFeeMode
from eth_defi.vault.handwritten_metadata import GMX_VAULT_METADATA
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.repairs.strategy_tags import resolve_strategy_tags

#: Frozen expectations for swap-only stablecoin GM pools.
SWAP_TAGS = {StrategyTag.amm_stablecoin, StrategyTag.liquidity_provider, StrategyTag.market_making, StrategyTag.market_making_amm}

#: Frozen expectations for the USDG-backed GLV, which also backs perpetual traders.
GLV_TAGS = SWAP_TAGS | {StrategyTag.perpetual_futures}

#: Reviewed deployments: chain, address, adapter feature and expected tags.
REVIEWED = (
    (42161, "0x4cd5a94a30876320ac65f2e192493ee476f13866", ERC4626Feature.gmx_glv, GLV_TAGS),
    (42161, "0x408e8e83d4b8ac4bdeffdf896b49268a5fe5ef44", ERC4626Feature.gmx_gm, SWAP_TAGS),
    (43114, "0xf3652eba45dc761e7add4091627d5cda21f61613", ERC4626Feature.gmx_gm, SWAP_TAGS),
)

#: GM HYPE [USDG-USDG]: stablecoin-backed, but concentrated single-market trader risk.
EXCLUDED_SINGLE_MARKET = (42161, "0x162c091263fbb3dfaf1d55dcc979533eb341da5f")


def _vault(chain: int, address: str, feature: ERC4626Feature) -> GMXMarketVault | GMXLiquidityVault:
    """Create a GMX adapter without RPC access for accessor checks.

    :param chain: Deployment chain.
    :param address: Share-token address, deliberately upper-cased.
    :param feature: GM or GLV adapter feature.
    :return: Adapter with only its deployment identity set.
    """
    vault = object.__new__(GMXLiquidityVault if feature == ERC4626Feature.gmx_glv else GMXMarketVault)
    vault.spec = VaultSpec(chain, HexAddress(address.upper()))
    return vault


def _row(spec: VaultSpec, feature: ERC4626Feature, tags: set[StrategyTag] | None) -> dict:
    """Create a persisted GMX row with preservation sentinels.

    :param spec: Deployment identity.
    :param feature: GM or GLV adapter feature.
    :param tags: Previously persisted strategy tags.
    :return: A row with independently observable unrelated fields.
    """
    timestamp = datetime.datetime(2026, 11, 12)  # noqa: DTZ001 - Persisted timestamps are naive UTC.
    detection = ERC4262VaultDetection(chain=spec.chain_id, address=spec.vault_address, first_seen_at_block=1, first_seen_at=timestamp, features={feature, ERC4626Feature.amm_pool_like}, updated_at=timestamp, deposit_count=1, redeem_count=1)
    return {"Protocol": "GMX", "_detection_data": detection, "_description": "Preserve description", "_flags": {"liquidity_provision"}, "_strategy_tags": tags}


@pytest.mark.parametrize(("chain", "address", "feature", "expected"), REVIEWED)
def test_reviewed_gmx_stablecoin_tags(chain: int, address: str, feature: ERC4626Feature, expected: set[StrategyTag]) -> None:
    """The adapter and the persisted-tag resolver agree on representative pools.

    :param chain: Deployment chain.
    :param address: Reviewed share-token address.
    :param feature: GM or GLV adapter feature.
    :param expected: Frozen expected tags.
    :return: None after checking accessor, resolver and copy isolation.
    """
    vault = _vault(chain, address, feature)
    assert vault.get_strategy_tags() == expected
    vault.get_strategy_tags().clear()
    assert vault.get_strategy_tags() == expected
    spec = VaultSpec(chain, HexAddress(address))
    tags, _source = resolve_strategy_tags(spec, _row(spec, feature, None))
    assert tags == expected


def test_single_market_usdg_pool_is_not_stablecoin_amm() -> None:
    """A single-market USDG perpetual pool remains unclassified."""
    chain, address = EXCLUDED_SINGLE_MARKET
    assert _vault(chain, address, ERC4626Feature.gmx_gm).get_strategy_tags() is None


#: GLV [USDG-USDG], the only GMX product with reviewed handwritten copy.
GLV_USDG = (42161, "0x4cd5a94a30876320ac65f2e192493ee476f13866")


def test_catalogue_sync_writes_handwritten_glv_usdg_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scanner's catalogue refresh persists the reviewed copy for the GLV only.

    A generated description remains for a GM market synchronised in the same
    run, and a repeat run during a token-registry outage keeps the reviewed copy.

    :param monkeypatch: Replace GMX Reader, token and scan-record reads.
    :return: None after checking both persisted rows.
    """
    usdg = to_checksum_address("0x004b506865409877c9fa29bfb1eba929984b9bbc")
    index = to_checksum_address("0x1000000000000000000000000000000000000001")
    gm_address = to_checksum_address(EXCLUDED_SINGLE_MARKET[1])
    glv_address = to_checksum_address(GLV_USDG[1])
    gm = GMXVaultProduct(chain_id=42161, token_address=gm_address, product_type="gm", symbol="GM", name="GMX market", decimals=18, component_addresses=(gm_address, index, usdg, usdg), accepted_deposit_tokens=(usdg, usdg), is_enabled=True)
    glv = GMXVaultProduct(chain_id=42161, token_address=glv_address, product_type="glv", symbol="GLV", name="GMX Liquidity Vault", decimals=18, component_addresses=(glv_address, usdg, usdg, gm_address), accepted_deposit_tokens=(usdg, usdg), is_enabled=True)
    web3 = SimpleNamespace(eth=SimpleNamespace(chain_id=42161, block_number=456, get_block=lambda block_number: {"timestamp": 1_700_000_000 + block_number}))
    registry = {index: {"symbol": "HYPE"}}
    monkeypatch.setattr(vault_sync, "fetch_gmx_v2_vault_products", lambda *_args, **_kwargs: iter((gm, glv)))
    monkeypatch.setattr(vault_sync, "_fetch_token_symbol", lambda _web3, _chain_id, _address, _token_cache: "USDG")
    monkeypatch.setattr(vault_sync, "get_tokens_metadata_dict", lambda _chain: registry)
    # This fixture uses blocks before the catalogue can batch supplies.
    monkeypatch.setattr(
        vault_sync,
        "create_vault_scan_record",
        lambda _web3, detection, _block_number, _token_cache, **_kwargs: {
            "_detection_data": detection,
            "features": set(detection.features),
            "Name": "GMX",
            "Protocol": "GMX",
            "Denomination": "USD",
        },
    )
    metadata = GMX_VAULT_METADATA[GLV_USDG]
    vault_db = VaultDatabase()
    for block_number in (123, 456):
        fetch_and_sync_gmx_vault_catalogue(web3=web3, vault_db=vault_db, token_cache={}, block_number=block_number)
        glv_row = vault_db.rows[VaultSpec(*GLV_USDG)]
        assert glv_row["Name"] == "GLV [USDG-USDG]"
        assert glv_row["_description"] == metadata.description
        assert glv_row["_short_description"] == metadata.short_description
        gm_row = vault_db.rows[VaultSpec(*EXCLUDED_SINGLE_MARKET)]
        assert gm_row["_description"].startswith("Liquidity providers supply USDG")
        assert gm_row["_short_description"] is None
        # The second run simulates an unreachable GMX token registry.
        registry.clear()
    # The individual vault JSON export publishes both reviewed fields unchanged.
    spec = VaultSpec(*GLV_USDG)
    row = vault_db.rows[spec] | {"Address": spec.vault_address, "Symbol": "GLV", "Share token": "GMX Liquidity Vault", "_fees": FeeData(fee_mode=VaultFeeMode.feeless, management=0.0, performance=0.0, deposit=0.0, withdraw=0.0), "_strategy_tags": GLV_TAGS}
    prices = pd.DataFrame({"id": spec.as_string_id(), "address": spec.vault_address, "chain": 42161, "block_number": range(35), "share_price": [1 + i * 0.0001 for i in range(35)], "total_assets": 100_000.0, "total_supply": 100_000.0, "event_count": 20}, index=pd.date_range("2026-10-06", periods=35, freq="D"))
    metrics = calculate_lifetime_metrics(calculate_hourly_returns_for_all_vaults(prices), {spec: row})
    exported = json.loads(json.dumps(export_lifetime_row(metrics.iloc[0]), allow_nan=False))
    assert exported["description"] == metadata.description
    assert exported["short_description"] == metadata.short_description
    assert "amm_stablecoin" in exported["strategy_tags"]
