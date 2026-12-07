"""A second Fail for one applicant needs a note: one applicant is one person,
so it is right only when the classified list holds them twice."""

from __future__ import annotations

from conftest import ADMISSION, OWNER, admission_bytes, audit_actions, login, logout, upload, workbook_bytes
from test_api_review import _decide, _queue
from test_api_runs import ADM, RUNS


def _listed_twice(client, list_type: str = "Black") -> list[dict]:
    """Person 1's matches, best first: the classified list has them twice,
    once with a different mobile. Proceed as per policy needs `list_type`
    "Grey": it is not offered on a Blacklist match."""
    from api import worker
    from test_api_runs import BL

    login(client, OWNER)
    classified = workbook_bytes(
        ["Sl No", "Name of Person", "Father's Name", "Date of Birth", "Mobile No", "List"],
        [
            [1, "Person 1", "Father 1", "01/01/1990", "9447281301", list_type],
            [2, "Person 1", "Father 1", "01/01/1990", "9812345678", list_type],
            [3, "Person 3", "Father 3", "01/01/1990", "9447281303", list_type],
        ],
    )
    file_id = upload(client, BL, classified, "classified.xlsx").json()["file_id"]
    client.post(f"{BL}/{file_id}/activate")
    logout(client)

    login(client, ADMISSION)
    admission = upload(client, ADM, admission_bytes(1), "new.xlsx").json()["file_id"]
    client.post(RUNS, json={"admission_file_id": admission})
    worker.run_one()
    pairs = [p for p in _queue(client)["pairs"] if p["admission_name"] == "Person 1"]
    assert len(pairs) >= 2
    return pairs


def test_a_second_fail_without_a_note_is_refused_and_audited(client):
    first, second = _listed_twice(client)[:2]
    assert _decide(client, first["pair_key"], "match").status_code == 200

    response = _decide(client, second["pair_key"], "match", None)
    assert response.status_code == 422
    assert "already marked as a match" in response.json()["detail"]
    assert "Person 1" in response.json()["detail"]
    verdicts = {p["pair_key"]: p["verdict"] for p in _queue(client)["pairs"]}
    assert verdicts[second["pair_key"]] is None
    assert ("review.decide", "error") in audit_actions(client)

    # A blank note is no note.
    assert _decide(client, second["pair_key"], "match", "   ").status_code == 422


def test_a_second_fail_with_a_note_is_recorded(client):
    first, second = _listed_twice(client)[:2]
    _decide(client, first["pair_key"], "match")

    response = _decide(client, second["pair_key"], "match", "Same student, listed by two campuses")
    assert response.status_code == 200
    assert response.json()["notes"] == "Same student, listed by two campuses"


def test_the_first_fail_needs_no_note(client):
    first, second = _listed_twice(client)[:2]
    assert _decide(client, first["pair_key"], "match", None).status_code == 200
    assert _decide(client, second["pair_key"], "not_match").status_code == 200
    # Changing the first Fail to a Pass frees the second to Fail without a note.
    assert _decide(client, first["pair_key"], "not_match").status_code == 200
    assert _decide(client, second["pair_key"], "match").status_code == 200


# ---------------------------------------------------------------------------
# Proceed as per policy: a match, decided outside the application
# ---------------------------------------------------------------------------


def test_proceed_as_per_policy_is_recorded(client):
    first = _listed_twice(client, "Grey")[0]
    response = _decide(client, first["pair_key"], "policy")
    assert response.status_code == 200
    assert response.json()["verdict"] == "policy"
    verdicts = {p["pair_key"]: p["verdict"] for p in _queue(client)["pairs"]}
    assert verdicts[first["pair_key"]] == "policy"


def test_a_second_match_of_either_kind_needs_a_note(client):
    first, second = _listed_twice(client, "Grey")[:2]
    _decide(client, first["pair_key"], "policy")
    response = _decide(client, second["pair_key"], "match", None)
    assert response.status_code == 422
    assert "Proceed as per policy" in response.json()["detail"]
    assert _decide(client, second["pair_key"], "policy", None).status_code == 422
    assert _decide(client, second["pair_key"], "policy", "Listed twice").status_code == 200


def _results(client) -> dict[str, tuple]:
    from io import BytesIO

    from openpyxl import load_workbook

    response = client.get("/api/review/results")
    assert response.status_code == 200, response.text
    sheet = load_workbook(BytesIO(response.content))["Applicants"]
    rows = list(sheet.iter_rows(values_only=True))
    header = list(rows[0])
    return header, {r[0]: dict(zip(header, r)) for r in rows[1:]}


def test_the_results_file_carries_proceed_as_per_policy(client):
    pairs = _listed_twice(client, "Grey")
    _decide(client, pairs[0]["pair_key"], "policy", "Refer to admissions committee")
    for pair in pairs[1:]:
        _decide(client, pair["pair_key"], "not_match")

    header, by_name = _results(client)
    assert header[6:8] == ["Failed matches", "Proceed as per policy matches"]
    person = by_name["Person 1"]
    assert person["Review Outcome"] == "Proceed as per policy"
    assert (person["Failed matches"], person["Proceed as per policy matches"]) == (0, 1)


def test_fail_wins_over_proceed_as_per_policy(client):
    pairs = _listed_twice(client, "Grey")
    _decide(client, pairs[0]["pair_key"], "policy")
    _decide(client, pairs[1]["pair_key"], "match", "Same student, two campuses")
    for pair in pairs[2:]:
        _decide(client, pair["pair_key"], "not_match")
    _, by_name = _results(client)
    assert by_name["Person 1"]["Review Outcome"] == "Fail"


def test_confirmed_downloads_include_proceed_as_per_policy(client):
    from io import BytesIO

    from openpyxl import load_workbook

    first = _listed_twice(client, "Grey")[0]
    _decide(client, first["pair_key"], "policy")
    response = client.get("/api/outcomes/confirmed")
    assert response.status_code == 200
    book = load_workbook(BytesIO(response.content))
    text = " ".join(
        str(v) for ws in book.worksheets for row in ws.iter_rows(values_only=True) for v in row if v
    )
    assert first["pair_key"] in text
