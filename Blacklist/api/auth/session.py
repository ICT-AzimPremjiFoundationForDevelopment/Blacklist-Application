"""Server-side sessions, addressed by a signed opaque cookie.

The cookie carries a session id and nothing else. It is signed so a tampered
or forged id is rejected before it reaches the database, and the row it points
at is what actually authorises the request -- so logout, expiry and an
administrator ending every session after a directory change all work.
"""

from __future__ import annotations

import datetime as dt
import secrets

from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import select, update
from sqlalchemy.orm import Session as DbSession

from ..config import Settings
from ..models import AppUser, Session, utcnow
from .base import Principal, Role

__all__ = ["issue", "resolve", "revoke", "revoke_all_for", "purge_expired", "select_role"]

_SALT = "namematch-session-v1"


def _serializer(settings: Settings) -> URLSafeSerializer:
    return URLSafeSerializer(settings.session_secret, salt=_SALT)


def issue(
    db: DbSession,
    settings: Settings,
    principal: Principal,
    *,
    acting_as: Role | None = None,
) -> str:
    """Create a session row for `principal` and return the cookie value.

    `acting_as` is the single role the session may use. Pass None for a user
    entitled to more than one, which issues an inert session -- it identifies
    them, but every guarded endpoint denies it until select_role() is called.
    """
    now = utcnow()
    user = db.get(AppUser, principal.subject)
    if user is None:
        db.add(
            AppUser(
                subject=principal.subject,
                email=principal.email,
                display_name=principal.display_name,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
    else:
        user.email = principal.email
        user.display_name = principal.display_name
        user.last_seen_at = now

    session_id = secrets.token_urlsafe(32)
    db.add(
        Session(
            session_id=session_id,
            subject=principal.subject,
            email=principal.email,
            display_name=principal.display_name,
            # Snapshotted at login, so a directory change takes effect at next
            # login or whenever sessions are revoked -- not mid-session, which
            # would make an audit trail hard to read.
            roles=acting_as.value if acting_as else "",
            available_roles=principal.available_role_names,
            created_at=now,
            expires_at=now + dt.timedelta(hours=settings.session_hours),
        )
    )
    db.flush()
    return _serializer(settings).dumps(session_id)


def resolve(db: DbSession, settings: Settings, cookie: str | None) -> Principal | None:
    """Principal for a cookie value, or None if it is absent or unusable."""
    if not cookie:
        return None
    try:
        session_id = _serializer(settings).loads(cookie)
    except BadSignature:
        return None
    if not isinstance(session_id, str):
        return None

    row = db.get(Session, session_id)
    if row is None or row.revoked_at is not None:
        return None

    # SQLite hands back naive datetimes even from a timezone-aware column, so
    # compare on a common footing rather than trusting tzinfo to survive.
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=dt.timezone.utc)
    if expires <= utcnow():
        return None

    return Principal(
        subject=row.subject,
        email=row.email,
        display_name=row.display_name,
        roles=frozenset(_parse_roles(row.roles)),
        available_roles=frozenset(_parse_roles(row.available_roles)),
    )


def _parse_roles(raw: str) -> set[Role]:
    return {role for piece in raw.split(",") if (role := Role.parse(piece))}


def select_role(
    db: DbSession, settings: Settings, cookie: str | None, role: Role
) -> Principal:
    """Set the role a session acts under, or change it.

    Changing role revokes nothing and reuses the session row, because the row
    *is* the record of what this session may do -- rewriting it is the whole
    operation. The caller audits the change; without that record a person
    entitled to both roles could move between them untraceably, which is the
    thing worth knowing about.

    Raises PermissionError if the directory did not grant them that role.
    """
    if not cookie:
        raise LookupError("no session")
    try:
        session_id = _serializer(settings).loads(cookie)
    except BadSignature as error:
        raise LookupError("unusable session cookie") from error

    row = db.get(Session, session_id)
    if row is None or row.revoked_at is not None:
        raise LookupError("no session")

    available = _parse_roles(row.available_roles)
    if role not in available:
        # Checked against the snapshot taken from the directory at login, not
        # against whatever the client asked for.
        raise PermissionError(
            f"your account is not a member of {role.value!r}"
        )

    row.roles = role.value
    db.flush()
    return Principal(
        subject=row.subject,
        email=row.email,
        display_name=row.display_name,
        roles=frozenset({role}),
        available_roles=frozenset(available),
    )


def revoke(db: DbSession, settings: Settings, cookie: str | None) -> None:
    if not cookie:
        return
    try:
        session_id = _serializer(settings).loads(cookie)
    except BadSignature:
        return
    db.execute(
        update(Session)
        .where(Session.session_id == session_id, Session.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


def revoke_all_for(db: DbSession, subject: str) -> int:
    """Used after a role change in the directory, and by an administrator."""
    result = db.execute(
        update(Session)
        .where(Session.subject == subject, Session.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    return result.rowcount or 0


def purge_expired(db: DbSession) -> int:
    rows = db.scalars(select(Session.session_id).where(Session.expires_at <= utcnow())).all()
    for session_id in rows:
        db.delete(db.get(Session, session_id))
    return len(rows)
