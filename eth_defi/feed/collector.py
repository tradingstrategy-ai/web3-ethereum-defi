"""Vault post collection and feed normalisation."""

import calendar
import datetime
import hashlib
import html
import logging
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator, Sequence

import feedparser
import joblib
import requests
from joblib import Parallel, delayed
from tqdm_loggable.auto import tqdm

from eth_defi.compat import native_datetime_utc_fromtimestamp, native_datetime_utc_now
from eth_defi.event_reader.webshare import ProxyRotator, load_proxy_rotator
from eth_defi.feed.database import CollectedPost, VaultPostDatabase
from eth_defi.feed.sources import TrackedPostSource
from eth_defi.feed.twitter_api import TwitterUserCache, fetch_tweets_from_x_list, fetch_user_tweets, x_api_usage

logger = logging.getLogger(__name__)


#: Feed responses worth retrying through another egress IP, then directly.
_RETRYABLE_STATUS_CODES = {403, 408, 429, 500, 502, 503, 504}

#: Bridge responses that may mean LinkedIn put the company page behind its login wall.
#: ``rsshub-balancer.virworks.moe`` answers 502 and older RSSHub instances answer 503.
_AUTH_BLOCK_CANDIDATE_STATUS_CODES = {502, 503}

#: Smallest title/description preview that can accommodate an ellipsis.
_MIN_POST_PREVIEW_LENGTH = 4


class AllBridgesFailedError(RuntimeError):
    """Raised when every bridge URL for a social feed source fails.

    :param source_label: Human-readable source type label for error messages.
    :param canonical_url: Canonical source URL for diagnostics.
    :param bridge_errors: List of ``(url, http_status_or_none)`` for each attempt.
      ``None`` for the status code indicates a non-HTTP failure such as a timeout.
    """

    def __init__(
        self,
        source_label: str,
        canonical_url: str,
        bridge_errors: list[tuple[str, int | None]],
    ):
        self.bridge_errors = bridge_errors
        error_parts = [f"{url}: HTTP {code}" if code is not None else f"{url}: connection error" for url, code in bridge_errors]
        super().__init__(f"Could not fetch {source_label} feed for {canonical_url}: {'; '.join(error_parts)}")

    @property
    def indicates_auth_block(self) -> bool:
        """Return True when a bridge answered with HTTP 502 or 503 (possible LinkedIn auth barrier).

        RSSHub bridges answer 502 or 503 when LinkedIn redirects their unauthenticated
        scraper to the login page for this company. A bridge-wide outage produces the same
        status codes, so this is only a candidate: auto-disabling additionally requires the
        bridge to have served other companies in the same run, see
        :py:func:`~eth_defi.feed.sources.auto_disable_failed_linkedin_sources`.
        Connection errors and other statuses never indicate an auth barrier.
        """
        return bool(self.bridge_errors) and any(code in _AUTH_BLOCK_CANDIDATE_STATUS_CODES for _, code in self.bridge_errors)


#: Default Twitter/X RSS bridge URL templates used when no ``TWITTER_FEED_URL_TEMPLATES``
#: environment variable is set.  Each template must contain a ``{handle}`` placeholder.
#: Verified working as of 2026-09-14.
DEFAULT_TWITTER_URL_TEMPLATES: list[str] = [
    "https://nitter.cf/{handle}/rss",
]

#: Default LinkedIn RSS bridge URL templates used when no ``LINKEDIN_FEED_URL_TEMPLATES``
#: environment variable is set.  Each template must contain a ``{company_id}`` placeholder.
#: Verified working as of 2026-10-26.  The previous instances (``rsshub.pseudoyu.com``,
#: ``rss.owo.nz`` and ``rsshub.umzzz.com``) stopped serving LinkedIn on 2026-10-10, and
#: this was the only `listed public RSSHub instance <https://docs.rsshub.app/guide/instances>`__
#: still returning LinkedIn posts.  It is community-run, so expect to replace it again.
#:
#: .. note::
#:
#:     RSSHub bridges rely on unauthenticated LinkedIn access.  LinkedIn serves public
#:     company post feeds only for large or verified organisations.  Smaller companies
#:     redirect unauthenticated scrapers to the login page, causing bridges to return
#:     502 or 503 (the bridge's error page does not say why).  When a source fails this
#:     way while the bridge serves other companies in the same run, the standard scan
#:     writes ``linkedin-rss-hub-disabled-at`` to the feeder YAML so future runs skip the
#:     source without retrying.
DEFAULT_LINKEDIN_URL_TEMPLATES: list[str] = [
    "https://rsshub-balancer.virworks.moe/linkedin/company/{company_id}/posts",
]


@dataclass(slots=True)
class CollectorRunSummary:
    """Summary counters for one collector run."""

    #: Number of configured sources seen at the start of the run.
    sources_loaded: int = 0
    #: Number of sources collected successfully.
    sources_succeeded: int = 0
    #: Number of sources that failed or were skipped with an error.
    sources_failed: int = 0
    #: Number of feeder YAML files where all sources were disabled.
    feeders_skipped: int = 0
    #: Total number of parsed posts returned by all successful source reads.
    posts_fetched: int = 0
    #: Number of newly inserted posts after deduplication.
    posts_inserted: int = 0
    #: Per-source collection results for dashboard rendering.
    source_results: list["CollectedSourceResult"] | None = None
    #: Twitter collection method used: "list", "rss-bridge", or None if no Twitter sources.
    twitter_method: str | None = None
    #: Distinct X post IDs inserted during the cycle.
    x_inserted_ids: set[str] = field(default_factory=set)
    #: X stage failure or partial coverage explanation.
    x_issue: str | None = None
    #: Raw resource and request counts, as reported by the API boundary.
    x_usage: dict[str, int] = field(default_factory=dict)
    #: Duration of the RSS phase in seconds.
    rss_duration_seconds: float | None = None
    #: Duration of the LinkedIn phase in seconds.
    linkedin_duration_seconds: float | None = None
    #: Duration of the Twitter phase in seconds.
    twitter_duration_seconds: float | None = None
    #: Total scan duration in seconds.
    total_duration_seconds: float | None = None
    #: Stablecoin rate side-job status: disabled, skipped_recent, succeeded, or failed.
    stablecoin_rate_status: str | None = None
    #: Stablecoin rate side-job summary when a refresh ran successfully.
    stablecoin_rate_summary: Any | None = None
    #: Stablecoin rate side-job error when an unexpected refresh exception was caught.
    stablecoin_rate_error: str | None = None


@dataclass(slots=True)
class CollectedSourceResult:
    """Detailed collection result for one tracked source."""

    #: Canonical feeder slug for the collected source.
    feeder_id: str
    #: Human-readable feeder name for diagnostics.
    name: str
    #: Feeder role such as protocol, curator, or vault.
    role: str
    #: Source transport type such as rss, twitter, or linkedin.
    source_type: str
    #: Final status for this source, such as success or failed.
    status: str
    #: Number of parsed posts fetched from this source.
    posts_fetched: int = 0
    #: Number of inserted posts after deduplication.
    posts_inserted: int = 0
    #: Titles or short descriptions of posts newly inserted in this scan.
    #:
    #: Each preview is normalised and capped at 80 characters for the
    #: operator dashboard.  The database remains the authoritative store for
    #: complete post text.
    inserted_post_previews: list[str] = field(default_factory=list)
    #: Last published timestamp seen in this source, if any.
    last_post_published_at: datetime.datetime | None = None
    #: Error message when the source failed or was skipped.
    error: str | None = None
    #: True when all bridge attempts failed and at least one returned HTTP 503 (LinkedIn auth barrier).
    auth_blocked: bool = False


def _deduplicate_urls(urls: Sequence[str]) -> list[str]:
    """Deduplicate URLs while preserving order."""

    seen: set[str] = set()
    result = []
    for url in urls:
        if url and url not in seen:
            seen.add(url)
            result.append(url)
    return result


def _expand_feed_url_templates(url_templates: Sequence[str], **kwargs: str) -> list[str]:
    """Expand URL templates for social feed bridges."""

    return _deduplicate_urls([template.strip().format(**kwargs) for template in url_templates if template.strip()])


def build_twitter_rss_feed_urls(
    handle: str,
    base_urls: Sequence[str],
    *,
    url_templates: Sequence[str] | None = None,
) -> list[str]:
    """Build live feed URLs for a Twitter handle."""

    urls = [f"{base_url.rstrip('/')}/{handle}/rss" for base_url in base_urls if base_url.strip()]
    urls.extend(_expand_feed_url_templates(url_templates or [], handle=handle))
    return _deduplicate_urls(urls)


def build_linkedin_rss_feed_urls(company_id: str, url_templates: Sequence[str]) -> list[str]:
    """Build live feed URLs for a LinkedIn company id."""

    return _expand_feed_url_templates(url_templates, company_id=company_id)


def _normalise_whitespace(text: str) -> str:
    """Collapse whitespace and strip simple HTML markup."""

    without_tags = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(without_tags)).strip()


def _extract_post_url(entry) -> str | None:
    """Extract a canonical post URL from one feed entry."""

    link = entry.get("link")
    if isinstance(link, str) and link.strip():
        return link.strip()
    return None


def _extract_entry_text(entry) -> str:
    """Extract the best available full-text candidate from a feed entry."""

    content_items = entry.get("content")
    if isinstance(content_items, list):
        for item in content_items:
            value = item.get("value") if isinstance(item, dict) else None
            if value:
                return _normalise_whitespace(value)

    for key in ("summary", "description", "title"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return _normalise_whitespace(value)

    return ""


def _extract_title(entry) -> str | None:
    """Extract a normalised title from a feed entry."""

    title = entry.get("title")
    if isinstance(title, str) and title.strip():
        return _normalise_whitespace(title.strip())
    return None


def _extract_short_description(entry, full_text: str, max_length: int = 200) -> str:
    """Create a short description for a feed entry."""

    title = _extract_title(entry)
    if title:
        return title[:max_length]
    return full_text[:max_length]


def _format_inserted_post_preview(post: CollectedPost, max_length: int = 80) -> str:
    """Create a bounded dashboard preview for a newly persisted post.

    Titles are preferred because they make the dashboard easy to scan.  Some
    social posts have no title, so their already-normalised short description
    becomes the fallback.  The bound keeps a large initial feed backfill from
    making daemon logs unmanageably wide.

    :param post:
        Newly inserted normalised post.
    :param max_length:
        Maximum preview length, including the ellipsis when truncation occurs.
    :return:
        Whitespace-normalised title or short description, capped at
        ``max_length`` characters.
    """

    assert max_length >= _MIN_POST_PREVIEW_LENGTH, f"Expected max_length of at least {_MIN_POST_PREVIEW_LENGTH}, got {max_length}"
    text = _normalise_whitespace(post.title or post.short_description)
    if len(text) <= max_length:
        return text
    return f"{text[: max_length - 3].rstrip()}..."


def _extract_published_at(entry) -> datetime.datetime | None:
    """Convert feedparser time tuples to naive UTC datetimes."""

    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        value = entry.get(key)
        if value:
            return native_datetime_utc_fromtimestamp(calendar.timegm(value))
    return None


def _build_fallback_external_post_id(
    *,
    source: TrackedPostSource,
    post_url: str | None,
    published_at: datetime.datetime | None,
    title: str,
) -> str:
    """Build a deterministic external post ID when feeds do not provide one."""

    if post_url and published_at:
        payload = f"url-ts:{post_url}|{published_at.isoformat()}"
    elif post_url:
        payload = f"url:{post_url}"
    else:
        timestamp_part = published_at.isoformat() if published_at else ""
        payload = f"source:{source.source_key}|ts:{timestamp_part}|title:{title}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _extract_external_post_id(
    source: TrackedPostSource,
    entry,
    *,
    post_url: str | None,
    published_at: datetime.datetime | None,
) -> str:
    """Extract or synthesise a stable external post ID."""

    for key in ("id", "guid"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    title = entry.get("title") if isinstance(entry.get("title"), str) else ""
    return _build_fallback_external_post_id(
        source=source,
        post_url=post_url,
        published_at=published_at,
        title=title,
    )


def _parse_feed_entries(source: TrackedPostSource, feed_content: bytes, max_posts: int) -> list[CollectedPost]:
    """Parse RSS or Atom feed content into collected posts."""

    parsed = feedparser.parse(feed_content)
    if getattr(parsed, "bozo", False) and not parsed.entries:
        raise ValueError(f"Feed parse failed for {source.canonical_url}: {parsed.bozo_exception}")

    fetched_at = native_datetime_utc_now()
    posts = []

    for entry in list(parsed.entries)[:max_posts]:
        title = _extract_title(entry)
        post_url = _extract_post_url(entry)
        published_at = _extract_published_at(entry)
        full_text = _extract_entry_text(entry)
        short_description = _extract_short_description(entry, full_text, max_length=200)
        external_post_id = _extract_external_post_id(
            source,
            entry,
            post_url=post_url,
            published_at=published_at,
        )

        posts.append(
            CollectedPost(
                external_post_id=external_post_id,
                title=title,
                post_url=post_url,
                published_at=published_at,
                fetched_at=fetched_at,
                short_description=short_description,
                full_text=full_text,
                ai_summary=None,
            )
        )

    return posts


def _build_proxy_dict(proxy_rotator: ProxyRotator | None) -> dict[str, str] | None:
    """Build a ``requests`` proxy dictionary for the active Webshare proxy."""

    if proxy_rotator is None:
        return None

    proxy_url = proxy_rotator.current().to_proxy_url()
    return {
        "http": proxy_url,
        "https": proxy_url,
    }


def fetch_feed_proxy_rotator() -> ProxyRotator | None:
    """Fetch an optional Webshare proxy rotator for feed fetching."""

    try:
        return load_proxy_rotator()
    except requests.RequestException as e:
        logger.warning("Could not load Webshare proxy rotator, falling back to direct requests: %s", e)
        return None


def load_feed_proxy_rotator() -> ProxyRotator | None:
    """Backwards-compatible alias for :func:`fetch_feed_proxy_rotator`."""

    return fetch_feed_proxy_rotator()


@contextmanager
def _tqdm_joblib_progress(progress_bar) -> Iterator[None]:
    """Patch Joblib batch completion callbacks to update a tqdm progress bar."""

    original_callback = joblib.parallel.BatchCompletionCallBack

    class TqdmBatchCompletionCallback(original_callback):
        """Update tqdm when a Joblib batch completes."""

        def __call__(self, *args, **kwargs):
            progress_bar.update(n=self.batch_size)
            return super().__call__(*args, **kwargs)

    joblib.parallel.BatchCompletionCallBack = TqdmBatchCompletionCallback
    try:
        yield
    finally:
        joblib.parallel.BatchCompletionCallBack = original_callback
        progress_bar.close()


def _fetch_feed_content(
    url: str,
    timeout: float,
    *,
    proxy_rotator: ProxyRotator | None = None,
    max_proxy_rotations: int = 3,
) -> bytes:
    """Fetch a feed with bounded retries through the shared proxy pool.

    Retryable HTTP responses and transport errors rotate the proxy, then fall
    back to a direct request once the rotation limit is reached. Only a
    Requests ``ProxyError`` that still matches the rotator generation can be
    recorded in shared failure state. Another worker may have changed the
    current proxy while the request was in flight.

    :param url: Feed URL.
    :param timeout: Request timeout in seconds per attempt.
    :param proxy_rotator: Optional pool shared by feed workers.
    :param max_proxy_rotations: Maximum rotations before one direct attempt.
    :return: Feed response body.
    :raises requests.HTTPError: A non-retryable HTTP response or an HTTP error on the direct attempt.
    :raises OSError: A transport error on a direct request.
    """

    rotations = 0
    while True:
        generation = proxy_rotator.generation if proxy_rotator is not None else None
        try:
            response = requests.get(
                url,
                timeout=timeout,
                headers={"User-Agent": "web3-ethereum-defi/vault-post-database"},
                proxies=_build_proxy_dict(proxy_rotator),
            )
        except OSError as exc:
            if proxy_rotator is None:
                raise
            reason = type(exc).__name__
            failure_reason = reason if isinstance(exc, requests.exceptions.ProxyError) else None
        else:
            # A response describes this feed request. Missing feeds fail immediately,
            # and temporary HTTP errors may rotate without blocking a shared proxy.
            if proxy_rotator is None or response.status_code not in _RETRYABLE_STATUS_CODES:
                response.raise_for_status()
                return response.content
            reason = f"HTTP {response.status_code}"
            failure_reason = None

        if rotations < max_proxy_rotations:
            rotations += 1
            proxy_rotator.rotate(
                expected_generation=generation,
                reason=reason if failure_reason is None else None,
                failure_reason=failure_reason,
            )
        else:
            logger.warning("Proxy-backed feed fetch failed for %s (%s), retrying direct", url, reason)
            proxy_rotator = None


def collect_posts_for_source(
    source: TrackedPostSource,
    *,
    max_posts_per_source: int,
    request_timeout: float,
    twitter_rss_base_urls: Sequence[str],
    twitter_url_templates: Sequence[str] | None = None,
    linkedin_url_templates: Sequence[str] | None = None,
    proxy_rotator: ProxyRotator | None = None,
    max_proxy_rotations: int = 3,
    twitter_bearer_token: str | None = None,
    twitter_user_cache: TwitterUserCache | None = None,
) -> list[CollectedPost]:
    """Collect posts for one tracked source."""

    if source.source_type == "rss":
        feed_content = _fetch_feed_content(
            source.canonical_url,
            timeout=request_timeout,
            proxy_rotator=proxy_rotator,
            max_proxy_rotations=max_proxy_rotations,
        )
        return _parse_feed_entries(source, feed_content, max_posts=max_posts_per_source)

    if source.source_type == "twitter":
        # Try X API v2 first when bearer token is configured
        if twitter_bearer_token and twitter_user_cache:
            try:
                cached = twitter_user_cache.get(source.source_key)
                if cached:
                    posts = fetch_user_tweets(
                        cached.user_id,
                        twitter_bearer_token,
                        source.source_key,
                        max_tweets=max_posts_per_source,
                    )
                    if posts:
                        return posts
            except Exception as e:
                logger.warning(
                    "X API failed for @%s, falling back to RSS bridges: %s",
                    source.source_key,
                    e,
                )

        candidate_urls = build_twitter_rss_feed_urls(
            source.source_key,
            twitter_rss_base_urls,
            url_templates=twitter_url_templates,
        )
    elif source.source_type == "linkedin":
        candidate_urls = build_linkedin_rss_feed_urls(
            source.source_key,
            linkedin_url_templates or [],
        )
    else:
        raise ValueError(f"Unsupported source type: {source.source_type}")

    errors: list[tuple[str, int | None]] = []
    for candidate_url in candidate_urls:
        try:
            # Bridge URLs are third-party RSS bridge instances (xcancel, RSSHub).
            # When a bridge returns 503 it means the upstream platform (LinkedIn/Twitter)
            # is blocking the bridge's scraper — rotating our egress proxy to reach the
            # same bridge won't change the upstream response.  Skip proxy rotation for
            # bridge candidate URLs to avoid wasting time and polluting proxy failure stats.
            feed_content = _fetch_feed_content(
                candidate_url,
                timeout=request_timeout,
            )
            return _parse_feed_entries(source, feed_content, max_posts=max_posts_per_source)
        except requests.HTTPError as e:
            status_code = e.response.status_code if e.response is not None else None
            errors.append((candidate_url, status_code))
        except (requests.RequestException, ValueError, OSError) as e:
            errors.append((candidate_url, None))

    source_label = "Twitter bridge" if source.source_type == "twitter" else "LinkedIn bridge"
    raise AllBridgesFailedError(source_label, source.canonical_url, errors)


def _collect_posts_for_source_worker(
    idx: int,
    source: TrackedPostSource,
    *,
    max_posts_per_source: int,
    request_timeout: float,
    request_delay_seconds: float,
    twitter_rss_base_urls: Sequence[str],
    twitter_url_templates: Sequence[str],
    linkedin_url_templates: Sequence[str],
    proxy_rotator: ProxyRotator | None,
    max_proxy_rotations: int,
    twitter_bearer_token: str | None = None,
    twitter_user_cache: TwitterUserCache | None = None,
) -> tuple[TrackedPostSource, list[CollectedPost] | None, CollectedSourceResult]:
    """Collect one source in a worker thread and return structured status."""

    # Use the shared proxy rotator directly instead of cloning per-source.
    # rotate() is thread-safe, so each worker call advances to the next proxy
    # and consecutive requests to the same domain (e.g. medium.com) come from
    # different IPs.  Cloning per-source resets the index and causes proxy reuse.
    checked_rotator = proxy_rotator
    if checked_rotator is not None:
        # Proactive pre-request rotation so consecutive requests to the same
        # domain come from different IPs — not a proxy failure.
        checked_rotator.rotate(reason=f"new source request: {source.canonical_url}")

    if request_delay_seconds > 0:
        time.sleep(request_delay_seconds)

    if source.source_type == "twitter" and not (twitter_rss_base_urls or twitter_url_templates or twitter_bearer_token):
        error = f"Twitter live feed bridge not configured for {source.canonical_url}"
        return (
            source,
            None,
            CollectedSourceResult(
                feeder_id=source.feeder_id,
                name=source.name,
                role=source.role,
                source_type=source.source_type,
                status="failed",
                error=error,
            ),
        )

    if source.source_type == "linkedin" and not linkedin_url_templates:
        error = f"LinkedIn live feed bridge not configured for {source.canonical_url}"
        return (
            source,
            None,
            CollectedSourceResult(
                feeder_id=source.feeder_id,
                name=source.name,
                role=source.role,
                source_type=source.source_type,
                status="failed",
                error=error,
            ),
        )

    try:
        posts = collect_posts_for_source(
            source,
            max_posts_per_source=max_posts_per_source,
            request_timeout=request_timeout,
            twitter_rss_base_urls=twitter_rss_base_urls,
            twitter_url_templates=twitter_url_templates,
            linkedin_url_templates=linkedin_url_templates,
            proxy_rotator=checked_rotator,
            max_proxy_rotations=max_proxy_rotations,
            twitter_bearer_token=twitter_bearer_token,
            twitter_user_cache=twitter_user_cache,
        )
    except (requests.RequestException, ValueError, RuntimeError) as e:
        auth_blocked = isinstance(e, AllBridgesFailedError) and e.indicates_auth_block
        return (
            source,
            None,
            CollectedSourceResult(
                feeder_id=source.feeder_id,
                name=source.name,
                role=source.role,
                source_type=source.source_type,
                status="failed",
                error=str(e),
                auth_blocked=auth_blocked,
            ),
        )

    latest_post_at = max((post.published_at for post in posts if post.published_at is not None), default=None)
    return (
        source,
        posts,
        CollectedSourceResult(
            feeder_id=source.feeder_id,
            name=source.name,
            role=source.role,
            source_type=source.source_type,
            status="success",
            posts_fetched=len(posts),
            last_post_published_at=latest_post_at,
        ),
    )


def collect_posts(
    db: VaultPostDatabase,
    sources: Sequence[TrackedPostSource],
    *,
    max_posts_per_source: int = 20,
    max_workers: int = 8,
    request_timeout: float = 20.0,
    request_delay_seconds: float = 1.0,
    twitter_rss_base_urls: Sequence[str] | None = None,
    twitter_url_templates: Sequence[str] | None = None,
    linkedin_url_templates: Sequence[str] | None = None,
    proxy_rotator: ProxyRotator | None = None,
    max_proxy_rotations: int = 3,
    twitter_bearer_token: str | None = None,
    twitter_user_cache: TwitterUserCache | None = None,
    label: str = "",
) -> CollectorRunSummary:
    """Collect posts for all configured sources and persist them in DuckDB."""

    summary = CollectorRunSummary(sources_loaded=len(sources), source_results=[])
    source_ids = db.upsert_tracked_sources(sources)
    twitter_rss_base_urls = list(twitter_rss_base_urls or [])
    twitter_url_templates = list(twitter_url_templates if twitter_url_templates is not None else DEFAULT_TWITTER_URL_TEMPLATES)
    linkedin_url_templates = list(linkedin_url_templates if linkedin_url_templates is not None else DEFAULT_LINKEDIN_URL_TEMPLATES)
    worker_count = max(1, min(max_workers, len(sources) or 1))
    type_label = f" {label}" if label else ""
    desc = f"Collecting {len(sources)}{type_label} feed sources using {worker_count} workers"
    worker_processor = Parallel(n_jobs=worker_count, backend="threading")

    with tqdm(total=len(sources), desc=desc) as progress_bar, _tqdm_joblib_progress(progress_bar):
        worker_results = worker_processor(
            delayed(_collect_posts_for_source_worker)(
                idx,
                source,
                max_posts_per_source=max_posts_per_source,
                request_timeout=request_timeout,
                request_delay_seconds=request_delay_seconds,
                twitter_rss_base_urls=twitter_rss_base_urls,
                twitter_url_templates=twitter_url_templates,
                linkedin_url_templates=linkedin_url_templates,
                proxy_rotator=proxy_rotator,
                max_proxy_rotations=max_proxy_rotations,
                twitter_bearer_token=twitter_bearer_token,
                twitter_user_cache=twitter_user_cache,
            )
            for idx, source in enumerate(sources)
        )

    for source, posts, source_result in worker_results:
        checked_at = native_datetime_utc_now()
        source_id = source_ids[source.get_logical_key()]
        if posts is None:
            logger.warning("Failed to collect posts for %s: %s", source.canonical_url, source_result.error)
            db.mark_source_failure(source_id, source_result.error or "Unknown error", checked_at=checked_at)
            summary.sources_failed += 1
            summary.source_results.append(source_result)
            continue

        inserted_posts = db.insert_posts_with_details(source_id, posts)
        inserted = len(inserted_posts)
        db.mark_source_success(
            source_id,
            checked_at=checked_at,
            last_post_published_at=source_result.last_post_published_at,
        )
        summary.sources_succeeded += 1
        summary.posts_fetched += len(posts)
        summary.posts_inserted += inserted
        source_result.posts_inserted = inserted
        source_result.inserted_post_previews = [_format_inserted_post_preview(post) for post in inserted_posts]
        summary.source_results.append(source_result)

    return summary


def record_x_posts(
    db: VaultPostDatabase,
    summary: CollectorRunSummary,
    source: TrackedPostSource,
    source_id: int,
    posts: list[CollectedPost],
    checked_at: datetime.datetime,
    *,
    complete: bool = True,
    count_source: bool = True,
    latest_seen: datetime.datetime | None = None,
) -> set[str]:
    """Store X deliveries and update the summary for their destination.

    :param complete: Whether this read can mark the source successfully checked.
    :return: Distinct external IDs newly inserted for this source.
    """

    latest = max((post.published_at for post in posts if post.published_at is not None), default=None)
    inserted = db.insert_posts_with_details(source_id, posts)
    if complete:
        db.mark_source_success(source_id, checked_at=checked_at, last_post_published_at=max(filter(None, (latest, latest_seen)), default=None))
        if count_source:
            summary.sources_succeeded += 1
    summary.posts_fetched += len(posts)
    summary.posts_inserted += len(inserted)
    summary.source_results.append(
        CollectedSourceResult(
            feeder_id=source.feeder_id,
            name=source.name,
            role=source.role,
            source_type=source.source_type,
            status="success" if complete else "partial",
            posts_fetched=len(posts),
            posts_inserted=len(inserted),
            inserted_post_previews=[_format_inserted_post_preview(post) for post in inserted],
            last_post_published_at=latest,
        )
    )
    if (usage := x_api_usage.get()) is not None:
        usage["source_deliveries"] += len(posts)
        usage["known_deliveries"] += len(posts) - len(inserted)
    return {post.external_post_id for post in inserted}


def collect_x_accounts(
    db: VaultPostDatabase,
    sources: Sequence[TrackedPostSource],
    handle_to_id: dict[str, str],
    bearer_token: str,
    summary: CollectorRunSummary,
    *,
    allowance: int,
    max_tweets: int = 5,
    exclude: tuple[str, ...] = (),
    bootstrap: bool = True,
    count_source: bool = True,
) -> None:
    """Read each eligible account once within the cycle's timeline allowance.

    A successful empty bootstrap is recorded too. A failed request leaves
    the account eligible for the next cycle without spending more this cycle.

    :param allowance: Maximum distinct accounts to fetch in this call.
    :param bootstrap: Seed only destinations without a stored post.
    """

    if allowance <= 0:
        return
    source_ids = db.upsert_tracked_sources(sources)
    timestamps = db.get_source_last_post_timestamps(source_ids.values()) if bootstrap else {}
    by_user: dict[str, list[tuple[int, TrackedPostSource]]] = {}
    for source in sources:
        user_id = handle_to_id.get(source.source_key)
        source_id = source_ids[source.get_logical_key()]
        if user_id and (not bootstrap or timestamps[source_id] is None):
            by_user.setdefault(user_id, []).append((source_id, source))

    for user_id, destinations in by_user.items():
        key = f"x_bootstrap_v1:{user_id}:{','.join(exclude)}"
        seeded = set((db.get_sync_state(key) or "").split(","))
        if bootstrap:
            destinations = [(source_id, source) for source_id, source in destinations if str(source_id) not in seeded]
        if not destinations:
            continue
        if allowance == 0:
            break
        allowance -= 1
        posts = fetch_user_tweets(user_id, bearer_token, destinations[0][1].source_key, max_tweets=max_tweets, exclude=exclude)
        inserted = set()
        for source_id, source in destinations:
            inserted.update(record_x_posts(db, summary, source, source_id, posts, native_datetime_utc_now(), count_source=count_source))
            seeded.add(str(source_id))
        if bootstrap:
            db.set_sync_state(key, ",".join(sorted(seeded)))
        summary.x_inserted_ids.update(inserted)


def collect_twitter_list_posts(
    db: VaultPostDatabase,
    sources: Sequence[TrackedPostSource],
    *,
    list_id: str,
    bearer_token: str,
    twitter_user_cache: TwitterUserCache,
    max_tweets: int,
    fallback_max_tweets: int = 5,
    label: str = "Twitter list",
    bootstrap_allowance: int = 5,
    coverage: list[bool] | None = None,
    observed_ids: list[str] | None = None,
    previous_list_ids: set[str] | None = None,
    summary: CollectorRunSummary | None = None,
) -> CollectorRunSummary:
    """Collect and deliver an X list timeline, with an optional bounded bootstrap.

    :param coverage: Optional output indicating whether the timeline reached its
        stored overlap or the end of pagination.
    :param bootstrap_allowance: Maximum distinct individual timeline reads.
    :param summary: Optional accumulator that retains committed deliveries on failure.
    :return: Summary of source deliveries and inserted posts.
    """

    if summary is None:
        summary = CollectorRunSummary(sources_loaded=len(sources), source_results=[])
    source_ids = db.upsert_tracked_sources(sources)
    list_coverage: list[bool] = []
    coverage_args = {"coverage": list_coverage} if coverage is not None else {}
    if observed_ids is not None:
        coverage_args["observed_ids"] = observed_ids
    if previous_list_ids is not None:
        coverage_args["previous_list_ids"] = previous_list_ids
    posts_by_user_id = fetch_tweets_from_x_list(
        list_id,
        bearer_token,
        twitter_user_cache,
        max_tweets=max_tweets,
        known_post_ids=db.get_known_post_ids() | (previous_list_ids or set()),
        **coverage_args,
    )
    complete = list_coverage[0] if list_coverage else True
    if coverage is not None:
        coverage.extend(list_coverage)
    checked_at = native_datetime_utc_now()
    handle_to_id = twitter_user_cache.get_all_user_ids()
    for source in sources:
        source_id = source_ids[source.get_logical_key()]
        posts = posts_by_user_id.get(handle_to_id.get(source.source_key.lower()), [])
        summary.x_inserted_ids.update(record_x_posts(db, summary, source, source_id, posts, checked_at, complete=complete))
    if complete and fallback_max_tweets:
        collect_x_accounts(
            db,
            sources,
            {source.source_key: handle_to_id[source.source_key.lower()] for source in sources if source.source_key.lower() in handle_to_id},
            bearer_token,
            summary,
            allowance=bootstrap_allowance,
            max_tweets=fallback_max_tweets,
            count_source=False,
        )
    logger.info("Collected %d posts via X list %s for %d %s sources", summary.posts_fetched, list_id, len(sources), label)
    return summary
