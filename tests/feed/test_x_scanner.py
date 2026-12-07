"""Offline regression tests for the X scanner's paid request paths."""

import datetime
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
import tweepy

from eth_defi.compat import native_datetime_utc_now
from eth_defi.feed import scanner, twitter_api
from eth_defi.feed.collector import CollectorRunSummary, collect_x_accounts
from eth_defi.feed.database import VaultPostDatabase
from eth_defi.feed.sources import TrackedPostSource
from eth_defi.feed.testing import make_test_tracked_source
from eth_defi.feed.twitter_api import TwitterUserCache, XApiError
from eth_defi.feed.twitter_search import XSearchConfig, collect_twitter_search_posts, group_x_search_accounts


def _response_error(status: int, detail: str) -> tweepy.HTTPException:
    """Return a Tweepy exception carrying an actual API response body."""
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps({"detail": detail, "type": "about:blank"}).encode()
    return tweepy.HTTPException(response)


def _twitter_source(feeder: str = "first") -> TrackedPostSource:
    """Create one delivery destination on a shared account."""
    return make_test_tracked_source(feeder_id=feeder, name=feeder, role="curator", source_type="twitter", source_key="alice", canonical_url="https://x.com/alice")


def _tweet(post_id: str, now: datetime.datetime) -> tweepy.Tweet:
    """Create a quote post with full note text in the X payload."""
    return tweepy.Tweet(
        {
            "id": post_id,
            "edit_history_tweet_ids": [post_id],
            "text": "Short",
            "note_tweet": {"text": "Full note text"},
            "author_id": "42",
            "created_at": (now - datetime.timedelta(minutes=3)).isoformat(timespec="milliseconds") + "Z",
            "referenced_tweets": [{"type": "quoted", "id": "88"}],
        }
    )


def test_search_resume_deduplicates_for_shared_destinations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed continuation retains the prior page and delivers every destination."""
    now = native_datetime_utc_now().replace(microsecond=0)
    monkeypatch.setattr("eth_defi.feed.twitter_search.native_datetime_utc_now", lambda: now)
    full_text = "Vault update " + "detail " * 45 + "conclusion."
    quote = tweepy.Tweet({**_tweet("90", now).data, "text": full_text[:277] + "…", "note_tweet": {"text": full_text}})
    older_data = _tweet("89", now - datetime.timedelta(minutes=1)).data
    older_data.pop("note_tweet")
    older_data["text"] = "Earlier update"
    api = Mock()
    api.get_users.return_value = tweepy.Response([tweepy.User({"id": "42", "name": "Alice", "username": "alice"})], {}, None, {})
    api.search_recent_tweets.side_effect = [
        tweepy.Response([quote], {}, None, {"next_token": "second"}),
        _response_error(402, "credits depleted"),
        tweepy.Response([], {}, None, {"next_token": "third"}),
        tweepy.Response([quote, tweepy.Tweet(older_data)], {}, None, {}),
    ]
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    sources = [_twitter_source(), _twitter_source("second")]
    monkeypatch.setattr(scanner, "load_post_sources", Mock(return_value=(sources, 0, {})))
    monkeypatch.setattr(scanner, "fetch_feed_proxy_rotator", Mock(return_value=None))
    config = scanner.PostScanConfig(
        db_path=tmp_path / "posts.duckdb",
        twitter_user_cache_path=tmp_path / "users.json",
        twitter_bearer_token="mock",
        use_x_recent_search=True,
        x_search=XSearchConfig(page_budget=1, exclude=("replies", "retweets")),
        refresh_stablecoin_rates=False,
    )
    first = scanner.run_post_scan_cycle(config)
    assert first.x_issue == "X bulk coverage is incomplete"
    api.search_recent_tweets.assert_called_once()
    api.get_users_tweets.assert_not_called()

    interruption = scanner.run_post_scan_cycle(config)
    assert interruption.x_usage["http_402"] == 1
    with VaultPostDatabase(config.db_path) as db:
        assert db.get_posts_df().external_post_id.tolist() == ["90", "90"]
        assert db.get_tracked_sources_df().last_success_at.isna().all()

    config.x_search.page_budget = 2
    resumed = scanner.run_post_scan_cycle(config)
    assert resumed.x_issue is None
    assert resumed.x_inserted_ids == {"89"}
    api.get_users.assert_called_once()
    with VaultPostDatabase(config.db_path) as db:
        posts = db.get_posts_df().merge(db.get_tracked_sources_df()[["source_id", "feeder_id"]], on="source_id")
        assert set(zip(posts.feeder_id, posts.external_post_id, strict=True)) == {
            ("first", "89"),
            ("first", "90"),
            ("second", "89"),
            ("second", "90"),
        }
        note = posts[posts.external_post_id == "90"].iloc[0]
        assert note.full_text == full_text
        assert note.short_description == full_text[:200]
        assert note.published_at == now - datetime.timedelta(minutes=3)
        assert json.loads(note.raw_payload)["referenced_tweets"] == [{"type": "quoted", "id": "88"}]
        assert set(posts.loc[posts.external_post_id == "89", "full_text"]) == {"Earlier update"}
    calls = [call.kwargs for call in api.search_recent_tweets.call_args_list]
    assert calls[0]["query"] == "(from:alice) -is:reply -is:retweet"
    assert calls[1] == calls[2]
    assert calls[3]["next_token"] == "third"
    assert calls[3]["start_time"] == calls[0]["start_time"]
    assert calls[3]["end_time"] == calls[0]["end_time"]


def test_search_token_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Rejected cursors retry from the committed ID and then its time boundary."""
    now = native_datetime_utc_now().replace(microsecond=0)
    api = Mock()
    api.search_recent_tweets.side_effect = [
        tweepy.Response([_tweet("90", now)], {}, None, {"next_token": "invalid"}),
        _response_error(400, "Invalid next_token"),
        _response_error(400, "Invalid until_id"),
        tweepy.Response([_tweet("89", now)], {}, None, {}),
    ]
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    with VaultPostDatabase(tmp_path / "posts.duckdb") as db:
        assert collect_twitter_search_posts(db, [_twitter_source()], {"alice": "42"}, "mock", XSearchConfig(exclude=("replies",)), summary=CollectorRunSummary(source_results=[]), list_id=None)
        assert sorted(db.get_posts_df().external_post_id.tolist()) == ["89", "90"]
    calls = [call.kwargs for call in api.search_recent_tweets.call_args_list]
    assert calls[0]["query"] == "(from:alice) -is:reply"
    assert calls[2]["until_id"] == "90"
    assert "end_time" not in calls[2]
    assert calls[3]["end_time"] == (now - datetime.timedelta(minutes=3) + datetime.timedelta(seconds=1)).isoformat() + "Z"


def test_query_length_reserves_filters() -> None:
    """Every configured account occurs once and every query fits self-serve limits."""
    ids = [str(10**18 + i) for i in range(60)]
    groups = list(group_x_search_accounts(ids, ("replies", "retweets")))
    terms = [term for query, _ in groups for term in query.removesuffix(") -is:reply -is:retweet").removeprefix("(").split(" OR ")]
    assert terms == [f"from:{user_id}" for user_id in ids]
    assert all(len(query) <= 512 for query, _ in groups)


def test_empty_bootstrap_is_remembered_but_explicit_timeline_still_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty bootstrap is cached without suppressing explicit timeline collection."""
    api = Mock()
    api.get_users_tweets.side_effect = [
        tweepy.Response([], {}, None, {}),
        tweepy.Response([_tweet("90", native_datetime_utc_now())], {}, None, {}),
    ]
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    sources = [_twitter_source(), _twitter_source("second")]
    database = tmp_path / "posts.duckdb"
    for _ in range(2):
        with VaultPostDatabase(database) as db:
            collect_x_accounts(db, sources, {"alice": "42"}, "mock", CollectorRunSummary(source_results=[]), allowance=1, exclude=("retweets",))
    api.get_users_tweets.assert_called_once()
    assert api.get_users_tweets.call_args.kwargs["exclude"] == ["retweets"]

    cache = TwitterUserCache(tmp_path / "users.json")
    cache.put("alice", "42", "Alice")
    cache.save()
    monkeypatch.setattr(scanner, "load_post_sources", Mock(return_value=(sources, 0, {})))
    monkeypatch.setattr(scanner, "fetch_feed_proxy_rotator", Mock(return_value=None))
    summary = scanner.run_post_scan_cycle(
        scanner.PostScanConfig(
            db_path=database,
            twitter_user_cache_path=cache.path,
            twitter_bearer_token="mock",
            use_x_list_timeline=False,
            refresh_stablecoin_rates=False,
        )
    )
    assert summary.twitter_method == "user-timeline"
    assert summary.x_inserted_ids == {"90"}
    assert api.get_users_tweets.call_count == 2
    with VaultPostDatabase(database) as db:
        assert db.get_posts_df().external_post_id.tolist() == ["90", "90"]


def test_credit_exhaustion_keeps_independent_feeds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Independent phases and retention run even when X rejects the first read."""
    rss = make_test_tracked_source(feeder_id="rss", name="RSS", role="curator", source_type="rss", source_key="rss", canonical_url="https://example.com/feed")
    linkedin = make_test_tracked_source(feeder_id="li", name="LinkedIn", role="curator", source_type="linkedin", source_key="li", canonical_url="https://www.linkedin.com/company/li")
    monkeypatch.setattr(scanner, "load_post_sources", Mock(return_value=([rss, linkedin, _twitter_source()], 0, {})))
    phases = Mock(side_effect=lambda *args, **kwargs: CollectorRunSummary(sources_loaded=1, sources_succeeded=1))
    monkeypatch.setattr(scanner, "collect_posts", phases)
    monkeypatch.setattr(scanner, "fetch_feed_proxy_rotator", Mock(return_value=None))

    api = Mock()
    api.get_users.side_effect = _response_error(402, "credits depleted")
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    config = scanner.PostScanConfig(
        db_path=tmp_path / "posts.duckdb",
        twitter_user_cache_path=tmp_path / "users.json",
        twitter_bearer_token="mock",
        x_list_id="123",
        refresh_stablecoin_rates=False,
    )
    with VaultPostDatabase(config.db_path) as db:
        source_id = db.upsert_tracked_source(_twitter_source())
        old_tweet = _tweet("90", native_datetime_utc_now() - datetime.timedelta(days=config.max_post_age_days + 1))
        db.insert_posts(source_id, [twitter_api._tweet_to_collected_post(old_tweet.data, "alice")])

    summary = scanner.run_post_scan_cycle(config)
    assert [call.kwargs["label"] for call in phases.call_args_list] == ["RSS", "LinkedIn"]
    assert summary.sources_succeeded == 2
    assert summary.x_issue
    assert api.get_users.call_count == 1
    api.get_users_tweets.assert_not_called()
    with VaultPostDatabase(config.db_path) as db:
        assert db.get_posts_df().empty


def test_refresh_budget_and_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve missing handles first and preserve a renamed account's original ID."""
    monkeypatch.setattr(twitter_api, "native_datetime_utc_now", lambda: datetime.datetime(2026, 8, 1))
    cache = TwitterUserCache(tmp_path / "users.json")
    cache.put("alice", "42", "Alice")
    cache.put("bob", "43", "Bob")
    monkeypatch.setattr(twitter_api, "native_datetime_utc_now", lambda: datetime.datetime(2026, 12, 1))
    api = Mock()
    api.get_users.side_effect = [
        tweepy.Response([tweepy.User({"id": "44", "name": "New", "username": "new"})], {}, None, {}),
        tweepy.Response([tweepy.User({"id": "42", "name": "Alice", "username": "alice_new"})], {}, None, {}),
    ]
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    result = twitter_api.resolve_twitter_handles(["alice", "bob", "new", "new"], "mock", cache, max_refreshes=1)
    assert result == {"alice": "42", "bob": "43", "new": "44"}
    assert api.get_users.call_args_list[0].kwargs["usernames"] == ["new", "alice"]
    assert api.get_users.call_args_list[1].kwargs["ids"] == ["42"]
    assert TwitterUserCache(cache.path).get("alice").handle == "alice_new"


def test_missing_list_id_never_reads_individual_accounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing list configuration cannot fan out to paid user requests."""
    monkeypatch.setattr(scanner, "load_post_sources", Mock(return_value=([_twitter_source()], 0, {})))
    monkeypatch.setattr(scanner, "fetch_feed_proxy_rotator", Mock(return_value=None))
    api = Mock()
    monkeypatch.setattr(twitter_api.tweepy, "Client", api)
    summary = scanner.run_post_scan_cycle(
        scanner.PostScanConfig(
            db_path=tmp_path / "posts.duckdb",
            twitter_bearer_token="mock",
            refresh_stablecoin_rates=False,
        )
    )
    assert summary.twitter_method == "list"
    assert "requires a list ID" in summary.x_issue
    api.assert_not_called()


def test_write_permission_error_and_deleted_list_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read the list despite write permissions and stop on a surviving known post."""
    now = native_datetime_utc_now()
    source = _twitter_source()
    monkeypatch.setattr(scanner, "load_post_sources", Mock(return_value=([source], 0, {})))
    monkeypatch.setattr(scanner, "fetch_feed_proxy_rotator", Mock(return_value=None))
    cache = TwitterUserCache(tmp_path / "users.json")
    cache.put("alice", "42", "Alice")
    cache.save()
    database = tmp_path / "posts.duckdb"
    with VaultPostDatabase(database) as db:
        source_id = db.upsert_tracked_source(source)
        db.insert_posts(source_id, [twitter_api._tweet_to_collected_post(_tweet("89", now).data, "alice")])
        db.set_sync_state("x_list_observed_v1:123", '["90"]')
    api = Mock()
    api.add_list_member.side_effect = _response_error(403, "write permission required")
    api.get_list_tweets.return_value = tweepy.Response([_tweet("91", now), _tweet("89", now)], {}, None, {"next_token": "paid-tail"})
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    summary = scanner.run_post_scan_cycle(
        scanner.PostScanConfig(
            db_path=database,
            twitter_user_cache_path=cache.path,
            twitter_bearer_token="mock",
            x_list_id="123",
            sync_x_list=True,
            twitter_consumer_key="mock",
            twitter_consumer_secret="mock",
            twitter_access_token="mock",
            twitter_access_token_secret="mock",
            refresh_stablecoin_rates=False,
        )
    )
    assert summary.x_inserted_ids == {"91"}
    assert "permission" in summary.x_issue
    api.add_list_member.assert_called_once()
    api.get_list_tweets.assert_called_once()
    api.get_me.assert_not_called()
    api.get_users_tweets.assert_not_called()
    with VaultPostDatabase(database) as db:
        assert json.loads(db.get_sync_state("x_list_observed_v1:123")) == ["91", "89"]
        assert db.get_sync_state("x_list_coverage_v1:123") is None


def test_reassigned_author_does_not_block_other_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Queue unknown authors for revalidation and finish an independent query."""
    now = native_datetime_utc_now().replace(microsecond=0)
    monkeypatch.setattr("eth_defi.feed.twitter_search.native_datetime_utc_now", lambda: now)
    alice = _twitter_source()
    bob = make_test_tracked_source(feeder_id="bob", name="Bob", role="curator", source_type="twitter", source_key="bob", canonical_url="https://x.com/bob")
    database = tmp_path / "posts.duckdb"
    mismatched = tweepy.Tweet({**_tweet("91", now).data, "author_id": "51"})
    api = Mock()
    api.search_recent_tweets.side_effect = [
        tweepy.Response([mismatched], {}, None, {}),
        tweepy.Response([_tweet("90", now)], {}, None, {}),
    ]
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    with VaultPostDatabase(database) as db:
        db.upsert_tracked_source(alice)  # Existing destination uses a different start time.
        handles = set()
        summary = CollectorRunSummary(source_results=[])
        assert not collect_twitter_search_posts(
            db,
            [alice, bob],
            {"alice": "43", "bob": "42"},
            "mock",
            XSearchConfig(backfill_unknown=True),
            summary=summary,
            list_id=None,
            recheck_handles=handles,
        )
        assert handles == {"alice"}
        assert db.get_posts_df().external_post_id.tolist() == ["90"]
        state = json.loads(db.get_sync_state("x_recent_search_v1"))
        assert [window["query"] for window in state["pending"]] == ["(from:alice)"]
        assert len(state["coverage"][""]) == 1
        assert not collect_twitter_search_posts(
            db,
            [alice, bob],
            {"alice": "43", "bob": "42"},
            "mock",
            XSearchConfig(backfill_unknown=True),
            summary=CollectorRunSummary(source_results=[]),
            list_id=None,
        )
        assert api.search_recent_tweets.call_count == 2
    first_query = api.search_recent_tweets.call_args_list[0].kwargs
    assert first_query["start_time"] == (now - datetime.timedelta(days=7) + datetime.timedelta(minutes=5)).isoformat() + "Z"


def test_membership_credit_failure_commits_confirmed_delta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The retry after a credit failure only writes unconfirmed members."""
    api = Mock()
    api.add_list_member.side_effect = [
        tweepy.Response({"is_member": True}, {}, None, {}),
        _response_error(402, "credits depleted"),
        tweepy.Response({"is_member": True}, {}, None, {}),
    ]
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    cache = TwitterUserCache(tmp_path / "users.json")
    database = tmp_path / "posts.duckdb"
    args = ("123", ["alice", "bob"], "mock", "mock", "mock", "mock", cache, "mock")
    with VaultPostDatabase(database) as db:
        with pytest.raises(XApiError) as raised:
            twitter_api.sync_x_list_members(*args, db, add_delay_seconds=0, resolved_handles={"alice": "42", "bob": "43"})
        assert raised.value.credits_depleted
        assert db.get_sync_state("twitter_handles_hash:123") is None
        assert json.loads(db.get_sync_state("x_list_member_ids:123")) == ["42"]
    with VaultPostDatabase(database) as db:
        assert twitter_api.sync_x_list_members(*args, db, add_delay_seconds=0, resolved_handles={"alice": "42", "bob": "43"}) == 1
        assert json.loads(db.get_sync_state("x_list_member_ids:123")) == ["42", "43"]
        assert db.get_sync_state("twitter_handles_hash:123")
    assert [call.args[1] for call in api.add_list_member.call_args_list] == ["42", "43", "43"]


def test_search_overlap_delivers_late_indexed_post(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A lower-ID post indexed after the first window can still be delivered."""
    now = native_datetime_utc_now().replace(microsecond=0)
    late = _tweet("89", now)
    api = Mock()
    api.search_recent_tweets.side_effect = [
        tweepy.Response([_tweet("90", now)], {}, None, {}),
        tweepy.Response([late], {}, None, {}),
    ]
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    monkeypatch.setattr("eth_defi.feed.twitter_search.native_datetime_utc_now", lambda: now)
    with VaultPostDatabase(tmp_path / "posts.duckdb") as db:
        for i in range(2):
            assert collect_twitter_search_posts(
                db,
                [_twitter_source()],
                {"alice": "42"},
                "mock",
                XSearchConfig(exclude=("retweets",)),
                summary=CollectorRunSummary(source_results=[]),
                list_id=None,
            )
            if i == 0:
                now += datetime.timedelta(hours=8)
        assert sorted(db.get_posts_df().external_post_id.tolist()) == ["89", "90"]
    first, second = [call.kwargs for call in api.search_recent_tweets.call_args_list]
    assert second["query"] == "(from:alice) -is:retweet"
    assert datetime.datetime.fromisoformat(first["end_time"]) - datetime.datetime.fromisoformat(second["start_time"]) == datetime.timedelta(minutes=10)


def test_recent_known_post_does_not_clear_truncated_list_gap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A later early stop leaves an older list coverage gap visible."""
    now = native_datetime_utc_now()
    source = _twitter_source()
    monkeypatch.setattr(scanner, "load_post_sources", Mock(return_value=([source], 0, {})))
    monkeypatch.setattr(scanner, "fetch_feed_proxy_rotator", Mock(return_value=None))
    cache = TwitterUserCache(tmp_path / "users.json")
    cache.put("alice", "42", "Alice")
    cache.save()
    database = tmp_path / "posts.duckdb"
    with VaultPostDatabase(database) as db:
        source_id = db.upsert_tracked_source(source)
        recent_post = twitter_api._tweet_to_collected_post(_tweet("91", now).data, "alice")
        db.insert_posts(source_id, [recent_post])
        db.set_sync_state("x_list_observed_v1:123", '["90"]')
        db.set_sync_state("x_list_gap_v1:123", "open")
    api = Mock()
    api.get_list_tweets.return_value = tweepy.Response([_tweet("92", now), _tweet("91", now)], {}, None, {"next_token": "paid-tail"})
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    summary = scanner.run_post_scan_cycle(
        scanner.PostScanConfig(
            db_path=database,
            twitter_user_cache_path=cache.path,
            twitter_bearer_token="mock",
            x_list_id="123",
            refresh_stablecoin_rates=False,
        )
    )
    assert summary.x_inserted_ids == {"92"}
    assert summary.x_issue == "X bulk coverage is incomplete"
    api.get_list_tweets.assert_called_once()
    api.get_users_tweets.assert_not_called()
    with VaultPostDatabase(database) as db:
        assert json.loads(db.get_sync_state("x_list_observed_v1:123")) == ["90"]
        assert db.get_sync_state("x_list_gap_v1:123") == "open"


def test_bad_query_waits_without_blocking_healthy_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rejected query backs off while another delivers from its saved coverage."""
    now = native_datetime_utc_now().replace(microsecond=0)
    monkeypatch.setattr("eth_defi.feed.twitter_search.native_datetime_utc_now", lambda: now)
    alice = _twitter_source()
    bob = make_test_tracked_source(feeder_id="bob", name="Bob", role="curator", source_type="twitter", source_key="bob", canonical_url="https://x.com/bob")
    api = Mock()
    api.search_recent_tweets.side_effect = [
        _response_error(400, "Invalid query"),
        tweepy.Response([_tweet("90", now)], {}, None, {}),
    ]
    monkeypatch.setattr(twitter_api.tweepy, "Client", Mock(return_value=api))
    with VaultPostDatabase(tmp_path / "posts.duckdb") as db:
        db.upsert_tracked_source(alice)
        bob_id = db.upsert_tracked_source(bob)
        db.set_sync_state("x_list_coverage_v1:list", json.dumps({f"42:{bob_id}": (now - datetime.timedelta(hours=1)).isoformat()}))
        for _ in range(2):
            assert not collect_twitter_search_posts(
                db,
                [alice, bob],
                {"alice": "43", "bob": "42"},
                "mock",
                XSearchConfig(),
                summary=CollectorRunSummary(source_results=[]),
                list_id="list",
            )
        assert db.get_posts_df().external_post_id.tolist() == ["90"]

    failed, successful = [call.kwargs for call in api.search_recent_tweets.call_args_list]
    assert failed["query"] == "(from:alice)"
    assert failed["start_time"] == (now - datetime.timedelta(hours=8, minutes=2)).isoformat() + "Z"
    assert successful["query"] == "(from:bob)"
    assert successful["start_time"] == (now - datetime.timedelta(hours=1, minutes=10)).isoformat() + "Z"
