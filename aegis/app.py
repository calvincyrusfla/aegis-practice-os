"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from aegis import __version__
from aegis.config import Settings, load_settings
from aegis.db import check_connection, make_engine
from aegis.web.auth_routes import install_error_handlers, router
from aegis.web.routers import include_all

STATIC_DIR = Path(__file__).resolve().parent / "web" / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the Aegis web application. A non-PostgreSQL database URL raises ValueError."""
    settings = settings if settings is not None else load_settings()
    engine = make_engine(settings.database_url) if settings.database_url else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if engine is not None:
                engine.dispose()

    app = FastAPI(title="Aegis Practice OS", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    install_error_handlers(app)

    @app.get("/health")
    def health() -> dict[str, str]:
        db_ok = engine is not None and check_connection(engine)
        return {
            "status": "ok",
            "db": "ok" if db_ok else "unreachable",
            "version": __version__,
            "edition": settings.edition,
        }

    app.include_router(router)
    include_all(app)
    # Mounted last so /health and /api routes win; html=True serves index.html at GET /.
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

    return app
