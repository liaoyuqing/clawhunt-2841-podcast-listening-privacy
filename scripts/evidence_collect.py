"""Collect the partition and row-count evidence quoted in the delivery notes.

Writes plain UTF-8 text to evidence/. Every path in the output is relative,
so the artifacts contain no machine-specific location.
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import func, select, text  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.db import get_engine, get_session_factory  # noqa: E402
from app.models import (
    ListeningEvent,
    ListeningProgress,
    PodcastSubscription,
)  # noqa: E402
from app.services import partitions  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evidence")


def _write(name: str, lines: list[str]) -> str:
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
    return name


def main() -> int:
    settings = load_settings()
    engine = get_engine(settings.database_url)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    names = partitions.list_partitions(engine)
    _write(
        "partitions-after.txt",
        ["captured_at=" + stamp, "partition_count=" + str(len(names)), ""]
        + ["PARTITION " + name for name in names],
    )

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT child.relname, pg_get_expr(child.relpartbound, child.oid) "
                "FROM pg_inherits i "
                "JOIN pg_class child ON child.oid = i.inhrelid "
                "JOIN pg_class parent ON parent.oid = i.inhparent "
                "WHERE parent.relname = :parent AND child.relkind = 'r' "
                "ORDER BY child.relname"
            ),
            {"parent": "listening_events"},
        ).all()
    _write(
        "partitions-bounds.txt",
        ["captured_at=" + stamp, ""]
        + [name + " " + str(bound) for name, bound in rows],
    )

    session = get_session_factory(settings.database_url)()
    try:
        def count(model, where=None):
            stmt = select(func.count()).select_from(model)
            if where is not None:
                stmt = stmt.where(where)
            return int(session.execute(stmt).scalar_one())

        lines = [
            "captured_at=" + stamp,
            "listening_events_total=" + str(count(ListeningEvent)),
            "listening_events_with_user="
            + str(count(ListeningEvent, ListeningEvent.user_id.is_not(None))),
            "listening_progress_total=" + str(count(ListeningProgress)),
            "podcast_subscriptions_total=" + str(count(PodcastSubscription)),
        ]
    finally:
        session.close()
    _write("row-counts.txt", lines)
    print("EVIDENCE written to evidence/ (3 files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
