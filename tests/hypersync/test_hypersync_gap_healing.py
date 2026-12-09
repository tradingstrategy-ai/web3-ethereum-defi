"""Test that HyperSync timestamp gap healing and backfill work correctly.

Simulates HyperSync silently dropping blocks (as observed on fast chains
like Monad) and verifies the gap-healing loop detects and re-fetches them.

Also tests head-backfill scenarios where the caller requests blocks before
an existing cache, verifying that partial progress followed by retry does
not leave permanent holes.

No live HyperSync connection needed — uses mocked async generators.
"""

import asyncio
import datetime
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest

from eth_defi.event_reader.block_header import BlockHeader
from eth_defi.event_reader.timestamp_cache import BlockTimestampDatabase, BlockTimestampSlicer
from eth_defi.hypersync.hypersync_timestamp import (
    HypersyncFlaky,
    fetch_block_timestamps_using_hypersync_cached,
    fetch_block_timestamps_using_hypersync_cached_async,
    fetch_exact_block_timestamps_using_hypersync_cached_async,
    fetch_sparse_block_timestamps_using_hypersync_cached_async,
    fetch_timestamp_cache_headers_async,
    get_hypersync_block_height_with_retries,
    is_hypersync_rate_limit_error,
    raise_if_recoverable_hypersync_flaky,
)


def test_timestamp_pages_request_only_cache_fields() -> None:
    """Read inclusive block ranges through independently throttled pages.

    A simulated server truncation must advance from ``next_block``. Hashes
    and event logs are absent because the persistent cache stores neither.
    """
    requests: list[tuple[int, int]] = []

    async def fetch_page(query):
        requests.append((query.from_block, query.to_block))
        assert query.include_all_blocks
        assert not query.logs
        assert len(query.field_selection.block) == 2
        next_block = min(query.from_block + 2, query.to_block)
        blocks = [SimpleNamespace(number=number, timestamp=hex(1700000000 + number)) for number in range(query.from_block, next_block)]
        return SimpleNamespace(next_block=next_block, data=SimpleNamespace(blocks=blocks))

    async def fetch_headers():
        client = SimpleNamespace(get=fetch_page)
        return [header async for header in fetch_timestamp_cache_headers_async(client, 1, 1000, 1004, display_progress=False, validate_chain_id=False)]

    headers = asyncio.run(fetch_headers())
    assert requests == [(1000, 1005), (1002, 1005), (1004, 1005)]
    assert [header.block_number for header in headers] == list(range(1000, 1005))
    assert headers[-1].timestamp == 1700001004


def test_timestamp_cache_coalesces_nearby_holes(tmp_path: Path) -> None:
    """Detect interior holes and fetch nearby missing headers together.

    A partial backfill that saved some chunks before a 429 leaves holes
    whose first and last cached blocks already cover the requested range.
    The holes must still be detected and re-read. Re-reading the short
    interval between holes costs fewer provider requests than opening a
    stream for every missing block, and cached rows stay unique.

    :param tmp_path: Isolated persistent timestamp-cache directory.
    """
    database = BlockTimestampDatabase.create(1, tmp_path)
    try:
        blocks = [number for number in range(1000, 1100) if number not in (1020, 1050, 1080)]
        database.import_chain_data(1, pd.Series([1700000000 + number for number in blocks], index=blocks))
    finally:
        database.close()

    requested: list[tuple[int, int]] = []

    async def fetch_headers(client, chain_id, start_block, end_block, **kwargs):
        requested.append((start_block, end_block))
        for number in range(start_block, end_block + 1):
            yield _make_block_header(number)

    with patch("eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async", side_effect=fetch_headers):
        slicer = fetch_block_timestamps_using_hypersync_cached(MagicMock(), 1, 1000, 1099, cache_path=tmp_path, display_progress=False)
    try:
        assert requested == [(1020, 1080)]
        assert len(slicer) == 100
        assert slicer[1050] == datetime.datetime(2023, 11, 14, 22, 30, 50)
    finally:
        slicer.close()


def test_timestamp_cache_bridges_existing_and_requested_ranges(tmp_path: Path) -> None:
    """Keep the shared database dense when a caller requests a distant range.

    A previous cache boundary must be bridged even if price sampling starts
    later, so protocols can rely on complete timestamp coverage.

    :param tmp_path: Isolated timestamp-cache directory.
    """
    database = BlockTimestampDatabase.create(1, tmp_path)
    try:
        database.import_chain_data(1, pd.Series([1700000000 + number for number in range(1, 21)], index=range(1, 21)))
    finally:
        database.close()
    requested: list[tuple[int, int]] = []

    async def fetch_headers(client, chain_id, start_block, end_block, **kwargs):
        requested.append((start_block, end_block))
        for number in range(start_block, end_block + 1):
            yield _make_block_header(number)

    with patch("eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async", side_effect=fetch_headers):
        slicer = fetch_block_timestamps_using_hypersync_cached(MagicMock(), 1, 80, 90, cache_path=tmp_path, display_progress=False)
    try:
        assert requested == [(21, 90)]
        assert len(slicer) == 90  # noqa: PLR2004 -- fixed synthetic interval row count.
    finally:
        slicer.close()


def test_raise_if_recoverable_hypersync_flaky_wraps_and_passes_through():
    """Classify recoverable Hypersync errors and wrap them for retry loops.

    The Envio/HyperSync Rust client surfaces an exhausted request budget in two
    shapes: as an HTTP ``429`` status, or as a textual ``rate limited by server``
    message wrapped inside an ``inner receiver`` error. The textual form
    contains no ``429`` and previously slipped past the classifier, so the whole
    chain scan crashed instead of being retried. Near-head pagination failures
    must also be retryable. Unrelated errors are left for the caller's bare
    ``raise``.

    1. The production textual rate limit message becomes a HypersyncFlaky.
    2. The HTTP 429 form is classified as a rate limit; non-RuntimeError exceptions are not.
    3. A next_block_range pagination error becomes a HypersyncFlaky mentioning "stream pagination failed".
    4. An unrelated RuntimeError is left untouched (helper returns None).
    """

    # 1. The production textual rate limit message becomes a HypersyncFlaky.
    production_message = "inner receiver\n\nCaused by:\n    0: get initial data\n    1: rate limited by server (remaining=0/100 reqs, resets_in=15s). To increase your rate limits, upgrade your plan at https://envio.dev/app/api-tokens\n    2: "
    with pytest.raises(HypersyncFlaky, match="rate limited during stream setup \\[unit-test\\]"):
        raise_if_recoverable_hypersync_flaky(RuntimeError(production_message), "stream setup [unit-test]")

    # 2. The HTTP 429 form is classified as a rate limit; non-RuntimeError exceptions are not.
    assert is_hypersync_rate_limit_error(RuntimeError("HTTP 429 Too Many Requests")) is True
    assert is_hypersync_rate_limit_error(ValueError("rate limited")) is False

    # 3. A next_block_range pagination error becomes a HypersyncFlaky mentioning "stream pagination failed".
    pagination_message = "inner receiver\n\nCaused by:\n    server returned next_block 24535975 outside the requested range [24535975..24535985)"
    with pytest.raises(HypersyncFlaky, match="stream pagination failed"):
        raise_if_recoverable_hypersync_flaky(RuntimeError(pagination_message), "streaming [unit-test]")

    # 4. An unrelated RuntimeError is left untouched (helper returns None).
    assert raise_if_recoverable_hypersync_flaky(RuntimeError("connection reset"), "streaming [unit-test]") is None


def _make_block_header(block_number: int) -> BlockHeader:
    """Create a synthetic block header with deterministic timestamp."""
    return BlockHeader(
        block_number=block_number,
        block_hash=f"0x{block_number:064x}",
        timestamp=1_700_000_000 + block_number,
    )


def test_hypersync_gap_healing(tmp_path):
    """Verify that silently dropped HyperSync batches are detected and healed.

    Simulates HyperSync dropping blocks 1020-1029 and 1050-1059 on the
    initial stream, then returning complete data on the healing re-fetch.
    """

    chain_id = 1
    start_block = 1000
    end_block = 1099

    # Block ranges the first (broken) stream will skip (inclusive start, exclusive end)
    dropped_ranges = [(1020, 1030), (1050, 1060)]

    call_count = 0

    async def mock_get_timestamps(client, chain_id, start_block, end_block, timeout=120.0, display_progress=True, progress_throttle=10_000, validate_chain_id=True, reason=None):
        nonlocal call_count
        call_count += 1
        current_call = call_count

        for block_num in range(start_block, end_block + 1):
            # On first call only, simulate dropped batches
            if current_call == 1:
                if any(lo <= block_num < hi for lo, hi in dropped_ranges):
                    continue

            yield _make_block_header(block_num)

    async def _run():
        mock_client = MagicMock()

        with patch(
            "eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async",
            side_effect=mock_get_timestamps,
        ):
            slicer = await fetch_block_timestamps_using_hypersync_cached_async(
                client=mock_client,
                chain_id=chain_id,
                start_block=start_block,
                end_block=end_block,
                cache_path=tmp_path,
                display_progress=False,
            )

        return slicer

    slicer = asyncio.run(_run())

    # All 100 blocks should be present after healing
    assert len(slicer) == 100

    # Verify every block is accessible, including those that were initially dropped
    for block_num in range(start_block, end_block + 1):
        ts = slicer[block_num]
        expected = datetime.datetime(2023, 11, 14, 22, 13, 20) + datetime.timedelta(seconds=block_num)
        assert ts == expected, f"Block {block_num}: expected {expected}, got {ts}"

    # Initial fetch + 2 healing fetches (one per gap)
    assert call_count == 3

    slicer.close()


def test_legacy_sparse_hypersync_fetch_keeps_dense_cache(tmp_path):
    """Wide historical sampling still fills every intervening block.

    The compatibility entry point keeps its exclusive end and sampling inputs,
    while the shared database covers the complete resulting interval.
    """

    chain_id = 1
    cached_block = 1_010
    timestamp_db = BlockTimestampDatabase.create(chain_id, tmp_path)
    timestamp_db.import_chain_data(chain_id, pd.Series([1_700_001_010], index=[cached_block]))
    timestamp_db.close()
    fetch_calls: list[tuple[int, int]] = []

    async def mock_get_timestamps(client, chain_id, start_block, end_block, timeout=120.0, display_progress=True, progress_throttle=10_000, validate_chain_id=True, reason=None):
        fetch_calls.append((start_block, end_block))
        for number in range(start_block, end_block + 1):
            yield _make_block_header(number)

    async def _run():
        with patch(
            "eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async",
            side_effect=mock_get_timestamps,
        ):
            return await fetch_sparse_block_timestamps_using_hypersync_cached_async(
                client=MagicMock(),
                chain_id=chain_id,
                start_block=1_000,
                end_block=1_040,
                step=10,
                cache_path=tmp_path,
                display_progress=False,
                checkpoint_frequency=2,
            )

    slicer = asyncio.run(_run())

    # The exclusive end bound drops block 1 040 from the sampling grid
    assert fetch_calls == [(1_000, 1_030)]
    assert len(slicer) == 31  # noqa: PLR2004 -- fixed synthetic interval row count.
    assert slicer.get_last_block() == 1_030
    slicer.close()


def test_exact_hypersync_timestamp_fetch_accepts_irregular_blocks(tmp_path: Path) -> None:
    """Fetch irregular event blocks and all intervening timestamps.

    :param tmp_path:
        Isolated persistent timestamp-cache directory.
    :return:
        None.
    """

    fetch_calls: list[tuple[int, int]] = []

    async def mock_get_timestamps(client, chain_id, start_block, end_block, timeout=120.0, display_progress=True, progress_throttle=10_000, validate_chain_id=True, reason=None):
        """Yield every header in a dense request."""

        fetch_calls.append((start_block, end_block))
        for number in range(start_block, end_block + 1):
            yield _make_block_header(number)

    async def _run() -> BlockTimestampSlicer:
        """Run the exact collector with its network stream mocked."""

        with patch(
            "eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async",
            side_effect=mock_get_timestamps,
        ):
            return await fetch_exact_block_timestamps_using_hypersync_cached_async(
                client=MagicMock(),
                chain_id=1,
                block_numbers=(1_000, 1_033, 1_000),
                cache_path=tmp_path,
                display_progress=False,
            )

    slicer = asyncio.run(_run())

    assert fetch_calls == [(1_000, 1_033)]
    assert len(slicer) == 34  # noqa: PLR2004 -- fixed synthetic interval row count.
    assert slicer[1_033] == datetime.datetime(2023, 11, 14, 22, 30, 33)
    slicer.close()


def test_exact_timestamp_beyond_indexed_height_is_deferred(tmp_path: Path) -> None:
    """Never approximate an event timestamp from the indexed head's neighbour.

    The range collector may clip to the provider height, but an exact caller
    must receive a retryable failure if its event block is still unavailable.

    :param tmp_path: Isolated persistent timestamp-cache directory.
    :return: None after checking failure and retained partial indexed coverage.
    """

    async def fetch_headers(_client: object, _chain_id: int, start_block: int, end_block: int, **_kwargs: object) -> AsyncIterator[BlockHeader]:  # noqa: RUF029 -- fake asynchronous header iterator.
        """Return every header inside the provider's indexed range."""
        for number in range(start_block, end_block + 1):
            yield _make_block_header(number)

    with (
        patch("eth_defi.hypersync.hypersync_timestamp.is_hypersync_client", return_value=True),
        patch("eth_defi.hypersync.hypersync_timestamp._validate_hypersync_chain_id_async", new_callable=AsyncMock),
        patch("eth_defi.hypersync.hypersync_timestamp._fetch_hypersync_block_height_async", new_callable=AsyncMock, return_value=1005),
        patch("eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async", side_effect=fetch_headers),
    ):
        with pytest.raises(HypersyncFlaky, match="not indexed yet"):
            asyncio.run(fetch_exact_block_timestamps_using_hypersync_cached_async(client=MagicMock(), chain_id=1, block_numbers=[1000, 1010], cache_path=tmp_path, display_progress=False))
    database = BlockTimestampDatabase(1, tmp_path / "1-timestamps.duckdb")
    try:
        assert database.get_first_and_last_block() == (1000, 1005)
        assert database.get_count() == 6  # noqa: PLR2004 -- fixed synthetic interval row count.
    finally:
        database.close()


def test_hypersync_block_height_retry_helper_retries_flaky_error():
    """Verify that transient Hypersync height failures are retried."""
    mock_client = MagicMock()

    with (
        patch(
            "eth_defi.hypersync.hypersync_timestamp.get_hypersync_block_height",
            side_effect=[
                HypersyncFlaky("rate limited"),
                1234,
            ],
        ) as height_check,
        patch(
            "eth_defi.hypersync.hypersync_timestamp.time.sleep",
        ) as sleep_mock,
    ):
        height = get_hypersync_block_height_with_retries(
            mock_client,
            attempts=2,
            retry_sleep=1,
            reason="test-height",
        )

    assert height == 1234
    assert height_check.call_count == 2
    sleep_mock.assert_called_once_with(1)


def test_hypersync_cached_sync_retries_next_block_range_error(tmp_path):
    """Verify that the sync cached wrapper retries a flaky stream failure."""

    chain_id = 1
    start_block = 1000
    end_block = 1009
    call_count = 0

    async def mock_get_timestamps(client, chain_id, start_block, end_block, timeout=120.0, display_progress=True, progress_throttle=10_000, validate_chain_id=True, reason=None):
        nonlocal call_count
        call_count += 1

        if call_count == 1:
            raise HypersyncFlaky("Hypersync stream pagination failed: inner receiver")

        for block_num in range(start_block, end_block + 1):
            yield _make_block_header(block_num)

    with (
        patch(
            "eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async",
            side_effect=mock_get_timestamps,
        ),
        patch(
            "eth_defi.hypersync.hypersync_timestamp.asyncio.sleep",
            new_callable=AsyncMock,
        ),
    ):
        slicer = fetch_block_timestamps_using_hypersync_cached(
            client=MagicMock(),
            chain_id=chain_id,
            start_block=start_block,
            end_block=end_block,
            cache_path=tmp_path,
            display_progress=False,
            attempts=2,
        )

    assert call_count == 2
    assert len(slicer) == 10
    assert slicer[start_block] == datetime.datetime(2023, 11, 14, 22, 30)
    assert slicer[end_block] == datetime.datetime(2023, 11, 14, 22, 30, 9)

    slicer.close()


def test_hypersync_timestamp_fetch_uses_warm_cache_without_height_check(tmp_path):
    """Verify that a fully cached range does not call Hypersync."""

    chain_id = 1

    db = BlockTimestampDatabase.create(chain_id, tmp_path)
    existing_index = list(range(1000, 1100))
    existing_values = [1_700_000_000 + b for b in existing_index]
    db.import_chain_data(chain_id, pd.Series(data=existing_values, index=existing_index))
    db.close()

    async def _run():
        height_check = AsyncMock(return_value=1099)
        validate_chain = AsyncMock()

        with (
            patch(
                "eth_defi.hypersync.hypersync_timestamp.is_hypersync_client",
                return_value=True,
            ),
            patch(
                "eth_defi.hypersync.hypersync_timestamp._validate_hypersync_chain_id_async",
                validate_chain,
            ),
            patch(
                "eth_defi.hypersync.hypersync_timestamp._fetch_hypersync_block_height_async",
                height_check,
            ),
        ):
            slicer = await fetch_block_timestamps_using_hypersync_cached_async(
                client=MagicMock(),
                chain_id=chain_id,
                start_block=1000,
                end_block=1099,
                cache_path=tmp_path,
                display_progress=False,
            )

        return slicer, validate_chain, height_check

    slicer, validate_chain, height_check = asyncio.run(_run())

    assert len(slicer) == 100
    validate_chain.assert_not_awaited()
    height_check.assert_not_awaited()

    slicer.close()


def test_hypersync_head_backfill_respects_clipped_indexed_height(tmp_path):
    """Never stream past the Hypersync indexed height, including head backfills.

    Near-head overreads can surface as Rust receiver pagination errors, so the
    request end is clipped to the indexed height and the fetch ranges are
    rebuilt. The cached tail beyond the height stays readable.

    1. Cache has blocks 60-79; Hypersync has indexed only up to block 40
    2. Caller requests blocks 1-100
    3. Only blocks 1-40 are fetched in a single stream
    """

    chain_id = 1

    db = BlockTimestampDatabase.create(chain_id, tmp_path)
    existing_index = list(range(60, 80))
    existing_values = [1_700_000_000 + b for b in existing_index]
    db.import_chain_data(chain_id, pd.Series(data=existing_values, index=existing_index))
    db.close()

    fetch_calls = []

    async def mock_get_timestamps(client, chain_id, start_block, end_block, timeout=120.0, display_progress=True, progress_throttle=10_000, validate_chain_id=True, reason=None):
        fetch_calls.append((start_block, end_block))
        for block_num in range(start_block, end_block + 1):
            yield _make_block_header(block_num)

    async def _run():
        with (
            patch(
                "eth_defi.hypersync.hypersync_timestamp.is_hypersync_client",
                return_value=True,
            ),
            patch(
                "eth_defi.hypersync.hypersync_timestamp._validate_hypersync_chain_id_async",
                new_callable=AsyncMock,
            ),
            patch(
                "eth_defi.hypersync.hypersync_timestamp._fetch_hypersync_block_height_async",
                new_callable=AsyncMock,
                return_value=40,
            ),
            patch(
                "eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async",
                side_effect=mock_get_timestamps,
            ),
        ):
            slicer = await fetch_block_timestamps_using_hypersync_cached_async(
                client=MagicMock(),
                chain_id=chain_id,
                start_block=1,
                end_block=100,
                cache_path=tmp_path,
                display_progress=False,
            )

        return slicer

    slicer = asyncio.run(_run())

    assert fetch_calls == [(1, 40)]
    assert len(slicer) == 60
    assert slicer.get_last_block() == 79

    slicer.close()


def test_hypersync_gap_healing_persistent_gap(tmp_path):
    """Verify behaviour when a gap persists across all healing attempts.

    If HyperSync consistently drops the same blocks, the healing loop
    must retry up to max_heal_attempts (3), then fail instead of returning
    an incomplete dense database. Completed chunks remain available on retry.
    """

    chain_id = 1
    start_block = 1000
    end_block = 1049

    # Always drop blocks 1020-1024
    always_dropped = set(range(1020, 1025))

    call_count = 0

    async def mock_get_timestamps(client, chain_id, start_block, end_block, timeout=120.0, display_progress=True, progress_throttle=10_000, validate_chain_id=True, reason=None):
        nonlocal call_count
        call_count += 1

        for block_num in range(start_block, end_block + 1):
            if block_num in always_dropped:
                continue
            yield _make_block_header(block_num)

    async def _run():
        mock_client = MagicMock()

        with (
            patch(
                "eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async",
                side_effect=mock_get_timestamps,
            ),
            patch(
                "eth_defi.hypersync.hypersync_timestamp.asyncio.sleep",
            ),
        ):
            slicer = await fetch_block_timestamps_using_hypersync_cached_async(
                client=mock_client,
                chain_id=chain_id,
                start_block=start_block,
                end_block=end_block,
                cache_path=tmp_path,
                display_progress=False,
            )

        return slicer

    with pytest.raises(HypersyncFlaky, match="dense timestamp coverage incomplete"):
        asyncio.run(_run())
    assert call_count == 4
    database = BlockTimestampDatabase(chain_id, tmp_path / f"{chain_id}-timestamps.duckdb")
    try:
        assert database.get_count() == 45
    finally:
        database.close()


@pytest.mark.parametrize("missing", [1000, 1049])
def test_dense_timestamp_omitted_boundary_is_rejected(tmp_path: Path, missing: int) -> None:
    """Reject silent omissions at the first or last requested block.

    Interior-gap detection cannot see absent boundary rows. A final interval
    count must refuse to report dense coverage while retaining committed rows.

    :param tmp_path: Isolated persistent cache directory.
    :param missing: Boundary deliberately omitted by the provider.
    :return: None after confirming failure and durable partial progress.
    """

    async def fetch_headers(_client: object, _chain_id: int, start_block: int, end_block: int, **_kwargs: object) -> AsyncIterator[BlockHeader]:  # noqa: RUF029 -- fake asynchronous header iterator.
        """Yield the range with one missing boundary header."""
        for number in range(start_block, end_block + 1):
            if number != missing:
                yield _make_block_header(number)

    with patch("eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async", side_effect=fetch_headers):
        with pytest.raises(HypersyncFlaky, match="dense timestamp coverage incomplete"):
            asyncio.run(fetch_block_timestamps_using_hypersync_cached_async(MagicMock(), 1, 1000, 1049, cache_path=tmp_path, display_progress=False))
    database = BlockTimestampDatabase(1, tmp_path / "1-timestamps.duckdb")
    try:
        assert database.get_count() == 49  # noqa: PLR2004 -- fixed synthetic interval row count.
    finally:
        database.close()


def test_hypersync_head_backfill_no_holes(tmp_path):
    """Verify that head-backfill correctly fetches only the missing head range.

    1. Cache already has blocks 50-99
    2. Caller requests blocks 1-60 (needs head backfill)
    3. The function should fetch only blocks 1-49 (the head gap)
    4. All requested blocks 1-60 must be accessible with their own timestamps
    """

    chain_id = 1

    db = BlockTimestampDatabase.create(chain_id, tmp_path)
    existing_index = list(range(50, 100))
    existing_values = [1_700_000_000 + b for b in existing_index]
    db.import_chain_data(chain_id, pd.Series(data=existing_values, index=existing_index))
    db.close()

    fetch_calls = []

    async def mock_get_timestamps(client, chain_id, start_block, end_block, timeout=120.0, display_progress=True, progress_throttle=10_000, validate_chain_id=True, reason=None):
        fetch_calls.append((start_block, end_block))
        for block_num in range(start_block, end_block + 1):
            yield _make_block_header(block_num)

    async def _run():
        with patch(
            "eth_defi.hypersync.hypersync_timestamp.fetch_timestamp_cache_headers_async",
            side_effect=mock_get_timestamps,
        ):
            slicer = await fetch_block_timestamps_using_hypersync_cached_async(
                client=MagicMock(),
                chain_id=chain_id,
                start_block=1,
                end_block=60,
                cache_path=tmp_path,
                display_progress=False,
            )

        return slicer

    slicer = asyncio.run(_run())

    assert fetch_calls == [(1, 49)]
    # Head backfill 1-49 plus the existing 50-99
    assert len(slicer) == 99

    # Verify no holes — every block in the requested range is accessible
    for block_num in range(1, 61):
        expected = datetime.datetime(2023, 11, 14, 22, 13, 20) + datetime.timedelta(seconds=block_num)
        assert slicer[block_num] == expected, f"Block {block_num}: expected {expected}"

    slicer.close()
