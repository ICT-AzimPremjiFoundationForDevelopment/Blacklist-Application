"""Provider assembly and the role guard.

`build_provider` is the only place that can produce the header-trusting dev
provider, and it refuses to outside debug. Keeping that check here rather than
inside DevAuthProvider means importing the dev module -- which the tests do --
cannot switch it on in a deployed process.
"""

from __future__ import annotations

from ..config import Settings
from .base import AuthProvider, Principal, Role
from .dev import DevAuthProvider
from .session import issue, resolve, revoke, revoke_all_for, select_role

__all__ = [
    "AuthProvider",
    "Principal",
    "Role",
    "build_provider",
    "issue",
    "resolve",
    "revoke",
    "revoke_all_for",
    "select_role",
]


def build_provider(settings: Settings) -> AuthProvider:
    if settings.auth_provider == "dev":
        if not settings.debug:
            raise RuntimeError(
                "NAMEMATCH_AUTH_PROVIDER=dev trusts request headers for identity. "
                "It is only available with NAMEMATCH_DEBUG=1. Configure the "
                "entra provider instead."
            )
        return DevAuthProvider()

    if settings.auth_provider == "entra":
        # Imported lazily so a deployment that has not installed authlib, or a
        # test run that never touches Entra, does not pay for it.
        from .entra import EntraAuthProvider

        return EntraAuthProvider(settings)

    raise RuntimeError(f"unknown auth provider {settings.auth_provider!r}")
