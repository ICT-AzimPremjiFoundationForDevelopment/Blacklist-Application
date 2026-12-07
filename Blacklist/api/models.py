"""Tables the web layer owns.

These live alongside the engine's tables (runs, records, pairs, decisions) in
the same database, but they are deliberately *not* modifications of them.
namematch.db.connect() runs its whole SCHEMA through executescript() on every
single connection, so the engine re-asserts its own tables constantly. Adding
columns to `runs` would mean the engine's idea of its schema and Alembic's
would both be partly right, and neither would be authoritative.

So the link from an engine run to the files and person behind it is a side
table (`run_files`) keyed on run_id. The engine stays the owner of its schema,
the API stays the owner of its own, and the seam between them is one foreign
key rather than a shared table definition.
"""

from __future__ import annotations

import datetime as dt
import enum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class UTCDateTime(TypeDecorator):
    """A timestamp stored as UTC and always read back marked as UTC.

    SQLite keeps no time zone: a timezone-aware column hands back a bare
    datetime, which the API then sent without an offset and the browser read
    as local time -- 5 h 30 min out in India. Postgres keeps the zone; this
    gives both databases the same answer. The screen shows these in IST.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(dt.timezone.utc)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value


class Base(DeclarativeBase):
    pass


class FileKind(str, enum.Enum):
    BLACKLIST = "blacklist"
    ADMISSION = "admission"


class JobState(str, enum.Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class AppUser(Base):
    """Recorded on first login, so audit rows can name a person later.

    Identity is owned by the directory; this is a local cache of the display
    fields, never a credential store.
    """

    __tablename__ = "app_users"

    subject: Mapped[str] = mapped_column(String(128), primary_key=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(256))
    first_seen_at: Mapped[dt.datetime] = mapped_column(UTCDateTime(), default=utcnow)
    last_seen_at: Mapped[dt.datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Session(Base):
    """Server-side session. The cookie carries only this opaque id.

    Server-side rather than a self-contained signed cookie so that logging out
    actually revokes access, and so an administrator can end every session
    after a role change in the directory. For a store of names, dates of birth
    and mobile numbers that is worth the one extra query per request.
    """

    __tablename__ = "sessions"

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    subject: Mapped[str] = mapped_column(String(128), ForeignKey("app_users.subject"), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(256))
    # The single role this session acts under. Comma-separated only because
    # the column predates the one-role rule; it now holds one name, or the
    # empty string while a multi-role user has not chosen yet.
    #
    # A session with no roles is inert: require_role() denies every guarded
    # endpoint on an empty set. That is deliberate -- it means a user entitled
    # to both roles never holds a session carrying both, so no mistake in a
    # single guard can hand them both at once.
    roles: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    # Everything the directory says they may act as, so the choice can be
    # offered and re-offered without going back to the identity provider.
    available_roles: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime(), default=utcnow)
    expires_at: Mapped[dt.datetime] = mapped_column(UTCDateTime(), nullable=False)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime())

    __table_args__ = (Index("ix_sessions_subject", "subject"),)


class UploadedFile(Base):
    """One uploaded workbook, with who supplied it.

    This replaces newest-file-wins discovery in namematch.paths. That
    convention is fine for one operator at a terminal and unworkable with
    uploads: two people upload, the later timestamp silently wins, and nothing
    records who supplied what. Every run now names the file ids it used.
    """

    __tablename__ = "uploaded_files"

    file_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    original_name: Mapped[str] = mapped_column(String(512), nullable=False)
    # Opaque key in whichever storage backend is configured, never a path the
    # client supplied or can influence.
    stored_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    row_count: Mapped[int | None] = mapped_column(Integer)
    sheet_name: Mapped[str | None] = mapped_column(String(256))
    uploaded_by: Mapped[str] = mapped_column(String(128), nullable=False)
    uploaded_by_email: Mapped[str] = mapped_column(String(320), nullable=False)
    uploaded_at: Mapped[dt.datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # Only meaningful for blacklist files: the version runs score against.
    # Set by a Blacklist Owner, never chosen per-run by the Admission Team --
    # otherwise they could fish by re-running against older versions.
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    deleted_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime())
    # The upload's date-of-birth check (api/uploads.py:check_dates), as JSON:
    # counts and Excel row numbers only, never cell contents. Null for a file
    # uploaded before the check existed or whose columns could not be read.
    date_check_json: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("kind IN ('blacklist','admission')", name="ck_uploaded_files_kind"),
        Index("ix_uploaded_files_kind_active", "kind", "is_active"),
        Index("ix_uploaded_files_uploader", "uploaded_by"),
    )


class RunFiles(Base):
    """Links an engine run to its inputs and the person who started it.

    run_id references namematch's own `runs` table, which this layer does not
    define -- hence no ForeignKey here. SQLite would not enforce it across the
    boundary without PRAGMA foreign_keys anyway, and declaring one would imply
    Alembic owns a table it does not.
    """

    __tablename__ = "run_files"

    run_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    blacklist_file_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("uploaded_files.file_id"), nullable=False
    )
    admission_file_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("uploaded_files.file_id"), nullable=False
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # The review cycle the run belongs to; null for runs from before the
    # first cycle was started. Only the current cycle's runs are visible.
    cycle_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("review_cycles.cycle_id")
    )

    __table_args__ = (
        Index("ix_run_files_created_by", "created_by"),
        Index("ix_run_files_cycle", "cycle_id"),
    )


class ReviewCycle(Base):
    """A fresh start for the Admission Team's shared review.

    Starting one archives everything before it: the earlier runs leave the
    queue, the results and the run list; applicants are scored afresh rather
    than carried over; and no earlier outcome pre-fills a pair. Nothing is
    deleted except the engine's one-row-per-pair `decisions` cache -- every
    outcome stays in decision_history, and an archived cycle's final outcome
    for a pair is its latest history row at or below `history_floor`.

    The current cycle is the newest row. Before the first, runs have a null
    cycle_id and that null "cycle" is current.
    """

    __tablename__ = "review_cycles"

    cycle_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[dt.datetime] = mapped_column(UTCDateTime(), default=utcnow)
    started_by: Mapped[str] = mapped_column(String(128), nullable=False)
    started_by_email: Mapped[str] = mapped_column(String(320), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # decision_history ids at or below this belong to earlier cycles. Outcome
    # history shown or exported in this cycle starts above it.
    history_floor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Job(Base):
    """A scoring run in flight.

    Scoring is O(list x new) with no blocking, measured at ~44s for
    200 x 2000 on the reference machine, so it cannot run inside a request.
    Rows here survive a restart, which an in-process background task would
    not, and carry the owner so progress is only visible to them.
    """

    __tablename__ = "jobs"

    job_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default=JobState.QUEUED.value)
    admission_file_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("uploaded_files.file_id"), nullable=False
    )
    blacklist_file_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("uploaded_files.file_id"), nullable=False
    )
    run_id: Mapped[int | None] = mapped_column(Integer)
    progress_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime(), default=utcnow)
    started_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime())

    __table_args__ = (
        CheckConstraint(
            "state IN ('queued','running','done','failed')", name="ck_jobs_state"
        ),
        Index("ix_jobs_state", "state"),
        Index("ix_jobs_created_by", "created_by"),
    )


class AuditLog(Base):
    """Append-only record of who did what.

    With full-pair visibility the Admission Team can read blacklist values for
    anyone who matches, so the file-level role split stops bulk export but not
    gradual enumeration. This table is what makes that boundary observable:
    uploads, downloads, previews, activations and logins all land here, and
    nothing in the application updates or deletes a row.
    """

    __tablename__ = "audit_log"

    audit_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[dt.datetime] = mapped_column(UTCDateTime(), default=utcnow)
    actor: Mapped[str | None] = mapped_column(String(128))
    actor_email: Mapped[str | None] = mapped_column(String(320))
    actor_roles: Mapped[str | None] = mapped_column(String(256))
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_kind: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    detail_json: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("ix_audit_at", "at"),
        Index("ix_audit_actor", "actor"),
        Index("ix_audit_target", "target_kind", "target_id"),
    )
