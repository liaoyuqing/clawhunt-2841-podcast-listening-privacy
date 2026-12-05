"""Personal-dimension profile export.

Boundaries this module enforces:

* EXISTS ONLY INSIDE A ROLLING WINDOW. Default 90 days from
  PODCAST_PROFILE_WINDOW_DAYS. Anything older than the window is not read at
  all, so the export cannot be widened by passing a parameter.
* AGGREGATES ONLY. The response has counts per column and per guest industry.
  There is no field that can hold an individual play record, and the query
  never selects one.
* SWITCHED OFF MEANS NO QUERY. When the listener opted out the function
  returns before it touches listening_events. The empty payload is not a
  filter applied to results; the rows are never read.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ListeningEvent
from app.services.opt_out import get_personalization_opt_out


def _window(days: int, now: datetime | None = None) -> tuple[datetime, datetime]:
    """Half-open [now - days, now] window, UTC."""
    end = now or datetime.now(timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    end = end.astimezone(timezone.utc)
    return end - timedelta(days=days), end


def empty_profile(
    user_id: uuid.UUID, window_days: int, now: datetime | None = None
) -> dict:
    """The payload returned for an opted-out listener.

    Shape-compatible with a populated export so a caller never has to branch
    on presence, but every personal field is empty.
    """
    start, end = _window(window_days, now)
    return {
        "user_id": user_id,
        "opted_out": True,
        "window_days": window_days,
        "window_start": start,
        "window_end": end,
        "columns": [],
        "guest_industry": {},
        "total_plays": 0,
    }


def build_profile(
    session: Session,
    user_id: uuid.UUID,
    window_days: int,
    now: datetime | None = None,
) -> dict:
    """Return the personal-dimension export for one listener."""
    if get_personalization_opt_out(session, user_id):
        # No query against listening_events below this line, by design.
        return empty_profile(user_id, window_days, now)

    start, end = _window(window_days, now)

    column_rows = session.execute(
        select(
            ListeningEvent.column_id,
            func.count(ListeningEvent.id),
            func.coalesce(func.sum(ListeningEvent.duration_seconds), 0),
        )
        .where(
            ListeningEvent.user_id == user_id,
            ListeningEvent.occurred_at >= start,
            ListeningEvent.occurred_at <= end,
            ListeningEvent.deleted_at.is_(None),
        )
        .group_by(ListeningEvent.column_id)
        .order_by(func.count(ListeningEvent.id).desc(), ListeningEvent.column_id)
    ).all()

    industry_rows = session.execute(
        select(
            ListeningEvent.guest_industry,
            func.count(ListeningEvent.id),
        )
        .where(
            ListeningEvent.user_id == user_id,
            ListeningEvent.occurred_at >= start,
            ListeningEvent.occurred_at <= end,
            ListeningEvent.guest_industry.is_not(None),
            ListeningEvent.deleted_at.is_(None),
        )
        .group_by(ListeningEvent.guest_industry)
        .order_by(func.count(ListeningEvent.id).desc())
    ).all()

    columns = [
        {"column_id": cid, "plays": int(plays), "seconds": int(seconds or 0)}
        for cid, plays, seconds in column_rows
    ]
    industries = {ind: int(plays) for ind, plays in industry_rows if ind}
    total = sum(item["plays"] for item in columns)
    return {
        "user_id": user_id,
        "opted_out": False,
        "window_days": window_days,
        "window_start": start,
        "window_end": end,
        "columns": columns,
        "guest_industry": industries,
        "total_plays": total,
    }
