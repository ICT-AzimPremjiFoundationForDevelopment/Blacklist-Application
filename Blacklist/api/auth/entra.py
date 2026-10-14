"""Microsoft Entra ID (Microsoft 365) OIDC, run server-side.

The authorization code flow happens entirely in this process and the browser
never receives an Entra token -- it gets an opaque session cookie instead. For
an application holding names, dates of birth and mobile numbers, a token in
localStorage means any cross-site-scripting bug in any frontend dependency can
walk off with a directory credential. A backend-for-frontend costs one redirect
handler and removes that whole class of exposure.

Roles come from Entra security group membership. The group object ids are
configured, not the display names: group names get renamed by administrators,
object ids do not, and a renamed group silently granting nobody any access is
a bad failure mode for an authorization check.

NOTE: this path is written against the documented protocol but has not been
exercised -- it needs a tenant and an app registration, which do not exist
yet. The dev provider is what the tests cover. Treat the first run against a
real tenant as the point where this is verified.
"""

from __future__ import annotations

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import HTTPException, status

from ..config import Settings
from .base import AuthProvider, Principal, Role

# Asking for the group claim keeps us to one round trip. A user in very many
# groups gets an overage claim instead of the list, which we detect and treat
# as a configuration problem rather than as "no roles" -- see _roles_from().
_SCOPES = "openid profile email"


class EntraAuthProvider(AuthProvider):
    name = "entra"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._group_to_role: dict[str, Role] = {}
        if settings.entra_group_blacklist_owner:
            self._group_to_role[settings.entra_group_blacklist_owner] = Role.BLACKLIST_OWNER
        if settings.entra_group_admission_team:
            self._group_to_role[settings.entra_group_admission_team] = Role.ADMISSION_TEAM

        self._oauth = OAuth()
        self._oauth.register(
            name="entra",
            client_id=settings.entra_client_id,
            client_secret=settings.entra_client_secret,
            server_metadata_url=(
                f"https://login.microsoftonline.com/{settings.entra_tenant_id}"
                "/v2.0/.well-known/openid-configuration"
            ),
            client_kwargs={"scope": _SCOPES},
        )

    async def begin_login(self, request, redirect_uri: str) -> str:
        # Authlib stores the PKCE verifier and state in the Starlette session,
        # which is a separate signed cookie from our own app session: it is
        # short-lived, holds no identity, and is cleared once the code is
        # exchanged.
        response = await self._oauth.entra.authorize_redirect(request, redirect_uri)
        return response.headers["location"]

    async def complete_login(self, request) -> Principal:
        try:
            token = await self._oauth.entra.authorize_access_token(request)
        except OAuthError as error:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, f"Entra rejected the login: {error.error}"
            ) from error

        # authorize_access_token validates the id_token signature against the
        # tenant JWKS and checks issuer, audience, nonce and expiry. Claims
        # below are only read after that has passed.
        claims = token.get("userinfo") or {}
        subject = claims.get("oid") or claims.get("sub")
        email = claims.get("email") or claims.get("preferred_username")
        if not subject or not email:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Entra returned no subject or email claim; check the app "
                "registration exposes openid, profile and email",
            )

        return Principal(
            subject=str(subject),
            email=str(email),
            display_name=claims.get("name"),
            # Group membership is entitlement. Which of those roles the
            # session acts under is decided in the callback, because the two
            # are kept separate -- see auth/base.py:Principal.
            available_roles=self._roles_from(claims),
        )

    def _roles_from(self, claims: dict) -> frozenset[Role]:
        if claims.get("_claim_names", {}).get("groups") or claims.get("hasgroups"):
            # Entra omits the group list and points at Graph when the user is
            # in too many groups. Granting no roles would read as a legitimate
            # denial, so fail instead and say what to do about it.
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Entra returned a group overage claim instead of group ids. "
                "Restrict the app registration's group claim to assigned "
                "groups, or resolve membership via Microsoft Graph.",
            )
        groups = claims.get("groups") or []
        if isinstance(groups, str):
            groups = [groups]
        return frozenset(
            role for g in groups if (role := self._group_to_role.get(str(g))) is not None
        )
