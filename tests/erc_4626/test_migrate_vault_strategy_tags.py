"""Tests for the all-vault strategy-tag metadata migration."""

import datetime
from pathlib import Path

import pytest
from eth_typing import HexAddress

from eth_defi.apex.constants import APEX_CHAIN_ID
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.axis.constants import AXIS_ETHEREUM_CHAIN_ID, AXIS_STAKED_USDX_BY_CHAIN
from eth_defi.erc_4626.vault_protocol.nova_markets.constants import NOVA_MARKETS_CHAIN_ID, NOVA_POOL_ADDRESS
from eth_defi.hyperliquid.constants import HYPERCORE_CHAIN_ID
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.repairs import strategy_tags as migration

EXPECTED_INSPECTED_ROWS = 4
EXPECTED_UPDATED_ROWS = 2
EXPECTED_SKIPPED_ROWS = 2
EXPECTED_INVALID_TAG_ROWS = 0


def create_detection(spec: VaultSpec, features: set[ERC4626Feature]) -> ERC4262VaultDetection:
    """Create a persisted detection record for a migration fixture."""

    timestamp = datetime.datetime(2026, 8, 18, tzinfo=datetime.UTC).replace(tzinfo=None)
    return ERC4262VaultDetection(
        chain=spec.chain_id,
        address=spec.vault_address,
        first_seen_at_block=1,
        first_seen_at=timestamp,
        features=features,
        updated_at=timestamp,
        deposit_count=1,
        redeem_count=1,
    )


def test_migrate_vault_strategy_tags_updates_evm_and_native_rows(tmp_path: Path) -> None:
    """Current VaultBase and native resolvers populate the metadata pickle."""

    atoma_spec = VaultSpec(42_161, "0xcc56410e1a136af0eceb7241c6ae394f4d8b581c")
    hyperliquid_spec = VaultSpec(HYPERCORE_CHAIN_ID, "0xdfc24b077bc1425ad1dea75bcb6f8158e10df303")
    unresolved_spec = VaultSpec(1, "0x0000000000000000000000000000000000000001")
    unmaintained_spec = VaultSpec(1, "0x0000000000000000000000000000000000000002")
    vault_db_path = tmp_path / "vault-metadata-db.pickle"

    VaultDatabase(
        rows={
            atoma_spec: {
                "Protocol": "Atoma",
                "_detection_data": create_detection(atoma_spec, {ERC4626Feature.atoma_like}),
                "_strategy_tags": None,
            },
            hyperliquid_spec: {
                "Protocol": "Hyperliquid",
                "_detection_data": create_detection(hyperliquid_spec, {ERC4626Feature.hypercore_native}),
                "_strategy_tags": {StrategyTag.unknown},
            },
            unresolved_spec: {
                "Protocol": "Unknown",
                "_strategy_tags": {StrategyTag.unknown},
            },
            unmaintained_spec: {
                "Protocol": "Lagoon Finance",
                "_detection_data": create_detection(unmaintained_spec, {ERC4626Feature.lagoon_like}),
                "_strategy_tags": {StrategyTag.unknown},
            },
        }
    ).write(vault_db_path)

    before = vault_db_path.read_bytes()
    preview = migration.migrate_vault_strategy_tags(vault_db_path, dry_run=True)
    assert preview.updated_rows == EXPECTED_UPDATED_ROWS
    assert preview.invalid_tag_rows == 0
    assert preview.backup_path is None
    assert vault_db_path.read_bytes() == before

    result = migration.migrate_vault_strategy_tags(vault_db_path, dry_run=False)

    assert result.inspected_rows == EXPECTED_INSPECTED_ROWS
    assert result.updated_rows == EXPECTED_UPDATED_ROWS
    assert result.skipped_rows == EXPECTED_SKIPPED_ROWS
    assert result.invalid_tag_rows == EXPECTED_INVALID_TAG_ROWS
    assert result.backup_path == tmp_path / "vault-metadata-db.pickle.bak-strategy-tags"
    assert result.backup_path.read_bytes() == before

    migrated_db = VaultDatabase.read(vault_db_path)
    assert migrated_db.rows[atoma_spec]["_strategy_tags"] == {
        StrategyTag.podcast_available,
        StrategyTag.delta_neutral,
        StrategyTag.funding_rate_arbitrage,
        StrategyTag.perpetual_futures,
    }
    assert migrated_db.rows[hyperliquid_spec]["_strategy_tags"] == {
        StrategyTag.liquidity_provider,
        StrategyTag.market_making,
        StrategyTag.market_making_clob,
        StrategyTag.perpetual_futures,
    }
    assert migrated_db.rows[unresolved_spec]["_strategy_tags"] == {StrategyTag.unknown}
    assert migrated_db.rows[unmaintained_spec]["_strategy_tags"] == {StrategyTag.unknown}

    second_result = migration.migrate_vault_strategy_tags(vault_db_path, dry_run=False)
    assert second_result.updated_rows == 0
    assert second_result.backup_path is None


def test_migrate_accountable_glasgow_cosmic_strategy_tags(tmp_path: Path) -> None:
    """Persist Ryllo's Monad classification without altering unrelated rows.

    The migration must honour chain identity, preserve unreviewed manual tags,
    leave the file untouched in dry-run mode and be idempotent after applying.

    :param tmp_path:
        Isolated metadata and backup directory.
    :return:
        ``None``. Assertions validate the persisted classifications.
    """
    glasgow = VaultSpec(143, "0x899e270df335287f687fdac8a9089059b042044f")
    other_chain = VaultSpec(1, glasgow.vault_address)
    unreviewed = VaultSpec(143, "0x0000000000000000000000000000000000000001")
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(
        rows={
            spec: {
                "Protocol": "Accountable",
                "_detection_data": create_detection(spec, {ERC4626Feature.accountable_like}),
                "_strategy_tags": {StrategyTag.unknown},
            }
            for spec in (glasgow, other_chain, unreviewed)
        }
    ).write(path)

    assert migration.migrate_vault_strategy_tags(path, dry_run=True).updated_rows == 1
    assert VaultDatabase.read(path).rows[glasgow]["_strategy_tags"] == {StrategyTag.unknown}

    assert migration.migrate_vault_strategy_tags(path, dry_run=False).updated_rows == 1
    migrated = VaultDatabase.read(path)
    assert migrated.rows[glasgow]["_strategy_tags"] == {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending}
    assert migrated.rows[other_chain]["_strategy_tags"] == {StrategyTag.unknown}
    assert migrated.rows[unreviewed]["_strategy_tags"] == {StrategyTag.unknown}
    assert migration.migrate_vault_strategy_tags(path, dry_run=False).updated_rows == 0


def test_migrate_arcus_family_tags_without_address_registry(tmp_path: Path) -> None:
    """Repair detected pToken tags without an RPC rescan or address registry.

    Apply the migration to an isolated metadata pickle and repeat it to check
    that current tags are left unchanged.

    :param tmp_path:
        Isolated metadata and backup directory.
    :return:
        ``None``; validates the persisted tags and idempotent second run.
    """
    spec = VaultSpec(4663, "0x1a596466cb593bee293be8366d9ce493582189c2")
    path = tmp_path / "vault-metadata-db.pickle"
    VaultDatabase(rows={spec: {"Protocol": "Arcus", "_detection_data": create_detection(spec, {ERC4626Feature.arcus_like}), "_strategy_tags": None}}).write(path)
    result = migration.migrate_vault_strategy_tags(path, dry_run=False)
    assert result.updated_rows == 1
    assert VaultDatabase.read(path).rows[spec]["_strategy_tags"] == {StrategyTag.directional_leverage, StrategyTag.perpetual_futures}
    assert migration.migrate_vault_strategy_tags(path, dry_run=False).updated_rows == 0


def test_migrate_vault_strategy_tags_repairs_legacy_values(tmp_path: Path) -> None:
    """Replace obsolete strings and canonicalise recognised values in the same pickle."""
    atoma = VaultSpec(42161, "0xcc56410e1a136af0eceb7241c6ae394f4d8b581c")
    aave = VaultSpec(1, "0x0000000000000000000000000000000000000001")
    path = tmp_path / "vault-metadata-db.pickle"
    rows = {
        atoma: {"Protocol": "Atoma", "_detection_data": create_detection(atoma, {ERC4626Feature.atoma_like}), "_strategy_tags": {"legacy_funding_tag"}},
        aave: {"Protocol": "Aave", "_detection_data": create_detection(aave, {ERC4626Feature.aave_like}), "_strategy_tags": {"lending"}},
    }
    VaultDatabase(rows=rows).write(path)
    result = migration.migrate_vault_strategy_tags(path, dry_run=False)
    assert result.updated_rows == result.invalid_tag_rows == len(rows)
    saved = VaultDatabase.read(path).rows
    assert saved[atoma]["_strategy_tags"] == {StrategyTag.podcast_available, StrategyTag.delta_neutral, StrategyTag.funding_rate_arbitrage, StrategyTag.perpetual_futures}
    # A raw string compares equal to a string enum, so check the stored member itself.
    (tag,) = saved[aave]["_strategy_tags"]
    assert tag is StrategyTag.lending


def test_migrate_vault_strategy_tags_follows_adapter_priority() -> None:
    """The migration chooses IPOR before the later Spiko feature branch."""

    spec = VaultSpec(1, "0x0000000000000000000000000000000000000001")
    row = {
        "_detection_data": create_detection(spec, {ERC4626Feature.ipor_like, ERC4626Feature.spiko_like}),
    }

    result = migration.resolve_strategy_tags(spec, row)

    assert result is not None
    assert result[1] == "IPOR Fusion tag resolver"


def test_migrate_vault_strategy_tags_resolves_axis_ethereum_v2() -> None:
    """Axis Ethereum V2 receives its maintained market-neutral strategy tags."""

    spec = VaultSpec(AXIS_ETHEREUM_CHAIN_ID, AXIS_STAKED_USDX_BY_CHAIN[AXIS_ETHEREUM_CHAIN_ID])
    row = {
        "_detection_data": create_detection(spec, {ERC4626Feature.axis_like}),
    }

    result = migration.resolve_strategy_tags(spec, row)

    assert result == (
        {
            StrategyTag.arbitrage,
            StrategyTag.delta_neutral,
            StrategyTag.funding_rate_arbitrage,
            StrategyTag.multistrategy,
            StrategyTag.perpetual_futures,
        },
        "Axis tag resolver",
    )


def test_migrate_vault_strategy_tags_resolves_apex_native_rows() -> None:
    """ApeX official rows retain their documented market-making tags."""

    spec = VaultSpec(APEX_CHAIN_ID, "apex-vault-10001")
    row = {
        "_detection_data": create_detection(spec, {ERC4626Feature.apex_native}),
    }

    result = migration.resolve_strategy_tags(spec, row)

    assert result == (
        {
            StrategyTag.liquidity_provider,
            StrategyTag.market_making,
            StrategyTag.market_making_clob,
            StrategyTag.perpetual_futures,
        },
        "ApeX native resolver",
    )


def test_migrate_vault_strategy_tags_resolves_kiloex_rows() -> None:
    """KiloEx rows use their own transferred address mapping."""

    spec = VaultSpec(8453, "0x43e3e6ffb2e363e64cd480cbb7cd0cf47bc6b477")
    row = {
        "_detection_data": create_detection(spec, {ERC4626Feature.kiloex_like}),
    }

    result = migration.resolve_strategy_tags(spec, row)

    assert result == (
        {
            StrategyTag.amm,
            StrategyTag.liquidity_provider,
            StrategyTag.market_making,
            StrategyTag.market_making_amm,
            StrategyTag.perpetual_futures,
        },
        "KiloEx tag resolver",
    )


def test_migrate_vault_strategy_tags_resolves_liquid_royalty_rows() -> None:
    """Liquid Royalty rows use their maintained royalty-stream mapping."""

    spec = VaultSpec(80094, "0x09cea16a2563c2d7d807c86f5b8da760389b5915")
    row = {
        "_detection_data": create_detection(spec, {ERC4626Feature.liquid_royalty_like}),
    }

    result = migration.resolve_strategy_tags(spec, row)

    assert result == ({StrategyTag.rwa_royalties}, "Liquid Royalty tag resolver")


def test_migrate_vault_strategy_tags_resolves_threejane_rows() -> None:
    """The migration dispatches a reviewed credit tranche to the 3Jane resolver."""
    spec = VaultSpec(1, "0x056b269eb1f75477a8666ae8c7fe01b64dd55ecc")
    row = {
        "_detection_data": create_detection(spec, {ERC4626Feature.threejane_like}),
    }

    result = migration.resolve_strategy_tags(spec, row)

    assert result == (
        {StrategyTag.lending, StrategyTag.rwa, StrategyTag.rwa_lending, StrategyTag.inventory_financing, StrategyTag.multistrategy},
        "3Jane tag resolver",
    )


@pytest.mark.parametrize(
    ("chain_id", "address", "feature", "expected_tags"),
    (
        (1, "0x99351baed3d8ab544ccb08af96a105910fda71e7", ERC4626Feature.accountable_like, {StrategyTag.fx, StrategyTag.arbitrage, StrategyTag.delta_neutral, StrategyTag.market_making, StrategyTag.carry_trade}),
        (1, "0x827ce7e8e35861d9ac7fe002755767b695a5594a", ERC4626Feature.midas_like, {StrategyTag.fx}),
        (1, "0x810b29d043eb851ba4cf80b1b194ed5177e70958", ERC4626Feature.morpho_v2_like, {StrategyTag.fx, StrategyTag.lending}),
        (4663, "0x5b93dd3eb7fd224565498045f5e1a2ebda49e672", ERC4626Feature.t3tris_like, {StrategyTag.fx}),
    ),
)
def test_migrate_vault_strategy_tags_resolves_morini_capital_rows(
    chain_id: int,
    address: HexAddress,
    feature: ERC4626Feature,
    expected_tags: set[StrategyTag],
) -> None:
    """Morini Capital receives the right FX tags through each supported adapter."""

    spec = VaultSpec(chain_id, address)
    row = {
        "_detection_data": create_detection(spec, {feature}),
    }

    result = migration.resolve_strategy_tags(spec, row)

    assert result is not None
    tags, _source = result
    assert tags == expected_tags


def test_migrate_vault_strategy_tags_resolves_enzyme_blue_rows() -> None:
    """Enzyme Blue rows use the shared default and documented tag mapping."""

    spec = VaultSpec(1, "0xd89551d350532d001ad3105968fecb24b1c3cec8")
    row = {
        "_detection_data": create_detection(spec, {ERC4626Feature.enzyme_blue_like}),
    }

    result = migration.resolve_strategy_tags(spec, row)

    assert result == (
        {
            StrategyTag.algorithmic_trading,
            StrategyTag.discretionary_trading,
            StrategyTag.directional_trading,
        },
        "Enzyme tag resolver",
    )


def test_migrate_vault_strategy_tags_resolves_enzyme_onyx_rows() -> None:
    """Enzyme Onyx rows receive the shared default Enzyme tag."""

    spec = VaultSpec(8453, "0x0000000000000000000000000000000000000001")
    row = {
        "_detection_data": create_detection(spec, {ERC4626Feature.enzyme_onyx_like}),
    }

    result = migration.resolve_strategy_tags(spec, row)

    assert result == ({StrategyTag.discretionary_trading}, "Enzyme tag resolver")


@pytest.mark.parametrize(
    "features",
    [
        {ERC4626Feature.mellow_like, ERC4626Feature.symbiotic_like},
        {ERC4626Feature.lagoon_like, ERC4626Feature.spiko_like},
        {ERC4626Feature.kiln_metavault_like, ERC4626Feature.gains_like},
    ],
)
def test_migrate_vault_strategy_tags_skips_unsupported_higher_priority_adapters(features: set[ERC4626Feature]) -> None:
    """The migration follows scanner adapter precedence before resolving tags."""

    spec = VaultSpec(1, "0x0000000000000000000000000000000000000001")
    row = {"_detection_data": create_detection(spec, features)}

    assert migration.resolve_strategy_tags(spec, row) is None


def test_create_backup_path_avoids_existing_backups(tmp_path: Path) -> None:
    """Backup selection never overwrites an earlier migration backup."""

    vault_db_path = tmp_path / "vault-metadata-db.pickle"
    first_backup = vault_db_path.with_suffix(".pickle.bak-strategy-tags")
    first_backup.touch()
    (tmp_path / "vault-metadata-db.pickle.bak-strategy-tags.1").touch()

    assert migration.create_backup_path(vault_db_path) == tmp_path / "vault-metadata-db.pickle.bak-strategy-tags.2"


def test_parse_boolean_env_requires_a_recognised_value() -> None:
    """Migration configuration rejects ambiguous boolean values."""

    assert migration.parse_boolean_env(None, default=True) is True
    assert migration.parse_boolean_env("OFF", default=True) is False
    with pytest.raises(ValueError, match="Expected a boolean"):
        migration.parse_boolean_env("maybe", default=True)


def test_nova_strategy_refresh_is_chain_scoped() -> None:
    """The shared migration recognises Nova without borrowing a gTrade mapping."""
    nova_spec = VaultSpec(NOVA_MARKETS_CHAIN_ID, NOVA_POOL_ADDRESS)
    row = {"Protocol": "Nova Markets", "_detection_data": create_detection(nova_spec, {ERC4626Feature.nova_markets_like})}
    tags, source = migration.resolve_strategy_tags(nova_spec, row)
    assert tags == {
        StrategyTag.amm,
        StrategyTag.liquidity_provider,
        StrategyTag.market_making,
        StrategyTag.market_making_amm,
        StrategyTag.perpetual_futures,
    }
    assert source == "Nova Markets tag resolver"
    wrong_chain = VaultSpec(1, NOVA_POOL_ADDRESS)
    row["_detection_data"] = create_detection(wrong_chain, {ERC4626Feature.nova_markets_like})
    tags, source = migration.resolve_strategy_tags(wrong_chain, row)
    assert tags is None
