"""Daily partition management for listening_events.

Choice of granularity: ONE PARTITION PER CALENDAR DAY.

Why daily rather than monthly:

* The retention rule is 180 days and the sweep runs every day. With daily
  partitions the sweep can drop exactly the days that fell out of the window,
  so at most one day of over-retention ever exists at the boundary. A monthly
  partition would keep the first days of an expired month alive for up to 30
  extra days, which directly contradicts the stated retention.
* The profile export reads a rolling 90-day window. Daily partitions let the
  planner prune to roughly 90 partitions and, on a partial index, keep the
  scan proportional to the window instead of the whole table.
* The cost is catalog size: about 365 child tables per year. That is well
  inside PostgreSQL's comfortable range and each DROP is a catalog operation,
  not a row scan.

The partition name is deterministic: listening_events_YYYYMMDD. That name is
the contract the retention job relies on; a rename would orphan a partition
from the sweep.

Partition bounds are [day 00:00Z, next day 00:00Z).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session

from app.db import is_postgres

PARTITION_PREFIX = "listening_events_"
_PARENT_TABLE = "listening_events"


def partition_name(day: date) -> str:
    """Deterministic child-table name for one calendar day."""
    return PARTITION_PREFIX + day.strftime("%Y%m%d")


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """Half-open UTC bounds of one day."""
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def _ddl(bind, statement: str) -> None:
    """Run one DDL statement on an Engine or on an already-open Connection.

    Passing a Connection (session.connection()) keeps the DDL in the caller's
    transaction, which avoids taking a second pooled connection while the
    first one already holds locks.
    """
    if isinstance(bind, Connection):
        bind.execute(text(statement))
        return
    with bind.begin() as conn:
        conn.execute(text(statement))


def ensure_day_partition(bind, day: date) -> str | None:
    """Create the daily child table if it does not exist.

    bind may be an Engine or a Connection. Returns the partition name, or None
    when the engine is not PostgreSQL (SQLite has no declarative partitioning;
    there the parent table simply holds every row).
    """
    engine = bind.engine if isinstance(bind, Connection) else bind
    if not is_postgres(engine):
        return None
    name = partition_name(day)
    start, end = day_bounds(day)
    stmt = (
        "CREATE TABLE IF NOT EXISTS "
        + name
        + " PARTITION OF "
        + _PARENT_TABLE
        + " FOR VALUES FROM ('"
        + start.isoformat(sep=" ")
        + "') TO ('"
        + end.isoformat(sep=" ")
        + "')"
    )
    _ddl(bind, stmt)
    return name


def list_partitions(bind) -> list[str]:
    """Child tables of listening_events, ordered by name.

    Accepts an Engine or a Connection. Pass session.connection() when the
    partitions were created inside an open transaction, otherwise a fresh
    connection would not see them yet.

    Uses pg_inherits so only real partitions are returned, not lookalike
    tables that merely share the prefix.
    """
    engine = bind.engine if isinstance(bind, Connection) else bind
    if not is_postgres(engine):
        return []
    stmt = text(
        "SELECT c.relname "
        "FROM pg_inherits i "
        "JOIN pg_class c ON c.oid = i.inhrelid "
        "JOIN pg_class p ON p.oid = i.inhparent "
        "WHERE p.relname = :parent AND c.relkind = 'r' "
        "ORDER BY c.relname"
    )
    if isinstance(bind, Connection):
        rows = bind.execute(stmt, {"parent": _PARENT_TABLE}).scalars().all()
    else:
        with bind.connect() as conn:
            rows = conn.execute(stmt, {"parent": _PARENT_TABLE}).scalars().all()
    return list(rows)


def parse_partition_day(name: str) -> date | None:
    """Extract the calendar day encoded in a partition name."""
    if not name.startswith(PARTITION_PREFIX):
        return None
    suffix = name[len(PARTITION_PREFIX):]
    if len(suffix) != 8 or not suffix.isdigit():
        return None
    try:
        return date(int(suffix[0:4]), int(suffix[4:6]), int(suffix[6:8]))
    except ValueError:
        return None


def drop_partition(engine: Engine, name: str) -> None:
    """Drop one child table by name.

    The name is validated against the deterministic pattern before it reaches
    the DDL statement, so a catalog value can never smuggle SQL into the
    statement.
    """
    if parse_partition_day(name) is None:
        raise ValueError("refusing to drop unexpected table name: " + name)
    _ddl(engine, "DROP TABLE IF EXISTS " + name)


def attach_default_partition(engine: Engine) -> None:
    """Create a catch-all partition so stray timestamps never fail ingest."""
    if not is_postgres(engine):
        return
    _ddl(
        engine,
        "CREATE TABLE IF NOT EXISTS "
        + _PARENT_TABLE
        + "_default PARTITION OF "
        + _PARENT_TABLE
        + " DEFAULT",
    )


def ensure_month_of_partitions(engine: Engine, anchor: date) -> list[str]:
    """Create every day of the month containing anchor (test helper)."""
    created: list[str] = []
    first = anchor.replace(day=1)
    day = first
    while day.month == first.month:
        name = ensure_day_partition(engine, day)
        if name:
            created.append(name)
        day += timedelta(days=1)
    return created


def new_id() -> uuid.UUID:
    """Convenience for callers building ad-hoc rows."""
    return uuid.uuid4()


def session_engine(session: Session) -> Engine:
    """Engine behind a session, for helpers that need DDL."""
    return session.get_bind()  # type: ignore[return-value]
