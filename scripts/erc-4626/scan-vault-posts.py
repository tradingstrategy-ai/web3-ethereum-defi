"""Collect vault-related posts from RSS feeds, social bridges, and X API.

Thin wrapper around :func:`eth_defi.feed.scanner.run_post_scan_cycle`.
All scan logic lives in library modules so integration tests can call them directly.

Usage:

.. code-block:: shell

    # Single run
    LOOP_INTERVAL_SECONDS=0 poetry run python scripts/erc-4626/scan-vault-posts.py

    # Continuous 8-hour loop (default)
    poetry run python scripts/erc-4626/scan-vault-posts.py

    # Limited test run (10 sources per type)
    LIMIT=10 LOOP_INTERVAL_SECONDS=0 poetry run python scripts/erc-4626/scan-vault-posts.py

Environment variables:

- ``DB_PATH``: Optional. Path to DuckDB database file.
- ``MAPPINGS_DIR``: Optional. Path to feeder YAML files.
- ``LOG_LEVEL``: Optional. Default: warning.
- ``MAX_WORKERS``: Optional. Default: 8.
- ``MAX_POSTS_PER_SOURCE``: Optional. Default: 20.
- ``REQUEST_TIMEOUT``: Optional. Default: 20.
- ``REQUEST_DELAY_SECONDS``: Optional. Default: 1.
- ``TWITTER_RSS_BASE_URLS``: Optional. Comma-separated RSS bridge base URLs.
- ``TWITTER_BEARER_TOKEN``: Optional. X API v2 bearer token for reading tweets.
- ``TWITTER_CONSUMER_KEY``: Optional. OAuth 1.0a consumer key for list writes.
- ``TWITTER_SECRET_KEY``: Optional. OAuth 1.0a consumer secret for list writes.
- ``TWITTER_ACCESS_TOKEN``: Optional. OAuth 1.0a user access token for list writes.
- ``TWITTER_ACCESS_TOKEN_SECRET``: Optional. OAuth 1.0a user access token secret.
- ``X_LIST_ID``: Optional. X list ID override for the default list.
- ``X_LIST_NAME``: Optional. X list name to resolve when X_LIST_ID is unset.
- ``X_DEFAULT_LIST_ID``: Compose default list ID when both overrides are unset.
- ``USE_X_RECENT_SEARCH``: Opt in to incremental Recent Search. Default is false.
- ``X_SEARCH_EXCLUDE_REPLIES`` and ``X_SEARCH_EXCLUDE_REPOSTS``: Filter these posts at X.
- ``X_SEARCH_NUMERIC_AUTHORS``: Use verified numeric author queries. Default is false.
- ``X_SEARCH_PAGE_BUDGET``: Page limit per cycle. Default is 100.
- ``X_SEARCH_BACKFILL_UNKNOWN``: Allow a seven-day lookback for existing sources with unknown coverage. Default is false.
- ``X_SEARCH_OVERLAP_SECONDS`` and ``X_SEARCH_LAG_SECONDS``: Default to 600 and 120.
- ``X_PROFILE_REFRESH_BUDGET`` and ``X_BOOTSTRAP_BUDGET``: Default to 10 and 5 accounts.
- ``X_LIST_ADD_DELAY_SECONDS``: Optional. Delay between list member writes. Default: 1.
- ``X_LIST_RATE_LIMIT_SLEEP_MAX_SECONDS``: Optional. Maximum automatic rate-limit sleep.
  Default: 1200.
- ``USE_X_LIST_TIMELINE``: Optional. Use the X list timeline for Twitter reads
  when a list ID is available. Default: true.
- ``SYNC_X_LIST``: Optional. Set to "true" for production list sync. Default: false.
- ``WEBSHARE_API_KEY``: Optional. Enable Webshare-backed proxy rotation.
- ``WEBSHARE_PROXY_MODE``: Optional. Webshare proxy pool mode.
- ``MAX_PROXY_ROTATIONS``: Optional. Default: 3.
- ``MAX_POST_AGE_DAYS``: Optional. Default: 36135 (99 years).
- ``LOOP_INTERVAL_SECONDS``: Optional. Default: 28800 (8 hours). Set to 0 for single run.
- ``LIMIT``: Optional. Limit sources per type for test runs.
- ``DEATH_DETECTION_PERIOD``: Optional. Default: 180 days.
- ``REFRESH_STABLECOIN_RATES``: Optional. Refresh stablecoin rates. Default: true.
- ``FORCE_STABLECOIN_RATE_REFRESH``: Optional. Bypass the 24h stablecoin gate. Default: false.
- ``STABLECOIN_RATE_TIMEOUT``: Optional. CoinGecko timeout. Default: 20.
- ``STABLECOIN_DATA_DIR``: Optional. Stablecoin YAML directory.
- ``STABLECOIN_RATE_GATE_PATH``: Optional. Durable stablecoin refresh gate JSON path.
- ``CURRENCY_API_DB_PATH`` / ``CURRENCY_API_DATABASE_PATH``: Optional. Local FX DuckDB path for non-USD stablecoin depeg checks.
- ``CURRENCY_API_SOURCE``: Optional. FX source column. Default: fawazahmed0.
- ``COINGECKO_DEMO_API_KEY``: Optional. CoinGecko demo API key used by the rate module.
"""

import logging
import os
import time
from pathlib import Path

from tabulate import tabulate

from eth_defi.currency_api.constants import SOURCE_NAME
from eth_defi.feed.constants import DEFAULT_X_LIST_NAME
from eth_defi.feed.database import DEFAULT_VAULT_POST_DATABASE
from eth_defi.feed.scanner import PostScanConfig, run_post_scan_cycle
from eth_defi.feed.sources import FEEDS_DATA_DIR
from eth_defi.feed.twitter_search import XSearchConfig
from eth_defi.stablecoin_metadata import STABLECOINS_DATA_DIR
from eth_defi.utils import setup_console_logging

logger = logging.getLogger(__name__)

_MIN_X_SEARCH_LAG_SECONDS = 30

SECONDS_PER_MINUTE = 60

#: Keep historical posts long enough that old but still-present RSS entries do
#: not get inserted and immediately pruned on every collection cycle.
#: The post database is small, so retaining this history does not create a
#: meaningful storage-growth concern.
DEFAULT_MAX_POST_AGE_DAYS = 99 * 365


def _parse_csv(raw_value: str | None) -> list[str]:
    """Parse a comma-separated environment variable into a list."""

    if not raw_value:
        return []
    return [item.strip() for item in raw_value.split(",") if item.strip()]


def _parse_float_env(name: str, *, default: float) -> float:
    """Parse an optional floating-point environment variable."""
    raw_value = os.environ.get(name)
    if raw_value is None or not raw_value.strip():
        return default
    try:
        return float(raw_value)
    except ValueError:
        logger.warning("Invalid %s=%r, using default %s", name, raw_value, default)
        return default


def _format_datetime(value) -> str:
    """Format optional datetimes for dashboard output."""

    if value is None:
        return "-"
    return value.isoformat(sep=" ", timespec="seconds")


def _format_duration(seconds: float | None) -> str:
    """Format duration in seconds to human-readable string."""
    if seconds is None:
        return "-"
    if seconds < SECONDS_PER_MINUTE:
        return f"{seconds:.1f}s"
    minutes = int(seconds // SECONDS_PER_MINUTE)
    secs = seconds % SECONDS_PER_MINUTE
    return f"{minutes}m {secs:.0f}s"


def _print_dashboard(summary) -> None:
    """Print run summary and per-source dashboard."""

    # Compute per-medium post totals from source results
    fetched_by_medium: dict[str, int] = {}
    inserted_by_medium: dict[str, int] = {}
    for r in summary.source_results or []:
        fetched_by_medium[r.source_type] = fetched_by_medium.get(r.source_type, 0) + r.posts_fetched
        inserted_by_medium[r.source_type] = inserted_by_medium.get(r.source_type, 0) + r.posts_inserted

    rows = [
        ["Sources loaded", summary.sources_loaded],
        ["Sources succeeded", summary.sources_succeeded],
        ["Sources failed", summary.sources_failed],
        ["Feeders all-skipped", summary.feeders_skipped],
        ["Posts fetched", summary.posts_fetched],
        ["Posts inserted", summary.posts_inserted],
    ]
    if summary.stablecoin_rate_status:
        stablecoin_summary = summary.stablecoin_rate_summary
        rows.append(["Stablecoin rate status", summary.stablecoin_rate_status])
        if stablecoin_summary:
            rows.extend(
                [
                    ["Stablecoin rates fetched", stablecoin_summary.rates_fetched],
                    ["Stablecoin files updated", stablecoin_summary.files_updated],
                    ["Stablecoins depegged", stablecoin_summary.depegged_count],
                    ["Stablecoin rate failures", stablecoin_summary.failed_count],
                ]
            )
        if summary.stablecoin_rate_error:
            rows.append(["Stablecoin rate error", summary.stablecoin_rate_error[:80]])
    for medium in sorted(fetched_by_medium):
        rows.append([f"Posts fetched: {medium}", fetched_by_medium[medium]])
        rows.append([f"Posts inserted: {medium}", inserted_by_medium.get(medium, 0)])
    rows.extend(
        [
            ["Twitter method", summary.twitter_method or "-"],
            ["X coverage issue", summary.x_issue or "-"],
            ["Duration: RSS", _format_duration(summary.rss_duration_seconds)],
            ["Duration: LinkedIn", _format_duration(summary.linkedin_duration_seconds)],
            ["Duration: Twitter", _format_duration(summary.twitter_duration_seconds)],
            ["Duration: total", _format_duration(summary.total_duration_seconds)],
        ]
    )
    print(tabulate(rows, headers=["Metric", "Value"], tablefmt="fancy_grid"))

    # Breakdown of failures/skips by source type
    source_results = summary.source_results or []
    if source_results:
        type_stats: dict[str, dict[str, int]] = {}
        for r in source_results:
            st = r.source_type
            if st not in type_stats:
                type_stats[st] = {"succeeded": 0, "failed": 0, "skipped": 0}
            if r.status == "success":
                type_stats[st]["succeeded"] += 1
            elif r.status == "failed":
                type_stats[st]["failed"] += 1
            else:
                type_stats[st]["skipped"] += 1
        breakdown_rows = [[st, stats["succeeded"], stats["failed"], stats["skipped"]] for st, stats in sorted(type_stats.items())]
        print()
        print(tabulate(breakdown_rows, headers=["Source type", "Succeeded", "Failed", "Skipped"], tablefmt="fancy_grid"))

    if not source_results:
        return

    loaded_rows = [
        [
            result.feeder_id,
            result.role,
            result.source_type,
            result.status,
            result.posts_fetched,
            result.posts_inserted,
            _format_datetime(result.last_post_published_at),
        ]
        for result in source_results
    ]
    print()
    print(
        tabulate(
            loaded_rows,
            headers=["Feeder", "Role", "Source", "Status", "Fetched", "Inserted", "Last post"],
            tablefmt="fancy_grid",
        )
    )

    inserted_post_rows = [[result.feeder_id, result.role, result.source_type, preview] for result in source_results for preview in result.inserted_post_previews]
    if inserted_post_rows:
        print()
        print(
            tabulate(
                inserted_post_rows,
                headers=["Feeder", "Role", "Source", "New post title / summary (max 80 chars)"],
                tablefmt="fancy_grid",
            )
        )

    failed_results = [r for r in source_results if r.status == "failed"]
    if failed_results:
        failed_rows = [[r.feeder_id, r.role, r.source_type, (r.error or "")[:60]] for r in failed_results]
        print()
        print(
            tabulate(
                failed_rows,
                headers=["Failed feeder", "Role", "Source", "Error"],
                tablefmt="fancy_grid",
            )
        )


def _build_config() -> PostScanConfig:
    """Build scan configuration from environment variables."""

    db_path_str = os.environ.get("DB_PATH")
    mappings_dir_str = os.environ.get("MAPPINGS_DIR")
    stablecoin_data_dir_str = os.environ.get("STABLECOIN_DATA_DIR")
    stablecoin_rate_gate_path_str = os.environ.get("STABLECOIN_RATE_GATE_PATH")
    currency_api_db_path_str = os.environ.get("CURRENCY_API_DB_PATH") or os.environ.get("CURRENCY_API_DATABASE_PATH")
    limit_str = os.environ.get("LIMIT")
    x_list_name = os.environ.get("X_LIST_NAME")
    x_list_id = os.environ.get("X_LIST_ID") or (os.environ.get("X_DEFAULT_LIST_ID") if not x_list_name else None)
    x_search = XSearchConfig(
        page_budget=int(os.environ.get("X_SEARCH_PAGE_BUDGET", "100")),
        overlap_seconds=int(os.environ.get("X_SEARCH_OVERLAP_SECONDS", "600")),
        lag_seconds=int(os.environ.get("X_SEARCH_LAG_SECONDS", "120")),
        initial_lookback_seconds=int(os.environ.get("LOOP_INTERVAL_SECONDS", "28800")) or 28800,
        backfill_unknown=os.environ.get("X_SEARCH_BACKFILL_UNKNOWN", "").lower() == "true",
        numeric_authors=os.environ.get("X_SEARCH_NUMERIC_AUTHORS", "").lower() == "true",
        exclude=tuple(kind for kind, setting in (("replies", "X_SEARCH_EXCLUDE_REPLIES"), ("retweets", "X_SEARCH_EXCLUDE_REPOSTS")) if os.environ.get(setting, "").lower() == "true"),
    )
    refresh_budget = int(os.environ.get("X_PROFILE_REFRESH_BUDGET", "10"))
    bootstrap_budget = int(os.environ.get("X_BOOTSTRAP_BUDGET", "5"))
    if x_search.page_budget < 1 or x_search.overlap_seconds < 0 or x_search.lag_seconds < _MIN_X_SEARCH_LAG_SECONDS:
        message = "X search requires a positive page budget, a nonnegative overlap and at least 30 seconds of lag"
        raise ValueError(message)
    if min(refresh_budget, bootstrap_budget) < 0:
        message = "X profile refresh and bootstrap budgets must be nonnegative"
        raise ValueError(message)
    if x_search.initial_lookback_seconds < 0:
        x_search.initial_lookback_seconds = 28800

    return PostScanConfig(
        db_path=Path(db_path_str).expanduser() if db_path_str else DEFAULT_VAULT_POST_DATABASE,
        mappings_dir=Path(mappings_dir_str).expanduser() if mappings_dir_str else FEEDS_DATA_DIR,
        max_workers=int(os.environ.get("MAX_WORKERS", "8")),
        max_posts_per_source=int(os.environ.get("MAX_POSTS_PER_SOURCE", "20")),
        request_timeout=float(os.environ.get("REQUEST_TIMEOUT", "20")),
        request_delay_seconds=float(os.environ.get("REQUEST_DELAY_SECONDS", "1")),
        max_post_age_days=int(os.environ.get("MAX_POST_AGE_DAYS", str(DEFAULT_MAX_POST_AGE_DAYS))),
        max_proxy_rotations=int(os.environ.get("MAX_PROXY_ROTATIONS", "3")),
        twitter_bearer_token=os.environ.get("TWITTER_BEARER_TOKEN"),
        twitter_consumer_key=os.environ.get("TWITTER_CONSUMER_KEY"),
        twitter_consumer_secret=os.environ.get("TWITTER_SECRET_KEY"),
        twitter_access_token=os.environ.get("TWITTER_ACCESS_TOKEN"),
        twitter_access_token_secret=os.environ.get("TWITTER_ACCESS_TOKEN_SECRET"),
        x_list_id=x_list_id,
        x_list_name=x_list_name or DEFAULT_X_LIST_NAME,
        sync_x_list=os.environ.get("SYNC_X_LIST", "").lower() == "true",
        x_list_add_delay_seconds=float(os.environ.get("X_LIST_ADD_DELAY_SECONDS", "1")),
        x_list_rate_limit_sleep_max_seconds=float(os.environ.get("X_LIST_RATE_LIMIT_SLEEP_MAX_SECONDS", "1200")),
        use_x_list_timeline=os.environ.get("USE_X_LIST_TIMELINE", "true").lower() == "true",
        use_x_recent_search=os.environ.get("USE_X_RECENT_SEARCH", "").lower() == "true",
        x_search=x_search,
        x_profile_refresh_budget=refresh_budget,
        x_bootstrap_budget=bootstrap_budget,
        limit=int(limit_str) if limit_str else None,
        death_detection_days=int(os.environ.get("DEATH_DETECTION_PERIOD", "180")),
        twitter_rss_base_urls=_parse_csv(os.environ.get("TWITTER_RSS_BASE_URLS")),
        refresh_stablecoin_rates=os.environ.get("REFRESH_STABLECOIN_RATES", "true").lower() == "true",
        force_stablecoin_rate_refresh=os.environ.get("FORCE_STABLECOIN_RATE_REFRESH", "false").lower() == "true",
        stablecoin_data_dir=Path(stablecoin_data_dir_str).expanduser() if stablecoin_data_dir_str else STABLECOINS_DATA_DIR,
        stablecoin_rate_timeout=_parse_float_env("STABLECOIN_RATE_TIMEOUT", default=20.0),
        stablecoin_rate_gate_path=Path(stablecoin_rate_gate_path_str).expanduser() if stablecoin_rate_gate_path_str else None,
        currency_api_db_path=Path(currency_api_db_path_str).expanduser() if currency_api_db_path_str else None,
        currency_api_source=os.environ.get("CURRENCY_API_SOURCE", SOURCE_NAME),
    )


def main() -> None:
    """Run the vault post collection pipeline with optional looping."""

    default_log_level = os.environ.get("LOG_LEVEL", "warning")
    setup_console_logging(
        default_log_level=default_log_level,
        log_file=Path("logs/scan-vault-posts.log"),
    )

    loop_interval = int(os.environ.get("LOOP_INTERVAL_SECONDS", "28800"))
    config = _build_config()
    cycle = 0

    while True:
        cycle += 1
        print(f"\n=== Post scan cycle {cycle} ===")

        try:
            summary = run_post_scan_cycle(config)
            _print_dashboard(summary)
        except Exception as e:
            # A single cycle must never crash the long-running daemon.  Transient
            # upstream failures (e.g. X API 503, RSS bridge outages) used to
            # propagate out of main(), exit the process and — under a Docker
            # ``restart`` policy — trigger an immediate restart loop with no
            # backoff that hammered the failing service.  Log and wait for the
            # next scheduled cycle instead.  When running as a single shot
            # (loop_interval <= 0) we re-raise so the failure is still visible.
            logger.exception("Post scan cycle %d failed: %s", cycle, e)
            if loop_interval <= 0:
                raise

        if loop_interval <= 0:
            break

        print(f"\nSleeping {loop_interval}s until next cycle...")
        time.sleep(loop_interval)


if __name__ == "__main__":
    main()
