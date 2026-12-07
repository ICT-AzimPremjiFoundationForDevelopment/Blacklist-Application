"""The review queue: listing flagged pairs, showing one, recording outcomes."""

from __future__ import annotations

from conftest import (
    ADMISSION,
    ADMISSION_2,
    OWNER,
    admission_bytes,
    applicants_bytes,
    audit_actions,
    login,
    logout,
    upload,
    workbook_bytes,
)
from test_api_runs import ADM, RUNS, _activate_blacklist, _completed_run

QUEUE = "/api/review/queue"
PAIRS = "/api/review/pairs"
BUCKET_ORDER = {"strong": 0, "medium": 1, "low": 2}


def _queue(client, run_id: int | None = None) -> dict:
    response = client.get(QUEUE if run_id is None else f"{QUEUE}?run_id={run_id}")
    assert response.status_code == 200, response.text
    return response.json()


_DEFAULT = object()
#: The note a test gives when it is not testing the note rule. Pass, and
#: Proceed as per policy on a Greylist match, are refused without one.
DEFAULT_NOTE = {"not_match": "Different person", "policy": "Refer to admissions committee"}


def _decide(client, key: str, verdict: str, notes=_DEFAULT):
    """Record a decision. Without `notes`, Pass and Proceed as per policy get
    DEFAULT_NOTE; pass notes=None to send none."""
    if notes is _DEFAULT:
        notes = DEFAULT_NOTE.get(verdict)
    return client.put(f"{PAIRS}/{key}/decision", json={"verdict": verdict, "notes": notes})


def _second_run(client) -> int:
    """Another member's run over the same people plus one more, under new
    admission IDs -- so they are new applicants, scored again, and their
    pairs repeat the first run's keys.

    Under the same IDs they would be carried over instead, not scored again;
    see the carry-over tests below. The file replaces the first one, so it
    keeps the first run's applicants (unchanged, so carried over) as well.
    """
    from api import worker

    logout(client)
    login(client, ADMISSION_2)
    file_id = upload(
        client,
        ADM,
        applicants_bytes([("U", i) for i in range(1, 5)] + [("R", i) for i in range(1, 6)]),
        "again.xlsx",
    ).json()["file_id"]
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
        "pair_key", "queue_position", "run_id", "applicant_key", "bucket", "total",
        "admission_name", "blacklist_name", "list_type", "verdict", "change",
    }
    assert first["admission_name"] and first["blacklist_name"]
    # The fixture's classified list has no Black / Grey column.
    assert first["list_type"] == "black"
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
        if name != "change":  # a queue tag, not part of the pair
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
    # The factor every field's points were scaled by, for the "scores are
    # reduced" note: 1 at full coverage, lower when little could be compared.
    assert 0 < pair["confidence"] <= 1
    assert isinstance(pair["contradictions"], list) and isinstance(pair["flags"], list)
    assert pair["admission_row"] and pair["blacklist_row"]
    assert pair["decision"] is None and pair["history"] == []


def test_a_pair_says_which_classified_list_it_matched(client):
    from api import worker
    from test_api_runs import BL

    login(client, OWNER)
    classified = workbook_bytes(
        ["Sl No", "Name of Person", "Father's Name", "Date of Birth", "Mobile No", "List"],
        [
            [1, "Person 1", "Father 1", "01/01/1990", "9447281301", "Grey"],
            [2, "Person 2", "Father 2", "01/01/1990", "9447281302", "Black"],
            # Blank reads as Black, the stricter list.
            [3, "Person 3", "Father 3", "01/01/1990", "9447281303", None],
        ],
    )
    file_id = upload(client, BL, classified, "classified.xlsx").json()["file_id"]
    client.post(f"{BL}/{file_id}/activate")
    logout(client)

    login(client, ADMISSION)
    admission = upload(client, ADM, admission_bytes(3), "new.xlsx").json()["file_id"]
    client.post(RUNS, json={"admission_file_id": admission})
    worker.run_one()

    pairs = _queue(client)["pairs"]
    same = {p["blacklist_name"]: p for p in pairs if p["admission_name"] == p["blacklist_name"]}
    assert {name: p["list_type"] for name, p in same.items()} == {
        "Person 1": "grey",
        "Person 2": "black",
        "Person 3": "black",
    }
    detail = client.get(f"{PAIRS}/{same['Person 1']['pair_key']}").json()
    assert detail["list_type"] == "grey"


def test_a_pair_shows_the_classified_listing_details(client):
    import datetime as dt

    from api import worker
    from test_api_runs import BL

    login(client, OWNER)
    classified = workbook_bytes(
        ["Sl No", "Name of Person", "Father's Name", "Date of Birth", "Mobile No", "List",
         "SPOC reference", "Created By", "Created Date", "Last Modified By",
         "Last Modified Date", "Reason", "Comments", "Campus"],
        [
            [1, "Person 1", "Father 1", "01/01/1990", "9447281301", "Grey",
             4417.0, "A. Owner", dt.datetime(2026, 3, 1), "B. Owner",
             dt.datetime(2026, 4, 2, 15, 30), "Fee default", "Cleared in part", "Bengaluru"],
            [2, "Person 2", "Father 2", "01/01/1990", "9447281302", "Black",
             None, None, None, None, None, None, None, None],
        ],
    )
    upload(client, BL, classified, "classified.xlsx")
    logout(client)

    login(client, ADMISSION)
    admission = upload(client, ADM, admission_bytes(2), "new.xlsx").json()["file_id"]
    client.post(RUNS, json={"admission_file_id": admission})
    worker.run_one()

    pairs = _queue(client)["pairs"]
    same = {p["blacklist_name"]: p for p in pairs if p["admission_name"] == p["blacklist_name"]}
    detail = client.get(f"{PAIRS}/{same['Person 1']['pair_key']}").json()
    assert detail["list_type"] == "grey"
    assert detail["listing"] == {
        "spoc_reference": "4417",
        "created_by": "A. Owner",
        "created_date": "2026-03-01",
        "last_modified_by": "B. Owner",
        "last_modified_date": "2026-04-02 15:30",
        "reason": "Fee default",
        "comments": "Cleared in part",
        "campus": "Bengaluru",
    }
    blank = client.get(f"{PAIRS}/{same['Person 2']['pair_key']}").json()
    assert set(blank["listing"].values()) == {None}


def _score(client, people, name="next.xlsx") -> int:
    """Upload `people` -- (prefix, number) pairs -- as the applicant file,
    replacing the current one, and score it. Returns the run id."""
    return _score_bytes(client, applicants_bytes(people), name)


def _score_bytes(client, content: bytes, name: str) -> int:
    from api import worker

    file_id = upload(client, ADM, content, name).json()["file_id"]
    job = client.post(RUNS, json={"admission_file_id": file_id}).json()
    worker.run_one()
    return client.get(f"/api/jobs/{job['job_id']}").json()["run_id"]


def _by_applicant(client) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for pair in _queue(client)["pairs"]:
        out.setdefault(pair["applicant_key"], []).append(pair)
    return out


def test_a_replacement_file_keeps_reviews_scores_new_people_and_drops_the_rest(client):
    first = _completed_run(client)  # U00001-U00004
    # Each applicant's top match only: it is with their own classified
    # record, so its key is theirs alone. Their other matches share keys
    # with each other's (the pair_key order issue), which is not under test.
    before = _by_applicant(client)
    assert _decide(client, before["U00002"][0]["pair_key"], "not_match").status_code == 200
    assert _decide(client, before["U00001"][0]["pair_key"], "match").status_code == 200
    before = _by_applicant(client)

    # U00001 left out, U00002-U00004 unchanged, U00005 new.
    second = _score(client, [("U", i) for i in range(2, 6)])
    after = _by_applicant(client)

    assert "U00001" not in after
    assert "U00005" in after and {p["run_id"] for p in after["U00005"]} == {second}
    # Unchanged applicants are not scored again, and their reviews stand.
    assert {p["run_id"] for p in after["U00002"]} == {first}
    assert after["U00002"][0]["verdict"] == "not_match"
    assert {p["run_id"] for p in after["U00003"]} == {first}
    # A removed applicant's pair cannot be opened from the queue...
    gone = before["U00001"][0]["pair_key"]
    assert client.get(f"{PAIRS}/{gone}").status_code == 404
    # ...nor is it in the results download.
    # (A 404 means nobody is fully reviewed, which also leaves U00001 out.)
    results = client.get("/api/review/results")
    assert results.status_code == 404 or b"U00001" not in results.content

    # Back in a later file, unchanged: their review comes back with them.
    _score(client, [("U", i) for i in range(1, 6)], "again.xlsx")
    back = _by_applicant(client)
    assert back["U00001"][0]["verdict"] == "match"
    assert {p["run_id"] for p in back["U00001"]} == {first}


def test_the_latest_upload_tags_new_and_updated_applicants(client):
    first = _completed_run(client)  # U00001-U00004
    queue = _queue(client)
    assert queue["latest_run_id"] == first
    # The first upload: everyone is new.
    assert {p["change"] for p in queue["pairs"]} == {"new"}

    # U00002 corrected, U00005 and U00009 added (U00009 matches nobody).
    rows = [
        [f"U{i:05d}", f"Person {i}", f"Father {i}", "01/01/1990", f"94472813{i:02d}"]
        for i in range(1, 6)
    ]
    rows[1][4] = "9447281399"
    rows.append(["U00009", "Zzyzx Qwerty", "Nobody", "02/02/2002", "9000000009"])
    second = _score_bytes(
        client,
        workbook_bytes(["user_id", "full_name", "father_name", "dob", "mobile"], rows),
        "next.xlsx",
    )
    queue = _queue(client)
    assert queue["latest_run_id"] == second
    change = {p["applicant_key"]: p["change"] for p in queue["pairs"]}
    assert change["U00001"] is None and change["U00003"] is None
    assert change["U00002"] == "updated"
    assert change["U00005"] == "new"
    unmatched = {u["applicant_key"]: u["change"] for u in queue["unmatched"]}
    assert unmatched["U00009"] == "new"


def test_a_changed_applicant_in_a_replacement_file_is_reviewed_again(client):
    _completed_run(client)
    _decide(client, _by_applicant(client)["U00002"][0]["pair_key"], "not_match")

    rows = [
        [f"U{i:05d}", f"Person {i}", f"Father {i}", "01/01/1990", f"94472813{i:02d}"]
        for i in range(1, 5)
    ]
    rows[1][4] = "9447281399"  # U00002's mobile corrected
    second = _score_bytes(
        client,
        workbook_bytes(["user_id", "full_name", "father_name", "dob", "mobile"], rows),
        "corrected.xlsx",
    )

    pairs = _by_applicant(client)["U00002"]
    assert {p["run_id"] for p in pairs} == {second}
    assert {p["verdict"] for p in pairs} == {None}
    detail = client.get(f"{PAIRS}/{pairs[0]['pair_key']}").json()
    assert detail["previous"]["changes"] == [
        {"field": "mobile", "before": "9447281302", "after": "9447281399"}
    ]


def test_listing_columns_are_read_from_the_classified_file_only():
    from namematch.excel import detect_columns

    headers = ["ID", "Name", "SPOC Reference", "Created By", "Created Date",
               "Last Modified By", "Last Modified Date", "Reason", "Comments", "Campus",
               "Blacklist"]
    mapping = detect_columns(headers, listing=True)
    assert mapping["id"] == "ID" and mapping["name"] == "Name"
    assert mapping["list_type"] == "Blacklist"
    assert {key: mapping[key] for key in (
        "spoc_reference", "created_by", "created_date", "last_modified_by",
        "last_modified_date", "reason", "comments", "campus",
    )} == dict(zip(
        ("spoc_reference", "created_by", "created_date", "last_modified_by",
         "last_modified_date", "reason", "comments", "campus"),
        headers[2:10],
    ))
    # On an admission file they are ordinary extra columns.
    assert not {"reason", "comments", "campus"} & set(detect_columns(headers))


def test_every_match_for_an_applicant_is_listed_under_one_applicant_key(client):
    from api import worker
    from test_api_runs import BL

    login(client, OWNER)
    # Person 1 is on the classified list twice: once exactly, once with a
    # different mobile -- about 20 points behind, which the old 10-point
    # runner-up margin would have hidden.
    classified = workbook_bytes(
        ["Sl No", "Name of Person", "Father's Name", "Date of Birth", "Mobile No"],
        [
            [1, "Person 1", "Father 1", "01/01/1990", "9447281301"],
            [2, "Person 1", "Father 1", "01/01/1990", "9812345678"],
            [3, "Person 3", "Father 3", "01/01/1990", "9447281303"],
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
    assert len({p["applicant_key"] for p in pairs}) == 1
    assert max(p["total"] for p in pairs) - min(p["total"] for p in pairs) > 10


def test_applicants_with_no_match_are_listed_as_unmatched(client):
    from api import worker
    from test_api_runs import BL

    login(client, OWNER)
    classified = workbook_bytes(
        ["Sl No", "Name of Person", "Father's Name", "Date of Birth", "Mobile No"],
        [[1, "Person 1", "Father 1", "01/01/1990", "9447281301"]],
    )
    file_id = upload(client, BL, classified, "classified.xlsx").json()["file_id"]
    client.post(f"{BL}/{file_id}/activate")
    logout(client)

    login(client, ADMISSION)
    admissions = workbook_bytes(
        ["user_id", "full_name", "father_name", "dob", "mobile"],
        [
            ["U00001", "Person 1", "Father 1", "01/01/1990", "9447281301"],
            ["U00002", "Zarina Thakur", "Iqbal Thakur", "17/08/2004", "8123004567"],
        ],
    )
    admission = upload(client, ADM, admissions, "new.xlsx").json()["file_id"]
    client.post(RUNS, json={"admission_file_id": admission})
    worker.run_one()

    queue = _queue(client)
    matched = {p["applicant_key"] for p in queue["pairs"]}
    unmatched = queue["unmatched"]
    assert [u["admission_name"] for u in unmatched] == ["Zarina Thakur"]
    assert unmatched[0]["applicant_key"] not in matched
    assert unmatched[0]["admission_key"] == "U00002"
    assert unmatched[0]["fields"]["father"] == "Iqbal Thakur"
    # Nothing to review, so nothing counted.
    assert queue["total"] == len(queue["pairs"])


def test_results_list_reviewed_applicants_one_row_each(client):
    import datetime as dt
    import io

    from openpyxl import load_workbook

    _completed_run(client)
    pairs = _queue(client)["pairs"]
    unmatched = _queue(client)["unmatched"]

    # Nothing decided yet: only the No Match applicants, or nothing at all.
    early = client.get("/api/review/results")
    if unmatched:
        assert early.status_code == 200
        rows = list(load_workbook(io.BytesIO(early.content))["Applicants"].iter_rows(min_row=2, values_only=True))
        assert {row[4] for row in rows} == {"No Match- BL Check Passed"}
    else:
        assert early.status_code == 404

    # Fail the first match, pass the rest; the first gets a note, then a newer one.
    for index, pair in enumerate(pairs):
        verdict = "match" if index == 0 else "not_match"
        assert _decide(client, pair["pair_key"], verdict, "first look" if index == 0 else "different person").status_code == 200
    assert _decide(client, pairs[0]["pair_key"], "match", "same DOB and mobile").status_code == 200

    response = client.get("/api/review/results")
    assert response.status_code == 200, response.text
    book = load_workbook(io.BytesIO(response.content))
    assert book.sheetnames == ["Applicants", "Matches"]

    sheet = book["Applicants"]
    header = [cell.value for cell in sheet[1]]
    assert header[3:5] == ["Review Outcome", "Comments"]
    applicants = list(sheet.iter_rows(min_row=2, values_only=True))
    assert len(applicants) == len({p["applicant_key"] for p in pairs}) + len(_queue(client)["unmatched"])
    by_name = {row[0]: row for row in applicants}
    assert by_name[pairs[0]["admission_name"]][3:5] == ("Fail", "same DOB and mobile")
    assert {row[3] for row in applicants} <= {"Pass", "Fail"}
    # One row per applicant per match. pair_key ignores which side is which,
    # so here -- where each applicant's data equals a classified record's --
    # applicant 1 against record 2 shares a key with applicant 2 against
    # record 1, and the queue lists that key once. Both are still matches of
    # their own applicant, and both are listed.
    matches = list(book["Matches"].iter_rows(min_row=2, values_only=True))
    assert {(p["admission_name"], p["blacklist_name"]) for p in pairs} <= {
        (row[0], row[3]) for row in matches
    }
    assert len(matches) == len({(row[1], row[3], row[4]) for row in matches})
    assert ("review.results", "ok") in audit_actions(client)

    # A date range keeps applicants finished in it, and drops No Match.
    from namematch import clock

    today = clock.now().date().isoformat()  # the review day is the IST day
    ranged = client.get("/api/review/results", params={"from": today, "to": today})
    assert ranged.status_code == 200, ranged.text
    assert f"applicant_results_{today}_to_{today}.xlsx" in ranged.headers["content-disposition"]
    rows = list(load_workbook(io.BytesIO(ranged.content))["Applicants"].iter_rows(min_row=2, values_only=True))
    assert len(rows) == len({p["applicant_key"] for p in pairs})
    assert {row[8] for row in rows} == {today}  # Reviewed on

    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    assert client.get("/api/review/results", params={"from": tomorrow}).status_code == 404
    assert ("review.results", "error") in audit_actions(client)
    assert client.get("/api/review/results", params={"from": tomorrow, "to": today}).status_code == 422
    assert client.get("/api/review/results", params={"from": "03/11/2026"}).status_code == 422


def test_bulk_pass_leaves_blacklist_matches_when_the_flag_is_off(client, monkeypatch):
    from api.config import settings as settings_fn

    monkeypatch.setenv("NAMEMATCH_BULK_PASS_BLACKLIST", "0")
    settings_fn.cache_clear()
    _completed_run(client)
    pairs = _queue(client)["pairs"]
    low_black = [p for p in pairs if p["bucket"] == "low" and p["list_type"] == "black"]
    keys = [p["pair_key"] for p in low_black]
    if not keys:
        return
    body = client.post("/api/review/bulk-pass", json={"pair_keys": keys}).json()
    assert body["passed"] == []
    assert set(body["skipped"].values()) == {"blacklist"}
    assert all(p["verdict"] is None for p in _queue(client)["pairs"] if p["pair_key"] in keys)


def test_bulk_pass_passes_only_undecided_low_matches(client):
    # The fixture's classified list is all Blacklist: covered by default.
    _completed_run(client)
    pairs = _queue(client)["pairs"]
    low = [p for p in pairs if p["bucket"] == "low"]
    others = [p for p in pairs if p["bucket"] != "low"]
    # A Low match someone already failed must survive a bulk Pass.
    failed = low[:1]
    for pair in failed:
        assert _decide(client, pair["pair_key"], "match").status_code == 200

    keys = [p["pair_key"] for p in pairs] + ["0" * 40]
    response = client.post("/api/review/bulk-pass", json={"pair_keys": keys})
    assert response.status_code == 200, response.text
    body = response.json()
    assert sorted(body["passed"]) == sorted(p["pair_key"] for p in low[1:])
    assert body["skipped"]["0" * 40] == "not_found"
    for pair in others:
        assert body["skipped"][pair["pair_key"]] == "not_low"
    for pair in failed:
        assert body["skipped"][pair["pair_key"]] == "decided"

    verdicts = {p["pair_key"]: p["verdict"] for p in _queue(client)["pairs"]}
    assert all(verdicts[p["pair_key"]] == "not_match" for p in low[1:])
    assert all(verdicts[p["pair_key"]] == "match" for p in failed)
    assert all(verdicts[p["pair_key"]] is None for p in others)
    assert ("review.bulk_pass", "ok") in audit_actions(client)

    assert client.post("/api/review/bulk-pass", json={"pair_keys": []}).status_code == 422
    assert ("review.bulk_pass", "error") in audit_actions(client)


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
        "run_id": None, "latest_run_id": None, "total": 0, "decided": 0,
        "resume_position": 1, "pairs": [], "unmatched": [], "classified_lost": [],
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
