"""Request and response bodies."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ListeningEventIn(BaseModel):
    """One listening beat posted by the player service."""

    model_config = ConfigDict(extra="forbid")

    org_id: uuid.UUID
    site_id: uuid.UUID
    user_id: uuid.UUID | None = None
    episode_id: uuid.UUID
    column_id: str = Field(min_length=1, max_length=64)
    guest_industry: str | None = Field(default=None, max_length=64)
    occurred_at: datetime
    duration_seconds: int = Field(default=0, ge=0, le=86400)
    completed: bool = False


class ListeningEventOut(BaseModel):
    """Outcome of one ingest call."""

    accepted: bool
    counted_in_daily_stats: bool
    identity_retained: bool
    opted_out: bool
    stat_date: str


class ListeningProfileOut(BaseModel):
    """Personal-dimension export.

    When the listener has personalization switched off this carries an empty
    column list and an empty industry map, and opted_out is true. There is no
    field anywhere in the body that can hold an individual play record.
    """

    user_id: uuid.UUID
    opted_out: bool
    window_days: int
    window_start: datetime
    window_end: datetime
    columns: list[dict]
    guest_industry: dict
    total_plays: int


class EraseOut(BaseModel):
    """Outcome of an account erasure."""

    user_id: uuid.UUID
    progress_deleted: int
    subscriptions_deleted: int
    events_anonymized: int
    partitions_touched: int
    audit_ref: str


class SweepReport(BaseModel):
    """Outcome of a retention sweep."""

    cutoff_date: str
    retention_days: int
    dropped: list[str]
    kept: int
    dry_run: bool
