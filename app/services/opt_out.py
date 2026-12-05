"""The personalization switch.

Contract: get_personalization_opt_out(user_id) is the ONLY place the podcast
service reads the switch. Today it reads the local stub table
membership_opt_out; when the member centre (S2-IAM) ships the real endpoint
this function is the single call site to replace (see README, 对接点).

Fail-closed rule: if the switch cannot be read, the caller must behave as if
personalization were switched off. Returning True on an unreadable store is
deliberate - writing a personal profile on a guess is the expensive mistake,
skipping a profile for one beat is not.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MembershipOptOut


def get_personalization_opt_out(session: Session, user_id: uuid.UUID) -> bool:
    """Return True when this listener has switched personalization off.

    Unknown listeners (no row) are treated as opted in, which is the platform
    default. A read failure is propagated as True by the caller wrapper.
    """
    row = session.execute(
        select(MembershipOptOut.opted_out).where(
            MembershipOptOut.user_id == user_id
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    return bool(row)


def set_personalization_opt_out(
    session: Session, user_id: uuid.UUID, opted_out: bool
) -> None:
    """Stub writer used by tests and by the member-centre sync job."""
    row = session.get(MembershipOptOut, user_id)
    if row is None:
        session.add(MembershipOptOut(user_id=user_id, opted_out=opted_out))
    else:
        row.opted_out = opted_out
    session.flush()


def is_opted_out_safe(session: Session, user_id: uuid.UUID | None) -> bool:
    """Fail-closed wrapper: an anonymous beat counts as opted out.

    A beat with no user_id has no personal dimension by construction, and a
    switch that cannot be read must not be guessed in the permissive direction.
    """
    if user_id is None:
        return True
    try:
        return get_personalization_opt_out(session, user_id)
    except Exception:  # pragma: no cover - defensive
        session.rollback()
        return True
