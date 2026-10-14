"""Measure recall and precision on the sample data, where ground truth is known.

    python make_sample_data.py
    python -m namematch run --db demo.db
    python evaluate_sample.py --db demo.db

The planted duplicates are the new rows whose user_id is U00001..U00060, so
ground truth is recoverable without storing a separate answer key.

This is the shape of the calibration loop described in the README: you will run
the same thing against reviewer verdicts instead of planted answers.

The same numbers can also be written to a workbook -- see WRITE_EXCEL below.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path

# This script lives in a subdirectory of the project, so running it as
# `python files/evaluate_sample.py` puts *files/* on sys.path rather than the
# project root, and `import namematch` fails. Walk up to whichever directory
# holds the package, then import from and work relative to there -- so the
# script behaves the same whatever the working directory is.
_HERE = Path(__file__).resolve().parent
PROJECT_ROOT = next(
    (p for p in (_HERE, *_HERE.parents) if (p / "namematch" / "__init__.py").is_file()),
    _HERE,
)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.environ.setdefault("NAMEMATCH_ROOT", str(PROJECT_ROOT))

# namematch.paths is standard library only, so importing it here does not cost
# the console path its "no third-party imports" property -- see WRITE_EXCEL.
from namematch import paths  # noqa: E402  (must follow the sys.path fix above)

# ---------------------------------------------------------------------------
# Feature flag
# ---------------------------------------------------------------------------
# True  -> also write the evaluation to a workbook (needs pandas + openpyxl)
# False -> console output only, no third-party imports at all
# Either default can be overridden per run with --excel / --no-excel.
WRITE_EXCEL = True
EXCEL_PATH = "evaluation_run{run_id}.xlsx"

BUCKETS = ("strong", "medium", "low")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="demo.db")
    parser.add_argument("--run", type=int)
    parser.add_argument(
        "--excel",
        dest="excel",
        action="store_true",
        default=WRITE_EXCEL,
        help="write the evaluation to a workbook as well as the console",
    )
    parser.add_argument(
        "--no-excel", dest="excel", action="store_false", help="console output only"
    )
    parser.add_argument(
        "--excel-out",
        metavar="PATH",
        help=f"workbook path (default: Results/{EXCEL_PATH})",
    )
    args = parser.parse_args()

    # A bare --db name means the database beside the project, not beside the
    # caller's shell -- resolved by the same helper the CLI uses, so `namematch
    # run --db x.db` and `evaluate_sample.py --db x.db` cannot disagree about
    # which file that is. sqlite3 would otherwise happily create an empty file
    # and fail later on 'no such table: runs'.
    database = paths.db_path(args.db)
    if not database.exists():
        raise SystemExit(
            f'no database at "{database}". Run `python -m namematch run --db '
            f'{args.db}` first.'
        )

    conn = sqlite3.connect(database)
    conn.row_factory = sqlite3.Row
    run_id = args.run or conn.execute("SELECT MAX(run_id) r FROM runs").fetchone()["r"]

    # Which spreadsheets this run actually scored. Stamped into the workbook so
    # an evaluation cannot be mistaken for one of a different run -- run ids
    # restart per database, so Results/ can hold an evaluation and a review
    # workbook both called "run1" that describe unrelated data.
    run_row = conn.execute(
        "SELECT created_at, list_file, new_file, list_count, new_count FROM runs WHERE run_id=?",
        (run_id,),
    ).fetchone()

    planted = {
        row["source_key"]
        for row in conn.execute(
            "SELECT source_key FROM records WHERE run_id=? AND side='new'", (run_id,)
        )
        if row["source_key"] and row["source_key"] <= "U00060"
    }

    rows = conn.execute(
        """SELECT n.source_key AS key, p.bucket, p.total, p.rank, p.flags
           FROM pairs p JOIN records n ON n.record_id = p.new_record_id
           WHERE p.run_id = ? ORDER BY p.total DESC""",
        (run_id,),
    ).fetchall()

    best: dict[str, sqlite3.Row] = {}
    for row in rows:
        if row["key"] and row["key"] not in best:
            best[row["key"]] = row

    if not planted:
        print(f"No planted-duplicate keys found in {database} run {run_id}")
        print(f"  (new records: {run_row['new_file'] if run_row else '?'})")
        print("Did you run against sample_new.xlsx, and is the id column being")
        print("detected? Check `columns (new)` in the run output.")
        return

    found = Counter()
    for key in planted:
        found[best[key]["bucket"] if key in best else "not_surfaced"] += 1

    # Every pair row, not just the best one per new record. `best` answers
    # "where did this duplicate land", which is a per-record question; the
    # reviewer's workload is a per-row one, and export_review writes every
    # rank -- so counting only rank 1 here understated both the queue and the
    # precision denominators by however many runner-ups the run kept.
    in_bucket = Counter(row["bucket"] for row in rows)

    total_planted = len(planted)
    print(f"database        {database}")
    if run_row:
        print(f"reference list  {run_row['list_file']}  ({run_row['list_count']} records)")
        print(f"new records     {run_row['new_file']}  ({run_row['new_count']} records)")
    print(f"\nrun {run_id}   planted duplicates: {total_planted}\n")
    print("Where the true duplicates landed:")
    recall_rows = []
    cumulative = 0
    for bucket in BUCKETS:
        count = found[bucket]
        cumulative += count
        recall_rows.append(
            {
                "bucket": bucket,
                "true_duplicates": count,
                "cumulative": cumulative,
                "cumulative_recall": cumulative / total_planted,
            }
        )
        print(
            f"  {bucket:<12} {count:>3}   cumulative recall {cumulative / total_planted:6.1%}"
        )
    recall_rows.append(
        {
            "bucket": "not surfaced",
            "true_duplicates": found["not_surfaced"],
            "cumulative": None,
            "cumulative_recall": None,
        }
    )
    print(f"  {'not surfaced':<12} {found['not_surfaced']:>3}   <- these are the real cost\n")

    print("Other rows that reached the queue (reviewer effort, not errors):")
    precision_rows = []
    for bucket in BUCKETS:
        rows_in_bucket = in_bucket[bucket]
        other = rows_in_bucket - found[bucket]
        precision = found[bucket] / rows_in_bucket if rows_in_bucket else 0.0
        precision_rows.append(
            {
                "bucket": bucket,
                "true_duplicates": found[bucket],
                "other_rows": other,
                "rows_in_bucket": rows_in_bucket,
                "precision": precision,
            }
        )
        print(f"  {bucket:<12} {other:>3}   precision in bucket {precision:6.1%}")

    queue = sum(in_bucket[b] for b in BUCKETS)
    print(f"\nTotal review queue: {queue} rows for {total_planted} true duplicates")

    missed_rows = []
    missed = [k for k in planted if k not in best]
    if missed:
        for key in sorted(missed):
            row = conn.execute(
                """SELECT raw_name, raw_father, raw_dob FROM records
                   WHERE run_id=? AND side='new' AND source_key=?""",
                (run_id, key),
            ).fetchone()
            missed_rows.append(
                {
                    "key": key,
                    "raw_name": row["raw_name"],
                    "raw_father": row["raw_father"],
                    "raw_dob": row["raw_dob"],
                }
            )
        print(f"\nMissed ({len(missed)}) -- inspect these to find what the rubric is losing:")
        for row in missed_rows[:10]:
            print(
                f"  {row['key']}  {row['raw_name']!r} / "
                f"{row['raw_father']!r} / {row['raw_dob']!r}"
            )
    conn.close()

    if args.excel:
        surfaced = sum(found[b] for b in BUCKETS)
        summary_rows = [
            # Provenance first: which database, which spreadsheets, scored
            # when. Without these an evaluation is just a page of numbers, and
            # a stale one looks exactly like a fresh one.
            {"metric": "database", "value": str(database)},
            {"metric": "run", "value": run_id},
            {"metric": "run created", "value": run_row["created_at"] if run_row else None},
            {"metric": "reference list", "value": run_row["list_file"] if run_row else None},
            {"metric": "new records", "value": run_row["new_file"] if run_row else None},
            {"metric": "list records", "value": run_row["list_count"] if run_row else None},
            {"metric": "new records scored", "value": run_row["new_count"] if run_row else None},
            {"metric": "evaluated at", "value": _dt.datetime.now().isoformat(timespec="seconds")},
            {"metric": "planted duplicates", "value": total_planted},
            {"metric": "surfaced", "value": surfaced},
            {"metric": "not surfaced", "value": found["not_surfaced"]},
            {"metric": "overall recall", "value": surfaced / total_planted},
            {"metric": "review queue", "value": queue},
            {"metric": "other rows in queue", "value": queue - surfaced},
            {"metric": "overall precision", "value": surfaced / queue if queue else 0.0},
        ]
        path = paths.results_path(args.excel_out or EXCEL_PATH.format(run_id=run_id))
        write_evaluation_workbook(
            path, summary_rows, recall_rows, precision_rows, missed_rows
        )
        print(f"\nWrote {path}")


# ---------------------------------------------------------------------------
# Excel output
# ---------------------------------------------------------------------------

# Percentage columns, formatted as percentages rather than raw floats.
_PERCENT_COLUMNS = {"cumulative_recall", "precision"}
_PERCENT_METRICS = {"overall recall", "overall precision"}


def write_evaluation_workbook(
    path: Path,
    summary_rows: list[dict],
    recall_rows: list[dict],
    precision_rows: list[dict],
    missed_rows: list[dict],
) -> Path:
    """One sheet per section of the console report. Returns the written path.

    Imported locally so the console path still runs with no third-party
    packages installed -- see WRITE_EXCEL.
    """
    import pandas as pd
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    sheets = {
        "Summary": pd.DataFrame(summary_rows, columns=["metric", "value"]),
        "Recall": pd.DataFrame(
            recall_rows,
            columns=["bucket", "true_duplicates", "cumulative", "cumulative_recall"],
        ),
        "Precision": pd.DataFrame(
            precision_rows,
            columns=[
                "bucket",
                "true_duplicates",
                "other_rows",
                "rows_in_bucket",
                "precision",
            ],
        ),
        "Missed": pd.DataFrame(
            missed_rows, columns=["key", "raw_name", "raw_father", "raw_dob"]
        ),
    }

    header_font = Font(name="Arial", bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="44546A")
    body_font = Font(name="Arial")

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)

        for name, frame in sheets.items():
            sheet = writer.book[name]
            columns = list(frame.columns)
            for index, column in enumerate(columns, start=1):
                width = max(len(column) + 2, 14)
                sheet.column_dimensions[get_column_letter(index)].width = width
            for cell in sheet[1]:
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal="center", wrap_text=True)
            for row_cells in sheet.iter_rows(min_row=2):
                for cell in row_cells:
                    cell.font = body_font
            for index, column in enumerate(columns, start=1):
                if column not in _PERCENT_COLUMNS:
                    continue
                letter = get_column_letter(index)
                for row_index in range(2, sheet.max_row + 1):
                    sheet[f"{letter}{row_index}"].number_format = "0.0%"
            if name == "Summary":
                for row_index in range(2, sheet.max_row + 1):
                    if sheet[f"A{row_index}"].value in _PERCENT_METRICS:
                        sheet[f"B{row_index}"].number_format = "0.0%"
            sheet.freeze_panes = "A2"

    return path


if __name__ == "__main__":
    main()
