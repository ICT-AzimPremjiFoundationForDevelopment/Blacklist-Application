"""Reaching the engine's own tables, and one constraint worth being blunt about.

`namematch.db` uses the `sqlite3` module directly -- not SQLAlchemy -- so the
engine can only ever read and write a SQLite file. The API's own tables would
move to Postgres by changing NAMEMATCH_DATABASE_URL, but the engine would not
follow. Moving the whole system to Postgres means porting namematch/db.py,
which is a real piece of work and not a configuration change.

So `sqlite_file()` is the function that refuses to pretend otherwise, and
everything that calls into the engine goes through it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import make_url, select, text
from sqlalchemy.orm import Session as DbSession

from .models import RunFiles


def sqlite_file(db_url: str) -> Path:
    """The SQLite path behind `db_url`, or a clear refusal."""
    url = make_url(db_url)
    if not url.drivername.startswith("sqlite"):
        raise RuntimeError(
            f"the matching engine requires SQLite, but NAMEMATCH_DATABASE_URL "
            f"is {url.drivername!r}. namematch/db.py uses the sqlite3 module "
            f"directly; porting it is what moving to Postgres would require."
        )
    if not url.database or url.database == ":memory:":
        raise RuntimeError(
            "the matching engine needs a database file, not an in-memory one: "
            "it opens its own connection, which would not see the same memory."
        )
    return Path(url.database)


def ensure_engine_schema(db_url: str) -> None:
    """Have namematch assert its schema, the way every engine connection does.

    The review endpoints read engine tables -- decision_history among them --
    that would otherwise only appear once the worker or an export has opened
    the file.
    """
    from namematch import db as engine

    engine.connect(sqlite_file(db_url)).close()


def raw_conn(db: DbSession, db_url: str) -> sqlite3.Connection:
    """The sqlite3 connection underneath this request's session.

    Engine functions run on it, so an engine write and the audit row that
    records it commit together, in the session's one transaction.
    """
    sqlite_file(db_url)
    return db.connection().connection.driver_connection


# ---------------------------------------------------------------------------
# Which runs a caller may see
#
# A run is visible once a job that produced it completed (RunFiles holds those).
# Both roles see every such run: the Admission Team works one shared review
# queue, and a Blacklist Owner has a legitimate interest in where their list
# is used. Runs scored from the CLI have no RunFiles row and stay out of reach.
# ---------------------------------------------------------------------------


def visible_run(db: DbSession, run_id: int) -> RunFiles | None:
    return db.get(RunFiles, run_id)


def visible_run_ids(db: DbSession) -> list[int]:
    return list(db.scalars(select(RunFiles.run_id).order_by(RunFiles.run_id)))


# ---------------------------------------------------------------------------
# Reads of the engine's tables
#
# Raw SQL on purpose. These tables belong to namematch, which re-asserts its
# own schema on every connection; mapping them here would make api/models.py
# look like their owner. See the module docstring in api/models.py.
# ---------------------------------------------------------------------------


def run_row(db: DbSession, run_id: int) -> dict | None:
    row = db.execute(
        text(
            "SELECT run_id, created_at, list_file, new_file, list_count, "
            "new_count, pair_count, notes FROM runs WHERE run_id = :run_id"
        ),
        {"run_id": run_id},
    ).mappings().one_or_none()
    return dict(row) if row else None


def bucket_counts(db: DbSession, run_id: int) -> dict[str, int]:
    rows = db.execute(
        text("SELECT bucket, COUNT(*) AS n FROM pairs WHERE run_id = :run_id GROUP BY bucket"),
        {"run_id": run_id},
    ).all()
    counts = {bucket: 0 for bucket in ("strong", "medium", "low")}
    for bucket, n in rows:
        counts[bucket] = n
    return counts


def decided_count(db: DbSession, run_id: int) -> int:
    return (
        db.execute(
            text(
                # DISTINCT: one person listed twice in an admission file is
                # two pair rows but one decision, and the review queue counts
                # it once.
                "SELECT COUNT(DISTINCT p.pair_key) FROM pairs p "
                "JOIN decisions d ON d.pair_key = p.pair_key "
                "WHERE p.run_id = :run_id"
            ),
            {"run_id": run_id},
        ).scalar()
        or 0
    )
