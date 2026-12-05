"""End-to-end evidence run for retention and erasure on PostgreSQL 16.

Builds a fresh schema, creates day partitions exactly at the policy
boundaries (180 and 181 days back), records how many rows each holds, runs the
sweep and the erasure, then writes the before/after transcripts into
evidence/. All output is relative: no machine path is written.
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import func, select, text

from app.config import load_settings
from app.db import get_engine, get_session_factory
from app.jobs import retention
from app.models import (
    Base,
    ListeningEvent,
    ListeningProgress,
    PodcastSubscription,
)
from app.services import partitions
from app.services.erasure import erase_user

OUT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evidence"
)
ORG = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
SITE = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
EPISODE = uuid.UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")
LISTENER = uuid.UUID("dddddddd-dddd-dddd-dddd-dddddddddddd")
ERASED = uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")

# relkind 114 is ordinary table; it keeps partitioned indexes out of the list.
TABLES_SQL = (
    "SELECT c.relname FROM pg_inherits i "
    "JOIN pg_class c ON c.oid = i.inhrelid AND c.relkind = chr(114)"
)


def _write(name: str, lines: list[str]) -> None:
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, name)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


def _partition_rows(session, names: list[str]) -> list[str]:
    lines = []
    for name in names:
        count = session.execute(text("SELECT count(*) FROM " + name)).scalar_one()
        lines.append(name + " rows=" + str(int(count)))
    return lines


def _reset_schema(engine) -> None:
    """Drop every child table and the parent so the run is reproducible."""
    with engine.begin() as conn:
        for name in conn.execute(text(TABLES_SQL)).scalars().all():
            conn.execute(text("DROP TABLE IF EXISTS " + name + " CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS listening_events CASCADE"))
    Base.metadata.create_all(engine)
    partitions.attach_default_partition(engine)


def main() -> int:
    settings = load_settings()
    engine = get_engine(settings.database_url)
    _reset_schema(engine)

    today = date.today()
    days = [
        date.fromordinal(today.toordinal() - 181),
        date.fromordinal(today.toordinal() - 180),
        date.fromordinal(today.toordinal() - 90),
        date.fromordinal(today.toordinal() - 10),
    ]

    session = get_session_factory(settings.database_url)()
    try:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for day in days:
            partitions.ensure_day_partition(session.connection(), day)
            session.add(
                ListeningEvent(
                    org_id=ORG,
                    site_id=SITE,
                    user_id=LISTENER,
                    episode_id=EPISODE,
                    column_id="col-founder",
                    guest_industry="manufacturing",
                    occurred_at=datetime(
                        day.year, day.month, day.day, 9, tzinfo=timezone.utc
                    ),
                    duration_seconds=300,
                    completed=True,
                )
            )
        # Two more rows belong to the account that gets erased, so the erasure
        # transcript shows a real before/after delta on the partitioned table.
        for day in (days[1], days[3]):
            partitions.ensure_day_partition(session.connection(), day)
            session.add(
                ListeningEvent(
                    org_id=ORG,
                    site_id=SITE,
                    user_id=ERASED,
                    episode_id=EPISODE,
                    column_id="col-founder",
                    guest_industry="manufacturing",
                    occurred_at=datetime(
                        day.year, day.month, day.day, 11, tzinfo=timezone.utc
                    ),
                    duration_seconds=120,
                    completed=False,
                )
            )
        session.commit()

        before_names = partitions.list_partitions(engine)
        _write(
            "retention-before.txt",
            [
                "captured_at=" + stamp,
                "today=" + today.isoformat(),
                "retention_days=" + str(settings.event_retention_days),
                "partition_count=" + str(len(before_names)),
                "",
            ]
            + ["PARTITION " + n for n in before_names]
            + ["", "row_counts:"]
            + _partition_rows(session, before_names),
        )

        # Close the read transaction: the counts above hold ACCESS SHARE on
        # the child tables and DROP TABLE would wait for it forever.
        session.commit()

        report = retention.sweep(
            engine, settings.event_retention_days, today=today
        )
        after_names = partitions.list_partitions(engine)
        session.commit()
        _write(
            "retention-after.txt",
            [
                "captured_at=" + stamp,
                "today=" + today.isoformat(),
                "cutoff_date=" + report["cutoff_date"],
                "dropped=" + ",".join(report["dropped"]),
                "partition_count=" + str(len(after_names)),
                "",
            ]
            + ["PARTITION " + n for n in after_names]
            + ["", "row_counts:"]
            + _partition_rows(session, after_names),
        )

        session.add_all(
            [
                ListeningProgress(
                    org_id=ORG,
                    site_id=SITE,
                    user_id=ERASED,
                    episode_id=EPISODE,
                    position_seconds=120,
                    completed=False,
                    last_listened_at=datetime.now(timezone.utc),
                ),
                PodcastSubscription(
                    org_id=ORG,
                    site_id=SITE,
                    user_id=ERASED,
                    column_id="col-founder",
                    subscribed_at=datetime.now(timezone.utc),
                ),
            ]
        )
        session.commit()

        def count(model, where=None) -> int:
            stmt = select(func.count()).select_from(model)
            if where is not None:
                stmt = stmt.where(where)
            return int(session.execute(stmt).scalar_one())

        _write(
            "erasure-before.txt",
            [
                "captured_at=" + stamp,
                "listening_progress_rows=" + str(count(ListeningProgress)),
                "podcast_subscriptions_rows="
                + str(count(PodcastSubscription)),
                "listening_events_rows_with_user_id="
                + str(count(ListeningEvent, ListeningEvent.user_id.is_not(None))),
                "listening_events_rows_for_erased_user="
                + str(count(ListeningEvent, ListeningEvent.user_id == ERASED)),
                "listening_events_total=" + str(count(ListeningEvent)),
            ],
        )

        result = erase_user(session, ERASED, settings.audit_salt)
        session.commit()

        _write(
            "erasure-after.txt",
            [
                "captured_at=" + stamp,
                "listening_progress_rows=" + str(count(ListeningProgress)),
                "podcast_subscriptions_rows="
                + str(count(PodcastSubscription)),
                "listening_events_rows_with_user_id="
                + str(count(ListeningEvent, ListeningEvent.user_id.is_not(None))),
                "listening_events_rows_for_erased_user="
                + str(count(ListeningEvent, ListeningEvent.user_id == ERASED)),
                "listening_events_total=" + str(count(ListeningEvent)),
                "reported_progress_deleted=" + str(result["progress_deleted"]),
                "reported_subscriptions_deleted="
                + str(result["subscriptions_deleted"]),
                "reported_events_anonymized="
                + str(result["events_anonymized"]),
                "reported_partitions_touched="
                + str(result["partitions_touched"]),
            ],
        )

        bounds = session.execute(
            text(
                "SELECT child.relname, pg_get_expr(child.relpartbound, child.oid) "
                "FROM pg_inherits i "
                "JOIN pg_class child ON child.oid = i.inhrelid "
                "JOIN pg_class parent ON parent.oid = i.inhparent "
                "WHERE parent.relname = 'listening_events' AND child.relkind = chr(114) "
                "ORDER BY child.relname"
            )
        ).all()
        _write(
            "partition-bounds.txt",
            ["captured_at=" + stamp, ""]
            + [str(name) + " " + str(bound) for name, bound in bounds],
        )
        session.commit()

        print("RETENTION cutoff=" + report["cutoff_date"])
        print("DROPPED " + " ".join(report["dropped"]))
        print("KEPT " + " ".join(after_names))
        print("ERASURE progress=" + str(result["progress_deleted"]))
        print("ERASURE subscriptions=" + str(result["subscriptions_deleted"]))
        print("ERASURE events_anonymized=" + str(result["events_anonymized"]))
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
