"""Orchestration.

5,000 new records against a few hundred list records is ~1.5M comparisons,
which runs in seconds. No blocking stage: the full cross product is compared,
which removes a whole class of "the blocking key lost the pair" bug.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from . import db, excel
from .config import MatchConfig
from .normalise import Record, build_record
from .scoring import PairScore, build_token_weights, score_pair


@dataclass
class RunSummary:
    run_id: int
    list_count: int
    new_count: int
    compared: int
    buckets: dict[str, int]
    new_with_candidates: int
    column_mapping_list: dict[str, str]
    column_mapping_new: dict[str, str]
    field_coverage_list: dict[str, float]
    field_coverage_new: dict[str, float]
    """Share of records on each side that actually carry each field. Worth
    printing: a field present in 4% of the master list is not pulling weight,
    and tells you where to invest in backfilling."""
    scored_count: int = 0
    """Applicants actually scored: new, changed, or scored before against a
    different list or config. new_count - scored_count were carried over."""


def check_admission_ids(records: list[Record], column_mapping: dict[str, str]) -> None:
    """Every applicant needs an admission ID, and no two may share one.

    The admission ID is what tells a returning applicant from a new one; a
    file without it cannot be told apart from the last, so it is refused
    rather than scored as though every applicant were new.
    """
    if "id" not in column_mapping:
        raise ValueError(
            "the admission file has no admission ID column. Add one -- headed "
            "'Admission ID', say -- with a unique ID for every applicant."
        )
    column = column_mapping["id"]
    blank = [rec.source_row for rec in records if not rec.source_key]
    if blank:
        shown = ", ".join(str(row) for row in blank[:10])
        more = f" and {len(blank) - 10} more" if len(blank) > 10 else ""
        raise ValueError(
            f"{len(blank)} applicant row(s) have no value in the {column!r} "
            f"column: row(s) {shown}{more}"
        )
    rows_by_id: dict[str, list[int]] = {}
    for rec in records:
        rows_by_id.setdefault(rec.source_key, []).append(rec.source_row)
    repeated = {key: rows for key, rows in rows_by_id.items() if len(rows) > 1}
    if repeated:
        shown = "; ".join(
            f"{key} (rows {', '.join(map(str, rows))})"
            for key, rows in list(repeated.items())[:10]
        )
        raise ValueError(
            f"{len(repeated)} admission ID(s) appear more than once in the "
            f"{column!r} column: {shown}"
        )


_BASIS_LIST_TYPE = {"grey": "blue"}


def scoring_basis(list_records: list[Record], cfg: MatchConfig) -> str:
    """Fingerprint of everything an applicant's score depends on besides
    their own data: the classified list's contents and the scoring config.

    Contents rather than file bytes, so re-saving the same list -- or
    reordering it -- does not send every applicant back for scoring.
    """
    # Listing details are shown with each match, so a change to them has to
    # reach the reviewer. Added only when present, so a list without them
    # keeps the fingerprint it had before they existed.
    # Greylist records are fingerprinted under the list's earlier name, "blue",
    # so the rename did not send every applicant back to be scored again.
    entries = sorted(
        f"{rec.identity_hash}:{_BASIS_LIST_TYPE.get(rec.list_type, rec.list_type)}"
        + (f":{json.dumps(rec.listing, sort_keys=True)}" if any(rec.listing.values()) else "")
        for rec in list_records
    )
    basis = "\n".join([cfg.to_json(), *entries])
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()


def _field_coverage(records: list[Record]) -> dict[str, float]:
    if not records:
        return {}
    from .config import FIELDS

    counts = {f: 0 for f in FIELDS}
    for rec in records:
        for f in rec.present_fields():
            counts[f] += 1
    return {f: counts[f] / len(records) for f in FIELDS}


def _to_records(rows: list[dict], side: str, cfg: MatchConfig) -> list[Record]:
    out = []
    for row in rows:
        payload = {k: v for k, v in row.items() if not k.startswith("_")}
        out.append(build_record(side, row.get("_source_row", 0), payload, cfg))
    return out


def run_match(
    list_path: str | Path,
    new_path: str | Path,
    db_path: str | Path,
    cfg: MatchConfig | None = None,
    list_sheet: str | int = 0,
    new_sheet: str | int = 0,
    list_overrides: dict[str, str] | None = None,
    new_overrides: dict[str, str] | None = None,
    notes: str | None = None,
    progress: Callable[[int, int], None] | None = None,
    progress_every: int = 50,
    prior_runs: Iterable[int] | None = None,
) -> RunSummary:
    """Score `new_path` against `list_path` and persist the result.

    Applicants are known by admission ID. One whose data and scoring basis
    (see `scoring_basis`) are both unchanged since their latest version in
    `prior_runs` -- every run, for None -- was already scored, so it is
    carried over: not scored, not stored again, and its earlier pairs and
    outcomes stand. Everyone else is scored and becomes the latest version.

    `progress` is called as (records_scored, records_total) -- counted in new
    records rather than comparisons, so the number means something to a person
    watching a progress bar. It is called once before any work, every
    `progress_every` records, and once on completion. Exceptions from it are
    not caught: a caller whose progress sink is broken should hear about it
    rather than have a run quietly continue.
    """
    cfg = cfg or MatchConfig()

    list_rows, list_map = excel.read_sheet(list_path, list_sheet, list_overrides, listing=True)
    new_rows, new_map = excel.read_sheet(new_path, new_sheet, new_overrides)

    list_records = _to_records(list_rows, "list", cfg)
    new_records = _to_records(new_rows, "new", cfg)
    check_admission_ids(new_records, new_map)
    basis = scoring_basis(list_records, cfg)

    # IDF is fitted over both sides together, so "Kumar" is discounted by how
    # common it is in *this* corpus rather than by a hardcoded stoplist.
    name_weights = build_token_weights(
        [r.name for r in list_records] + [r.name for r in new_records], cfg
    )
    # Parent-name token frequencies come from the same population, so father
    # and mother share one IDF fit. That also means a name appearing as a
    # father in one record and a mother in another is weighted consistently.
    parent_weights = build_token_weights(
        [r.father for r in list_records]
        + [r.father for r in new_records]
        + [r.mother for r in list_records]
        + [r.mother for r in new_records],
        cfg,
    )

    conn = db.connect(db_path)
    try:
        # The IDF fit above still spans every applicant in the file, carried
        # over or not, so a changed applicant is scored exactly as it would
        # have been in a full run of this file.
        latest = db.latest_versions(conn, prior_runs)
        to_score = [
            rec for rec in new_records
            if latest.get(rec.source_key) != (rec.identity_hash, basis)
        ]

        run_id = db.start_run(
            conn,
            str(list_path),
            str(new_path),
            len(list_records),
            len(new_records),
            cfg.to_json(),
            notes,
        )
        db.insert_records(conn, run_id, list_records)
        db.insert_records(conn, run_id, to_score)
        db.insert_roster(conn, run_id, new_records)
        db.insert_token_idf(conn, run_id, "name", name_weights)
        db.insert_token_idf(conn, run_id, "parent", parent_weights)

        to_persist: list[tuple[Record, Record, PairScore, int]] = []
        compared = 0
        with_candidates = 0

        total = len(to_score)
        if progress is not None:
            progress(0, total)

        for done, new_rec in enumerate(to_score, start=1):
            scored: list[tuple[PairScore, Record]] = []
            for list_rec in list_records:
                score = score_pair(
                    new_rec, list_rec, name_weights, parent_weights, cfg
                )
                compared += 1
                if score.bucket != "drop":
                    scored.append((score, list_rec))

            # Reported before the `continue` below, so a stretch of records
            # with no candidate at all does not look like a stalled run.
            if progress is not None and done % progress_every == 0:
                progress(done, total)

            if not scored:
                continue
            with_candidates += 1
            scored.sort(key=lambda item: -item[0].total)
            best = scored[0][0].total

            # The best match per new record, plus up to max_candidates - 1
            # more within runner_up_margin of it (by default, all of them).
            # Every kept match is reviewed on its own.
            kept = [
                item
                for index, item in enumerate(scored[: cfg.max_candidates])
                if index == 0 or (best - item[0].total) <= cfg.runner_up_margin
            ]
            for rank, (score, list_rec) in enumerate(kept, start=1):
                to_persist.append((new_rec, list_rec, score, rank))

        if progress is not None:
            progress(total, total)

        db.insert_pairs(conn, run_id, to_persist)
        # Last, so only a run that finished vouches for what it scored.
        db.finish_run(conn, run_id, len(to_score), basis)
        buckets = db.bucket_counts(conn, run_id)
    finally:
        conn.close()

    return RunSummary(
        run_id=run_id,
        list_count=len(list_records),
        new_count=len(new_records),
        compared=compared,
        buckets=buckets,
        new_with_candidates=with_candidates,
        column_mapping_list=list_map,
        column_mapping_new=new_map,
        field_coverage_list=_field_coverage(list_records),
        field_coverage_new=_field_coverage(new_records),
        scored_count=len(to_score),
    )


def export_review(
    db_path: str | Path,
    out_path: str | Path,
    run_id: int | None = None,
    include_decided: bool = False,
) -> tuple[Path, int, dict[str, int]]:
    conn = db.connect(db_path)
    try:
        run_id = run_id or db.latest_run(conn)
        if run_id is None:
            raise ValueError("no runs in this database yet")
        rows = db.review_rows(conn, run_id)
        if not include_decided:
            rows = [r for r in rows if r["verdict"] is None]
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["bucket"]] = counts.get(row["bucket"], 0) + 1
        path = excel.write_review_workbook(rows, out_path, run_id)
    finally:
        conn.close()
    return path, len(rows), counts


def export_outcomes(
    db_path: str | Path,
    out_path: str | Path,
    run_id: int | None = None,
    *,
    confirmed_only: bool = False,
    since: int = 0,
) -> tuple[Path, int, dict[str, int]]:
    """Write what was *decided*, rather than what is still outstanding.

    `export_review` above is the worklist: by default it omits anything
    already decided, which is right for handing a reviewer their queue and
    exactly wrong as a record of the result. This is the other half.

    With confirmed_only, just the pairs a human called a match -- the artifact
    someone outside the review team acts on. Returns (path, rows, counts by
    verdict). `since` limits the superseded-outcome history to the current
    review cycle's (see db.decision_history).
    """
    conn = db.connect(db_path)
    try:
        run_id = run_id or db.latest_run(conn)
        if run_id is None:
            raise ValueError("no runs in this database yet")
        return _write_outcomes(
            conn, db.review_rows(conn, run_id), out_path, run_id, confirmed_only, since
        )
    finally:
        conn.close()


def export_outcomes_across(
    db_path: str | Path,
    out_path: str | Path,
    run_ids: list[int],
    *,
    confirmed_only: bool = False,
    since: int = 0,
) -> tuple[Path, int, dict[str, int]]:
    """`export_outcomes` over several runs, as one file.

    An outcome belongs to the pair, not the run, so a pair flagged by more
    than one run is listed once -- from the earliest run that flagged it, as
    the web review queue lists it.
    """
    conn = db.connect(db_path)
    try:
        seen: set[str] = set()
        rows = []
        for run_id in sorted(run_ids):
            for row in db.review_rows(conn, run_id):
                if row["pair_key"] not in seen:
                    seen.add(row["pair_key"])
                    rows.append(row)
        label = ", ".join(str(r) for r in sorted(run_ids)) or "none"
        return _write_outcomes(
            conn, rows, out_path, f"all ({label})", confirmed_only, since
        )
    finally:
        conn.close()


def _write_outcomes(
    conn,
    rows: list,
    out_path: str | Path,
    run_label: int | str,
    confirmed_only: bool,
    since: int = 0,
) -> tuple[Path, int, dict[str, int]]:
    rows = [r for r in rows if r["verdict"] is not None]
    if confirmed_only:
        # Proceed as per policy is a match too, decided outside the application.
        rows = [r for r in rows if r["verdict"] in ("match", "policy")]
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    # Each superseded outcome, beside the pair it was about. The outcome's
    # own fields replace the current ones; run_id stays the row's, so the
    # column means the same thing on both sheets.
    history = [
        {**dict(row), **{k: v for k, v in dict(old).items() if k != "run_id"}}
        for row in rows
        for old in db.decision_history(conn, row["pair_key"], since)[1:]
    ]
    path = excel.write_outcomes_workbook(
        rows,
        out_path,
        run_label,
        title=(
            "Pairs confirmed as the same person by a reviewer."
            if confirmed_only
            else "Every flagged pair that has been reviewed, with its outcome."
        ),
        history=history,
    )
    return path, len(rows), counts


def import_decisions(db_path: str | Path, workbook: str | Path) -> tuple[int, int]:
    """Returns (applied, skipped_unknown_key)."""
    decisions = excel.read_decisions(workbook)
    conn = db.connect(db_path)
    try:
        known = db.known_pair_keys(conn)
        run_id = db.latest_run(conn)
        applied = 0
        skipped = 0
        for item in decisions:
            if item["pair_key"] not in known:
                skipped += 1
                continue
            db.upsert_decision(
                conn,
                item["pair_key"],
                item["verdict"],
                item["reviewer"],
                item["notes"],
                run_id,
            )
            applied += 1
        conn.commit()
    finally:
        conn.close()
    return applied, skipped


def confirmed_duplicates(db_path: str | Path, run_id: int | None = None) -> list[dict]:
    """Pairs a human has confirmed as the same person."""
    conn = db.connect(db_path)
    try:
        run_id = run_id or db.latest_run(conn)
        rows = db.rows(
            conn,
            """SELECT n.source_row AS new_row, n.raw_name AS new_name,
                      l.source_row AS list_row, l.raw_name AS list_name,
                      p.total, p.bucket, d.reviewer, d.decided_at, d.notes
               FROM decisions d
               JOIN pairs p ON p.pair_key = d.pair_key AND p.run_id = :run_id
               JOIN records n ON n.record_id = p.new_record_id
               JOIN records l ON l.record_id = p.list_record_id
               WHERE d.verdict IN ('match', 'policy')
               ORDER BY p.total DESC""",
            {"run_id": run_id},
        )
        return [dict(r) for r in rows]
    finally:
        conn.close()
