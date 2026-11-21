"""Upload validation and persistence, shared by both roles.

Validation happens on a temporary copy before anything reaches storage or the
database, so a rejected upload leaves nothing behind.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from sqlalchemy.orm import Session as DbSession

from namematch import paths

from .auth.base import Principal
from .config import Settings
from .models import FileKind, UploadedFile, utcnow
from .storage.base import Storage

# Spelled numerically because Starlette renamed its constants for these codes
# (UNPROCESSABLE_ENTITY -> UNPROCESSABLE_CONTENT, REQUEST_ENTITY_TOO_LARGE ->
# CONTENT_TOO_LARGE) and deprecated the old names; the numbers are the part
# that is stable across versions.
HTTP_413_TOO_LARGE = 413
HTTP_422_UNPROCESSABLE = 422


@dataclass
class Inspected:
    suffix: str
    sheet_name: str
    row_count: int


def _inspect_workbook(path: Path) -> Inspected:
    """Confirm the upload is a readable workbook and count its data rows."""
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as error:
        raise HTTPException(
            HTTP_422_UNPROCESSABLE,
            f"could not read this as a spreadsheet: {type(error).__name__}",
        ) from error
    try:
        if not workbook.sheetnames:
            raise HTTPException(
                HTTP_422_UNPROCESSABLE, "the workbook has no sheets"
            )
        sheet = workbook.worksheets[0]
        # max_row counts the header; a workbook with only a header has no data.
        rows = max((sheet.max_row or 0) - 1, 0)
        if rows == 0:
            raise HTTPException(
                HTTP_422_UNPROCESSABLE,
                "the first sheet has a header but no data rows",
            )
        return Inspected(
            suffix=path.suffix.lower(), sheet_name=sheet.title, row_count=rows
        )
    finally:
        workbook.close()


def _check_admission_ids(path: Path) -> None:
    """Refuse an admission file the worker would refuse, while its uploader
    is still here to hear why: no admission ID column, a blank ID, or one ID
    on two rows. The worker checks again, as the CLI does; this is courtesy."""
    from namematch import excel, pipeline
    from namematch.normalise import build_record

    try:
        rows, mapping = excel.read_sheet(path)
    except ValueError as error:
        raise HTTPException(HTTP_422_UNPROCESSABLE, str(error)) from error
    records = [
        build_record("new", row["_source_row"], {"id": row.get("id"), "name": row.get("name")})
        for row in rows
    ]
    try:
        pipeline.check_admission_ids(records, mapping)
    except ValueError as error:
        raise HTTPException(HTTP_422_UNPROCESSABLE, str(error)) from error


def save_upload(
    db: DbSession,
    storage: Storage,
    settings: Settings,
    principal: Principal,
    kind: FileKind,
    upload: UploadFile,
) -> UploadedFile:
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in settings.allowed_upload_suffixes:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"only {', '.join(settings.allowed_upload_suffixes)} files are accepted, "
            f"not {suffix or 'a file with no extension'}",
        )

    with tempfile.TemporaryDirectory() as tmpdir:
        staged = Path(tmpdir) / f"upload{suffix}"
        size = 0
        with staged.open("wb") as out:
            while chunk := upload.file.read(1 << 20):
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    # Refused while streaming, so an oversized upload is never
                    # fully buffered or written to storage.
                    raise HTTPException(
                        HTTP_413_TOO_LARGE,
                        f"file exceeds the {settings.max_upload_mb} MB limit",
                    )
                out.write(chunk)
        if size == 0:
            raise HTTPException(HTTP_422_UNPROCESSABLE, "the file is empty")

        # The engine already knows how to recognise its own output by sheet
        # layout. A review workbook uploaded as an input would be accepted by
        # column detection -- it has a `new_name` column -- and silently
        # scored against the previous run's results.
        if paths.is_own_output(staged):
            raise HTTPException(
                HTTP_422_UNPROCESSABLE,
                "this is a workbook the tool produced (a review or evaluation "
                "export), not an input spreadsheet",
            )

        inspected = _inspect_workbook(staged)
        if kind is FileKind.ADMISSION:
            _check_admission_ids(staged)

        with staged.open("rb") as handle:
            stored = storage.put(kind.value, handle)

    existing = db.query(UploadedFile).filter_by(stored_key=stored.key).one_or_none()
    if existing is not None and existing.deleted_at is None:
        # Content-addressed keys mean a re-upload of identical bytes is the
        # same object. Returning the existing row keeps storage and the audit
        # trail honest instead of creating a second id for one file.
        return existing
    if existing is not None:
        # The same bytes were uploaded once and then deleted. stored_key is
        # unique, so a second row cannot be made; the deleted one is brought
        # back as this upload, attributed to whoever uploaded it this time.
        # Runs that used it before still name the same file_id.
        existing.original_name = Path(upload.filename or "upload").name
        existing.uploaded_by = principal.subject
        existing.uploaded_by_email = principal.email
        existing.uploaded_at = utcnow()
        existing.is_active = False
        existing.deleted_at = None
        db.flush()
        return existing

    row = UploadedFile(
        kind=kind.value,
        original_name=Path(upload.filename or "upload").name,
        stored_key=stored.key,
        sha256=stored.sha256,
        byte_size=stored.byte_size,
        row_count=inspected.row_count,
        sheet_name=inspected.sheet_name,
        uploaded_by=principal.subject,
        uploaded_by_email=principal.email,
        uploaded_at=utcnow(),
        is_active=False,
    )
    db.add(row)
    db.flush()
    return row
