"""Dates of birth: read day-first only, and checked on upload.

Both teams enter dates as dd-mm-yyyy. A date the matcher cannot read is not
guessed month-first; it is reported back to the uploader by Excel row
number, as a warning -- the upload is accepted either way.
"""

from __future__ import annotations

import datetime as dt

from conftest import ADMISSION, OWNER, login, upload, workbook_bytes
from test_api_runs import ADM, BL

from namematch.normalise import normalise_dob

BL_HEADERS = ["Sl No", "Name of Person", "Father's Name", "Date of Birth", "Mobile No"]
ADM_HEADERS = ["Admission ID", "full_name", "father_name", "dob", "mobile"]


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def test_numeric_dates_are_read_day_first():
    for raw in ("05-03-1990", "05/03/1990", "05.03.1990", "5-3-1990"):
        assert normalise_dob(raw).date == dt.date(1990, 3, 5), raw


def test_a_month_first_date_is_unreadable_not_guessed():
    # Under the old month-first fallback this was quietly 13 May 1990.
    part = normalise_dob("05/13/1990")
    assert part.date is None
    assert part.parse_failed


def test_two_digit_years_are_unreadable():
    # "%y" would have put this in 2060.
    part = normalise_dob("05-03-60")
    assert part.date is None
    assert part.parse_failed


def test_unambiguous_forms_are_still_read():
    assert normalise_dob("1990-03-05").date == dt.date(1990, 3, 5)
    assert normalise_dob("1990-03-05 00:00:00").date == dt.date(1990, 3, 5)
    assert normalise_dob("05-Mar-1990").date == dt.date(1990, 3, 5)
    assert normalise_dob(dt.datetime(1990, 3, 5)).date == dt.date(1990, 3, 5)


# ---------------------------------------------------------------------------
# Upload check
# ---------------------------------------------------------------------------


def _problems(check: dict) -> dict[str, dict]:
    return {p["kind"]: p for p in check["problems"]}


def test_a_clean_file_reports_no_problems(client):
    login(client, ADMISSION)
    data = workbook_bytes(
        ADM_HEADERS,
        [
            ["U00001", "Person 1", "Father 1", "05-03-1990", "9447281301"],
            ["U00002", "Person 2", "Father 2", dt.datetime(1991, 7, 21), "9447281302"],
            ["U00003", "Person 3", "Father 3", None, "9447281303"],
        ],
    )
    response = upload(client, ADM, data, "clean.xlsx")
    assert response.status_code == 201, response.text
    check = response.json()["date_check"]
    assert check["column"] == "dob"
    assert check["checked"] == 2
    assert check["blank"] == 1
    assert check["problems"] == []


def test_bad_dates_are_reported_by_excel_row_and_the_upload_is_accepted(client):
    login(client, ADMISSION)
    future = (dt.date.today() + dt.timedelta(days=400)).strftime("%d-%m-%Y")
    data = workbook_bytes(
        ADM_HEADERS,
        [
            ["U00001", "Person 1", "Father 1", "05-03-1990", "9447281301"],  # row 2
            ["U00002", "Person 2", "Father 2", "05/13/1990", "9447281302"],  # row 3
            [None, None, None, None, None],  # row 4: blank, dropped
            ["U00004", "Person 4", "Father 4", "not known", "9447281304"],  # row 5
            ["U00005", "Person 5", "Father 5", future, "9447281305"],  # row 6
            ["U00006", "Person 6", "Father 6", "01-01-1850", "9447281306"],  # row 7
        ],
    )
    response = upload(client, ADM, data, "messy.xlsx")
    assert response.status_code == 201, response.text
    problems = _problems(response.json()["date_check"])

    # Row numbers are Excel's: the blank row 4 does not shift the ones after.
    assert problems["unreadable"] == {"kind": "unreadable", "count": 2, "rows": [3, 5]}
    assert problems["future"]["rows"] == [6]
    assert problems["too_early"]["rows"] == [7]

    # The report is kept with the file, so it is there on the next visit.
    listed = client.get(ADM).json()[0]
    assert _problems(listed["date_check"]) == problems


def test_the_report_names_rows_never_cell_contents(client):
    login(client, ADMISSION)
    data = workbook_bytes(
        ADM_HEADERS,
        [["U00001", "Person 1", "Father 1", "sometime in 1990", "9447281301"]],
    )
    check = upload(client, ADM, data, "x.xlsx").json()["date_check"]
    assert "sometime" not in str(check)


def test_long_row_lists_are_capped_but_counted_in_full(client):
    from api.uploads import DATE_CHECK_MAX_ROWS

    login(client, ADMISSION)
    n = DATE_CHECK_MAX_ROWS + 5
    data = workbook_bytes(
        ADM_HEADERS,
        [[f"U{i:05d}", f"Person {i}", f"Father {i}", "bad", f"94472813{i:02d}"] for i in range(n)],
    )
    problem = _problems(upload(client, ADM, data, "x.xlsx").json()["date_check"])["unreadable"]
    assert problem["count"] == n
    assert len(problem["rows"]) == DATE_CHECK_MAX_ROWS


def test_the_classified_file_is_checked_too(client):
    login(client, OWNER)
    data = workbook_bytes(
        BL_HEADERS,
        [
            [1, "Person 1", "Father 1", "05-03-1990", "9447281301"],
            [2, "Person 2", "Father 2", "03/25/1990", "9447281302"],
        ],
    )
    response = upload(client, BL, data, "list.xlsx")
    assert response.status_code == 201, response.text
    check = response.json()["date_check"]
    assert check["column"] == "Date of Birth"
    assert _problems(check)["unreadable"]["rows"] == [3]


def test_a_file_without_a_date_column_says_so(client):
    login(client, OWNER)
    data = workbook_bytes(
        ["Sl No", "Name of Person", "Father's Name"],
        [[1, "Person 1", "Father 1"]],
    )
    response = upload(client, BL, data, "nodob.xlsx")
    assert response.status_code == 201, response.text
    assert response.json()["date_check"]["column"] is None
