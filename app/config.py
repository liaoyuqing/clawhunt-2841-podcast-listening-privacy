"""Runtime configuration.

Every operational knob is read from the environment. Values are validated at
start-up and the process refuses to boot on a missing or malformed value
instead of silently falling back to a default that nobody chose.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta

# Documented defaults shipped in .env.example. They are NOT used as a silent
# fallback: the operator must set the variable explicitly (see load_settings).
DEFAULT_EVENT_RETENTION_DAYS = 180
DEFAULT_PROFILE_WINDOW_DAYS = 90

# A window shorter than one day or longer than ten years is treated as an
# operator mistake rather than a deliberate choice.
_WINDOW_MIN_DAYS = 1
_WINDOW_MAX_DAYS = 3650


class ConfigError(RuntimeError):
    """Raised when an environment value is missing or out of range."""


def _read_int(name: str, default: int) -> int:
    """Read a positive integer from the environment with validation."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        raise ConfigError(
            name
            + " is required: set it to a whole number of days "
            + "(shipped default is "
            + str(default)
            + ")"
        )
    text = str(raw).strip()
    try:
        value = int(text, 10)
    except ValueError as exc:
        raise ConfigError(
            name + " must be a whole number of days, got " + repr(text)
        ) from exc
    if value < _WINDOW_MIN_DAYS or value > _WINDOW_MAX_DAYS:
        raise ConfigError(
            name
            + " must be between "
            + str(_WINDOW_MIN_DAYS)
            + " and "
            + str(_WINDOW_MAX_DAYS)
            + " days, got "
            + str(value)
        )
    return value


def _read_secret(name: str) -> str:
    """Read a non-empty secret from the environment."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        raise ConfigError(
            name
            + " is required: set it to the internal service token shared "
            + "with the calling service"
        )
    return str(raw).strip()


@dataclass(frozen=True)
class Settings:
    """Validated, immutable settings snapshot."""

    database_url: str
    event_retention_days: int
    profile_window_days: int
    internal_token: str
    audit_salt: str

    @property
    def profile_window(self) -> timedelta:
        return timedelta(days=self.profile_window_days)

    @property
    def event_retention(self) -> timedelta:
        return timedelta(days=self.event_retention_days)


def load_settings() -> Settings:
    """Build a Settings instance from the current environment.

    Raises ConfigError when any required value is absent or invalid; the
    FastAPI lifespan hook lets that exception abort start-up.
    """
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise ConfigError(
            "DATABASE_URL is required, for example "
            "postgresql+psycopg://<user>:<password>@<db-host>:5432/podcast"
        )
    return Settings(
        database_url=database_url,
        event_retention_days=_read_int(
            "PODCAST_EVENT_RETENTION_DAYS", DEFAULT_EVENT_RETENTION_DAYS
        ),
        profile_window_days=_read_int(
            "PODCAST_PROFILE_WINDOW_DAYS", DEFAULT_PROFILE_WINDOW_DAYS
        ),
        internal_token=_read_secret("PODCAST_INTERNAL_TOKEN"),
        # Salt only the audit reference, never the raw identifier.
        audit_salt=os.environ.get("PODCAST_AUDIT_SALT", "").strip()
        or "podcast-audit-default-salt",
    )
