"""Tests for the vault post scanner script configuration."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

DEFAULT_STABLECOIN_RATE_TIMEOUT = 20.0


def _load_scan_vault_posts_module():
    """Load the post scanner script as a Python module."""
    repo_root = Path(__file__).resolve().parents[2]
    script_path = repo_root / "scripts" / "erc-4626" / "scan-vault-posts.py"
    spec = importlib.util.spec_from_file_location("scan_vault_posts", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_stablecoin_rate_timeout_config_falls_back_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Malformed STABLECOIN_RATE_TIMEOUT does not abort post scanner config loading."""
    module = _load_scan_vault_posts_module()
    monkeypatch.setenv("STABLECOIN_RATE_TIMEOUT", "not-a-number")

    config = module._build_config()

    assert config.stablecoin_rate_timeout == DEFAULT_STABLECOIN_RATE_TIMEOUT


def test_x_list_pin_and_search_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Compose pin yields to a custom list and search stays opt-in."""
    module = _load_scan_vault_posts_module()
    for setting in ("X_LIST_ID", "X_LIST_NAME", "USE_X_RECENT_SEARCH", "X_SEARCH_EXCLUDE_REPLIES", "X_SEARCH_EXCLUDE_REPOSTS", "X_SEARCH_BACKFILL_UNKNOWN"):
        monkeypatch.delenv(setting, raising=False)
    monkeypatch.setenv("X_DEFAULT_LIST_ID", "123")
    default = module._build_config()
    assert default.x_list_id == "123"
    assert not default.use_x_recent_search
    assert not default.x_search.backfill_unknown
    monkeypatch.setenv("X_LIST_NAME", "Custom list")
    assert module._build_config().x_list_id is None
    monkeypatch.setenv("X_LIST_ID", "456")
    monkeypatch.setenv("USE_X_RECENT_SEARCH", "true")
    monkeypatch.setenv("X_SEARCH_EXCLUDE_REPLIES", "true")
    monkeypatch.setenv("X_SEARCH_BACKFILL_UNKNOWN", "true")
    result = module._build_config()
    assert result.x_list_id == "456"
    assert result.use_x_recent_search
    assert result.x_search.exclude == ("replies",)
    assert result.x_search.backfill_unknown
