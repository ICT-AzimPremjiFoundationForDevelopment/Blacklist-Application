"""Start a new review round from the command line (IT only).

The web app no longer shows a control for this: starting a round archives the
whole Admission Team's queue, so it is left to IT. This runs exactly the same
checks and writes exactly the same records as POST /api/review/cycle.

    python -m api.cycle status
    python -m api.cycle start --reason "2027 admissions" --email it.person@example.org
    python -m api.cycle start --reason "..." --email ... --by "IT Person" --yes

Run it where the API runs, with the same environment (NAMEMATCH_DB_URL and the
rest), so it opens the same database. Exit status: 0 done (or status shown),
1 refused or cancelled, 2 bad arguments.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from sqlalchemy.orm import Session as DbSession

from . import engine_db
from .auth.base import Principal
from .config import settings as get_settings
from .deps import engine
from .routes.cycles import MAX_REASON, _summary, check_start, start_new_cycle


def _print_summary(summary: dict) -> None:
    cycle = summary["cycle"]
    if cycle:
        print(
            f"Current review round: #{cycle['cycle_id']}, started {cycle['started_at']:%d %b %Y %H:%M} UTC "
            f"by {cycle['started_by']} ({cycle['reason']})"
        )
    else:
        print("Current review round: the first one (started with the first upload)")
    runs = summary["run_ids"]
    print(f"Screenings in this round:  {len(runs)}" + (f"  (run ids {', '.join(map(str, runs))})" if runs else ""))
    print(f"Applicants:                {summary['applicants']}")
    print(f"  reviewed                 {summary['applicants_reviewed']}")
    print(f"  still to review          {summary['applicants_open']}")
    print(f"  no matches               {summary['applicants_unmatched']}")
    print(f"Matches decided:           {summary['matches_decided']}")
    print(f"Matches still open:        {summary['matches_open']}")
    print(f"Reviewers in this round:   {', '.join(summary['reviewers']) or 'none'}")
    if summary["open_jobs"]:
        print(f"Screenings in progress:    {summary['open_jobs']}  (a new round must wait for these)")


def cmd_status(_args) -> int:
    cfg = get_settings()
    with DbSession(engine()) as db:
        _print_summary(_summary(db, engine_db.raw_conn(db, cfg.db_url)))
    return 0


def cmd_start(args) -> int:
    reason = (args.reason or "").strip()
    if not reason:
        print("A reason is required (--reason).", file=sys.stderr)
        return 2
    if len(reason) > MAX_REASON:
        print(f"The reason can be at most {MAX_REASON} characters.", file=sys.stderr)
        return 2

    cfg = get_settings()
    principal = Principal(
        subject=f"cli:{getpass.getuser()}",
        email=args.email,
        display_name=args.by or args.email,
    )
    with DbSession(engine()) as db:
        conn = engine_db.raw_conn(db, cfg.db_url)
        shown = _summary(db, conn)
        _print_summary(shown)
        print()

        problem, _ = check_start(shown, reason, shown["run_ids"])
        if problem:
            print(f"Not started: {problem}", file=sys.stderr)
            return 1

        print(
            "Starting a new review round archives everything above for the whole\n"
            "Admission Team: the queue, results and decisions leave the app (they stay\n"
            "in the database history), and the next screening starts from scratch."
        )
        if not args.yes:
            answer = input('Type "yes" to start a new review round: ')
            if answer.strip().lower() != "yes":
                print("Cancelled. Nothing was changed.")
                return 1

        # Check again against what was shown: a screening that finished while
        # the prompt was open must not be archived unseen.
        before = _summary(db, conn)
        problem, _ = check_start(before, reason, shown["run_ids"])
        if problem:
            db.rollback()
            print(f"Not started: {problem}", file=sys.stderr)
            return 1

        cycle = start_new_cycle(db, conn, before, reason, principal, request=None)
        print(f"Review round #{cycle.cycle_id} started by {cycle.started_by}. Reason: {cycle.reason}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m api.cycle",
        description="Show the current review round, or start a new one (archives the current round).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show the current round and what a new one would archive")

    start = sub.add_parser("start", help="archive the current round and start a new one")
    start.add_argument("--reason", required=True, help=f"why (recorded and audited; at most {MAX_REASON} characters)")
    start.add_argument("--email", required=True, help="email of the person starting it (recorded as 'started by')")
    start.add_argument("--by", help="their name as shown in the app (default: the email)")
    start.add_argument("--yes", action="store_true", help="do not ask for confirmation")

    args = parser.parse_args(argv)
    return {"status": cmd_status, "start": cmd_start}[args.command](args)


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit(main())
