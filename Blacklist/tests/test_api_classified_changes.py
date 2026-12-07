"""Alerts when a classified entry changes after a decision was made on it.

A reviewer decides a match; later the Classified List Owner changes that
entry -- a comparison field, or a move between the Greylist and the Blacklist
-- and the applicant is screened again. The reviewer is told, on the match and
in the queue, and the results file says so. Entries are followed by their
classified ID (Sl No), applicants by their admission ID.

Combinations covered: each comparison field; Grey -> Black; Black -> Grey;
a field and the list together; the entry removed; the entry changed so it no
longer matches. Edge conditions: nothing decided before the change; decided
only after it; a change to some other entry; a later unrelated change after
the reviewer has re-decided; the applicant's own details changing; the
applicant leaving the applicant file; a classified file without IDs; a new
review round; confirming the very same outcome again.
"""

from __future__ import annotations

import io

import pytest

from conftest import ADMISSION, OWNER, login, logout, upload, workbook_bytes
from test_api_cycles import _start
from test_api_review import PAIRS, _decide, _queue
from test_api_runs import ADM, BL, RUNS

HEADERS = ["Sl No", "Name of Person", "Father's Name", "Mother's Name",
           "Date of Birth", "Mobile No", "List"]


def entry(i: int, **changes) -> dict:
    """Classified entry `i`: the same person as applicant U0000i, unless changed."""
    base = {
        "id": i, "name": f"Person {i}", "father": f"Father {i}", "mother": None,
        "dob": "01/01/1990", "mobile": f"94472813{i:02d}", "list": "Black",
    }
    return {**base, **changes}


def classify(client, entries: list[dict], with_ids: bool = True) -> None:
    """Upload and activate a classified list, as the Classified List Owner."""
    login(client, OWNER)
    headers = HEADERS if with_ids else HEADERS[1:]
    rows = [
        ([e["id"]] if with_ids else [])
        + [e["name"], e["father"], e["mother"], e["dob"], e["mobile"], e["list"]]
        for e in entries
    ]
    response = upload(client, BL, workbook_bytes(headers, rows), "classified.xlsx")
    assert response.status_code in (200, 201), response.text
    client.post(f"{BL}/{response.json()['file_id']}/activate")
    logout(client)


def applicants(client, people: list[dict] | None = None) -> None:
    """Upload the applicant file: by default U00001-U00003, each the same
    person as classified entry 1-3."""
    people = people or [{"id": i} for i in (1, 2, 3)]
    rows = [
        [f"U{p['id']:05d}", p.get("name", f"Person {p['id']}"),
         p.get("father", f"Father {p['id']}"), "01/01/1990",
         p.get("mobile", f"94472813{p['id']:02d}")]
        for p in people
    ]
    login(client, ADMISSION)
    data = workbook_bytes(["user_id", "full_name", "father_name", "dob", "mobile"], rows)
    assert upload(client, ADM, data, "applicants.xlsx").status_code in (200, 201)


def screen(client) -> None:
    from api import worker

    login(client, ADMISSION)
    file_id = client.get(ADM).json()[0]["file_id"]
    assert client.post(RUNS, json={"admission_file_id": file_id}).status_code == 202
    worker.run_one()


def match(client, applicant: int, entry_id: int) -> dict | None:
    """The current match of applicant U0000{applicant} with classified entry
    {entry_id}, as the queue lists it plus its detail; None if there is none."""
    for pair in _queue(client)["pairs"]:
        if pair["applicant_key"] != f"U{applicant:05d}":
            continue
        detail = client.get(f"{PAIRS}/{pair['pair_key']}").json()
        if detail["blacklist_key"] == str(entry_id):
            return {**pair, "detail": detail}
    return None


def lost(client) -> list[dict]:
    return _queue(client)["classified_lost"]


def setup(client, entries=None) -> None:
    """Classified entries 1-3 (1 on the Greylist), applicants 1-3, screened."""
    classify(client, entries or [entry(1, list="Grey"), entry(2), entry(3)])
    applicants(client)
    screen(client)


def results(client):
    from openpyxl import load_workbook

    response = client.get("/api/review/results")
    assert response.status_code == 200, response.text
    book = load_workbook(io.BytesIO(response.content))
    sheets = {}
    for name in ("Applicants", "Matches"):
        rows = list(book[name].iter_rows(values_only=True))
        sheets[name] = [dict(zip(rows[0], row)) for row in rows[1:]]
    return sheets


def decide_all(client) -> None:
    """Decide every undecided match, so the results file lists everyone."""
    for pair in _queue(client)["pairs"]:
        if pair["verdict"] is None:
            _decide(client, pair["pair_key"], "not_match", "Different person")


# ---------------------------------------------------------------------------
# A comparison field changes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field, change, before, after",
    [
        ("mobile", {"mobile": "9447281399"}, "9447281302", "9447281399"),
        ("father", {"father": "Father Two"}, "Father 2", "Father Two"),
        ("mother", {"mother": "Mother 2"}, None, "Mother 2"),
        ("dob", {"dob": "05/06/1990"}, "01/01/1990", "05/06/1990"),
        ("name", {"name": "Person 2 Kumar"}, "Person 2", "Person 2 Kumar"),
    ],
)
def test_a_changed_field_alerts_on_the_new_match(client, field, change, before, after):
    setup(client)
    first = match(client, 2, 2)
    assert _decide(client, first["pair_key"], "match", "Same person").status_code == 200

    classify(client, [entry(1, list="Grey"), entry(2, **change), entry(3)])
    screen(client)

    now = match(client, 2, 2)
    assert now is not None, "the changed entry should still match"
    assert now["pair_key"] != first["pair_key"]
    assert now["verdict"] is None
    assert now["classified_change"] == {"kind": "fields", "needs_recheck": True}
    change_detail = now["detail"]["classified_change"]
    assert change_detail["fields"] == [{"field": field, "before": before, "after": after}]
    assert (change_detail["list_type_before"], change_detail["list_type_after"]) == ("black", "black")
    assert change_detail["earlier"]["verdict"] == "match"
    assert change_detail["earlier"]["notes"] == "Same person"
    assert change_detail["earlier"]["reviewer"] and change_detail["earlier"]["decided_at"]
    assert change_detail["needs_recheck"] is True


def test_deciding_again_resolves_the_alert_but_keeps_it_as_context(client):
    setup(client)
    _decide(client, match(client, 2, 2)["pair_key"], "match", None)
    classify(client, [entry(1, list="Grey"), entry(2, mobile="9447281399"), entry(3)])
    screen(client)

    now = match(client, 2, 2)
    assert _decide(client, now["pair_key"], "match", "Still the same person").status_code == 200
    after = match(client, 2, 2)
    assert after["classified_change"] == {"kind": "fields", "needs_recheck": False}
    assert after["detail"]["classified_change"]["needs_recheck"] is False
    assert after["detail"]["classified_change"]["earlier"]["verdict"] == "match"


# ---------------------------------------------------------------------------
# The entry moves between lists
# ---------------------------------------------------------------------------


def test_greylist_to_blacklist_keeps_the_decision_but_alerts(client):
    setup(client)
    first = match(client, 1, 1)
    assert first["list_type"] == "grey"
    _decide(client, first["pair_key"], "policy", "Refer to committee")

    classify(client, [entry(1, list="Black"), entry(2), entry(3)])
    screen(client)

    now = match(client, 1, 1)
    # Same people, so the same key: the decision is still there -- now flagged.
    assert now["pair_key"] == first["pair_key"]
    assert now["list_type"] == "black"
    assert now["verdict"] == "policy"
    assert now["classified_change"] == {"kind": "list", "needs_recheck": True}
    detail = now["detail"]["classified_change"]
    assert (detail["list_type_before"], detail["list_type_after"]) == ("grey", "black")
    assert detail["fields"] == []
    assert detail["earlier"]["verdict"] == "policy"

    # Proceed as per policy is not allowed on the Blacklist; Pass or Fail is.
    assert _decide(client, now["pair_key"], "policy", "Refer to committee").status_code == 422
    assert _decide(client, now["pair_key"], "match", None).status_code == 200
    assert match(client, 1, 1)["classified_change"]["needs_recheck"] is False


def test_blacklist_to_greylist_confirming_the_same_outcome_is_recorded(client):
    setup(client)
    first = match(client, 2, 2)
    _decide(client, first["pair_key"], "match", None)

    classify(client, [entry(1, list="Grey"), entry(2, list="Grey"), entry(3)])
    screen(client)

    now = match(client, 2, 2)
    assert now["classified_change"] == {"kind": "list", "needs_recheck": True}
    assert len(now["detail"]["history"]) == 0

    # The very same outcome, by the same reviewer, with the same (no) note:
    # normally not written again, but here it is a new decision.
    assert _decide(client, now["pair_key"], "match", None).status_code == 200
    after = match(client, 2, 2)
    assert after["classified_change"]["needs_recheck"] is False
    assert len(after["detail"]["history"]) == 1


def test_a_field_and_the_list_changing_together(client):
    setup(client)
    _decide(client, match(client, 2, 2)["pair_key"], "match", None)
    classify(client, [entry(1, list="Grey"), entry(2, list="Grey", mobile="9447281399"), entry(3)])
    screen(client)

    now = match(client, 2, 2)
    assert now["classified_change"] == {"kind": "both", "needs_recheck": True}
    detail = now["detail"]["classified_change"]
    assert [f["field"] for f in detail["fields"]] == ["mobile"]
    assert (detail["list_type_before"], detail["list_type_after"]) == ("black", "grey")


# ---------------------------------------------------------------------------
# The entry is removed, or no longer matches
# ---------------------------------------------------------------------------


def test_a_removed_entry_is_reported_on_the_applicant(client):
    setup(client)
    _decide(client, match(client, 2, 2)["pair_key"], "match", "Same person")

    classify(client, [entry(1, list="Grey"), entry(3)])
    screen(client)

    assert match(client, 2, 2) is None
    [item] = [i for i in lost(client) if i["applicant_key"] == "U00002"]
    assert item["reason"] == "removed"
    assert item["blacklist_key"] == "2"
    assert item["blacklist_name"] == "Person 2"
    assert item["list_type"] == "black"
    assert item["earlier"]["verdict"] == "match"
    assert item["earlier"]["notes"] == "Same person"


def test_an_entry_changed_beyond_matching_is_reported(client):
    setup(client)
    _decide(client, match(client, 2, 2)["pair_key"], "match", None)

    other = entry(2, name="Thomas Joseph", father="George Joseph",
                  dob="12/12/1975", mobile="9000000000")
    classify(client, [entry(1, list="Grey"), other, entry(3)])
    screen(client)

    assert match(client, 2, 2) is None
    [item] = [i for i in lost(client) if i["applicant_key"] == "U00002"]
    assert item["reason"] == "no_longer_matches"
    assert {f["field"] for f in item["fields"]} == {"name", "father", "dob", "mobile"}
    assert item["list_type_after"] == "black"


def test_the_results_file_names_the_changes(client):
    setup(client)
    _decide(client, match(client, 1, 1)["pair_key"], "policy", "Refer to committee")
    _decide(client, match(client, 2, 2)["pair_key"], "match", None)
    _decide(client, match(client, 3, 3)["pair_key"], "match", None)

    # 1 moves to the Blacklist, 2's mobile changes, 3 is removed.
    classify(client, [entry(1, list="Black"), entry(2, mobile="9447281399")])
    screen(client)
    decide_all(client)
    _decide(client, match(client, 1, 1)["pair_key"], "match", None)

    sheets = results(client)
    by_id = {row["Applicant ID"]: row for row in sheets["Applicants"]}
    assert "Greylist -> Blacklist" in by_id["U00001"]["Classified entry changes"]
    assert "Mobile: 9447281302 -> 9447281399" in by_id["U00002"]["Classified entry changes"]
    assert "removed from the classified list" in by_id["U00003"]["Classified entry changes"]
    assert "earlier decision Fail" in by_id["U00003"]["Classified entry changes"]

    changed = {row["Applicant ID"]: row["Classified entry change"]
               for row in sheets["Matches"] if row["Classified ID"] in ("1", "2")
               and row["Applicant ID"] == f"U0000{row['Classified ID']}"}
    assert "earlier decision Proceed as per policy" in changed["U00001"]
    assert "earlier decision Fail" in changed["U00002"]


# ---------------------------------------------------------------------------
# Edge conditions: no alert
# ---------------------------------------------------------------------------


def test_no_alert_when_nothing_was_decided_before_the_change(client):
    setup(client)
    classify(client, [entry(1, list="Black"), entry(2, mobile="9447281399"), entry(3)])
    screen(client)
    assert all(p["classified_change"] is None for p in _queue(client)["pairs"])
    assert lost(client) == []


def test_no_alert_for_a_decision_made_only_after_the_change(client):
    setup(client)
    classify(client, [entry(1, list="Black"), entry(2, mobile="9447281399"), entry(3)])
    screen(client)
    for applicant in (1, 2):
        _decide(client, match(client, applicant, applicant)["pair_key"], "match", None)
    assert match(client, 1, 1)["classified_change"] is None
    assert match(client, 2, 2)["classified_change"] is None


def test_a_change_to_another_entry_does_not_alert(client):
    setup(client)
    first = match(client, 2, 2)
    _decide(client, first["pair_key"], "match", None)

    classify(client, [entry(1, list="Grey"), entry(2), entry(3, mobile="9447281399")])
    screen(client)

    now = match(client, 2, 2)
    assert now["pair_key"] == first["pair_key"]
    assert now["verdict"] == "match"
    assert now["classified_change"] is None
    assert now["detail"]["classified_change"] is None
    assert lost(client) == []


def test_a_later_unrelated_change_does_not_reopen_a_resolved_alert(client):
    setup(client)
    _decide(client, match(client, 2, 2)["pair_key"], "match", None)
    classify(client, [entry(1, list="Grey"), entry(2, mobile="9447281399"), entry(3)])
    screen(client)
    _decide(client, match(client, 2, 2)["pair_key"], "match", None)

    # Entry 3 changes: everyone is screened again, entry 2 is as it was.
    classify(client, [entry(1, list="Grey"), entry(2, mobile="9447281399"),
                      entry(3, father="Father Three")])
    screen(client)
    now = match(client, 2, 2)
    assert now["verdict"] == "match"
    assert now["classified_change"] == {"kind": "fields", "needs_recheck": False}


def test_the_applicants_own_change_is_not_a_classified_alert(client):
    setup(client)
    _decide(client, match(client, 2, 2)["pair_key"], "match", None)

    applicants(client, [{"id": 1}, {"id": 2, "mobile": "9447281399"}, {"id": 3}])
    screen(client)

    now = match(client, 2, 2)
    assert now is not None and now["verdict"] is None
    assert now["classified_change"] is None
    assert now["detail"]["previous"] is not None  # the existing applicant-side panel
    assert lost(client) == []


def test_an_applicant_who_left_the_file_gets_no_alert(client):
    setup(client)
    _decide(client, match(client, 2, 2)["pair_key"], "match", None)

    classify(client, [entry(1, list="Grey"), entry(3)])
    applicants(client, [{"id": 1}, {"id": 3}])
    screen(client)
    assert lost(client) == []


def test_without_classified_ids_nothing_can_be_followed(client):
    entries = [entry(1, list="Grey"), entry(2), entry(3)]
    classify(client, entries, with_ids=False)
    applicants(client)
    screen(client)
    pair = next(p for p in _queue(client)["pairs"] if p["applicant_key"] == "U00002")
    _decide(client, pair["pair_key"], "match", None)

    classify(client, [entry(1, list="Grey"), entry(2, list="Grey"), entry(3)], with_ids=False)
    screen(client)
    assert all(p["classified_change"] is None for p in _queue(client)["pairs"])
    assert lost(client) == []


def test_a_new_review_round_starts_without_alerts(client):
    setup(client)
    _decide(client, match(client, 2, 2)["pair_key"], "match", None)
    classify(client, [entry(1, list="Grey"), entry(2, list="Grey"), entry(3)])
    screen(client)
    assert match(client, 2, 2)["classified_change"]["needs_recheck"] is True

    assert _start(client).status_code == 201
    classify(client, [entry(1, list="Grey"), entry(2), entry(3)])
    screen(client)
    assert all(p["classified_change"] is None for p in _queue(client)["pairs"])
    assert lost(client) == []
