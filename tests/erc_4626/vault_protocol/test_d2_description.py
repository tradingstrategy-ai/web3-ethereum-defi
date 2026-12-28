"""Verify GlobalMacro's deployment-scoped display copy and metadata repair."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from web3 import Web3

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.d2.vault import (
    D2_GLOBAL_MACRO_ADDRESS,
    D2_GLOBAL_MACRO_BLOG_URL,
    D2_GLOBAL_MACRO_DESCRIPTION,
    D2_GLOBAL_MACRO_UPDATE_URL,
    D2_VAULT_DESCRIPTIONS,
    D2_VAULT_NAMES,
    D2_VAULT_SHORT_DESCRIPTIONS,
    D2Vault,
)
from eth_defi.vault.base import VaultSpec, normalise_vault_description
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols import migration as runner

TARGET = VaultSpec(4663, D2_GLOBAL_MACRO_ADDRESS)
SCRIPT_NAMES = ("033-d2-globalmacro-description.py", "045-d2-globalmacro-strategy-description.py")


@pytest.mark.parametrize("address", [D2_GLOBAL_MACRO_ADDRESS, Web3.to_checksum_address(D2_GLOBAL_MACRO_ADDRESS)])
def test_globalmacro_description(address: str) -> None:
    """Resolve Markdown without network access for either address casing.

    The long description must preserve source links and paragraph structure
    while retaining announcement links and existing withdrawal notes.

    :param address: Lowercase or checksummed deployment address.
    :return: ``None`` after checking the display fields.
    """
    vault = D2Vault(None, VaultSpec(4663, address), features={ERC4626Feature.d2_like})
    description = vault.description
    assert description == normalise_vault_description(D2_GLOBAL_MACRO_DESCRIPTION)
    assert description.startswith("#### Vault's trading strategy\n\n")
    assert "USDG" not in description
    assert "Pendle Boros" not in description
    assert "GM 2.0" not in description
    assert "Overnight Edge" not in description
    assert "\n\n#### " in description
    assert "**10% loss-limit policy per trading cycle**" in description
    assert "6% net" not in description
    assert "100,000" not in description
    assert "5 to 20 November" not in description
    assert D2_GLOBAL_MACRO_BLOG_URL in description
    assert D2_GLOBAL_MACRO_UPDATE_URL in description
    assert vault.short_description == "Systematic momentum in equity indices, commodities and currencies through options and Hyperliquid perpetual futures"
    assert "**Deposits and withdrawals are closed during the trading phase.**" in vault.get_notes()


@pytest.mark.parametrize("spec", [VaultSpec(1, D2_GLOBAL_MACRO_ADDRESS), VaultSpec(4663, "0x825216a661e05baf68c8bc8b936a135de3f149d3")])
def test_other_d2_description(spec: VaultSpec) -> None:
    """Keep inherited behaviour outside the reviewed chain and address.

    Neither a matching address on another chain nor another Robinhood vault
    should receive GlobalMacro's description.

    :param spec: Deployment outside the reviewed pair.
    :return: ``None`` after checking the inherited empty description.
    """
    assert D2Vault(None, spec, features={ERC4626Feature.d2_like}).description is None


@pytest.fixture(params=SCRIPT_NAMES)
def globalmacro_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> tuple[Path, Path]:
    """Prepare an isolated stale record and historical sentinel files.

    Make only the GlobalMacro migration available to the real runner, including
    another chain with the same address to verify deployment isolation.

    :param tmp_path: Temporary directory owned by pytest.
    :param monkeypatch: Environment isolation for legacy database overrides.
    :param request: Initial or subsequent GlobalMacro description migration.
    :return: Pipeline data and migration resource directories.
    """
    for name in ("VAULT_DB", "VAULT_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    rows = {
        TARGET: {"Protocol": "D2 Finance", "_description": "stale", "_short_description": "Keep", "_notes": "Keep note", "_flags": set(), "custom": 123},
        VaultSpec(1, TARGET.vault_address): {"Protocol": "D2 Finance", "_description": "Keep other chain"},
        VaultSpec(4663, "0x0000000000000000000000000000000000000001"): {"Protocol": "D2 Finance", "_description": "Keep unrelated vault"},
    }
    VaultDatabase(rows=rows, last_scanned_block={4663: 12345}).write(data_dir / "vault-metadata-db.pickle")
    for name in ("vault-prices-1h.parquet", "reader-state.pickle", "timestamps.duckdb"):
        (data_dir / name).write_bytes(b"Preserve historical data")
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    script = next(spec for spec in runner.discover_migrations() if spec.name == request.param)
    (scripts_dir / script.name).write_bytes(script.source)
    return data_dir, scripts_dir


def test_globalmacro_preview_apply_and_retry(globalmacro_migration: tuple[Path, Path]) -> None:
    """Check byte-preserving preview, isolated apply and idempotency.

    Compare the complete database and sentinel files, including backup contents.
    Re-execute directly to test idempotency independently of journal skipping.

    :param globalmacro_migration: Isolated pipeline and migration resources.
    :return: ``None`` after checking persistence and repeat execution.
    """
    data_dir, scripts_dir = globalmacro_migration
    script_name = next(scripts_dir.glob("*.py")).name
    path = data_dir / "vault-metadata-db.pickle"
    original = {file.name: file.read_bytes() for file in data_dir.iterdir()}
    before = VaultDatabase.read(path)
    options = {"data_dir": data_dir, "scripts_dir": scripts_dir, "provenance": {"in_docker": False}}
    assert len(runner.run_pending_migrations(dry_run=True, **options)) == 1
    assert {file.name: file.read_bytes() for file in data_dir.iterdir()} == original
    assert len(runner.run_pending_migrations(dry_run=False, **options)) == 1
    before.rows[TARGET]["_description"] = normalise_vault_description(D2_GLOBAL_MACRO_DESCRIPTION)
    assert VaultDatabase.read(path) == before
    assert all((data_dir / name).read_bytes() == value for name, value in original.items() if name != path.name)
    entry = runner.load_state(data_dir / "migration.json")[script_name]
    assert entry["other_data"]["updated_fields"] == 1
    assert Path(entry["other_data"]["backup_paths"][0]).read_bytes() == original[path.name]
    applied = {file.name: file.read_bytes() for file in data_dir.iterdir()}
    assert runner.run_pending_migrations(dry_run=False, **options) == []
    script = next(spec for spec in runner.discover_migrations() if spec.name == script_name)
    context = runner.MigrationContext(data_dir, False, script_name=script.name)
    runner._execute(script, context)
    assert context.other_data["updated_fields"] == 0
    assert {file.name: file.read_bytes() for file in data_dir.iterdir()} == applied


@pytest.mark.parametrize("state", ["missing", "wrong_protocol"])
def test_globalmacro_target_states(globalmacro_migration: tuple[Path, Path], state: str) -> None:
    """Report absent targets and reject conflicting protocol identities.

    Neither condition should rewrite metadata or create a backup.

    :param globalmacro_migration: Isolated pipeline and migration resources.
    :param state: Missing target or conflicting protocol attribution.
    :return: ``None`` after checking failure/reporting and unchanged storage.
    """
    data_dir, scripts_dir = globalmacro_migration
    script_name = next(scripts_dir.glob("*.py")).name
    path = data_dir / "vault-metadata-db.pickle"
    database = VaultDatabase.read(path)
    if state == "missing":
        del database.rows[TARGET]
    else:
        database.rows[TARGET]["Protocol"] = "Other"
    database.write(path)
    before = path.read_bytes()
    options = {"data_dir": data_dir, "scripts_dir": scripts_dir, "dry_run": False, "provenance": {"in_docker": False}}
    if state == "wrong_protocol":
        with pytest.raises(ValueError, match="unexpected protocol"):
            runner.run_pending_migrations(**options)
    else:
        runner.run_pending_migrations(**options)
        entry = runner.load_state(data_dir / "migration.json")[script_name]
        assert entry["other_data"]["missing_specs"] == [TARGET.as_string_id()]
        assert entry["other_data"]["updated_fields"] == 0
    assert path.read_bytes() == before
    assert not list(data_dir.glob("*.bak*"))


@pytest.mark.parametrize("chain_id,expected,name", [(8453, "seven US stocks", "Hot7"), (10, "Korean stock-market", "Kimchi Premium")])
def test_d2_same_address_different_products(chain_id: int, expected: str, name: str) -> None:
    """Keep Hot7 and Kimchi Premium distinct despite their shared address.

    A checksum spelling must resolve the same reviewed strategy, while an
    unknown chain must not inherit either investment mandate.

    :param chain_id: Reviewed deployment chain.
    :param expected: Distinguishing words in the strategy summary.
    :param name: Public name on this chain.
    :return: ``None`` after checking chain isolation and casing.
    """
    address = "0xafd240a8e564ad34663b6c42475027ed083088a2"
    vault = D2Vault(None, VaultSpec(chain_id, Web3.to_checksum_address(address)), features={ERC4626Feature.d2_like})
    assert expected in vault.short_description
    unknown = D2Vault(None, VaultSpec(1, address), features={ERC4626Feature.d2_like})
    assert unknown.short_description is None
    unknown.share_token = SimpleNamespace(name="Original token")
    assert unknown.name == "Original token"
    assert vault.name == name


@pytest.mark.parametrize("key", tuple(D2_VAULT_NAMES))
def test_d2_catalogue_descriptions(key: tuple[int, str]) -> None:
    """Resolve the full catalogue by chain and checksum-insensitive address.

    Check the adapter publication boundary for both explained and undocumented
    products, and prevent a deployment on another chain inheriting the copy.

    :param key: Reviewed chain ID and lowercase vault address.
    :return: ``None`` after checking the maintained display fields.
    """
    chain_id, address = key
    vault = D2Vault(None, VaultSpec(chain_id, Web3.to_checksum_address(address)), features={ERC4626Feature.d2_like})
    assert vault.name == D2_VAULT_NAMES[key]
    other_chain = D2Vault(None, VaultSpec(999999, address), features={ERC4626Feature.d2_like})
    assert other_chain.description is None
    if key not in D2_VAULT_SHORT_DESCRIPTIONS:
        assert vault.short_description is None
        assert vault.description is None
        return
    assert vault.description == normalise_vault_description(D2_VAULT_DESCRIPTIONS[key])
    assert vault.description.startswith("#### Vault's trading strategy\n\n")
    assert not vault.short_description.startswith(("The ", "Strategy details"))
    assert not vault.short_description.endswith(".")
    assert "\n" not in vault.short_description
    assert "https://" in vault.description


def test_alpha_shared_mandate() -> None:
    """Expose the same primary label across chains without relabelling HYPE++ Ethena."""
    for chain, address in [(42161, "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004"), (999, "0x195eb4d088f222c982282b5dd495e76dba4bc7d1"), (8453, "0x2406aacbdf8463176deb285adaa81768415b6c7e")]:
        vault = D2Vault(None, VaultSpec(chain, address), features={ERC4626Feature.d2_like})
        assert vault.name == "Alpha Strategies"
        assert "Derive" in vault.short_description
    ethena = D2Vault(None, VaultSpec(1, "0x2406aacbdf8463176deb285adaa81768415b6c7e"), features={ERC4626Feature.d2_like})
    assert ethena.name == "HYPE++ Ethena"
