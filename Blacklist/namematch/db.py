"""Persistence, on SQLite or Postgres.

`connect()` takes a SQLite file path (the CLI, local work, the tests) or a
SQLAlchemy URL (Postgres on Cloud SQL), and returns a SQLAlchemy Connection.
Everything below is written once for both: the tables are SQLAlchemy `Table`
objects, so `create_all` builds them on either; queries are `text()` with
named parameters in SQL both dialects accept; the two upserts that differ in
syntax go through `_upsert()`.

Design note on `pair_key`: it is a hash of the two records' *normalised
identities*, not of their row numbers or database ids. So if you re-upload the
same spreadsheets next month, reviewer decisions attach to the same logical
pairs and nobody re-adjudicates work already done.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import (
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    bindparam,
    create_engine,
    event,
    inspect,
    insert,
    text,
)
from sqlalchemy.engine import Connection, Engine, RowMapping
from sqlalchemy.pool import NullPool

from . import clock
from .normalise import LISTING_KEYS, PROFILE_KEYS, Record
from .scoring import PairScore, TokenWeights

# ---------------------------------------------------------------------------
# Schema
#
# sqlite_autoincrement keeps SQLite's AUTOINCREMENT: ids are never reused,
# even after the highest row is deleted. Several queries rely on that --
# "the latest version" is MAX(record_id), "earlier" is record_id < ?. On
# Postgres the ids come from an identity sequence, which never reuses either.
# ---------------------------------------------------------------------------

metadata = MetaData()
_NEVER_REUSE_IDS = {"sqlite_autoincrement": True}

t_runs = Table(
    "runs",
    metadata,
    Column("run_id", Integer, primary_key=True),
    Column("created_at", Text, nullable=False),
    Column("list_file", Text),
    Column("new_file", Text),
    Column("list_count", Integer),
    Column("new_count", Integer),
    Column("pair_count", Integer),
    Column("config_json", Text),
    Column("notes", Text),
    # new_count is every applicant in the file; scored_count those actually
    # scored. The rest were unchanged since an earlier run and carried over.
    Column("scored_count", Integer),
    # Fingerprint of what this run scored against: the classified list's
    # contents and the scoring config. Set when the run finishes, so a run
    # that died part-way never vouches for its applicants.
    Column("scored_against", Text),
    **_NEVER_REUSE_IDS,
)

t_records = Table(
    "records",
    metadata,
    Column("record_id", Integer, primary_key=True),
    Column("run_id", Integer, ForeignKey("runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("side", Text, nullable=False),
    Column("source_row", Integer),
    Column("source_key", Text),
    Column("identity_hash", Text, nullable=False),
    Column("raw_name", Text),
    Column("raw_father", Text),
    Column("raw_mother", Text),
    Column("raw_dob", Text),
    Column("raw_mobile", Text),
    Column("gender", Text),
    Column("norm_name", Text),
    Column("norm_father", Text),
    Column("norm_mother", Text),
    Column("name_json", Text),
    Column("father_json", Text),
    Column("mother_json", Text),
    Column("mobile_json", Text),
    Column("mobile_flags", Text),
    Column("dob_iso", Text),
    Column("dob_year", Integer),
    Column("dob_flags", Text),
    Column("present_fields", Text),
    Column("extra_json", Text),
    Column("list_type", Text),
    # Classified-list side only: the listing details (normalise.LISTING_FIELDS).
    *(Column(key, Text) for key in LISTING_KEYS),
    # Classified-list side only: more about the student (normalise.PROFILE_FIELDS).
    # Stored for later use; nothing reads them yet.
    *(Column(key, Text) for key in PROFILE_KEYS),
    CheckConstraint("side IN ('list', 'new')", name="ck_records_side"),
    Index("ix_records_run_side", "run_id", "side"),
    Index("ix_records_identity", "identity_hash"),
    # On the applicant side source_key is the admission ID: the applicant's
    # identity across runs, where identity_hash is the identity of their data.
    Index("ix_records_source_key", "side", "source_key", "record_id"),
    **_NEVER_REUSE_IDS,
)

t_pairs = Table(
    "pairs",
    metadata,
    Column("pair_id", Integer, primary_key=True),
    Column("run_id", Integer, ForeignKey("runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("pair_key", Text, nullable=False),
    Column(
        "new_record_id",
        Integer,
        ForeignKey("records.record_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "list_record_id",
        Integer,
        ForeignKey("records.record_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("rank", Integer),
    Column("total", Float),
    Column("raw_total", Float),
    Column("bucket", Text),
    Column("coverage", Float),
    Column("confidence", Float),
    Column("name_score", Float),
    Column("father_score", Float),
    Column("mother_score", Float),
    Column("dob_score", Float),
    Column("mobile_score", Float),
    Column("name_sim", Float),
    Column("father_sim", Float),
    Column("mother_sim", Float),
    Column("dob_tier", Text),
    Column("mobile_tier", Text),
    Column("contradictions", Text),
    Column("contradiction_weight", Float),
    Column("flags", Text),
    Column("detail_json", Text),
    UniqueConstraint("run_id", "new_record_id", "list_record_id", name="uq_pairs_run_new_list"),
    **_NEVER_REUSE_IDS,
)
Index("ix_pairs_key", t_pairs.c.pair_key)
Index("ix_pairs_bucket", t_pairs.c.run_id, t_pairs.c.bucket, t_pairs.c.total.desc())

# match = Fail, not_match = Pass, policy = Proceed as per policy (a match, decided
# outside the application), unsure = only in older outcomes.
_VERDICTS = "verdict IN ('match', 'not_match', 'unsure', 'policy')"

t_decisions = Table(
    "decisions",
    metadata,
    Column("decision_id", Integer, primary_key=True),
    Column("pair_key", Text, nullable=False, unique=True),
    Column("verdict", Text, nullable=False),
    Column("reviewer", Text),
    Column("decided_at", Text),
    Column("notes", Text),
    Column("run_id", Integer),
    CheckConstraint(_VERDICTS, name="ck_decisions_verdict"),
    **_NEVER_REUSE_IDS,
)

# Every outcome ever recorded, oldest first. `decisions` above stays the
# one-row-per-pair "current outcome" that every reader joins against; this is
# what keeps a changed outcome from erasing the one it replaced.
t_decision_history = Table(
    "decision_history",
    metadata,
    Column("history_id", Integer, primary_key=True),
    Column("pair_key", Text, nullable=False),
    Column("verdict", Text, nullable=False),
    Column("reviewer", Text),
    Column("reviewer_email", Text),
    Column("decided_at", Text),
    Column("notes", Text),
    Column("run_id", Integer),
    Column("source", Text),
    CheckConstraint(_VERDICTS, name="ck_decision_history_verdict"),
    Index("ix_decision_history_key", "pair_key", "history_id"),
    **_NEVER_REUSE_IDS,
)

# Every admission ID in the file a run scored, carried over or not: the
# applicants that file holds. Carried-over applicants have no record in the
# run, so this is the only place their membership is kept.
t_run_roster = Table(
    "run_roster",
    metadata,
    Column("run_id", Integer, ForeignKey("runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("source_key", Text, nullable=False),
    PrimaryKeyConstraint("run_id", "source_key"),
)

t_token_idf = Table(
    "token_idf",
    metadata,
    Column("run_id", Integer, ForeignKey("runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("field", Text, nullable=False),
    Column("token", Text, nullable=False),
    Column("doc_count", Integer),
    Column("idf", Float),
    PrimaryKeyConstraint("run_id", "field", "token"),
)

ENGINE_TABLES = tuple(metadata.tables)

# Columns added after the first databases were made. CREATE TABLE leaves an
# existing table as it was, so an older SQLite file gets these added. Records
# added before the Black / Grey split read as Black; runs from before
# carry-over have no scored_against, so nothing they scored is carried over --
# it is scored again, which is the safe direction.
_LATER_COLUMNS = (
    ("records", "list_type"),
    ("runs", "scored_count"),
    ("runs", "scored_against"),
    *(("records", key) for key in LISTING_KEYS),
    *(("records", key) for key in PROFILE_KEYS),
)


def ensure_schema(conn: Connection) -> None:
    """Create whatever engine tables are missing, and bring old ones up to date.

    Does not commit; connect() does, and an Alembic migration commits as part
    of its own transaction.
    """
    metadata.create_all(conn, checkfirst=True)
    inspector = inspect(conn)
    for table, column in _LATER_COLUMNS:
        if column not in {c["name"] for c in inspector.get_columns(table)}:
            kind = "INTEGER" if column.endswith("_count") else "TEXT"
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {kind}"))
            inspector.clear_cache()
    # The Greylist was called the Bluelist, and records stored then say "blue".
    # Renamed in place, once: afterwards nothing matches.
    conn.execute(text("UPDATE records SET list_type = 'grey' WHERE list_type = 'blue'"))
    # Decisions made before history existed get one entry each, once, so "the
    # latest history row is the current outcome" holds for every pair.
    conn.execute(
        text(
            """INSERT INTO decision_history
                   (pair_key, verdict, reviewer, decided_at, notes, run_id, source)
               SELECT d.pair_key, d.verdict, d.reviewer, d.decided_at, d.notes,
                      d.run_id, 'backfill'
               FROM decisions d
               WHERE NOT EXISTS (
                   SELECT 1 FROM decision_history h WHERE h.pair_key = d.pair_key
               )"""
        )
    )


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------

_engines: dict[str, Engine] = {}
_schema_checked: set[str] = set()


def url_for(target: str | Path) -> str:
    """A SQLAlchemy URL for `target`: a URL as given, or a SQLite file path."""
    if isinstance(target, str) and "://" in target:
        return target
    return f"sqlite+pysqlite:///{Path(target).as_posix()}"


def engine_for(target: str | Path) -> Engine:
    url = url_for(target)
    eng = _engines.get(url)
    if eng is None:
        if url.startswith("sqlite"):
            # No pool: a file database costs nothing to open, and a pooled
            # connection would hold the file open after close() -- which on
            # Windows stops it being moved or deleted.
            eng = create_engine(url, poolclass=NullPool)

            @event.listens_for(eng, "connect")
            def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - driver glue
                cur = dbapi_conn.cursor()
                # Off by default in SQLite, and needed for ON DELETE CASCADE.
                cur.execute("PRAGMA foreign_keys = ON")
                # The API and the worker write to the same file.
                cur.execute("PRAGMA busy_timeout = 10000")
                cur.close()
        else:
            eng = create_engine(url, pool_pre_ping=True)
        _engines[url] = eng
    return eng


def connect(target: str | Path) -> Connection:
    """A connection to the engine database, with its schema in place.

    SQLite's schema is checked on every connect, as it always was -- a file
    can be swapped for an older one at any time. A server database is checked
    once per process; in deployment Alembic has already built it.
    """
    eng = engine_for(target)
    conn = eng.connect()
    url = url_for(target)
    if eng.dialect.name == "sqlite" or url not in _schema_checked:
        try:
            ensure_schema(conn)
            conn.commit()
        except Exception:
            conn.close()
            raise
        _schema_checked.add(url)
    return conn


def dispose_engines() -> None:
    """Close every pooled connection. For tests, and for a clean shutdown."""
    for eng in _engines.values():
        eng.dispose()
    _engines.clear()
    _schema_checked.clear()


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------


def _stmt(sql: str, expanding: Iterable[str]):
    stmt = text(sql)
    names = tuple(expanding)
    if names:
        # An expanding parameter renders as IN (:p_1, :p_2, ...), so a list
        # binds as one parameter on either database.
        stmt = stmt.bindparams(*(bindparam(name, expanding=True) for name in names))
    return stmt


def rows(
    conn: Connection, sql: str, params: dict | None = None, expanding: Iterable[str] = ()
) -> list[RowMapping]:
    """Rows as mappings: row["column"], dict(row), row.keys()."""
    return list(conn.execute(_stmt(sql, expanding), params or {}).mappings().all())


def scalar(
    conn: Connection, sql: str, params: dict | None = None, expanding: Iterable[str] = ()
) -> Any:
    return conn.execute(_stmt(sql, expanding), params or {}).scalar()



def _upsert(conn: Connection, table: Table, values: list[dict], keys: tuple[str, ...], *, update: bool) -> None:
    """INSERT ... ON CONFLICT, in the dialect's own spelling.

    update=True replaces the conflicting row's other columns (SQLite's old
    INSERT OR REPLACE, without giving the row a new id); update=False keeps
    the existing row (INSERT OR IGNORE).
    """
    if not values:
        return
    # Postgres refuses an ON CONFLICT DO UPDATE that meets the same key twice
    # in one statement; SQLite's INSERT OR REPLACE let the last one win. Keep
    # that: last occurrence of each key, in first-seen order.
    unique: dict[tuple, dict] = {}
    for value in values:
        unique[tuple(value[k] for k in keys)] = value
    values = list(unique.values())
    if conn.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    stmt = dialect_insert(table)
    if update:
        stmt = stmt.on_conflict_do_update(
            index_elements=list(keys),
            set_={
                c.name: stmt.excluded[c.name]
                for c in table.columns
                if c.name not in keys and not c.primary_key
            },
        )
    else:
        stmt = stmt.on_conflict_do_nothing(index_elements=list(keys))
    conn.execute(stmt, values)


def _now() -> str:
    # In the display zone (IST) with its offset, whatever the machine's zone.
    return clock.now_text()


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def pair_key(new_rec: Record, list_rec: Record) -> str:
    """Order-independent, run-independent identity for a candidate pair."""
    ends = sorted([new_rec.identity_hash, list_rec.identity_hash])
    return hashlib.sha1("|".join(ends).encode("utf-8")).hexdigest()


def start_run(
    conn: Connection,
    list_file: str,
    new_file: str,
    list_count: int,
    new_count: int,
    config_json: str,
    notes: str | None = None,
) -> int:
    run_id = conn.execute(
        insert(t_runs).returning(t_runs.c.run_id),
        {
            "created_at": _now(),
            "list_file": list_file,
            "new_file": new_file,
            "list_count": list_count,
            "new_count": new_count,
            "pair_count": 0,
            "config_json": config_json,
            "notes": notes,
        },
    ).scalar_one()
    conn.commit()
    return int(run_id)


def _record_values(run_id: int, rec: Record) -> dict:
    return {
        "run_id": run_id,
        "side": rec.side,
        "source_row": rec.source_row,
        "source_key": None if rec.source_key is None else str(rec.source_key),
        "identity_hash": rec.identity_hash,
        "raw_name": rec.name.raw,
        "raw_father": rec.father.raw,
        "raw_mother": rec.mother.raw,
        "raw_dob": rec.dob.raw,
        "raw_mobile": rec.mobile.raw,
        "gender": rec.gender,
        "norm_name": rec.name.normalised,
        "norm_father": rec.father.normalised,
        "norm_mother": rec.mother.normalised,
        "name_json": json.dumps(rec.name.as_dict()),
        "father_json": json.dumps(rec.father.as_dict()),
        "mother_json": json.dumps(rec.mother.as_dict()),
        "mobile_json": json.dumps(rec.mobile.as_dict()),
        "mobile_flags": ",".join(rec.mobile.flags()),
        "dob_iso": rec.dob.iso(),
        "dob_year": rec.dob.year,
        "dob_flags": ",".join(rec.dob_flags()),
        "present_fields": ",".join(sorted(rec.present_fields())),
        "extra_json": json.dumps(rec.extra, default=str),
        "list_type": rec.list_type,
        **{key: rec.listing.get(key) for key in LISTING_KEYS},
        **{key: rec.profile.get(key) for key in PROFILE_KEYS},
    }


def insert_records(conn: Connection, run_id: int, records: list[Record]) -> None:
    """Assigns `record_id` back onto each Record in place.

    One multi-row INSERT ... RETURNING per batch rather than a round trip per
    record: tens of thousands of list records over a network connection to
    Cloud SQL would otherwise take minutes before scoring even starts.
    sort_by_parameter_order guarantees the ids come back in input order.
    """
    if not records:
        return
    result = conn.execute(
        insert(t_records).returning(t_records.c.record_id, sort_by_parameter_order=True),
        [_record_values(run_id, rec) for rec in records],
    )
    for rec, record_id in zip(records, result.scalars().all(), strict=True):
        rec.record_id = int(record_id)
    conn.commit()


def insert_token_idf(
    conn: Connection, run_id: int, field: str, weights: TokenWeights
) -> None:
    _upsert(
        conn,
        t_token_idf,
        [
            {
                "run_id": run_id,
                "field": field,
                "token": token,
                "doc_count": weights.doc_count.get(token, 0),
                "idf": idf,
            }
            for token, idf in weights.idf.items()
        ],
        ("run_id", "field", "token"),
        update=True,
    )
    conn.commit()


def insert_pairs(
    conn: Connection,
    run_id: int,
    rows_: list[tuple[Record, Record, PairScore, int]],
) -> None:
    _upsert(
        conn,
        t_pairs,
        [
            {
                "run_id": run_id,
                "pair_key": pair_key(new_rec, list_rec),
                "new_record_id": new_rec.record_id,
                "list_record_id": list_rec.record_id,
                "rank": rank,
                "total": score.total,
                "raw_total": score.raw_total,
                "bucket": score.bucket,
                "coverage": score.coverage,
                "confidence": score.confidence,
                "name_score": score.name_points,
                "father_score": score.father_points,
                "mother_score": score.mother_points,
                "dob_score": score.dob_points,
                "mobile_score": score.mobile_points,
                "name_sim": score.name_sim,
                "father_sim": score.father_sim,
                "mother_sim": score.mother_sim,
                "dob_tier": score.dob_tier,
                "mobile_tier": score.mobile_tier,
                "contradictions": ",".join(score.contradictions),
                "contradiction_weight": score.contradiction_weight,
                "flags": ",".join(score.flags),
                "detail_json": json.dumps(score.detail),
            }
            for new_rec, list_rec, score, rank in rows_
        ],
        ("run_id", "new_record_id", "list_record_id"),
        update=True,
    )
    conn.execute(
        text(
            "UPDATE runs SET pair_count = "
            "(SELECT COUNT(*) FROM pairs WHERE run_id = :run_id) WHERE run_id = :run_id"
        ),
        {"run_id": run_id},
    )
    conn.commit()


def insert_roster(conn: Connection, run_id: int, records: list[Record]) -> None:
    _upsert(
        conn,
        t_run_roster,
        # One row per admission ID: a file listing someone twice is one
        # applicant on the roster.
        [
            {"run_id": run_id, "source_key": key}
            for key in dict.fromkeys(str(rec.source_key) for rec in records if rec.source_key)
        ],
        ("run_id", "source_key"),
        update=False,
    )
    conn.commit()


def finish_run(
    conn: Connection, run_id: int, scored_count: int, scored_against: str
) -> None:
    conn.execute(
        text(
            "UPDATE runs SET scored_count = :scored_count, "
            "scored_against = :scored_against WHERE run_id = :run_id"
        ),
        {"scored_count": scored_count, "scored_against": scored_against, "run_id": run_id},
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def _in(run_ids) -> tuple[str, dict, tuple[str, ...]]:
    """An `IN (...)` clause over run_ids, or one matching every run for None.

    Returned as (sql, params, expanding names) for rows()/scalar().
    """
    if run_ids is None:
        return "1 = 1", {}, ()
    return "run_id IN :run_ids", {"run_ids": list(run_ids) or [-1]}, ("run_ids",)


def latest_versions(conn: Connection, run_ids=None) -> dict[str, tuple[str, str | None]]:
    """admission ID -> (identity_hash, scored_against) of its latest version.

    The latest version is the newest applicant record carrying that ID among
    `run_ids` (every run, for None). An applicant whose data and scoring basis
    both match it was already scored and need not be again.
    """
    where, params, expanding = _in(run_ids)
    found = rows(
        conn,
        f"""SELECT n.source_key, n.identity_hash, r.scored_against
            FROM records n JOIN runs r ON r.run_id = n.run_id
            WHERE n.record_id IN (
                SELECT MAX(record_id) FROM records
                WHERE side = 'new' AND source_key IS NOT NULL AND {where}
                GROUP BY source_key
            )""",
        params,
        expanding,
    )
    return {r["source_key"]: (r["identity_hash"], r["scored_against"]) for r in found}


def superseded_records(conn: Connection, run_ids) -> dict[int, str]:
    """Applicant records replaced by a later version: record_id -> admission ID.

    A later version exists when the same admission ID was scored again in a
    later run -- because its data changed, or what it was scored against did.
    Its pairs leave the queue and the results; the later version's take over.
    """
    where, params, expanding = _in(run_ids)
    found = rows(
        conn,
        f"""SELECT record_id, source_key FROM records
            WHERE side = 'new' AND source_key IS NOT NULL AND {where}
              AND record_id NOT IN (
                  SELECT MAX(record_id) FROM records
                  WHERE side = 'new' AND source_key IS NOT NULL AND {where}
                  GROUP BY source_key
              )""",
        params,
        expanding,
    )
    return {r["record_id"]: r["source_key"] for r in found}


def removed_records(conn: Connection, run_ids) -> dict[int, str | None]:
    """Applicant records no longer in the applicant file: record_id ->
    admission ID.

    The file is the one the latest of `run_ids` scored. Anyone not in it --
    left out of a replacement file -- is removed from the queue and the
    results; their outcomes are kept, and come back if they return. Runs
    from before rosters were kept remove nobody.
    """
    where, params, expanding = _in(run_ids)
    latest = scalar(conn, f"SELECT MAX(run_id) FROM run_roster WHERE {where}", params, expanding)
    if latest is None:
        return {}
    found = rows(
        conn,
        f"""SELECT record_id, source_key FROM records
            WHERE side = 'new' AND {where}
              AND (source_key IS NULL OR source_key NOT IN (
                  SELECT source_key FROM run_roster WHERE run_id = :latest
              ))""",
        {**params, "latest": latest},
        expanding,
    )
    return {r["record_id"]: r["source_key"] for r in found}


def previous_versions(
    conn: Connection,
    admission_id: str,
    record_id: int,
    identity: str,
    run_ids,
) -> list[RowMapping]:
    """Earlier versions of an applicant whose data differed, newest first.

    A version with the same data was only re-scored -- against a changed
    list, say -- and its pairs share pair_keys with this one, so its outcomes
    already carry over and are not "previous".
    """
    where, params, expanding = _in(run_ids)
    return rows(
        conn,
        f"""SELECT record_id, run_id, identity_hash, source_row,
                   raw_name, raw_father, raw_mother, raw_dob, raw_mobile
            FROM records
            WHERE side = 'new' AND source_key = :admission_id AND record_id < :record_id
              AND identity_hash != :identity AND {where}
            ORDER BY record_id DESC""",
        {**params, "admission_id": admission_id, "record_id": record_id, "identity": identity},
        expanding,
    )


def decided_pairs_of(conn: Connection, record_ids: list[int]) -> list[RowMapping]:
    """Every decided pair of these applicant records, newest record first."""
    if not record_ids:
        return []
    return rows(
        conn,
        """SELECT p.pair_key, p.run_id, p.new_record_id, p.bucket, p.total,
                  l.identity_hash AS list_identity, l.raw_name AS list_name,
                  l.source_key AS list_key,
                  COALESCE(l.list_type, 'black') AS list_type
           FROM pairs p
           JOIN records l ON l.record_id = p.list_record_id
           JOIN decisions d ON d.pair_key = p.pair_key
           WHERE p.new_record_id IN :record_ids
           ORDER BY p.new_record_id DESC, p.rank, p.pair_id""",
        {"record_ids": list(record_ids)},
        ("record_ids",),
    )


_LIST_COLUMNS = """l.source_key AS list_key, l.identity_hash AS list_identity,
                  COALESCE(l.list_type, 'black') AS list_type,
                  l.raw_name AS list_name, l.raw_father AS list_father,
                  l.raw_mother AS list_mother, l.raw_dob AS list_dob,
                  l.raw_mobile AS list_mobile"""


def decided_pairs_by_entry(
    conn: Connection, run_ids, admission_id: str | None = None
) -> list[RowMapping]:
    """Every decided pair of these runs whose applicant has an admission ID
    and whose classified record has a classified ID, oldest run first: the
    versions of each (applicant, classified entry) a reviewer has judged.
    Pairs without both IDs cannot be followed from one version to the next.
    With `admission_id`, only that applicant's."""
    run_ids = list(run_ids) or [-1]
    only = "AND n.source_key = :admission_id" if admission_id else ""
    return rows(
        conn,
        f"""SELECT p.pair_key, p.run_id, p.pair_id, p.bucket, p.total,
                   n.source_key AS new_key, {_LIST_COLUMNS}
            FROM pairs p
            JOIN records n ON n.record_id = p.new_record_id
            JOIN records l ON l.record_id = p.list_record_id
            JOIN decisions d ON d.pair_key = p.pair_key
            WHERE p.run_id IN :run_ids
              AND n.source_key IS NOT NULL AND n.source_key != ''
              AND l.source_key IS NOT NULL AND l.source_key != ''
              {only}
            ORDER BY p.run_id, p.pair_id""",
        {"run_ids": run_ids, "admission_id": admission_id},
        ("run_ids",),
    )


def list_entries_of_run(conn: Connection, run_id: int) -> dict[str, RowMapping]:
    """The classified list one run screened against: classified ID -> record."""
    found = rows(
        conn,
        f"""SELECT {_LIST_COLUMNS}
            FROM records l
            WHERE l.side = 'list' AND l.run_id = :run_id
              AND l.source_key IS NOT NULL AND l.source_key != ''""",
        {"run_id": run_id},
    )
    return {r["list_key"]: r for r in found}


def list_identities_of(conn: Connection, record_id: int) -> set[str]:
    """Identities of the classified records this applicant record was paired with."""
    return {
        r["identity_hash"]
        for r in rows(
            conn,
            """SELECT l.identity_hash FROM pairs p
               JOIN records l ON l.record_id = p.list_record_id
               WHERE p.new_record_id = :record_id""",
            {"record_id": record_id},
        )
    }


def latest_run(conn: Connection) -> int | None:
    value = scalar(conn, "SELECT MAX(run_id) FROM runs")
    return int(value) if value is not None else None


REVIEW_BUCKETS = ("strong", "medium", "low")

# The review order: the order of the review workbook's sheets and of the web
# queue. pair_id last, so ties are broken the same way every time.
#
# coverage is rounded through NUMERIC because Postgres has no two-argument
# ROUND for double precision, then cast back so both databases return a float.
_REVIEW_SELECT = """SELECT p.pair_id, p.pair_key, p.run_id, p.rank, p.total, p.bucket,
                   CAST(ROUND(CAST(p.coverage AS NUMERIC), 2) AS DOUBLE PRECISION) AS coverage,
                   p.name_score, p.father_score, p.mother_score,
                   p.dob_score, p.mobile_score,
                   p.name_sim, p.father_sim, p.mother_sim,
                   p.dob_tier, p.mobile_tier, p.contradictions,
                   p.contradiction_weight, p.flags, p.detail_json,
                   p.new_record_id,
                   n.source_row AS new_row, n.source_key AS new_key,
                   n.identity_hash AS new_identity,
                   l.identity_hash AS list_identity,
                   n.raw_name AS new_name, n.raw_father AS new_father,
                   n.raw_mother AS new_mother, n.raw_dob AS new_dob,
                   n.raw_mobile AS new_mobile,
                   l.source_row AS list_row, l.source_key AS list_key,
                   l.raw_name AS list_name, l.raw_father AS list_father,
                   l.raw_mother AS list_mother, l.raw_dob AS list_dob,
                   l.raw_mobile AS list_mobile,
                   COALESCE(l.list_type, 'black') AS list_type,
                   l.spoc_reference AS list_spoc_reference, l.created_by AS list_created_by,
                   l.created_date AS list_created_date,
                   l.last_modified_by AS list_last_modified_by,
                   l.last_modified_date AS list_last_modified_date,
                   l.reason AS list_reason, l.comments AS list_comments,
                   l.campus AS list_campus,
                   d.verdict, d.reviewer, d.notes, d.decided_at
            FROM pairs p
            JOIN records n ON n.record_id = p.new_record_id
            JOIN records l ON l.record_id = p.list_record_id
            LEFT JOIN decisions d ON d.pair_key = p.pair_key
            WHERE {where}
            ORDER BY CASE p.bucket WHEN 'strong' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,
                     p.total DESC, n.source_row, p.pair_id"""


def review_rows(
    conn: Connection, run_id: int, buckets: tuple[str, ...] = REVIEW_BUCKETS
) -> list[RowMapping]:
    return rows(
        conn,
        _REVIEW_SELECT.format(where="p.run_id = :run_id AND p.bucket IN :buckets"),
        {"run_id": run_id, "buckets": list(buckets)},
        ("buckets",),
    )


def other_fails(conn: Connection, new_record_id: int, key: str) -> list[RowMapping]:
    """The applicant record's other reviewable matches whose current outcome
    says they are that person -- a Fail ("match") or Proceed as per policy
    ("policy"): the classified entries this applicant has already been found
    to be. Best first, each entry once."""
    return rows(
        conn,
        """SELECT DISTINCT p.pair_key, p.rank, d.verdict, l.raw_name AS list_name,
                  l.source_key AS list_key
           FROM pairs p
           JOIN decisions d ON d.pair_key = p.pair_key
           JOIN records l ON l.record_id = p.list_record_id
           WHERE p.new_record_id = :record_id AND p.pair_key != :key
             AND p.bucket IN :buckets AND d.verdict IN ('match', 'policy')
           ORDER BY p.rank, p.pair_key""",
        {"record_id": new_record_id, "key": key, "buckets": list(REVIEW_BUCKETS)},
        ("buckets",),
    )


def unmatched_rows(conn: Connection, run_id: int) -> list[RowMapping]:
    """New records in a run with no reviewable pair: nothing on the
    classified list came close, so there is nothing to review. In file order."""
    return rows(
        conn,
        """SELECT n.record_id, n.identity_hash, n.source_row, n.source_key,
                  n.raw_name, n.raw_father, n.raw_mother, n.raw_dob, n.raw_mobile
           FROM records n
           WHERE n.run_id = :run_id AND n.side = 'new'
             AND NOT EXISTS (
                 SELECT 1 FROM pairs p
                 WHERE p.new_record_id = n.record_id AND p.bucket IN :buckets
             )
           ORDER BY n.source_row, n.record_id""",
        {"run_id": run_id, "buckets": list(REVIEW_BUCKETS)},
        ("buckets",),
    )


def pair_rows(conn: Connection, key: str, run_id: int) -> list[RowMapping]:
    """The reviewable rows for one pair key within one run, in review order.

    Usually one. More when the admission file holds the same person twice:
    pair_key hashes identities, not rows.
    """
    return rows(
        conn,
        _REVIEW_SELECT.format(
            where="p.pair_key = :key AND p.run_id = :run_id AND p.bucket IN :buckets"
        ),
        {"key": key, "run_id": run_id, "buckets": list(REVIEW_BUCKETS)},
        ("buckets",),
    )


def run_weights(conn: Connection, run_id: int) -> dict[str, float]:
    """Base field weights the run was scored with."""
    from .config import MatchConfig, Weights

    raw = scalar(conn, "SELECT config_json FROM runs WHERE run_id = :run_id", {"run_id": run_id})
    if raw:
        try:
            return MatchConfig.from_dict(json.loads(raw)).weights.as_map()
        except (ValueError, TypeError):
            pass
    return Weights().as_map()


def decision_history(conn: Connection, key: str, since: int = 0) -> list[RowMapping]:
    """Every outcome recorded for a pair, newest first.

    Ordered by insertion, not by decided_at: timestamps are text and would
    sort wrongly the moment two formats met. With `since`, only outcomes
    recorded after that history_id -- those of the current review cycle.
    """
    return rows(
        conn,
        """SELECT history_id, verdict, reviewer, reviewer_email, decided_at, notes,
                  run_id, source
           FROM decision_history WHERE pair_key = :key AND history_id > :since
           ORDER BY history_id DESC""",
        {"key": key, "since": since},
    )


def current_verdict(conn: Connection, key: str) -> str | None:
    """The pair's current outcome, read now rather than from an earlier query."""
    return scalar(conn, "SELECT verdict FROM decisions WHERE pair_key = :key", {"key": key})


def lock_applicant(conn: Connection, new_record_id: int) -> None:
    """Hold the applicant's record until this transaction commits.

    Two reviewers saving decisions on the same applicant at the same moment
    are taken one after the other: the second then sees the first's outcome
    when it checks for a clash, or for a second Fail. A no-op write rather than
    SELECT ... FOR UPDATE, because SQLite has no such clause: there it takes
    the database's write lock, on Postgres the row's."""
    conn.execute(
        text("UPDATE records SET record_id = record_id WHERE record_id = :id"),
        {"id": new_record_id},
    )


def history_floor(conn: Connection) -> int:
    """The newest history_id so far, or 0: where a new review cycle starts."""
    value = scalar(conn, "SELECT MAX(history_id) FROM decision_history")
    return int(value) if value is not None else 0


def clear_current_outcomes(conn: Connection) -> int:
    """Empty `decisions`, the one-row-per-pair current outcome, for a new
    review cycle. Returns how many were cleared.

    Nothing is lost: every outcome is in decision_history, which is never
    touched. Afterwards no pair has an outcome until one is recorded again.
    Does not commit.
    """
    return conn.execute(text("DELETE FROM decisions")).rowcount or 0


def latest_history_ids(conn: Connection, keys: list[str]) -> dict[str, int]:
    """pair_key -> its newest history_id: which outcome was recorded last."""
    if not keys:
        return {}
    return {
        r["pair_key"]: r["last"]
        for r in rows(
            conn,
            """SELECT pair_key, MAX(history_id) AS last FROM decision_history
               WHERE pair_key IN :keys GROUP BY pair_key""",
            {"keys": list(keys)},
            ("keys",),
        )
    }


def record_decision(
    conn: Connection,
    key: str,
    verdict: str,
    reviewer: str | None,
    notes: str | None,
    run_id: int | None = None,
    *,
    reviewer_email: str | None = None,
    source: str | None = None,
    since: int = 0,
    always_write: bool = False,
) -> tuple[dict, bool]:
    """Record an outcome: the current one in `decisions`, and appended to history.

    Returns (the stored outcome, whether anything was written). Repeating the
    current outcome exactly -- same verdict, notes and reviewer -- writes
    nothing: a retried request, or the same workbook imported twice, is not a
    second decision.

    `since` is the current review cycle's history floor: an outcome from an
    earlier cycle is not "the current outcome", so repeating it is recorded.

    `always_write` records even an exact repeat: a reviewer confirming an
    outcome again because the classified entry behind it changed is a new
    decision, and must be on record as one.

    Does not commit. The caller does, so an outcome and whatever must travel
    with it (the API's audit row) land together or not at all.
    """
    history = decision_history(conn, key, since)
    latest = history[0] if history else None
    same_reviewer = (
        latest is not None
        and (
            latest["reviewer_email"] == reviewer_email
            if reviewer_email
            else latest["reviewer"] == reviewer
        )
    )
    if (
        not always_write
        and latest is not None
        and same_reviewer
        and latest["verdict"] == verdict
        and (latest["notes"] or None) == (notes or None)
    ):
        return dict(latest), False

    values = {
        "pair_key": key,
        "verdict": verdict,
        "reviewer": reviewer,
        "reviewer_email": reviewer_email,
        "decided_at": _now(),
        "notes": notes,
        "run_id": run_id,
        "source": source,
    }
    # Same spelling on SQLite (3.24+) and Postgres.
    conn.execute(
        text(
            """INSERT INTO decisions (pair_key, verdict, reviewer, decided_at, notes, run_id)
               VALUES (:pair_key, :verdict, :reviewer, :decided_at, :notes, :run_id)
               ON CONFLICT (pair_key) DO UPDATE SET
                   verdict    = excluded.verdict,
                   reviewer   = excluded.reviewer,
                   decided_at = excluded.decided_at,
                   notes      = excluded.notes,
                   run_id     = excluded.run_id"""
        ),
        values,
    )
    conn.execute(insert(t_decision_history), values)
    return (
        {name: values[name] for name in (
            "verdict", "reviewer", "reviewer_email", "decided_at", "notes", "run_id", "source"
        )},
        True,
    )


def upsert_decision(
    conn: Connection,
    key: str,
    verdict: str,
    reviewer: str | None,
    notes: str | None,
    run_id: int | None = None,
) -> None:
    """The workbook import's write. History is kept here too."""
    record_decision(conn, key, verdict, reviewer, notes, run_id, source="import")


def decided_keys(conn: Connection) -> set[str]:
    return {r["pair_key"] for r in rows(conn, "SELECT pair_key FROM decisions")}


def known_pair_keys(conn: Connection) -> set[str]:
    return {r["pair_key"] for r in rows(conn, "SELECT DISTINCT pair_key FROM pairs")}


def bucket_counts(conn: Connection, run_id: int) -> dict[str, int]:
    found = rows(
        conn,
        "SELECT bucket, COUNT(*) AS n FROM pairs WHERE run_id = :run_id GROUP BY bucket",
        {"run_id": run_id},
    )
    return {r["bucket"]: r["n"] for r in found}
