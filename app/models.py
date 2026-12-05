"""ORM models for the podcast listening domain.

Two design points carry the privacy contract:

* listening_events is range-partitioned by occurred_at (one partition per
  calendar day on PostgreSQL). Retention is enforced by dropping whole
  partitions, so an expired day never leaves a row scan behind.
* episode_daily_stats is a plain, unpartitioned aggregate table. It is kept
  indefinitely and never carries a user identifier, which is exactly why an
  opted-out listener still contributes to it.

All business tables carry the platform envelope columns
(id / org_id / site_id / created_at / created_by / updated_at / deleted_at).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """Current instant, timezone aware."""
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base for every mapped table."""


class EnvelopeMixin:
    """Columns every business table on this platform shares."""

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    created_by: Mapped[str] = mapped_column(
        String(64), nullable=False, default="system"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ListeningEvent(EnvelopeMixin, Base):
    """One raw listening beat.

    user_id is nullable on purpose. A beat recorded while the listener keeps
    personalization switched off is stored with a NULL user_id, so the raw
    table itself cannot be joined back to a person. The aggregate row for the
    same beat is still written, which keeps the statistics complete.

    occurred_at joins the primary key because PostgreSQL requires the
    partition key to participate in the primary key of a partitioned table.
    """

    __tablename__ = "listening_events"
    __table_args__ = (
        Index("ix_listening_events_user_occurred", "user_id", "occurred_at"),
        Index("ix_listening_events_episode_occurred", "episode_id", "occurred_at"),
        {"postgresql_partition_by": "RANGE (occurred_at)"},
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    episode_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    column_id: Mapped[str] = mapped_column(String(64), nullable=False)
    guest_industry: Mapped[str | None] = mapped_column(String(64), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, nullable=False
    )
    duration_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    completed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )


class EpisodeDailyStat(EnvelopeMixin, Base):
    """Per-episode, per-day aggregate retained for the long term."""

    __tablename__ = "episode_daily_stats"
    __table_args__ = (
        UniqueConstraint(
            "org_id", "episode_id", "stat_date", name="uq_daily_stats_episode_day"
        ),
        Index("ix_daily_stats_stat_date", "stat_date"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    play_count: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    completed_count: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    listened_seconds: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )


class ListeningProgress(EnvelopeMixin, Base):
    """Per-listener resume point. Deleted on account erasure."""

    __tablename__ = "listening_progress"
    __table_args__ = (
        UniqueConstraint(
            "org_id", "user_id", "episode_id", name="uq_progress_user_ep"
        ),
        Index("ix_progress_user", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    episode_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    position_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    completed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    last_listened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class PodcastSubscription(EnvelopeMixin, Base):
    """Listener subscription to a column. Deleted on account erasure."""

    __tablename__ = "podcast_subscriptions"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id", "column_id", name="uq_sub_user_col"),
        Index("ix_subscriptions_user", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    column_id: Mapped[str] = mapped_column(String(64), nullable=False)
    subscribed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class MembershipOptOut(Base):
    """Stub of the membership-centre personalization switch.

    In the integrated system the switch lives in the member centre (S2-IAM).
    This table plus app.services.opt_out is the documented stub seam: the read
    function is the only place that has to be replaced by a real call.
    """

    __tablename__ = "membership_opt_out"

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class PrivacyAuditLog(Base):
    """Anonymized record of an erasure or of a retention sweep.

    subject_ref is a salted digest of the erased identifier, never the
    identifier itself, so the log proves that an erasure happened without
    keeping any link back to the person.
    """

    __tablename__ = "podcast_privacy_audit"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
