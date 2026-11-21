"""Reaching the engine's own tables.

The engine (`namematch.db`) and the API share one database -- SQLite for local
work, Postgres when deployed -- named by NAMEMATCH_DATABASE_URL. The engine
works on SQLAlchemy connections, so an API request hands it the connection
underneath its own session, and an engine write and the audit row recording it
commit together.
"""

from __future__ import annotations

from sqlalchemy import make_url, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session as DbSession

from .models import ReviewCycle, RunFiles


def engine_target(db_url: str) -> str:
    """The database the engine should open: the API's own, by URL.

    Refuses an in-memory SQLite database, because the worker and the export
    code open their own connections, which would each get a fresh, empty one.
    """
    url = make_url(db_url)
    if url.drivername.startswith("sqlite") and (
        not url.database or url.database == ":memory:"
    ):
        raise RuntimeError(
            "the matching engine needs a database file, not an in-memory one: "
            "it opens its own connections, which would not see the same memory."
        )
    return db_url


def ensure_engine_schema(db_url: str) -> None:
    """Create the engine's tables if they are missing.

    The review endpoints read engine tables -- decision_history among them --
    that would otherwise only appear once the worker or an export has opened
    the database. Deployed, the Alembic migration has already created them and
    this finds nothing to do.
    """
    from namematch import db as engine

    engine.connect(engine_target(db_url)).close()


def raw_conn(db: DbSession, db_url: str) -> Connection:
    """The connection underneath this request's session, for engine functions.

    Engine reads and writes run inside the session's one transaction, so an
    outcome and its audit row are committed together or not at all.
    """
    engine_target(db_url)
    return db.connection()


# ---------------------------------------------------------------------------
# Which runs a caller may see
#
# A run is visible once a job that produced it completed (RunFiles holds those)
# and it belongs to the current review cycle. Both roles see every such run:
# the Admission Team works one shared review queue, and a Blacklist Owner has
# a legitimate interest in where their list is used. Runs scored from the CLI
# have no RunFiles row and stay out of reach; runs from an earlier cycle are
# archived (see ReviewCycle in api/models.py).
# ---------------------------------------------------------------------------


def current_cycle(db: DbSession) -> ReviewCycle | None:
    """The newest review cycle, or None before the first was started."""
    return db.scalars(
        select(ReviewCycle).order_by(ReviewCycle.cycle_id.desc()).limit(1)
    ).first()


def current_cycle_id(db: DbSession) -> int | None:
    cycle = current_cycle(db)
    return cycle.cycle_id if cycle is not None else None


def history_floor(db: DbSession) -> int:
    """decision_history ids at or below this belong to earlier cycles."""
    cycle = current_cycle(db)
    return cycle.history_floor if cycle is not None else 0


def _in_current_cycle(db: DbSession):
    cycle_id = current_cycle_id(db)
    return RunFiles.cycle_id.is_(None) if cycle_id is None else RunFiles.cycle_id == cycle_id


def visible_run(db: DbSession, run_id: int) -> RunFiles | None:
    return db.scalars(
        select(RunFiles).where(RunFiles.run_id == run_id, _in_current_cycle(db))
    ).first()


def visible_runs(db: DbSession, limit: int | None = None) -> list[RunFiles]:
    """The current cycle's runs, newest first."""
    statement = (
        select(RunFiles).where(_in_current_cycle(db)).order_by(RunFiles.run_id.desc())
    )
    if limit is not None:
        statement = statement.limit(limit)
    return list(db.scalars(statement))


def visible_run_ids(db: DbSession) -> list[int]:
    return list(
        db.scalars(
            select(RunFiles.run_id).where(_in_current_cycle(db)).order_by(RunFiles.run_id)
        )
    )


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
            "new_count, scored_count, pair_count, notes FROM runs WHERE run_id = :run_id"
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
