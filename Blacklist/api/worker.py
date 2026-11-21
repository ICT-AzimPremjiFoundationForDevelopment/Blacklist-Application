"""The scoring worker.

    python -m api.worker

Scoring is O(list x new) with no blocking -- measured at ~44 s for 200 x 2000
records -- so it cannot run inside a request. The `jobs` table is the queue,
and this polls it.

A table rather than an in-process background task, for three reasons: a job
survives a restart, it carries the person who started it, and progress is
readable by the request that polls for it.
"""

from __future__ import annotations

import datetime as dt
import logging
import signal
import time
import traceback

from sqlalchemy import select, update
from sqlalchemy.orm import Session as DbSession

from namematch import pipeline

from . import engine_db
from .config import Settings, settings as get_settings
from .deps import engine
from .models import Job, JobState, RunFiles, UploadedFile, utcnow
from .storage import build_storage

log = logging.getLogger("namematch.worker")

POLL_SECONDS = 2.0
# A 'running' job older than this had its worker killed: nothing is going to
# finish it, and leaving it running means the submitter waits forever.
STALE_AFTER = dt.timedelta(hours=6)
# How often the engine reports progress, in new records.
PROGRESS_EVERY = 50


def _as_utc(value: dt.datetime | None) -> dt.datetime | None:
    # SQLite returns naive datetimes even from a timezone-aware column.
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def claim_one(db: DbSession) -> Job | None:
    """Take the oldest queued job, or return None.

    The UPDATE re-checks `state = 'queued'`, so two workers racing for the
    same row cannot both win -- the loser sees rowcount 0 and tries the next.
    """
    while True:
        job_id = db.scalars(
            select(Job.job_id)
            .where(Job.state == JobState.QUEUED.value)
            .order_by(Job.job_id)
            .limit(1)
        ).first()
        if job_id is None:
            return None

        result = db.execute(
            update(Job)
            .where(Job.job_id == job_id, Job.state == JobState.QUEUED.value)
            .values(state=JobState.RUNNING.value, started_at=utcnow())
        )
        db.commit()
        if result.rowcount:
            return db.get(Job, job_id)


def reap_stale(db: DbSession) -> int:
    """Fail jobs left 'running' by a worker that died."""
    cutoff = utcnow() - STALE_AFTER
    stale = [
        job
        for job in db.scalars(select(Job).where(Job.state == JobState.RUNNING.value))
        if (started := _as_utc(job.started_at)) is None or started < cutoff
    ]
    for job in stale:
        job.state = JobState.FAILED.value
        job.finished_at = utcnow()
        job.error = (
            "the worker handling this job stopped without finishing it; "
            "submit the file again"
        )
    if stale:
        db.commit()
        log.warning("failed %d stale job(s)", len(stale))
    return len(stale)


def execute(db: DbSession, settings: Settings, job: Job) -> None:
    """Run one claimed job to completion or failure."""
    # Captured before the first progress commit: this session expires its
    # objects on commit, so reading job.job_id inside the callback would
    # re-query the row on every single progress report.
    job_id = job.job_id
    storage = build_storage(settings)
    blacklist = db.get(UploadedFile, job.blacklist_file_id)
    admission = db.get(UploadedFile, job.admission_file_id)
    if blacklist is None or admission is None:
        raise RuntimeError("the job references a file that is no longer present")

    list_path = storage.local_path(blacklist.stored_key)
    new_path = storage.local_path(admission.stored_key)
    engine_db_url = engine_db.engine_target(settings.db_url)

    def report(done: int, total: int) -> None:
        # Its own short transaction each time. The engine commits each of its
        # writes immediately and holds no transaction across the scoring loop,
        # so these updates are visible to pollers while the run continues.
        db.execute(
            update(Job)
            .where(Job.job_id == job_id)
            .values(progress_done=done, progress_total=total)
        )
        db.commit()

    summary = pipeline.run_match(
        list_path,
        new_path,
        engine_db_url,
        notes=f"job {job_id}, submitted by {admission.uploaded_by_email}",
        progress=report,
        progress_every=PROGRESS_EVERY,
        # Only runs the review queue can see may vouch for an applicant
        # already being scored: one carried over from a CLI run, or a run
        # whose job failed, would otherwise vanish from the queue.
        prior_runs=engine_db.visible_run_ids(db),
    )

    # The seam: the engine owns `runs`, this owns the link from a run to its
    # inputs and the person who started it. See api/models.py.
    db.add(
        RunFiles(
            run_id=summary.run_id,
            blacklist_file_id=blacklist.file_id,
            admission_file_id=admission.file_id,
            created_by=job.created_by,
            # Starting a cycle is refused while a job is open, so the cycle
            # current now is the one prior_runs above was taken from.
            cycle_id=engine_db.current_cycle_id(db),
        )
    )
    job.run_id = summary.run_id
    job.state = JobState.DONE.value
    job.finished_at = utcnow()
    job.progress_done = summary.scored_count
    job.progress_total = summary.scored_count
    db.commit()
    log.info(
        "job %d -> run %d: %s (%d comparisons; %d of %d applicants scored, "
        "the rest unchanged)",
        job_id,
        summary.run_id,
        summary.buckets,
        summary.compared,
        summary.scored_count,
        summary.new_count,
    )


def run_one(settings: Settings | None = None) -> bool:
    """Claim and execute a single job. True if one was handled.

    Separated from the loop so the test suite can drive the worker a job at a
    time instead of starting a process and waiting on a clock.
    """
    settings = settings or get_settings()
    with DbSession(engine()) as db:
        job = claim_one(db)
        if job is None:
            return False
        job_id = job.job_id
        try:
            execute(db, settings, job)
        except Exception as error:
            db.rollback()
            log.exception("job %d failed", job_id)
            # The message is stored so the submitter is told something
            # actionable; the traceback goes to the log, not to the API.
            db.execute(
                update(Job)
                .where(Job.job_id == job_id)
                .values(
                    state=JobState.FAILED.value,
                    finished_at=utcnow(),
                    error=f"{type(error).__name__}: {error}"[:2000],
                )
            )
            db.commit()
            log.debug("%s", traceback.format_exc())
        return True


def main() -> None:  # pragma: no cover - process entry point
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)-5s %(name)s %(message)s"
    )
    settings = get_settings()
    log.info(
        "worker started (storage=%s, db=%s)", settings.storage_backend, settings.db_url
    )

    stopping = False

    def stop(signum, _frame):
        nonlocal stopping
        log.info("signal %s received; finishing the current job then stopping", signum)
        stopping = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    with DbSession(engine()) as db:
        reap_stale(db)

    while not stopping:
        try:
            if not run_one(settings):
                time.sleep(POLL_SECONDS)
        except Exception:
            # claim_one itself failing (a locked database, say) must not kill
            # the worker; back off and try again.
            log.exception("worker loop error; backing off")
            time.sleep(POLL_SECONDS * 5)

    log.info("worker stopped")


if __name__ == "__main__":  # pragma: no cover
    main()
