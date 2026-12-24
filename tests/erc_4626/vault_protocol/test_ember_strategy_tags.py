"""Verify Ember strategy classifications without an RPC connection."""

from pathlib import Path

from web3 import Web3

from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.ember.vault import EmberVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations


def test_ember_strategy_tags_are_chain_scoped() -> None:
    """Expose the reviewed tags and give each caller an independent copy."""
    address = "0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a"
    web3 = Web3()
    zodiac = EmberVault(web3, VaultSpec(143, address))
    unrelated = EmberVault(web3, VaultSpec(42161, address))

    tags = zodiac.get_strategy_tags()
    expected = {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending}
    assert tags == expected
    tags.clear()
    assert zodiac.get_strategy_tags() == expected
    assert unrelated.get_strategy_tags() is None


def test_ember_strategy_migration_preserves_existing_tags(tmp_path: Path) -> None:
    """Apply registry tags while retaining saved tags and unreviewed rows."""
    reviewed = VaultSpec(1, "0x953972ea0c1703c58f09fb6fd2477fdcf0fee074")
    other_chain = VaultSpec(8453, reviewed.vault_address)
    rows = {
        spec: {
            "Protocol": "Ember",
            "_strategy_tags": {StrategyTag.multistrategy},
            "_detection_data": ERC4262VaultDetection(spec.chain_id, spec.vault_address, 42, None, {ERC4626Feature.ember_like}, None, 1, 0),
        }
        for spec in (reviewed, other_chain)
    }
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "vault-metadata-db.pickle"
    VaultDatabase(rows=rows).write(path)
    original = path.read_bytes()

    migration = next(spec for spec in discover_migrations() if spec.name == "116-ember-strategy-tags.py")
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / migration.name).write_bytes(migration.source)

    assert run_pending_migrations(dry_run=True, data_dir=data_dir, scripts_dir=scripts_dir) == [migration.name]
    assert path.read_bytes() == original
    assert run_pending_migrations(dry_run=False, data_dir=data_dir, scripts_dir=scripts_dir) == [migration.name]
    updated = VaultDatabase.read(path).rows
    assert updated[reviewed] == rows[reviewed] | {"_strategy_tags": {StrategyTag.discretionary_trading, StrategyTag.liquidity_provider, StrategyTag.multistrategy}}
    assert updated[other_chain] == rows[other_chain]
