"""Tests, and the labelled fixture that doubles as your calibration set.

Add a case to LABELLED_PAIRS every time a reviewer disagrees with the engine.
Over time this becomes both the regression guard and the data you use to
re-fit the weights.

    python -m pytest tests/ -q          # if pytest is installed
    python tests/test_namematch.py      # standalone, no pytest needed
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from namematch.config import MatchConfig  # noqa: E402
from namematch.excel import detect_columns  # noqa: E402
from namematch.normalise import (  # noqa: E402
    Record,
    build_record,
    fold_token,
    normalise_list_type,
    normalise_dob,
    normalise_mobile,
    normalise_name,
)
from namematch.scoring import (  # noqa: E402
    build_token_weights,
    compare_dob,
    compare_mobile,
    compare_names,
    score_pair,
)

CFG = MatchConfig()


# --------------------------------------------------------------------------
# Normalisation: names
# --------------------------------------------------------------------------

FOLD_CASES = [
    ("krishna", "krishnaa", True),
    ("krishna", "krishn", True),
    ("vishwanath", "viswanath", True),
    ("lakshmi", "laxmi", True),
    ("prathap", "pratap", True),
    ("sandhya", "sandya", True),
    ("mukherjee", "mukherji", True),
    ("chandrasekhar", "chandrashekar", True),
    ("ramesh", "rameshwar", False),
    ("karan", "charan", False),
    ("sunil", "anil", False),
    ("ravi", "ravindra", False),
]


def test_folding():
    from namematch.similarity import jaro_winkler

    failures = []
    for left, right, same in FOLD_CASES:
        fl, fr = fold_token(left, CFG), fold_token(right, CFG)
        got = fl == fr
        if same and not got and jaro_winkler(fl, fr) >= CFG.token_sim_floor:
            continue
        if got != same:
            failures.append((left, right, fl, fr, same))
    assert not failures, f"folding mismatches: {failures}"


def test_honorifics_and_relationship_markers_stripped():
    part = normalise_name("Shri Ramesh Kumar S/o Late Suresh")
    assert "shri" not in part.tokens and "late" not in part.tokens
    assert "s" not in part.tokens and "o" not in part.tokens
    assert "ramesh" in part.tokens and "suresh" in part.tokens


def test_muhammad_variants_preserved_not_stripped():
    for variant in ("Md Aslam", "Mohd. Aslam", "Mohammed Aslam", "Muhammad Aslam"):
        assert normalise_name(variant).tokens == ["muhammad", "aslam"], variant


def test_initials_separated():
    part = normalise_name("K. Ramesh")
    assert part.tokens == ["ramesh"] and part.initials == ["k"]


def test_initial_matches_initial():
    a, b = normalise_name("K. Ramesh"), normalise_name("Ramesh K")
    result = compare_names(a, b, build_token_weights([a, b], CFG), CFG)
    assert result.sim > 0.98, (result.sim, result.initial_hits)
    assert ("k", "k") in result.initial_hits


def test_token_order_irrelevant():
    a, b = normalise_name("Ramesh Kumar"), normalise_name("Kumar Ramesh")
    result = compare_names(a, b, build_token_weights([a, b], CFG), CFG)
    assert result.sim > 0.99


# --------------------------------------------------------------------------
# Normalisation: DOB
# --------------------------------------------------------------------------


def test_dob_parsing():
    assert normalise_dob("15/08/1987").date.isoformat() == "1987-08-15"
    assert normalise_dob("1987-08-15").date.isoformat() == "1987-08-15"
    assert normalise_dob("15-Aug-1987").date.isoformat() == "1987-08-15"
    assert normalise_dob("1987").year == 1987 and normalise_dob("1987").year_only
    assert normalise_dob("01/01/1987").is_placeholder
    assert normalise_dob("").date is None
    assert normalise_dob("garbage").parse_failed


def test_dob_tiers():
    cases = [
        ("15/08/1987", "15/08/1987", "exact"),
        ("08/05/1987", "05/08/1987", "transposed"),
        ("15/08/1987", "17/08/1987", "near"),
        ("15/08/1987", "22/11/1987", "year_only"),
        ("01/01/1987", "15/08/1987", "placeholder_year"),
        ("01/01/1987", "01/01/1987", "placeholder_year"),  # equal, but both fillers
        ("15/08/1987", "15/08/1988", "year_off_by_one"),
        ("15/08/1987", "15/08/1995", "none"),
        ("", "15/08/1987", "missing"),
    ]
    for left, right, expected in cases:
        tier, _ = compare_dob(normalise_dob(left), normalise_dob(right))
        assert tier == expected, f"{left} vs {right}: got {tier}, want {expected}"


# --------------------------------------------------------------------------
# Normalisation: mobile
# --------------------------------------------------------------------------


def test_mobile_normalisation():
    for raw in (
        "9886012345", "+91 9886012345", "0988-601-2345", "919886012345",
        "+91-98860-12345", 9886012345, 9886012345.0, " 9886012345 ",
    ):
        part = normalise_mobile(raw)
        assert part.numbers == ["9886012345"], (raw, part.numbers)


def test_mobile_placeholders_discarded():
    """Fillers would otherwise match every other record carrying the same
    filler -- the single most damaging mobile failure mode."""
    for raw in ("9999999999", "1234567890", "0000000000", "9898989898", "8888888888"):
        part = normalise_mobile(raw)
        assert part.is_empty(), raw
        assert part.had_placeholder, raw


def test_mobile_invalid_rejected():
    for raw in ("080-25551234", "12345", "5886012345", "abc"):
        assert normalise_mobile(raw).is_empty(), raw


def test_mobile_multiple_numbers_in_one_cell():
    part = normalise_mobile("9886012345 / 9123456780")
    assert part.numbers == ["9886012345", "9123456780"]
    assert "mobile_multiple" in part.flags()
    tier, _ = compare_mobile(part, normalise_mobile("9123456780"), CFG)
    assert tier == "exact", "best tier across the cross product"


def test_mobile_tiers():
    def tier(left, right):
        return compare_mobile(normalise_mobile(left), normalise_mobile(right), CFG)[0]

    assert tier("9886012345", "9886012345") == "exact"
    assert tier("9886012345", "9886012346") == "typo"   # one digit substituted
    assert tier("9886012345", "9886012354") == "typo"   # adjacent transposition
    assert tier("9886012345", "9123456780") == "differs"
    assert tier("", "9886012345") == "missing"
    assert tier("9999999999", "9999999999") == "missing", "placeholders never match"


# --------------------------------------------------------------------------
# Classified list: Black / Grey
# --------------------------------------------------------------------------


def test_list_type_column_is_detected():
    for header in (
        "List", "List Type", "Blacklist/Greylist", "Black or Grey list",
        "Black or Gray list",
        # The Greylist's earlier name, still read the same.
        "Blacklist/Bluelist", "Black or Blue list",
    ):
        mapping = detect_columns(["Sl No", "Name of Person", header])
        assert mapping.get("list_type") == header, header
        assert mapping["name"] == "Name of Person", header


def test_reservation_category_is_not_a_list_type():
    assert "list_type" not in detect_columns(["Name", "Category"])


def test_list_type_defaults_to_black():
    assert normalise_list_type("Grey") == "grey"
    assert normalise_list_type(" GREY LIST ") == "grey"
    assert normalise_list_type("Gray") == "grey"
    assert normalise_list_type("Greylist") == "grey"
    # The Greylist's earlier name: older classified files still read the same.
    assert normalise_list_type("Blue") == "grey"
    assert normalise_list_type(" BLUE LIST ") == "grey"
    assert normalise_list_type("Black") == "black"
    assert normalise_list_type(None) == "black"
    assert normalise_list_type("gre") == "black", "anything not plainly Grey is Black"


def test_only_the_list_side_carries_a_list_type():
    row = {"name": "Asha", "list_type": "Grey"}
    assert build_record("list", 2, row, CFG).list_type == "grey"
    assert build_record("new", 2, row, CFG).list_type is None
    assert "list_type" not in build_record("list", 2, row, CFG).extra


# --------------------------------------------------------------------------
# Labelled pairs -- the calibration set
# --------------------------------------------------------------------------


def pair(expect, why, a, b):
    return {"expect": expect, "why": why, "a": a, "b": b}


LABELLED_PAIRS = [
    # ---- full records ----------------------------------------------------
    pair("strong", "identical across all five fields",
         dict(name="Ramesh Kumar", father="Suresh Kumar", mother="Sita Devi",
              dob="15/08/1987", mobile="9886012345"),
         dict(name="Ramesh Kumar", father="Suresh Kumar", mother="Sita Devi",
              dob="15/08/1987", mobile="9886012345")),

    pair("strong", "same mobile, name shortened to an initial",
         dict(name="Ramesh Kumar", father="Suresh Kumar", mother="Sita Devi",
              dob="15/08/1987", mobile="+91 98860 12345"),
         dict(name="R. Kumar", father="Suresh Kumar", mother="Sita Devi",
              dob="15/08/1987", mobile="09886012345")),

    pair("strong", "transliteration drift throughout, exact DOB and mobile",
         dict(name="Krishnaa Devi", father="Ramaswamy", mother="Lakshmi",
              dob="03/11/1990", mobile="9845011223"),
         dict(name="Krishna Devi", father="Ramaswami", mother="Laxmi",
              dob="03/11/1990", mobile="9845011223")),

    # ---- the sparse master list: the case this rework is for --------------
    pair("strong", "master list has only name + DOB, and both match exactly",
         dict(name="Vishwanath Rao", father="Narayan Rao", mother="Kamala Bai",
              dob="22/07/1975", mobile="9812345670"),
         dict(name="Viswanath Rao", dob="22/07/1975")),

    pair("medium", "master list has only name + mother: no structured field",
         dict(name="Sunita Devi", father="Ram Prasad", mother="Kamla Devi",
              dob="08/05/1992", mobile="9812345671"),
         dict(name="Sunita Devi", mother="Kamla Devi")),

    pair("medium", "name-only master record: usable, never auto-accepted",
         dict(name="Basavaraj Gowda", father="Shivappa Gowda", mother="Gangamma",
              dob="19/02/1993", mobile="9812345672"),
         dict(name="Basavaraj Gowda")),

    pair("strong", "mother present on both, father only on one",
         dict(name="Anita Kumari", mother="Shanti Devi",
              dob="19/02/1993", mobile="9845099887"),
         dict(name="Anita Kumari", father="Shyam Sundar", mother="Shanti Devi",
              dob="19/02/1993", mobile="9845099887")),

    # ---- mobile behaviour ------------------------------------------------
    pair("strong", "exact mobile carries a weaker name match over the line",
         dict(name="Chandrashekar Hegde", dob="11/09/1982", mobile="9900112233"),
         dict(name="Chandrasekhara Hegde", dob="11/09/1982", mobile="9900112233")),

    # Scores 80: everything but the mobile agrees. High since the High cut-off
    # moved from 85 to above 75 (2026-11-27); it was Medium before.
    pair("strong", "mobile differs: churn is normal, so not a veto on its own",
         dict(name="Manoj Menon", father="Gopal Menon", mother="Radha",
              dob="04/04/1988", mobile="9886012345"),
         dict(name="Manoj Menon", father="Gopal Menon", mother="Radha",
              dob="04/04/1988", mobile="9123456780")),

    pair("strong", "shared mobile plus matching placeholder DOB",
         dict(name="Girish Patil", dob="01/01/1979", mobile="9871122334"),
         dict(name="Girish Patil", dob="01/01/1979", mobile="9871122334")),

    # Found by running against the sample data: this reached `strong` before
    # two identical 01-January dates stopped counting as an exact match.
    # Identical name, fathers who plainly differ, and a DOB that agrees only
    # on year. Lands at about 53 -- Medium since the cut moved to 50
    # (2026-12-02), and the no-structured-evidence cap keeps it out of High.
    pair("medium", "matching 01-Jan placeholders are not structured evidence",
         dict(name="Lakshmi Ansari", father="Ajay Desai", dob="01/01/1986"),
         dict(name="Lakshmi Ansari", father="Sanjay Naidu", dob="01/01/1986")),

    # ---- contradictions --------------------------------------------------
    pair("drop", "gender differs: close to decisive on its own",
         dict(name="Kiran Sharma", father="Mohan Sharma", mother="Usha",
              dob="02/02/1995", mobile="9811111122", gender="M"),
         dict(name="Kiran Sharma", father="Mohan Sharma", mother="Usha",
              dob="02/02/1995", mobile="9811111122", gender="F")),

    # DOB carries 40 of the 100 points (2026-11-30), so a DOB that disagrees
    # costs a lot; it lands at about 56 -- Medium since the cut moved to 50
    # (2026-12-02). Still capped out of High for a human to judge.
    pair("medium", "DOB years far apart but names identical: needs a human",
         dict(name="Ramesh Kumar", father="Suresh Kumar", mother="Sita Devi",
              dob="15/08/1987"),
         dict(name="Ramesh Kumar", father="Suresh Kumar", mother="Sita Devi",
              dob="15/08/1979")),

    pair("drop", "both parents differ: two contradictions outweigh the name",
         dict(name="Rajesh Kumar", father="Mahesh Kumar", mother="Sita Devi",
              dob="10/10/1985"),
         dict(name="Rajesh Kumar", father="Girish Naidu", mother="Pushpa Rao",
              dob="10/10/1985")),

    pair("drop", "DOB gap plus a differing father",
         dict(name="Vijay Nair", father="Suresh Nair", dob="15/08/1987"),
         dict(name="Vijay Nair", father="Rakesh Menon", dob="15/08/1979")),

    # Mobile carries only 10 points against DOB's 40 (2026-11-30), but the
    # exact mobile lifts the veto and lands it at about 56: Medium since the
    # cut moved to 50 (2026-12-02).
    pair("medium", "exact mobile offsets the DOB contradiction: likely a typo",
         dict(name="Deepa Verma", father="Rajesh Verma",
              dob="15/08/1987", mobile="9877654321"),
         dict(name="Deepa Verma", father="Rajesh Verma",
              dob="15/08/1979", mobile="9877654321")),

    # ---- names alone -----------------------------------------------------
    pair("medium", "agreement rests only on ubiquitous tokens",
         dict(name="Ramesh Kumar", father="Suresh Kumar", dob="15/08/1987"),
         dict(name="Mahesh Kumar", father="Suresh Kumar", dob="15/08/1987")),

    pair("drop", "unrelated people",
         dict(name="Priya Sharma", father="Mohan Sharma", mother="Usha Sharma",
              dob="02/02/1995", mobile="9811111122"),
         dict(name="Thomas Joseph", father="Mathew Joseph", mother="Mary",
              dob="11/09/1982", mobile="9765432101")),
]


def _record(spec: dict, side: str) -> Record:
    return Record(
        side=side,
        source_row=0,
        source_key=None,
        name=normalise_name(spec.get("name"), CFG),
        father=normalise_name(spec.get("father"), CFG),
        mother=normalise_name(spec.get("mother"), CFG),
        dob=normalise_dob(spec.get("dob"), CFG),
        mobile=normalise_mobile(spec.get("mobile"), CFG),
        gender=spec.get("gender"),
    )


def _corpus_weights():
    """Fit IDF over the whole fixture, so 'Kumar' and 'Devi' are discounted the
    way they would be in a real corpus."""
    names, parents = [], []
    for case in LABELLED_PAIRS:
        for side in ("a", "b"):
            spec = case[side]
            names.append(normalise_name(spec.get("name"), CFG))
            parents.append(normalise_name(spec.get("father"), CFG))
            parents.append(normalise_name(spec.get("mother"), CFG))
    return build_token_weights(names, CFG), build_token_weights(parents, CFG)


def _score(case: dict):
    name_weights, parent_weights = _corpus_weights()
    return score_pair(
        _record(case["a"], "new"),
        _record(case["b"], "list"),
        name_weights,
        parent_weights,
        CFG,
    )


def test_labelled_pairs():
    failures = []
    for case in LABELLED_PAIRS:
        score = _score(case)
        if score.bucket != case["expect"]:
            failures.append(
                f"{case['a'].get('name')!r} vs {case['b'].get('name')!r} "
                f"({case['why']}): got {score.bucket} @{score.total:.1f} "
                f"cov={score.coverage:.2f} contra={score.contradiction_weight} "
                f"[{','.join(score.flags)}], want {case['expect']}"
            )
    assert not failures, "\n".join(failures)


def test_scoring_is_symmetric():
    for case in LABELLED_PAIRS:
        forward = _score(case)
        reverse = _score({**case, "a": case["b"], "b": case["a"]})
        assert abs(forward.total - reverse.total) < 1e-6, case["why"]
        assert forward.bucket == reverse.bucket, case["why"]


# --------------------------------------------------------------------------
# Coverage and sparse-field behaviour
# --------------------------------------------------------------------------


def test_coverage_scales_with_available_fields():
    """The same perfect agreement scores lower when less of it is visible.
    This is the whole point of the coverage factor."""
    full = _score(pair("", "",
        dict(name="Ravi Shetty", father="Anand Shetty", mother="Vimala",
             dob="07/07/1980", mobile="9800011122"),
        dict(name="Ravi Shetty", father="Anand Shetty", mother="Vimala",
             dob="07/07/1980", mobile="9800011122")))
    # Name + mobile: 40% of the weight, under the 60% target. (Name + DOB is
    # 70% with the current weights, so it is no longer sparse.)
    sparse = _score(pair("", "",
        dict(name="Ravi Shetty", mobile="9800011122"),
        dict(name="Ravi Shetty", mobile="9800011122")))
    assert full.coverage == 1.0 and full.confidence == 1.0
    assert sparse.coverage < full.coverage
    assert sparse.total < full.total, (sparse.total, full.total)
    assert sparse.raw_total > sparse.total, "confidence factor must bite"


def test_common_tokens_only_is_capped():
    corpus = [normalise_name(f"Person{i} Kumar", CFG) for i in range(40)]
    weights = build_token_weights(corpus, CFG)
    a = _record(dict(name="Ramesh Kumar", father="Suresh Kumar", dob="15/08/1987"), "new")
    b = _record(dict(name="Mahesh Kumar", father="Suresh Kumar", dob="15/08/1987"), "list")
    score = score_pair(a, b, weights, weights, CFG)
    assert score.bucket != "strong", (score.total, score.flags)


def test_parent_fields_swapped_is_detected():
    """Spreadsheets get the father and mother columns transposed. Scoring zero
    on both is the wrong answer."""
    score = _score(pair("", "",
        dict(name="Harish Desai", father="Vasant Desai", mother="Shobha Desai",
             dob="21/03/1984"),
        dict(name="Harish Desai", father="Shobha Desai", mother="Vasant Desai",
             dob="21/03/1984")))
    assert "parent_fields_swapped" in score.flags, score.flags
    assert score.father_sim > 0.9 and score.mother_sim > 0.9


def test_mobile_never_vetoes_alone():
    score = _score(pair("", "",
        dict(name="Nagaraj Gowda", father="Shivappa Gowda",
             dob="09/09/1991", mobile="9886012345"),
        dict(name="Nagaraj Gowda", father="Shivappa Gowda",
             dob="09/09/1991", mobile="9123456780")))
    assert score.contradictions == ["mobile"]
    assert score.contradiction_weight < CFG.veto_contradiction_threshold
    assert score.bucket != "drop", score.flags


def _run_all():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for test in tests:
        try:
            test()
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {test.__name__}\n     {exc}\n")
        else:
            print(f"pass {test.__name__}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_run_all())


def test_records_stored_as_bluelist_read_as_greylist(tmp_path):
    from sqlalchemy import text

    from namematch import db as engine

    path = tmp_path / "old.db"
    conn = engine.connect(path)
    conn.execute(
        text(
            "INSERT INTO runs (run_id, created_at) VALUES (1, '2026-01-01');"
        )
    )
    for record_id, list_type in ((1, "blue"), (2, "black")):
        conn.execute(
            text(
                "INSERT INTO records (record_id, run_id, side, identity_hash, list_type) "
                "VALUES (:id, 1, 'list', :h, :t)"
            ),
            {"id": record_id, "h": f"h{record_id}", "t": list_type},
        )
    conn.commit()
    conn.close()

    conn = engine.connect(path)
    stored = dict(conn.execute(text("SELECT record_id, list_type FROM records")).all())
    conn.close()
    assert stored == {1: "grey", 2: "black"}


def test_the_rename_keeps_the_scoring_fingerprint():
    # Greylist records are fingerprinted as "blue", their stored value before
    # the rename, so carry-over does not re-score every applicant once.
    from namematch.pipeline import scoring_basis

    row = {"name": "Asha", "list_type": "Grey"}
    grey = build_record("list", 2, row, CFG)
    before = build_record("list", 2, row, CFG)
    before.list_type = "blue"
    assert scoring_basis([grey], CFG) == scoring_basis([before], CFG)
    black = build_record("list", 2, {"name": "Asha", "list_type": "Black"}, CFG)
    assert scoring_basis([grey], CFG) != scoring_basis([black], CFG)


# ---------------------------------------------------------------------------
# Classified file layout with student, parent and listing columns
# ---------------------------------------------------------------------------

NEW_LAYOUT = [
    "Student ID", "Full Name", "First Name", "Middle Name", "Last Name", "Campus",
    "Enrolled Program", "Mentor", "Number", "Personal Mail ID", "Date of Birth",
    "Father's Name", "Father's Number", "Father's Mail ID", "Mother's Name",
    "Mother's Number", "Mother's Mail ID", "Listing Type", "SPOC Reference",
    "Created By", "Created Date", "Last Modified By", "Last Modified Date",
    "Reason", "Comments",
]


def test_every_column_of_the_new_classified_layout_is_recognised():
    mapping = detect_columns(NEW_LAYOUT, listing=True)
    assert set(mapping.values()) == set(NEW_LAYOUT)
    assert mapping["id"] == "Student ID"
    assert mapping["name"] == "Full Name"
    assert mapping["mobile"] == "Number"
    assert mapping["father"] == "Father's Name"
    assert mapping["mother"] == "Mother's Name"
    assert mapping["list_type"] == "Listing Type"
    assert mapping["father_mobile"] == "Father's Number"
    assert mapping["personal_email"] == "Personal Mail ID"


def test_a_bare_number_column_is_a_mobile_only_on_a_classified_file():
    assert detect_columns(["Name", "Number"], listing=True)["mobile"] == "Number"
    assert "mobile" not in detect_columns(["Name", "Number"])


def test_the_name_is_built_from_its_parts_when_there_is_no_full_name():
    mapping = detect_columns(["First Name", "Middle Name", "Last Name"], listing=True)
    assert "name" not in mapping
    row = {"first_name": "Aarav", "middle_name": None, "last_name": "Prasad"}
    assert build_record("list", 2, row, CFG).name.raw == "Aarav Prasad"


def test_the_new_layout_is_scored_as_before_and_its_extra_columns_stored(tmp_path):
    import datetime as dt

    from openpyxl import Workbook
    from sqlalchemy import text

    from namematch import db as engine
    from namematch.pipeline import run_match

    def save(path, headers, rows):
        book = Workbook()
        book.active.append(headers)
        for row in rows:
            book.active.append(row)
        book.save(path)

    classified = tmp_path / "classified.xlsx"
    save(classified, NEW_LAYOUT, [[
        "BAPP1240025", "AARAV PRASAD", "AARAV", None, "PRASAD", "SJPR", "BAECO",
        "Dr. Meera Nair", "748 365 2109", "aarav.prasad@gmail.com", "4/4/2006",
        "BABU RAJENDRA PRASAD", "990 291 8928", "baburajendraprasad487@gmail.com",
        "MANJULA K", "990 291 8929", "manjulak487@gmail.com", "Greylist", "SP-17",
        "Listing Clerk", dt.datetime(2026, 1, 5), None, None, "Fee default", "Extra note",
    ]])
    applicants = tmp_path / "applicants.xlsx"
    save(applicants, ["Application No", "Name", "Father Name", "Mother Name", "DOB", "Mobile"],
         [["A1", "Aarav Prasad", "Babu Rajendra Prasad", "Manjula K", "04-04-2006", "7483652109"]])

    db_path = tmp_path / "match.db"
    summary = run_match(classified, applicants, db_path)
    assert summary.buckets.get("strong", 0) >= 1

    conn = engine.connect(db_path)
    row = conn.execute(text("SELECT * FROM records WHERE side = 'list'")).mappings().one()
    pair = conn.execute(text("SELECT bucket FROM pairs ORDER BY total DESC")).mappings().first()
    conn.close()

    assert row["source_key"] == "BAPP1240025"
    assert row["raw_name"] == "AARAV PRASAD"
    assert row["dob_iso"] == "2006-04-04"
    assert row["list_type"] == "grey"
    assert row["spoc_reference"] == "SP-17"
    assert row["campus"] == "SJPR"
    assert (row["first_name"], row["middle_name"], row["last_name"]) == ("AARAV", None, "PRASAD")
    assert row["mentor"] == "Dr. Meera Nair"
    assert row["enrolled_program"] == "BAECO"
    assert row["personal_email"] == "aarav.prasad@gmail.com"
    assert row["father_mobile"] == "990 291 8928"
    assert row["mother_email"] == "manjulak487@gmail.com"
    assert pair["bucket"] == "strong"


def test_bucket_cut_offs_fall_on_the_agreed_side():
    from namematch.scoring import _bucket_for

    # High above 75; Medium above 50 up to 75; Low 30 up to 50.
    assert [_bucket_for(t, CFG) for t in (75.1, 75.0, 50.1, 50.0, 30.0, 29.9)] == [
        "strong", "medium", "medium", "low", "low", "drop",
    ]
