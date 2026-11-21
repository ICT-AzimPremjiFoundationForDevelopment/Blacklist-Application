"""The review queue: flagged pairs, side by side, and the outcome for each.

  GET /api/review/queue[?run_id=]        the queue rail, plus applicants with no match
  GET /api/review/pairs/{key}[?run_id=]  one pair, both records, field by field
  PUT /api/review/pairs/{key}/decision   record an outcome
  GET /api/review/results                every applicant's final result, as a
                                         workbook -- once every match is decided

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

import datetime as dt
import io
import json
import re

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from namematch import db as engine
from namematch.normalise import LISTING_KEYS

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


def _superseded(db, conn: Connection) -> dict[int, str]:
    """Applicant records hidden from review, over every visible run -- not
    just a filtered one, so a run-filtered queue hides the same rows: those
    replaced by a later version, and those of applicants no longer in the
    applicant file. Their outcomes are kept, only not shown."""
    visible = engine_db.visible_run_ids(db)
    removed = engine.removed_records(conn, visible)
    return {
        **{record_id: key or "" for record_id, key in removed.items()},
        **engine.superseded_records(conn, visible),
    }


def _positioned(db, conn: Connection, run_ids: list[int], superseded=None):
    """(position, row) for every reviewable row of these runs, in queue order.

    Rows of a superseded applicant version are skipped after numbering, so
    they leave a gap rather than renumbering everything after them.
    """
    if superseded is None:
        superseded = _superseded(db, conn)
    for run_id in run_ids:
        start = _offset(db, run_id)
        for index, row in enumerate(engine.review_rows(conn, run_id), start=1):
            if row["new_record_id"] not in superseded:
                yield start + index, row


def _applicant_key(admission_id: str | None, identity: str) -> str:
    # The admission ID. Runs from before admission IDs were required can
    # have none, and fall back to the applicant's data, as they always did.
    return admission_id or identity


def _change(run_id: int, admission_id: str | None, latest: int | None, returning: set) -> str | None:
    """What the latest scoring did to this applicant: "new" when it scored
    them for the first time, "updated" when it scored them again because
    their details changed, None when they were carried over from an earlier
    upload. Tags follow the latest run: the next scoring replaces them."""
    if latest is None or run_id != latest:
        return None
    return "updated" if admission_id and admission_id in returning else "new"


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
        # The applicant this pair belongs to. Pairs sharing it are that
        # applicant's matches: all are reviewed, and any Fail fails them.
        "applicant_key": _applicant_key(row["new_key"], row["new_identity"]),
        "bucket": row["bucket"],
        "total": round(row["total"] or 0, 2),
        "admission_name": row["new_name"] or "",
        "blacklist_name": row["list_name"] or "",
        # Which classified list the matched record is on: "black" or "blue".
        "list_type": row["list_type"],
        "verdict": row["verdict"],
    }


def _unmatched(
    db,
    conn: Connection,
    run_ids: list[int],
    matched: set[str],
    superseded: dict[int, str],
):
    """Applicants whose latest version matched nothing, each once, run order
    then file order. An applicant matched in one run and not another is
    matched: those matches still need a decision."""
    seen = set(matched)
    # Only an admission ID with a superseded version can have a previous one.
    returning = set(superseded.values())
    visible = engine_db.visible_run_ids(db)
    out = []
    for run_id in run_ids:
        for row in engine.unmatched_rows(conn, run_id):
            if row["record_id"] in superseded:
                continue
            key = _applicant_key(row["source_key"], row["identity_hash"])
            if key in seen:
                continue
            seen.add(key)
            current = {f"new_{name}": row[f"raw_{name}"] for name in FIELDS}
            out.append(
                {
                    "applicant_key": key,
                    "run_id": run_id,
                    "admission_name": row["raw_name"] or "",
                    "admission_row": row["source_row"],
                    "admission_key": row["source_key"],
                    "fields": {name: row[f"raw_{name}"] or None for name in FIELDS},
                    # Nothing matches now, so every earlier outcome is
                    # "elsewhere": the reviewer should see a Fail that this
                    # version's edits made disappear.
                    "previous": _previous(
                        conn, row["source_key"], row["record_id"],
                        row["identity_hash"], current, None, visible,
                        engine_db.history_floor(db),
                    )
                    if row["source_key"] in returning
                    else None,
                }
            )
    return out


def _prior_outcome(conn: Connection, pair, since: int) -> dict:
    history = engine.decision_history(conn, pair["pair_key"], since)
    return {
        **_decision(history[0]),
        "run_id": pair["run_id"],
        "blacklist_name": pair["list_name"] or "",
        "blacklist_key": pair["list_key"],
        "list_type": pair["list_type"],
        "bucket": pair["bucket"],
        "total": round(pair["total"] or 0, 2),
    }


def _previous(
    conn: Connection,
    admission_id: str | None,
    record_id: int,
    identity: str,
    current: dict,
    list_identity: str | None,
    run_ids: list[int],
    since: int = 0,
) -> dict | None:
    """What the reviewer should know about earlier versions of this applicant.

    An earlier version is one with the same admission ID and different data.
    Its outcomes are context, never carried over: the data they judged is not
    the data in front of the reviewer now.

      changes     each field that differs from the most recent earlier version
      same_entry  outcomes against the classified record this pair is with
      elsewhere   outcomes against classified records this version no longer
                  matches at all -- the Fail an edit made disappear
    """
    if not admission_id:
        return None
    versions = engine.previous_versions(conn, admission_id, record_id, identity, run_ids)
    if not versions:
        return None
    latest = versions[0]
    changes = [
        {"field": name, "before": before, "after": after}
        for name in FIELDS
        if (before := (latest[f"raw_{name}"] or "").strip() or None)
        != (after := (current[f"new_{name}"] or "").strip() or None)
    ]
    matched_now = engine.list_identities_of(conn, record_id)
    same_entry, elsewhere, seen = [], [], set()
    for pair in engine.decided_pairs_of(conn, [v["record_id"] for v in versions]):
        if pair["pair_key"] in seen:
            continue
        seen.add(pair["pair_key"])
        if list_identity is not None and pair["list_identity"] == list_identity:
            same_entry.append(_prior_outcome(conn, pair, since))
        elif pair["list_identity"] not in matched_now:
            elsewhere.append(_prior_outcome(conn, pair, since))
    return {
        "admission_key": admission_id,
        "previous_run_id": latest["run_id"],
        "changes": changes,
        "same_entry": same_entry,
        "elsewhere": elsewhere,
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


def _detail(db, conn: Connection, position: int, row) -> dict:
    # Only this review cycle's outcomes: an archived cycle's are not this
    # pair's outcome or its history.
    since = engine_db.history_floor(db)
    history = engine.decision_history(conn, row["pair_key"], since)
    previous = _previous(
        conn, row["new_key"], row["new_record_id"], row["new_identity"], row,
        row["list_identity"], engine_db.visible_run_ids(db), since,
    )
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
        # What the classified file says about the listing. Null fields where
        # the file has no such column, or for runs scored before it was read.
        "listing": {key: row[f"list_{key}"] for key in LISTING_KEYS},
        "decision": _decision(history[0]) if history else None,
        "history": [_decision(entry) for entry in history[1:]],
        # Earlier versions of this applicant, when their data has changed
        # since: context for the reviewer, never this pair's outcome.
        "previous": previous,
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


def _find(db, conn: Connection, key: str, run_id: int | None):
    """(position, row) of a pair's first appearance, or None.

    With run_id, its appearance in that run -- so a run-filtered queue opens
    the copy it listed.
    """
    if not _KEY.match(key):
        return None
    # A superseded version's pair is not in the queue, so it is not found:
    # nobody should decide on data that has since been corrected.
    superseded = _superseded(db, conn)
    for candidate in _run_ids(db, run_id):
        rows = [
            row for row in engine.pair_rows(conn, key, candidate)
            if row["new_record_id"] not in superseded
        ]
        if not rows:
            continue
        first = rows[0]["pair_id"]
        for position, row in _positioned(db, conn, [candidate], superseded):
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
    superseded = _superseded(db, conn)
    pairs = [
        {**_summary(position, row), "_admission_id": row["new_key"]}
        for position, row in _first_per_key(_positioned(db, conn, run_ids, superseded))
    ]
    outstanding = next((p for p in pairs if p["verdict"] is None), None)
    unmatched = _unmatched(
        db, conn, run_ids, {p["applicant_key"] for p in pairs}, superseded
    )
    # An admission ID with a hidden older version was known before.
    returning = set(superseded.values())
    latest = max(engine_db.visible_run_ids(db), default=None)
    for pair in pairs:
        pair["change"] = _change(pair["run_id"], pair.pop("_admission_id"), latest, returning)
    for applicant in unmatched:
        applicant["change"] = _change(
            applicant["run_id"], applicant["admission_key"], latest, returning
        )
    audit.record(
        db,
        request,
        action="review.queue",
        principal=principal,
        target_kind="run" if run_id is not None else None,
        target_id=run_id,
        pairs=len(pairs),
        unmatched=len(unmatched),
        run_ids=run_ids,
    )
    db.commit()
    return {
        "run_id": run_id,
        # The run whose new and updated applicants carry a "change" tag.
        "latest_run_id": latest,
        "total": len(pairs),
        "decided": sum(1 for p in pairs if p["verdict"] is not None),
        # The first outstanding pair; once all are decided, the last one, so
        # the reviewer lands on a real pair rather than an empty screen.
        "resume_position": (outstanding or (pairs[-1] if pairs else {})).get(
            "queue_position", 1
        ),
        "pairs": pairs,
        # No Match - BL Check Passed: nothing to review, listed so the reviewer
        # sees every applicant.
        "unmatched": unmatched,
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
    detail = _detail(db, conn, position, row)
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
        since=engine_db.history_floor(db),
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


MAX_BULK = 5000
BULK_NOTE = "Bulk Pass: low-score match"


@router.post("/bulk-pass")
async def bulk_pass(
    payload: dict,
    request: Request,
    db: Db,
    cfg: Config,
    principal: AdmissionTeam,
    run_id: int | None = None,
):
    """Pass many low-score matches at once.

    Only a Low match still without an outcome is passed, and a Blacklist one
    only with the bulk_pass_blacklist setting on; anything else asked
    for is skipped, with the reason, rather than refused -- the reviewer's
    list may be a refetch behind. A match someone has already decided is never
    overwritten, so a Fail cannot be undone in bulk.
    """
    keys = payload.get("pair_keys")
    notes = payload.get("notes")
    problem = None
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        problem = "pair_keys must be a list of pair keys"
    elif not keys:
        problem = "pair_keys is empty"
    elif len(keys) > MAX_BULK:
        problem = f"at most {MAX_BULK} matches at a time"
    elif notes is not None and not isinstance(notes, str):
        problem = "notes must be text or null"
    elif isinstance(notes, str) and len(notes.strip()) > MAX_NOTES:
        problem = f"notes are limited to {MAX_NOTES} characters"
    if problem:
        audit.record(
            db, request, action="review.bulk_pass", principal=principal,
            outcome="error", reason=problem,
        )
        db.commit()
        raise HTTPException(422, problem)
    notes = notes.strip() if isinstance(notes, str) and notes.strip() else BULK_NOTE

    conn = engine_db.raw_conn(db, cfg.db_url)
    run_ids = _run_ids(db, run_id)
    # One pass over the queue, not a _find per key.
    queued = {
        row["pair_key"]: (position, row)
        for position, row in _first_per_key(
            _positioned(db, conn, run_ids, _superseded(db, conn))
        )
    }

    since = engine_db.history_floor(db)
    passed: list[str] = []
    skipped: dict[str, str] = {}
    for key in dict.fromkeys(keys):
        found = queued.get(key)
        if found is None:
            skipped[key] = "not_found"
            continue
        position, row = found
        if row["bucket"] != "low":
            skipped[key] = "not_low"
            continue
        if row["list_type"] != "blue" and not cfg.bulk_pass_blacklist:
            skipped[key] = "blacklist"
            continue
        if row["verdict"] is not None:
            skipped[key] = "decided"
            continue
        engine.record_decision(
            conn,
            key,
            "not_match",
            principal.display_name or principal.email,
            notes,
            row["run_id"],
            reviewer_email=principal.email,
            source="web-bulk",
            since=since,
        )
        audit.record(
            db, request, action="review.decide", principal=principal,
            target_kind="pair", target_id=key, verdict="not_match", previous=None,
            run_id=row["run_id"], queue_position=position, bulk=True,
        )
        passed.append(key)
    audit.record(
        db, request, action="review.bulk_pass", principal=principal,
        target_kind="run" if run_id is not None else None, target_id=run_id,
        requested=len(keys), passed=len(passed), skipped=len(skipped),
    )
    # One commit: every Pass and its audit row land together or none do.
    db.commit()
    return {"passed": passed, "skipped": skipped}


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

_DECIDED = ("match", "not_match")
_VERDICT_TEXT = {"not_match": "Pass", "match": "Fail"}
_BUCKET_TEXT = {"strong": "High", "medium": "Medium", "low": "Low"}
NO_MATCH = "No Match- BL Check Passed"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _latest_note(conn: Connection, rows) -> str | None:
    """The most recently recorded note across an applicant's matches.

    Each row carries its match's current outcome, so its notes are already
    the latest for that match; across matches the newest decision wins.
    Newest by insertion order, not decided_at: timestamps are text, and an
    imported workbook's would sort wrongly against the web's.
    """
    noted = [r for r in rows if r["notes"]]
    if not noted:
        return None
    order = engine.latest_history_ids(conn, [r["pair_key"] for r in noted])
    return max(noted, key=lambda r: order.get(r["pair_key"], 0))["notes"]


# Imported workbooks may carry a day-first date rather than ISO text.
_DATE_FORMATS = ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y")


def _decided_on(value) -> dt.date | None:
    """The calendar day a decision was recorded, or None if it cannot be read.

    Web decisions are stored as server-local ISO text, so the day is the one
    the reviewer saw on the clock.
    """
    if value is None:
        return None
    text_value = str(value).strip()
    try:
        return dt.datetime.fromisoformat(text_value).date()
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(text_value, fmt).date()
        except ValueError:
            continue
    return None


def _reviewed_on(rows) -> dt.date | None:
    """When the applicant's review was finished: the day of their latest
    match decision. None if any of those days cannot be read."""
    days = [_decided_on(r["decided_at"]) for r in rows]
    if not days or any(d is None for d in days):
        return None
    return max(days)


def _parse_day(value: str | None, name: str) -> dt.date | None:
    if value is None or not value.strip():
        return None
    try:
        return dt.date.fromisoformat(value.strip())
    except ValueError:
        raise HTTPException(422, f"{name} must be a date as YYYY-MM-DD") from None


def _results_workbook(
    conn: Connection, applicants: list[dict], unmatched: list[dict]
) -> bytes:
    """Two sheets: one row per applicant with the final result, then one row
    per match with the decision behind it."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    summary = book.active
    summary.title = "Applicants"
    summary.append(
        ["Applicant", "Applicant ID", "Applicant row", "Review Outcome", "Comments",
         "Matches", "Failed matches", "Reviewed on"]
    )
    for applicant in applicants:
        rows = applicant["rows"]
        failed = sum(1 for r in rows if r["verdict"] == "match")
        first = rows[0]
        summary.append(
            [first["new_name"], first["new_key"], first["new_row"],
             "Fail" if failed else "Pass", _latest_note(conn, rows), len(rows), failed,
             applicant["reviewed_on"].isoformat() if applicant["reviewed_on"] else None]
        )
    for applicant in unmatched:
        # Nothing came close, so nothing to review: a Pass, and the comment
        # says why rather than leaving the cell blank.
        summary.append(
            [applicant["admission_name"], applicant["admission_key"],
             applicant["admission_row"], "Pass", NO_MATCH, 0, 0, None]
        )

    matches = book.create_sheet("Matches")
    matches.append(
        ["Applicant", "Applicant ID", "Match", "Classified list name", "Classified ID",
         "List", "Bucket", "Score", "Review Outcome", "Reviewer", "Decided at", "Comments"]
    )
    for applicant in applicants:
        for number, row in enumerate(applicant["rows"], start=1):
            matches.append(
                [row["new_name"], row["new_key"], number, row["list_name"], row["list_key"],
                 "Blue" if row["list_type"] == "blue" else "Black",
                 _BUCKET_TEXT.get(row["bucket"], row["bucket"]), round(row["total"] or 0, 1),
                 _VERDICT_TEXT[row["verdict"]], row["reviewer"], row["decided_at"], row["notes"]]
            )

    for sheet in (summary, matches):
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        for column in sheet.columns:
            width = max(len(str(c.value or "")) for c in column)
            sheet.column_dimensions[column[0].column_letter].width = min(max(width + 2, 10), 50)

    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@router.get("/results")
async def applicant_results(
    request: Request,
    db: Db,
    cfg: Config,
    principal: AdmissionTeam,
    reviewed_from: str | None = Query(None, alias="from"),
    reviewed_to: str | None = Query(None, alias="to"),
):
    """The final result of every reviewed applicant: Fail if any match failed,
    Pass if every match passed.

    Only applicants whose every match has a Pass or Fail are in it; the rest
    are left out until they are finished, so the file can be taken at any
    time. With from and/or to (YYYY-MM-DD, inclusive), only applicants whose
    review was finished in that range -- the day of their latest decision.
    Without a range, applicants nothing came close to are listed too, as
    No Match; they were never reviewed, so they have no review day to filter.
    """
    day_from = _parse_day(reviewed_from, "from")
    day_to = _parse_day(reviewed_to, "to")
    if day_from and day_to and day_from > day_to:
        raise HTTPException(422, "the from date is after the to date")
    ranged = day_from is not None or day_to is not None
    run_ids = engine_db.visible_run_ids(db)
    conn = engine_db.raw_conn(db, cfg.db_url)

    by_applicant: dict[str, dict] = {}
    superseded = _superseded(db, conn)
    # Every current row, not the first per pair_key: two admission IDs with
    # identical data share their pairs' keys -- and so one decision -- but
    # are two applicants, and each gets a result. A key repeated for the same
    # applicant (the same entry flagged again by a later run) counts once.
    seen: set[tuple[str, str]] = set()
    for _, row in _positioned(db, conn, run_ids, superseded):
        key = _applicant_key(row["new_key"], row["new_identity"])
        if (key, row["pair_key"]) in seen:
            continue
        seen.add((key, row["pair_key"]))
        by_applicant.setdefault(key, {"rows": []})["rows"].append(row)
    reviewed = [
        a for a in by_applicant.values()
        if all(r["verdict"] in _DECIDED for r in a["rows"])
    ]
    open_count = len(by_applicant) - len(reviewed)
    for applicant in reviewed:
        applicant["reviewed_on"] = _reviewed_on(applicant["rows"])
    if ranged:
        reviewed = [
            a for a in reviewed
            if a["reviewed_on"] is not None
            and (day_from is None or a["reviewed_on"] >= day_from)
            and (day_to is None or a["reviewed_on"] <= day_to)
        ]
        unmatched = []
    else:
        unmatched = _unmatched(db, conn, run_ids, set(by_applicant), superseded)

    if not reviewed and not unmatched:
        problem = (
            "no applicants were reviewed in this date range" if ranged
            else "no applicants have been reviewed yet"
        )
        audit.record(
            db, request, action="review.results", principal=principal,
            outcome="error", reason=problem,
            reviewed_from=reviewed_from, reviewed_to=reviewed_to,
        )
        db.commit()
        raise HTTPException(status.HTTP_404_NOT_FOUND, problem)

    content = _results_workbook(conn, reviewed, unmatched)
    audit.record(
        db, request, action="review.results", principal=principal,
        applicants=len(reviewed) + len(unmatched), not_yet_reviewed=open_count,
        reviewed_from=reviewed_from, reviewed_to=reviewed_to, run_ids=run_ids,
    )
    db.commit()
    span = ""
    if ranged:
        span = f"_{day_from or 'start'}_to_{day_to or 'today'}"
    return Response(
        content,
        media_type=_XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="applicant_results{span}.xlsx"'
        },
    )
