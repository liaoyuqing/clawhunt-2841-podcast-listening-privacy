"""Test harness.

Two backends are supported:

* PostgreSQL 16 (the delivery target). Used when TEST_DATABASE_URL is set;
  exercises real declarative partitioning and per-partition DROP semantics.
* SQLite (fast local smoke run, no partitioning). Used otherwise.

Tests that require real partitions are marked pg_only and skip cleanly on
SQLite instead of pretending to pass.
"""

from __future__ import annotations

import os
import uuid

import pytest

os.environ.setdefault("PODCAST_INTERNAL_TOKEN", "test-internal-token")
os.environ.setdefault("PODCAST_EVENT_RETENTION_DAYS", "180")
os.environ.setdefault("PODCAST_PROFILE_WINDOW_DAYS", "90")

from sqlalchemy import create_engine, event, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.db import get_engine  # noqa: E402
from app.models import Base, ListeningEvent  # noqa: E402
from app.services import partitions  # noqa: E402

PG_URL = os.environ.get("TEST_DATABASE_URL", "").strip()
SQLITE_URL = "sqlite+pysqlite:///:memory:"


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "pg_only: requires PostgreSQL declarative partitioning"
    )


def _drop_everything(engine) -> None:
    """Remove prior objects so every test starts from a clean schema."""
    if engine.dialect.name == "postgresql":
        # relkind 'r' keeps index children out: a partitioned index also shows
        # up in pg_inherits, and "DROP TABLE" on one is an error.
        with engine.begin() as conn:
            rows = conn.execute(
                text(
                    "SELECT c.relname FROM pg_inherits i "
                    "JOIN pg_class c ON c.oid = i.inhrelid "
                    "WHERE c.relkind = 'r'"
                )
            ).scalars().all()
            for name in rows:
                conn.execute(text("DROP TABLE IF EXISTS " + name + " CASCADE"))
            conn.execute(text("DROP TABLE IF EXISTS listening_events CASCADE"))
            conn.execute(text("DROP TABLE IF EXISTS listening_events_default CASCADE"))
    Base.metadata.drop_all(engine)


def _build_schema(engine) -> None:
    """Create the parent tables; per-day children are made on demand."""
    Base.metadata.create_all(engine)


def session_factory_for(engine):
    """Session factory bound to a given engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture(scope="session")
def engine(pg_available):
    """Session-scoped engine: PostgreSQL when configured, SQLite otherwise."""
    url = PG_URL or SQLITE_URL
    if url.startswith("sqlite"):
        eng = create_engine(
            url,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    else:
        eng = get_engine(url)
    _drop_everything(eng)
    _build_schema(eng)
    yield eng
    _drop_everything(eng)
    eng.dispose()


@pytest.fixture(scope="session")
def pg_available() -> bool:
    return bool(PG_URL)


def _install_partition_hook(sess) -> None:
    """Create the daily child partition before a raw event insert lands.

    Tests that post through the ingest service get this for free; tests that
    add ORM rows directly need the hook, otherwise PostgreSQL rejects the
    insert with 'no partition of relation ... found for row'. The DDL uses its
    own transaction on the engine, before the test transaction takes locks.
    """

    @event.listens_for(sess, "before_flush")
    def _ensure_partitions(session_, _flush_ctx, _instances):  # pragma: no cover
        bind = session_.get_bind()
        if bind.dialect.name != "postgresql":
            return
        days = set()
        for obj in session_.new:
            if isinstance(obj, ListeningEvent) and obj.occurred_at is not None:
                days.add(obj.occurred_at.date())
        for day in days:
            # Same transaction as the insert: the child table and the row are
            # committed or rolled back together.
            partitions.ensure_day_partition(session_.connection(), day)


@pytest.fixture()
def session(engine):
    """Per-test session; the schema is reset before every test."""
    _drop_everything(engine)
    _build_schema(engine)
    sess = session_factory_for(engine)()
    _install_partition_hook(sess)
    try:
        yield sess
    finally:
        sess.rollback()
        sess.close()


@pytest.fixture()
def is_pg(engine) -> bool:
    return engine.dialect.name == "postgresql"


@pytest.fixture()
def org_id() -> uuid.UUID:
    return uuid.UUID("11111111-1111-1111-1111-111111111111")


@pytest.fixture()
def site_id() -> uuid.UUID:
    return uuid.UUID("22222222-2222-2222-2222-222222222222")


@pytest.fixture()
def user_id() -> uuid.UUID:
    return uuid.UUID("33333333-3333-3333-3333-333333333333")


@pytest.fixture()
def episode_id() -> uuid.UUID:
    return uuid.UUID("44444444-4444-4444-4444-444444444444")


@pytest.fixture()
def client(engine, auth_headers):
    """FastAPI test client wired to the test engine."""
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        database_url=str(engine.url),
        event_retention_days=180,
        profile_window_days=90,
        internal_token="test-internal-token",
        audit_salt="test-salt",
    )
    app = create_app()
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory_for(engine)
    app.state.internal_token = settings.internal_token
    return TestClient(app)


@pytest.fixture()
def auth_headers() -> dict:
    return {"X-Internal-Token": "test-internal-token"}
