"""Shared FastAPI dependencies: database session, principal, role guard."""

from __future__ import annotations

from typing import Annotated, Iterator

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session as DbSession
from sqlalchemy.orm import sessionmaker

from . import audit
from .auth import Principal, Role, resolve
from .config import Settings, settings as get_settings

_engine: Engine | None = None
_sessionmaker: sessionmaker[DbSession] | None = None


def engine() -> Engine:
    global _engine, _sessionmaker
    if _engine is None:
        cfg = get_settings()
        is_sqlite = cfg.db_url.startswith("sqlite")
        _engine = create_engine(
            cfg.db_url,
            future=True,
            # SQLite's default rejects a connection used from another thread,
            # and the job worker is another thread.
            connect_args={"check_same_thread": False} if is_sqlite else {},
            # A server database: Cloud SQL closes idle connections, so test
            # each one before use rather than fail the request that gets it.
            **({} if is_sqlite else {"pool_pre_ping": True, "pool_recycle": 1800}),
        )
        if is_sqlite:
            # WAL lets readers work while a long scoring run writes, which is
            # the whole reason SQLite is survivable here. Foreign keys are off
            # by default in SQLite and have to be asked for per connection.
            @event.listens_for(_engine, "connect")
            def _sqlite_pragmas(conn, _record):  # pragma: no cover - driver glue
                cur = conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.execute("PRAGMA busy_timeout=10000")
                cur.close()

        _sessionmaker = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def reset_engine() -> None:
    """Drop the cached engine. Used by tests, which point at a scratch file."""
    global _engine, _sessionmaker
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _sessionmaker = None


def db_session() -> Iterator[DbSession]:
    engine()
    assert _sessionmaker is not None
    session = _sessionmaker()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


Db = Annotated[DbSession, Depends(db_session)]
Config = Annotated[Settings, Depends(get_settings)]


def current_principal(request: Request, db: Db, cfg: Config) -> Principal:
    cookie = request.cookies.get(cfg.session_cookie)
    principal = resolve(db, cfg, cookie)
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in")
    return principal


Me = Annotated[Principal, Depends(current_principal)]


def require_role(*allowed: Role):
    """Dependency factory: 403 unless the caller holds one of `allowed`.

    This is the authorization boundary. It is deliberately a server-side
    dependency on the route and not a check the frontend performs -- the React
    app decides what to *render*, this decides what is permitted. Every denial
    is audited, so an attempt to reach another role's endpoint is visible.
    """

    allowed_set = frozenset(allowed)

    def guard(request: Request, db: Db, principal: Me) -> Principal:
        if not principal.has(*allowed_set):
            audit.record(
                db,
                request,
                action="access.denied",
                principal=principal,
                outcome="denied",
                path=request.url.path,
                method=request.method,
                required=sorted(r.value for r in allowed_set),
            )
            db.commit()
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"requires role: {' or '.join(sorted(r.value for r in allowed_set))}",
            )
        return principal

    return guard


BlacklistOwner = Annotated[Principal, Depends(require_role(Role.BLACKLIST_OWNER))]
AdmissionTeam = Annotated[Principal, Depends(require_role(Role.ADMISSION_TEAM))]
AnyRole = Annotated[
    Principal, Depends(require_role(Role.BLACKLIST_OWNER, Role.ADMISSION_TEAM))
]
