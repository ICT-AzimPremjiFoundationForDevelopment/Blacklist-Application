"""Starting a scoring run, and watching it.

Who may do what here:

  POST /api/runs        Admission Team. They submit their own file; they do
                        *not* name the blacklist. The run uses whichever
                        version a Blacklist Owner marked active, so they
                        cannot re-run against an older version to see what
                        changed between them.

  GET  /api/jobs/{id}   The submitter, or a Blacklist Owner -- who has a
                        legitimate interest in knowing their list is in use.

  GET  /api/runs        Completed runs, and their exports. Both roles see
                        every run: the Admission Team reviews them as one
                        shared queue (see routes/review.py).
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from starlette.background import BackgroundTask

from namematch import pipeline

from .. import audit, engine_db
from ..deps import AdmissionTeam, AnyRole, Config, Db
from ..models import AppUser, FileKind, Job, JobState, RunFiles, UploadedFile
from ..storage import build_storage

router = APIRouter(prefix="/api", tags=["runs"])

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_OPEN_STATES = (JobState.QUEUED.value, JobState.RUNNING.value)


def _run_by(db, jobs: list[Job]) -> dict[str, str]:
    """Who started each job, by subject: the name from their sign-in, else
    their email."""
    subjects = {job.created_by for job in jobs if job.created_by}
    if not subjects:
        return {}
    users = db.scalars(select(AppUser).where(AppUser.subject.in_(subjects)))
    return {user.subject: user.display_name or user.email for user in users}


def _job_json(job: Job, run_by: dict[str, str] | None = None) -> dict:
    return {
        "job_id": job.job_id,
        "state": job.state,
        "admission_file_id": job.admission_file_id,
        "blacklist_file_id": job.blacklist_file_id,
        "run_id": job.run_id,
        "progress_done": job.progress_done,
        "progress_total": job.progress_total,
        "error": job.error,
        "created_at": job.created_at,
        "created_by_name": (run_by or {}).get(job.created_by),
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
async def start_run(
    payload: dict, request: Request, db: Db, principal: AdmissionTeam
):
    """Queue a scoring run. Returns 202 and a job to poll -- see api/worker.py."""
    file_id = payload.get("admission_file_id")
    if not isinstance(file_id, int):
        raise HTTPException(422, "admission_file_id (an integer) is required")

    admission = db.get(UploadedFile, file_id)
    if (
        admission is None
        or admission.kind != FileKind.ADMISSION.value
        or admission.deleted_at is not None
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such file")

    blacklist = db.scalars(
        select(UploadedFile).where(
            UploadedFile.kind == FileKind.BLACKLIST.value,
            UploadedFile.is_active.is_(True),
            UploadedFile.deleted_at.is_(None),
        )
    ).first()
    if blacklist is None:
        audit.record(
            db,
            request,
            action="run.start",
            principal=principal,
            outcome="error",
            reason="no active blacklist",
        )
        db.commit()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "No classified list is available. The Classified List Owner must "
            "upload one before screening can start.",
        )

    existing = db.scalars(
        select(Job).where(
            Job.admission_file_id == admission.file_id,
            Job.blacklist_file_id == blacklist.file_id,
            Job.state.in_(_OPEN_STATES),
        )
    ).first()
    if existing is not None:
        # A double-submit would otherwise burn the whole run again for an
        # identical result, and scoring is measured in minutes.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Screening has already started for this file.",
        )

    job = Job(
        admission_file_id=admission.file_id,
        blacklist_file_id=blacklist.file_id,
        created_by=principal.subject,
        progress_total=admission.row_count or 0,
    )
    db.add(job)
    db.flush()
    audit.record(
        db,
        request,
        action="run.start",
        principal=principal,
        target_kind="job",
        target_id=job.job_id,
        admission_file_id=admission.file_id,
        blacklist_file_id=blacklist.file_id,
        admission_rows=admission.row_count,
        blacklist_rows=blacklist.row_count,
    )
    db.commit()
    return _job_json(job, _run_by(db, [job]))


@router.get("/jobs")
async def list_jobs(db: Db, principal: AnyRole):
    # The whole team's: there is one applicant file, and a colleague's job
    # is what holds up the next upload. Only the current review cycle's:
    # a new cycle archives the earlier jobs along with their runs. No job can
    # be open across the boundary -- a cycle is refused while one is.
    statement = select(Job).order_by(Job.job_id.desc()).limit(50)
    cycle = engine_db.current_cycle(db)
    if cycle is not None:
        statement = statement.where(Job.created_at >= cycle.started_at)
    jobs = list(db.scalars(statement))
    run_by = _run_by(db, jobs)
    return [_job_json(job, run_by) for job in jobs]


@router.get("/jobs/{job_id}")
async def get_job(job_id: int, db: Db, principal: AnyRole):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such job")
    return _job_json(job, _run_by(db, [job]))


def _visible_run(db, run_id: int, principal) -> RunFiles:
    link = engine_db.visible_run(db, run_id)
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such run")
    return link


def _run_json(db, link: RunFiles) -> dict:
    row = engine_db.run_row(db, link.run_id) or {}
    counts = engine_db.bucket_counts(db, link.run_id)
    return {
        "run_id": link.run_id,
        "created_at": row.get("created_at"),
        "list_count": row.get("list_count"),
        "new_count": row.get("new_count"),
        # Of new_count, the applicants scored in this run; the rest were
        # unchanged since an earlier run, whose results still stand. Null for
        # runs from before carry-over, which scored everyone.
        "scored_count": row.get("scored_count"),
        "pair_count": row.get("pair_count"),
        "buckets": counts,
        "decided": engine_db.decided_count(db, link.run_id),
        "blacklist_file_id": link.blacklist_file_id,
        "admission_file_id": link.admission_file_id,
    }


@router.get("/runs")
async def list_runs(db: Db, principal: AnyRole):
    return [_run_json(db, link) for link in engine_db.visible_runs(db, limit=50)]


@router.get("/runs/{run_id}")
async def get_run(run_id: int, db: Db, principal: AnyRole):
    return _run_json(db, _visible_run(db, run_id, principal))


def _workbook_response(
    db,
    request,
    principal,
    run_id: int | None,
    filename: str,
    action: str,
    write,
    **detail,
) -> FileResponse:
    """Write a workbook to a temporary directory and stream it back.

    Temporary rather than the project's Results/ folder: this is one reader's
    download, not a shared artefact, and Results/ is where newest-file-wins
    discovery looks for inputs.
    """
    tmpdir = tempfile.mkdtemp(prefix="nm-export-")
    path, count, counts = write(Path(tmpdir) / filename)

    audit.record(
        db,
        request,
        action=action,
        principal=principal,
        target_kind="run" if run_id is not None else None,
        target_id=run_id,
        rows=count,
        counts=counts,
        **detail,
    )
    db.commit()
    return FileResponse(
        path,
        media_type=_XLSX,
        filename=filename,
        # Removed once the response has been sent. Without this, every export
        # leaves a workbook full of names and dates of birth in the system
        # temporary directory.
        background=BackgroundTask(shutil.rmtree, tmpdir, ignore_errors=True),
    )


@router.get("/runs/{run_id}/export")
async def export_run(
    run_id: int,
    request: Request,
    db: Db,
    cfg: Config,
    principal: AnyRole,
    include_decided: bool = False,
):
    """The review worklist for a run.

    By default this omits anything already decided, because its job is to
    hand a reviewer what is still outstanding. That makes it the wrong file
    for "what was the result" -- see /reviewed and /confirmed below, which
    exist because this endpoint was being read as the finished output.
    """
    link = _visible_run(db, run_id, principal)
    engine_db_url = engine_db.engine_target(cfg.db_url)
    return _workbook_response(
        db,
        request,
        principal,
        link.run_id,
        f"review_run{run_id}.xlsx",
        "run.export",
        lambda out: pipeline.export_review(
            engine_db_url, out, run_id, include_decided=include_decided
        ),
    )


@router.get("/runs/{run_id}/reviewed")
async def export_reviewed(
    run_id: int, request: Request, db: Db, cfg: Config, principal: AnyRole
):
    """Every flagged pair that has an outcome, with reviewer and timestamp."""
    link = _visible_run(db, run_id, principal)
    engine_db_url = engine_db.engine_target(cfg.db_url)
    return _workbook_response(
        db,
        request,
        principal,
        link.run_id,
        f"reviewed_run{run_id}.xlsx",
        "run.export_reviewed",
        lambda out: pipeline.export_outcomes(
            engine_db_url, out, run_id, since=engine_db.history_floor(db)
        ),
    )


@router.get("/runs/{run_id}/confirmed")
async def export_confirmed(
    run_id: int, request: Request, db: Db, cfg: Config, principal: AnyRole
):
    """Only the pairs a reviewer confirmed as the same person."""
    link = _visible_run(db, run_id, principal)
    engine_db_url = engine_db.engine_target(cfg.db_url)
    return _workbook_response(
        db,
        request,
        principal,
        link.run_id,
        f"confirmed_run{run_id}.xlsx",
        "run.export_confirmed",
        lambda out: pipeline.export_outcomes(
            engine_db_url, out, run_id, confirmed_only=True,
            since=engine_db.history_floor(db),
        ),
    )


# The same two files across every run -- the shared review queue's "All runs"
# view. Not under /runs/, where the path would read as a run id.


def _outcomes_across(db, request, cfg, principal, kind: str, confirmed_only: bool):
    run_ids = engine_db.visible_run_ids(db)
    since = engine_db.history_floor(db)
    engine_db_url = engine_db.engine_target(cfg.db_url)
    return _workbook_response(
        db,
        request,
        principal,
        None,
        f"{kind}_all_runs.xlsx",
        f"run.export_{kind}",
        lambda out: pipeline.export_outcomes_across(
            engine_db_url, out, run_ids, confirmed_only=confirmed_only, since=since
        ),
        run_ids=run_ids,
    )


@router.get("/outcomes/reviewed")
async def export_reviewed_all(
    request: Request, db: Db, cfg: Config, principal: AnyRole
):
    """Every reviewed pair in every run, each pair once."""
    return _outcomes_across(db, request, cfg, principal, "reviewed", False)


@router.get("/outcomes/confirmed")
async def export_confirmed_all(
    request: Request, db: Db, cfg: Config, principal: AnyRole
):
    """Every pair confirmed as the same person, across every run."""
    return _outcomes_across(db, request, cfg, principal, "confirmed", True)
