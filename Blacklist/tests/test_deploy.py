"""What changes when the app is hosted: GCS storage, the web app served by the
API, and the browser side of a redirect (Entra) sign-in.

None of these talk to Google or Microsoft. The GCS client and the identity
provider are replaced with fakes that behave like the real ones at the
boundary this code touches.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api.auth import Principal, Role

pytest.importorskip("google.api_core")


# ---------------------------------------------------------------------------
# GCS storage
# ---------------------------------------------------------------------------


class _FakeBlob:
    def __init__(self, store: dict, name: str) -> None:
        self._store, self.name = store, name

    def exists(self) -> bool:
        return self.name in self._store

    def upload_from_file(self, fileobj, size=None, content_type=None, if_generation_match=None):
        from google.api_core.exceptions import PreconditionFailed

        if if_generation_match == 0 and self.name in self._store:
            raise PreconditionFailed("exists")
        self._store[self.name] = fileobj.read()

    def download_to_file(self, out) -> None:
        from google.api_core.exceptions import NotFound

        if self.name not in self._store:
            raise NotFound("missing")
        out.write(self._store[self.name])

    def delete(self) -> None:
        from google.api_core.exceptions import NotFound

        if self._store.pop(self.name, None) is None:
            raise NotFound("missing")


class _FakeClient:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def bucket(self, _name: str):
        client = self

        class _Bucket:
            def blob(self, name: str) -> _FakeBlob:
                return _FakeBlob(client.objects, name)

        return _Bucket()


@pytest.fixture
def gcs(tmp_path: Path):
    from api.storage.gcs import GcsStorage

    client = _FakeClient()
    storage = GcsStorage("bucket", prefix="uploads/", cache_dir=tmp_path / "cache", client=client)
    return storage, client


def test_gcs_round_trip_is_content_addressed(gcs):
    storage, client = gcs
    stored = storage.put("blacklist", io.BytesIO(b"workbook bytes"))

    assert stored.key == f"blacklist/{stored.sha256[:2]}/{stored.sha256}"
    assert stored.byte_size == len(b"workbook bytes")
    assert list(client.objects) == [f"uploads/{stored.key}"]

    # The engine reads by path, so local_path must give a real file.
    assert storage.local_path(stored.key).read_bytes() == b"workbook bytes"
    with storage.open(stored.key) as handle:
        assert handle.read() == b"workbook bytes"


def test_gcs_same_upload_twice_is_one_object(gcs):
    storage, client = gcs
    first = storage.put("admission", io.BytesIO(b"same"))
    second = storage.put("admission", io.BytesIO(b"same"))
    assert first == second
    assert len(client.objects) == 1


def test_gcs_delete_removes_object_and_cached_copy(gcs):
    storage, client = gcs
    stored = storage.put("admission", io.BytesIO(b"gone soon"))
    cached = storage.local_path(stored.key)
    storage.delete(stored.key)
    assert not client.objects
    assert not cached.exists()
    with pytest.raises(FileNotFoundError):
        storage.local_path(stored.key)
    storage.delete(stored.key)  # deleting twice is not an error


@pytest.mark.parametrize(
    "key", ["../../etc/passwd", "admission/ab/../../x", "admission/ab/short", ""]
)
def test_gcs_refuses_keys_it_did_not_issue(gcs, key):
    storage, _ = gcs
    with pytest.raises(ValueError):
        storage.local_path(key)


# ---------------------------------------------------------------------------
# Serving the built web app
# ---------------------------------------------------------------------------


@pytest.fixture
def web_client(client, tmp_path: Path, monkeypatch):
    """An app built with a fake web/dist, alongside the usual test database."""
    from api.config import settings as settings_fn

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>app</title>")
    (dist / "assets" / "index-abc123.js").write_text("console.log(1)")
    (dist / "favicon.svg").write_text("<svg/>")
    monkeypatch.setenv("NAMEMATCH_WEB_DIST_DIR", str(dist))
    settings_fn.cache_clear()

    from api.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    settings_fn.cache_clear()


def test_client_side_routes_get_the_app(web_client):
    for path in ["/", "/review", "/signin", "/blacklist/42"]:
        response = web_client.get(path)
        assert response.status_code == 200, path
        assert "<title>app</title>" in response.text
        assert response.headers["cache-control"] == "no-cache"


def test_assets_are_served_and_cached_forever(web_client):
    response = web_client.get("/assets/index-abc123.js")
    assert response.status_code == 200
    assert "immutable" in response.headers["cache-control"]
    assert web_client.get("/favicon.svg").text == "<svg/>"


def test_unknown_api_path_is_a_json_404_not_the_app(web_client):
    response = web_client.get("/api/no-such-thing")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_api_still_wins_over_the_app(web_client):
    assert web_client.get("/api/health").json()["status"] == "ok"
    assert web_client.get("/api/auth/me").status_code == 401


def test_no_build_means_no_app_routes(client, monkeypatch, tmp_path):
    from api.config import settings as settings_fn
    from api.main import create_app

    monkeypatch.setenv("NAMEMATCH_WEB_DIST_DIR", str(tmp_path / "missing"))
    settings_fn.cache_clear()
    with TestClient(create_app()) as bare:
        assert bare.get("/review").status_code == 404
    settings_fn.cache_clear()


# ---------------------------------------------------------------------------
# Browser sign-in through a redirect provider
# ---------------------------------------------------------------------------


class _RedirectProvider:
    """Stands in for Entra: a provider whose callback a browser lands on."""

    name = "entra"

    def __init__(self, principal=None, error=None) -> None:
        self._principal, self._error = principal, error

    async def begin_login(self, request, redirect_uri):
        return f"https://login.example/authorize?redirect_uri={redirect_uri}"

    async def complete_login(self, request):
        if self._error:
            raise self._error
        return self._principal


def _as(provider, monkeypatch):
    monkeypatch.setattr("api.routes.auth_routes.build_provider", lambda _cfg: provider)


def _person(*roles: Role) -> Principal:
    return Principal(
        subject="oid-1",
        email="person@example.org",
        display_name="A Person",
        available_roles=frozenset(roles),
    )


def test_login_redirects_to_the_provider(client, monkeypatch):
    _as(_RedirectProvider(), monkeypatch)
    response = client.get("/api/auth/login", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"].startswith("https://login.example/authorize")
    assert "/api/auth/callback" in response.headers["location"]


def test_browser_callback_signs_in_and_goes_to_the_app(client, monkeypatch):
    _as(_RedirectProvider(_person(Role.ADMISSION_TEAM)), monkeypatch)
    response = client.get("/api/auth/callback?code=x&state=y", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"

    me = client.get("/api/auth/me").json()
    assert me["email"] == "person@example.org"
    assert me["roles"] == ["Admission Team"]


def test_browser_callback_with_both_roles_lands_on_the_chooser(client, monkeypatch):
    _as(_RedirectProvider(_person(Role.ADMISSION_TEAM, Role.BLACKLIST_OWNER)), monkeypatch)
    response = client.get("/api/auth/callback", follow_redirects=False)
    assert response.headers["location"] == "/"
    assert client.get("/api/auth/me").json()["role_choice_required"] is True


def test_browser_callback_without_a_role_returns_to_sign_in(client, monkeypatch):
    from conftest import audit_actions

    _as(_RedirectProvider(_person()), monkeypatch)
    response = client.get("/api/auth/callback", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/signin?error=no_role"
    assert client.get("/api/auth/me").status_code == 401
    assert ("auth.login", "denied") in audit_actions(client)


def test_browser_callback_failure_returns_to_sign_in(client, monkeypatch):
    error = HTTPException(401, "Entra rejected the login: <script>alert(1)</script>")
    _as(_RedirectProvider(error=error), monkeypatch)
    response = client.get("/api/auth/callback", follow_redirects=False)
    assert response.status_code == 303
    # A fixed code only: the provider's message never reaches the URL.
    assert response.headers["location"] == "/signin?error=login_failed"
