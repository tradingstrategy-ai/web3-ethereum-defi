"""Centaur attribution and maintained Lighter listing metadata."""

from pathlib import Path

from PIL import Image

from eth_defi.feed.sources import load_feeder_metadata
from eth_defi.lighter.constants import LIGHTER_CHAIN_ID, LIGHTER_ETHEREUM, LIGHTER_ROBINHOOD
from eth_defi.lighter.daily_metrics import LighterDailyMetricsDatabase
from eth_defi.lighter.tags import get_strategy_tags
from eth_defi.lighter.vault_data_export import create_lighter_pool_row, merge_into_vault_database
from eth_defi.vault.curator import build_curator_metadata_json, get_curator_name, identify_curator, is_protocol_curator
from eth_defi.vault.handwritten_metadata import MORINI_CAPITAL_VAULT_METADATA, get_handwritten_vault_metadata
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.vaultdb import VaultDatabase

#: Exact identities linked from Centaur's official Lighter pool documentation.
#: https://docs.centaur.io/strategies/lighter-pools/overview
POOLS = (
    (281474976488848, "Post Fiat"),
    (281474976488851, "Inverse 1000x"),
    (281474976488853, "Serenity"),
    (281474976488856, "Lazy Villager"),
    (281474976489166, "Kole World"),
    (281474976489165, "Black Bull"),
)

#: Representative Centaur pool with portfolio tags layered on the shared tags.
POST_FIAT_INDEX = POOLS[0][0]


def test_centaur_pool_metadata() -> None:
    """Apply Centaur overrides on Ethereum only, ignoring stale API copy.

    One representative pool exercises the shared handwritten-description
    precedence, mixed-case tag and metadata lookup, address-based curator
    attribution after a rename, and deployment scoping: a Robinhood pool
    reusing the account index keeps its API copy and native default tags.
    Generic product names must not become global Centaur aliases.

    :return: ``None``; assertions validate exported rows and attribution.
    """
    display_name = "Centaur Strategies: Post Fiat"
    spec, row = create_lighter_pool_row(POST_FIAT_INDEX, display_name, "Stale upstream description.", 4_000, None)
    assert spec.chain_id == LIGHTER_CHAIN_ID
    assert spec.vault_address == f"lighter-pool-{POST_FIAT_INDEX}"
    assert row["Link"] == f"https://app.lighter.xyz/public-pools/{POST_FIAT_INDEX}"
    metadata = get_handwritten_vault_metadata(LIGHTER_CHAIN_ID, spec.vault_address.upper())
    assert metadata is not None
    assert row["_description"] == metadata.description
    assert row["_short_description"] == metadata.short_description
    expected_tags = {
        StrategyTag.directional_trading,
        StrategyTag.discretionary_trading,
        StrategyTag.perpetual_futures,
        StrategyTag.sentiment_trading,
        StrategyTag.social_trading,
        StrategyTag.leveraged_portfolio,
        StrategyTag.long_short_portfolio,
        StrategyTag.portfolio_2x,
    }
    assert row["_strategy_tags"] == expected_tags
    assert get_strategy_tags(spec.vault_address.upper()) == expected_tags
    for title in (display_name, "Renamed pool"):
        assert identify_curator(LIGHTER_CHAIN_ID, "", title, spec.vault_address.upper(), "lighter") == "centaur"
    # An unrecognised pool still resolves the organisation's full brand.
    assert identify_curator(LIGHTER_CHAIN_ID, "", display_name, "lighter-pool-123", "lighter") == "centaur"

    robinhood_spec, robinhood_row = create_lighter_pool_row(POST_FIAT_INDEX, "Post Fiat", "Original description. More detail.", 4_000, None, deployment=LIGHTER_ROBINHOOD)
    assert get_handwritten_vault_metadata(robinhood_spec.chain_id, robinhood_spec.vault_address) is None
    assert identify_curator(robinhood_spec.chain_id, "", "Post Fiat", robinhood_spec.vault_address, "lighter") != "centaur"
    assert get_handwritten_vault_metadata(1, spec.vault_address) is None
    assert identify_curator(1, "", "Post Fiat", spec.vault_address, "lighter") != "centaur"
    assert robinhood_row["_description"] == "Original description. More detail."
    assert robinhood_row["_short_description"] == "Original description."
    assert robinhood_row["_strategy_tags"] == {StrategyTag.perpetual_futures}

    # Serenity occurs in other curators' vault names and is insufficient
    # evidence of Centaur responsibility on its own.
    for title in ("Serenity", "DeTrade Serenity USDC"):
        assert identify_curator(1, "", title, "0x0000000000000000000000000000000000000001", "morpho") != "centaur"


def test_centaur_curator_export() -> None:
    """Load Centaur through the shared feeder schema and public exporter.

    The curator is not protocol-managed, and both theme assets are published
    as transparent square PNGs.

    :return: ``None``; assertions validate metadata and image assets.
    """
    yaml_path = Path("eth_defi/data/feeds/curators/centaur.yaml")
    feeder = load_feeder_metadata(yaml_path)
    assert feeder["feeder-id"] == "centaur"
    metadata = build_curator_metadata_json(yaml_path, public_url="https://example.invalid")
    assert metadata["name"] == get_curator_name("centaur") == "Centaur"
    assert metadata["protocol_curator"] is False
    assert not is_protocol_curator("centaur")
    for variant in ("light", "dark"):
        assert metadata["logos"][variant] == f"https://example.invalid/curator-metadata/centaur/{variant}.png"
        with Image.open(Path("eth_defi/data/vaults/formatted_logos/centaur") / f"{variant}.png") as logo:
            assert logo.size == (256, 256)
            assert logo.mode == "RGBA"
            assert logo.getchannel("A").getextrema() == (0, 255)


def test_handwritten_morini_metadata_is_preserved() -> None:
    """Preserve existing EVM lookup behaviour while adding native identifiers.

    Every maintained Morini product remains accessible using mixed-case
    addresses, and the lookup remains scoped to its chain.

    :return: ``None``; assertions validate backwards compatibility.
    """
    for (chain_id, address), metadata in MORINI_CAPITAL_VAULT_METADATA.items():
        assert get_handwritten_vault_metadata(chain_id, address.upper()) == metadata
        assert get_handwritten_vault_metadata(9998, address) is None


def test_centaur_metadata_refreshes_existing_rows(tmp_path: Path) -> None:
    """Refresh stale persisted descriptions through the ordinary Lighter merge.

    All six pools are updated from a file-backed metrics database without a
    price rescan or bespoke metadata migration.

    :param tmp_path: Isolated directory for metrics and metadata databases.
    :return: ``None``; assertions validate persisted refreshed rows.
    """
    metadata_path = tmp_path / "vault-metadata-db.pickle"
    vault_db = VaultDatabase()
    db = LighterDailyMetricsDatabase(tmp_path / "lighter.duckdb")
    try:
        for account_index, name in POOLS:
            spec, stale = create_lighter_pool_row(account_index, f"Centaur Strategies: {name}", None, 4_000, None)
            stale["_description"] = "Stale persisted description."
            stale["_short_description"] = None
            vault_db.rows[spec] = stale
            db.upsert_pool_metadata(deployment=LIGHTER_ETHEREUM.slug, account_index=account_index, name=f"Centaur Strategies: {name}", description="Stale API copy.", total_asset_value=4_000)
        vault_db.write(metadata_path)
        merge_into_vault_database(db, metadata_path)
        refreshed = VaultDatabase.read(metadata_path)
        assert len(refreshed.rows) == len(POOLS)
        for spec, row in refreshed.rows.items():
            metadata = get_handwritten_vault_metadata(spec.chain_id, spec.vault_address)
            assert row["_description"] == metadata.description
            assert row["_short_description"] == metadata.short_description
            assert StrategyTag.discretionary_trading in row["_strategy_tags"]
            assert identify_curator(spec.chain_id, "", row["Name"], spec.vault_address, "lighter") == "centaur"
    finally:
        db.close()
