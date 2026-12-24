"""Verify Barker H1 strategy tags and their persisted refresh without RPC."""

from pathlib import Path

from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.barker.vault import BARKER_H1_VAULT_ADDRESS, BarkerVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import discover_migrations, run_pending_migrations

#: Reviewed Barker H1 deployment.
TARGET = VaultSpec(999, BARKER_H1_VAULT_ADDRESS)

#: Canonical tags exposed in vault exports.
EXPECTED = {
    StrategyTag.algorithmic_trading,
    StrategyTag.carry_trade,
    StrategyTag.delta_neutral,
    StrategyTag.lending,
    StrategyTag.leveraged_portfolio,
    StrategyTag.perpetual_futures,
    StrategyTag.portfolio_3x,
    StrategyTag.staff_pick,
}


def test_barker_strategy_tags() -> None:
    """Return canonical tags only for the reviewed HyperEVM deployment."""
    assert StrategyTag("basis_trade") is StrategyTag.basis_trade is StrategyTag.carry_trade
    for spec, expected in (
        (TARGET, EXPECTED),
        (VaultSpec(1, TARGET.vault_address), None),
        (VaultSpec(999, "0x0000000000000000000000000000000000000001"), None),
    ):
        vault = object.__new__(BarkerVault)
        vault.spec = spec
        assert vault.get_strategy_tags() == expected
        assert vault.short_description == ("HYPE carry trade with 3x leverage" if expected else None)
        assert vault.description == ("#### Vault's trading strategy\n\nHYPE carry trade with 3x leverage" if expected else None)


def test_barker_strategy_tags_migration(tmp_path: Path) -> None:
    """Preview and apply the scoped migration through the numbered runner.

    :param tmp_path: Isolated migration data directory.
    """
    now = native_datetime_utc_now()
    detection = ERC4262VaultDetection(
        chain=TARGET.chain_id,
        address=TARGET.vault_address,
        first_seen_at_block=41_757_863,
        first_seen_at=now,
        features={ERC4626Feature.barker_like},
        updated_at=now,
        deposit_count=0,
        redeem_count=0,
    )
    row = {
        "Protocol": "Barker",
        "Name": "Barker H1 Vault",
        "_detection_data": detection,
        "_strategy_tags": {StrategyTag.arbitrage, StrategyTag.funding_rate_arbitrage, StrategyTag.long_short_portfolio},
    }
    unrelated_spec = VaultSpec(1, TARGET.vault_address)
    unrelated = {"_strategy_tags": {StrategyTag.arbitrage}}
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows={TARGET: row, unrelated_spec: unrelated}).write(path)
    original = path.read_bytes()
    migration = next(spec for spec in discover_migrations() if spec.name == "126-barker-h1-strategy-tags.py")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / migration.name).write_bytes(migration.source)

    assert len(run_pending_migrations(data_dir=tmp_path, scripts_dir=scripts, dry_run=True)) == 1
    assert path.read_bytes() == original
    assert len(run_pending_migrations(data_dir=tmp_path, scripts_dir=scripts, dry_run=False)) == 1
    assert VaultDatabase.read(path).rows == {
        TARGET: row
        | {
            "_strategy_tags": EXPECTED,
            "_description": "#### Vault's trading strategy\n\nHYPE carry trade with 3x leverage",
            "_short_description": "HYPE carry trade with 3x leverage",
        },
        unrelated_spec: unrelated,
    }
