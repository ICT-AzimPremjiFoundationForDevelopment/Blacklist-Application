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
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import engine_db
from .config import settings
from .deps import engine
from .models import Base
from .routes import auth_routes, cycles, files, review, runs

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
        title="Applicant Screening",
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
    app.include_router(cycles.router)

    @app.get("/api/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "auth_provider": cfg.auth_provider,
            "storage_backend": cfg.storage_backend,
        }

    dist = cfg.web_dist_path
    if dist is not None:
        _serve_web_app(app, dist)
    return app


def _serve_web_app(app: FastAPI, dist: Path) -> None:
    """Serve the built React app from the same origin as the API.

    Registered after every API route, so it only sees what they did not
    match. Any path that is not a file in the build gets index.html, because
    the app routes client-side (/review, /blacklist, /signin ...) and a
    reload on one of those must not 404.
    """
    root = dist.resolve()
    index = root / "index.html"

    # Vite fingerprints everything under assets/, so it can be cached for
    # good; index.html is what points at the current fingerprints, so never.
    if (root / "assets").is_dir():
        app.mount("/assets", _ImmutableStatic(directory=root / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def web_app(path: str):
        if path == "api" or path.startswith("api/"):
            # An unknown API path is a 404, not the app's HTML -- a client
            # parsing JSON should get an error it can read.
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
        if path:
            candidate = (root / path).resolve()
            if candidate.is_file() and candidate.is_relative_to(root):
                return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


class _ImmutableStatic(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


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
