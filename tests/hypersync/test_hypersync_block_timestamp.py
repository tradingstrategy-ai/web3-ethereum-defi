"""Fetch block timestamp from hypersync."""

import datetime
import os

import pandas as pd
import pytest

from eth_defi.event_reader.multicall_timestamp import fetch_block_timestamps_multiprocess_auto_backend
from eth_defi.event_reader.timestamp_cache import BlockTimestampDatabase
from eth_defi.event_reader.web3factory import SimpleWeb3Factory
from eth_defi.hypersync.server import get_hypersync_server
from eth_defi.hypersync.utils import configure_hypersync_from_env

from hypersync import ClientConfig

from eth_defi.hypersync.hypersync_timestamp import get_block_timestamps_using_hypersync, get_hypersync_block_height, fetch_block_timestamps_using_hypersync_cached
from eth_defi.hypersync.session import create_throttled_hypersync_client, ThrottledHypersyncClient

HYPERSYNC_API_KEY = os.environ.get("HYPERSYNC_API_KEY")

# 2026-11-13: live CI timestamp reads hit shared-quota 429s; earlier runs passed.
pytestmark = [pytest.mark.skipif(not HYPERSYNC_API_KEY, reason="Set HYPERSYNC_API_KEY environment variable to run this test"), pytest.mark.hypersync_retry]


@pytest.fixture()
def hypersync_client() -> ThrottledHypersyncClient:
    """Use the configured Ethereum client so every explicit page is throttled.

    :return: Authenticated client using the shared local quota bucket.
    """
    client = configure_hypersync_from_env(1).hypersync_client
    assert client is not None, "Ethereum timestamp tests require the Hypersync backend"
    return client


@pytest.fixture()
def hypersync_polygon_client() -> ThrottledHypersyncClient:
    """Use the configured Polygon client with the same quota bucket as Ethereum.

    :return: Authenticated client using the shared local quota bucket.
    """
    client = configure_hypersync_from_env(137).hypersync_client
    assert client is not None, "Polygon timestamp tests require the Hypersync backend"
    return client


def test_get_block_timestamps_using_hypersync_cached(hypersync_client: ThrottledHypersyncClient, hypersync_polygon_client: ThrottledHypersyncClient, tmp_path):
    """Fill, reuse and separate per-chain caches with real Hypersync headers.

    1. Fill an empty Ethereum cache with 50 headers
    2. Reread from the warm cache and through the auto backend dispatcher
    3. Fill Polygon into its own file in the same cache directory

    Each chain reads 50 blocks to stay within the 100-block limit for cached reader tests.
    """

    cache_path = tmp_path

    blocks = fetch_block_timestamps_using_hypersync_cached(
        hypersync_client,
        chain_id=1,
        start_block=10_000_051,
        end_block=10_000_100,
        cache_path=cache_path,
    )
    # Every header in the range is cached, including blocks without transactions
    assert len(blocks) == 50
    assert blocks[10_000_100] == datetime.datetime(2020, 5, 4, 13, 45, 31)
    blocks.close()

    # Run again with warm cache
    blocks = fetch_block_timestamps_using_hypersync_cached(
        hypersync_client,
        chain_id=1,
        start_block=10_000_051,
        end_block=10_000_100,
        cache_path=cache_path,
    )
    assert len(blocks) == 50
    assert blocks[10_000_100] == datetime.datetime(2020, 5, 4, 13, 45, 31)
    blocks.close()

    # One more time with auto endpoint
    blocks = fetch_block_timestamps_multiprocess_auto_backend(
        hypersync_client=hypersync_client,
        chain_id=1,
        start_block=10_000_051,
        end_block=10_000_100,
        cache_path=cache_path,
        web3factory=SimpleWeb3Factory(None),
        step=10,
    )
    assert len(blocks) == 50
    assert blocks[10_000_100] == datetime.datetime(2020, 5, 4, 13, 45, 31)
    blocks.close()

    # Read another chain into the same cache directory
    blocks_polygon = fetch_block_timestamps_using_hypersync_cached(
        hypersync_polygon_client,
        chain_id=137,
        start_block=10_000_051,
        end_block=10_000_100,
        cache_path=cache_path,
    )
    assert len(blocks_polygon) == 50
    assert blocks_polygon[10_000_100] == pd.Timestamp("2021-01-24 22:32:30")
    blocks_polygon.close()

    assert BlockTimestampDatabase.get_database_file_chain(1, cache_path).exists()
    assert BlockTimestampDatabase.get_database_file_chain(137, cache_path).exists()


def test_stream_with_tuning_parameters():
    """Verify that all StreamConfig tuning parameters are accepted by hypersync 1.1.

    1. Create a ThrottledHypersyncClient with all platform-available tuning parameters
    2. Assert create_stream_config() maps stored parameters and overrides
    3. Run a small uncached query (100 blocks on Ethereum mainnet) end-to-end
       and check a known block hash and timestamp

    The response-byte param names vary by platform (macOS vs Linux wheels),
    so we detect which are available and test accordingly.
    """
    from eth_defi.hypersync.session import _STREAM_TUNING_PARAMS

    # 1. Build kwargs for platform-available response-byte params
    response_kwargs = {}
    if "response_bytes_ceiling" in _STREAM_TUNING_PARAMS:
        response_kwargs["response_bytes_ceiling"] = 500_000
    if "response_bytes_floor" in _STREAM_TUNING_PARAMS:
        response_kwargs["response_bytes_floor"] = 200_000
    if "response_bytes_target" in _STREAM_TUNING_PARAMS:
        response_kwargs["response_bytes_target"] = 400_000

    hypersync_url = get_hypersync_server(1)
    client = create_throttled_hypersync_client(
        ClientConfig(url=hypersync_url, bearer_token=HYPERSYNC_API_KEY),
        concurrency=5,
        batch_size=500,
        min_batch_size=100,
        max_batch_size=10_000,
        **response_kwargs,
    )

    # 2. Verify create_stream_config() produces correct StreamConfig
    config = client.create_stream_config()
    assert config.concurrency == 5
    assert config.batch_size == 500
    assert config.min_batch_size == 100
    assert config.max_batch_size == 10_000
    for key, expected in response_kwargs.items():
        assert getattr(config, key) == expected

    # Verify overrides work
    override_config = client.create_stream_config(concurrency=30)
    assert override_config.concurrency == 30
    assert override_config.batch_size == 500  # still from stored params

    # 3. Run a small query to verify end-to-end
    assert get_hypersync_block_height(client) > 10_000_000
    blocks = get_block_timestamps_using_hypersync(
        client,
        chain_id=1,
        start_block=10_000_001,
        end_block=10_000_100,
    )
    # Blocks without transactions are included
    # E.g https://etherscan.io/block/10000007
    assert len(blocks) == 100

    block = blocks[10_000_100]
    assert block.block_number == 10_000_100
    assert block.block_hash == "0x427b4ae39316c0df7ba6cd61a96bf668eff6e3ec01213b0fbc74f9b7a0726e7b"
    assert block.timestamp_as_datetime == datetime.datetime(2020, 5, 4, 13, 45, 31)
