"""Command line interface.

    namematch run                       # newest file in each input folder
    namematch run list.xlsx new.xlsx --db match.db
    namematch export --db match.db --out review.xlsx
    namematch import-decisions review.xlsx --db match.db
    namematch results --db match.db
    namematch inspect "Ramesh Kumar" "K. Rameshwar"

`run` with no file arguments takes the newest spreadsheet from Blacklist/ and
New Admissions/; every workbook written goes to Results/. See paths.py.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import db, paths, pipeline
from .config import MatchConfig
from .normalise import normalise_dob, normalise_name
from .scoring import build_token_weights, score_pair
from .similarity import BACKEND


# Stamped with the run id: Results/ accumulates one workbook per run instead
# of each run silently overwriting the last one.
DEFAULT_RUN_OUT = "review_run{run_id}.xlsx"


def _load_config(path: str | None) -> MatchConfig:
    return MatchConfig.from_file(path) if path else MatchConfig()


def _col_overrides(args, prefix: str) -> dict[str, str]:
    return {
        field: getattr(args, f"{prefix}_{field}_col", None)
        for field in ("id", "name", "father", "mother", "dob", "mobile", "gender")
    }


def _add_column_args(parser: argparse.ArgumentParser, prefix: str, label: str) -> None:
    for field in ("id", "name", "father", "mother", "dob", "mobile", "gender"):
        parser.add_argument(
            f"--{prefix}-{field}-col",
            metavar="HEADER",
            help=f"override {label} {field} column (default: auto-detect)",
        )


def cmd_run(args) -> int:
    cfg = _load_config(args.config)
    list_file = paths.resolve_list_file(args.list_file)
    new_file = paths.resolve_new_file(args.new_file)
    print(f"reference list  {list_file}")
    print(f"new records     {new_file}")
    print(f"database        {args.db}\n")
    summary = pipeline.run_match(
        list_file,
        new_file,
        args.db,
        cfg=cfg,
        list_sheet=args.list_sheet,
        new_sheet=args.new_sheet,
        list_overrides=_col_overrides(args, "list"),
        new_overrides=_col_overrides(args, "new"),
        notes=args.notes,
    )
    print(f"run {summary.run_id}  (similarity backend: {BACKEND})")
    print(f"  list records      {summary.list_count}")
    print(f"  new records       {summary.new_count}")
    print(
        f"  scored            {summary.scored_count}"
        f"  ({summary.new_count - summary.scored_count} unchanged since an earlier run)"
    )
    print(f"  comparisons       {summary.compared:,}")
    print(f"  columns (list)    {summary.column_mapping_list}")
    print(f"  columns (new)     {summary.column_mapping_new}")
    print(f"  new records with a candidate  {summary.new_with_candidates}")
    print("\n  field coverage        list     new")
    for field_name in ("name", "dob", "mobile", "father", "mother"):
        left = summary.field_coverage_list.get(field_name, 0.0)
        right = summary.field_coverage_new.get(field_name, 0.0)
        note = "  <- sparse" if left < 0.25 else ""
        print(f"    {field_name:<16} {left:6.1%}  {right:6.1%}{note}")
    print()
    for bucket in ("strong", "medium", "low"):
        print(f"  {bucket:<7} {summary.buckets.get(bucket, 0)}")
    if args.out is not None:
        out = paths.results_path(args.out or DEFAULT_RUN_OUT.format(run_id=summary.run_id))
        path, count, counts = pipeline.export_review(args.db, out, summary.run_id)
        print(f"\nreview queue -> {path}  ({count} rows: {counts})")
    return 0


def cmd_export(args) -> int:
    path, count, counts = pipeline.export_review(
        args.db, paths.results_path(args.out), args.run,
        include_decided=args.include_decided,
    )
    print(f"{count} rows -> {path}")
    for bucket, number in sorted(counts.items()):
        print(f"  {bucket:<7} {number}")
    if count == 0:
        print("  (nothing awaiting review; pass --include-decided to re-export)")
    return 0


def cmd_import(args) -> int:
    applied, skipped = pipeline.import_decisions(args.db, paths.find_input(args.workbook))
    print(f"applied {applied} decisions")
    if skipped:
        print(f"skipped {skipped} rows with a pair_key not present in this database")
    return 0


def cmd_results(args) -> int:
    if args.out:
        # The console listing is for a quick look; this is the file you hand
        # to someone who has to act on it.
        path, count, counts = pipeline.export_outcomes(
            args.db, paths.results_path(args.out), args.run, confirmed_only=True
        )
        print(f"{count} confirmed duplicate(s) -> {path}")
        if not count:
            print("  (nothing confirmed yet; the workbook has headers only)")
        return 0

    rows = pipeline.confirmed_duplicates(args.db, args.run)
    if args.json:
        print(json.dumps(rows, indent=2, default=str))
        return 0
    if not rows:
        print("no confirmed duplicates yet")
        return 0
    print(f"{len(rows)} confirmed duplicate(s):\n")
    for row in rows:
        print(
            f"  new row {row['new_row']:<5} {row['new_name']:<28} "
            f"<-> list row {row['list_row']:<5} {row['list_name']:<28} "
            f"({row['total']:.1f}, {row['bucket']})"
        )
    return 0


def cmd_reviewed(args) -> int:
    out = args.out
    if "{run_id}" in out:
        conn = db.connect(args.db)
        try:
            run_id = args.run or db.latest_run(conn)
        finally:
            conn.close()
        out = out.format(run_id=run_id)
    path, count, counts = pipeline.export_outcomes(
        args.db, paths.results_path(out), args.run
    )
    print(f"{count} reviewed pair(s) -> {path}")
    for verdict, number in sorted(counts.items()):
        print(f"  {verdict:<10} {number}")
    if not count:
        print("  (nothing reviewed yet; the workbook has headers only)")
    return 0


def cmd_inspect(args) -> int:
    """Score two records straight from the command line. Useful when a
    reviewer disagrees with the engine and you want to see why."""
    cfg = _load_config(args.config)

    def make(name, father, mother, dob, mobile, side):
        from .normalise import Record, normalise_mobile

        return Record(
            side=side,
            source_row=0,
            source_key=None,
            name=normalise_name(name, cfg),
            father=normalise_name(father, cfg),
            mother=normalise_name(mother, cfg),
            dob=normalise_dob(dob, cfg),
            mobile=normalise_mobile(mobile, cfg),
        )

    a = make(args.name_a, args.father_a, args.mother_a, args.dob_a, args.mobile_a, "new")
    b = make(args.name_b, args.father_b, args.mother_b, args.dob_b, args.mobile_b, "list")
    name_weights = build_token_weights([a.name, b.name], cfg)
    parent_weights = build_token_weights([a.father, b.father, a.mother, b.mother], cfg)
    score = score_pair(a, b, name_weights, parent_weights, cfg)

    print(f"A  name={a.name.tokens} folded={a.name.folded} initials={a.name.initials}")
    print(f"   mobile={a.mobile.numbers or '-'}  present={sorted(a.present_fields())}")
    print(f"B  name={b.name.tokens} folded={b.name.folded} initials={b.name.initials}")
    print(f"   mobile={b.mobile.numbers or '-'}  present={sorted(b.present_fields())}")
    print(f"\ntotal {score.total:.2f}  bucket {score.bucket}")
    print(f"  raw agreement {score.raw_total:.2f}  x confidence {score.confidence:.3f} "
          f"(coverage {score.coverage:.2f})")
    print(f"  name   {score.name_points:6.2f}  (sim {score.name_sim:.4f})")
    print(f"  father {score.father_points:6.2f}  (sim {score.father_sim:.4f})")
    print(f"  mother {score.mother_points:6.2f}  (sim {score.mother_sim:.4f})")
    print(f"  dob    {score.dob_points:6.2f}  (tier {score.dob_tier})")
    print(f"  mobile {score.mobile_points:6.2f}  (tier {score.mobile_tier})")
    print(f"  contradictions {','.join(score.contradictions) or '-'} "
          f"(weight {score.contradiction_weight})")
    print(f"  flags  {','.join(score.flags) or '-'}")
    print(f"\n{json.dumps(score.detail, indent=2)}")
    return 0


def cmd_runs(args) -> int:
    conn = db.connect(args.db)
    try:
        rows = db.rows(
            conn,
            """SELECT run_id, created_at, list_count, new_count, pair_count, notes
               FROM runs ORDER BY run_id DESC""",
        )
    finally:
        conn.close()
    if not rows:
        print("no runs yet")
        return 0
    for row in rows:
        print(
            f"  {row['run_id']:<4} {row['created_at']}  list={row['list_count']:<5} "
            f"new={row['new_count']:<6} pairs={row['pair_count']:<6} {row['notes'] or ''}"
        )
    return 0


def cmd_write_config(args) -> int:
    Path(args.out).write_text(MatchConfig().to_json(), encoding="utf-8")
    print(f"default config -> {args.out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="namematch",
        description="Match new records against a reference list and queue candidates for human review.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="ingest two spreadsheets, score, persist")
    run.add_argument(
        "list_file",
        nargs="?",
        help=f"the small reference list (.xlsx); default: newest file in {paths.LIST_DIR}/",
    )
    run.add_argument(
        "new_file",
        nargs="?",
        help=f"the new records to check (.xlsx); default: newest file in {paths.NEW_DIR}/",
    )
    run.add_argument("--db", default="match.db")
    run.add_argument(
        "--out",
        default="",
        metavar="PATH",
        help=f"review workbook path (default: {paths.RESULTS_DIR}/{DEFAULT_RUN_OUT})",
    )
    run.add_argument(
        "--no-out",
        dest="out",
        action="store_const",
        const=None,
        help="skip the review workbook",
    )
    run.add_argument("--config", help="JSON config file (see write-config)")
    run.add_argument("--list-sheet", default=0)
    run.add_argument("--new-sheet", default=0)
    run.add_argument("--notes")
    _add_column_args(run, "list", "reference list")
    _add_column_args(run, "new", "new records")
    run.set_defaults(func=cmd_run)

    export = subparsers.add_parser("export", help="write the review workbook")
    export.add_argument("--db", default="match.db")
    export.add_argument(
        "--out",
        default="review.xlsx",
        metavar="PATH",
        help=f"a bare filename lands in {paths.RESULTS_DIR}/ (default: review.xlsx)",
    )
    export.add_argument("--run", type=int, help="run id (default: latest)")
    export.add_argument(
        "--include-decided",
        action="store_true",
        help="include pairs already decided, with their verdicts prefilled",
    )
    export.set_defaults(func=cmd_export)

    imp = subparsers.add_parser("import-decisions", help="read verdicts back in")
    imp.add_argument(
        "workbook", help=f"the reviewed workbook; a bare filename is also looked "
        f"for in {paths.RESULTS_DIR}/"
    )
    imp.add_argument("--db", default="match.db")
    imp.set_defaults(func=cmd_import)

    results = subparsers.add_parser("results", help="list confirmed duplicates")
    results.add_argument("--db", default="match.db")
    results.add_argument("--run", type=int)
    results.add_argument("--json", action="store_true")
    results.add_argument(
        "--out",
        metavar="PATH",
        help=f"write a workbook instead of printing; a bare filename lands in "
        f"{paths.RESULTS_DIR}/",
    )
    results.set_defaults(func=cmd_results)

    reviewed = subparsers.add_parser(
        "reviewed", help="write every reviewed pair and its outcome"
    )
    reviewed.add_argument("--db", default="match.db")
    reviewed.add_argument("--run", type=int)
    reviewed.add_argument(
        "--out", default="reviewed_run{run_id}.xlsx", metavar="PATH"
    )
    reviewed.set_defaults(func=cmd_reviewed)

    runs = subparsers.add_parser("runs", help="list runs in the database")
    runs.add_argument("--db", default="match.db")
    runs.set_defaults(func=cmd_runs)

    inspect = subparsers.add_parser("inspect", help="score two records ad hoc")
    inspect.add_argument("name_a")
    inspect.add_argument("name_b")
    inspect.add_argument("--father-a")
    inspect.add_argument("--father-b")
    inspect.add_argument("--mother-a")
    inspect.add_argument("--mother-b")
    inspect.add_argument("--dob-a")
    inspect.add_argument("--dob-b")
    inspect.add_argument("--mobile-a")
    inspect.add_argument("--mobile-b")
    inspect.add_argument("--config")
    inspect.set_defaults(func=cmd_inspect)

    write_config = subparsers.add_parser("write-config", help="dump the default config as JSON")
    write_config.add_argument("--out", default="namematch.config.json")
    write_config.set_defaults(func=cmd_write_config)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Resolved once here rather than in each cmd_*, so every subcommand agrees
    # on which file a bare `--db match.db` means -- the project's, not one in
    # whatever directory the terminal happened to be in. See paths.db_path.
    if getattr(args, "db", None):
        args.db = paths.db_path(args.db)
    try:
        return args.func(args)
    except FileNotFoundError as error:
        # Most often a missing or empty input folder, where a traceback tells
        # the operator nothing they can act on.
        print(f"error: {error}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        # Output was piped into something that closed early (head, less).
        # Silence the interpreter's shutdown warning on the same stream.
        try:
            sys.stdout.close()
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main())
