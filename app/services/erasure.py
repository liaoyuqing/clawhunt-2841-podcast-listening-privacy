"""Account erasure (right to be forgotten).

What is destroyed, and how:

* listening_progress - HARD DELETE. A resume point is pure personal state with
  no analytic value; a soft-deleted row would keep the user_id alive.
* podcast_subscriptions - HARD DELETE, same reasoning.
* listening_events - user_id SET TO NULL on every row of the listener. The row
  itself survives the remaining retention window because it is part of the
  volume history, but it no longer points at a person. On PostgreSQL the
  update is issued partition by partition so no single statement spans the
  whole parent table.
* episode_daily_stats - UNTOUCHED. It never held an identifier.

Every erasure writes one anonymized audit row whose subject_ref is a salted
digest, never the identifier.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, text, update
from sqlalchemy.orm import Session

from app.models import (
    ListeningEvent,
    ListeningProgress,
    PodcastSubscription,
    PrivacyAuditLog,
)
from app.services import partitions


def subject_ref(user_id: uuid.UUID, salt: str) -> str:
    """Salted digest used as the audit subject."""
    digest = hashlib.sha256((salt + ":" + str(user_id)).encode("utf-8"))
    return digest.hexdigest()[:32]


def _anonymize_events(session: Session, user_id: uuid.UUID) -> tuple[int, int]:
    """Set user_id to NULL across the retained partitions.

    Returns (rows_touched, partitions_touched).
    """
    engine = session.get_bind()
    now = datetime.now(timezone.utc)
    total = 0
    touched = 0
    if engine.dialect.name == "postgresql":
        # session.connection() so partitions created in this transaction are
        # visible, and so every UPDATE shares the caller's transaction.
        for name in partitions.list_partitions(session.connection()):
            result = session.execute(
                text(
                    "UPDATE " + name + " SET user_id = NULL, updated_at = :now "
                    "WHERE user_id = :uid"
                ),
                {"now": now, "uid": user_id},
            )
            if result.rowcount:
                total += int(result.rowcount)
                touched += 1
    else:
        result = session.execute(
            update(ListeningEvent)
            .where(ListeningEvent.user_id == user_id)
            .values(user_id=None, updated_at=now)
        )
        total = int(result.rowcount or 0)
        touched = 1 if total else 0
    return total, touched


def erase_user(session: Session, user_id: uuid.UUID, salt: str) -> dict:
    """Erase one listener and return the counters the endpoint reports."""
    progress_deleted = (
        session.execute(
            delete(ListeningProgress).where(ListeningProgress.user_id == user_id)
        ).rowcount
        or 0
    )
    subs_deleted = (
        session.execute(
            delete(PodcastSubscription).where(
                PodcastSubscription.user_id == user_id
            )
        ).rowcount
        or 0
    )
    events_anonymized, partitions_touched = _anonymize_events(session, user_id)

    ref = subject_ref(user_id, salt)
    session.add(
        PrivacyAuditLog(
            action="account_erasure",
            subject_ref=ref,
            detail=(
                "progress="
                + str(progress_deleted)
                + ";subscriptions="
                + str(subs_deleted)
                + ";events_anonymized="
                + str(events_anonymized)
            ),
        )
    )
    session.flush()
    return {
        "user_id": user_id,
        "progress_deleted": int(progress_deleted),
        "subscriptions_deleted": int(subs_deleted),
        "events_anonymized": int(events_anonymized),
        "partitions_touched": int(partitions_touched),
        "audit_ref": ref,
    }
