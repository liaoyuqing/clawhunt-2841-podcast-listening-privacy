"""FastAPI application factory.

Start-up is intentionally fail-fast: load_settings raises ConfigError and the
process exits instead of serving with an unvalidated retention window or a
missing internal token.
"""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import ConfigError, load_settings
from app.db import get_engine, get_session_factory
from app.models import Base
from app.routers import internal


def _prepare_schema(engine) -> None:
    """Create tables that are not partitions; partitions are per-day."""
    Base.metadata.create_all(engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Validate configuration, then build engine and session factory."""
    settings = load_settings()
    engine = get_engine(settings.database_url)
    _prepare_schema(engine)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = get_session_factory(settings.database_url)
    app.state.internal_token = settings.internal_token
    yield
    engine.dispose()


def create_app() -> FastAPI:
    """Build the application."""
    app = FastAPI(
        title="Podcast listening privacy service",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.include_router(internal.router)
    app.include_router(internal.router, prefix="/api")

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    return app


app = create_app()


def main() -> int:  # pragma: no cover - CLI entry
    """Run the service; refuses to boot on a bad configuration."""
    import uvicorn

    try:
        load_settings()
    except ConfigError as exc:
        print("CONFIG_ERROR " + str(exc), file=sys.stderr)
        return 2
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
