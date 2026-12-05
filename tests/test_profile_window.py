"""Profile export: 90-day window boundary and aggregate-only contract."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models import ListeningEvent
from app.services.profile import build_profile

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)


def _seed(session, user_id, org_id, site_id, episode_id, when, column="col-a",
          industry="manufacturing"):
    session.add(
        ListeningEvent(
            org_id=org_id,
            site_id=site_id,
            user_id=user_id,
            episode_id=episode_id,
            column_id=column,
            guest_industry=industry,
            occurred_at=when,
            duration_seconds=60,
            completed=False,
        )
    )
    session.flush()


def test_day_90_is_inside_the_window(
    session, org_id, site_id, user_id, episode_id
):
    _seed(session, user_id, org_id, site_id, episode_id, NOW - timedelta(days=90))
    result = build_profile(session, user_id, 90, now=NOW)
    assert result["total_plays"] == 1
    assert result["columns"][0]["column_id"] == "col-a"


def test_day_91_is_outside_the_window(
    session, org_id, site_id, user_id, episode_id
):
    _seed(session, user_id, org_id, site_id, episode_id, NOW - timedelta(days=91))
    result = build_profile(session, user_id, 90, now=NOW)
    assert result["total_plays"] == 0
    assert result["columns"] == []
    assert result["guest_industry"] == {}


def test_window_includes_only_the_last_90_days(
    session, org_id, site_id, user_id, episode_id
):
    _seed(session, user_id, org_id, site_id, episode_id, NOW - timedelta(days=89))
    _seed(session, user_id, org_id, site_id, episode_id, NOW - timedelta(days=91))
    _seed(session, user_id, org_id, site_id, episode_id, NOW - timedelta(days=400))
    result = build_profile(session, user_id, 90, now=NOW)
    assert result["total_plays"] == 1


def test_window_length_comes_from_settings(
    session, org_id, site_id, user_id, episode_id
):
    _seed(session, user_id, org_id, site_id, episode_id, NOW - timedelta(days=40))
    wide = build_profile(session, user_id, 90, now=NOW)
    narrow = build_profile(session, user_id, 30, now=NOW)
    assert wide["total_plays"] == 1
    assert narrow["total_plays"] == 0


def test_profile_is_aggregate_only(
    session, org_id, site_id, user_id, episode_id
):
    """Counts per column and industry, never an individual play record."""
    for _ in range(3):
        _seed(
            session,
            user_id,
            org_id,
            site_id,
            episode_id,
            NOW - timedelta(days=4),
            column="col-founder",
        )
    _seed(
        session,
        user_id,
        org_id,
        site_id,
        episode_id,
        NOW - timedelta(days=3),
        column="col-invest",
        industry="finance",
    )
    result = build_profile(session, user_id, 90, now=NOW)
    assert result["total_plays"] == 4
    assert result["guest_industry"] == {"manufacturing": 3, "finance": 1}
    assert {c["column_id"] for c in result["columns"]} == {
        "col-founder",
        "col-invest",
    }
    serialized = str(result)
    assert "episode_id" not in serialized
    assert str(episode_id) not in serialized
    assert "occurred_at" not in serialized


def test_profile_never_returns_another_users_rows(
    session, org_id, site_id, user_id, episode_id
):
    import uuid as _uuid

    other = _uuid.UUID("55555555-5555-5555-5555-555555555555")
    _seed(session, other, org_id, site_id, episode_id, NOW - timedelta(days=2))
    result = build_profile(session, user_id, 90, now=NOW)
    assert result["total_plays"] == 0


def test_soft_deleted_events_are_excluded(
    session, org_id, site_id, user_id, episode_id
):
    _seed(session, user_id, org_id, site_id, episode_id, NOW - timedelta(days=3))
    row = session.query(ListeningEvent).one()
    row.deleted_at = NOW
    session.flush()
    result = build_profile(session, user_id, 90, now=NOW)
    assert result["total_plays"] == 0

