"""Internal service credential check.

The podcast endpoints are service-to-service only; no end user ever calls
them. The shared token comes from PODCAST_INTERNAL_TOKEN and is compared in
constant time. A missing header, a wrong value and an unconfigured service
all produce the same 401 body so a caller cannot tell them apart.
"""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException, Request, status


def _configured_token(request: Request) -> str:
    """Token from the app settings, or empty when unavailable."""
    return getattr(request.app.state, "internal_token", "") or ""


async def require_internal_token(
    request: Request, x_internal_token: str | None = Header(default=None)
) -> None:
    """FastAPI dependency guarding every /api/internal route."""
    expected = _configured_token(request)
    presented = x_internal_token or ""
    if not expected:
        # Fail closed: an unconfigured service must not accept anything.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="internal credential required",
        )
    if not hmac.compare_digest(presented, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="internal credential required",
        )
