"""Queued scoring runs: enqueue, claim, progress, completion, failure.

The worker is driven a job at a time via `worker.run_one()` rather than by
starting a process and waiting on a clock, so these are deterministic.
"""

from __future__ import annotations

from conftest import (
    ADMISSION,
    ADMISSION_2,
    OWNER,
    admission_bytes,
    audit_actions,
    blacklist_bytes,
    login,
    logout,
    upload,
)

BL = "/api/blacklist-files"
ADM = "/api/admission-files"
RUNS = "/api/runs"


def _activate_blacklist(client, rows: int = 5) -> int:
    login(client, OWNER)
    file_id = upload(client, BL, blacklist_bytes(rows), "list.xlsx").json()["file_id"]
    client.post(f"{BL}/{file_id}/activate")
    logout(client)
    return file_id


def _submit(client, rows: int = 4):
    """Upload an admission file as the Admission Team and queue a run."""
    login(client, ADMISSION)
    file_id = upload(client, ADM, admission_bytes(rows), "new.xlsx").json()["file_id"]
    return file_id, client.post(RUNS, json={"admission_file_id": file_id})


# ---------------------------------------------------------------------------
# Enqueueing
# ---------------------------------------------------------------------------


def test_a_run_is_accepted_and_queued(client):
    _activate_blacklist(client)
    _, response = _submit(client)
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["state"] == "queued"
    assert job["run_id"] is None
    assert job["progress_total"] == 4


def test_a_run_needs_an_active_blacklist(client):
    # An upload is active at once, so "none active" means none uploaded.

    _, response = _submit(client)
    assert response.status_code == 409
    assert "No classified list is available" in response.text


def test_the_submitter_does_not_choose_the_blacklist(client):
    """The payload names only the admission file; the blacklist is implicit."""
    active = _activate_blacklist(client)
    _, response = _submit(client)
    assert response.json()["blacklist_file_id"] == active


def test_uploading_a_new_classified_file_is_what_changes_which_list_is_used(client):
    login(client, OWNER)
    upload(client, BL, blacklist_bytes(3), "v1.xlsx")
    second = upload(client, BL, blacklist_bytes(4), "v2.xlsx").json()["file_id"]
    logout(client)

    _, response = _submit(client)
    assert response.json()["blacklist_file_id"] == second


def test_the_blacklist_owner_cannot_start_a_run(client):
    _activate_blacklist(client)
    login(client, OWNER)
    assert client.post(RUNS, json={"admission_file_id": 1}).status_code == 403


def test_the_applicant_file_is_the_whole_teams(client):
    _activate_blacklist(client)
    login(client, ADMISSION)
    first = upload(client, ADM, admission_bytes(2), "first.xlsx").json()["file_id"]
    logout(client)

    # A colleague sees it, and their upload replaces it for everyone.
    login(client, ADMISSION_2)
    assert [f["file_id"] for f in client.get(ADM).json()] == [first]
    second = upload(client, ADM, admission_bytes(3), "second.xlsx").json()["file_id"]
    assert [f["file_id"] for f in client.get(ADM).json()] == [second]
    assert client.post(RUNS, json={"admission_file_id": first}).status_code == 404
    logout(client)

    login(client, ADMISSION)
    assert [f["file_id"] for f in client.get(ADM).json()] == [second]
    assert client.post(RUNS, json={"admission_file_id": second}).status_code == 202


def test_the_applicant_file_cannot_be_replaced_while_a_run_is_scoring(client):
    _activate_blacklist(client)
    file_id, response = _submit(client, rows=2)
    assert response.status_code == 202
    refused = upload(client, ADM, admission_bytes(3), "next.xlsx")
    assert refused.status_code == 409
    assert "screening is still in progress" in refused.text
    assert [f["file_id"] for f in client.get(ADM).json()] == [file_id]


def test_a_double_submit_is_refused_rather_than_scored_twice(client):
    _activate_blacklist(client)
    file_id, first = _submit(client)
    second = client.post(RUNS, json={"admission_file_id": file_id})
    assert second.status_code == 409
    assert "already started" in second.text


def test_a_bad_payload_is_rejected(client):
    _activate_blacklist(client)
    login(client, ADMISSION)
    assert client.post(RUNS, json={}).status_code == 422
    assert client.post(RUNS, json={"admission_file_id": "one"}).status_code == 422


# ---------------------------------------------------------------------------
# The worker
# ---------------------------------------------------------------------------


def test_the_worker_scores_a_job_and_records_the_run(client):
    from api import worker

    _activate_blacklist(client, rows=5)
    _, response = _submit(client, rows=4)
    job_id = response.json()["job_id"]

    assert worker.run_one() is True
    assert worker.run_one() is False  # queue drained

    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["state"] == "done", job
    assert job["error"] is None
    assert job["run_id"] is not None
    assert job["progress_done"] == job["progress_total"] == 4

    run = client.get(f"{RUNS}/{job['run_id']}").json()
    assert run["list_count"] == 5
    assert run["new_count"] == 4
    assert set(run["buckets"]) == {"strong", "medium", "low"}
    # The fixtures are built so every admission matches a blacklist row.
    assert sum(run["buckets"].values()) > 0


def test_progress_is_written_while_the_run_is_in_flight(client):
    """The engine's callback has to be visible to a separate reader."""
    from sqlalchemy.orm import Session

    from api import worker
    from api.deps import engine
    from api.models import Job

    _activate_blacklist(client, rows=2)
    _, response = _submit(client, rows=120)
    job_id = response.json()["job_id"]

    seen: list[tuple[int, int]] = []
    original = worker.pipeline.run_match

    def spy(*args, **kwargs):
        inner = kwargs["progress"]

        def watched(done, total):
            inner(done, total)
            # Read back on a *different* session, which is the only thing that
            # proves a poller would see it mid-run.
            with Session(engine()) as other:
                row = other.get(Job, job_id)
                seen.append((row.progress_done, row.progress_total))

        kwargs["progress"] = watched
        kwargs["progress_every"] = 25
        return original(*args, **kwargs)

    worker.pipeline.run_match = spy
    try:
        assert worker.run_one() is True
    finally:
        worker.pipeline.run_match = original

    assert seen, "the engine never reported progress"
    assert all(total == 120 for _, total in seen)
    assert [done for done, _ in seen] == [0, 25, 50, 75, 100, 120]


def test_a_failing_job_is_recorded_as_failed_with_a_reason(client):
    from api import worker

    _activate_blacklist(client)
    _, response = _submit(client)
    job_id = response.json()["job_id"]

    original = worker.pipeline.run_match

    def boom(*args, **kwargs):
        raise ValueError("the id column could not be detected")

    worker.pipeline.run_match = boom
    try:
        assert worker.run_one() is True
    finally:
        worker.pipeline.run_match = original

    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["state"] == "failed"
    assert "the id column could not be detected" in job["error"]
    assert job["run_id"] is None


def test_a_claimed_job_is_not_claimed_twice(client):
    from sqlalchemy.orm import Session

    from api import worker
    from api.deps import engine

    _activate_blacklist(client)
    _submit(client)

    with Session(engine()) as first, Session(engine()) as second:
        claimed = worker.claim_one(first)
        assert claimed is not None
        assert worker.claim_one(second) is None


def test_a_job_abandoned_by_a_dead_worker_is_reaped(client):
    import datetime as dt

    from sqlalchemy.orm import Session

    from api import worker
    from api.deps import engine
    from api.models import Job

    _activate_blacklist(client)
    _, response = _submit(client)
    job_id = response.json()["job_id"]

    with Session(engine()) as db:
        job = worker.claim_one(db)
        job.started_at = worker.utcnow() - dt.timedelta(hours=7)
        db.commit()
        assert worker.reap_stale(db) == 1

    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["state"] == "failed"
    assert "stopped before it finished" in job["error"]

    with Session(engine()) as db:
        # Already failed, so a second pass has nothing to do.
        assert worker.reap_stale(db) == 0
        assert db.get(Job, job_id).state == "failed"


# ---------------------------------------------------------------------------
# Visibility
# ---------------------------------------------------------------------------


def test_the_admission_team_shares_every_completed_run(client):
    """One shared review queue means one shared list of runs."""
    from api import worker

    _activate_blacklist(client)
    _, response = _submit(client, rows=3)
    job_id = response.json()["job_id"]
    worker.run_one()
    mine = client.get(RUNS).json()
    assert len(mine) == 1
    logout(client)

    login(client, ADMISSION_2)
    assert [r["run_id"] for r in client.get(RUNS).json()] == [mine[0]["run_id"]]
    assert client.get(f"{RUNS}/{mine[0]['run_id']}").status_code == 200
    # So are the jobs: a colleague's job is what holds up the next upload.
    assert client.get(f"/api/jobs/{job_id}").status_code == 200
    assert [j["job_id"] for j in client.get("/api/jobs").json()] == [job_id]


def test_the_blacklist_owner_sees_every_run(client):
    from api import worker

    _activate_blacklist(client)
    _submit(client, rows=3)
    worker.run_one()
    logout(client)

    login(client, OWNER)
    runs = client.get(RUNS).json()
    assert len(runs) == 1
    assert client.get(f"{RUNS}/{runs[0]['run_id']}").status_code == 200
    assert client.get("/api/jobs").status_code == 200


def test_runs_need_a_session(client):
    assert client.post(RUNS, json={"admission_file_id": 1}).status_code == 401
    assert client.get(RUNS).status_code == 401
    assert client.get("/api/jobs/1").status_code == 401
    assert client.get(f"{RUNS}/1/export").status_code == 401


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def test_the_review_workbook_can_be_downloaded(client):
    import io

    from openpyxl import load_workbook

    from api import worker

    _activate_blacklist(client, rows=5)
    _, response = _submit(client, rows=4)
    worker.run_one()
    run_id = client.get(f"/api/jobs/{response.json()['job_id']}").json()["run_id"]

    export = client.get(f"{RUNS}/{run_id}/export")
    assert export.status_code == 200, export.text
    book = load_workbook(io.BytesIO(export.content), read_only=True)
    assert "Legend" in book.sheetnames
    assert {"Strong", "Medium", "Low"} <= set(book.sheetnames)
    book.close()


def _sheet(content: bytes, name: str):
    import io

    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(content), read_only=True)
    try:
        sheet = book[name]
        return [list(row) for row in sheet.iter_rows(values_only=True)]
    finally:
        book.close()


def _decide(client, run_id: int, verdicts: dict[str, str]) -> None:
    """Record outcomes the way import-decisions writes them.

    The web's decision endpoint is tested in test_api_review.py; the exports
    read the same tables whichever way an outcome arrived.
    """
    from api.config import settings
    from api.engine_db import engine_target
    from namematch import db as engine

    conn = engine.connect(engine_target(settings().db_url))
    try:
        keys = [
            r["pair_key"]
            for r in engine.review_rows(conn, run_id)
        ]
        for index, verdict in enumerate(verdicts.values()):
            engine.upsert_decision(
                conn, keys[index], verdict, f"Reviewer {index}", f"note {index}", run_id
            )
        # upsert_decision leaves the commit to its caller, the way
        # import_decisions does it.
        conn.commit()
    finally:
        conn.close()


def _completed_run(client) -> int:
    from api import worker

    _activate_blacklist(client, rows=5)
    _, response = _submit(client, rows=4)
    worker.run_one()
    return client.get(f"/api/jobs/{response.json()['job_id']}").json()["run_id"]


def test_the_pending_export_omits_what_has_been_decided(client):
    run_id = _completed_run(client)
    before = len(_sheet(client.get(f"{RUNS}/{run_id}/export").content, "Strong")) + len(
        _sheet(client.get(f"{RUNS}/{run_id}/export").content, "Medium")
    )

    _decide(client, run_id, {"a": "match"})
    after = len(_sheet(client.get(f"{RUNS}/{run_id}/export").content, "Strong")) + len(
        _sheet(client.get(f"{RUNS}/{run_id}/export").content, "Medium")
    )
    # One pair left the worklist, which is the whole point of that file -- and
    # the reason it is the wrong one to download as a result.
    assert after == before - 1


def test_include_decided_puts_them_back(client):
    run_id = _completed_run(client)
    _decide(client, run_id, {"a": "match"})

    plain = client.get(f"{RUNS}/{run_id}/export")
    widened = client.get(f"{RUNS}/{run_id}/export?include_decided=true")
    assert plain.status_code == widened.status_code == 200
    rows = lambda body: sum(  # noqa: E731
        len(_sheet(body, name)) for name in ("Strong", "Medium", "Low")
    )
    assert rows(widened.content) == rows(plain.content) + 1


def test_the_reviewed_export_contains_the_outcome_and_who_recorded_it(client):
    run_id = _completed_run(client)
    _decide(client, run_id, {"a": "match", "b": "not_match", "c": "unsure"})

    response = client.get(f"{RUNS}/{run_id}/reviewed")
    assert response.status_code == 200, response.text
    rows = _sheet(response.content, "Outcomes")
    header, *body = rows
    assert header[:4] == ["verdict", "reviewer", "decided_at", "notes"]
    assert len(body) == 3
    assert sorted(r[0] for r in body) == ["match", "not_match", "unsure"]
    # Reviewer and timestamp travel with the outcome.
    assert all(r[1] and r[2] for r in body)

    about = dict((r[0], r[1]) for r in _sheet(response.content, "About") if r[0])
    assert about["Rows"] == "3"
    # Nothing has been changed yet, so there is no History sheet to point at.
    assert about["Superseded outcomes"].startswith("None yet")


def test_the_reviewed_export_keeps_a_changed_outcome_on_a_history_sheet(client):
    run_id = _completed_run(client)
    _decide(client, run_id, {"a": "unsure"})
    _decide(client, run_id, {"a": "match"})

    response = client.get(f"{RUNS}/{run_id}/reviewed")
    header, *body = _sheet(response.content, "Outcomes")
    # Still one row per pair: the current outcome.
    assert [r[0] for r in body] == ["match"]
    _, *history = _sheet(response.content, "History")
    assert [r[0] for r in history] == ["unsure"]


def test_the_confirmed_export_is_matches_only(client):
    run_id = _completed_run(client)
    _decide(client, run_id, {"a": "match", "b": "not_match", "c": "unsure"})

    rows = _sheet(client.get(f"{RUNS}/{run_id}/confirmed").content, "Outcomes")
    header, *body = rows
    assert header[0] == "verdict"
    assert [r[0] for r in body] == ["match"]


def test_the_outcome_exports_are_empty_but_valid_before_any_review(client):
    run_id = _completed_run(client)
    for kind in ("reviewed", "confirmed"):
        response = client.get(f"{RUNS}/{run_id}/{kind}")
        assert response.status_code == 200, kind
        rows = _sheet(response.content, "Outcomes")
        assert rows[0][0] == "verdict"
        assert len(rows) == 1, f"{kind} should have headers only"


def test_the_outcome_exports_are_not_worklists(client):
    """No dropdown and no tinted input cells -- this is a record, not a form."""
    import io

    from openpyxl import load_workbook

    run_id = _completed_run(client)
    _decide(client, run_id, {"a": "match"})

    book = load_workbook(io.BytesIO(client.get(f"{RUNS}/{run_id}/reviewed").content))
    try:
        sheet = book["Outcomes"]
        assert len(sheet.data_validations.dataValidation) == 0
    finally:
        book.close()

    # Whereas the worklist does carry one, so reviewers get the dropdown.
    book = load_workbook(io.BytesIO(client.get(f"{RUNS}/{run_id}/export").content))
    try:
        assert len(book["Strong"].data_validations.dataValidation) >= 1
    finally:
        book.close()


def test_the_outcome_exports_are_shared_across_the_team(client):
    run_id = _completed_run(client)
    logout(client)
    login(client, ADMISSION_2)
    for kind in ("export", "reviewed", "confirmed"):
        assert client.get(f"{RUNS}/{run_id}/{kind}").status_code == 200, kind
        # A run that never completed through the API is not reachable.
        assert client.get(f"{RUNS}/{run_id + 1}/{kind}").status_code == 404, kind


def test_the_outcome_exports_are_audited(client):
    run_id = _completed_run(client)
    client.get(f"{RUNS}/{run_id}/reviewed")
    client.get(f"{RUNS}/{run_id}/confirmed")
    actions = [action for action, _ in audit_actions(client)]
    assert "run.export_reviewed" in actions
    assert "run.export_confirmed" in actions


def test_the_run_and_the_export_are_audited(client):
    from api import worker

    _activate_blacklist(client)
    _, response = _submit(client)
    worker.run_one()
    run_id = client.get(f"/api/jobs/{response.json()['job_id']}").json()["run_id"]
    client.get(f"{RUNS}/{run_id}/export")

    actions = [action for action, _ in audit_actions(client)]
    assert "run.start" in actions
    assert "run.export" in actions


def test_a_missing_active_blacklist_is_audited_as_an_error(client):
    _submit(client)
    assert ("run.start", "error") in audit_actions(client)


# ---------------------------------------------------------------------------
# Deleting files that runs use
# ---------------------------------------------------------------------------


def test_a_file_still_being_scored_cannot_be_deleted(client):
    _activate_blacklist(client)
    file_id, _ = _submit(client)

    response = client.delete(f"{ADM}/{file_id}")
    assert response.status_code == 409
    assert "screening is still in progress" in response.text
    assert ("admission.delete", "error") in audit_actions(client)


def test_a_file_whose_run_has_finished_can_be_deleted(client):
    from api import worker

    _activate_blacklist(client)
    file_id, response = _submit(client)
    worker.run_one()
    run_id = client.get(f"/api/jobs/{response.json()['job_id']}").json()["run_id"]

    assert client.delete(f"{ADM}/{file_id}").status_code == 204
    # The run it fed is untouched.
    assert client.get(f"{RUNS}/{run_id}").status_code == 200
