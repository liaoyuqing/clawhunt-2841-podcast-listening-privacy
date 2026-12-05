"""Internal service endpoints.

Every route here depends on require_internal_token; there is no anonymous
route in this router.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db import get_session_factory
from app.schemas import (
    EraseOut,
    ListeningEventIn,
    ListeningEventOut,
    ListeningProfileOut,
)
from app.security import require_internal_token
from app.services import erasure, ingest, profile

router = APIRouter(
    prefix="/internal/podcast",
    tags=["internal"],
    dependencies=[Depends(require_internal_token)],
)


def get_session(request: Request) -> Session:
    """Per-request session from the app-wide factory."""
    factory = request.app.state.session_factory
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/events", response_model=ListeningEventOut)
def post_event(
    payload: ListeningEventIn, request: Request, session: Session = Depends(get_session)
) -> ListeningEventOut:
    """Record one listening beat.

    Always counts toward episode_daily_stats; the personal dimension is
    skipped when the listener has personalization switched off.
    """
    result = ingest.record_listening(session, payload)
    return ListeningEventOut(
        accepted=result["accepted"],
        counted_in_daily_stats=result["counted_in_daily_stats"],
        identity_retained=result["identity_retained"],
        opted_out=result["opted_out"],
        stat_date=result["stat_date"],
    )


@router.get(
    "/listening-profile/{user_id}", response_model=ListeningProfileOut
)
def get_listening_profile(
    user_id: uuid.UUID, request: Request, session: Session = Depends(get_session)
) -> ListeningProfileOut:
    """Personal-dimension export, last N days, aggregates only."""
    settings = request.app.state.settings
    data = profile.build_profile(
        session, user_id, settings.profile_window_days
    )
    return ListeningProfileOut(**data)


@router.post("/users/{user_id}/erase", response_model=EraseOut)
def erase_user(
    user_id: uuid.UUID, request: Request, session: Session = Depends(get_session)
) -> EraseOut:
    """Erase one listener's personal records (account deletion)."""
    settings = request.app.state.settings
    result = erasure.erase_user(session, user_id, settings.audit_salt)
    return EraseOut(**result)


@router.get("/retention/preview")
def retention_preview(request: Request, session: Session = Depends(get_session)):
    """Report which partitions the next sweep would drop (read-only)."""
    from app.jobs import retention
    from app.services import partitions

    settings = request.app.state.settings
    engine = session.get_bind()
    cutoff = retention.cutoff_day(
        datetime.now(timezone.utc).date(), settings.event_retention_days
    )
    names = partitions.list_partitions(engine)
    expired = retention.expired_partitions(names, cutoff)
    return {
        "cutoff_date": cutoff.isoformat(),
        "retention_days": settings.event_retention_days,
        "would_drop": expired,
        "kept": len(names) - len(expired),
    }
