"""AC4: erasure removes progress and subscriptions and nulls user_id."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select, text

from app.models import (
    ListeningEvent,
    ListeningProgress,
    PodcastSubscription,
    PrivacyAuditLog,
)
from app.services import partitions
from app.services.erasure import erase_user, subject_ref


def _seed_all(session, org_id, site_id, user_id, episode_id):
    when = datetime(2026, 10, 1, 12, tzinfo=timezone.utc)
    partitions.ensure_day_partition(session.connection(), when.date())
    session.add_all(
        [
            ListeningEvent(
                org_id=org_id,
                site_id=site_id,
                user_id=user_id,
                episode_id=episode_id,
                column_id="col-founder",
                guest_industry="manufacturing",
                occurred_at=when,
                duration_seconds=120,
                completed=True,
            ),
            ListeningProgress(
                org_id=org_id,
                site_id=site_id,
                user_id=user_id,
                episode_id=episode_id,
                position_seconds=120,
                completed=True,
                last_listened_at=when,
            ),
            PodcastSubscription(
                org_id=org_id,
                site_id=site_id,
                user_id=user_id,
                column_id="col-founder",
                subscribed_at=when,
            ),
        ]
    )
    session.flush()


def _count(session, model, user_id):
    return session.execute(
        select(func.count()).select_from(model).where(model.user_id == user_id)
    ).scalar_one()


def test_erasure_deletes_progress_and_subscriptions(
    session, org_id, site_id, user_id, episode_id
):
    _seed_all(session, org_id, site_id, user_id, episode_id)
    assert _count(session, ListeningProgress, user_id) == 1
    assert _count(session, PodcastSubscription, user_id) == 1

    result = erase_user(session, user_id, "salt")
    session.flush()

    assert result["progress_deleted"] == 1
    assert result["subscriptions_deleted"] == 1
    assert _count(session, ListeningProgress, user_id) == 0
    assert _count(session, PodcastSubscription, user_id) == 0


def test_erasure_nulls_user_id_on_events(
    session, org_id, site_id, user_id, episode_id
):
    _seed_all(session, org_id, site_id, user_id, episode_id)
    assert _count(session, ListeningEvent, user_id) == 1

    result = erase_user(session, user_id, "salt")
    session.flush()

    assert result["events_anonymized"] == 1
    assert _count(session, ListeningEvent, user_id) == 0
    total = session.execute(
        select(func.count()).select_from(ListeningEvent)
    ).scalar_one()
    assert total == 1, "the anonymized row must survive its retention window"


def test_erasure_writes_only_anonymized_audit(
    session, org_id, site_id, user_id, episode_id
):
    _seed_all(session, org_id, site_id, user_id, episode_id)
    result = erase_user(session, user_id, "salt")
    session.flush()

    audit = session.execute(select(PrivacyAuditLog)).scalar_one()
    assert audit.action == "account_erasure"
    assert audit.subject_ref == subject_ref(user_id, "salt")
    assert str(user_id) not in audit.subject_ref
    assert str(user_id) not in audit.detail


def test_erasure_leaves_daily_stats_untouched(
    session, org_id, site_id, user_id, episode_id
):
    """The aggregate never held an identifier, so it must not change."""
    from app.models import EpisodeDailyStat

    _seed_all(session, org_id, site_id, user_id, episode_id)
    session.add(
        EpisodeDailyStat(
            org_id=org_id,
            site_id=site_id,
            episode_id=episode_id,
            stat_date=datetime(2026, 10, 1).date(),
            play_count=7,
            completed_count=3,
            listened_seconds=600,
        )
    )
    session.flush()
    erase_user(session, user_id, "salt")
    session.flush()

    stat = session.execute(select(EpisodeDailyStat)).scalar_one()
    assert stat.play_count == 7


def test_erasure_is_idempotent(
    session, org_id, site_id, user_id, episode_id
):
    _seed_all(session, org_id, site_id, user_id, episode_id)
    first = erase_user(session, user_id, "salt")
    second = erase_user(session, user_id, "salt")
    session.flush()
    assert first["progress_deleted"] == 1
    assert second["progress_deleted"] == 0
    assert second["subscriptions_deleted"] == 0
    assert second["events_anonymized"] == 0


def test_erasure_endpoint_returns_counters(
    client, session, auth_headers, org_id, site_id, user_id, episode_id
):
    _seed_all(session, org_id, site_id, user_id, episode_id)
    session.commit()
    response = client.post(
        "/internal/podcast/users/" + str(user_id) + "/erase",
        headers=auth_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["progress_deleted"] == 1
    assert body["subscriptions_deleted"] == 1
    assert body["events_anonymized"] == 1
    assert str(user_id) not in body["audit_ref"]


def test_erasure_endpoint_requires_token(client, user_id):
    response = client.post("/internal/podcast/users/" + str(user_id) + "/erase")
    assert response.status_code == 401

