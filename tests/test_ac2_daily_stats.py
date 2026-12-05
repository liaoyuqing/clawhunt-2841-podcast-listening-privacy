"""AC2: an opted-out listener still counts toward episode_daily_stats."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app.models import EpisodeDailyStat, ListeningEvent, ListeningProgress
from app.services.ingest import record_listening
from app.services.opt_out import set_personalization_opt_out
from app.schemas import ListeningEventIn


def _payload(org_id, site_id, owner_id, episode_id, **overrides):
    data = {
        "org_id": org_id,
        "site_id": site_id,
        "user_id": owner_id,
        "episode_id": episode_id,
        "column_id": "col-founder",
        "guest_industry": "manufacturing",
        "occurred_at": datetime(2026, 10, 1, 9, 30, tzinfo=timezone.utc),
        "duration_seconds": 300,
        "completed": True,
    }
    data.update(overrides)
    return ListeningEventIn(**data)


def test_opted_out_event_is_counted_in_daily_stats(
    session, org_id, site_id, user_id, episode_id
):
    set_personalization_opt_out(session, user_id, True)
    session.flush()

    result = record_listening(
        session, _payload(org_id, site_id, user_id, episode_id)
    )
    assert result["opted_out"] is True
    assert result["counted_in_daily_stats"] is True
    assert result["identity_retained"] is False

    stat = session.execute(select(EpisodeDailyStat)).scalar_one()
    assert stat.play_count == 1
    assert stat.completed_count == 1
    assert stat.listened_seconds == 300


def test_opted_out_event_keeps_no_personal_dimension(
    session, org_id, site_id, user_id, episode_id
):
    set_personalization_opt_out(session, user_id, True)
    session.flush()
    record_listening(session, _payload(org_id, site_id, user_id, episode_id))

    raw = session.execute(select(ListeningEvent)).scalar_one()
    assert raw.user_id is None
    assert session.execute(select(ListeningProgress)).scalar_one_or_none() is None


def test_repeated_beats_accumulate_across_opt_out_states(
    session, org_id, site_id, user_id, episode_id
):
    """Switching the flag mid-day must not split or reset the aggregate."""
    record_listening(
        session, _payload(org_id, site_id, user_id, episode_id, duration_seconds=100)
    )
    set_personalization_opt_out(session, user_id, True)
    session.flush()
    record_listening(
        session, _payload(org_id, site_id, user_id, episode_id, duration_seconds=250)
    )

    stat = session.execute(select(EpisodeDailyStat)).scalar_one()
    assert stat.play_count == 2
    assert stat.listened_seconds == 350


def test_opted_out_beat_returns_no_identity_flag(
    session, org_id, site_id, user_id, episode_id
):
    """Boundary: an anonymous beat has no user, so it is opted out by default."""
    result = record_listening(
        session, _payload(org_id, site_id, user_id, episode_id, user_id=None)
    )
    assert result["opted_out"] is True
    assert result["identity_retained"] is False
    stat = session.execute(select(EpisodeDailyStat)).scalar_one()
    assert stat.play_count == 1


def test_ingest_endpoint_counts_opted_out_beat(
    client, session, auth_headers, org_id, site_id, user_id, episode_id
):
    set_personalization_opt_out(session, user_id, True)
    session.commit()
    response = client.post(
        "/internal/podcast/events",
        headers=auth_headers,
        json={
            "org_id": str(org_id),
            "site_id": str(site_id),
            "user_id": str(user_id),
            "episode_id": str(episode_id),
            "column_id": "col-founder",
            "occurred_at": "2026-11-02T08:00:00Z",
            "duration_seconds": 90,
            "completed": False,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["counted_in_daily_stats"] is True
    assert body["identity_retained"] is False
    assert body["opted_out"] is True
    stat = session.execute(select(EpisodeDailyStat)).scalar_one()
    assert stat.play_count == 1

