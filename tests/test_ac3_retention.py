"""AC3: after the sweep, the 181-day-old partition is gone and the
180-day one survives."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest

from app.jobs import retention
from app.models import ListeningEvent
from app.services import partitions


def _day_at_offset(reference: date, days_ago: int) -> date:
    return date.fromordinal(reference.toordinal() - days_ago)


def _insert(session, org_id, site_id, episode_id, when):
    session.add(
        ListeningEvent(
            org_id=org_id,
            site_id=site_id,
            user_id=None,
            episode_id=episode_id,
            column_id="col-founder",
            guest_industry="manufacturing",
            occurred_at=when,
            duration_seconds=60,
            completed=False,
        )
    )
    session.flush()


def test_cutoff_day_arithmetic():
    reference = date(2026, 12, 5)
    assert retention.cutoff_day(reference, 180) == date(2026, 6, 8)
    assert retention.cutoff_day(reference, 1) == date(2026, 12, 4)
    assert retention.cutoff_day(date(2026, 1, 1), 1) == date(2025, 12, 31)


def test_expired_partitions_boundary():
    names = [
        "listening_events_20260605",
        "listening_events_20260607",
        "listening_events_20260608",
        "listening_events_20260609",
    ]
    expired = retention.expired_partitions(names, date(2026, 6, 8))
    assert expired == [
        "listening_events_20260605",
        "listening_events_20260607",
    ]


def test_lookalike_tables_are_never_dropped():
    names = ["listening_events_archive", "listening_events_2026060"]
    assert retention.expired_partitions(names, date(2026, 6, 8)) == []


def test_drop_rejects_unexpected_names(engine):
    with pytest.raises(ValueError):
        partitions.drop_partition(engine, "episode_daily_stats")


@pytest.mark.pg_only
def test_sweep_drops_181_day_partition_and_keeps_180(
    engine, session, org_id, site_id, episode_id
):
    if engine.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL declarative partitioning")

    reference = date(2026, 12, 5)
    day_181 = _day_at_offset(reference, 181)
    day_180 = _day_at_offset(reference, 180)
    day_10 = _day_at_offset(reference, 10)

    for day in (day_181, day_180, day_10):
        partitions.ensure_day_partition(session.connection(), day)
        _insert(
            session,
            org_id,
            site_id,
            episode_id,
            datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc),
        )
    session.commit()

    before = partitions.list_partitions(engine)
    assert partitions.partition_name(day_181) in before
    assert partitions.partition_name(day_180) in before

    report = retention.sweep(engine, 180, today=reference)
    after = partitions.list_partitions(engine)

    assert report["cutoff_date"] == "2026-06-08"
    assert partitions.partition_name(day_181) not in after
    assert partitions.partition_name(day_180) in after
    assert partitions.partition_name(day_10) in after


@pytest.mark.pg_only
def test_sweep_is_idempotent(engine, session, org_id, site_id, episode_id):
    if engine.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL declarative partitioning")

    reference = date(2026, 12, 5)
    day_200 = _day_at_offset(reference, 200)
    partitions.ensure_day_partition(session.connection(), day_200)
    _insert(
        session,
        org_id,
        site_id,
        episode_id,
        datetime(day_200.year, day_200.month, day_200.day, 3, tzinfo=timezone.utc),
    )
    session.commit()

    first = retention.sweep(engine, 180, today=reference)
    second = retention.sweep(engine, 180, today=reference)
    assert len(first["dropped"]) >= 1
    assert second["dropped"] == []


@pytest.mark.pg_only
def test_dry_run_drops_nothing(engine, session, org_id, site_id, episode_id):
    if engine.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL declarative partitioning")

    reference = date(2026, 12, 5)
    day_200 = _day_at_offset(reference, 200)
    partitions.ensure_day_partition(session.connection(), day_200)
    _insert(
        session,
        org_id,
        site_id,
        episode_id,
        datetime(day_200.year, day_200.month, day_200.day, 3, tzinfo=timezone.utc),
    )
    session.commit()

    report = retention.sweep(engine, 180, today=reference, dry_run=True)
    assert report["dropped"] == []
    assert partitions.partition_name(day_200) in report["would_drop"]
    assert partitions.partition_name(day_200) in partitions.list_partitions(engine)


def test_sweep_on_non_partitioned_engine_reports_nothing(session):
    """SQLite has no partitions; the job must not claim it dropped any."""
    engine = session.get_bind()
    report = retention.sweep(engine, 180, today=date(2026, 12, 5))
    assert report["dropped"] == []


def test_retention_cli_reports_cutoff(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "sqlite+pysqlite:///:memory:")
    monkeypatch.setenv("PODCAST_EVENT_RETENTION_DAYS", "180")
    monkeypatch.setenv("PODCAST_PROFILE_WINDOW_DAYS", "90")
    monkeypatch.setenv("PODCAST_INTERNAL_TOKEN", "token-value")
    code = retention.main(["--dry-run", "--today", "2026-12-05"])
    assert code == 0
    out = capsys.readouterr().out
    assert "RETENTION cutoff=2026-06-08" in out
    assert "retention_days=180" in out

