"""The decision rules that depend on the classified list, and who did what.

- Blacklist matches: Pass or Fail only. Greylist: Pass, Fail or Proceed as
  per policy.
- A note is required for a Pass, and for a Greylist Proceed as per policy.
  A Fail never needs one. Bulk Pass on Low matches is exempt (see
  test_api_review.test_bulk_pass_passes_only_undecided_low_matches, which
  passes Low Blacklist matches without a note).
- No decision is ever recorded without a person: a screening run leaves every
  match, however high its score, undecided.
- Screening jobs name who started them; the results file names who decided.
"""

from __future__ import annotations

import io

from conftest import ADMISSION, OWNER, admission_bytes, audit_actions, login, logout, upload, workbook_bytes
from test_api_review import PAIRS, _completed_run, _decide, _queue
from test_api_runs import ADM, RUNS


def _one_of_each(client) -> tuple[dict, dict]:
    """A Greylist match and a Blacklist match, each the applicant's own
    record on the classified list -- a High match."""
    from api import worker
    from test_api_runs import BL

    login(client, OWNER)
    classified = workbook_bytes(
        ["Sl No", "Name of Person", "Father's Name", "Date of Birth", "Mobile No", "List"],
        [
            [1, "Person 1", "Father 1", "01/01/1990", "9447281301", "Grey"],
            [2, "Person 2", "Father 2", "01/01/1990", "9447281302", "Black"],
        ],
    )
    file_id = upload(client, BL, classified, "classified.xlsx").json()["file_id"]
    client.post(f"{BL}/{file_id}/activate")
    logout(client)

    login(client, ADMISSION)
    admission = upload(client, ADM, admission_bytes(2), "new.xlsx").json()["file_id"]
    client.post(RUNS, json={"admission_file_id": admission})
    worker.run_one()
    same = {
        p["blacklist_name"]: p
        for p in _queue(client)["pairs"]
        if p["admission_name"] == p["blacklist_name"]
    }
    grey, black = same["Person 1"], same["Person 2"]
    assert (grey["list_type"], black["list_type"]) == ("grey", "black")
    return grey, black


def _verdict(client, key: str):
    return client.get(f"{PAIRS}/{key}").json()["decision"]


# ---------------------------------------------------------------------------
# Decision options
# ---------------------------------------------------------------------------


def test_proceed_as_per_policy_is_refused_on_a_blacklist_match(client):
    _, black = _one_of_each(client)
    response = _decide(client, black["pair_key"], "policy", "Refer to committee")
    assert response.status_code == 422
    assert "only for Greylist" in response.json()["detail"]
    assert _verdict(client, black["pair_key"]) is None
    assert ("review.decide", "error") in audit_actions(client)


def test_a_greylist_match_offers_all_three(client):
    grey, _ = _one_of_each(client)
    for verdict in ("not_match", "match", "policy"):
        response = _decide(client, grey["pair_key"], verdict, "Checked against the file")
        assert response.status_code == 200, response.text
        assert response.json()["verdict"] == verdict


# ---------------------------------------------------------------------------
# Mandatory notes
# ---------------------------------------------------------------------------


def test_a_blacklist_pass_needs_a_note(client):
    _, black = _one_of_each(client)
    for blank in (None, "", "   "):
        response = _decide(client, black["pair_key"], "not_match", blank)
        assert response.status_code == 422
        assert response.json()["detail"] == "Add a note to explain why you chose Pass."
    assert _verdict(client, black["pair_key"]) is None

    response = _decide(client, black["pair_key"], "not_match", "Different date of birth")
    assert response.status_code == 200
    assert response.json()["notes"] == "Different date of birth"


def test_a_greylist_pass_or_proceed_as_per_policy_needs_a_note(client):
    grey, _ = _one_of_each(client)
    assert _decide(client, grey["pair_key"], "not_match", None).status_code == 422
    response = _decide(client, grey["pair_key"], "policy", None)
    assert response.status_code == 422
    assert response.json()["detail"] == "Add a note to explain why you chose Proceed as per policy."
    assert _verdict(client, grey["pair_key"]) is None

    assert _decide(client, grey["pair_key"], "policy", "Refer to committee").status_code == 200


def test_a_fail_never_needs_a_note(client):
    grey, black = _one_of_each(client)
    assert _decide(client, black["pair_key"], "match", None).status_code == 200
    assert _decide(client, grey["pair_key"], "match", None).status_code == 200


def test_changing_a_decision_to_pass_needs_a_note_too(client):
    _, black = _one_of_each(client)
    assert _decide(client, black["pair_key"], "match", None).status_code == 200
    assert _decide(client, black["pair_key"], "not_match", None).status_code == 422
    assert _verdict(client, black["pair_key"])["verdict"] == "match"


# ---------------------------------------------------------------------------
# No automatic decisions
# ---------------------------------------------------------------------------


def test_a_screening_run_decides_nothing_however_high_the_score(client):
    _completed_run(client)
    queue = _queue(client)
    high_black = [p for p in queue["pairs"] if p["bucket"] == "strong" and p["list_type"] == "black"]
    # The fixture has High Blacklist matches -- the ones it would be tempting
    # to fail automatically. A person decides every one.
    assert high_black
    assert queue["decided"] == 0
    assert all(p["verdict"] is None for p in queue["pairs"])
    assert ("review.decide", "ok") not in audit_actions(client)


# ---------------------------------------------------------------------------
# Who did what
# ---------------------------------------------------------------------------


def test_screening_jobs_name_who_started_them(client):
    _completed_run(client)
    me = client.get("/api/auth/me").json()
    jobs = client.get("/api/jobs").json()
    assert jobs
    assert {job["created_by_name"] for job in jobs} == {me["display_name"] or me["email"]}


def test_every_decision_names_its_reviewer_and_time(client):
    from openpyxl import load_workbook

    grey, black = _one_of_each(client)
    _decide(client, grey["pair_key"], "policy", "Refer to committee")
    _decide(client, black["pair_key"], "match", None)
    _decide(client, black["pair_key"], "match", "Same DOB and mobile")

    # In the match view: the current decision and the one it replaced.
    detail = client.get(f"{PAIRS}/{black['pair_key']}").json()
    for entry in [detail["decision"], *detail["history"]]:
        assert entry["reviewer"] and entry["decided_at"]
    assert len(detail["history"]) == 1

    # In the download: who and when per match, and who per applicant.
    for pair in _queue(client)["pairs"]:
        if pair["verdict"] is None:
            _decide(client, pair["pair_key"], "not_match", "Different person")
    book = load_workbook(io.BytesIO(client.get("/api/review/results").content))
    applicants = list(book["Applicants"].iter_rows(values_only=True))
    header = list(applicants[0])
    assert header[-3:] == ["Reviewed on", "Reviewed by", "Classified entry changes"]
    me = client.get("/api/auth/me").json()
    name = me["display_name"] or me["email"]
    reviewed = [dict(zip(header, row)) for row in applicants[1:] if row[header.index("Reviewed on")]]
    assert reviewed and all(row["Reviewed by"] == name for row in reviewed)

    matches = list(book["Matches"].iter_rows(values_only=True))
    columns = list(matches[0])
    for row in matches[1:]:
        record = dict(zip(columns, row))
        assert record["Reviewer"] and record["Decided at"]
