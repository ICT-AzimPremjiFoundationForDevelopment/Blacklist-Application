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
    assert "arrived after this warning" in response.json()["detail"]
    assert _queue(client)["pairs"]


def test_a_new_cycle_waits_for_an_open_scoring_job(client):
    _completed_run(client)
    file_id = upload(client, ADM, admission_bytes(5), "more.xlsx").json()["file_id"]
    assert client.post(RUNS, json={"admission_file_id": file_id}).status_code == 202

    response = _start(client)
    assert response.status_code == 409
    assert "screening is still in progress" in response.json()["detail"]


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


def test_a_new_cycle_starts_with_an_empty_job_list(client):
    _completed_run(client)
    assert len(client.get("/api/jobs").json()) == 1
    _start(client)
    assert client.get("/api/jobs").json() == []

    run_id = _rerun(client)
    jobs = client.get("/api/jobs").json()
    assert [j["run_id"] for j in jobs] == [run_id]


def test_screening_the_same_list_in_a_new_round_starts_with_no_decisions(client):
    """Starting a new round and screening the previous applicant list again
    -- the same file, or the same data uploaded again -- shows every match
    undecided: no current decision, no history, and no results yet."""
    from api import worker

    from conftest import admission_bytes, upload
    from test_api_runs import ADM, RUNS

    _completed_run(client)
    for pair in _queue(client)["pairs"]:
        _decide(client, pair["pair_key"], "match", None)
    assert _queue(client)["decided"] > 0
    assert _start(client).status_code == 201

    for reupload in (False, True):
        if reupload:
            assert upload(client, ADM, admission_bytes(3), "same.xlsx").status_code == 201
        file_id = client.get(ADM).json()[0]["file_id"]
        assert client.post(RUNS, json={"admission_file_id": file_id}).status_code == 202
        worker.run_one()

        queue = _queue(client)
        assert queue["pairs"] and queue["decided"] == 0
        assert all(p["verdict"] is None for p in queue["pairs"])
        for pair in queue["pairs"]:
            detail = client.get(f"/api/review/pairs/{pair['pair_key']}").json()
            assert detail["decision"] is None
            assert detail["history"] == []
            assert detail["previous"] is None
            assert detail["classified_change"] is None
        assert queue["classified_lost"] == []
        assert client.get("/api/review/results").status_code == 404


# ---------------------------------------------------------------------------
# The command line: python -m api.cycle (the web control is hidden)
# ---------------------------------------------------------------------------


def _cli(*argv: str) -> int:
    from api import cycle

    return cycle.main(list(argv))


def test_the_command_shows_the_current_round_without_changing_it(client, capsys):
    run_id = _completed_run(client)
    assert _cli("status") == 0
    out = capsys.readouterr().out
    assert f"run ids {run_id}" in out
    assert client.get(CYCLE).json()["run_ids"] == [run_id]


def test_the_command_starts_a_new_round_like_the_app(client):
    _completed_run(client)
    pairs = _queue(client)["pairs"]
    _decide(client, pairs[0]["pair_key"], "not_match")

    assert _cli("start", "--reason", "2027 admissions", "--email", "it@example.org",
                "--by", "IT Desk", "--yes") == 0

    summary = client.get(CYCLE).json()
    assert summary["run_ids"] == []
    assert summary["cycle"]["started_by"] == "IT Desk"
    assert summary["cycle"]["reason"] == "2027 admissions"
    assert _queue(client)["pairs"] == []
    assert ("cycle.start", "ok") in audit_actions(client)
    assert _cli("status") == 0  # a round with a start time and reason prints too


def test_the_command_asks_before_archiving(client, monkeypatch):
    run_id = _completed_run(client)
    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    assert _cli("start", "--reason", "x", "--email", "it@example.org") == 1
    assert client.get(CYCLE).json()["run_ids"] == [run_id]

    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    assert _cli("start", "--reason", "x", "--email", "it@example.org") == 0
    assert client.get(CYCLE).json()["run_ids"] == []


def test_the_command_needs_a_reason(client):
    _completed_run(client)
    assert _cli("start", "--reason", "  ", "--email", "it@example.org", "--yes") == 2
    assert client.get(CYCLE).json()["cycle"] is None


def test_the_command_refuses_when_there_is_nothing_to_archive(client, capsys):
    assert _cli("start", "--reason", "x", "--email", "it@example.org", "--yes") == 1
    assert "nothing to archive" in capsys.readouterr().err


def test_the_command_waits_for_an_open_screening(client):
    from api.deps import engine
    from api.models import Job, JobState
    from sqlalchemy import update
    from sqlalchemy.orm import Session

    _completed_run(client)
    file_id = upload(client, ADM, admission_bytes(4), "again.xlsx").json()["file_id"]
    client.post(RUNS, json={"admission_file_id": file_id})  # queued, not run
    assert _cli("start", "--reason", "x", "--email", "it@example.org", "--yes") == 1
    with Session(engine()) as db:
        db.execute(update(Job).values(state=JobState.FAILED.value))
        db.commit()
    assert _cli("start", "--reason", "x", "--email", "it@example.org", "--yes") == 0
