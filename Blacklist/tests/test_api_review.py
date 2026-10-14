"""The review queue: listing flagged pairs, showing one, recording outcomes."""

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
from test_api_runs import ADM, RUNS, _activate_blacklist, _completed_run

QUEUE = "/api/review/queue"
PAIRS = "/api/review/pairs"
BUCKET_ORDER = {"strong": 0, "medium": 1, "low": 2}


def _queue(client, run_id: int | None = None) -> dict:
    response = client.get(QUEUE if run_id is None else f"{QUEUE}?run_id={run_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _decide(client, key: str, verdict: str, notes: str | None = None):
    return client.put(f"{PAIRS}/{key}/decision", json={"verdict": verdict, "notes": notes})


def _second_run(client) -> int:
    """Another member's run over the same admissions plus one more.

    One more, because an identical file is de-duplicated on upload.
    """
    from api import worker

    logout(client)
    login(client, ADMISSION_2)
    file_id = upload(client, ADM, admission_bytes(5), "again.xlsx").json()["file_id"]
    job = client.post(RUNS, json={"admission_file_id": file_id}).json()
    worker.run_one()
    return client.get(f"/api/jobs/{job['job_id']}").json()["run_id"]


# ---------------------------------------------------------------------------
# Queue
# ---------------------------------------------------------------------------


def test_the_queue_lists_flagged_pairs_in_review_order(client):
    run_id = _completed_run(client)
    queue = _queue(client)

    assert queue["run_id"] is None
    assert queue["total"] == len(queue["pairs"]) > 0
    assert queue["decided"] == 0
    pairs = queue["pairs"]
    assert [p["queue_position"] for p in pairs] == list(range(1, len(pairs) + 1))
    assert {p["run_id"] for p in pairs} == {run_id}
    order = [(BUCKET_ORDER[p["bucket"]], -p["total"]) for p in pairs]
    assert order == sorted(order)
    first = pairs[0]
    assert set(first) == {
        "pair_key", "queue_position", "run_id", "bucket", "total",
        "admission_name", "blacklist_name", "verdict",
    }
    assert first["admission_name"] and first["blacklist_name"]
    assert queue["resume_position"] == 1


def test_a_run_filter_echoes_the_run_and_keeps_the_numbers(client):
    run_id = _completed_run(client)
    assert _queue(client, run_id) == {**_queue(client), "run_id": run_id}


def test_a_later_run_appends_and_repeats_are_listed_once(client):
    first = _completed_run(client)
    first_pairs = _queue(client, first)["pairs"]
    second = _second_run(client)

    # The second run's own view continues the numbering rather than restarting.
    second_pairs = _queue(client, second)["pairs"]
    assert second_pairs[0]["queue_position"] == len(first_pairs) + 1

    # Repeated pairs are shown once, at their first place; only what is new
    # in the second run is added, after a gap where the repeats were.
    combined = _queue(client)["pairs"]
    assert combined[: len(first_pairs)] == first_pairs
    added = combined[len(first_pairs):]
    assert added and all(p["run_id"] == second for p in added)
    first_keys = {p["pair_key"] for p in first_pairs}
    assert not first_keys & {p["pair_key"] for p in added}
    keys = [p["pair_key"] for p in combined]
    assert len(keys) == len(set(keys))


def test_resume_lands_on_the_first_outstanding_pair(client):
    _completed_run(client)
    pairs = _queue(client)["pairs"]
    assert _decide(client, pairs[0]["pair_key"], "match").status_code == 200
    queue = _queue(client)
    assert queue["decided"] == 1
    assert queue["resume_position"] == pairs[1]["queue_position"] if len(pairs) > 1 else 1

    for pair in pairs:
        _decide(client, pair["pair_key"], "not_match")
    queue = _queue(client)
    assert queue["decided"] == queue["total"]
    # Everything decided: the last pair, not an empty screen.
    assert queue["resume_position"] == pairs[-1]["queue_position"]


# ---------------------------------------------------------------------------
# One pair
# ---------------------------------------------------------------------------


def test_a_pair_shows_both_records_field_by_field(client):
    _completed_run(client)
    summary = _queue(client)["pairs"][0]
    response = client.get(f"{PAIRS}/{summary['pair_key']}")
    assert response.status_code == 200, response.text
    pair = response.json()

    for name in summary:
        assert pair[name] == summary[name], name
    assert [f["field"] for f in pair["fields"]] == ["name", "father", "mother", "dob", "mobile"]
    # The fixture fills both sides of every field except mother, which neither
    # side has: compared fields carry a score, the rest do not.
    by_field = {f["field"]: f for f in pair["fields"]}
    assert by_field["mother"]["score"] is None
    assert by_field["mother"]["admission"] is None and by_field["mother"]["blacklist"] is None
    assert all(by_field[f]["score"] is not None for f in ("name", "father", "dob", "mobile"))
    assert all(f["weight"] for f in pair["fields"])
    assert abs(sum(f["score"] or 0 for f in pair["fields"]) - pair["total"]) < 0.05
    assert {f["field"] for f in pair["fields"] if f["tier"]} <= {"dob", "mobile"}
    assert isinstance(pair["contradictions"], list) and isinstance(pair["flags"], list)
    assert pair["admission_row"] and pair["blacklist_row"]
    assert pair["decision"] is None and pair["history"] == []


def test_an_unknown_pair_is_a_404_and_audited(client):
    _completed_run(client)
    assert client.get(f"{PAIRS}/{'0' * 40}").status_code == 404
    assert client.get(f"{PAIRS}/not-a-key").status_code == 404
    assert _decide(client, "0" * 40, "match").status_code == 404
    assert audit_actions(client).count(("review.pair_view", "denied")) == 2
    assert ("review.decide", "denied") in audit_actions(client)


def test_a_run_filter_opens_that_runs_copy_of_a_pair(client):
    _completed_run(client)
    second = _second_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]

    assert client.get(f"{PAIRS}/{key}").json()["run_id"] != second
    assert client.get(f"{PAIRS}/{key}?run_id={second}").json()["run_id"] == second


# ---------------------------------------------------------------------------
# Outcomes
# ---------------------------------------------------------------------------


def test_recording_an_outcome(client):
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]

    response = _decide(client, key, "match", "  same mobile and DOB  ")
    assert response.status_code == 200, response.text
    decision = response.json()
    assert decision["verdict"] == "match"
    assert decision["reviewer"] == ADMISSION["X-Dev-Email"]
    assert decision["reviewer_email"] == ADMISSION["X-Dev-Email"]
    assert decision["decided_at"]
    assert decision["notes"] == "same mobile and DOB"

    assert _queue(client)["pairs"][0]["verdict"] == "match"
    assert client.get(f"{PAIRS}/{key}").json()["decision"] == decision


def test_a_changed_outcome_keeps_the_one_it_replaced(client):
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    _decide(client, key, "unsure")
    _decide(client, key, "not_match", "different father")

    pair = client.get(f"{PAIRS}/{key}").json()
    assert pair["verdict"] == "not_match"
    assert pair["decision"]["notes"] == "different father"
    assert [d["verdict"] for d in pair["history"]] == ["unsure"]
    # Changing an outcome is not a second decided pair.
    assert _queue(client)["decided"] == 1


def test_repeating_the_current_outcome_records_nothing_new(client):
    """What a retried request after a lost response looks like."""
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    first = _decide(client, key, "match", "note").json()
    again = _decide(client, key, "match", "note").json()
    assert again == first
    assert client.get(f"{PAIRS}/{key}").json()["history"] == []


def test_an_empty_note_is_no_note(client):
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    assert _decide(client, key, "match", "   ").json()["notes"] is None


def test_a_bad_outcome_is_rejected_and_audited(client):
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    assert _decide(client, key, "maybe").status_code == 422
    assert client.put(f"{PAIRS}/{key}/decision", json={"verdict": "match", "notes": 5}).status_code == 422
    assert _decide(client, key, "match", "x" * 2001).status_code == 422
    assert ("review.decide", "error") in audit_actions(client)
    assert _queue(client)["decided"] == 0


def test_an_outcome_is_shared_by_the_team(client):
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    _decide(client, key, "match")
    logout(client)

    login(client, ADMISSION_2)
    queue = _queue(client)
    assert queue["pairs"][0]["verdict"] == "match"
    _decide(client, key, "not_match")
    history = client.get(f"{PAIRS}/{key}").json()["history"]
    assert history[0]["reviewer_email"] == ADMISSION["X-Dev-Email"]


def test_a_web_outcome_appears_in_the_reviewed_export(client):
    run_id = _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    _decide(client, key, "match")
    _decide(client, key, "not_match")

    import io

    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(client.get(f"{RUNS}/{run_id}/reviewed").content), read_only=True)
    try:
        outcomes = [list(r) for r in book["Outcomes"].iter_rows(values_only=True)][1:]
        history = [list(r) for r in book["History"].iter_rows(values_only=True)][1:]
    finally:
        book.close()
    assert [r[0] for r in outcomes] == ["not_match"]
    assert [r[0] for r in history] == ["match"]


def _outcome_sheet(response, name: str = "Outcomes") -> list[list]:
    import io

    from openpyxl import load_workbook

    assert response.status_code == 200, response.text
    book = load_workbook(io.BytesIO(response.content), read_only=True)
    try:
        return [list(r) for r in book[name].iter_rows(values_only=True)]
    finally:
        book.close()


def test_the_all_runs_outcome_files_list_each_pair_once(client):
    first = _completed_run(client)
    second = _second_run(client)
    pairs = _queue(client)["pairs"]
    repeated = pairs[0]["pair_key"]
    only_second = next(p["pair_key"] for p in pairs if p["run_id"] == second)
    _decide(client, repeated, "match")
    _decide(client, only_second, "not_match")

    header, *body = _outcome_sheet(client.get("/api/outcomes/reviewed"))
    keys = [r[header.index("pair_key")] for r in body]
    assert sorted(keys) == sorted([repeated, only_second])
    # Each pair from the run the queue lists it under.
    run_of = {r[header.index("pair_key")]: r[header.index("run_id")] for r in body}
    assert run_of == {repeated: first, only_second: second}

    header, *body = _outcome_sheet(client.get("/api/outcomes/confirmed"))
    assert [r[header.index("pair_key")] for r in body] == [repeated]

    about = dict((r[0], r[1]) for r in _outcome_sheet(client.get("/api/outcomes/reviewed"), "About") if r[0])
    assert about["Run"] == f"all ({first}, {second})"


def test_the_all_runs_outcome_files_are_audited_and_open_to_both_roles(client):
    _completed_run(client)
    assert client.get("/api/outcomes/reviewed").status_code == 200
    logout(client)
    login(client, OWNER)
    assert client.get("/api/outcomes/confirmed").status_code == 200
    actions = [action for action, _ in audit_actions(client)]
    assert "run.export_reviewed" in actions and "run.export_confirmed" in actions
    logout(client)
    assert client.get("/api/outcomes/reviewed").status_code == 401


# ---------------------------------------------------------------------------
# Who may
# ---------------------------------------------------------------------------


def test_the_blacklist_owner_cannot_review(client):
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    logout(client)

    login(client, OWNER)
    assert client.get(QUEUE).status_code == 403
    assert client.get(f"{PAIRS}/{key}").status_code == 403
    assert _decide(client, key, "match").status_code == 403
    assert audit_actions(client).count(("access.denied", "denied")) == 3


def test_review_needs_a_session(client):
    assert client.get(QUEUE).status_code == 401
    assert client.get(f"{PAIRS}/{'0' * 40}").status_code == 401
    assert _decide(client, "0" * 40, "match").status_code == 401


def test_an_unknown_run_filter_is_a_404(client):
    _completed_run(client)
    assert client.get(f"{QUEUE}?run_id=999").status_code == 404


def test_an_empty_queue_before_any_run(client):
    _activate_blacklist(client)
    login(client, ADMISSION)
    assert _queue(client) == {
        "run_id": None, "total": 0, "decided": 0, "resume_position": 1, "pairs": [],
    }


def test_reading_and_deciding_are_audited(client):
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    client.get(f"{PAIRS}/{key}")
    _decide(client, key, "match")
    actions = audit_actions(client)
    for action in ("review.queue", "review.pair_view", "review.decide"):
        assert (action, "ok") in actions, action


# ---------------------------------------------------------------------------
# The engine side of history
# ---------------------------------------------------------------------------


def test_decisions_from_before_history_are_backfilled_once(tmp_path):
    import sqlite3

    from namematch import db as engine

    path = tmp_path / "old.db"
    # An old-style database: decisions, no decision_history.
    old = sqlite3.connect(path)
    old.executescript(
        """CREATE TABLE decisions (
               decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
               pair_key TEXT NOT NULL UNIQUE, verdict TEXT NOT NULL,
               reviewer TEXT, decided_at TEXT, notes TEXT, run_id INTEGER);
           INSERT INTO decisions (pair_key, verdict, reviewer, decided_at)
               VALUES ('k', 'match', 'Someone', '2026-01-01T10:00:00');"""
    )
    old.commit()
    old.close()

    for _ in range(2):
        conn = engine.connect(path)
        rows = engine.decision_history(conn, "k")
        conn.close()
    assert [(r["verdict"], r["source"]) for r in rows] == [("match", "backfill")]


def test_an_imported_outcome_is_recorded_in_history(tmp_path):
    from namematch import db as engine

    conn = engine.connect(tmp_path / "e.db")
    engine.upsert_decision(conn, "k", "unsure", "Reviewer", None, None)
    engine.upsert_decision(conn, "k", "match", "Reviewer", None, None)
    # The same workbook imported again is not a third outcome.
    engine.upsert_decision(conn, "k", "match", "Reviewer", None, None)
    conn.commit()
    history = engine.decision_history(conn, "k")
    conn.close()
    assert [(r["verdict"], r["source"]) for r in history] == [
        ("match", "import"),
        ("unsure", "import"),
    ]
