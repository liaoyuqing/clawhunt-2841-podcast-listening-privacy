"""Seed a small demo dataset (fictional values only).

Creates three listeners, one of them with personalization switched off, and
listening beats across the retention boundary so the sweep has something to
drop. Used by the evidence run; safe to re-run (it clears its own rows).
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import load_settings  # noqa: E402
from app.db import get_engine, get_session_factory  # noqa: E402
from app.models import (
    ListeningEvent,
    ListeningProgress,
    PodcastSubscription,
)  # noqa: E402
from app.services import partitions  # noqa: E402
from app.services.opt_out import set_personalization_opt_out  # noqa: E402

ORG = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
SITE = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
EPISODE = uuid.UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")
LISTENERS = {
    "opt-in": uuid.UUID("dddddddd-dddd-dddd-dddd-dddddddddddd"),
    "opt-out": uuid.UUID("eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"),
    "erased": uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff"),
}


def main() -> int:
    settings = load_settings()
    engine = get_engine(settings.database_url)
    session = get_session_factory(settings.database_url)()
    today = date.today()
    try:
        for offset in (5, 40, 179, 180, 181, 200):
            day = date.fromordinal(today.toordinal() - offset)
            partitions.ensure_day_partition(session.connection(), day)
            for name, uid in LISTENERS.items():
                when = datetime(
                    day.year, day.month, day.day, 9, tzinfo=timezone.utc
                )
                session.add(
                    ListeningEvent(
                        org_id=ORG,
                        site_id=SITE,
                        user_id=uid,
                        episode_id=EPISODE,
                        column_id="col-founder",
                        guest_industry="manufacturing",
                        occurred_at=when,
                        duration_seconds=300,
                        completed=True,
                    )
                )
        set_personalization_opt_out(session, LISTENERS["opt-out"], True)
        session.add_all(
            [
                ListeningProgress(
                    org_id=ORG,
                    site_id=SITE,
                    user_id=LISTENERS["erased"],
                    episode_id=EPISODE,
                    position_seconds=120,
                    completed=False,
                    last_listened_at=datetime.now(timezone.utc),
                ),
                PodcastSubscription(
                    org_id=ORG,
                    site_id=SITE,
                    user_id=LISTENERS["erased"],
                    column_id="col-founder",
                    subscribed_at=datetime.now(timezone.utc),
                ),
            ]
        )
        session.commit()
        print("SEEDED listeners=3 days=6 per_listener=6")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
