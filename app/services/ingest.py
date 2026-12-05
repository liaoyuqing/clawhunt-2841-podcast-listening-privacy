"""Ingest of one listening beat.

The ordering of the three writes is the whole privacy story:

1. episode_daily_stats is ALWAYS upserted, opted out or not. The aggregate
   carries no user identifier, so "this episode was listened to N times today"
   is not personal data. This is acceptance criterion 2.
2. listening_progress is written only when personalization is on. It is the
   resume point and it is keyed by user_id.
3. listening_events keeps the raw beat for 180 days. When personalization is
   off the row is still written (it feeds volume and completion analytics) but
   its user_id column is NULL, so the raw table cannot be joined back to the
   listener even before the retention window ends.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import EpisodeDailyStat, ListeningEvent, ListeningProgress
from app.schemas import ListeningEventIn
from app.services import partitions
from app.services.opt_out import is_opted_out_safe


def _upsert_daily_stat(
    session: Session,
    row: ListeningEvent,
    stat_date: date,
    duration_seconds: int,
    completed: bool,
) -> None:
    """Add one play to the per-episode daily aggregate.

    Implemented with a dialect-aware INSERT ... ON CONFLICT so two concurrent
    beats cannot both insert the same (org, episode, day) row and lose counts.
    """
    values = {
        "org_id": row.org_id,
        "site_id": row.site_id,
        "episode_id": row.episode_id,
        "stat_date": stat_date,
        "play_count": 1,
        "completed_count": 1 if completed else 0,
        "listened_seconds": duration_seconds,
        "created_by": "ingest",
    }
    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        stmt = pg_insert(EpisodeDailyStat).values(**values)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_daily_stats_episode_day",
            set_={
                "play_count": EpisodeDailyStat.play_count
                + stmt.excluded.play_count,
                "completed_count": EpisodeDailyStat.completed_count
                + stmt.excluded.completed_count,
                "listened_seconds": EpisodeDailyStat.listened_seconds
                + stmt.excluded.listened_seconds,
            },
        )
        session.execute(stmt)
    elif bind.dialect.name == "sqlite":
        stmt = sqlite_insert(EpisodeDailyStat).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["org_id", "episode_id", "stat_date"],
            set_={
                "play_count": EpisodeDailyStat.play_count
                + stmt.excluded.play_count,
                "completed_count": EpisodeDailyStat.completed_count
                + stmt.excluded.completed_count,
                "listened_seconds": EpisodeDailyStat.listened_seconds
                + stmt.excluded.listened_seconds,
            },
        )
        session.execute(stmt)
    else:  # pragma: no cover - no other dialect is supported
        raise RuntimeError("unsupported dialect: " + bind.dialect.name)


def _touch_progress(session: Session, row: ListeningEvent) -> None:
    """Create or update the resume point for a personalized listener."""
    existing = session.execute(
        select(ListeningProgress).where(
            ListeningProgress.org_id == row.org_id,
            ListeningProgress.user_id == row.user_id,
            ListeningProgress.episode_id == row.episode_id,
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            ListeningProgress(
                org_id=row.org_id,
                site_id=row.site_id,
                user_id=row.user_id,
                episode_id=row.episode_id,
                position_seconds=row.duration_seconds,
                completed=row.completed,
                last_listened_at=row.occurred_at,
            )
        )
        return
    session.execute(
        update(ListeningProgress)
        .where(ListeningProgress.id == existing.id)
        .values(
            position_seconds=row.duration_seconds,
            completed=row.completed or existing.completed,
            last_listened_at=row.occurred_at,
            updated_at=datetime.now(timezone.utc),
        )
    )


def record_listening(session: Session, payload: ListeningEventIn) -> dict:
    """Persist one beat and return what was kept in the personal dimension.

    The return value is what the caller (and the test suite) asserts on:
    identity_retained tells whether the raw row kept a user_id, opted_out
    reports the switch as read at ingest time.
    """
    occurred_at = payload.occurred_at
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=timezone.utc)
    occurred_at = occurred_at.astimezone(timezone.utc)
    stat_date = occurred_at.date()

    opted_out = is_opted_out_safe(session, payload.user_id)

    # 1) Aggregate first, unconditionally. Nothing below this line is allowed
    #    to make the aggregate depend on the switch.
    row = ListeningEvent(
        org_id=payload.org_id,
        site_id=payload.site_id,
        user_id=None if opted_out else payload.user_id,
        episode_id=payload.episode_id,
        column_id=payload.column_id,
        guest_industry=payload.guest_industry,
        occurred_at=occurred_at,
        duration_seconds=payload.duration_seconds,
        completed=payload.completed,
    )
    _upsert_daily_stat(
        session, row, stat_date, payload.duration_seconds, payload.completed
    )

    # The child partition has to exist before the row lands; creating it on the
    # session's own connection keeps both in one transaction.
    partitions.ensure_day_partition(session.connection(), stat_date)

    # 2) Personal dimension only for listeners who kept personalization on.
    if not opted_out and payload.user_id is not None:
        _touch_progress(session, row)
    session.add(row)

    session.flush()
    return {
        "accepted": True,
        "counted_in_daily_stats": True,
        "identity_retained": row.user_id is not None,
        "opted_out": opted_out,
        "stat_date": stat_date.isoformat(),
        "event_id": str(row.id),
        "occurred_at": occurred_at,
    }
