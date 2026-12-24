"""Real integration tests for the monthly vault report data sources and Ghost.

Each test is skipped unless its credentials are available.

.. code-block:: shell

    source .local-test.env && poetry run pytest tests/vault_report/test_vault_report_live.py
"""

import datetime
import os
import uuid
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from PIL import Image

from eth_defi.compat import native_datetime_utc_now
from eth_defi.vault_report.data import fetch_vault_report_data_from_r2
from eth_defi.vault_report.ghost import GhostAdminClient, GhostContentClient
from eth_defi.vault_report.podcasts import fetch_latest_podcast_episodes
from eth_defi.vault_report.post import REPORT_SLUG_PREFIX, extract_section_html, fetch_previous_report

GHOST_CONTENT_API_URL = os.environ.get("GHOST_CONTENT_API_URL")
GHOST_CONTENT_API_KEY = os.environ.get("GHOST_CONTENT_API_KEY")
GHOST_ADMIN_API_KEY = os.environ.get("GHOST_ADMIN_API_KEY")


@pytest.mark.skipif(not os.environ.get("R2_ALTERNATIVE_VAULT_METADATA_BUCKET_NAME"), reason="Private production R2 configuration needed")
def test_private_r2_vault_report_data(tmp_path: Path) -> None:
    """Download real production metrics and chart prices using authenticated R2.

    Exercises the generator's complete input refresh without Ghost writes.
    A second call must reuse the daily cache, preserving the price file's
    download timestamp. See the `R2 API <https://developers.cloudflare.com/r2/api/s3/>`__.

    :param tmp_path:
        Isolated cache, ensuring the first call actually contacts production.
    """
    data = fetch_vault_report_data_from_r2(tmp_path)
    assert len(data.vaults_df) > 0
    assert data.data_end_at > native_datetime_utc_now() - datetime.timedelta(days=7)
    assert {"id", "timestamp", "share_price"} <= set(pq.read_schema(data.prices_path).names)
    downloaded_at = data.prices_path.stat().st_mtime_ns
    cached = fetch_vault_report_data_from_r2(tmp_path)
    assert cached.prices_path == data.prices_path
    assert cached.prices_path.stat().st_mtime_ns == downloaded_at


@pytest.mark.skipif(not (GHOST_CONTENT_API_URL and GHOST_CONTENT_API_KEY), reason="GHOST_CONTENT_API_URL and GHOST_CONTENT_API_KEY needed")
def test_ghost_content_api_previous_report() -> None:
    """Find a preceding monthly report and its evergreen sections."""
    client = GhostContentClient(GHOST_CONTENT_API_URL, GHOST_CONTENT_API_KEY)
    post = fetch_previous_report(client, native_datetime_utc_now())
    assert post is not None
    assert post.slug.startswith(REPORT_SLUG_PREFIX)
    assert post.published_at is not None
    partners = extract_section_html(post.html, "partners")
    assert partners.startswith('<h2 id="partners">')
    assert "ghost.io" not in partners


@pytest.mark.skipif(not (GHOST_CONTENT_API_URL and GHOST_CONTENT_API_KEY), reason="GHOST_CONTENT_API_URL and GHOST_CONTENT_API_KEY needed")
def test_ghost_content_api_latest_podcasts() -> None:
    """Ghost returns the requested number of episodes in publication order."""
    count = 2
    episodes = fetch_latest_podcast_episodes(GhostContentClient(GHOST_CONTENT_API_URL, GHOST_CONTENT_API_KEY), count=count)
    assert len(episodes) == count
    assert [episode.published_at for episode in episodes] == sorted((episode.published_at for episode in episodes), reverse=True)
    assert all("episode" in episode.title.lower() for episode in episodes)


@pytest.mark.skipif(not (GHOST_CONTENT_API_URL and GHOST_ADMIN_API_KEY), reason="GHOST_CONTENT_API_URL and GHOST_ADMIN_API_KEY needed")
def test_ghost_admin_api_draft(tmp_path: Path):
    """Upload an image, create a draft post and delete it."""
    admin_url = os.environ.get("GHOST_ADMIN_API_URL") or GHOST_CONTENT_API_URL
    client = GhostAdminClient(admin_url, GHOST_ADMIN_API_KEY)

    image_path = tmp_path / "test.png"
    # Ghost resizes uploads and rejects a hand-made 1x1 PNG with "Unable to manipulate image"
    Image.new("RGB", (64, 64), (0, 200, 120)).save(image_path)
    image_url = client.upload_image(image_path)
    assert image_url.startswith("http")

    slug = f"test-vault-report-draft-{uuid.uuid4().hex[:8]}"
    post = client.create_or_update_draft("Test vault report draft", slug, f'<p>Test</p><figure class="kg-card kg-image-card"><img src="{image_url}"></figure>')
    try:
        assert post.status == "draft"
        assert client.fetch_post_by_slug(slug).id == post.id
    finally:
        client.delete_post(post.id)
    assert client.fetch_post_by_slug(slug) is None
