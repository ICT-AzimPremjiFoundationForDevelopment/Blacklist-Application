"""Starting a new review cycle: the Admission Team's clean slate."""

from __future__ import annotations

from conftest import (
    ADMISSION,
    ADMISSION_2,
    OWNER,
    admission_bytes,
    audit_actions,
    login,
    logout,
    upload,
)
from test_api_review import PAIRS, _decide, _queue
from test_api_runs import ADM, RUNS, _completed_run

CYCLE = "/api/review/cycle"


def _rerun(client, rows: int = 4) -> int:
    """Score the same applicant file again, as the Admission Team."""
    from api import worker

    file_id = upload(client, ADM, admission_bytes(rows), "again.xlsx").json()["file_id"]
    job = client.post(RUNS, json={"admission_file_id": file_id}).json()
    worker.run_one()
    return client.get(f"/api/jobs/{job['job_id']}").json()["run_id"]


def _start(client, reason: str = "New admission round", run_ids=None):
    if run_ids is None:
        run_ids = client.get(CYCLE).json()["run_ids"]
    return client.post(CYCLE, json={"reason": reason, "run_ids": run_ids})


def test_the_warning_counts_what_would_be_archived(client):
    run_id = _completed_run(client)
    pairs = _queue(client)["pairs"]
    _decide(client, pairs[0]["pair_key"], "match")

    summary = client.get(CYCLE).json()
    assert summary["cycle"] is None
    assert summary["run_ids"] == [run_id]
    assert summary["matches_decided"] == 1
    assert summary["matches_open"] == len(pairs) - 1
    assert summary["applicants"] == (
        summary["applicants_reviewed"]
        + summary["applicants_open"]
        + summary["applicants_unmatched"]
    )
    assert summary["reviewers"] == ["admissions@example.org"]
    assert summary["open_jobs"] == 0


def test_a_new_cycle_empties_the_queue_runs_and_results(client):
    run_id = _completed_run(client)
    for pair in _queue(client)["pairs"]:
        _decide(client, pair["pair_key"], "not_match")
    assert client.get("/api/review/results").status_code == 200

    response = _start(client)
    assert response.status_code == 201, response.text
    after = response.json()
    assert after["cycle"]["reason"] == "New admission round"
    assert after["run_ids"] == []
    assert after["applicants"] == 0

    queue = _queue(client)
    assert queue["pairs"] == [] and queue["unmatched"] == []
    assert client.get("/api/runs").json() == []
    assert client.get(f"/api/runs/{run_id}").status_code == 404
    assert client.get("/api/review/results").status_code == 404


def test_the_next_upload_is_scored_afresh_with_no_earlier_outcome(client):
    first = _completed_run(client)
    pairs = _queue(client)["pairs"]
    key = pairs[0]["pair_key"]
    _decide(client, key, "match", "seen before")
    assert _start(client).status_code == 201

    second = _rerun(client)
    run = client.get(f"/api/runs/{second}").json()
    # Not carried over from the archived run: everyone is scored again.
    assert run["scored_count"] == run["new_count"]
    assert run["decided"] == 0

    queue = _queue(client)
    assert {p["run_id"] for p in queue["pairs"]} == {second} != {first}
    assert queue["decided"] == 0
    # The same pair comes back, with neither its outcome nor its history.
    again = next(p for p in queue["pairs"] if p["pair_key"] == key)
    assert again["verdict"] is None
    detail = client.get(f"{PAIRS}/{key}").json()
    assert detail["decision"] is None
    assert detail["history"] == []


def test_the_same_outcome_by_the_same_reviewer_is_recorded_again(client):
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    _decide(client, key, "match")
    _start(client)
    _rerun(client)

    # Identical to the archived outcome, but not "the current outcome", so it
    # must be written -- otherwise the pair would stay undecided.
    response = _decide(client, key, "match")
    assert response.status_code == 200
    assert _queue(client)["decided"] == 1
    detail = client.get(f"{PAIRS}/{key}").json()
    assert detail["decision"]["verdict"] == "match"
    assert detail["history"] == []


def test_archived_outcomes_are_kept_in_history(client):
    from api.deps import engine as api_engine
    from namematch import db as engine

    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    _decide(client, key, "match", "archived")
    _start(client)

    with api_engine().connect() as conn:
        history = engine.decision_history(conn, key)
    assert [(h["verdict"], h["notes"]) for h in history] == [("match", "archived")]


def test_a_colleague_starts_over_for_the_whole_team(client):
    _completed_run(client)
    logout(client)
    login(client, ADMISSION_2)
    assert _start(client).status_code == 201
    logout(client)
    login(client, ADMISSION)
    assert _queue(client)["pairs"] == []


def test_a_reason_is_required(client):
    _completed_run(client)
    for reason in ("", "   ", None, "x" * 501):
        response = _start(client, reason=reason)
        assert response.status_code == 422, reason
    assert _queue(client)["pairs"]


def test_runs_not_in_the_warning_are_not_archived_unseen(client):
    _completed_run(client)
    seen = client.get(CYCLE).json()["run_ids"]
    _rerun(client)

    response = _start(client, run_ids=seen)
    assert response.status_code == 409
    assert "changed" in response.json()["detail"]
    assert _queue(client)["pairs"]


def test_a_new_cycle_waits_for_an_open_scoring_job(client):
    _completed_run(client)
    file_id = upload(client, ADM, admission_bytes(5), "more.xlsx").json()["file_id"]
    assert client.post(RUNS, json={"admission_file_id": file_id}).status_code == 202

    response = _start(client)
    assert response.status_code == 409
    assert "queued or running" in response.json()["detail"]


def test_nothing_to_archive_is_refused(client):
    login(client, ADMISSION)
    response = _start(client, run_ids=[])
    assert response.status_code == 409


def test_a_second_cycle_archives_only_the_first_cycles_successor(client):
    _completed_run(client)
    _start(client, reason="round 2")
    second = _rerun(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    _decide(client, key, "not_match")

    summary = client.get(CYCLE).json()
    assert summary["cycle"]["reason"] == "round 2"
    assert summary["run_ids"] == [second]
    assert summary["matches_decided"] == 1

    _start(client, reason="round 3")
    assert _queue(client)["pairs"] == []
    assert client.get(CYCLE).json()["cycle"]["reason"] == "round 3"


def test_starting_a_cycle_is_audited(client):
    _completed_run(client)
    _start(client, reason="")
    _start(client)
    actions = [a for a in audit_actions(client) if a[0] == "cycle.start"]
    assert actions == [("cycle.start", "error"), ("cycle.start", "ok")]


def test_the_blacklist_owner_cannot_start_a_cycle(client):
    _completed_run(client)
    logout(client)
    login(client, OWNER)
    assert client.get(CYCLE).status_code == 403
    assert client.post(CYCLE, json={"reason": "x", "run_ids": []}).status_code == 403
