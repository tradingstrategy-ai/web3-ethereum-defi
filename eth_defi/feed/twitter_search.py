"""Incremental Recent Search collection for tracked X accounts.

DuckDB holds query progress with the delivered posts, so a failed page can be
retried after restart. Each source row has its own coverage boundary because
multiple feeders can use the same X account.

See https://docs.x.com/x-api/posts/search-recent-posts.
"""

import datetime
import json
import logging
import re
import time
from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from http import HTTPStatus

import tweepy

from eth_defi.compat import native_datetime_utc_now
from eth_defi.feed.collector import CollectorRunSummary, record_x_posts
from eth_defi.feed.database import VaultPostDatabase
from eth_defi.feed.sources import TrackedPostSource
from eth_defi.feed.twitter_api import X_POST_FIELDS, XApiError, _tweet_to_collected_post, _x_api_read_with_retry

logger = logging.getLogger(__name__)

_SEARCH_STATE_KEY = "x_recent_search_v1"
_SEARCH_RETENTION = datetime.timedelta(days=7)
_SEARCH_QUERY_LIMIT = 512
_PROGRESS_INTERVAL_SECONDS = 60
_VALID_AUTHOR = re.compile(r"[a-zA-Z0-9_]{1,20}")


@dataclass(slots=True)
class XSearchConfig:
    """Coverage and request limits for Recent Search."""

    #: Maximum search pages per cycle.
    page_budget: int = 100
    #: Overlap with the last completed window in seconds.
    overlap_seconds: int = 600
    #: Delay before a post's creation time is eligible, in seconds.
    lag_seconds: int = 120
    #: Initial lookback for a new destination or filter, in seconds.
    initial_lookback_seconds: int = 28800
    #: Allow a seven-day first scan of existing sources with unknown coverage.
    backfill_unknown: bool = False
    #: Use numeric author IDs after verifying support on deployment.
    numeric_authors: bool = False
    #: Timeline types excluded from search and bootstrap.
    exclude: tuple[str, ...] = ()


def group_x_search_accounts(authors: Sequence[str], exclude: tuple[str, ...]) -> Iterator[tuple[str, list[str]]]:
    """Pack account terms into complete queries under the self-serve limit.

    :param authors: Validated X handles or numeric IDs in the desired order.
    :param exclude: Timeline exclusions in their API spelling.
    :return: Query strings and the accounts covered by each query.
    """

    suffix = "".join(f" -is:{operator}" for kind, operator in (("replies", "reply"), ("retweets", "retweet")) if kind in exclude)
    group = []
    terms = []
    length = 2 + len(suffix)
    for author in authors:
        if not _VALID_AUTHOR.fullmatch(author):
            raise ValueError(f"Invalid X search author {author!r}")
        term = f"from:{author}"
        if group and length + len(term) + 4 > _SEARCH_QUERY_LIMIT:
            yield f"({' OR '.join(terms)}){suffix}", group
            group, terms, length = [], [], 2 + len(suffix)
        length += len(term) + (4 if group else 0)
        group.append(author)
        terms.append(term)
    if group:
        yield f"({' OR '.join(terms)}){suffix}", group


@contextmanager
def _search_transaction(db: VaultPostDatabase) -> Iterator[None]:
    """Commit a delivered page together with its continuation."""
    db.con.execute("BEGIN")
    try:
        yield
        db.con.execute("COMMIT")
    except BaseException:
        db.con.execute("ROLLBACK")
        raise


def _fetch_search_page(client: tweepy.Client, window: dict) -> tweepy.Response:
    """Fetch one fixed-window page or change bounds after a rejected cursor."""

    def fetch() -> tweepy.Response:
        request = {
            "query": window["query"],
            "start_time": window["start"] + "Z",
            "max_results": 100,
            "sort_order": "recency",
            "tweet_fields": X_POST_FIELDS,
        }
        if window.get("until_id"):
            request["until_id"] = window["until_id"]
        else:
            request["end_time"] = window.get("recovery_end", window["end"]) + "Z"
        if window.get("token"):
            request["next_token"] = window["token"]
        return _x_api_read_with_retry(lambda: client.search_recent_tweets(**request), description="searching recent X posts", endpoint="search")

    try:
        try:
            return fetch()
        except XApiError as error:
            if error.status != HTTPStatus.BAD_REQUEST or not window.get("token") or "token" not in str(error).lower():
                raise
            logger.warning("X rejected a search continuation token, resuming from the last committed page")
            window.pop("token")
            # Without a committed ID the previous pages were empty. Replay
            # the original time bounds to recover their continuation.
            if window.get("oldest_id"):
                window["until_id"] = window["oldest_id"]
        return fetch()
    except XApiError as error:
        if error.status != HTTPStatus.BAD_REQUEST or "until_id" not in window or window.get("token"):
            raise
        logger.warning("X rejected the search ID bound, replaying the boundary second")
        del window["until_id"]
        boundary = datetime.datetime.fromisoformat(window["oldest_at"]) + datetime.timedelta(seconds=1)
        window["recovery_end"] = min(boundary.isoformat(timespec="seconds"), window["end"])
    return fetch()


def collect_twitter_search_posts(
    db: VaultPostDatabase,
    sources: Sequence[TrackedPostSource],
    handle_to_id: dict[str, str],
    bearer_token: str,
    config: XSearchConfig,
    *,
    summary: CollectorRunSummary,
    list_id: str | None,
    current_handles: dict[str, str] | None = None,
    recheck_handles: set[str] | None = None,
) -> bool:
    """Deliver Recent Search results in resumable UTC windows.

    Active windows survive restart. A roster change invalidates pending queries
    whose destination mappings changed, while completed coverage stays available
    per destination and author.

    :param db: Open post database that owns the deliveries and checkpoint.
    :param sources: Source destinations eligible for X collection.
    :param handle_to_id: Verified account IDs keyed by configured handle.
    :param bearer_token: App token for the Recent Search endpoint.
    :param config: Search limits, filters and account query mode.
    :param summary: Cycle summary to update as deliveries commit.
    :param list_id: Optional list whose verified coverage can seed search.
    :param current_handles: Current API handles keyed by configured handle.
    :param recheck_handles: Optional output set for accounts that need verification.
    :raises XApiError: If a search page cannot be fetched or validated.
    :return: Whether all resolved destinations reached the current boundary.
    """

    now = native_datetime_utc_now().replace(microsecond=0)
    end = now - datetime.timedelta(seconds=config.lag_seconds)
    # Leave room for request latency at the API's moving seven-day boundary.
    earliest = now - _SEARCH_RETENTION + datetime.timedelta(minutes=5)
    overlap = datetime.timedelta(seconds=config.overlap_seconds)
    policy = ",".join(config.exclude)
    state = json.loads(db.get_sync_state(_SEARCH_STATE_KEY) or '{"coverage": {}, "pending": []}')
    coverage = state["coverage"].setdefault(policy, {})
    previous_authors = state.setdefault("authors", {})
    list_coverage = json.loads(db.get_sync_state(f"x_list_coverage_v1:{list_id}") or "{}")
    existing_sources = set(db.get_tracked_sources_df()["source_id"])
    source_ids = db.upsert_tracked_sources(sources)
    destinations = {}
    authors = defaultdict(list)

    for source in sources:
        user_id = handle_to_id.get(source.source_key)
        if not user_id:
            continue
        source_id = source_ids[source.get_logical_key()]
        key = f"{user_id}:{source_id}"
        author = user_id if config.numeric_authors else (current_handles or {}).get(source.source_key, source.source_key.lower())
        if not _VALID_AUTHOR.fullmatch(author):
            logger.warning("Skipping invalid X search account %r", author)
            continue
        if not config.numeric_authors and previous_authors.get(key, author) != author:
            logger.warning("X handle changed for %s, replaying searchable coverage under @%s", key, author)
            coverage[key] = (earliest + overlap).isoformat()
        destinations[key] = (author, source_id, source)
        authors[author].append(key)

    pending = []
    invalidated = 0
    for window in state["pending"]:
        same_settings = window["policy"] == policy and window["numeric_authors"] == config.numeric_authors
        same_destinations = all(key in destinations and destinations[key][0] == author for key, author in window["destinations"].items())
        if not (same_settings and same_destinations):
            invalidated += 1
            continue
        if datetime.datetime.fromisoformat(window["start"]) < earliest:
            end_of_gap = min(earliest, datetime.datetime.fromisoformat(window["end"]))
            logger.warning("X search coverage gap from %s to %s UTC for %s", window["start"], end_of_gap, window["query"])
            if datetime.datetime.fromisoformat(window["end"]) <= earliest:
                continue
            window["start"] = earliest.isoformat()
            window.pop("token", None)
            if window.get("oldest_id"):
                window["until_id"] = window["oldest_id"]
        pending.append(window)
    if invalidated:
        logger.info("Replanning %d X search windows after settings or account mappings changed", invalidated)
    state["pending"] = pending
    in_progress = {key for window in pending for key in window["destinations"]}
    by_start = defaultdict(list)
    for author, keys in authors.items():
        ready = [key for key in keys if key not in in_progress and coverage.get(key, "") < end.isoformat()]
        if not ready:
            continue
        starts = []
        for key in ready:
            other_coverage = max((history[key] for stored_policy, history in state["coverage"].items() if stored_policy != policy and key in history), default=None)
            previous = coverage.get(key) or (None if other_coverage else list_coverage.get(key))
            if previous:
                start = datetime.datetime.fromisoformat(previous) - overlap
            elif config.backfill_unknown and not other_coverage and destinations[key][1] in existing_sources:
                start = earliest
                logger.warning("Backfilling existing X source %s from %s UTC with earlier coverage unknown", key, earliest)
            else:
                start = end - datetime.timedelta(seconds=config.initial_lookback_seconds)
                if other_coverage:
                    logger.warning("X filter changed for %s. Previous policy covered through %s UTC and the new policy starts at %s UTC", key, other_coverage, start)
                elif destinations[key][1] in existing_sources:
                    logger.warning("Older X search coverage is unknown for %s before %s UTC", key, start)
                else:
                    logger.info("Starting X search coverage for %s at %s UTC", key, start)
            if start < earliest:
                logger.warning("X search coverage gap for %s from %s to %s UTC", key, start, earliest)
            starts.append(max(start, earliest))
        by_start[min(starts)].append((author, ready))

    for start, accounts in sorted(by_start.items()):
        keys_by_author = dict(accounts)
        for query, grouped in group_x_search_accounts(sorted(keys_by_author), config.exclude):
            pending.append(
                {
                    "query": query,
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "policy": policy,
                    "numeric_authors": config.numeric_authors,
                    "destinations": {key: author for author in grouped for key in keys_by_author[author]},
                }
            )
    if not pending:
        return len(destinations) == len(sources)
    db.set_sync_state(_SEARCH_STATE_KEY, json.dumps(state))
    client = tweepy.Client(bearer_token=bearer_token)
    blocked = [window for window in pending if window.get("retry_at", "") > now.isoformat()]
    pending[:] = [window for window in pending if window.get("retry_at", "") <= now.isoformat()]
    last_progress = time.monotonic()
    for page in range(config.page_budget):
        if not pending:
            break
        if time.monotonic() - last_progress >= _PROGRESS_INTERVAL_SECONDS:
            logger.info("X search attempted %d of %d pages with %d windows pending", page, config.page_budget, len(pending) + len(blocked))
            last_progress = time.monotonic()
        window = pending[0]
        try:
            response = _fetch_search_page(client, window)
        except XApiError as error:
            if error.credits_depleted or error.status != HTTPStatus.BAD_REQUEST:
                raise
            window_error = str(error)
        else:
            token = (response.meta or {}).get("next_token")
            if response.errors:
                window_error = f"incomplete response: {response.errors}"
            elif token and token == window.get("token"):
                window_error = "repeated continuation token"
            else:
                window_error = None

        if window_error:
            logger.warning("Pausing X search window for %s: %s", window["query"], window_error)
            window["retry_at"] = (now + datetime.timedelta(days=1)).isoformat()
            blocked.append(pending.pop(0))
            db.set_sync_state(_SEARCH_STATE_KEY, json.dumps({**state, "pending": pending + blocked}))
            continue
        posts_by_id = defaultdict(list)
        for tweet in response.data or []:
            author_id = str(tweet.author_id)
            posts_by_id[author_id].append(tweet)
        expected_ids = {key.split(":", 1)[0] for key in window["destinations"]}
        if posts_by_id.keys() - expected_ids:
            logger.warning("X Search returned unexpected authors for %s, isolating the affected accounts", window["query"])
            pending.pop(0)
            terms = sorted(set(window["destinations"].values()))
            split = len(terms) // 2
            if split:
                # A cursor belongs to the old query. Start the smaller queries
                # at the last delivered ID to recover their unfinished range.
                for subset in (terms[:split], terms[split:]):
                    query, _ = next(group_x_search_accounts(subset, config.exclude))
                    child = {
                        **window,
                        "query": query,
                        "destinations": {key: author for key, author in window["destinations"].items() if author in subset},
                    }
                    child.pop("token", None)
                    if child.get("oldest_id"):
                        child["until_id"] = child["oldest_id"]
                    blocked.append(child)
            else:
                window["retry_at"] = (now + datetime.timedelta(days=1)).isoformat()
                blocked.append(window)
                if recheck_handles is not None:
                    recheck_handles.update(destinations[key][2].source_key for key in window["destinations"])
            db.set_sync_state(_SEARCH_STATE_KEY, json.dumps({**state, "pending": pending + blocked}))
            continue
        for tweet in response.data or []:
            if int(tweet.id) < int(window.get("oldest_id", tweet.id)) or "oldest_id" not in window:
                window["oldest_id"] = str(tweet.id)
                window["oldest_at"] = tweet.data["created_at"].removesuffix("Z").split("+")[0]
        with _search_transaction(db):
            for key in window["destinations"]:
                user_id = key.split(":", 1)[0]
                _, source_id, source = destinations[key]
                author_handle = (current_handles or {}).get(source.source_key, source.source_key)
                posts = [_tweet_to_collected_post(tweet.data, author_handle) for tweet in posts_by_id.get(user_id, [])]
                latest = window.setdefault("latest_by_user", {})
                for post in posts:
                    if post.published_at:
                        latest[user_id] = max(latest.get(user_id, ""), post.published_at.isoformat())
                latest_seen = datetime.datetime.fromisoformat(latest[user_id]) if user_id in latest else None
                summary.x_inserted_ids.update(record_x_posts(db, summary, source, source_id, posts, now, complete=not token, latest_seen=latest_seen))
                if not token:
                    coverage[key] = window["end"]
                    if not config.numeric_authors:
                        previous_authors[key] = destinations[key][0]
            pending.pop(0)
            if token:
                window["token"] = token
                pending.append(window)
            db.set_sync_state(_SEARCH_STATE_KEY, json.dumps({**state, "pending": pending + blocked}))
    pending.extend(blocked)
    if pending:
        oldest = min(window["start"] for window in pending)
        log = logger.warning if datetime.datetime.fromisoformat(oldest) < now - datetime.timedelta(days=6) else logger.info
        log("X search has %d pending windows with oldest coverage at %s UTC", len(pending), oldest)
    return not pending and len(destinations) == len(sources) and all(coverage.get(key, "") >= end.isoformat() for key in destinations)
