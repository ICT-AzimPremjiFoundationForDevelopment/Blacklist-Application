"""The access-control boundary.

This is the part of the design that cannot be retrofitted, so it is the part
with tests. Everything here asserts on the HTTP response, not on the helper
functions, because the response is what a browser or a script actually gets.
"""

from __future__ import annotations

from conftest import (
    ADMISSION,
    ADMISSION_2,
    BOTH,
    NO_ROLE,
    OWNER,
    admission_bytes,
    audit_actions,
    blacklist_bytes,
    login,
    logout,
    review_workbook_bytes,
    upload,
    workbook_bytes,
)

BL = "/api/blacklist-files"
ADM = "/api/admission-files"


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def test_health_needs_no_session(client):
    assert client.get("/api/health").status_code == 200


def test_every_file_endpoint_refuses_an_anonymous_caller(client):
    for method, path in [
        ("get", "/api/auth/me"),
        ("get", BL),
        ("get", ADM),
        ("post", BL),
        ("post", ADM),
        ("get", f"{BL}/1/download"),
        ("get", f"{ADM}/1/download"),
        ("get", f"{BL}/1/preview"),
        ("post", f"{BL}/1/activate"),
        ("delete", f"{BL}/1"),
        ("delete", f"{ADM}/1"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 401, f"{method.upper()} {path} -> {response.status_code}"


def test_authenticated_but_no_group_is_refused(client):
    response = client.post("/api/auth/callback", headers=NO_ROLE)
    assert response.status_code == 403
    assert "not a member of either application group" in response.text
    # Refused logins are recorded; an account repeatedly trying to get in is
    # exactly what the log is for.
    assert ("auth.login", "denied") in audit_actions(client)


def test_unknown_role_name_is_rejected_loudly(client):
    response = client.post(
        "/api/auth/callback",
        headers={"X-Dev-Email": "x@example.org", "X-Dev-Roles": "Blacklist Owners"},
    )
    assert response.status_code == 400
    assert "unknown role" in response.text.lower()


def test_me_reports_the_acting_role_and_the_entitlement_separately(client):
    login(client, BOTH)
    body = client.get("/api/auth/me").json()
    assert body["email"] == "both@example.org"
    # Entitled to both, acting as neither until asked.
    assert body["roles"] == []
    assert body["available_roles"] == ["Admission Team", "Blacklist Owner"]
    assert body["role_choice_required"] is True


def test_logout_revokes_the_session(client):
    login(client, OWNER)
    assert client.get("/api/auth/me").status_code == 200
    logout(client)
    assert client.get("/api/auth/me").status_code == 401


def test_a_tampered_cookie_is_rejected(client):
    login(client, OWNER)
    client.cookies.set("nm_session", "forged-session-id")
    assert client.get("/api/auth/me").status_code == 401


# ---------------------------------------------------------------------------
# Blacklist files: Blacklist Owner only
# ---------------------------------------------------------------------------


def test_owner_can_upload_and_list_blacklist(client):
    login(client, OWNER)
    created = upload(client, BL, blacklist_bytes(5), "list.xlsx")
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["kind"] == "blacklist"
    assert body["row_count"] == 5
    # The only classified file, so it is the active one without being asked.
    assert body["is_active"] is True
    assert len(body["sha256"]) == 64

    listed = client.get(BL).json()
    assert [row["file_id"] for row in listed] == [body["file_id"]]


def test_admission_team_cannot_touch_blacklist_files(client):
    login(client, OWNER)
    file_id = upload(client, BL, blacklist_bytes(), "list.xlsx").json()["file_id"]
    logout(client)

    login(client, ADMISSION)
    assert upload(client, BL, blacklist_bytes(), "list.xlsx").status_code == 403
    assert client.get(BL).status_code == 403
    assert client.get(f"{BL}/{file_id}/download").status_code == 403
    assert client.get(f"{BL}/{file_id}/preview").status_code == 403
    assert client.post(f"{BL}/{file_id}/activate").status_code == 403


def test_owner_cannot_touch_admission_files(client):
    login(client, ADMISSION)
    file_id = upload(client, ADM, admission_bytes(), "new.xlsx").json()["file_id"]
    logout(client)

    login(client, OWNER)
    assert upload(client, ADM, admission_bytes(), "new.xlsx").status_code == 403
    assert client.get(ADM).status_code == 403
    assert client.get(f"{ADM}/{file_id}/download").status_code == 403
    assert client.get(f"{ADM}/{file_id}/preview").status_code == 403


def test_an_upload_replaces_the_classified_file_and_is_active_at_once(client):
    login(client, OWNER)
    first = upload(client, BL, blacklist_bytes(3), "v1.xlsx").json()["file_id"]
    second = upload(client, BL, blacklist_bytes(4), "v2.xlsx").json()

    assert second["is_active"] is True
    listed = client.get(BL).json()
    assert [(row["file_id"], row["is_active"]) for row in listed] == [
        (second["file_id"], True)
    ]
    # The replaced file is gone from every lookup, as after a delete.
    assert client.get(f"{BL}/{first}/download").status_code == 404
    assert ("blacklist.upload", "ok") in audit_actions(client)


def test_the_classified_file_cannot_be_replaced_while_a_run_is_scoring(client):
    login(client, OWNER)
    current = upload(client, BL, blacklist_bytes(3), "v1.xlsx").json()["file_id"]
    logout(client)
    login(client, ADMISSION)
    admission = upload(client, ADM, admission_bytes(), "new.xlsx").json()["file_id"]
    assert client.post("/api/runs", json={"admission_file_id": admission}).status_code == 202
    logout(client)

    login(client, OWNER)
    response = upload(client, BL, blacklist_bytes(4), "v2.xlsx")
    assert response.status_code == 409
    assert "screening is still in progress" in response.text
    assert [row["file_id"] for row in client.get(BL).json()] == [current]


def test_the_admission_team_is_told_which_version_is_active_and_nothing_more(client):
    login(client, ADMISSION)
    assert client.get("/api/blacklist-status").json() == {"active": None}
    logout(client)

    login(client, OWNER)
    first = upload(client, BL, blacklist_bytes(3), "v1.xlsx").json()["file_id"]
    logout(client)

    login(client, ADMISSION)
    status = client.get("/api/blacklist-status")
    assert status.status_code == 200
    active = status.json()["active"]
    assert active["version"] == first
    assert active["row_count"] == 3
    assert set(active) == {"version", "activated_at", "row_count"}
    logout(client)

    # A new upload replaces it, and that is the change they are told about.
    login(client, OWNER)
    second = upload(client, BL, blacklist_bytes(4), "v2.xlsx").json()["file_id"]
    logout(client)
    login(client, ADMISSION)
    changed = client.get("/api/blacklist-status").json()["active"]
    assert changed["version"] == second
    assert changed["activated_at"] >= active["activated_at"]


def test_download_returns_the_bytes_that_were_uploaded(client):
    login(client, OWNER)
    payload = blacklist_bytes(7)
    file_id = upload(client, BL, payload, "list.xlsx").json()["file_id"]
    response = client.get(f"{BL}/{file_id}/download")
    assert response.status_code == 200
    assert response.content == payload


def test_preview_survives_the_messy_values_real_workbooks_contain(client):
    """Blanks, dates and Excel-numeric mobiles all broke this once.

    The synthetic fixtures were uniformly typed, so the first run against the
    real sample_list.xlsx was what produced `ValueError: Out of range float
    values are not JSON compliant: nan` from a blank in a numeric column.
    """
    import datetime as dt

    login(client, OWNER)
    data = workbook_bytes(
        ["Sl No", "Name of Person", "Date of Birth", "Mobile No", "Gender"],
        [
            # A blank in an otherwise-numeric column -> NaN
            [1, "Has No Mobile", dt.datetime(1990, 1, 1), None, "F"],
            # Excel stores a long number as a float
            [2, "Numeric Mobile", None, 9447281376, None],
            # Every optional field missing
            [3, "Sparse", None, None, None],
        ],
    )
    file_id = upload(client, BL, data, "messy.xlsx").json()["file_id"]

    response = client.get(f"{BL}/{file_id}/preview")
    assert response.status_code == 200, response.text
    rows = response.json()["rows"]
    assert rows[0]["Mobile No"] is None
    assert rows[0]["Date of Birth"].startswith("1990-01-01")
    assert rows[1]["Mobile No"] == 9447281376
    assert rows[2]["Date of Birth"] is None
    assert rows[2]["Gender"] is None
    # No NaN survived into the payload.
    assert "NaN" not in response.text


def test_preview_is_capped_and_does_not_become_a_bulk_export(client):
    login(client, OWNER)
    file_id = upload(client, BL, blacklist_bytes(120), "list.xlsx").json()["file_id"]
    body = client.get(f"{BL}/{file_id}/preview?limit=1000").json()
    assert len(body["rows"]) == 50
    assert body["row_count"] == 120
    assert body["truncated"] is True


# ---------------------------------------------------------------------------
# Admission files: own uploads only
# ---------------------------------------------------------------------------


def test_a_team_member_sees_only_their_own_admission_files(client):
    login(client, ADMISSION)
    mine = upload(client, ADM, admission_bytes(2), "mine.xlsx").json()["file_id"]
    logout(client)

    login(client, ADMISSION_2)
    theirs = upload(client, ADM, admission_bytes(3), "theirs.xlsx").json()["file_id"]
    assert [row["file_id"] for row in client.get(ADM).json()] == [theirs]

    # 404 rather than 403, so one member cannot probe which ids another holds.
    assert client.get(f"{ADM}/{mine}/download").status_code == 404
    assert client.get(f"{ADM}/{mine}/preview").status_code == 404
    assert client.delete(f"{ADM}/{mine}").status_code == 404


# ---------------------------------------------------------------------------
# Deleting an upload made by mistake
# ---------------------------------------------------------------------------


def test_a_deleted_admission_file_drops_out_of_the_list(client):
    login(client, ADMISSION)
    wrong = upload(client, ADM, admission_bytes(3), "wrong.xlsx").json()["file_id"]

    assert client.delete(f"{ADM}/{wrong}").status_code == 204
    assert client.get(ADM).json() == []
    assert client.get(f"{ADM}/{wrong}/preview").status_code == 404
    # Gone is gone: a second delete finds nothing.
    assert client.delete(f"{ADM}/{wrong}").status_code == 404


def test_deleting_the_active_blacklist_leaves_none_active(client):
    login(client, OWNER)
    file_id = upload(client, BL, blacklist_bytes(), "list.xlsx").json()["file_id"]
    client.post(f"{BL}/{file_id}/activate")

    assert client.delete(f"{BL}/{file_id}").status_code == 204
    assert client.get(BL).json() == []
    logout(client)

    # Runs are refused, saying why, until another version is made active.
    login(client, ADMISSION)
    admission = upload(client, ADM, admission_bytes(), "new.xlsx").json()["file_id"]
    response = client.post("/api/runs", json={"admission_file_id": admission})
    assert response.status_code == 409
    assert "No classified list is available" in response.text


def test_neither_role_can_delete_the_others_files(client):
    login(client, OWNER)
    bl = upload(client, BL, blacklist_bytes(), "list.xlsx").json()["file_id"]
    logout(client)
    login(client, ADMISSION)
    adm = upload(client, ADM, admission_bytes(), "new.xlsx").json()["file_id"]

    assert client.delete(f"{BL}/{bl}").status_code == 403
    logout(client)
    login(client, OWNER)
    assert client.delete(f"{ADM}/{adm}").status_code == 403


def test_the_same_file_can_be_uploaded_again_after_it_was_deleted(client):
    """stored_key is unique, so the deleted row is brought back, not duplicated."""
    login(client, ADMISSION)
    payload = admission_bytes(3)
    first = upload(client, ADM, payload, "a.xlsx").json()["file_id"]
    client.delete(f"{ADM}/{first}")

    again = upload(client, ADM, payload, "b.xlsx")
    assert again.status_code == 201, again.text
    listed = client.get(ADM).json()
    assert [(row["file_id"], row["original_name"]) for row in listed] == [(first, "b.xlsx")]


def test_a_delete_is_audited(client):
    login(client, ADMISSION)
    file_id = upload(client, ADM, admission_bytes(), "new.xlsx").json()["file_id"]
    client.delete(f"{ADM}/{file_id}")
    assert ("admission.delete", "ok") in audit_actions(client)


# ---------------------------------------------------------------------------
# One role at a time
#
# Blacklist Owner and Admission Team are kept separate. The Admission Team
# adjudicates matches, so a person holding both at once could add a blacklist
# entry, upload an admission, and adjudicate the match against their own entry
# with no second pair of eyes.
# ---------------------------------------------------------------------------


def test_entitlement_to_both_roles_grants_neither_until_one_is_chosen(client):
    response = client.post("/api/auth/callback", headers=BOTH)
    assert response.status_code == 200
    assert response.json()["roles"] == []
    assert response.json()["role_choice_required"] is True

    # The session identifies them but can do nothing.
    assert client.get("/api/auth/me").status_code == 200
    assert upload(client, BL, blacklist_bytes(), "l.xlsx").status_code == 403
    assert upload(client, ADM, admission_bytes(), "n.xlsx").status_code == 403
    assert client.get(BL).status_code == 403
    assert client.get(ADM).status_code == 403


def test_choosing_a_role_grants_that_one_and_not_the_other(client):
    login(client, BOTH, acting_as="Blacklist Owner")
    assert upload(client, BL, blacklist_bytes(), "l.xlsx").status_code == 201
    assert upload(client, ADM, admission_bytes(), "n.xlsx").status_code == 403
    assert client.get(ADM).status_code == 403


def test_the_role_can_be_changed_and_the_grant_moves_with_it(client):
    login(client, BOTH, acting_as="Blacklist Owner")
    assert upload(client, BL, blacklist_bytes(), "l.xlsx").status_code == 201

    switched = client.post("/api/auth/select-role", json={"role": "Admission Team"})
    assert switched.status_code == 200
    assert switched.json()["roles"] == ["Admission Team"]

    assert upload(client, ADM, admission_bytes(), "n.xlsx").status_code == 201
    assert upload(client, BL, blacklist_bytes(), "l2.xlsx").status_code == 403


def test_a_single_role_user_is_acting_immediately(client):
    body = client.post("/api/auth/callback", headers=OWNER).json()
    assert body["roles"] == ["Blacklist Owner"]
    assert body["available_roles"] == ["Blacklist Owner"]
    assert body["role_choice_required"] is False
    assert client.get(BL).status_code == 200


def test_a_role_the_directory_did_not_grant_is_refused(client):
    login(client, ADMISSION)
    response = client.post("/api/auth/select-role", json={"role": "Blacklist Owner"})
    assert response.status_code == 403
    assert "not a member of" in response.text
    # And the refusal did not quietly change what the session can do.
    assert client.get(BL).status_code == 403
    assert client.get(ADM).status_code == 200


def test_an_unknown_role_name_is_rejected(client):
    login(client, ADMISSION)
    assert (
        client.post("/api/auth/select-role", json={"role": "Administrator"}).status_code
        == 422
    )
    assert client.post("/api/auth/select-role", json={}).status_code == 422


def test_selecting_a_role_needs_a_session(client):
    assert (
        client.post(
            "/api/auth/select-role", json={"role": "Admission Team"}
        ).status_code
        == 401
    )


def test_changing_role_is_audited(client):
    login(client, BOTH, acting_as="Blacklist Owner")
    client.post("/api/auth/select-role", json={"role": "Admission Team"})

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from api.deps import engine
    from api.models import AuditLog

    with Session(engine()) as session:
        rows = session.scalars(
            select(AuditLog)
            .where(AuditLog.action == "auth.select_role")
            .order_by(AuditLog.audit_id)
        ).all()
    assert [r.outcome for r in rows] == ["ok", "ok"]
    # Moving between the two roles is never silent: the row says which way.
    assert '"acting_as": "Admission Team"' in rows[1].detail_json
    assert '"previous": "Blacklist Owner"' in rows[1].detail_json


def test_a_refused_role_choice_is_audited_as_a_denial(client):
    login(client, ADMISSION)
    client.post("/api/auth/select-role", json={"role": "Blacklist Owner"})
    assert ("auth.select_role", "denied") in audit_actions(client)


# ---------------------------------------------------------------------------
# Upload validation
# ---------------------------------------------------------------------------


def test_non_spreadsheet_is_refused(client):
    login(client, OWNER)
    assert upload(client, BL, b"not a workbook", "notes.txt").status_code == 415


def test_empty_file_is_refused(client):
    login(client, OWNER)
    assert upload(client, BL, b"", "empty.xlsx").status_code == 422


def test_xlsx_extension_with_junk_content_is_refused(client):
    login(client, OWNER)
    response = upload(client, BL, b"PK\x03\x04 not really a workbook", "fake.xlsx")
    assert response.status_code == 422


def test_header_only_workbook_is_refused(client):
    login(client, OWNER)
    data = workbook_bytes(["Sl No", "Name of Person"], [])
    response = upload(client, BL, data, "headers.xlsx")
    assert response.status_code == 422
    assert "no data rows" in response.text


def test_the_tools_own_review_export_is_refused_as_input(client):
    login(client, OWNER)
    response = upload(client, BL, review_workbook_bytes(), "review_run1.xlsx")
    assert response.status_code == 422
    assert "workbook the tool produced" in response.text


def test_oversized_upload_is_refused(client):
    import secrets

    login(client, OWNER)
    # The cap is 1 MB in the test environment. The cell values have to be
    # incompressible -- xlsx is a zip, and 8000 rows of repeated characters
    # come out at 87 KB.
    big = workbook_bytes(["a"], [[secrets.token_hex(300)] for _ in range(4000)])
    assert len(big) > 1024 * 1024
    assert upload(client, BL, big, "big.xlsx").status_code == 413


def test_identical_bytes_uploaded_twice_are_one_file(client):
    login(client, OWNER)
    payload = blacklist_bytes(4)
    first = upload(client, BL, payload, "a.xlsx").json()["file_id"]
    second = upload(client, BL, payload, "b.xlsx").json()["file_id"]
    assert first == second
    assert len(client.get(BL).json()) == 1


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


def test_every_action_lands_in_the_audit_log(client):
    login(client, OWNER)
    file_id = upload(client, BL, blacklist_bytes(), "list.xlsx").json()["file_id"]
    client.get(f"{BL}/{file_id}/download")
    client.get(f"{BL}/{file_id}/preview")
    client.post(f"{BL}/{file_id}/activate")
    logout(client)

    actions = [action for action, _ in audit_actions(client)]
    assert actions == [
        "auth.login",
        "blacklist.upload",
        # An upload is active at once, and that is recorded as an activation.
        "blacklist.activate",
        "blacklist.download",
        "blacklist.preview",
        "blacklist.activate",
        "auth.logout",
    ]


def test_a_refused_request_is_audited_as_a_denial(client):
    login(client, ADMISSION)
    client.get(BL)

    denials = [
        (action, outcome) for action, outcome in audit_actions(client) if outcome == "denied"
    ]
    assert denials == [("access.denied", "denied")]


def test_the_audit_row_names_the_actor_and_the_target(client):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from api.deps import engine
    from api.models import AuditLog

    login(client, OWNER)
    file_id = upload(client, BL, blacklist_bytes(6), "list.xlsx").json()["file_id"]

    with Session(engine()) as session:
        row = session.scalars(
            select(AuditLog).where(AuditLog.action == "blacklist.upload")
        ).one()
    assert row.actor_email == "owner@example.org"
    assert row.actor_roles == "Blacklist Owner"
    assert row.target_kind == "uploaded_file"
    assert row.target_id == str(file_id)
    assert '"row_count": 6' in row.detail_json
