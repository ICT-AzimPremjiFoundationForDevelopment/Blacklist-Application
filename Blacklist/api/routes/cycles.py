"""Starting over: the Admission Team's review cycle.

  GET  /api/review/cycle   the current cycle, and what starting a new one
                           would archive -- the warning shown before it
  POST /api/review/cycle   start a new cycle

The web app no longer shows the control for this (VITE_FEATURE_NEW_ROUND);
IT starts a new round with `python -m api.cycle`, which runs the same checks
through `check_start` and `start_new_cycle` below.

Admission Team only: they score applicants, decide on matches and take the
results away, so a clean slate is theirs to call. The queue is shared, so a
new cycle starts over for the whole team.

Starting a cycle archives; it deletes nothing a person recorded. The earlier
runs stay in the database but leave the queue, the results, the run list and
the exports, and the next upload is scored in full instead of carried over.
Earlier outcomes stay in decision_history but no longer pre-fill a pair: the
same applicant matching the same classified entry is decided afresh.

Because this hides outcomes, it is guarded and audited: a reason is required,
the caller must have seen the same runs the warning counted (so a colleague's
run that lands meanwhile is not archived unseen), and it is refused while a
scoring job is still open, whose run would otherwise land in the wrong cycle.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.engine import Connection

from namematch import db as engine

from .. import audit, engine_db
from ..auth.base import Principal
from ..deps import AdmissionTeam, Config, Db
from ..models import Job, JobState, ReviewCycle
from .review import _DECIDED, _applicant_key, _first_per_key, _positioned, _superseded, _unmatched

router = APIRouter(prefix="/api/review", tags=["review"])

MAX_REASON = 500
_OPEN_STATES = (JobState.QUEUED.value, JobState.RUNNING.value)


def _cycle_json(cycle: ReviewCycle | None) -> dict | None:
    if cycle is None:
        return None
    return {
        "cycle_id": cycle.cycle_id,
        "started_at": cycle.started_at,
        "started_by": cycle.started_by,
        "reason": cycle.reason,
    }


def _summary(db, conn: Connection) -> dict:
    """What the current cycle holds: everything a new cycle would archive."""
    run_ids = engine_db.visible_run_ids(db)
    superseded = _superseded(db, conn)

    by_applicant: dict[str, list[str | None]] = {}
    matches_decided = matches_open = 0
    for _, row in _first_per_key(_positioned(db, conn, run_ids, superseded)):
        key = _applicant_key(row["new_key"], row["new_identity"])
        by_applicant.setdefault(key, []).append(row["verdict"])
        if row["verdict"] in _DECIDED:
            matches_decided += 1
        else:
            matches_open += 1
    unmatched = _unmatched(db, conn, run_ids, set(by_applicant), superseded)
    finished = sum(1 for verdicts in by_applicant.values() if all(v in _DECIDED for v in verdicts))

    floor = engine_db.history_floor(db)
    reviewers = sorted(
        {
            r["reviewer"]
            for r in engine.rows(
                conn,
                "SELECT DISTINCT reviewer FROM decision_history "
                "WHERE history_id > :floor AND reviewer IS NOT NULL",
                {"floor": floor},
            )
        }
    )
    open_jobs = db.scalar(
        select(func.count()).select_from(Job).where(Job.state.in_(_OPEN_STATES))
    ) or 0
    return {
        "cycle": _cycle_json(engine_db.current_cycle(db)),
        "run_ids": run_ids,
        "applicants": len(by_applicant) + len(unmatched),
        # Every match decided Pass or Fail.
        "applicants_reviewed": finished,
        # At least one match still without a Pass or Fail.
        "applicants_open": len(by_applicant) - finished,
        # Nothing on the classified list came close.
        "applicants_unmatched": len(unmatched),
        "matches_decided": matches_decided,
        "matches_open": matches_open,
        # Everyone who recorded an outcome in this cycle: whose work is archived.
        "reviewers": reviewers,
        # A new cycle is refused while any of these is queued or running.
        "open_jobs": open_jobs,
    }


@router.get("/cycle")
async def get_cycle(db: Db, cfg: Config, principal: AdmissionTeam):
    conn = engine_db.raw_conn(db, cfg.db_url)
    return _summary(db, conn)


def check_start(before: dict, reason, seen) -> tuple[str | None, int]:
    """Why a new cycle may not start now, and the HTTP status; (None, 0) if it may."""
    problem, code = None, 422
    if not isinstance(reason, str) or not reason.strip():
        problem = "Enter a reason to start a new review round."
    elif len(reason.strip()) > MAX_REASON:
        problem = f"The reason can be at most {MAX_REASON} characters."
    elif not isinstance(seen, list) or not all(isinstance(r, int) for r in seen):
        problem = "run_ids (the runs shown in the warning) is required"
    elif before["open_jobs"]:
        problem, code = (
            "A screening is still in progress. Wait for it to finish before you "
            "start a new review round.",
            status.HTTP_409_CONFLICT,
        )
    elif not before["run_ids"]:
        problem, code = (
            "There is nothing to archive yet.",
            status.HTTP_409_CONFLICT,
        )
    elif sorted(seen) != before["run_ids"]:
        # A colleague's run landed after the warning was shown. Archiving it
        # unseen is exactly what the warning is there to prevent.
        problem, code = (
            "New screening results arrived after this warning opened. Please read "
            "the warning again.",
            status.HTTP_409_CONFLICT,
        )
    return problem, code


def start_new_cycle(
    db, conn: Connection, before: dict, reason: str, principal: Principal,
    request: Request | None,
) -> ReviewCycle:
    """Archive the current cycle and start a new one. `check_start` first.

    Commits: the cleared outcomes, the new cycle and its audit row land
    together or not at all.
    """
    floor = engine.history_floor(conn)
    cleared = engine.clear_current_outcomes(conn)
    cycle = ReviewCycle(
        started_by=principal.display_name or principal.email,
        started_by_email=principal.email,
        reason=reason.strip(),
        history_floor=floor,
    )
    db.add(cycle)
    db.flush()
    previous = before["cycle"]
    audit.record(
        db,
        request,
        action="cycle.start",
        principal=principal,
        target_kind="cycle",
        target_id=cycle.cycle_id,
        reason=cycle.reason,
        archived_cycle=previous["cycle_id"] if previous else None,
        archived_runs=before["run_ids"],
        applicants=before["applicants"],
        applicants_reviewed=before["applicants_reviewed"],
        applicants_open=before["applicants_open"],
        matches_decided=before["matches_decided"],
        matches_open=before["matches_open"],
        reviewers=before["reviewers"],
        outcomes_cleared=cleared,
        history_floor=floor,
    )
    db.commit()
    return cycle


@router.post("/cycle", status_code=status.HTTP_201_CREATED)
async def start_cycle(
    payload: dict, request: Request, db: Db, cfg: Config, principal: AdmissionTeam
):
    """Archive the current cycle and start a new, empty one.

    Body: {"reason": "...", "run_ids": [the run_ids the warning listed]}.
    """
    reason = payload.get("reason")
    seen = payload.get("run_ids")
    conn = engine_db.raw_conn(db, cfg.db_url)
    before = _summary(db, conn)

    problem, code = check_start(before, reason, seen)
    if problem:
        audit.record(
            db, request, action="cycle.start", principal=principal,
            outcome="denied" if code == status.HTTP_409_CONFLICT else "error",
            reason=problem,
        )
        db.commit()
        raise HTTPException(code, problem)

    start_new_cycle(db, conn, before, reason, principal, request)
    return _summary(db, engine_db.raw_conn(db, cfg.db_url))
