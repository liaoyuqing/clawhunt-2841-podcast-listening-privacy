"""Before/after row counts for one account erasure (evidence run).

Uses the listener seeded under the key "erased" and writes
evidence/erasure-before.txt and evidence/erasure-after.txt. Counting happens
through the public service helpers so the numbers match what the endpoint
reports.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import func, select  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.db import get_engine, get_session_factory  # noqa: E402
from app.models import (
    ListeningEvent,
    ListeningProgress,
    PodcastSubscription,
    PrivacyAuditLog,
)  # noqa: E402
from app.services.erasure import erase_user  # noqa: E402

OUT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evidence"
)


def _write(name: str, lines: list[str]) -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, name), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


def _counts(session, user_id) -> list[str]:
    def one(model):
        return int(
            session.execute(
                select(func.count()).select_from(model).where(model.user_id == user_id)
            ).scalar_one()
        )

    return [
        "listening_progress_rows=" + str(one(ListeningProgress)),
        "podcast_subscriptions_rows=" + str(one(PodcastSubscription)),
        "listening_events_rows_with_user_id=" + str(one(ListeningEvent)),
    ]


def main() -> int:
    import uuid

    settings = load_settings()
    engine = get_engine(settings.database_url)
    session = get_session_factory(settings.database_url)()
    user_id = uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        before = _counts(session, user_id)
        _write("erasure-before.txt", ["captured_at=" + stamp] + before)

        result = erase_user(session, user_id, settings.audit_salt)
        session.commit()

        after = _counts(session, user_id)
        audit = session.execute(
            select(func.count()).select_from(PrivacyAuditLog)
        ).scalar_one()
        _write(
            "erasure-after.txt",
            ["captured_at=" + stamp]
            + after
            + [
                "erasure_reported_progress=" + str(result["progress_deleted"]),
                "erasure_reported_subscriptions="
                + str(result["subscriptions_deleted"]),
                "erasure_reported_events=" + str(result["events_anonymized"]),
                "audit_rows=" + str(int(audit)),
            ],
        )
        print("ERASURE before=" + " ".join(before))
        print("ERASURE after=" + " ".join(after))
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
