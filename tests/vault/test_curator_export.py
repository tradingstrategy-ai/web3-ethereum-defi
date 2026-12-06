"""Test curator export builder for vault metrics JSON export."""

import datetime
import json
from pathlib import Path

from eth_defi.feed.database import CollectedPost, VaultPostDatabase
from eth_defi.feed.sources import TrackedPostSource
from eth_defi.vault.curator_export import build_curators_for_export


def test_build_curators_for_export_with_feed(tmp_path: Path) -> None:
    """Serialise tracked feed posts into the curator record."""
    db = VaultPostDatabase(tmp_path / "test-feed.duckdb")
    try:
        # 2. Insert tracked source for gauntlet
        source = TrackedPostSource(
            feeder_id="gauntlet",
            name="Gauntlet",
            role="curator",
            website="https://www.gauntlet.xyz",
            source_type="twitter",
            source_key="gauntlet_xyz",
            canonical_url="https://x.com/gauntlet_xyz",
            mapping_file=Path("curators/gauntlet.yaml"),
        )
        sid = db.upsert_tracked_source(source)

        base_time = datetime.datetime(2026, 6, 1, 12, 0, 0)  # noqa: DTZ001
        post_count = 5
        posts = []
        for i in range(post_count):
            posts.append(
                CollectedPost(
                    external_post_id=f"gauntlet-post-{i}",
                    title=f"Gauntlet update {i}",
                    post_url=f"https://x.com/gauntlet_xyz/status/{1000 + i}",
                    published_at=base_time + datetime.timedelta(hours=i),
                    fetched_at=base_time + datetime.timedelta(hours=i, minutes=10),
                    short_description=f"Risk analysis update {i}",
                    full_text=f"Full risk analysis {i}",
                )
            )
        db.insert_posts(sid, posts)

        # 3. Call builder
        result = build_curators_for_export(["gauntlet"], feed_db=db)
    finally:
        db.close()

    rec = result["gauntlet"]
    assert len(rec["recent_posts"]) == post_count
    post = rec["recent_posts"][0]
    assert post["source_type"] == "twitter"
    assert post["link"].startswith("https://x.com/gauntlet_xyz/status/")
    assert post["snippet"].startswith("Risk analysis")
    assert post["full_text"].startswith("Full risk analysis")
    assert post["published_at"] == "2026-06-01T16:00:00"


def test_build_curators_for_export_without_feed() -> None:
    """Export a curator with empty posts and default risk when no feed is configured."""
    rec = build_curators_for_export(["gauntlet"], feed_db=None)["gauntlet"]
    assert rec["risk"] == {"status": "unknown"}
    assert rec["incidents"] == []
    assert rec["recent_posts"] == []


def test_build_curators_for_export_with_incidents() -> None:
    """Incident metadata reaches the JSON-compatible curator export record.

    1. Build the Gamma Research curator record without feed enrichment.
    2. Assert its incident and affected-vault context reach the export.
    3. Serialise the record and assert enum values become JSON strings.
    """

    result = build_curators_for_export(["gamma-research"], feed_db=None)
    record = result["gamma-research"]
    incident = record["incidents"][0]

    assert incident["incident_kind"] == "significant_loss"
    assert incident["severity"] == "significant_loss"
    assert incident["vault_addresses"] == [
        "0x998d7b14c123c1982404562b68eddb057b0477cb",
        "0xe9b725010a9e419412ed67d0fa5f3a5f40159d32",
    ]
    serialised = json.loads(json.dumps(record))
    assert serialised["risk"]["status"] == "unknown"
    assert serialised["incidents"][0]["severity"] == "significant_loss"


def test_build_curators_for_export_protocol_curator_alias() -> None:
    """Resolve a same-slug alias to its canonical protocol feed."""
    rec = build_curators_for_export(["hyperliquid"], feed_db=None)["hyperliquid"]
    assert rec["protocol_curator"] is True
    assert rec["canonical_feeder_id"] == "hyperliquid"


def test_build_curators_for_export_canonical_feeder(tmp_path: Path) -> None:
    """Alias curators fetch posts from the canonical feeder.

    1. Create temp feed DuckDB with posts stored under feeder_id 'usde'
    2. Call build_curators_for_export with ['ethena']
    3. Assert canonical_feeder_id == 'usde'
    4. Assert recent_posts contains the posts from the 'usde' feeder

    We use 'ethena' which is an alias curator pointing to canonical
    feeder 'usde' (a stablecoin feeder).
    """
    # 1. Create temp feed DuckDB with posts under 'usde'
    db = VaultPostDatabase(tmp_path / "test-feed.duckdb")
    try:
        source = TrackedPostSource(
            feeder_id="usde",
            name="Ethena USDe",
            role="stablecoin",
            website="https://ethena.fi/",
            source_type="twitter",
            source_key="ethena",
            canonical_url="https://x.com/ethena",
            mapping_file=Path("stablecoins/usde.yaml"),
        )
        sid = db.upsert_tracked_source(source)

        base_time = datetime.datetime(2026, 6, 1, 12, 0, 0)  # noqa: DTZ001
        post_count = 3
        posts = []
        for i in range(post_count):
            posts.append(
                CollectedPost(
                    external_post_id=f"usde-post-{i}",
                    title=f"Ethena update {i}",
                    post_url=f"https://x.com/ethena/status/{2000 + i}",
                    published_at=base_time + datetime.timedelta(hours=i),
                    fetched_at=base_time + datetime.timedelta(hours=i, minutes=5),
                    short_description=f"USDe news {i}",
                    full_text=f"Full USDe text {i}",
                )
            )
        db.insert_posts(sid, posts)

        # 2. Call builder with ethena (alias → usde)
        result = build_curators_for_export(["ethena"], feed_db=db)
    finally:
        db.close()

    # 3. Assert canonical_feeder_id
    assert "ethena" in result
    rec = result["ethena"]
    assert rec["canonical_feeder_id"] == "usde"

    # 4. Assert recent_posts come from usde feeder
    assert len(rec["recent_posts"]) == post_count
    assert rec["recent_posts"][0]["snippet"].startswith("USDe news")
