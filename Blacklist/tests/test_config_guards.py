"""The settings that must not be allowed to reach a deployment.

The dev auth provider trusts request headers for identity. The whole value of
the role split evaporates if it ever runs for real, so there are two
independent guards -- check_production() refuses to boot, and build_provider()
refuses to assemble it -- and both are tested.
"""

from __future__ import annotations

import pytest

from api.auth import build_provider
from api.config import Settings


def test_dev_provider_is_refused_when_debug_is_off():
    with pytest.raises(RuntimeError, match="trusts request headers"):
        build_provider(Settings(auth_provider="dev", debug=False))


def test_dev_provider_is_available_in_debug():
    assert build_provider(Settings(auth_provider="dev", debug=True)).name == "dev"


def test_production_check_flags_dev_auth_and_default_secret():
    # session_secret is passed explicitly because conftest puts a value in the
    # environment, and Settings would otherwise pick that up and the
    # still-the-default check would correctly stay quiet.
    default_secret = Settings.model_fields["session_secret"].default
    problems = Settings(
        auth_provider="dev", debug=False, session_secret=default_secret
    ).check_production()
    joined = " ".join(problems)
    assert "dev" in joined
    assert "SESSION_SECRET" in joined
    assert "COOKIE_SECURE" in joined


def test_production_check_is_silent_in_debug():
    assert Settings(auth_provider="dev", debug=True).check_production() == []


def test_production_check_flags_incomplete_entra_config():
    problems = Settings(
        auth_provider="entra",
        debug=False,
        session_secret="a-real-secret",
        session_cookie_secure=True,
        entra_tenant_id="tenant",
    ).check_production()
    assert any("entra" in p for p in problems)


def test_a_fully_configured_entra_setup_passes():
    assert (
        Settings(
            auth_provider="entra",
            debug=False,
            session_secret="a-real-secret",
            session_cookie_secure=True,
            entra_tenant_id="tenant",
            entra_client_id="client",
            entra_client_secret="secret",
        ).check_production()
        == []
    )


def test_unknown_provider_is_refused():
    with pytest.raises(RuntimeError, match="unknown auth provider"):
        build_provider(Settings.model_construct(auth_provider="ldap", debug=True))
