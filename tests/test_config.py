"""Environment validation: the process must refuse to boot on bad input."""

from __future__ import annotations

import os

import pytest

from app.config import ConfigError, load_settings


def _base_env(monkeypatch, **overrides):
    env = {
        "DATABASE_URL": "postgresql+psycopg://u:p@db-host:5432/podcast",
        "PODCAST_EVENT_RETENTION_DAYS": "180",
        "PODCAST_PROFILE_WINDOW_DAYS": "90",
        "PODCAST_INTERNAL_TOKEN": "token-value",
    }
    env.update(overrides)
    for name in list(env):
        if env[name] is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, env[name])
    return env


def test_valid_environment_loads(monkeypatch):
    _base_env(monkeypatch)
    settings = load_settings()
    assert settings.event_retention_days == 180
    assert settings.profile_window_days == 90
    assert settings.internal_token == "token-value"


@pytest.mark.parametrize("bad", ["abc", "1.5", "", "  ", "-5", "0", "99999"])
def test_retention_days_invalid_refuses_startup(monkeypatch, bad):
    _base_env(monkeypatch, PODCAST_EVENT_RETENTION_DAYS=bad)
    with pytest.raises(ConfigError):
        load_settings()


def test_retention_days_missing_refuses_startup(monkeypatch):
    _base_env(monkeypatch, PODCAST_EVENT_RETENTION_DAYS=None)
    with pytest.raises(ConfigError):
        load_settings()


def test_profile_window_invalid_refuses_startup(monkeypatch):
    _base_env(monkeypatch, PODCAST_PROFILE_WINDOW_DAYS="ninety")
    with pytest.raises(ConfigError):
        load_settings()


def test_missing_internal_token_refuses_startup(monkeypatch):
    _base_env(monkeypatch, PODCAST_INTERNAL_TOKEN="")
    with pytest.raises(ConfigError):
        load_settings()


def test_app_entry_point_exits_nonzero_on_bad_config(monkeypatch):
    """The CLI entry returns 2 instead of serving with a bad window."""
    _base_env(monkeypatch, PODCAST_EVENT_RETENTION_DAYS="not-a-number")
    from app.main import main

    assert main() == 2


def test_retention_cli_exits_nonzero_on_bad_config(monkeypatch):
    _base_env(monkeypatch, PODCAST_EVENT_RETENTION_DAYS="0")
    from app.jobs.retention import main as retention_main

    assert retention_main([]) == 2

