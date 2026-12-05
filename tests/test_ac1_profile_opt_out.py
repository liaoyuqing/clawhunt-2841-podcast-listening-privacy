"""AC1: an opted-out listener gets an empty profile with opted_out=true."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.models import ListeningEvent
from app.services.opt_out import set_personalization_opt_out


def _seed(session, user_id, org_id, site_id, episode_id, when, column="col-a"):
    session.add(
        ListeningEvent(
            org_id=org_id,
            site_id=site_id,
            user_id=user_id,
            episode_id=episode_id,
            column_id=column,
            guest_industry="manufacturing",
            occurred_at=when,
            duration_seconds=60,
            completed=True,
        )
    )
    session.flush()


def test_opted_out_profile_is_empty_and_flagged(
    client, session, auth_headers, org_id, site_id, user_id, episode_id
):
    now = datetime.now(timezone.utc)
    _seed(session, user_id, org_id, site_id, episode_id, now - timedelta(days=5))
    set_personalization_opt_out(session, user_id, True)
    session.commit()

    response = client.get(
        "/api/internal/podcast/listening-profile/" + str(user_id),
        headers=auth_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["opted_out"] is True
    assert body["columns"] == []
    assert body["guest_industry"] == {}
    assert body["total_plays"] == 0


def test_opted_out_response_carries_no_event_fields(
    client, session, auth_headers, org_id, site_id, user_id, episode_id
):
    """The empty payload must not leak a single-play record either."""
    now = datetime.now(timezone.utc)
    _seed(session, user_id, org_id, site_id, episode_id, now - timedelta(days=2))
    set_personalization_opt_out(session, user_id, True)
    session.commit()

    body = client.get(
        "/api/internal/podcast/listening-profile/" + str(user_id),
        headers=auth_headers,
    ).json()
    assert set(body) == {
        "user_id",
        "opted_out",
        "window_days",
        "window_start",
        "window_end",
        "columns",
        "guest_industry",
        "total_plays",
    }
    serialized = str(body)
    assert "episode_id" not in serialized
    assert "occurred_at" not in serialized
    assert "duration" not in serialized


def test_opted_out_profile_issues_no_query(session, user_id, monkeypatch):
    """Switched off means the events table is never read, not filtered."""
    from app.services import profile as profile_service

    set_personalization_opt_out(session, user_id, True)
    session.commit()

    calls = {"count": 0}
    real = session.execute

    def counting_execute(statement, *args, **kwargs):
        text = str(statement)
        if "listening_events" in text:
            calls["count"] += 1
        return real(statement, *args, **kwargs)

    monkeypatch.setattr(session, "execute", counting_execute)
    result = profile_service.build_profile(session, user_id, 90)
    assert result["opted_out"] is True
    assert calls["count"] == 0


def test_unknown_user_is_not_opted_out(
    client, session, auth_headers, user_id
):
    """No switch row means the platform default: personalization on."""
    body = client.get(
        "/api/internal/podcast/listening-profile/" + str(user_id),
        headers=auth_headers,
    ).json()
    assert body["opted_out"] is False
    assert body["columns"] == []

