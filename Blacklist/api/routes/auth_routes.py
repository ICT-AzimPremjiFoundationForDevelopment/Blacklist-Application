"""Login, logout, and who-am-I.

The OIDC code flow runs here, server-side, and the browser only ever receives
the session cookie -- see auth/entra.py for why.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse

from .. import audit
from ..auth import Role, build_provider, issue, resolve, revoke, select_role
from ..deps import Config, Db, Me

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_session_cookie(response: Response, cfg, value: str) -> None:
    response.set_cookie(
        cfg.session_cookie,
        value,
        httponly=True,  # unreachable from JavaScript, so XSS cannot lift it
        secure=cfg.session_cookie_secure,
        samesite="lax",
        max_age=cfg.session_hours * 3600,
        path="/",
    )


@router.get("/login")
async def login(request: Request, cfg: Config):
    """Start a login. Redirects to the identity provider when there is one."""
    provider = build_provider(cfg)
    redirect_uri = str(request.url_for("auth_callback"))
    target = await provider.begin_login(request, redirect_uri)
    if target is None:
        return JSONResponse(
            {
                "provider": provider.name,
                "callback": redirect_uri,
                "detail": "this provider needs no redirect; POST to the callback",
            }
        )
    return RedirectResponse(target, status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.api_route("/callback", methods=["GET", "POST"], name="auth_callback")
async def callback(request: Request, db: Db, cfg: Config):
    provider = build_provider(cfg)
    principal = await provider.complete_login(request)

    if not principal.available_roles:
        # Authenticated but in neither group. Audited as a denial, because
        # this is the shape of someone who should not be here at all.
        audit.record(
            db,
            request,
            action="auth.login",
            principal=principal,
            outcome="denied",
            reason="no application role",
            provider=provider.name,
        )
        db.commit()
        return JSONResponse(
            {
                "detail": "Your account is not a member of either application "
                "group. Ask an administrator to add you to 'Blacklist Owner' "
                "or 'Admission Team'."
            },
            status_code=status.HTTP_403_FORBIDDEN,
        )

    # A single entitlement needs no question. More than one does: the two
    # roles are deliberately not held at once, so the session is issued inert
    # and every guarded endpoint denies it until a role is chosen.
    only = next(iter(principal.available_roles)) if len(principal.available_roles) == 1 else None
    cookie = issue(db, cfg, principal, acting_as=only)
    audit.record(
        db,
        request,
        action="auth.login",
        principal=principal,
        provider=provider.name,
        acting_as=only.value if only else None,
        available_roles=principal.available_role_names,
        role_choice_required=only is None,
    )
    db.commit()

    response = JSONResponse(
        {
            "email": principal.email,
            "display_name": principal.display_name,
            "roles": [only.value] if only else [],
            "available_roles": sorted(r.value for r in principal.available_roles),
            "role_choice_required": only is None,
        }
    )
    _set_session_cookie(response, cfg, cookie)
    return response


@router.post("/select-role")
async def select_acting_role(payload: dict, request: Request, db: Db, cfg: Config):
    """Choose, or change, the single role this session acts under.

    Deliberately available after login as well as at it: someone entitled to
    both roles has legitimate work in each, and forcing a sign-out to switch
    buys nothing -- they could do that anyway. What it does buy is this audit
    row, so moving between the two is never silent.
    """
    raw = payload.get("role")
    role = Role.parse(raw) if isinstance(raw, str) else None
    if role is None:
        raise HTTPException(
            # Numeric: Starlette renamed this constant and deprecated the old
            # name; the number is what is stable across versions.
            422,
            f"role must be one of: {', '.join(r.value for r in Role)}",
        )

    cookie = request.cookies.get(cfg.session_cookie)
    before = resolve(db, cfg, cookie)

    try:
        principal = select_role(db, cfg, cookie, role)
    except LookupError as error:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in") from error
    except PermissionError as error:
        audit.record(
            db,
            request,
            action="auth.select_role",
            principal=before,
            outcome="denied",
            requested=role.value,
        )
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(error)) from error

    audit.record(
        db,
        request,
        action="auth.select_role",
        principal=principal,
        previous=before.role_names if before else None,
        acting_as=role.value,
    )
    db.commit()
    return {
        "email": principal.email,
        "display_name": principal.display_name,
        "roles": [role.value],
        "available_roles": sorted(r.value for r in principal.available_roles),
        "role_choice_required": False,
    }


@router.post("/logout")
async def logout(request: Request, db: Db, cfg: Config):
    cookie = request.cookies.get(cfg.session_cookie)
    principal = resolve(db, cfg, cookie)
    revoke(db, cfg, cookie)
    audit.record(db, request, action="auth.logout", principal=principal)
    db.commit()
    response = JSONResponse({"detail": "signed out"})
    response.delete_cookie(cfg.session_cookie, path="/")
    return response


@router.get("/me")
async def me(principal: Me):
    """What the frontend uses to decide which screens to offer.

    Convenience for rendering only. Every endpoint enforces its own role
    requirement, so a frontend that ignores this learns nothing and gains
    nothing.
    """
    return {
        "subject": principal.subject,
        "email": principal.email,
        "display_name": principal.display_name,
        "roles": sorted(r.value for r in principal.roles),
        "available_roles": sorted(r.value for r in principal.available_roles),
        "role_choice_required": principal.must_choose_role,
    }
