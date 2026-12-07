"""Excel in, Excel out.

Reading: tolerant column detection, so you can hand it whatever headers the
spreadsheets already have.
Writing: one workbook per run with a Legend sheet, one sheet per bucket, and a
validated `decision` dropdown for reviewers to fill in.
"""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import clock

# list_type sits before name so a header like "Blacklist name" is never read as
# the person's name: its patterns are tight enough that it only takes a
# column that is plainly the Black / Grey classification.
CANONICAL = ("id", "list_type", "name", "father", "mother", "dob", "mobile", "gender")

# Header patterns, checked in order. First match wins per canonical field.
_PATTERNS: dict[str, tuple[str, ...]] = {
    # Not "category": on admission sheets that is the reservation category.
    "list_type": (
        r"^(list|list.?type|listing[\s_.-]*type|classified.?list|classification)$",
        # Blacklist / Greylist, Black or Grey list. Bluelist is the Greylist's
        # earlier name, still accepted so older classified files read the same.
        r"^(black|grey|gray|blue).*list$",
    ),
    "id": (
        # Checked first: on an admission file this is the applicant's identity
        # across runs, so it must win over any other column ending in "id"
        # (an Aadhaar ID, say) that happens to sit further left.
        r"^(admission|application|applicant|adm|app)[\s_.-]*(id|no\.?|number|num)$",
        r"^(id|s\.?\s?no\.?|sl\.?\s?no\.?|sr\.?\s?no\.?|serial(\s?no\.?)?|"
        r"ref(erence)?(\s?no\.?)?|code)$",
        r"^\w*[_\s-]?id$",  # user_id, record id, emp-id
        r"(^|[_\s-])(id|uid|uuid)([_\s-]|$)",
    ),
    "name": (
        r"^(name|full.?name|person.?name|applicant.?name|candidate.?name|"
        r"beneficiary.?name|student.?name|member.?name|first.?name)$",
        r"name",
    ),
    "father": (
        r"^(father|fathers?.?name|f.?name|father.?s.?name)$",
        r"(?<!m)(father|guardian)",   # 'mother' must not match here
        r"(^|[_\s-])(s/?o|d/?o|care.?of)([_\s-]|$)",
    ),
    "mother": (
        r"^(mother|mothers?.?name|m.?name|mother.?s.?name|maiden)$",
        r"mother",
    ),
    "mobile": (
        r"^(mobile|mobile.?no\.?|mobile.?number|phone|phone.?no\.?|contact|"
        r"contact.?no\.?|contact.?number|cell|cell.?no\.?|msisdn|whatsapp)$",
        r"(mobile|phone|cell.?no|msisdn|whatsapp)",
        r"contact",
    ),
    "dob": (
        r"^(dob|d\.o\.b\.?|date.?of.?birth|birth.?date|birthdate|born)$",
        r"(dob|birth)",
    ),
    "gender": (r"^(gender|sex|m/?f)$", r"(gender|sex)"),
}


# Classified-file columns describing the listing rather than the person.
# Matched before the person's fields, so "SPOC ID" is never taken for the
# record's ID, and only when reading a classified file: on an admission file a
# "Comments" column is just an extra column.
_POSS = r"(['\u2019]?s)?"  # father, fathers, father's
_PHONE = r"(mobile|phone|contact|number|no\.?)([\s_.-]*(number|no\.?))?"
_EMAIL = r"(e-?mail|mail)([\s_.-]*(id|address))?"

_LISTING_PATTERNS: dict[str, tuple[str, ...]] = {
    "spoc_reference": (r"^spoc([\s_.-]*(ref(erence)?|id|no\.?|number|name))*$",),
    "created_by": (r"^(created|added|listed|entered)[\s_.-]*by$",),
    "created_date": (
        r"^(created|added|listed|entered)[\s_.-]*(date|on|at|date[\s_.-]*time)$",
        r"^(date[\s_.-]*(created|added|listed)|creation[\s_.-]*date)$",
    ),
    "last_modified_by": (r"^(last[\s_.-]*)?(modified|updated|edited|changed)[\s_.-]*by$",),
    "last_modified_date": (
        r"^(last[\s_.-]*)?(modified|updated|edited|changed)[\s_.-]*(date|on|at|date[\s_.-]*time)$",
        r"^(date[\s_.-]*(modified|updated)|last[\s_.-]*(modified|updated))$",
    ),
    "reason": (r"^reasons?([\s_.-]*for[\s_.-]*\w+)?$",),
    "comments": (r"^(comments?|remarks?)$",),
    "campus": (r"^campus([\s_.-]*name)?$",),
    # About the student, stored only (normalise.PROFILE_FIELDS). Here, before
    # the person's fields, so "First Name" is never taken for the full name,
    # "Father's Number" for the father's name, or "Personal Mail ID" for the ID.
    "first_name": (r"^first[\s_.-]*name$",),
    "middle_name": (r"^middle[\s_.-]*name$",),
    "last_name": (r"^(last[\s_.-]*name|surname)$",),
    "personal_email": (rf"^(personal|student)?[\s_.-]*{_EMAIL}$",),
    "enrolled_program": (r"^(enrolled[\s_.-]*)?(program|programme|course)$",),
    "mentor": (r"^mentor([\s_.-]*name)?$",),
    "father_mobile": (rf"^father{_POSS}[\s_.-]*{_PHONE}$",),
    "father_email": (rf"^father{_POSS}[\s_.-]*{_EMAIL}$",),
    "mother_mobile": (rf"^mother{_POSS}[\s_.-]*{_PHONE}$",),
    "mother_email": (rf"^mother{_POSS}[\s_.-]*{_EMAIL}$",),
}

# A classified file's student mobile may be headed just "Number". Tried last,
# once every other number column has been claimed above.
_LISTING_MOBILE = (r"^number$",)


def _clean_header(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def detect_columns(
    columns: list[str],
    overrides: dict[str, str] | None = None,
    listing: bool = False,
) -> dict[str, str]:
    """Map canonical field -> actual column name. With `listing`, the
    classified file's listing details too (see _LISTING_PATTERNS)."""
    overrides = {k: v for k, v in (overrides or {}).items() if v}
    mapping: dict[str, str] = {}
    cleaned = {col: _clean_header(col) for col in columns}
    taken: set[str] = set()

    for field, col in overrides.items():
        if col not in columns:
            raise ValueError(f"column {col!r} for field {field!r} not found in {columns}")
        mapping[field] = col
        taken.add(col)

    patterns = {**(_LISTING_PATTERNS if listing else {}), **_PATTERNS}
    if listing:
        patterns["mobile"] = _PATTERNS["mobile"] + _LISTING_MOBILE
    for field in patterns:
        if field in mapping:
            continue
        for pattern in patterns[field]:
            hit = next(
                (
                    col
                    for col, low in cleaned.items()
                    if col not in taken and re.search(pattern, low)
                ),
                None,
            )
            if hit:
                mapping[field] = hit
                taken.add(hit)
                break

    # A classified file may give the name only in parts; build_record joins them.
    has_parts = listing and any(k in mapping for k in ("first_name", "last_name"))
    if "name" not in mapping and not has_parts:
        raise ValueError(
            f"could not find a name column in {columns}. Pass --name-col explicitly."
        )
    return mapping


def read_sheet(
    path: str | Path,
    sheet: str | int = 0,
    overrides: dict[str, str] | None = None,
    listing: bool = False,
) -> tuple[list[dict], dict[str, str]]:
    """Return (rows with canonical keys plus any extra columns, column mapping).
    `listing` is for a classified file: see detect_columns.

    `dtype=object` keeps DOB cells as real datetimes where Excel stored them as
    dates, and as strings otherwise -- both of which normalise_dob handles.
    """
    frame = pd.read_excel(path, sheet_name=sheet, dtype=object)
    frame = frame.dropna(how="all")
    mapping = detect_columns(list(frame.columns), overrides, listing=listing)
    inverse = {col: field for field, col in mapping.items()}

    rows: list[dict] = []
    # The frame keeps pandas' original index through dropna, so index + 2
    # (header row, 1-based) is the row number Excel shows -- even when blank
    # rows were dropped above it. Counting positions instead shifted every
    # row after a blank one, and the date check names rows for people to fix.
    for index, series in frame.iterrows():
        position = int(index) + 2
        row: dict = {}
        for col, value in series.items():
            if pd.isna(value):
                value = None
            key = inverse.get(col, f"extra:{col}")
            row[key] = value
        row["_source_row"] = position  # 1-based with a header row
        rows.append(row)
    return rows, mapping


# --------------------------------------------------------------------------
# Review workbook
# --------------------------------------------------------------------------

FONT = "Arial"

# Ordered for the reviewer's eye rather than for the schema: the two sides of
# each field sit side by side with that field's score and tier, so judging a
# name means reading three adjacent cells instead of scrolling between a
# new_* block and a distant list_* block. Row/key traceability moves right of
# the comparison, since it is looked up rarely and read by eye never.
REVIEW_COLUMNS = [
    ("pair_key", 14),
    ("bucket", 10),
    ("list_type", 10),
    ("total", 8),
    ("coverage", 10),
    ("new_name", 24),
    ("list_name", 24),
    ("name_score", 11),
    ("new_father", 22),
    ("list_father", 22),
    ("father_score", 12),
    ("new_mother", 22),
    ("list_mother", 22),
    ("mother_score", 12),
    ("new_dob", 12),
    ("list_dob", 12),
    ("dob_score", 10),
    ("dob_tier", 16),
    ("new_mobile", 14),
    ("list_mobile", 14),
    ("mobile_score", 12),
    ("mobile_tier", 12),
    ("contradictions", 26),
    ("flags", 40),
    ("new_row", 9),
    ("new_key", 12),
    ("list_row", 9),
    ("list_key", 12),
    ("decision", 14),
    ("reviewer", 14),
    ("notes", 40),
]

# Alternate field groups get a tint so each (new, list, score) block reads as
# one unit and the boundary between two fields is visible without counting
# headers. Groups not listed here are left unshaded.
_FIELD_GROUPS = [
    ("new_name", "list_name", "name_score"),
    ("new_father", "list_father", "father_score"),
    ("new_mother", "list_mother", "mother_score"),
    ("new_dob", "list_dob", "dob_score", "dob_tier"),
    ("new_mobile", "list_mobile", "mobile_score", "mobile_tier"),
]
_SHADED_COLUMNS = {
    column for position, group in enumerate(_FIELD_GROUPS) if position % 2 == 0
    for column in group
}

LEGEND = [
    ("How to use this workbook", ""),
    ("", ""),
    ("1.", "One row per candidate pair. Work through Strong, then Medium, then Low."),
    ("2.", "Fill the 'decision' column from the dropdown: match (Fail) / not_match (Pass) / "
           "policy (Proceed as per policy) / unsure."),
    ("3.", "Put your name in 'reviewer' and anything useful in 'notes'."),
    ("4.", "Save the file, then run:  namematch import-decisions <this file>"),
    ("", ""),
    ("Layout", "Each field is a block of adjacent columns: the new value, the list value,"),
    ("", "then that field's score -- so you compare two cells side by side rather than"),
    ("", "scrolling between a new_* block and a list_* block. Alternate blocks are"),
    ("", "tinted so the boundary between two fields is visible. Blocks run in weight"),
    ("", "order: name, father, mother, DOB, mobile. Panes are frozen through"),
    ("", "name_score, so both names stay on screen while you scroll right."),
    ("", "Row and key columns sit to the right of the comparison, for tracing a pair"),
    ("", "back to the source spreadsheets."),
    ("", ""),
    ("Column", "Meaning"),
    ("pair_key", "Stable identity for the pair. Do not edit -- decisions are keyed on it."),
    ("bucket", "strong (High) above 75, medium above 60 up to 75, low 45 up to 60."),
    ("list_type", "Which classified list the matched record is on: black or grey."),
    ("total", "Weighted score out of 100, after the coverage confidence factor."),
    ("coverage", "Share of the evidence we could actually compare. 1.00 means all five"),
    ("", "fields were present on both sides; 0.52 means only name and DOB were."),
    ("new_* / list_*", "Values exactly as submitted. Never the normalised form."),
    ("*_score", "Points earned of that field's weight. Base weights: name 28, DOB 24,"),
    ("", "mobile 20, father 14, mother 14 -- redistributed over the fields present."),
    ("dob_tier", "exact / transposed / near / year_only / placeholder_year / year_off_by_one / none"),
    ("mobile_tier", "exact / typo / differs / missing"),
    ("contradictions", "Which fields actively disagree. Two of these usually drops the pair."),
    ("", ""),
    ("Flags worth reading", ""),
    ("fold_assisted", "Match relied on transliteration folding. Check the spelling yourself."),
    ("common_tokens_only", "Names agree only on ubiquitous tokens (Kumar, Devi). Capped at medium."),
    ("dob_placeholder", "A 01-January date. Carries year-level information only."),
    ("*_missing", "That field was absent on at least one side; its weight was"),
    ("", "redistributed and the coverage factor lowered the total."),
    ("mobile_placeholder", "A filler number (9999999999, all-same-digit). Discarded as missing."),
    ("mobile_multiple", "The cell held more than one number; the best match across them was used."),
    ("parent_fields_swapped", "Father and mother columns look transposed in one file. Verify."),
    ("mobile_offsets_contradiction", "Numbers match exactly, so a contradiction elsewhere was"),
    ("", "discounted -- more likely a data-entry error than a different person."),
    ("initial_match", "An initial matched a full token, e.g. K. vs Kumar. Partial credit only."),
    ("capped_no_structured_evidence", "No DOB or mobile agreement. Names alone never auto-accept."),
    ("capped_low_coverage", "Too few fields in common to be confident, however well they agree."),
    ("capped_*", "Bucket was lowered by a rule despite the score."),
    ("promoted_mobile_exact", "Same mobile number plus a close name. Auto-strong."),
    ("promoted_*", "Bucket was raised by a rule."),
    ("veto_*", "Dropped by a hard rule. Not exported unless you widen the buckets."),
    ("", ""),
    ("Example row", ""),
    ("decision", "match"),
    ("reviewer", "A. Reviewer"),
    ("notes", "Same person; new record has the surname spelled out."),
]


def write_review_workbook(rows: list, path: str | Path, run_id: int) -> Path:
    """One sheet per bucket, plus a Legend. Returns the written path."""
    path = Path(path)
    grouped: dict[str, list] = {"strong": [], "medium": [], "low": []}
    for row in rows:
        grouped.setdefault(row["bucket"], []).append(row)

    header_font = Font(name=FONT, bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="44546A")
    group_header_fill = PatternFill("solid", fgColor="5B6E91")
    group_body_fill = PatternFill("solid", fgColor="EDF1F7")
    body_font = Font(name=FONT)
    input_fill = PatternFill("solid", fgColor="FFF2CC")

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        legend = pd.DataFrame(LEGEND, columns=["Item", "Detail"])
        legend.to_excel(writer, sheet_name="Legend", index=False)

        for bucket in ("strong", "medium", "low"):
            data = grouped.get(bucket, [])
            frame = pd.DataFrame(
                [{name: r[name] if name in r.keys() else None for name, _ in REVIEW_COLUMNS}
                 for r in data],
                columns=[name for name, _ in REVIEW_COLUMNS],
            )
            if "verdict" in (data[0].keys() if data else []):
                frame["decision"] = [r["verdict"] for r in data]
                frame["reviewer"] = [r["reviewer"] for r in data]
                frame["notes"] = [r["notes"] for r in data]
            frame.to_excel(writer, sheet_name=bucket.capitalize(), index=False)

        workbook = writer.book

        sheet = workbook["Legend"]
        sheet.column_dimensions["A"].width = 24
        sheet.column_dimensions["B"].width = 92
        for row_cells in sheet.iter_rows():
            for cell in row_cells:
                cell.font = body_font
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for cell in sheet[1]:
            cell.font = header_font
            cell.fill = header_fill

        for bucket in ("strong", "medium", "low"):
            sheet = workbook[bucket.capitalize()]
            for index, (name, width) in enumerate(REVIEW_COLUMNS, start=1):
                sheet.column_dimensions[get_column_letter(index)].width = width
            shaded = {
                index
                for index, (name, _) in enumerate(REVIEW_COLUMNS, start=1)
                if name in _SHADED_COLUMNS
            }
            for cell in sheet[1]:
                cell.font = header_font
                cell.fill = group_header_fill if cell.column in shaded else header_fill
                cell.alignment = Alignment(horizontal="center", wrap_text=True)
            for row_cells in sheet.iter_rows(min_row=2):
                for cell in row_cells:
                    cell.font = body_font
                    if cell.column in shaded:
                        cell.fill = group_body_fill
            # Pins the score context and both names, so scrolling right to the
            # mobile group still shows who is being compared.
            sheet.freeze_panes = "H2"

            names = [name for name, _ in REVIEW_COLUMNS]
            decision_letter = get_column_letter(names.index("decision") + 1)
            notes_letter = get_column_letter(names.index("notes") + 1)
            last = max(sheet.max_row, 2)

            validation = DataValidation(
                type="list",
                formula1='"match,not_match,policy,unsure"',
                allow_blank=True,
                showErrorMessage=True,
                errorTitle="Invalid decision",
                error="Choose match, not_match, policy or unsure.",
            )
            sheet.add_data_validation(validation)
            validation.add(f"{decision_letter}2:{decision_letter}{last}")

            for column in (decision_letter, notes_letter):
                for row_index in range(2, last + 1):
                    sheet[f"{column}{row_index}"].fill = input_fill

            sheet.auto_filter.ref = (
                f"A1:{get_column_letter(len(REVIEW_COLUMNS))}{last}"
            )

    return path


# Outcome first, then the evidence it was based on, then the trace back to the
# source spreadsheets. The opposite order to the review workbook, because this
# is read to find out *what was decided*, not to decide anything.
OUTCOME_COLUMNS: list[tuple[str, int]] = [
    ("verdict", 12),
    ("reviewer", 24),
    ("decided_at", 20),
    ("notes", 40),
    ("bucket", 10),
    ("total", 9),
    ("coverage", 10),
    ("new_name", 26),
    ("list_name", 26),
    ("new_father", 22),
    ("list_father", 22),
    ("new_mother", 22),
    ("list_mother", 22),
    ("new_dob", 13),
    ("list_dob", 13),
    ("new_mobile", 15),
    ("list_mobile", 15),
    ("dob_tier", 16),
    ("mobile_tier", 14),
    ("contradictions", 22),
    ("flags", 34),
    ("new_row", 10),
    ("new_key", 14),
    ("list_row", 10),
    ("list_key", 14),
    # Which run flagged the pair -- needed once a file spans several.
    ("run_id", 8),
    ("pair_key", 42),
]


def _outcome_about(title: str, run_id: int | str, count: int, produced: str, note: str) -> list[tuple[str, str]]:
    return [
        ("What this is", title),
        ("", ""),
        ("Run", str(run_id)),
        ("Rows", str(count)),
        ("Produced", produced),
        ("", ""),
        (
            "Not a worklist",
            "This is a record of outcomes, not a sheet to fill in. There is no "
            "dropdown and no highlighted input column, because editing this "
            "file changes nothing -- import-decisions reads the review "
            "workbook, not this one.",
        ),
        ("", ""),
        ("verdict", "match (Fail) / not_match (Pass) / policy (Proceed as per policy: a match, "
                    "decided outside the application) / unsure, as recorded by the reviewer."),
        ("reviewer", "Who recorded it."),
        ("decided_at", "When it was recorded."),
        ("total", "Weighted score out of 100, after the coverage confidence factor."),
        (
            "*_score columns",
            "Omitted here on purpose -- the scores are in the review workbook. "
            "This file answers what was decided and on what evidence.",
        ),
        ("", ""),
        ("Superseded outcomes", note),
    ]


def write_outcomes_workbook(
    rows: list,
    path: str | Path,
    run_id: int | str,
    *,
    title: str,
    history: list | None = None,
) -> Path:
    """A record of what was decided. Returns the written path.

    Deliberately not styled like the review workbook: no decision dropdown and
    no tinted input cells. Those say "type here", and this file is the answer
    rather than the question -- a reviewer who edits it would be editing
    nothing, since import-decisions reads the review export.
    """
    path = Path(path)
    produced = clock.now_text()

    names = [name for name, _ in OUTCOME_COLUMNS]
    frame = pd.DataFrame(
        [{name: (row[name] if name in row.keys() else None) for name in names} for row in rows],
        columns=names,
    )

    # One row per pair is right for an operational list. Superseded outcomes,
    # from decision_history, belong in their own sheet.
    history_frame = (
        pd.DataFrame(
            [
                {name: (row[name] if name in row.keys() else None) for name in names}
                for row in history
            ],
            columns=names,
        )
        if history
        else None
    )
    note = (
        f"{len(history)} superseded outcome(s) are on the History sheet."
        if history
        else "None yet. When an outcome is changed, the one it replaced is "
        "kept and listed on a History sheet."
    )

    header_font = Font(name=FONT, bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="44546A")
    body_font = Font(name=FONT)

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame(
            _outcome_about(title, run_id, len(frame), produced, note),
            columns=["Item", "Detail"],
        ).to_excel(writer, sheet_name="About", index=False)
        frame.to_excel(writer, sheet_name="Outcomes", index=False)
        if history_frame is not None:
            history_frame.to_excel(writer, sheet_name="History", index=False)

        workbook = writer.book

        about = workbook["About"]
        about.column_dimensions["A"].width = 24
        about.column_dimensions["B"].width = 92
        for row_cells in about.iter_rows():
            for cell in row_cells:
                cell.font = body_font
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for cell in about[1]:
            cell.font = header_font
            cell.fill = header_fill

        for sheet_name in ("Outcomes", "History"):
            if sheet_name not in workbook.sheetnames:
                continue
            sheet = workbook[sheet_name]
            for index, (_, width) in enumerate(OUTCOME_COLUMNS, start=1):
                sheet.column_dimensions[get_column_letter(index)].width = width
            for cell in sheet[1]:
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal="center", wrap_text=True)
            for row_cells in sheet.iter_rows(min_row=2):
                for cell in row_cells:
                    cell.font = body_font
            last = max(sheet.max_row, 2)
            # Frozen through decided_at, so who decided what stays on screen
            # while scrolling right into the evidence.
            sheet.freeze_panes = "E2"
            sheet.auto_filter.ref = f"A1:{get_column_letter(len(OUTCOME_COLUMNS))}{last}"

    return path


def read_decisions(path: str | Path) -> list[dict]:
    """Pull filled-in decisions back out of an exported workbook."""
    frames = pd.read_excel(path, sheet_name=None, dtype=object)
    out: list[dict] = []
    for sheet_name, frame in frames.items():
        if sheet_name.lower() == "legend" or "pair_key" not in frame.columns:
            continue
        for _, row in frame.iterrows():
            verdict = row.get("decision")
            if verdict is None or pd.isna(verdict) or not str(verdict).strip():
                continue
            verdict = str(verdict).strip().lower().replace(" ", "_").replace("-", "_")
            if verdict in {"yes", "y", "true", "dup", "duplicate"}:
                verdict = "match"
            if verdict in {"no", "n", "false", "notmatch"}:
                verdict = "not_match"
            if verdict in {"proceed_as_per_policy", "as_per_policy"}:
                verdict = "policy"
            if verdict not in {"match", "not_match", "policy", "unsure"}:
                raise ValueError(
                    f"{sheet_name}: unrecognised decision {verdict!r} for pair "
                    f"{row.get('pair_key')}"
                )
            reviewer = row.get("reviewer")
            notes = row.get("notes")
            out.append(
                {
                    "pair_key": str(row["pair_key"]).strip(),
                    "verdict": verdict,
                    "reviewer": None if pd.isna(reviewer) else str(reviewer).strip() or None,
                    "notes": None if pd.isna(notes) else str(notes).strip() or None,
                }
            )
    return out
