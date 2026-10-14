"""Settings, all environment-driven.

Hosting is not decided yet, so the two things that differ between on-prem and
cloud -- where uploaded files are kept, and who issues identity -- are chosen
here by name and resolved to an implementation at startup. Nothing else in the
application knows which one it got.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

from namematch import paths


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="NAMEMATCH_", extra="ignore"
    )

    # --- identity ---------------------------------------------------------
    # "dev" trusts request headers and exists only for local work. Any value
    # other than "dev" must be a real provider; see auth/__init__.py, which
    # refuses to assemble a dev provider when debug is off.
    auth_provider: Literal["dev", "entra"] = "dev"
    entra_tenant_id: str = ""
    entra_client_id: str = ""
    entra_client_secret: str = ""
    # Entra security group object ids, mapped onto the two application roles.
    entra_group_blacklist_owner: str = ""
    entra_group_admission_team: str = ""

    # --- storage ----------------------------------------------------------
    storage_backend: Literal["local", "blob"] = "local"
    storage_local_dir: Path = Path("var/uploads")
    storage_blob_account_url: str = ""
    storage_blob_container: str = "namematch"

    # --- database ---------------------------------------------------------
    # Default is the same SQLite file the engine uses, so a run started from
    # the API and one started from the CLI land in one place. Point this at
    # Postgres and nothing else has to change.
    database_url: str = ""

    # --- sessions ---------------------------------------------------------
    # Sessions are server-side rows; the cookie carries an opaque id, signed
    # with this secret so a tampered cookie is rejected before any lookup.
    session_secret: str = "dev-only-not-a-secret"
    session_cookie: str = "nm_session"
    session_hours: int = 8
    # Off for local http. Must be on anywhere real -- see check_production().
    session_cookie_secure: bool = False

    # --- uploads ----------------------------------------------------------
    max_upload_mb: int = 50
    allowed_upload_suffixes: tuple[str, ...] = (".xlsx", ".xlsm")

    # --- app --------------------------------------------------------------
    debug: bool = False
    cors_origins: tuple[str, ...] = ("http://localhost:5173",)

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite+pysqlite:///{paths.db_path('match.db')}"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def check_production(self) -> list[str]:
        """Settings that are fine locally and unacceptable deployed.

        Returned rather than raised so the caller decides: main.py logs these
        loudly at startup, and a deployment check can fail the boot on them.
        """
        problems: list[str] = []
        if self.debug:
            return problems
        if self.auth_provider == "dev":
            problems.append(
                "NAMEMATCH_AUTH_PROVIDER=dev trusts request headers for identity "
                "and must never run with debug off"
            )
        if self.session_secret == Settings.model_fields["session_secret"].default:
            problems.append("NAMEMATCH_SESSION_SECRET is still the built-in default")
        if not self.session_cookie_secure:
            problems.append(
                "NAMEMATCH_SESSION_COOKIE_SECURE is off, so the session cookie "
                "will be sent over plain http"
            )
        if self.auth_provider == "entra" and not (
            self.entra_tenant_id and self.entra_client_id and self.entra_client_secret
        ):
            problems.append("entra provider selected but tenant/client/secret incomplete")
        return problems


@lru_cache
def settings() -> Settings:
    return Settings()
