"""Admission IDs: an applicant is known by theirs across runs.

Unchanged since their latest version -- same data, scored against the same
classified list and config -- they are carried over, not scored again. Edited,
they are scored again, the new version replaces the old in the queue and the
results, and the old version's outcomes are shown to the reviewer as context.
"""

from __future__ import annotations

from conftest import (
    ADMISSION,
    OWNER,
    admission_bytes,
    blacklist_bytes,
    login,
    logout,
    upload,
    workbook_bytes,
)
from test_api_runs import ADM, BL, RUNS, _completed_run

QUEUE = "/api/review/queue"
PAIRS = "/api/review/pairs"
HEADERS = ["Admission ID", "full_name", "father_name", "dob", "mobile"]


def _person(i: int, mobile: str | None = None) -> list:
    return [f"U{i:05d}", f"Person {i}", f"Father {i}", "01/01/1990", mobile or f"94472813{i:02d}"]


def _run(client, data: bytes, name: str = "new.xlsx") -> dict:
    """Score an admission file as the Admission Team; the finished run."""
    from api import worker

    logout(client)
    login(client, ADMISSION)
    response = upload(client, ADM, data, name)
    assert response.status_code == 201, response.text
    job = client.post(RUNS, json={"admission_file_id": response.json()["file_id"]}).json()
    worker.run_one()
    run_id = client.get(f"/api/jobs/{job['job_id']}").json()["run_id"]
    return client.get(f"{RUNS}/{run_id}").json()


def _queue(client) -> dict:
    response = client.get(QUEUE)
    assert response.status_code == 200, response.text
    return response.json()


def _pair_of(client, admission_id: str, blacklist_name: str) -> dict:
    return next(
        p for p in _queue(client)["pairs"]
        if p["applicant_key"] == admission_id and p["blacklist_name"] == blacklist_name
    )


def _decide(client, key: str, verdict: str, notes: str | None = None):
    # A Pass needs a note; these tests are not about that rule.
    if notes is None and verdict == "not_match":
        notes = "Different person"
    response = client.put(f"{PAIRS}/{key}/decision", json={"verdict": verdict, "notes": notes})
    assert response.status_code == 200, response.text


# ---------------------------------------------------------------------------
# Carry-over
# ---------------------------------------------------------------------------


def test_unchanged_applicants_are_carried_over_not_scored_again(client):
    first = _completed_run(client)
    before = _queue(client)["pairs"]

    # The same four plus one: only the one is new.
    second = _run(client, admission_bytes(5), "again.xlsx")
    assert second["new_count"] == 5
    assert second["scored_count"] == 1
    assert client.get(f"{RUNS}/{first}").json()["scored_count"] == 4

    pairs = _queue(client)["pairs"]
    # The first run's pairs stand, where they were -- no longer tagged new,
    # since a later upload carried them over.
    untagged = lambda rows: [{k: v for k, v in p.items() if k != "change"} for p in rows]
    assert untagged(pairs[: len(before)]) == untagged(before)
    assert {p["change"] for p in pairs[: len(before)]} == {None}
    assert {p["applicant_key"] for p in pairs if p["run_id"] == second["run_id"]} == {"U00005"}


def test_the_queue_groups_by_admission_id(client):
    _completed_run(client)
    assert {p["applicant_key"] for p in _queue(client)["pairs"]} <= {
        "U00001", "U00002", "U00003", "U00004",
    }


def test_a_changed_blacklist_scores_everyone_again_and_outcomes_carry(client):
    _completed_run(client)
    key = _pair_of(client, "U00001", "Person 1")["pair_key"]
    _decide(client, key, "match", "same person")

    logout(client)
    login(client, OWNER)
    file_id = upload(client, BL, blacklist_bytes(6), "list6.xlsx").json()["file_id"]
    client.post(f"{BL}/{file_id}/activate")

    second = _run(client, admission_bytes(4), "same.xlsx")
    assert second["scored_count"] == 4

    queue = _queue(client)
    # Every applicant was scored again, so the old versions' rows are gone...
    assert {p["run_id"] for p in queue["pairs"]} == {second["run_id"]}
    # ...but their data did not change, so neither did the pair: the outcome
    # stands, and nothing is shown as a previous version.
    pair = _pair_of(client, "U00001", "Person 1")
    assert pair["pair_key"] == key and pair["verdict"] == "match"
    assert client.get(f"{PAIRS}/{key}").json()["previous"] is None


# ---------------------------------------------------------------------------
# A changed applicant
# ---------------------------------------------------------------------------


def _changed_run(client, first_row: list) -> dict:
    return _run(
        client,
        workbook_bytes(HEADERS, [first_row, _person(2), _person(3), _person(4)]),
        "edited.xlsx",
    )


def test_an_edited_applicant_is_scored_again_and_replaces_the_old_version(client):
    first = _completed_run(client)
    old = _pair_of(client, "U00001", "Person 1")
    _decide(client, old["pair_key"], "match", "same DOB and mobile")

    second = _changed_run(client, _person(1, mobile="9812345678"))
    assert second["scored_count"] == 1

    queue = _queue(client)
    mine = [p for p in queue["pairs"] if p["applicant_key"] == "U00001"]
    assert mine and {p["run_id"] for p in mine} == {second["run_id"]}
    assert old["pair_key"] not in {p["pair_key"] for p in queue["pairs"]}
    # Everyone else is untouched.
    others = [p for p in queue["pairs"] if p["applicant_key"] != "U00001"]
    assert others and {p["run_id"] for p in others} == {first}

    # The old version can no longer be opened or decided.
    assert client.get(f"{PAIRS}/{old['pair_key']}").status_code == 404

    # The new pair starts undecided: its outcome is the reviewer's to give.
    new = _pair_of(client, "U00001", "Person 1")
    assert new["verdict"] is None
    # The old version's Fail no longer counts, so nobody is reviewed yet.
    assert client.get("/api/review/results").status_code == 404


def test_the_reviewer_sees_the_previous_outcome_and_what_changed(client):
    _completed_run(client)
    old = _pair_of(client, "U00001", "Person 1")
    _decide(client, old["pair_key"], "unsure")
    _decide(client, old["pair_key"], "match", "same DOB and mobile")

    second = _changed_run(client, _person(1, mobile="9812345678"))
    new = _pair_of(client, "U00001", "Person 1")
    previous = client.get(f"{PAIRS}/{new['pair_key']}").json()["previous"]

    assert previous["admission_key"] == "U00001"
    assert previous["previous_run_id"] != second["run_id"]
    assert previous["changes"] == [
        {"field": "mobile", "before": "9447281301", "after": "9812345678"}
    ]
    # The outcome against this same classified record: its current one.
    [same] = previous["same_entry"]
    assert same["verdict"] == "match"
    assert same["notes"] == "same DOB and mobile"
    assert same["reviewer"] == ADMISSION["X-Dev-Email"]
    assert same["blacklist_name"] == "Person 1"


def test_a_fail_an_edit_made_disappear_is_shown_on_the_unmatched_applicant(client):
    _completed_run(client)
    old = _pair_of(client, "U00001", "Person 1")
    _decide(client, old["pair_key"], "match", "on the list")

    _changed_run(client, ["U00001", "Zarina Thakur", "Iqbal Thakur", "17/08/2004", "8123004567"])

    queue = _queue(client)
    assert "U00001" not in {p["applicant_key"] for p in queue["pairs"]}
    [applicant] = [u for u in queue["unmatched"] if u["applicant_key"] == "U00001"]
    previous = applicant["previous"]
    assert {c["field"] for c in previous["changes"]} == {"name", "father", "dob", "mobile"}
    assert previous["same_entry"] == []
    assert [(o["blacklist_name"], o["verdict"]) for o in previous["elsewhere"]] == [
        ("Person 1", "match")
    ]


# ---------------------------------------------------------------------------
# The admission file itself
# ---------------------------------------------------------------------------


def _rejected(client, data: bytes) -> str:
    logout(client)
    login(client, ADMISSION)
    response = upload(client, ADM, data, "bad.xlsx")
    assert response.status_code == 422, response.text
    return response.json()["detail"]


def test_an_admission_file_without_admission_ids_is_refused(client):
    detail = _rejected(
        client,
        workbook_bytes(["full_name", "father_name", "dob"], [["Person 1", "Father 1", "01/01/1990"]]),
    )
    assert "admission ID column" in detail


def test_blank_and_repeated_admission_ids_are_refused_with_their_rows(client):
    blank = _rejected(client, workbook_bytes(HEADERS, [_person(1), [None, *_person(2)[1:]]]))
    assert "row(s) 3" in blank

    repeated = _rejected(client, workbook_bytes(HEADERS, [_person(1), _person(2), _person(1)]))
    assert "U00001 (rows 2, 4)" in repeated


def test_a_numeric_admission_id_is_the_same_however_excel_stored_it():
    from namematch.normalise import normalise_key

    assert normalise_key(1001) == normalise_key(1001.0) == normalise_key(" 1001 ") == "1001"
    assert normalise_key(float("nan")) is None and normalise_key("  ") is None
    assert normalise_key(10.5) == "10.5"
