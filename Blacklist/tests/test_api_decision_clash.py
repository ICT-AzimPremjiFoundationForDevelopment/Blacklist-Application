"""Two reviewers deciding the same match: the second is told, not silently
allowed to replace the first.

The screen sends back the decision_version it showed. If someone recorded a
decision since, the save is refused with 409 and what is on record now, and
the reviewer chooses: keep theirs, or replace it on purpose.
"""

from __future__ import annotations

import json

from conftest import ADMISSION, ADMISSION_2, audit_actions, login, logout
from test_api_review import DEFAULT_NOTE, PAIRS, _queue
from test_api_runs import _completed_run

CYCLE = "/api/review/cycle"


def _detail(client, key: str) -> dict:
    response = client.get(f"{PAIRS}/{key}")
    assert response.status_code == 200, response.text
    return response.json()


def _save(client, key: str, verdict: str, expected, notes=None):
    if notes is None:
        notes = DEFAULT_NOTE.get(verdict)
    body = {"verdict": verdict, "notes": notes}
    if expected is not ...:
        body["expected_version"] = expected
    return client.put(f"{PAIRS}/{key}/decision", json=body)


def _as(client, who: dict):
    logout(client)
    login(client, who)


def _first_key(client) -> str:
    _completed_run(client)
    return _queue(client)["pairs"][0]["pair_key"]


def _audit_details(action: str) -> list[dict]:
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from api.deps import engine
    from api.models import AuditLog

    with Session(engine()) as db:
        rows = db.scalars(
            select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.audit_id)
        ).all()
        return [
            {"outcome": r.outcome, "actor": r.actor_email, **json.loads(r.detail_json or "{}")}
            for r in rows
        ]


def test_an_undecided_match_is_version_0_and_a_decision_moves_it(client):
    key = _first_key(client)
    assert _detail(client, key)["decision_version"] == 0
    assert _save(client, key, "match", 0).status_code == 200
    first = _detail(client, key)["decision_version"]
    assert first > 0
    assert _save(client, key, "not_match", first).status_code == 200
    assert _detail(client, key)["decision_version"] > first


def test_a_colleague_deciding_first_is_not_silently_replaced(client):
    key = _first_key(client)
    seen_by_b = _detail(client, key)["decision_version"]  # both open it: undecided

    assert _save(client, key, "match", 0).status_code == 200  # A: Fail

    _as(client, ADMISSION_2)
    response = _save(client, key, "not_match", seen_by_b)  # B: Pass, on a stale screen
    assert response.status_code == 409
    body = response.json()["detail"]
    assert body["code"] == "decision_changed"
    assert body["current"]["verdict"] == "match"
    assert body["current"]["reviewer_email"] == "admissions@example.org"
    assert body["current_version"] == _detail(client, key)["decision_version"]

    # A's Fail stands, and B's attempt left no trace in the decision history.
    detail = _detail(client, key)
    assert detail["decision"]["verdict"] == "match"
    assert detail["history"] == []


def test_replacing_a_colleague_on_purpose_works_and_is_audited(client):
    key = _first_key(client)
    assert _save(client, key, "match", 0).status_code == 200

    _as(client, ADMISSION_2)
    current = _save(client, key, "not_match", 0).json()["detail"]["current_version"]
    response = _save(client, key, "not_match", current, notes="Different father and DOB")
    assert response.status_code == 200, response.text

    detail = _detail(client, key)
    assert detail["decision"]["verdict"] == "not_match"
    assert detail["decision"]["reviewer_email"] == "colleague@example.org"
    assert [h["verdict"] for h in detail["history"]] == ["match"]

    decided = [d for d in _audit_details("review.decide") if d["outcome"] == "ok"]
    assert decided[-1]["replaced_reviewer"] == "admissions@example.org"
    assert decided[-1]["replaced_verdict"] == "match"
    assert decided[-1]["previous"] == "match"


def test_the_refusal_is_audited_as_denied(client):
    key = _first_key(client)
    assert _save(client, key, "match", 0).status_code == 200
    _as(client, ADMISSION_2)
    assert _save(client, key, "not_match", 0).status_code == 409
    assert ("review.decide", "denied") in audit_actions(client)
    denied = [d for d in _audit_details("review.decide") if d["outcome"] == "denied"]
    assert denied[-1]["actor"] == "colleague@example.org"
    assert denied[-1]["expected_version"] == 0


def test_changing_your_own_decision_on_a_current_screen_is_not_a_clash(client):
    key = _first_key(client)
    assert _save(client, key, "match", 0).status_code == 200
    version = _detail(client, key)["decision_version"]
    response = _save(client, key, "not_match", version)
    assert response.status_code == 200
    replaced = [d for d in _audit_details("review.decide") if d["outcome"] == "ok"][-1]
    assert replaced["replaced_reviewer"] is None


def test_your_own_second_tab_is_caught_too(client):
    """The same reviewer in two tabs: the older tab is out of date as well."""
    key = _first_key(client)
    assert _save(client, key, "match", 0).status_code == 200
    assert _save(client, key, "not_match", 0).status_code == 409


def test_a_retried_save_of_the_same_decision_is_not_a_clash(client):
    """A dropped connection retried: the first attempt landed, the retry
    carries the version from before it. Same reviewer, same outcome: no clash,
    and nothing written twice."""
    key = _first_key(client)
    assert _save(client, key, "match", 0).status_code == 200
    assert _save(client, key, "match", 0).status_code == 200
    assert _detail(client, key)["history"] == []
    # A different note is a different decision: that is a clash.
    assert _save(client, key, "match", 0, notes="changed my reason").status_code == 409


def test_callers_that_send_no_version_keep_the_old_behaviour(client):
    key = _first_key(client)
    assert _save(client, key, "match", ...).status_code == 200
    _as(client, ADMISSION_2)
    assert _save(client, key, "not_match", ...).status_code == 200


def test_a_malformed_version_is_refused(client):
    key = _first_key(client)
    for bad in ("3", 1.5, True, [0]):
        response = _save(client, key, "match", bad)
        assert response.status_code == 422, (bad, response.text)
    assert _detail(client, key)["decision"] is None


def test_a_new_review_round_starts_every_match_at_version_0(client):
    key = _first_key(client)
    assert _save(client, key, "match", 0).status_code == 200
    run_ids = client.get(CYCLE).json()["run_ids"]
    assert client.post(CYCLE, json={"reason": "new round", "run_ids": run_ids}).status_code == 201
    _completed_run(client)
    new_key = _queue(client)["pairs"][0]["pair_key"]
    assert _detail(client, new_key)["decision_version"] == 0
    assert _save(client, new_key, "match", 0).status_code == 200


def test_bulk_pass_still_never_overwrites_a_decision(client):
    """Bulk Pass re-reads each match under the applicant lock before passing."""
    _completed_run(client)
    pairs = _queue(client)["pairs"]
    low = [p["pair_key"] for p in pairs if p["bucket"] == "low"]
    if not low:
        return  # the fixture has no Low match to bulk-pass
    assert _save(client, low[0], "match", 0).status_code == 200
    _as(client, ADMISSION_2)
    response = client.post("/api/review/bulk-pass", json={"pair_keys": low})
    assert response.status_code == 200, response.text
    assert response.json()["skipped"].get(low[0]) == "decided"
    _as(client, ADMISSION)
    assert _detail(client, low[0])["decision"]["verdict"] == "match"


def test_two_saves_at_the_same_instant_one_wins_one_is_told(client):
    """Both reviewers click at the same moment on screens showing the match
    undecided. The applicant lock takes them one at a time: exactly one is
    saved and the other is refused, never both saved."""
    import threading

    from fastapi.testclient import TestClient

    from api.main import app

    key = _first_key(client)
    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def reviewer(name: str, who: dict, verdict: str):
        with TestClient(app) as own:
            login(own, who)
            barrier.wait()
            results[name] = _save(own, key, verdict, 0).status_code

    threads = [
        threading.Thread(target=reviewer, args=("A", ADMISSION, "match")),
        threading.Thread(target=reviewer, args=("B", ADMISSION_2, "not_match")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)

    codes = sorted(results.values())
    # One saved. The other is refused: 409 when it waited for the lock, or a
    # busy error on SQLite when the first write landed mid-transaction -- the
    # web app retries that, and the retry gets the 409.
    assert codes[0] == 200 and codes[1] in (409, 500), results
    assert _detail(client, key)["history"] == []  # exactly one decision recorded
