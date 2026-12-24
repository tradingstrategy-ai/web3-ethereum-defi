"""Construct legacy inputs for the Mellow native ETH migration tests."""

import datetime
import math
from decimal import Decimal

from web3 import Web3

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.token import NATIVE_ASSET_ADDRESS
from eth_defi.vault.base import VaultSpec

STAMP = datetime.datetime.fromisoformat("2026-12-24")
FIRST = 25_453_361
LAST = 26_639_171
CURSOR = 26_697_673
MARKER = Web3.to_checksum_address(NATIVE_ASSET_ADDRESS)
REVIEWED = (
    (VaultSpec(1, "0x277c6a642564a91ff78b008022d65683cee5ccc5"), "0xcd3c0f51798d1daa92fb192e57844ae6cee8a6c7", 531, 1, 1.05, 90_000.0, Decimal("84203.64265939807285825366435")),
    (VaultSpec(1, "0x6a37725ca7f4ce81c004c955f7280d5c704a249e"), "0xbbfc8683c8fe8cf73777fede7ab9574935fea0a4", 620, 2, 1.02, 89_000.0, Decimal("86916.44246027426250381860030")),
    (VaultSpec(1, "0xdbc81b33a23375a90c8ba4039d5738cb6f56fe8d"), "0x4076d217faa2813165235b4f0d9c03b67bff9355", 444, 27, 1.04, 97.0, Decimal("60.04541996351473626638288999")),
)


def build_legacy_mellow_native_eth_rows() -> tuple[dict[VaultSpec, dict], dict[VaultSpec, dict], list[dict]]:
    """Construct the audited slice with representative values and missing pairs.

    Use the actual vault and ShareManager identities and reviewed raw row
    counts. Values mimic the buggy scanner, which stored wei per share and
    wei-denominated NAV, with share supply already in whole shares.

    :return: Catalogue records, empty valuation reader states and raw rows.
    """
    metadata = {}
    states = {}
    rows = []
    for spec, manager, row_count, missing_count, price, supply, nav in REVIEWED:
        detection = ERC4262VaultDetection(chain=1, address=spec.vault_address, features={ERC4626Feature.mellow_like}, first_seen_at_block=FIRST - 10_000, first_seen_at=STAMP, updated_at=STAMP, deposit_count=0, redeem_count=0)
        metadata[spec] = {
            "Name": spec.as_string_id(),
            "Protocol": "Mellow",
            "NAV": nav.scaleb(18),
            "Denomination": None,
            "_denomination_token": {"address": MARKER, "chain": 1, "name": None, "symbol": None, "decimals": 0, "total_supply": None},
            "_share_token": {"address": Web3.to_checksum_address(manager), "chain": 1, "decimals": 18},
            "_detection_data": detection,
        }
        states[spec] = {"chain_id": 1, "vault_address": Web3.to_checksum_address(spec.vault_address), "denomination_token_address": MARKER, "share_token_address": Web3.to_checksum_address(manager), "last_block": None, "last_share_price": Decimal(0), "max_tvl": Decimal(0), "entry_count": 0, "write_done": row_count}
        blocks = [*range(FIRST, FIRST + row_count - 1), LAST]
        for offset, block in enumerate(blocks):
            if 1 <= offset <= missing_count:
                raw_price = raw_assets = math.nan if offset % 2 else None
            else:
                raw_price, raw_assets = price * 10**18, price * supply * 10**18
            rows.append({"chain": 1, "address": spec.vault_address, "block_number": block, "timestamp": STAMP, "share_price": raw_price, "total_assets": raw_assets, "total_supply": supply, "performance_fee": 0.25})
    return metadata, states, rows
