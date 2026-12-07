"""Times are recorded and shown in India Standard Time, whatever zone the
machine running the app is set to."""

from __future__ import annotations

import datetime as dt

from conftest import ADMISSION, login
from test_api_review import _decide, _queue
from test_api_runs import _completed_run


def test_the_engine_writes_ist_with_its_offset():
    from namematch import clock

    assert clock.ZONE_NAME == "Asia/Kolkata"
    assert clock.now_text().endswith("+05:30")


def test_a_decision_is_timed_in_ist(client):
    _completed_run(client)
    key = _queue(client)["pairs"][0]["pair_key"]
    decided = _decide(client, key, "match").json()["decided_at"]
    assert decided.endswith("+05:30")


def test_api_times_come_back_marked_as_utc(client):
    _completed_run(client)
    job = client.get("/api/jobs").json()[0]
    created = dt.datetime.fromisoformat(job["created_at"].replace("Z", "+00:00"))
    assert created.utcoffset() == dt.timedelta(0)
    upload = client.get("/api/admission-files").json()[0]
    assert dt.datetime.fromisoformat(upload["uploaded_at"].replace("Z", "+00:00")).tzinfo


def test_the_review_day_is_the_ist_day():
    from api.routes.review import _decided_on

    # 20:00 UTC is 01:30 the next morning in India.
    assert _decided_on("2026-11-26T20:00:00+00:00") == dt.date(2026, 11, 27)
    assert _decided_on("2026-11-27T01:30:00+05:30") == dt.date(2026, 11, 27)
    # Older text, with no offset, was written on an IST machine.
    assert _decided_on("2026-11-27T01:30:00") == dt.date(2026, 11, 27)
