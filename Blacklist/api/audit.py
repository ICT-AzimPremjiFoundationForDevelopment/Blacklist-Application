"""Audit log writer.

One function, used on every state change and every read of file contents. It
takes the request so the actor, address and user agent are recorded without
each route remembering to pass them.

Denials are recorded too, with outcome="denied". A role boundary nobody can
see being tested is a boundary nobody can show is working.
"""

from __future__ import annotations

import json

from fastapi import Request
from sqlalchemy.orm import Session as DbSession

from .auth.base import Principal
from .models import AuditLog


def record(
    db: DbSession,
    request: Request | None,
    action: str,
    *,
    principal: Principal | None = None,
    target_kind: str | None = None,
    target_id: str | int | None = None,
    outcome: str = "ok",
    **detail,
) -> None:
    db.add(
        AuditLog(
            actor=principal.subject if principal else None,
            actor_email=principal.email if principal else None,
            actor_roles=principal.role_names if principal else None,
            action=action,
            target_kind=target_kind,
            target_id=None if target_id is None else str(target_id),
            outcome=outcome,
            # No request: a command run on the server (python -m api.cycle).
            ip=_client_ip(request) if request else None,
            user_agent=(
                (request.headers.get("user-agent") or "")[:512] or None
                if request
                else "command line"
            ),
            detail_json=json.dumps(detail, default=str) if detail else None,
        )
    )


def _client_ip(request: Request) -> str | None:
    # Behind a reverse proxy the socket address is the proxy, so prefer the
    # forwarded header. This is only as trustworthy as the proxy in front of
    # it -- do not treat an audited address as proof of origin unless the
    # deployment strips and re-sets X-Forwarded-For.
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else None
