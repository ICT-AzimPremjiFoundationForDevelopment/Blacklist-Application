"""Test fixtures.

Environment is set before `api` is imported, because api.config caches its
Settings and api.main builds the app at import time.
"""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.update(
    {
        "NAMEMATCH_DEBUG": "1",
        "NAMEMATCH_AUTH_PROVIDER": "dev",
        "NAMEMATCH_SESSION_SECRET": "test-secret",
        "NAMEMATCH_SESSION_COOKIE_SECURE": "0",
        "NAMEMATCH_MAX_UPLOAD_MB": "1",
    }
)

from fastapi.testclient import TestClient  # noqa: E402

from api.config import settings as settings_fn  # noqa: E402
from api.deps import reset_engine  # noqa: E402


# Set to a Postgres URL to run the API tests against Postgres instead of a
# SQLite file per test, e.g.
#   NAMEMATCH_TEST_DATABASE_URL=postgresql+psycopg://postgres:pw@localhost/namematch_test
# Every table in that database is DROPPED before each test -- point it at a
# database that exists only for this.
TEST_DATABASE_URL = os.environ.get("NAMEMATCH_TEST_DATABASE_URL", "")


def _wipe(url: str) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    from api.models import Base
    from namematch import db as engine

    eng = create_engine(url, poolclass=NullPool)
    with eng.begin() as conn:
        engine.metadata.drop_all(conn)
        Base.metadata.drop_all(conn)
    eng.dispose()


@pytest.fixture
def client(tmp_path: Path):
    """A TestClient on a database and upload store unique to this test."""
    from namematch import db as engine

    if TEST_DATABASE_URL:
        _wipe(TEST_DATABASE_URL)
        os.environ["NAMEMATCH_DATABASE_URL"] = TEST_DATABASE_URL
    else:
        os.environ["NAMEMATCH_DATABASE_URL"] = (
            f"sqlite+pysqlite:///{(tmp_path / 'test.db').as_posix()}"
        )
    os.environ["NAMEMATCH_STORAGE_LOCAL_DIR"] = str(tmp_path / "uploads")
    settings_fn.cache_clear()
    reset_engine()
    engine.dispose_engines()

    from api.main import app, create_schema

    create_schema()
    with TestClient(app) as test_client:
        yield test_client

    reset_engine()
    engine.dispose_engines()
    settings_fn.cache_clear()


# ---------------------------------------------------------------------------
# Identity helpers
# ---------------------------------------------------------------------------

OWNER = {"X-Dev-Email": "owner@example.org", "X-Dev-Roles": "Blacklist Owner"}
ADMISSION = {"X-Dev-Email": "admissions@example.org", "X-Dev-Roles": "Admission Team"}
ADMISSION_2 = {"X-Dev-Email": "colleague@example.org", "X-Dev-Roles": "Admission Team"}
BOTH = {
    "X-Dev-Email": "both@example.org",
    "X-Dev-Roles": "Blacklist Owner,Admission Team",
}
NO_ROLE = {"X-Dev-Email": "nobody@example.org", "X-Dev-Roles": ""}


def login(client: TestClient, who: dict, acting_as: str | None = None):
    """Sign `client` in as `who`. Cookies persist on the client afterwards.

    A user entitled to one role is acting as it immediately. One entitled to
    both gets an inert session until a role is chosen, so `acting_as` is
    required for them -- which is the behaviour, not a convenience.
    """
    response = client.post("/api/auth/callback", headers=who)
    assert response.status_code == 200, response.text
    if acting_as:
        chosen = client.post("/api/auth/select-role", json={"role": acting_as})
        assert chosen.status_code == 200, chosen.text
        return chosen
    return response


def logout(client: TestClient):
    return client.post("/api/auth/logout")


# ---------------------------------------------------------------------------
# Workbook helpers
# ---------------------------------------------------------------------------


def workbook_bytes(headers: list[str], rows: list[list], sheet: str = "Sheet1") -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet_obj = book.active
    sheet_obj.title = sheet
    sheet_obj.append(headers)
    for row in rows:
        sheet_obj.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def blacklist_bytes(n: int = 3) -> bytes:
    return workbook_bytes(
        ["Sl No", "Name of Person", "Father's Name", "Date of Birth", "Mobile No"],
        [[i, f"Person {i}", f"Father {i}", "01/01/1990", f"94472813{i:02d}"]
         for i in range(1, n + 1)],
    )


def admission_bytes(n: int = 3, prefix: str = "U") -> bytes:
    """`n` applicants with admission IDs `{prefix}00001` onwards. The same
    people under another prefix are different applicants who happen to have
    identical data."""
    return workbook_bytes(
        ["user_id", "full_name", "father_name", "dob", "mobile"],
        [[f"{prefix}{i:05d}", f"Person {i}", f"Father {i}", "01/01/1990", f"94472813{i:02d}"]
         for i in range(1, n + 1)],
    )


def applicants_bytes(people: list[tuple[str, int]]) -> bytes:
    """An applicant file of exactly these people, each (prefix, number) the
    same person admission_bytes makes for that prefix and number."""
    return workbook_bytes(
        ["user_id", "full_name", "father_name", "dob", "mobile"],
        [[f"{prefix}{i:05d}", f"Person {i}", f"Father {i}", "01/01/1990", f"94472813{i:02d}"]
         for prefix, i in people],
    )


def review_workbook_bytes() -> bytes:
    """A workbook shaped like the tool's own review export.

    namematch.paths.is_own_output identifies these by sheet layout, and the
    upload path must refuse them: a review workbook has a `new_name` column
    that column detection would accept as a reference list.
    """
    from openpyxl import Workbook

    book = Workbook()
    book.active.title = "Legend"
    book.active.append(["Item", "Detail"])
    book.active.append(["How to use this workbook", "..."])
    for name in ("Strong", "Medium", "Low"):
        sheet = book.create_sheet(name)
        sheet.append(["pair_key", "new_name", "list_name", "decision"])
        sheet.append(["abc123", "A Person", "A Persom", ""])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def upload(client: TestClient, path: str, data: bytes, name: str):
    return client.post(
        path,
        files={
            "file": (
                name,
                data,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )


def audit_actions(client: TestClient) -> list[tuple[str, str]]:
    """(action, outcome) pairs from the audit log, oldest first."""
    from sqlalchemy import select

    from api.deps import engine
    from api.models import AuditLog
    from sqlalchemy.orm import Session

    with Session(engine()) as session:
        return [
            (row.action, row.outcome)
            for row in session.scalars(select(AuditLog).order_by(AuditLog.audit_id))
        ]
