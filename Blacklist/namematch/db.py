"""SQLite persistence.

Design note on `pair_key`: it is a hash of the two records' *normalised
identities*, not of their row numbers or database ids. So if you re-upload the
same spreadsheets next month, reviewer decisions attach to the same logical
pairs and nobody re-adjudicates work already done.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import sqlite3
from pathlib import Path

from .normalise import Record
from .scoring import PairScore, TokenWeights

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
    run_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT    NOT NULL,
    list_file   TEXT,
    new_file    TEXT,
    list_count  INTEGER,
    new_count   INTEGER,
    pair_count  INTEGER,
    config_json TEXT,
    notes       TEXT
);

CREATE TABLE IF NOT EXISTS records (
    record_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        INTEGER NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    side          TEXT    NOT NULL CHECK (side IN ('list', 'new')),
    source_row    INTEGER,
    source_key    TEXT,
    identity_hash TEXT    NOT NULL,
    raw_name      TEXT,
    raw_father    TEXT,
    raw_mother    TEXT,
    raw_dob       TEXT,
    raw_mobile    TEXT,
    gender        TEXT,
    norm_name     TEXT,
    norm_father   TEXT,
    norm_mother   TEXT,
    name_json     TEXT,
    father_json   TEXT,
    mother_json   TEXT,
    mobile_json   TEXT,
    mobile_flags  TEXT,
    dob_iso       TEXT,
    dob_year      INTEGER,
    dob_flags     TEXT,
    present_fields TEXT,
    extra_json    TEXT
);
CREATE INDEX IF NOT EXISTS ix_records_run_side ON records(run_id, side);
CREATE INDEX IF NOT EXISTS ix_records_identity ON records(identity_hash);

CREATE TABLE IF NOT EXISTS pairs (
    pair_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id         INTEGER NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    pair_key       TEXT    NOT NULL,
    new_record_id  INTEGER NOT NULL REFERENCES records(record_id) ON DELETE CASCADE,
    list_record_id INTEGER NOT NULL REFERENCES records(record_id) ON DELETE CASCADE,
    rank           INTEGER,
    total          REAL,
    raw_total      REAL,
    bucket         TEXT,
    coverage       REAL,
    confidence     REAL,
    name_score     REAL,
    father_score   REAL,
    mother_score   REAL,
    dob_score      REAL,
    mobile_score   REAL,
    name_sim       REAL,
    father_sim     REAL,
    mother_sim     REAL,
    dob_tier       TEXT,
    mobile_tier    TEXT,
    contradictions TEXT,
    contradiction_weight REAL,
    flags          TEXT,
    detail_json    TEXT,
    UNIQUE (run_id, new_record_id, list_record_id)
);
CREATE INDEX IF NOT EXISTS ix_pairs_key    ON pairs(pair_key);
CREATE INDEX IF NOT EXISTS ix_pairs_bucket ON pairs(run_id, bucket, total DESC);

CREATE TABLE IF NOT EXISTS decisions (
    decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
    pair_key    TEXT    NOT NULL UNIQUE,
    verdict     TEXT    NOT NULL CHECK (verdict IN ('match', 'not_match', 'unsure')),
    reviewer    TEXT,
    decided_at  TEXT,
    notes       TEXT,
    run_id      INTEGER
);

-- Every outcome ever recorded, oldest first. `decisions` above stays the
-- one-row-per-pair "current outcome" that every reader joins against; this is
-- what keeps a changed outcome from erasing the one it replaced.
CREATE TABLE IF NOT EXISTS decision_history (
    history_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    pair_key       TEXT    NOT NULL,
    verdict        TEXT    NOT NULL CHECK (verdict IN ('match', 'not_match', 'unsure')),
    reviewer       TEXT,
    reviewer_email TEXT,
    decided_at     TEXT,
    notes          TEXT,
    run_id         INTEGER,
    source         TEXT
);
CREATE INDEX IF NOT EXISTS ix_decision_history_key ON decision_history(pair_key, history_id);

-- Decisions made before history existed get one entry each, once, so "the
-- latest history row is the current outcome" holds for every pair.
INSERT INTO decision_history (pair_key, verdict, reviewer, decided_at, notes, run_id, source)
    SELECT d.pair_key, d.verdict, d.reviewer, d.decided_at, d.notes, d.run_id, 'backfill'
    FROM decisions d
    WHERE NOT EXISTS (SELECT 1 FROM decision_history h WHERE h.pair_key = d.pair_key);

CREATE TABLE IF NOT EXISTS token_idf (
    run_id    INTEGER NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    field     TEXT    NOT NULL,
    token     TEXT    NOT NULL,
    doc_count INTEGER,
    idf       REAL,
    PRIMARY KEY (run_id, field, token)
);
"""


def pair_key(new_rec: Record, list_rec: Record) -> str:
    """Order-independent, run-independent identity for a candidate pair."""
    ends = sorted([new_rec.identity_hash, list_rec.identity_hash])
    return hashlib.sha1("|".join(ends).encode("utf-8")).hexdigest()


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def start_run(
    conn: sqlite3.Connection,
    list_file: str,
    new_file: str,
    list_count: int,
    new_count: int,
    config_json: str,
    notes: str | None = None,
) -> int:
    cur = conn.execute(
        """INSERT INTO runs (created_at, list_file, new_file, list_count,
                             new_count, pair_count, config_json, notes)
           VALUES (?, ?, ?, ?, ?, 0, ?, ?)""",
        (
            _dt.datetime.now().isoformat(timespec="seconds"),
            list_file,
            new_file,
            list_count,
            new_count,
            config_json,
            notes,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def insert_records(conn: sqlite3.Connection, run_id: int, records: list[Record]) -> None:
    """Assigns `record_id` back onto each Record in place."""
    for rec in records:
        cur = conn.execute(
            """INSERT INTO records (run_id, side, source_row, source_key,
                   identity_hash, raw_name, raw_father, raw_mother, raw_dob,
                   raw_mobile, gender, norm_name, norm_father, norm_mother,
                   name_json, father_json, mother_json, mobile_json,
                   mobile_flags, dob_iso, dob_year, dob_flags, present_fields,
                   extra_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id,
                rec.side,
                rec.source_row,
                rec.source_key,
                rec.identity_hash,
                rec.name.raw,
                rec.father.raw,
                rec.mother.raw,
                rec.dob.raw,
                rec.mobile.raw,
                rec.gender,
                rec.name.normalised,
                rec.father.normalised,
                rec.mother.normalised,
                json.dumps(rec.name.as_dict()),
                json.dumps(rec.father.as_dict()),
                json.dumps(rec.mother.as_dict()),
                json.dumps(rec.mobile.as_dict()),
                ",".join(rec.mobile.flags()),
                rec.dob.iso(),
                rec.dob.year,
                ",".join(rec.dob_flags()),
                ",".join(sorted(rec.present_fields())),
                json.dumps(rec.extra, default=str),
            ),
        )
        rec.record_id = int(cur.lastrowid)
    conn.commit()


def insert_token_idf(
    conn: sqlite3.Connection, run_id: int, field: str, weights: TokenWeights
) -> None:
    conn.executemany(
        """INSERT OR REPLACE INTO token_idf (run_id, field, token, doc_count, idf)
           VALUES (?,?,?,?,?)""",
        [
            (run_id, field, token, weights.doc_count.get(token, 0), idf)
            for token, idf in weights.idf.items()
        ],
    )
    conn.commit()


def insert_pairs(
    conn: sqlite3.Connection,
    run_id: int,
    rows: list[tuple[Record, Record, PairScore, int]],
) -> None:
    conn.executemany(
        """INSERT OR REPLACE INTO pairs (run_id, pair_key, new_record_id,
               list_record_id, rank, total, raw_total, bucket, coverage,
               confidence, name_score, father_score, mother_score, dob_score,
               mobile_score, name_sim, father_sim, mother_sim, dob_tier,
               mobile_tier, contradictions, contradiction_weight, flags,
               detail_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            (
                run_id,
                pair_key(new_rec, list_rec),
                new_rec.record_id,
                list_rec.record_id,
                rank,
                score.total,
                score.raw_total,
                score.bucket,
                score.coverage,
                score.confidence,
                score.name_points,
                score.father_points,
                score.mother_points,
                score.dob_points,
                score.mobile_points,
                score.name_sim,
                score.father_sim,
                score.mother_sim,
                score.dob_tier,
                score.mobile_tier,
                ",".join(score.contradictions),
                score.contradiction_weight,
                ",".join(score.flags),
                json.dumps(score.detail),
            )
            for new_rec, list_rec, score, rank in rows
        ],
    )
    conn.execute(
        "UPDATE runs SET pair_count = (SELECT COUNT(*) FROM pairs WHERE run_id = ?) WHERE run_id = ?",
        (run_id, run_id),
    )
    conn.commit()


def latest_run(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT MAX(run_id) AS r FROM runs").fetchone()
    return int(row["r"]) if row and row["r"] is not None else None


REVIEW_BUCKETS = ("strong", "medium", "low")

# The review order: the order of the review workbook's sheets and of the web
# queue. pair_id last, so ties are broken the same way every time.
_REVIEW_SELECT = """SELECT p.pair_id, p.pair_key, p.run_id, p.rank, p.total, p.bucket,
                   ROUND(p.coverage, 2) AS coverage,
                   p.name_score, p.father_score, p.mother_score,
                   p.dob_score, p.mobile_score,
                   p.name_sim, p.father_sim, p.mother_sim,
                   p.dob_tier, p.mobile_tier, p.contradictions,
                   p.contradiction_weight, p.flags, p.detail_json,
                   n.source_row AS new_row, n.source_key AS new_key,
                   n.raw_name AS new_name, n.raw_father AS new_father,
                   n.raw_mother AS new_mother, n.raw_dob AS new_dob,
                   n.raw_mobile AS new_mobile,
                   l.source_row AS list_row, l.source_key AS list_key,
                   l.raw_name AS list_name, l.raw_father AS list_father,
                   l.raw_mother AS list_mother, l.raw_dob AS list_dob,
                   l.raw_mobile AS list_mobile,
                   d.verdict, d.reviewer, d.notes, d.decided_at
            FROM pairs p
            JOIN records n ON n.record_id = p.new_record_id
            JOIN records l ON l.record_id = p.list_record_id
            LEFT JOIN decisions d ON d.pair_key = p.pair_key
            WHERE {where}
            ORDER BY CASE p.bucket WHEN 'strong' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,
                     p.total DESC, n.source_row, p.pair_id"""


def _rows(conn: sqlite3.Connection, sql: str, params: tuple) -> list[sqlite3.Row]:
    # Row access by name on a cursor, not the connection, so this works on a
    # connection someone else opened -- the API borrows SQLAlchemy's.
    cur = conn.cursor()
    cur.row_factory = sqlite3.Row
    return cur.execute(sql, params).fetchall()


def review_rows(
    conn: sqlite3.Connection, run_id: int, buckets: tuple[str, ...] = REVIEW_BUCKETS
) -> list[sqlite3.Row]:
    placeholders = ",".join("?" * len(buckets))
    return _rows(
        conn,
        _REVIEW_SELECT.format(where=f"p.run_id = ? AND p.bucket IN ({placeholders})"),
        (run_id, *buckets),
    )


def pair_rows(
    conn: sqlite3.Connection, key: str, run_id: int
) -> list[sqlite3.Row]:
    """The reviewable rows for one pair key within one run, in review order.

    Usually one. More when the admission file holds the same person twice:
    pair_key hashes identities, not rows.
    """
    placeholders = ",".join("?" * len(REVIEW_BUCKETS))
    return _rows(
        conn,
        _REVIEW_SELECT.format(
            where=f"p.pair_key = ? AND p.run_id = ? AND p.bucket IN ({placeholders})"
        ),
        (key, run_id, *REVIEW_BUCKETS),
    )


def run_weights(conn: sqlite3.Connection, run_id: int) -> dict[str, float]:
    """Base field weights the run was scored with."""
    from .config import MatchConfig, Weights

    row = _rows(conn, "SELECT config_json FROM runs WHERE run_id = ?", (run_id,))
    raw = row[0]["config_json"] if row else None
    if raw:
        try:
            return MatchConfig.from_dict(json.loads(raw)).weights.as_map()
        except (ValueError, TypeError):
            pass
    return Weights().as_map()


def decision_history(conn: sqlite3.Connection, key: str) -> list[sqlite3.Row]:
    """Every outcome recorded for a pair, newest first.

    Ordered by insertion, not by decided_at: timestamps are text and would
    sort wrongly the moment two formats met.
    """
    return _rows(
        conn,
        """SELECT verdict, reviewer, reviewer_email, decided_at, notes, run_id, source
           FROM decision_history WHERE pair_key = ? ORDER BY history_id DESC""",
        (key,),
    )


def record_decision(
    conn: sqlite3.Connection,
    key: str,
    verdict: str,
    reviewer: str | None,
    notes: str | None,
    run_id: int | None = None,
    *,
    reviewer_email: str | None = None,
    source: str | None = None,
) -> tuple[dict, bool]:
    """Record an outcome: the current one in `decisions`, and appended to history.

    Returns (the stored outcome, whether anything was written). Repeating the
    current outcome exactly -- same verdict, notes and reviewer -- writes
    nothing: a retried request, or the same workbook imported twice, is not a
    second decision.

    Does not commit. The caller does, so an outcome and whatever must travel
    with it (the API's audit row) land together or not at all.
    """
    history = decision_history(conn, key)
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
        latest is not None
        and same_reviewer
        and latest["verdict"] == verdict
        and (latest["notes"] or None) == (notes or None)
    ):
        return dict(latest), False

    decided_at = _dt.datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """INSERT INTO decisions (pair_key, verdict, reviewer, decided_at, notes, run_id)
           VALUES (?,?,?,?,?,?)
           ON CONFLICT(pair_key) DO UPDATE SET
               verdict    = excluded.verdict,
               reviewer   = excluded.reviewer,
               decided_at = excluded.decided_at,
               notes      = excluded.notes,
               run_id     = excluded.run_id""",
        (key, verdict, reviewer, decided_at, notes, run_id),
    )
    conn.execute(
        """INSERT INTO decision_history (pair_key, verdict, reviewer, reviewer_email,
                                         decided_at, notes, run_id, source)
           VALUES (?,?,?,?,?,?,?,?)""",
        (key, verdict, reviewer, reviewer_email, decided_at, notes, run_id, source),
    )
    return (
        {
            "verdict": verdict,
            "reviewer": reviewer,
            "reviewer_email": reviewer_email,
            "decided_at": decided_at,
            "notes": notes,
            "run_id": run_id,
            "source": source,
        },
        True,
    )


def upsert_decision(
    conn: sqlite3.Connection,
    key: str,
    verdict: str,
    reviewer: str | None,
    notes: str | None,
    run_id: int | None = None,
) -> None:
    """The workbook import's write. History is kept here too."""
    record_decision(conn, key, verdict, reviewer, notes, run_id, source="import")


def decided_keys(conn: sqlite3.Connection) -> set[str]:
    return {r["pair_key"] for r in conn.execute("SELECT pair_key FROM decisions")}


def bucket_counts(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT bucket, COUNT(*) AS n FROM pairs WHERE run_id = ? GROUP BY bucket",
        (run_id,),
    ).fetchall()
    return {r["bucket"]: r["n"] for r in rows}
