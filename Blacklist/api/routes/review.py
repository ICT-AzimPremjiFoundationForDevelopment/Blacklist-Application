"""The review queue: flagged pairs, side by side, and the outcome for each.

  GET /api/review/queue[?run_id=]        the queue rail
  GET /api/review/pairs/{key}[?run_id=]  one pair, both records, field by field
  PUT /api/review/pairs/{key}/decision   record an outcome

Admission Team only. They adjudicate; a Blacklist Owner who could also see
pairs could add a list entry and then watch it match.

The queue is shared. Every completed run is in it, oldest first, each run in
the review workbook's order (strong, medium, low; best score first). Positions
are counted along that order, so they are the same for every reviewer, and a
later run appends rather than renumbering anything. Filtering to one run keeps
the same numbers.

pair_key identifies two *people*, not two rows, so the same pair can be flagged
again by a later run, or twice in one run when an admission file lists someone
twice. The queue shows each key once, at its first position; a gap in the
numbers is a repeat, already in front of the reviewer. An outcome belongs to
the key, so it applies wherever the pair appears.

Everything here is audited. The queue lists blacklist names and a pair shows
the whole blacklist record, so reading is as much an event as deciding.
"""

from __future__ import annotations

import json
import re
import sqlite3

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import bindparam, text

from namematch import db as engine

from .. import audit, engine_db
from ..deps import AdmissionTeam, Config, Db

router = APIRouter(prefix="/api/review", tags=["review"])

VERDICTS = ("match", "not_match", "unsure")
FIELDS = ("name", "father", "mother", "dob", "mobile")
MAX_NOTES = 2000
_KEY = re.compile(r"^[0-9a-f]{40}$")


# ---------------------------------------------------------------------------
# Positions
# ---------------------------------------------------------------------------


def _offset(db, run_id: int) -> int:
    """How many queue positions the runs before this one occupy."""
    return (
        db.execute(
            text(
                "SELECT COUNT(*) FROM pairs WHERE run_id IN :earlier "
                "AND bucket IN ('strong', 'medium', 'low')"
            ).bindparams(bindparam("earlier", expanding=True)),
            {"earlier": [r for r in engine_db.visible_run_ids(db) if r < run_id] or [-1]},
        ).scalar()
        or 0
    )


def _positioned(db, conn: sqlite3.Connection, run_ids: list[int]):
    """(position, row) for every reviewable row of these runs, in queue order."""
    for run_id in run_ids:
        start = _offset(db, run_id)
        for index, row in enumerate(engine.review_rows(conn, run_id), start=1):
            yield start + index, row


def _first_per_key(positioned):
    seen: set[str] = set()
    for position, row in positioned:
        if row["pair_key"] not in seen:
            seen.add(row["pair_key"])
            yield position, row


# ---------------------------------------------------------------------------
# Shapes -- see web/src/api/types.ts
# ---------------------------------------------------------------------------


def _summary(position: int, row) -> dict:
    return {
        "pair_key": row["pair_key"],
        "queue_position": position,
        "run_id": row["run_id"],
        "bucket": row["bucket"],
        "total": round(row["total"] or 0, 2),
        "admission_name": row["new_name"] or "",
        "blacklist_name": row["list_name"] or "",
        "verdict": row["verdict"],
    }


def _split(value: str | None) -> list[str]:
    return [part for part in (value or "").split(",") if part]


def _fields(row, weights: dict[str, float]) -> list[dict]:
    detail = json.loads(row["detail_json"] or "{}")
    contradictions = _split(row["contradictions"])
    if "shared_fields" in detail:
        shared = set(detail["shared_fields"])
    else:
        # Runs scored before detail_json carried this: a field was compared
        # when both sides had it.
        shared = {f for f in FIELDS if row[f"new_{f}"] and row[f"list_{f}"]}
    effective = detail.get("effective_weights", {})

    fields = []
    for name in FIELDS:
        compared = name in shared
        score = row[f"{name}_score"]
        fields.append(
            {
                "field": name,
                # The engine stores a missing value as "".
                "admission": row[f"new_{name}"] or None,
                "blacklist": row[f"list_{name}"] or None,
                # Not compared means no score, rather than a score of zero.
                "score": round(score, 2) if compared and score is not None else None,
                "weight": effective.get(name, weights.get(name)) if compared else weights.get(name),
                "tier": row["dob_tier"] if name == "dob"
                else row["mobile_tier"] if name == "mobile"
                else None,
                "contradicts": name in contradictions
                or (name == "dob" and "dob_year_gap" in contradictions),
            }
        )
    return fields


def _decision(entry) -> dict:
    return {
        "verdict": entry["verdict"],
        "reviewer": entry["reviewer"] or "",
        "reviewer_email": entry["reviewer_email"],
        "decided_at": entry["decided_at"],
        "notes": entry["notes"],
    }


def _detail(conn: sqlite3.Connection, position: int, row) -> dict:
    history = engine.decision_history(conn, row["pair_key"])
    return {
        **_summary(position, row),
        "coverage": row["coverage"],
        "rank": row["rank"],
        "fields": _fields(row, engine.run_weights(conn, row["run_id"])),
        "contradictions": _split(row["contradictions"]),
        "flags": _split(row["flags"]),
        "admission_row": row["new_row"],
        "admission_key": row["new_key"],
        "blacklist_row": row["list_row"],
        "blacklist_key": row["list_key"],
        "decision": _decision(history[0]) if history else None,
        "history": [_decision(entry) for entry in history[1:]],
    }


# ---------------------------------------------------------------------------
# Lookups
# ---------------------------------------------------------------------------


def _run_ids(db, run_id: int | None) -> list[int]:
    if run_id is None:
        return engine_db.visible_run_ids(db)
    if engine_db.visible_run(db, run_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such run")
    return [run_id]


def _find(db, conn: sqlite3.Connection, key: str, run_id: int | None):
    """(position, row) of a pair's first appearance, or None.

    With run_id, its appearance in that run -- so a run-filtered queue opens
    the copy it listed.
    """
    if not _KEY.match(key):
        return None
    for candidate in _run_ids(db, run_id):
        rows = engine.pair_rows(conn, key, candidate)
        if not rows:
            continue
        first = rows[0]["pair_id"]
        for position, row in _positioned(db, conn, [candidate]):
            if row["pair_id"] == first:
                return position, row
    return None


def _not_found(db, request, principal, key: str, action: str):
    # Audited: asking for keys that are not in the queue is what enumerating
    # the blacklist through this endpoint would look like.
    audit.record(
        db,
        request,
        action=action,
        principal=principal,
        target_kind="pair",
        target_id=key[:64],
        outcome="denied",
        reason="no such pair",
    )
    db.commit()
    raise HTTPException(status.HTTP_404_NOT_FOUND, "no such pair")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("/queue")
async def review_queue(
    request: Request,
    db: Db,
    cfg: Config,
    principal: AdmissionTeam,
    run_id: int | None = None,
):
    run_ids = _run_ids(db, run_id)
    conn = engine_db.raw_conn(db, cfg.db_url)
    pairs = [
        _summary(position, row)
        for position, row in _first_per_key(_positioned(db, conn, run_ids))
    ]
    outstanding = next((p for p in pairs if p["verdict"] is None), None)
    audit.record(
        db,
        request,
        action="review.queue",
        principal=principal,
        target_kind="run" if run_id is not None else None,
        target_id=run_id,
        pairs=len(pairs),
        run_ids=run_ids,
    )
    db.commit()
    return {
        "run_id": run_id,
        "total": len(pairs),
        "decided": sum(1 for p in pairs if p["verdict"] is not None),
        # The first outstanding pair; once all are decided, the last one, so
        # the reviewer lands on a real pair rather than an empty screen.
        "resume_position": (outstanding or (pairs[-1] if pairs else {})).get(
            "queue_position", 1
        ),
        "pairs": pairs,
    }


@router.get("/pairs/{pair_key}")
async def review_pair(
    pair_key: str,
    request: Request,
    db: Db,
    cfg: Config,
    principal: AdmissionTeam,
    run_id: int | None = None,
):
    conn = engine_db.raw_conn(db, cfg.db_url)
    found = _find(db, conn, pair_key, run_id)
    if found is None:
        _not_found(db, request, principal, pair_key, "review.pair_view")
    position, row = found
    detail = _detail(conn, position, row)
    audit.record(
        db,
        request,
        action="review.pair_view",
        principal=principal,
        target_kind="pair",
        target_id=pair_key,
        run_id=row["run_id"],
        queue_position=position,
    )
    db.commit()
    return detail


@router.put("/pairs/{pair_key}/decision")
async def record_decision(
    pair_key: str,
    payload: dict,
    request: Request,
    db: Db,
    cfg: Config,
    principal: AdmissionTeam,
    run_id: int | None = None,
):
    verdict = payload.get("verdict")
    notes = payload.get("notes")
    problem = None
    if verdict not in VERDICTS:
        problem = f"unknown verdict {verdict!r}; expected one of: {', '.join(VERDICTS)}"
    elif notes is not None and not isinstance(notes, str):
        problem = "notes must be text or null"
    elif isinstance(notes, str) and len(notes.strip()) > MAX_NOTES:
        problem = f"notes are limited to {MAX_NOTES} characters"
    if problem:
        audit.record(
            db,
            request,
            action="review.decide",
            principal=principal,
            target_kind="pair",
            target_id=pair_key[:64],
            outcome="error",
            reason=problem,
        )
        db.commit()
        raise HTTPException(422, problem)
    notes = notes.strip() if isinstance(notes, str) and notes.strip() else None

    conn = engine_db.raw_conn(db, cfg.db_url)
    found = _find(db, conn, pair_key, run_id)
    if found is None:
        _not_found(db, request, principal, pair_key, "review.decide")
    position, row = found

    stored, written = engine.record_decision(
        conn,
        pair_key,
        verdict,
        principal.display_name or principal.email,
        notes,
        row["run_id"],
        reviewer_email=principal.email,
        source="web",
    )
    audit.record(
        db,
        request,
        action="review.decide",
        principal=principal,
        target_kind="pair",
        target_id=pair_key,
        verdict=verdict,
        previous=row["verdict"],
        run_id=row["run_id"],
        queue_position=position,
        # A retried request repeating the current outcome changes nothing.
        unchanged=not written,
    )
    # One commit: the outcome and its audit row exist together or not at all.
    db.commit()
    return _decision(stored)
