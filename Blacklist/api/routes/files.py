"""Upload, list, download, preview, activate and delete -- for both roles.

The two role boundaries this module enforces:

  Blacklist files  -- only a Blacklist Owner may upload, list, download,
                      preview or activate one. There is only ever one: an
                      upload replaces the previous file and is active at once. The Admission Team has no
                      endpoint here at all, by design: a run uses whichever
                      version is active, so they never need to see the list
                      and cannot pick an older version to probe against.
                      The one exception is /blacklist-status, which says
                      only that the active version changed, and when.

  Admission files  -- only the Admission Team may upload them. There is
                      one applicant file for the whole team: an upload
                      replaces the previous one. Review Matches shows the
                      applicants in the file the latest run scored.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select, update

from .. import audit
from ..deps import AdmissionTeam, AnyRole, BlacklistOwner, Config, Db
from ..models import AuditLog, FileKind, Job, JobState, UploadedFile, utcnow
from ..storage import build_storage
from ..uploads import save_upload

router = APIRouter(prefix="/api", tags=["files"])

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# A preview is for eyeballing a file, not for pulling it through the API one
# page at a time; the hard cap is what stops it becoming a bulk export route.
PREVIEW_MAX_ROWS = 50


def _as_json(row: UploadedFile) -> dict:
    return {
        "file_id": row.file_id,
        "kind": row.kind,
        "original_name": row.original_name,
        "sha256": row.sha256,
        "byte_size": row.byte_size,
        "row_count": row.row_count,
        "sheet_name": row.sheet_name,
        "uploaded_by_email": row.uploaded_by_email,
        "uploaded_at": row.uploaded_at,
        "is_active": row.is_active,
        "date_check": json.loads(row.date_check_json) if row.date_check_json else None,
    }


def _load(db, file_id: int, kind: FileKind) -> UploadedFile:
    row = db.get(UploadedFile, file_id)
    # Same 404 for "no such file" and "wrong kind", so the blacklist endpoints
    # cannot be used to confirm that an admission file id exists.
    if row is None or row.kind != kind.value or row.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such file")
    return row


def _download(db, request, principal, row: UploadedFile, cfg) -> StreamingResponse:
    storage = build_storage(cfg)
    try:
        handle = storage.open(row.stored_key)
    except FileNotFoundError:
        audit.record(
            db,
            request,
            action=f"{row.kind}.download",
            principal=principal,
            target_kind="uploaded_file",
            target_id=row.file_id,
            outcome="error",
            reason="missing from storage",
        )
        db.commit()
        raise HTTPException(
            status.HTTP_410_GONE, "the stored file is missing from storage"
        ) from None

    audit.record(
        db,
        request,
        action=f"{row.kind}.download",
        principal=principal,
        target_kind="uploaded_file",
        target_id=row.file_id,
        original_name=row.original_name,
        sha256=row.sha256,
    )
    db.commit()
    return StreamingResponse(
        handle,
        media_type=_XLSX,
        headers={
            # The stored name is re-quoted rather than echoed, so a filename
            # with a newline or a quote in it cannot inject a header.
            "Content-Disposition": f'attachment; filename="{row.original_name!s}"'.replace(
                "\n", ""
            )
        },
    )


def _delete(db, request, principal, row: UploadedFile) -> Response:
    """Withdraw an upload made by mistake.

    A soft delete: the row is marked and drops out of every list, lookup and
    run start, but stays in the database, and the stored blob stays too.
    Completed runs and the audit log name this file_id, and the review queue
    was built from it, so erasing it would leave them pointing at nothing.
    """
    open_job = db.scalars(
        select(Job).where(
            or_(
                Job.admission_file_id == row.file_id,
                Job.blacklist_file_id == row.file_id,
            ),
            Job.state.in_((JobState.QUEUED.value, JobState.RUNNING.value)),
        )
    ).first()
    refusal = None
    if open_job is not None:
        # The worker reads the file when it picks the job up.
        refusal = (
            "A screening is still in progress. Wait for it to finish before "
            "deleting this file."
        )
    if refusal is not None:
        audit.record(
            db,
            request,
            action=f"{row.kind}.delete",
            principal=principal,
            target_kind="uploaded_file",
            target_id=row.file_id,
            outcome="error",
            reason=refusal,
        )
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, refusal)

    # The active classified list can be deleted too. That leaves no active
    # version, and run starts are refused -- with a message saying so --
    # until the owner marks another one active. The web app warns first.
    was_active = row.is_active
    row.is_active = False
    row.deleted_at = utcnow()
    audit.record(
        db,
        request,
        action=f"{row.kind}.delete",
        principal=principal,
        target_kind="uploaded_file",
        target_id=row.file_id,
        original_name=row.original_name,
        sha256=row.sha256,
        was_active=was_active,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _cell(value):
    """One spreadsheet value as something json.dumps will accept.

    Real input workbooks carry blanks, dates and mobile numbers that Excel
    stored as floats, and three of those break a naive serialisation:

    - A blank in a numeric column is NaN, and `json.dumps` rejects it outright
      ("Out of range float values are not JSON compliant"). Replacing it via
      `frame.where(frame.notna(), None)` does *not* work: on a float column
      the None is coerced straight back to NaN, because the dtype is unchanged.
    - pandas hands back numpy scalars, which are not the Python ints and
      floats the encoder knows.
    - Dates arrive as Timestamp, and NaT is a datetime subclass whose
      isoformat() is the string "NaT".

    So missing-ness is tested first, with pandas' own check.
    """
    import datetime as dt

    import pandas as pd

    try:
        if value is None or pd.isna(value):
            return None
    except (TypeError, ValueError):
        # pd.isna raises on anything array-like; such a value is not missing.
        pass

    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if hasattr(value, "item"):  # numpy scalar, incl. datetime64
        value = value.item()
        if isinstance(value, (dt.datetime, dt.date)):
            return value.isoformat()
    if isinstance(value, (str, bool, int, float)):
        return value
    return str(value)


def _preview(db, request, principal, row: UploadedFile, cfg, limit: int) -> dict:
    import pandas as pd

    storage = build_storage(cfg)
    frame = pd.read_excel(storage.local_path(row.stored_key), nrows=limit)
    records = [
        {str(column): _cell(value) for column, value in record.items()}
        for record in frame.to_dict(orient="records")
    ]

    audit.record(
        db,
        request,
        action=f"{row.kind}.preview",
        principal=principal,
        target_kind="uploaded_file",
        target_id=row.file_id,
        rows_returned=len(records),
    )
    db.commit()
    return {
        "file_id": row.file_id,
        "original_name": row.original_name,
        "columns": [str(c) for c in frame.columns],
        "rows": records,
        "row_count": row.row_count,
        "truncated": bool(row.row_count and row.row_count > len(records)),
    }


# ---------------------------------------------------------------------------
# Blacklist files -- Blacklist Owner only
# ---------------------------------------------------------------------------


@router.post("/blacklist-files", status_code=status.HTTP_201_CREATED)
async def upload_blacklist(
    request: Request,
    db: Db,
    cfg: Config,
    principal: BlacklistOwner,
    file: UploadFile = File(...),
):
    """Replace the classified file.

    There is only ever one: the upload becomes the active file at once, and
    the one it replaces is soft-deleted, the same as a delete. Refused while
    a run is scoring, since the worker reads the file when it picks a job up.
    """
    open_job = db.scalars(
        select(Job).where(Job.state.in_((JobState.QUEUED.value, JobState.RUNNING.value)))
    ).first()
    if open_job is not None:
        refusal = (
            "A screening is still in progress. Wait for it to finish before "
            "uploading a new classified file."
        )
        audit.record(
            db,
            request,
            action="blacklist.upload",
            principal=principal,
            outcome="error",
            reason=refusal,
        )
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, refusal)

    row = save_upload(
        db, build_storage(cfg), cfg, principal, FileKind.BLACKLIST, file
    )
    replaced = db.scalars(
        select(UploadedFile).where(
            UploadedFile.kind == FileKind.BLACKLIST.value,
            UploadedFile.deleted_at.is_(None),
            UploadedFile.file_id != row.file_id,
        )
    ).all()
    for old in replaced:
        old.is_active = False
        old.deleted_at = utcnow()
    was_active = row.is_active
    row.is_active = True
    audit.record(
        db,
        request,
        action="blacklist.upload",
        principal=principal,
        target_kind="uploaded_file",
        target_id=row.file_id,
        original_name=row.original_name,
        sha256=row.sha256,
        row_count=row.row_count,
        replaced=[old.file_id for old in replaced],
    )
    if not was_active:
        # /blacklist-status reads the activation time from here.
        audit.record(
            db,
            request,
            action="blacklist.activate",
            principal=principal,
            target_kind="uploaded_file",
            target_id=row.file_id,
            original_name=row.original_name,
            row_count=row.row_count,
        )
    db.commit()
    return _as_json(row)


@router.get("/blacklist-files")
async def list_blacklist(db: Db, principal: BlacklistOwner):
    rows = db.scalars(
        select(UploadedFile)
        .where(
            UploadedFile.kind == FileKind.BLACKLIST.value,
            UploadedFile.deleted_at.is_(None),
        )
        .order_by(UploadedFile.uploaded_at.desc())
    ).all()
    return [_as_json(r) for r in rows]


@router.post("/blacklist-files/{file_id}/activate")
async def activate_blacklist(
    file_id: int, request: Request, db: Db, principal: BlacklistOwner
):
    """Make this the version runs score against.

    Exactly one blacklist file is active. The Admission Team starts runs but
    never chooses the blacklist, so they cannot re-run against an older
    version to see what changed between them.
    """
    row = _load(db, file_id, FileKind.BLACKLIST)
    db.execute(
        update(UploadedFile)
        .where(
            UploadedFile.kind == FileKind.BLACKLIST.value,
            UploadedFile.file_id != row.file_id,
        )
        .values(is_active=False)
    )
    row.is_active = True
    audit.record(
        db,
        request,
        action="blacklist.activate",
        principal=principal,
        target_kind="uploaded_file",
        target_id=row.file_id,
        original_name=row.original_name,
        row_count=row.row_count,
    )
    db.commit()
    return _as_json(row)


@router.get("/blacklist-files/{file_id}/download")
async def download_blacklist(
    file_id: int, request: Request, db: Db, cfg: Config, principal: BlacklistOwner
):
    return _download(db, request, principal, _load(db, file_id, FileKind.BLACKLIST), cfg)


@router.delete("/blacklist-files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_blacklist(
    file_id: int, request: Request, db: Db, principal: BlacklistOwner
):
    return _delete(db, request, principal, _load(db, file_id, FileKind.BLACKLIST))


@router.get("/blacklist-files/{file_id}/preview")
async def preview_blacklist(
    file_id: int,
    request: Request,
    db: Db,
    cfg: Config,
    principal: BlacklistOwner,
    limit: int = PREVIEW_MAX_ROWS,
):
    row = _load(db, file_id, FileKind.BLACKLIST)
    return _preview(db, request, principal, row, cfg, min(limit, PREVIEW_MAX_ROWS))


@router.get("/blacklist-status")
async def blacklist_status(db: Db, principal: AnyRole):
    """Which classified-list version runs score against now, and since when.

    Open to both roles so the Admission Team can be told when the list
    changes and re-score. It names the version by file id -- which runs
    already show them -- and never the file's name or contents.
    """
    row = db.scalars(
        select(UploadedFile).where(
            UploadedFile.kind == FileKind.BLACKLIST.value,
            UploadedFile.is_active.is_(True),
            UploadedFile.deleted_at.is_(None),
        )
    ).first()
    if row is None:
        return {"active": None}
    # Activation flips a flag rather than stamping a time, so the time comes
    # from the audit log. A version made active before that was recorded
    # falls back to its upload time.
    activated_at = db.scalars(
        select(AuditLog.at)
        .where(
            AuditLog.action == "blacklist.activate",
            AuditLog.target_id == str(row.file_id),
            AuditLog.outcome == "ok",
        )
        .order_by(AuditLog.at.desc())
    ).first()
    return {
        "active": {
            "version": row.file_id,
            "activated_at": activated_at or row.uploaded_at,
            "row_count": row.row_count,
        }
    }


# ---------------------------------------------------------------------------
# Admission files -- Admission Team only, and only their own
# ---------------------------------------------------------------------------


def _own_admission(db, file_id: int, principal) -> UploadedFile:
    # The applicant file is the team's, not the uploader's.
    return _load(db, file_id, FileKind.ADMISSION)


@router.post("/admission-files", status_code=status.HTTP_201_CREATED)
async def upload_admission(
    request: Request,
    db: Db,
    cfg: Config,
    principal: AdmissionTeam,
    file: UploadFile = File(...),
):
    """Replace the team's applicant file.

    The one it replaces is soft-deleted, the same as a delete; its runs and
    outcomes stay. Refused while a run is scoring, since the worker reads the
    file when it picks a job up.
    """
    open_job = db.scalars(
        select(Job).where(Job.state.in_((JobState.QUEUED.value, JobState.RUNNING.value)))
    ).first()
    if open_job is not None:
        refusal = (
            "A screening is still in progress. Wait for it to finish before "
            "uploading a new applicant list."
        )
        audit.record(
            db,
            request,
            action="admission.upload",
            principal=principal,
            outcome="error",
            reason=refusal,
        )
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, refusal)

    row = save_upload(
        db, build_storage(cfg), cfg, principal, FileKind.ADMISSION, file
    )
    replaced = db.scalars(
        select(UploadedFile).where(
            UploadedFile.kind == FileKind.ADMISSION.value,
            UploadedFile.deleted_at.is_(None),
            UploadedFile.file_id != row.file_id,
        )
    ).all()
    for old in replaced:
        old.deleted_at = utcnow()
    audit.record(
        db,
        request,
        action="admission.upload",
        principal=principal,
        target_kind="uploaded_file",
        target_id=row.file_id,
        original_name=row.original_name,
        sha256=row.sha256,
        row_count=row.row_count,
        replaced=[old.file_id for old in replaced],
    )
    db.commit()
    return _as_json(row)


@router.get("/admission-files")
async def list_admissions(db: Db, principal: AdmissionTeam):
    rows = db.scalars(
        select(UploadedFile)
        .where(
            UploadedFile.kind == FileKind.ADMISSION.value,
            UploadedFile.deleted_at.is_(None),
        )
        .order_by(UploadedFile.uploaded_at.desc())
    ).all()
    return [_as_json(r) for r in rows]


@router.get("/admission-files/{file_id}/download")
async def download_admission(
    file_id: int, request: Request, db: Db, cfg: Config, principal: AdmissionTeam
):
    return _download(db, request, principal, _own_admission(db, file_id, principal), cfg)


@router.delete("/admission-files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_admission(
    file_id: int, request: Request, db: Db, principal: AdmissionTeam
):
    return _delete(db, request, principal, _own_admission(db, file_id, principal))


@router.get("/admission-files/{file_id}/preview")
async def preview_admission(
    file_id: int,
    request: Request,
    db: Db,
    cfg: Config,
    principal: AdmissionTeam,
    limit: int = PREVIEW_MAX_ROWS,
):
    row = _own_admission(db, file_id, principal)
    return _preview(db, request, principal, row, cfg, min(limit, PREVIEW_MAX_ROWS))
