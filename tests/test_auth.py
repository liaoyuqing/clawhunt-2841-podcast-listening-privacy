"""Internal service credential gate."""

from __future__ import annotations


def test_missing_header_returns_401(client, user_id):
    response = client.get("/api/internal/podcast/listening-profile/" + str(user_id))
    assert response.status_code == 401
    assert "internal credential" in response.json()["detail"]


def test_wrong_token_returns_401(client, user_id):
    response = client.get(
        "/api/internal/podcast/listening-profile/" + str(user_id),
        headers={"X-Internal-Token": "not-the-token"},
    )
    assert response.status_code == 401


def test_unconfigured_service_fails_closed(client, user_id):
    """An empty expected token must never match an empty presented token."""
    client.app.state.internal_token = ""
    response = client.get(
        "/api/internal/podcast/listening-profile/" + str(user_id),
        headers={"X-Internal-Token": ""},
    )
    assert response.status_code == 401


def test_ingest_requires_token(client, org_id, site_id, user_id, episode_id):
    payload = {
        "org_id": str(org_id),
        "site_id": str(site_id),
        "user_id": str(user_id),
        "episode_id": str(episode_id),
        "column_id": "col-founder",
        "occurred_at": "2026-10-01T10:00:00Z",
        "duration_seconds": 120,
        "completed": False,
    }
    assert client.post("/internal/podcast/events", json=payload).status_code == 401

