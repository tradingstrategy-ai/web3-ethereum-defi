# ruff: noqa: N999 - Numbered filenames are required by the migration runner.
"""Refresh the seven reviewed Ember vault catalogue rows.

Purpose: Reclassify vaults discovered before Ember contract detection was available.
Scope: Five Ethereum vaults, one Arbitrum vault and one Monad vault.
Branch: investigate-ember-vault-mapping
PR title: feat: detect Ember vault contracts across EVM chains
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1845
Preserves: Existing prices, leads, scan cursors, reader state, saved strategy
    tags, existing copy when the catalogue has none, and unrelated rows.
Expected: Refresh all seven targets with the Ember adapter.

LLM-generated operational migration. Review before applying.
Run through vault-migrate with scanner writers stopped, then resume the scanner
to publish the refreshed catalogue. The targets already have price histories.
"""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from eth_typing import HexAddress
from web3 import Web3

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.classification import detect_vault_features
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.scan import create_vault_scan_record
from eth_defi.token import TokenDiskCache
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.vaultdb import VaultRow
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.strategy_tags import normalise_persisted_strategy_tags
from eth_defi.vault_protocols.repairs.vault_onboarding import create_chain_web3

#: Reviewed deployments with published Trading Strategy vault pages.
TARGETS = (
    VaultSpec(1, HexAddress("0xbc5d3722376d44f3bc316c6ea61c9bd553be8cbe")),  # Bitwise Premium+
    VaultSpec(1, HexAddress("0x1e739418366065f39ff42dde878004fe1e6c3982")),  # Bitwise Basis Arbitrage
    VaultSpec(1, HexAddress("0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26")),  # Ember TulipaPRWA
    VaultSpec(1, HexAddress("0x9f00c771253fb8d231c08b8d57390a989d48c938")),  # Ember Hilbert
    VaultSpec(1, HexAddress("0xc3aacb558afb635307b66fdb405188138576fc4c")),  # Ember Pharos Alpha
    VaultSpec(143, HexAddress("0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a")),  # Ember Zodiac Treasury Plus
    VaultSpec(42161, HexAddress("0x18e2e2de82de517a14d48d6da8ed3fc5ffc06227")),  # Bitget Bitwise Basis Arbitrage
)


def migrate(context: MigrationContext) -> None:
    """Replace stale metadata using the same classification and reads as discovery.

    Stage the completed batch before committing so an RPC failure leaves the
    catalogue available for retry. Retain the original lead and its activity.

    :param context: Numbered runner context owning preview and persistence.
    :raises ValueError: If a reviewed target is missing or cannot be read as an Ember vault.
    """
    database = context.metadata()
    missing = [spec.as_string_id() for spec in TARGETS if spec not in database.rows]
    if missing:
        context.report(missing_vaults=missing)
        raise ValueError(f"Reviewed Ember catalogue rows are missing: {missing}")

    rows: dict[VaultSpec, VaultRow] = {}
    connections: dict[int, Web3] = {}
    updated_at = native_datetime_utc_now()
    with TemporaryDirectory(prefix="ember-metadata-") as directory:
        token_cache = TokenDiskCache(Path(directory) / "tokens.sqlite")
        try:
            for spec in TARGETS:
                previous = database.rows[spec]
                if spec.chain_id not in connections:
                    connections[spec.chain_id] = create_chain_web3(spec.chain_id)
                web3 = connections[spec.chain_id]
                features = detect_vault_features(web3, spec.vault_address, verbose=False)
                if ERC4626Feature.ember_like not in features:
                    raise ValueError(f"Expected Ember vault {spec.as_string_id()}, got {features}")
                detection = replace(previous["_detection_data"], features=features, updated_at=updated_at)
                row = create_vault_scan_record(web3, detection, "latest", token_cache, slow_metadata_cache=previous, force_slow_metadata_refresh=True)
                if row["Protocol"] != "Ember" or row.get("_rpc_failure_category"):
                    raise ValueError(f"Could not refresh Ember metadata for {spec.as_string_id()}")
                # The catalogue does not list every reviewed contract, and an
                # empty response must not erase copy or saved classifications.
                for field in ("_description", "_short_description", "_notes"):
                    if not row.get(field) and previous.get(field):
                        row[field] = previous[field]
                saved_tags, _ = normalise_persisted_strategy_tags(previous.get("_strategy_tags"))
                if saved_tags:
                    row["_strategy_tags"] = saved_tags | (row.get("_strategy_tags") or set())
                rows[spec] = previous | row | {"protocol_slug": "ember"}
        finally:
            token_cache.close()

    database.rows.update(rows)
    context.report(refreshed_vaults=[spec.as_string_id() for spec in rows])
    context.commit_metadata()
