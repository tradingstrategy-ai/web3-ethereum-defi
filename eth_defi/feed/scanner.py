"""Post scan orchestration.

Provides :func:`run_post_scan_cycle` which runs a complete collection cycle
(RSS → LinkedIn → Twitter) and can be called directly from integration tests
without going through the script entry point.
"""

import datetime
import json
import logging
import os
import re
import stat
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path

from strictyaml import YAMLError

from eth_defi.compat import native_datetime_utc_now
from eth_defi.currency_api.constants import SOURCE_NAME
from eth_defi.event_reader.webshare import ProxyRotator
from eth_defi.feed.collector import CollectorRunSummary, collect_posts, collect_twitter_list_posts, collect_x_accounts, fetch_feed_proxy_rotator
from eth_defi.feed.constants import DEFAULT_X_LIST_NAME
from eth_defi.feed.database import DEFAULT_VAULT_POST_DATABASE, VaultPostDatabase
from eth_defi.feed.sources import (
    FEEDS_DATA_DIR,
    TrackedPostSource,
    auto_disable_failed_linkedin_sources,
    build_twitter_source_file_lookup,
    load_post_sources,
    mark_rss_source_dead,
    mark_rss_source_failure,
    mark_suspended_twitter_handle,
    mark_twitter_handle_unknown,
    mark_twitter_source_dead,
)
from eth_defi.feed.stablecoin_rate import StablecoinRateRefreshSummary, refresh_stablecoin_rates
from eth_defi.feed.twitter_api import TwitterUserCache, XApiError, _load_known_member_ids, resolve_twitter_handles, resolve_x_list_id_by_name, sync_x_list_members, x_api_usage
from eth_defi.feed.twitter_search import XSearchConfig, collect_twitter_search_posts
from eth_defi.stablecoin_metadata import STABLECOINS_DATA_DIR

logger = logging.getLogger(__name__)

_STABLECOIN_RATE_SIDE_JOB_ERROR_TYPES = (
    YAMLError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    IndexError,
)


@dataclass(slots=True)
class PostScanConfig:
    """Configuration for one post scan cycle."""

    #: Path to the DuckDB database file.
    db_path: Path = field(default_factory=lambda: DEFAULT_VAULT_POST_DATABASE)
    #: Path to the feeder YAML files directory.
    mappings_dir: Path = field(default_factory=lambda: FEEDS_DATA_DIR)
    #: Maximum number of concurrent worker threads.
    max_workers: int = 8
    #: Maximum number of feed entries to inspect per source.
    max_posts_per_source: int = 20
    #: HTTP request timeout in seconds.
    request_timeout: float = 20.0
    #: Delay between source fetches in seconds.
    request_delay_seconds: float = 1.0
    #: Retention window in days for pruning old posts.
    max_post_age_days: int = 365
    #: Maximum proxy rotations before falling back to direct requests.
    max_proxy_rotations: int = 3
    #: X API v2 bearer token for reading tweets.
    twitter_bearer_token: str | None = None
    #: OAuth 1.0a consumer key for X list write operations.
    twitter_consumer_key: str | None = None
    #: OAuth 1.0a consumer secret for X list write operations.
    twitter_consumer_secret: str | None = None
    #: OAuth 1.0a user access token for X list write operations.
    twitter_access_token: str | None = None
    #: OAuth 1.0a user access token secret for X list write operations.
    twitter_access_token_secret: str | None = None
    #: X list ID. If unset, resolve :py:attr:`x_list_name` for the authenticated X user.
    x_list_id: str | None = None
    #: X list name to resolve when :py:attr:`x_list_id` is not set.
    x_list_name: str = DEFAULT_X_LIST_NAME
    #: Path to the Twitter user metadata cache JSON.
    twitter_user_cache_path: Path | None = None
    #: Enable X list membership sync (production only).
    sync_x_list: bool = False
    #: Delay between X list member write calls.
    x_list_add_delay_seconds: float = 1.0
    #: Maximum automatic sleep after X API list-write rate limits.
    x_list_rate_limit_sleep_max_seconds: float = 1200.0
    #: Use X list timeline reads for Twitter collection when a list ID is available.
    use_x_list_timeline: bool = True
    #: Enable the opt-in incremental Recent Search collector.
    use_x_recent_search: bool = False
    #: Search budget, coverage settings and filters.
    x_search: XSearchConfig = field(default_factory=XSearchConfig)
    #: Maximum stale positive account mappings refreshed per cycle.
    x_profile_refresh_budget: int = 10
    #: Maximum new accounts bootstrapped after successful bulk collection.
    x_bootstrap_budget: int = 5
    #: Limit number of sources per type (for test runs).
    limit: int | None = None
    #: Days after which an inactive Twitter account is considered dead.
    death_detection_days: int = 180
    #: Comma-separated RSS bridge base URLs.
    twitter_rss_base_urls: list[str] = field(default_factory=list)
    #: Refresh stablecoin rates as a post-scan side job.
    refresh_stablecoin_rates: bool = True
    #: Force stablecoin refresh even if the scanner-level 24h gate would skip it.
    force_stablecoin_rate_refresh: bool = False
    #: Stablecoin YAML data directory.
    stablecoin_data_dir: Path = field(default_factory=lambda: STABLECOINS_DATA_DIR)
    #: Stablecoin rate HTTP timeout.
    stablecoin_rate_timeout: float = 20.0
    #: Durable state file for scanner-level 24h stablecoin refresh gate.
    stablecoin_rate_gate_path: Path | None = None
    #: Local currency API DuckDB path used for non-USD source-currency rates.
    currency_api_db_path: Path | None = None
    #: Currency API source column to use for non-USD source-currency rates.
    currency_api_source: str = SOURCE_NAME


def run_post_scan_cycle(config: PostScanConfig) -> CollectorRunSummary:
    """Run one full post scan cycle.

    Run the independent feed and stablecoin collectors first. Then collect X
    and optional list maintenance before pruning and saving the database.

    :param config: Feed sources, credentials, collection modes and limits.
    :return: Source delivery counts, timing and side-job outcomes.
    """

    all_sources, feeders_skipped, aliases = load_post_sources(mappings_dir=config.mappings_dir)
    if aliases:
        logger.info("Skipped %d alias feeders (canonical-feeder-id set)", len(aliases))

    # Split sources by type
    rss_sources = [s for s in all_sources if s.source_type == "rss"]
    linkedin_sources = [s for s in all_sources if s.source_type == "linkedin"]
    twitter_sources = [s for s in all_sources if s.source_type == "twitter"]

    # Apply limit per type if set
    if config.limit is not None:
        rss_sources = rss_sources[: config.limit]
        linkedin_sources = linkedin_sources[: config.limit]
        twitter_sources = twitter_sources[: config.limit]

    proxy_rotator = fetch_feed_proxy_rotator()
    db = VaultPostDatabase(config.db_path)
    combined_summary = CollectorRunSummary(source_results=[], feeders_skipped=feeders_skipped)
    total_start = time.monotonic()

    _run_stablecoin_rate_side_job(config, combined_summary)

    try:
        # Phase 1: RSS sources
        # Cap RSS workers at 2 — most RSS feeds are on medium.com which
        # rate-limits aggressively (~30 req/min).  Higher parallelism triggers
        # 429 Too Many Requests across the batch.
        if rss_sources:
            logger.info("Scanning %d RSS sources", len(rss_sources))
            rss_start = time.monotonic()
            rss_summary = collect_posts(
                db,
                rss_sources,
                max_workers=min(config.max_workers, 2),
                max_posts_per_source=config.max_posts_per_source,
                request_timeout=config.request_timeout,
                request_delay_seconds=max(config.request_delay_seconds, 2.0),
                proxy_rotator=proxy_rotator,
                max_proxy_rotations=config.max_proxy_rotations,
                label="RSS",
            )
            combined_summary.rss_duration_seconds = time.monotonic() - rss_start
            _merge_summary(combined_summary, rss_summary)
            _record_rss_failures(rss_summary, rss_sources)
            _detect_dead_rss_feeds(db, rss_sources)

        # Phase 2: LinkedIn sources
        if linkedin_sources:
            logger.info("Scanning %d LinkedIn sources", len(linkedin_sources))
            linkedin_start = time.monotonic()
            linkedin_summary = collect_posts(
                db,
                linkedin_sources,
                max_workers=min(config.max_workers, 4),
                max_posts_per_source=config.max_posts_per_source,
                request_timeout=config.request_timeout,
                request_delay_seconds=config.request_delay_seconds,
                proxy_rotator=proxy_rotator,
                max_proxy_rotations=config.max_proxy_rotations,
                label="LinkedIn",
            )
            combined_summary.linkedin_duration_seconds = time.monotonic() - linkedin_start
            _merge_summary(combined_summary, linkedin_summary)

            today_str = native_datetime_utc_now().strftime("%Y-%m-%d")
            auto_disable_failed_linkedin_sources(linkedin_summary, linkedin_sources, today_str)

        if twitter_sources:
            twitter_start = time.monotonic()
            usage = Counter()
            usage_token = x_api_usage.set(usage)
            try:
                _run_x_collection(config, db, twitter_sources, combined_summary, proxy_rotator)
            except XApiError as error:
                combined_summary.x_issue = str(error)
                logger.warning("X collection interrupted (%s): %s", combined_summary.twitter_method, error)
            finally:
                x_api_usage.reset(usage_token)
                usage["distinct_posts_inserted"] = len(combined_summary.x_inserted_ids)
                combined_summary.x_usage = dict(usage)
                combined_summary.twitter_duration_seconds = time.monotonic() - twitter_start
                logger.info("X API resource counts (before billing deduplication): %s", dict(sorted(usage.items())))

        # Prune old posts
        pruned = db.prune_posts(max_post_age_days=config.max_post_age_days)
        db.save()
        logger.info("Pruned %d old posts", pruned)

    finally:
        db.close()

    combined_summary.total_duration_seconds = time.monotonic() - total_start
    return combined_summary


def _run_x_collection(
    config: PostScanConfig,
    db: VaultPostDatabase,
    sources: list[TrackedPostSource],
    summary: CollectorRunSummary,
    proxy_rotator: ProxyRotator | None,
) -> None:
    """Collect X after independent feeds and isolate provider failures.

    Bulk failures stop paid collection for this cycle. An explicit legacy
    per-account mode still performs individual reads, once per account.
    """

    bearer = config.twitter_bearer_token
    if not bearer:
        summary.twitter_method = "rss-bridge"
        if config.use_x_recent_search:
            message = "Recent Search requires TWITTER_BEARER_TOKEN"
            raise XApiError(message)
        bridge = collect_posts(
            db,
            sources,
            max_workers=config.max_workers,
            max_posts_per_source=config.max_posts_per_source,
            request_timeout=config.request_timeout,
            request_delay_seconds=config.request_delay_seconds,
            proxy_rotator=proxy_rotator,
            max_proxy_rotations=config.max_proxy_rotations,
            twitter_rss_base_urls=config.twitter_rss_base_urls,
            label="Twitter",
        )
        _merge_summary(summary, bridge)
        if config.death_detection_days > 0 and bridge.sources_succeeded == len(sources):
            _detect_dead_twitter_accounts(db, sources, config.death_detection_days)
        return

    summary.sources_loaded += len(sources)
    summary.twitter_method = "search" if config.use_x_recent_search else "list" if config.use_x_list_timeline else "user-timeline"
    oauth = (config.twitter_consumer_key, config.twitter_consumer_secret, config.twitter_access_token, config.twitter_access_token_secret)
    if summary.twitter_method == "list" and not config.x_list_id and not all(oauth):
        message = "X list collection requires a list ID or OAuth credentials for list discovery"
        raise XApiError(message)
    cache = TwitterUserCache(config.twitter_user_cache_path)
    handles = sorted({source.source_key for source in sources})
    missing: set[str] = set()
    handle_to_id = resolve_twitter_handles(handles, bearer, cache, max_refreshes=config.x_profile_refresh_budget, missing_handles=missing)
    list_id = config.x_list_id
    need_list = config.sync_x_list or summary.twitter_method == "list"
    if not list_id and need_list and all(oauth):
        list_id = resolve_x_list_id_by_name(config.x_list_name or DEFAULT_X_LIST_NAME, *oauth)

    suspended: set[str] = set()
    already_in_list = _load_known_member_ids(db, list_id) if list_id else set()
    if config.sync_x_list and list_id and all(oauth):
        try:
            sync_x_list_members(
                list_id,
                handles,
                *oauth,
                cache,
                bearer,
                db,
                add_delay_seconds=config.x_list_add_delay_seconds,
                rate_limit_sleep_max_seconds=config.x_list_rate_limit_sleep_max_seconds,
                suspended_member_callback=lambda handle, _user_id: suspended.add(handle),
                resolved_handles=handle_to_id,
            )
        except XApiError as error:
            if error.credits_depleted or error.status == HTTPStatus.TOO_MANY_REQUESTS:
                raise
            summary.x_issue = str(error)
            logger.warning("X list membership could not be fully synced: %s", error)
    elif config.sync_x_list:
        logger.warning("X list sync requires OAuth credentials and a list ID")

    resolved = [source for source in sources if source.source_key in handle_to_id and source.source_key not in suspended]
    complete = True
    if summary.twitter_method == "search":
        recheck_handles: set[str] = set()
        try:
            complete = collect_twitter_search_posts(
                db,
                resolved,
                handle_to_id,
                bearer,
                config.x_search,
                summary=summary,
                list_id=list_id,
                current_handles={handle: cache.get(handle).handle for handle in handle_to_id},
                recheck_handles=recheck_handles,
            )
            if complete and not config.x_search.numeric_authors:
                recheck_handles.update(_find_quiet_x_handles(db, resolved, cache))
        finally:
            cache.prioritise_revalidation(recheck_handles)
    elif summary.twitter_method == "list":
        if not list_id:
            message = "X list collection requires a list ID or OAuth credentials for list discovery"
            raise XApiError(message)
        logger.info("Collecting X posts through list %s", list_id)
        # Use membership captured before any adds so new members do not inherit coverage.
        started = native_datetime_utc_now() - datetime.timedelta(seconds=config.x_search.lag_seconds)
        coverage: list[bool] = []
        observed: list[str] = []
        observation_key = f"x_list_observed_v1:{list_id}"
        previous_observations = set(json.loads(db.get_sync_state(observation_key) or "[]"))
        collect_twitter_list_posts(
            db,
            resolved,
            list_id=list_id,
            bearer_token=bearer,
            twitter_user_cache=cache,
            max_tweets=max(100, config.max_posts_per_source * len(resolved)),
            bootstrap_allowance=0,
            coverage=coverage,
            observed_ids=observed,
            previous_list_ids=previous_observations,
            summary=summary,
        )
        complete, verified_overlap = coverage
        gap_key = f"x_list_gap_v1:{list_id}"
        open_gap = db.get_sync_state(gap_key) == "open"
        if not complete:
            db.set_sync_state(gap_key, "open")
            open_gap = True
        elif open_gap and verified_overlap:
            db.set_sync_state(gap_key, "closed")
            open_gap = False
        if complete and observed and not open_gap:
            db.set_sync_state(observation_key, json.dumps(observed))
        if open_gap:
            complete = False
            logger.warning("X list %s has an unresolved coverage gap from a truncated read", list_id)
        if complete and verified_overlap and not summary.x_issue:
            source_ids = db.upsert_tracked_sources(resolved)
            list_key = f"x_list_coverage_v1:{list_id}"
            list_coverage = json.loads(db.get_sync_state(list_key) or "{}")
            for source in resolved:
                user_id = handle_to_id[source.source_key]
                if user_id in already_in_list:
                    list_coverage[f"{user_id}:{source_ids[source.get_logical_key()]}"] = started.isoformat()
            db.set_sync_state(list_key, json.dumps(list_coverage))
    else:
        collect_x_accounts(db, resolved, handle_to_id, bearer, summary, allowance=len(handles), max_tweets=config.max_posts_per_source, bootstrap=False)

    if not complete:
        summary.x_issue = summary.x_issue or "X bulk coverage is incomplete"
        return
    if summary.twitter_method in {"list", "search"}:
        seed_sources = resolved
        if summary.twitter_method == "list" and summary.x_issue:
            seed_sources = [source for source in resolved if handle_to_id[source.source_key] in already_in_list]
        collect_x_accounts(
            db,
            seed_sources,
            handle_to_id,
            bearer,
            summary,
            allowance=config.x_bootstrap_budget,
            exclude=config.x_search.exclude if summary.twitter_method == "search" else (),
            count_source=False,
        )
    if summary.x_issue:
        return
    today = native_datetime_utc_now().date().isoformat()
    source_files_by_handle = build_twitter_source_file_lookup(sources)
    for handle in suspended:
        mark_suspended_twitter_handle(handle, handle_to_id[handle], source_files_by_handle, today)
    for source in sources:
        if source.source_key.lower() in missing:
            mark_twitter_handle_unknown(source.mapping_file, today)
    if summary.twitter_method == "user-timeline" and config.death_detection_days > 0 and len(resolved) == len(sources):
        _detect_dead_twitter_accounts(db, resolved, config.death_detection_days)


def _find_quiet_x_handles(
    db: VaultPostDatabase,
    sources: list[TrackedPostSource],
    cache: TwitterUserCache,
) -> set[str]:
    """Queue formerly active accounts whose handles may have changed.

    A handle query for a renamed account can succeed with zero results.
    Prioritise accounts that last posted two to seven days ago and whose
    identity has not been checked recently, within the normal refresh budget.
    """
    now = native_datetime_utc_now()
    source_ids = db.upsert_tracked_sources(sources)
    timestamps = db.get_source_last_post_timestamps(source_ids.values())
    cutoff = now - datetime.timedelta(days=2)
    recent = now - datetime.timedelta(days=7)
    return {source.source_key for source in sources if (published := timestamps.get(source_ids[source.get_logical_key()])) is not None and recent < published < cutoff and (cached := cache.get(source.source_key)) is not None and cache.lookup_due(source.source_key) and datetime.datetime.fromisoformat(cached.fetched_at) < cutoff}


def _detect_dead_rss_feeds(db: VaultPostDatabase, rss_sources: list) -> int:
    """Mark RSS feeds as dead when valid but no posts published for a year.

    Only considers sources that have been successfully fetched at least once
    (``last_success_at`` is set) and whose most recent post is older than
    365 days.
    """

    cutoff = native_datetime_utc_now() - datetime.timedelta(days=365)
    today_str = native_datetime_utc_now().strftime("%Y-%m-%d")
    dead_count = 0

    tracked_df = db.get_tracked_sources_df()
    if tracked_df.empty:
        return 0

    for source in rss_sources:
        matching = tracked_df[(tracked_df["feeder_id"] == source.feeder_id) & (tracked_df["source_type"] == "rss") & (tracked_df["source_key"] == source.source_key)]
        if matching.empty:
            continue

        row = matching.iloc[0]
        # Only consider feeds that have been successfully fetched
        if row["last_success_at"] is None:
            continue

        last_post = row["last_post_published_at"]
        if last_post is not None and last_post < cutoff:
            if mark_rss_source_dead(source.mapping_file, today_str):
                logger.info(
                    "Marked RSS feed %s as dead (last post: %s)",
                    source.source_key,
                    last_post,
                )
                dead_count += 1

    if dead_count:
        logger.info("Marked %d dead RSS feeds", dead_count)
    return dead_count


def _detect_dead_twitter_accounts(
    db: VaultPostDatabase,
    twitter_sources: list,
    death_detection_days: int,
) -> int:
    """Mark Twitter accounts with no recent posts as dead in their YAML files.

    Checks ``last_post_published_at`` in the tracked_sources table.  When a
    source has been checked at least once (``last_checked_at`` is set) and has
    either never had a post or its most recent post is older than
    ``death_detection_days``, the function stamps ``twitter-dead-at`` in the
    feeder YAML so future loads skip it.
    """

    cutoff = native_datetime_utc_now() - datetime.timedelta(days=death_detection_days)
    today_str = native_datetime_utc_now().strftime("%Y-%m-%d")
    dead_count = 0

    tracked_df = db.get_tracked_sources_df()
    if tracked_df.empty:
        return 0

    for source in twitter_sources:
        matching = tracked_df[(tracked_df["feeder_id"] == source.feeder_id) & (tracked_df["source_type"] == "twitter") & (tracked_df["source_key"] == source.source_key)]
        if matching.empty:
            continue

        row = matching.iloc[0]
        # Only consider sources that have been checked at least once
        if row["last_checked_at"] is None:
            continue

        last_post = row["last_post_published_at"]
        if last_post is None or last_post < cutoff:
            if mark_twitter_source_dead(source.mapping_file, today_str):
                logger.info(
                    "Marked @%s as dead (last post: %s, cutoff: %s)",
                    source.source_key,
                    last_post,
                    cutoff,
                )
                dead_count += 1

    return dead_count


def _record_rss_failures(summary: CollectorRunSummary, rss_sources: list) -> None:
    """Stamp ``rss-failure-at`` and ``rss-failure-status-code`` in YAML for failed RSS sources."""

    results = summary.source_results or []
    today_str = native_datetime_utc_now().strftime("%Y-%m-%d")

    # Build feeder_id → mapping_file lookup from sources
    yaml_lookup: dict[str, "Path"] = {s.feeder_id: s.mapping_file for s in rss_sources if s.source_type == "rss"}

    for result in results:
        if result.source_type != "rss" or result.status != "failed":
            continue
        yaml_path = yaml_lookup.get(result.feeder_id)
        if yaml_path is None:
            continue

        # Extract HTTP status code from error string if present
        status_code = None
        error = result.error or ""
        match = re.search(r"(\d{3}) (?:Client|Server) Error", error)
        if match:
            status_code = int(match.group(1))

        mark_rss_source_failure(yaml_path, today_str, status_code, exception_message=error or None)
        logger.info("Recorded RSS failure for %s: %s", result.feeder_id, status_code)


def _merge_summary(target: CollectorRunSummary, source: CollectorRunSummary) -> None:
    """Merge counters from ``source`` into ``target``."""

    target.sources_loaded += source.sources_loaded
    target.sources_succeeded += source.sources_succeeded
    target.sources_failed += source.sources_failed
    target.posts_fetched += source.posts_fetched
    target.posts_inserted += source.posts_inserted
    if source.source_results:
        if target.source_results is None:
            target.source_results = []
        target.source_results.extend(source.source_results)


def _stablecoin_gate_path(config: PostScanConfig) -> Path:
    """Return the durable stablecoin refresh gate path for this scan config."""
    if config.stablecoin_rate_gate_path is not None:
        return config.stablecoin_rate_gate_path
    return config.db_path.with_suffix(".stablecoin-rate-state.json")


def _read_stablecoin_gate(path: Path) -> dict:
    """Read the stablecoin refresh gate JSON state."""
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Could not read stablecoin rate gate state %s: %s", path, e)
        return {}


def _write_stablecoin_gate(path: Path, state: dict) -> None:
    """Write the stablecoin refresh gate JSON state."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_text_atomic(path, json.dumps(state, indent=2, sort_keys=True))


def _write_text_atomic(path: Path, text: str) -> None:
    """Write text to a file using a same-directory atomic replacement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing_mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        existing_mode = None

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as tmp_file:
        tmp_file.write(text)
        tmp_path = Path(tmp_file.name)

    try:
        if existing_mode is not None:
            os.chmod(tmp_path, existing_mode)
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _stablecoin_refresh_due(state: dict, now_: datetime.datetime) -> bool:
    """Return ``True`` if scanner-level 24h stablecoin refresh gate is open."""
    last_succeeded_at = state.get("last_succeeded_at")
    if not last_succeeded_at:
        return True
    try:
        last_succeeded = datetime.datetime.fromisoformat(last_succeeded_at)
    except ValueError:
        return True
    return now_ - last_succeeded >= datetime.timedelta(hours=24)


def _run_stablecoin_rate_side_job(config: PostScanConfig, summary: CollectorRunSummary) -> None:
    """Run the stablecoin rate refresh side job when the durable gate allows it."""
    if not config.refresh_stablecoin_rates:
        summary.stablecoin_rate_status = "disabled"
        return

    now_ = native_datetime_utc_now()
    gate_path = _stablecoin_gate_path(config)
    gate_state = _read_stablecoin_gate(gate_path)

    if not config.force_stablecoin_rate_refresh and not _stablecoin_refresh_due(gate_state, now_):
        summary.stablecoin_rate_status = "skipped_recent"
        return

    try:
        stablecoin_summary: StablecoinRateRefreshSummary = refresh_stablecoin_rates(
            data_dir=config.stablecoin_data_dir,
            now_=now_,
            force=config.force_stablecoin_rate_refresh,
            timeout=config.stablecoin_rate_timeout,
            currency_db_path=config.currency_api_db_path,
            currency_source=config.currency_api_source,
        )
        if _stablecoin_rate_summary_failed(stablecoin_summary):
            _record_stablecoin_rate_side_job_failure(
                gate_path,
                gate_state,
                summary,
                f"stablecoin rate refresh failed for all due entries: failed_count={stablecoin_summary.failed_count}, rates_fetched={stablecoin_summary.rates_fetched}",
            )
            summary.stablecoin_rate_summary = stablecoin_summary
            return

        gate_state["last_succeeded_at"] = native_datetime_utc_now().replace(microsecond=0).isoformat()
        _write_stablecoin_gate(gate_path, gate_state)
    except _STABLECOIN_RATE_SIDE_JOB_ERROR_TYPES as e:
        _record_stablecoin_rate_side_job_failure(gate_path, gate_state, summary, e)
        return

    summary.stablecoin_rate_status = "succeeded"
    summary.stablecoin_rate_summary = stablecoin_summary


def _stablecoin_rate_summary_failed(summary: StablecoinRateRefreshSummary) -> bool:
    """Return ``True`` if a refresh ran but all due entries failed."""
    all_attempts_failed = summary.failed_count > 0 and summary.rates_fetched == 0
    only_failed_attempts_were_skipped = summary.due_count == 0 and summary.rates_fetched == 0 and summary.skipped_failed_today_count > 0 and summary.skipped_succeeded_today_count == 0
    return all_attempts_failed or only_failed_attempts_were_skipped


def _record_stablecoin_rate_side_job_failure(
    gate_path: Path,
    gate_state: dict,
    summary: CollectorRunSummary,
    error: BaseException | str,
) -> None:
    """Record a stablecoin refresh failure without aborting post collection."""
    logger.warning("Stablecoin rate refresh failed, continuing post scan: %s", error)
    gate_state["last_failed_at"] = native_datetime_utc_now().replace(microsecond=0).isoformat()
    try:
        _write_stablecoin_gate(gate_path, gate_state)
    except _STABLECOIN_RATE_SIDE_JOB_ERROR_TYPES as gate_error:
        logger.warning("Could not write stablecoin rate gate failure state %s: %s", gate_path, gate_error)
    summary.stablecoin_rate_status = "failed"
    summary.stablecoin_rate_error = str(error)
