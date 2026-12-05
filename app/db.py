"""Engine and session plumbing.

The service runs on PostgreSQL 16 in production. A SQLite file is accepted
for local smoke runs, but the partition-retention path is PostgreSQL-only and
the tests that exercise it are marked accordingly (see README).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

_ENGINES: dict[str, Engine] = {}
_FACTORIES: dict[str, sessionmaker] = {}


def is_postgres(engine: Engine) -> bool:
    """True when the engine talks to PostgreSQL."""
    return engine.dialect.name == "postgresql"


def get_engine(url: str) -> Engine:
    """Return a cached engine for the given URL."""
    engine = _ENGINES.get(url)
    if engine is None:
        kwargs: dict = {"future": True, "pool_pre_ping": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        else:
            kwargs["pool_size"] = 5
            kwargs["max_overflow"] = 5
        engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            @event.listens_for(engine, "connect")
            def _fk_on(dbapi_conn, _record):  # pragma: no cover - driver hook
                cursor = dbapi_conn.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

        _ENGINES[url] = engine
    return engine


def get_session_factory(url: str) -> sessionmaker:
    """Return a cached session factory for the given URL."""
    factory = _FACTORIES.get(url)
    if factory is None:
        factory = sessionmaker(
            bind=get_engine(url), autoflush=False, expire_on_commit=False
        )
        _FACTORIES[url] = factory
    return factory


@contextmanager
def session_scope(url: str) -> Iterator[Session]:
    """Commit on success, roll back on error."""
    session = get_session_factory(url)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
