"""Header-trusting provider for local development only.

This provider accepts whatever identity and roles the caller claims. It exists
so the whole application -- role guards, audit, storage, uploads -- can be run
and tested before an Entra app registration exists.

It is refused at assembly time unless debug is on; see auth/__init__.py. The
guard lives there rather than here so that importing this module in a test
cannot accidentally enable it in a deployed process.
"""

from __future__ import annotations

from fastapi import HTTPException, status

from .base import AuthProvider, Principal, Role

DEV_SUBJECT_HEADER = "X-Dev-Subject"
DEV_EMAIL_HEADER = "X-Dev-Email"
DEV_ROLES_HEADER = "X-Dev-Roles"


class DevAuthProvider(AuthProvider):
    name = "dev"

    async def begin_login(self, request, redirect_uri: str) -> str | None:
        # No redirect: the caller posts the headers straight to the callback.
        return None

    async def complete_login(self, request) -> Principal:
        email = request.headers.get(DEV_EMAIL_HEADER, "").strip()
        if not email:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"dev login needs a {DEV_EMAIL_HEADER} header",
            )
        subject = request.headers.get(DEV_SUBJECT_HEADER, "").strip() or f"dev:{email}"

        raw_roles = request.headers.get(DEV_ROLES_HEADER, "")
        roles, unknown = set(), []
        for piece in (p for p in raw_roles.split(",") if p.strip()):
            role = Role.parse(piece)
            if role is None:
                unknown.append(piece.strip())
            else:
                roles.add(role)
        if unknown:
            # Loud rather than silent: a typo'd role name in a dev request
            # would otherwise look exactly like a correctly-denied request.
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"unknown role(s): {', '.join(unknown)}. "
                f"Known roles: {', '.join(r.value for r in Role)}",
            )

        # These are the roles the "directory" grants, not the one this session
        # will act under -- the callback decides that, and asks when there is
        # more than one. See auth/base.py:Principal.
        return Principal(
            subject=subject,
            email=email,
            display_name=request.headers.get("X-Dev-Name") or email,
            available_roles=frozenset(roles),
        )
