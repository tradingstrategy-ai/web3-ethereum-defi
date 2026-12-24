from pathlib import Path
from typing import ClassVar

import pytest
import tweepy

from eth_defi.feed import twitter_api
from eth_defi.feed.database import VaultPostDatabase
from eth_defi.feed.twitter_api import (
    TwitterUserCache,
    compute_handles_hash,
    sync_x_list_members,
)

LIST_ID = "123"
LIST_MEMBER_PAGE_SIZE = 100


class _RateLimitedResponse:
    """Minimal response object for Tweepy rate-limit exceptions."""

    headers: ClassVar[dict[str, str]] = {"retry-after": "2"}
    reason = "Too Many Requests"
    status_code = 429
    text = "Too Many Requests"

    @staticmethod
    def json() -> dict[str, str]:
        """Return a minimal X API error payload."""

        return {"title": "Too Many Requests"}


class _ServerErrorResponse:
    """Minimal response object for Tweepy 503 server errors."""

    headers: ClassVar[dict[str, str]] = {}
    reason = "Service Unavailable"
    status_code = 503
    text = "Service Unavailable"

    @staticmethod
    def json() -> dict[str, str]:
        """Return a minimal X API error payload."""

        return {"title": "Service Unavailable"}


class _SuspendedMemberResponse:
    """Minimal response object for Tweepy suspended-member exceptions."""

    headers: ClassVar[dict[str, str]] = {}
    reason = "Bad Request"
    status_code = 400
    text = "You cannot add a member that is suspended."

    @staticmethod
    def json() -> dict[str, list[dict[str, str]]]:
        """Return the X API suspended-member payload."""

        return {"errors": [{"message": "You cannot add a member that is suspended."}]}


def test_sync_x_list_members_waits_on_rate_limit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Wait for X rate-limit reset and retry the same list member.

    A recoverable rate-limit response should not force the operator to manually
    rerun the sync command when X provides a retry delay.
    """

    monkeypatch.setattr(
        twitter_api,
        "resolve_twitter_handles",
        lambda _handles, _bearer_token, _user_cache: {
            "alice": "1",
            "bob": "2",
        },
    )

    add_calls: list[str] = []
    sleep_calls: list[float] = []

    class FakeClient:
        """Fake Tweepy client for list member writes.

        The local member cache starts empty, so both resolved handles need
        adding and the broken ``get_list_members`` endpoint is never touched.
        """

        def __init__(self, **_kwargs: object):
            pass

        @staticmethod
        def add_list_member(list_id: str, user_id: str) -> None:
            """Rate-limit the first write call, then allow retries."""

            assert list_id == LIST_ID
            add_calls.append(user_id)
            if add_calls == ["1"]:
                raise tweepy.TooManyRequests(_RateLimitedResponse())

    monkeypatch.setattr(twitter_api.tweepy, "Client", FakeClient)
    monkeypatch.setattr(twitter_api.time, "sleep", lambda seconds: sleep_calls.append(seconds))

    db = VaultPostDatabase(tmp_path / "posts.duckdb")
    try:
        added = sync_x_list_members(
            LIST_ID,
            ["alice", "bob"],
            "consumer-key",
            "consumer-secret",
            "access-token",
            "access-token-secret",
            TwitterUserCache(tmp_path / "twitter-users.json"),
            "bearer-token",
            db,
            add_delay_seconds=0,
        )

        assert added == 2
        assert add_calls == ["1", "1", "2"]
        assert sleep_calls == [2]
        assert db.get_sync_state(twitter_api._handles_hash_state_key(LIST_ID)) == compute_handles_hash(["alice", "bob"])
    finally:
        db.close()


def test_x_api_read_with_retry_retries_server_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retry transient X API 5xx errors with exponential backoff, then succeed.

    The shared read wrapper protects every X read path (handle resolution, list
    timeline, user timeline) from transient ``503 Service Unavailable`` blips
    that would otherwise abort a scan cycle.

    1. Build a callable that raises 503 twice, then returns a value.
    2. Call the retry wrapper, capturing the backoff sleeps.
    3. Assert it returned the value after exactly two backoff sleeps.
    """

    sleep_calls: list[float] = []
    monkeypatch.setattr(twitter_api.time, "sleep", lambda seconds: sleep_calls.append(seconds))

    # 1. Build a callable that raises 503 twice, then returns a value
    calls: list[int] = []

    def flaky() -> str:
        calls.append(1)
        if len(calls) <= 2:
            raise tweepy.TwitterServerError(_ServerErrorResponse())
        return "ok"

    # 2. Call the retry wrapper, capturing the backoff sleeps
    result = twitter_api._x_api_read_with_retry(flaky, description="testing the retry wrapper")

    # 3. It returned after exactly two backoff sleeps
    assert result == "ok"
    assert len(calls) == 3
    assert sleep_calls == [5.0, 10.0]


def test_x_api_read_with_retry_raises_after_exhausting_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Surface an XApiError once 5xx retries are exhausted.

    A persistently failing endpoint (like ``GET /2/lists/{id}/members``) must
    eventually raise rather than retry forever.

    1. Build a callable that always raises 503.
    2. Call the retry wrapper.
    3. Assert it raises XApiError after the configured maximum retries.
    """

    monkeypatch.setattr(twitter_api.time, "sleep", lambda _seconds: None)

    # 1. Build a callable that always raises 503
    def always_503() -> str:
        raise tweepy.TwitterServerError(_ServerErrorResponse())

    # 2. + 3. The wrapper gives up with XApiError after the retry budget
    with pytest.raises(twitter_api.XApiError):
        twitter_api._x_api_read_with_retry(always_503, description="hitting a dead endpoint")


def test_sync_x_list_members_writes_only_the_delta_for_each_list(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Reuse the stored membership of one list without leaking it to another."""
    handle_map = {"alice": "1", "bob": "2", "carol": "3"}
    monkeypatch.setattr(twitter_api, "resolve_twitter_handles", lambda handles, _token, _cache: {h: handle_map[h] for h in handles})
    add_calls: list[tuple[str, str]] = []

    class FakeClient:
        """Record list writes without exposing a member-read method."""

        def __init__(self, **_kwargs: object) -> None:
            pass

        @staticmethod
        def add_list_member(list_id: str, user_id: str) -> None:
            add_calls.append((list_id, user_id))

    monkeypatch.setattr(twitter_api.tweepy, "Client", FakeClient)
    auth = ("consumer-key", "consumer-secret", "access-token", "access-token-secret", TwitterUserCache(tmp_path / "users.json"), "bearer-token")
    db_path = tmp_path / "posts.duckdb"
    with VaultPostDatabase(db_path) as db:
        assert sync_x_list_members("list-A", ["alice", "bob"], *auth, db, add_delay_seconds=0) == 2

    handles = ["alice", "bob", "carol"]
    with VaultPostDatabase(db_path) as db:
        assert sync_x_list_members("list-A", handles, *auth, db, add_delay_seconds=0) == 1
        assert sync_x_list_members("list-B", handles, *auth, db, add_delay_seconds=0) == 3

    assert add_calls == [("list-A", "1"), ("list-A", "2"), ("list-A", "3"), ("list-B", "1"), ("list-B", "2"), ("list-B", "3")]


def test_sync_x_list_members_skips_suspended_accounts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Treat suspended list members as non-retryable account-state failures.

    X can resolve a suspended account to a user ID, then reject the list write
    with ``400 Bad Request``.  The sync should notify the caller and still
    persist the handle hash, otherwise every scanner cycle retries the same
    suspended account and logs the same warning.

    1. Stub handle resolution for one healthy and one suspended account.
    2. Make ``add_list_member`` reject the suspended account with X's message.
    3. Assert the callback receives the suspended handle and the sync hash is
       stored despite the skipped member.
    """

    handle_map = {"alice": "1", "lybrafinance": "2"}
    monkeypatch.setattr(
        twitter_api,
        "resolve_twitter_handles",
        lambda handles, _bearer_token, _user_cache: {h: handle_map[h] for h in handles},
    )

    add_calls: list[str] = []

    class FakeClient:
        """Fake Tweepy client that rejects one suspended member."""

        def __init__(self, **_kwargs: object):
            pass

        @staticmethod
        def add_list_member(_list_id: str, user_id: str) -> None:
            """Record healthy writes and reject the suspended user."""

            if user_id == "2":
                raise tweepy.BadRequest(_SuspendedMemberResponse())
            add_calls.append(user_id)

    monkeypatch.setattr(twitter_api.tweepy, "Client", FakeClient)
    monkeypatch.setattr(twitter_api.time, "sleep", lambda _seconds: None)

    suspended: list[tuple[str, str]] = []
    db = VaultPostDatabase(tmp_path / "posts.duckdb")
    try:
        added = sync_x_list_members(
            LIST_ID,
            ["alice", "lybrafinance"],
            "consumer-key",
            "consumer-secret",
            "access-token",
            "access-token-secret",
            TwitterUserCache(tmp_path / "twitter-users.json"),
            "bearer-token",
            db,
            add_delay_seconds=0,
            suspended_member_callback=lambda handle, user_id: suspended.append((handle, user_id)),
        )

        assert added == 1
        assert add_calls == ["1"]
        assert suspended == [("lybrafinance", "2")]
        assert db.get_sync_state(twitter_api._handles_hash_state_key(LIST_ID)) == compute_handles_hash(["alice", "lybrafinance"])
    finally:
        db.close()
