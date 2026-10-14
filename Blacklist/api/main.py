"""FastAPI application.

Pinned environment, the API's own tables, identity and storage behind
swappable ports, role-guarded upload/list/download/preview with every action
audited, queued scoring runs with progress, and the shared review queue where
outcomes are recorded.

The worker is a separate process -- `python -m api.worker` -- because scoring
takes minutes.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from . import engine_db
from .config import settings
from .deps import engine
from .models import Base
from .routes import auth_routes, files, review, runs

log = logging.getLogger("namematch.api")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # Settings are read at startup, not import, so a test that points the
    # database elsewhere gets the engine's schema asserted there.
    engine_db.ensure_engine_schema(settings().db_url)
    yield


def create_app() -> FastAPI:
    cfg = settings()

    problems = cfg.check_production()
    if problems:
        for problem in problems:
            log.error("INSECURE CONFIGURATION: %s", problem)
        raise RuntimeError(
            "refusing to start with an insecure configuration:\n  - "
            + "\n  - ".join(problems)
        )

    app = FastAPI(
        title="Blacklist match review",
        version="0.2.0",
        description=(
            "Upload a reference blacklist and new admissions, score them, and "
            "review flagged pairs. Access is role-restricted: 'Blacklist "
            "Owner' owns the reference list, 'Admission Team' submits "
            "admissions and adjudicates matches."
        ),
        lifespan=_lifespan,
    )

    # Credentialed CORS cannot use a wildcard origin, and the session cookie
    # is the credential, so origins are listed explicitly.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["*"],
    )
    # Used only to hold the transient OIDC state and PKCE verifier between the
    # redirect and the callback. The authenticated session is a server-side
    # row addressed by its own cookie -- see auth/session.py.
    app.add_middleware(
        SessionMiddleware,
        secret_key=cfg.session_secret,
        session_cookie="nm_oauth",
        https_only=cfg.session_cookie_secure,
        same_site="lax",
        max_age=600,
    )

    app.include_router(auth_routes.router)
    app.include_router(files.router)
    app.include_router(runs.router)
    app.include_router(review.router)

    @app.get("/api/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "auth_provider": cfg.auth_provider,
            "storage_backend": cfg.storage_backend,
        }

    return app


def create_schema() -> None:
    """Create the API's own tables.

    Alembic owns migrations from here on; this exists so a fresh checkout and
    the test suite can get a database without a migration run. It touches only
    the tables defined in models.py -- the engine's tables are created by
    namematch.db on its own connections.
    """
    Base.metadata.create_all(engine())
    engine_db.ensure_engine_schema(settings().db_url)


app = create_app()
