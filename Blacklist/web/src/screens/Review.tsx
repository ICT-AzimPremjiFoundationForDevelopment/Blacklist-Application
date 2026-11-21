import { useCallback, useEffect, useMemo, useState } from "react";

import {
  APPLICANT_OUTCOME_LABEL,
  NO_MATCH_LABEL,
  applicantOutcome,
  SORT_LABEL,
  applyFilters,
  groupByApplicant,
  isComplete,
  sortRanks,
} from "../api/applicants";
import type {
  ApplicantFilter,
  ApplicantGroup,
  ApplicantSort,
  ListFilter,
} from "../api/applicants";
import type { UnmatchedApplicant } from "../api/types";
import {
  exportApplicantResults,
  useBulkPass,
  useQueueData,
  useRecordDecision,
  usePairs,
  useRuns,
} from "../api/hooks";
import { VERDICT_LABEL } from "../api/types";
import type { PairDetail, Verdict } from "../api/types";
import DecisionBar from "../components/DecisionBar";
import DownloadButton from "../components/DownloadButton";
import NewCycle from "../components/NewCycle";
import { ErrorNotice, Meter } from "../components/Layout";
import { FEATURE_BULK_PASS_BLACKLIST, FEATURE_RUNS } from "../features";
import PairCompare from "../components/PairCompare";
import PreviousVersion from "../components/PreviousVersion";
import QueueRail, { FilterBar, ListFilterBar } from "../components/QueueRail";

/**
 * Where a reviewer was last left off.
 *
 * Without a remembered position the reviewer lands on the first applicant
 * with a match still undecided -- correct for a queue worked front to back.
 * But a reviewer who went back to re-read applicant 12 and then closed the
 * tab expects 12, not 43, so the last applicant opened is remembered here
 * and wins.
 *
 * This is per-browser. Making it follow a reviewer between devices needs a
 * column on the server; see web/README.md.
 */
const positionKey = (runId: number | null) => `nm.review.pos.${runId ?? "all"}`;

function readPosition(runId: number | null): number | null {
  try {
    const raw = localStorage.getItem(positionKey(runId));
    const value = raw ? Number(raw) : NaN;
    return Number.isFinite(value) ? value : null;
  } catch {
    return null;
  }
}

function writePosition(runId: number | null, position: number) {
  try {
    localStorage.setItem(positionKey(runId), String(position));
  } catch {
    // Private browsing. Resume falls back to the first undecided applicant.
  }
}

const AUTO_ADVANCE_KEY = "nm.review.autoadvance";

/**
 * What happened to the last outcome recorded.
 *
 * Queue-level rather than attached to the open match, because with
 * advance-on-record the reviewer is already on the next one by the time the
 * save resolves. Naming the applicant is what makes it usable: a failure has
 * to say *which* outcome did not save, or the reviewer cannot go back to it.
 */
function SaveBanner({
  record,
  groups,
}: {
  record: ReturnType<typeof useRecordDecision>;
  groups: ApplicantGroup[];
}) {
  const pairKey = record.variables?.pairKey;
  if (!pairKey) return null;
  const group = groups.find((g) => g.pairs.some((p) => p.pair_key === pairKey));
  const index = group?.pairs.findIndex((p) => p.pair_key === pairKey) ?? -1;
  const where = group
    ? group.admission_name + (group.pairs.length > 1 ? `, match ${index + 1}` : "")
    : "that match";

  if (record.isPending) {
    return <span className="save-state saving">Saving {where}...</span>;
  }
  if (record.isError) {
    return (
      <span className="save-state failed" role="alert">
        {where} not saved: {record.error.message}
        <button
          className="btn btn-sm"
          onClick={() => record.mutate(record.variables!)}
          style={{ marginLeft: 8 }}
        >
          Retry
        </button>
      </span>
    );
  }
  if (record.isSuccess) {
    return (
      <span className="save-state saved">
        Saved {where} &mdash;{" "}
        {record.variables && VERDICT_LABEL[record.variables.verdict]}
      </span>
    );
  }
  return null;
}

const FIELD_LABEL: Record<keyof UnmatchedApplicant["fields"], string> = {
  name: "Name",
  father: "Father",
  mother: "Mother",
  dob: "Date of birth",
  mobile: "Mobile",
};

/** An applicant with no match: their record, and that there is nothing to decide. */
function UnmatchedCard({ applicant }: { applicant: UnmatchedApplicant }) {
  return (
    <div className="card">
      <div className="list-banner outcome-pass">{NO_MATCH_LABEL}</div>
      <div className="card-body dim" style={{ fontSize: 13 }}>
        No record on the classified list scored 45 or more against this
        applicant, so there is nothing to review.
      </div>
      <div className="scroll-x">
        <table className="compare">
          <thead>
            <tr>
              <th>Field</th>
              <th>Applicant List</th>
            </tr>
          </thead>
          <tbody>
            {(Object.keys(FIELD_LABEL) as (keyof typeof FIELD_LABEL)[]).map((field) => (
              <tr key={field}>
                <td className="field-name">{FIELD_LABEL[field]}</td>
                <td>
                  {applicant.fields[field] ? (
                    <span className="value">{applicant.fields[field]}</span>
                  ) : (
                    <span className="value missing">not provided</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mono faint card-body" style={{ margin: 0, fontSize: 12 }}>
        applicant row {applicant.admission_row}
        {applicant.admission_key && ` (id ${applicant.admission_key})`}
      </p>
      {applicant.previous && <PreviousVersion previous={applicant.previous} />}
    </div>
  );
}

/** The applicant's outcome, from all their matches together. */
function OutcomeCard({ group }: { group: ApplicantGroup }) {
  if (group.unmatched) {
    return (
      <div className="outcome-card outcome-pass" role="status">
        <strong>
          {group.admission_name}: {APPLICANT_OUTCOME_LABEL.pass}
        </strong>{" "}
        <span className="dim" style={{ fontSize: 12.5 }}>
          &mdash; {NO_MATCH_LABEL}
        </span>
      </div>
    );
  }
  const verdicts = group.pairs.map((p) => p.verdict);
  const outcome = applicantOutcome(verdicts);
  const failed = verdicts.filter((v) => v === "match").length;
  const passed = verdicts.filter((v) => v === "not_match").length;
  const count = group.pairs.length;
  const left = count - failed - passed;

  let detail: string;
  if (outcome === "fail") {
    detail =
      `${failed} of ${count} ${count === 1 ? "match" : "matches"} failed.` +
      (left ? ` Decide the remaining ${left} as well, so every match has a record.` : "");
  } else if (outcome === "pass") {
    detail = count === 1 ? "The match passed." : `All ${count} matches passed.`;
  } else {
    detail =
      `${passed} of ${count} passed so far. The applicant passes only when ` +
      "every match is a Pass; one Fail makes the applicant a Fail.";
  }

  return (
    <div className={`outcome-card outcome-${outcome}`} role="status">
      <strong>
        {group.admission_name}: {APPLICANT_OUTCOME_LABEL[outcome]}
      </strong>{" "}
      <span className="dim" style={{ fontSize: 12.5 }}>
        &mdash; {detail}
      </span>
    </div>
  );
}

/**
 * Pass every undecided Low match among the applicants on screen, after a
 * second click to confirm. Matches already decided -- a Fail above all -- are
 * left as they are, here and again on the server. Blacklist matches are
 * included only with FEATURE_BULK_PASS_BLACKLIST on; otherwise only Bluelist.
 */
function BulkPassBar({
  groups,
  runId,
}: {
  groups: ApplicantGroup[];
  runId: number | null;
}) {
  const bulk = useBulkPass(runId);
  const [confirming, setConfirming] = useState(false);
  const open = groups
    .map((g) =>
      g.pairs.filter(
        (p) =>
          p.bucket === "low" &&
          p.verdict === null &&
          (p.list_type === "blue" || FEATURE_BULK_PASS_BLACKLIST),
      ),
    )
    .filter((pairs) => pairs.length > 0);
  const pairKeys = open.flat().map((p) => p.pair_key);
  /** "low-score" with the flag on; "low-score Bluelist" without it. */
  const kind = FEATURE_BULK_PASS_BLACKLIST ? "low-score" : "low-score Bluelist";

  if (!pairKeys.length) {
    return (
      <div className="bulk-pass">
        <span className="faint">
          {bulk.data
            ? `Passed ${bulk.data.passed.length} ${kind} ${plural(bulk.data.passed.length, "match", "matches")}.`
            : `No ${kind} matches left to review here.`}
        </span>
      </div>
    );
  }

  const summary =
    `${pairKeys.length} ${kind} ${plural(pairKeys.length, "match", "matches")} ` +
    `for ${open.length} ${plural(open.length, "applicant", "applicants")}`;

  return (
    <div
      className={`bulk-pass bulk-pass-active${confirming ? " bulk-pass-confirming" : ""}`}
      role={confirming ? "alertdialog" : undefined}
      aria-labelledby="bulk-pass-title"
    >
      {confirming ? (
        <>
          <div className="bulk-pass-text">
            <strong id="bulk-pass-title" className="bulk-pass-title">
              Confirm: pass {summary}?
            </strong>
            <span>
              Each is recorded as a Pass under your name. Matches already
              decided are not changed.
            </span>
          </div>
          <div className="row bulk-pass-actions">
            <button
              type="button"
              className="btn btn-pass-all"
              disabled={bulk.isPending}
              autoFocus
              onClick={() =>
                bulk.mutate(pairKeys, { onSettled: () => setConfirming(false) })
              }
            >
              {bulk.isPending
                ? "Passing..."
                : `Yes, pass ${pairKeys.length} ${plural(pairKeys.length, "match", "matches")}`}
            </button>
            <button
              type="button"
              className="btn"
              disabled={bulk.isPending}
              onClick={() => setConfirming(false)}
            >
              Cancel
            </button>
          </div>
        </>
      ) : (
        <>
          <div className="bulk-pass-text">
            <strong id="bulk-pass-title" className="bulk-pass-title">
              {pairKeys.length} undecided {kind}{" "}
              {plural(pairKeys.length, "match", "matches")}
            </strong>
            <span className="dim">
              Clear them in one step instead of reviewing each one.
            </span>
          </div>
          <button
            type="button"
            className="btn btn-pass-all"
            onClick={() => setConfirming(true)}
          >
            Pass all {pairKeys.length} {kind}{" "}
            {plural(pairKeys.length, "match", "matches")}
          </button>
        </>
      )}
      {bulk.isError && <ErrorNotice error={bulk.error} />}
    </div>
  );
}

/**
 * Download the results of the applicants reviewed so far, optionally only
 * those whose review was finished between two dates (both inclusive).
 */
/**
 * What the latest scoring added, with a switch to show only those applicants.
 * Shown while any applicant carries a New or Updated tag.
 */
function LatestUploadNotice({
  changed,
  on,
  onToggle,
}: {
  changed: ApplicantGroup[];
  on: boolean;
  onToggle: (next: boolean) => void;
}) {
  if (!changed.length) return null;
  const fresh = changed.filter((g) => g.change === "new").length;
  const updated = changed.length - fresh;
  const toReview = changed.filter((g) => g.pairs.length > 0 && !isComplete(g)).length;
  const parts = [
    fresh > 0 && `${fresh} new ${plural(fresh, "applicant", "applicants")}`,
    updated > 0 && `${updated} with changed details`,
  ].filter(Boolean);
  return (
    <p className="notice latest-notice" role="status">
      <span>
        The latest upload added {parts.join(" and ")}.{" "}
        {toReview > 0
          ? `${toReview} of them ${toReview === 1 ? "has" : "have"} matches still to review.`
          : "None of them has a match left to review."}
      </span>
      <button type="button" className="btn btn-sm" onClick={() => onToggle(!on)}>
        {on ? "Show everyone" : "Show them"}
      </button>
    </p>
  );
}

function ResultsDownload({ decided, total }: { decided: number; total: number }) {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const today = localDay(new Date());
  const ranged = Boolean(from || to);
  const backwards = Boolean(from && to && from > to);

  return (
    <div className="results-download">
      <label className="row" style={{ gap: 6 }}>
        <span className="dim">Reviewed from</span>
        <input
          type="date"
          value={from}
          max={to || today}
          onChange={(event) => setFrom(event.target.value)}
          aria-label="Reviewed from"
        />
      </label>
      <label className="row" style={{ gap: 6 }}>
        <span className="dim">to</span>
        <input
          type="date"
          value={to}
          min={from || undefined}
          max={today}
          onChange={(event) => setTo(event.target.value)}
          aria-label="Reviewed to"
        />
      </label>
      {ranged && (
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            setFrom("");
            setTo("");
          }}
        >
          Clear
        </button>
      )}
      <DownloadButton
        title={
          ranged
            ? "Applicants whose review was finished in these dates, with the decision on each match"
            : `Every applicant reviewed so far (${decided} of ${total}), plus those with No Match, with the decision on each match`
        }
        disabled={backwards}
        onDownload={() => exportApplicantResults(from, to)}
      >
        Download
      </DownloadButton>
    </div>
  );
}

/** YYYY-MM-DD in the browser's own time zone, as a date input expects. */
function localDay(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function plural(n: number, one: string, many: string) {
  return n === 1 ? one : many;
}

export default function Review() {
  const [runFilter, setRunFilter] = useState<number | null>(null);
  /** The open applicant. */
  const [currentKey, setCurrentKey] = useState<string | null>(null);
  /** The match within it that the P and F keys act on. */
  const [activePair, setActivePair] = useState<string | null>(null);
  // Owned here rather than in DecisionBar so that a mouse click and a
  // keyboard shortcut record exactly the same thing. One per match.
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [autoAdvance, setAutoAdvance] = useState(() => {
    try {
      return localStorage.getItem(AUTO_ADVANCE_KEY) !== "0";
    } catch {
      return true;
    }
  });

  const runs = useRuns(FEATURE_RUNS);
  const queue = useQueueData(runFilter, true);
  const record = useRecordDecision(runFilter);

  const [filter, setFilter] = useState<ApplicantFilter>("all");
  const [listFilter, setListFilter] = useState<ListFilter>("all");
  /** Only the applicants the latest upload brought in or changed. */
  const [latestOnly, setLatestOnly] = useState(false);
  const groups = useMemo(
    () => groupByApplicant(queue.data?.pairs ?? [], queue.data?.unmatched ?? []),
    [queue.data],
  );
  const changed = useMemo(() => groups.filter((g) => g.change !== null), [groups]);
  /** Everyone, or only the latest upload's; the other filters apply within it. */
  const scoped = latestOnly ? changed : groups;
  /** The applicants the list filter leaves; the bucket counts are taken from these. */
  const onListShown = useMemo(() => applyFilters(scoped, listFilter, "all"), [scoped, listFilter]);
  const [sort, setSort] = useState<ApplicantSort>("pending-score");
  /**
   * The sort order, taken when the sort is chosen and kept while reviewing:
   * re-sorting live would move an applicant out from under the reviewer the
   * moment they decided it. Re-sort takes a fresh one.
   */
  const [ranks, setRanks] = useState<Map<string, number> | null>(null);
  const applySort = useCallback(
    (next: ApplicantSort) => {
      setSort(next);
      setRanks(next === "queue" ? null : sortRanks(groups, next));
    },
    [groups],
  );
  // Take the snapshot once the queue arrives and again when another run is
  // shown, so the default sort applies from the start. Until the effect runs,
  // the order is worked out on the spot, so the list never shows unsorted.
  useEffect(() => {
    if (!groups.length) return;
    setRanks(sort === "queue" ? null : sortRanks(groups, sort));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runFilter, queue.data?.run_id, groups.length === 0]);
  const order = ranks ?? (sort === "queue" || !groups.length ? null : sortRanks(groups, sort));
  /** The applicants both filters leave on screen, in the chosen order; moving and advancing stay within them. */
  const visible = useMemo(() => {
    const shown = applyFilters(scoped, listFilter, filter);
    if (!order) return shown;
    // Anyone who arrived since the sort goes after everyone ranked.
    const rankOf = (g: ApplicantGroup) => order.get(g.applicant_key) ?? Number.MAX_SAFE_INTEGER;
    return [...shown].sort((a, b) => rankOf(a) - rankOf(b));
  }, [scoped, listFilter, filter, order]);
  /** The snapshot no longer matches what has been decided since. */
  const sortStale = useMemo(() => {
    if (!ranks) return false;
    const fresh = sortRanks(groups, sort);
    return groups.some((g) => fresh.get(g.applicant_key) !== ranks.get(g.applicant_key));
  }, [groups, ranks, sort]);
  const index = visible.findIndex((g) => g.applicant_key === currentKey);
  const group = groups.find((g) => g.applicant_key === currentKey) ?? null;

  const pairKeys = useMemo(
    () => group?.pairs.map((p) => p.pair_key) ?? [],
    [group],
  );
  const details = usePairs(pairKeys, runFilter);
  const loaded = details
    .map((d) => d.data)
    .filter((d): d is PairDetail => d !== undefined);

  /** The first match of this applicant still without a Pass or Fail. */
  const firstOpen = useCallback(
    (target: ApplicantGroup, skip?: string) =>
      target.pairs.find(
        (p) => p.pair_key !== skip && p.verdict !== "match" && p.verdict !== "not_match",
      ),
    [],
  );

  const open = useCallback(
    (next: ApplicantGroup) => {
      setCurrentKey(next.applicant_key);
      setActivePair((firstOpen(next) ?? next.pairs[0])?.pair_key ?? null);
      if (next.queue_position !== null) writePosition(runFilter, next.queue_position);
    },
    [runFilter, firstOpen],
  );

  // A new filter opens its first applicant still to review, unless the open
  // one is already in it.
  const showFiltered = useCallback(
    (list: ListFilter, bucket: ApplicantFilter, only: boolean) => {
      setListFilter(list);
      setFilter(bucket);
      setLatestOnly(only);
      const shown = applyFilters(only ? changed : groups, list, bucket);
      if (shown.some((g) => g.applicant_key === currentKey)) return;
      const target = shown.find((g) => !isComplete(g)) ?? shown[0];
      if (target) open(target);
    },
    [groups, changed, currentKey, open],
  );
  const applyFilter = useCallback(
    (next: ApplicantFilter) => showFiltered(listFilter, next, latestOnly),
    [showFiltered, listFilter, latestOnly],
  );
  const applyLatestOnly = useCallback(
    (next: boolean) => showFiltered(listFilter, filter, next),
    [showFiltered, listFilter, filter],
  );
  const applyListFilter = useCallback(
    (next: ListFilter) => showFiltered(next, filter, latestOnly),
    [showFiltered, filter, latestOnly],
  );

  // Land on the resume position once the queue arrives, and whenever the run
  // filter changes. Deliberately not dependent on `groups` identity, so a
  // refetch after recording an outcome does not yank the reviewer back.
  useEffect(() => {
    if (!groups.length) return;
    const remembered = readPosition(runFilter);
    // No Match applicants have no position either, so an unset one must not
    // be looked up: null === null would open the first of them.
    const target =
      (remembered !== null ? groups.find((g) => g.queue_position === remembered) : undefined) ??
      visible.find((g) => !isComplete(g)) ??
      groups[0]!;
    setCurrentKey(target.applicant_key);
    setActivePair((firstOpen(target) ?? target.pairs[0])?.pair_key ?? null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runFilter, queue.data?.run_id, queue.data?.pairs.length]);

  const step = useCallback(
    (delta: number) => {
      if (index < 0) return;
      const next = visible[index + delta];
      if (next) open(next);
    },
    [index, visible, open],
  );

  /** The next applicant with a match still undecided, else simply the next one. */
  const advance = useCallback(() => {
    if (index < 0) return;
    const after = visible.slice(index + 1).find((g) => !isComplete(g));
    const target = after ?? visible[index + 1];
    if (target) open(target);
  }, [index, visible, open]);

  // Reset the notes boxes when the open applicant changes, so a note typed
  // against one match cannot follow the reviewer onto another.
  const notesSignature = loaded
    .map((d) => `${d.pair_key}:${d.decision?.notes ?? ""}`)
    .join("|");
  useEffect(() => {
    setNotes(
      Object.fromEntries(loaded.map((d) => [d.pair_key, d.decision?.notes ?? ""])),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notesSignature]);

  const decide = useCallback(
    (pairKey: string | null, verdict: Verdict) => {
      if (!pairKey || !group) return;
      // Revising an outcome is not progress through the queue, so it does not
      // move on. A reviewer who went back to change a match wants to see the
      // superseded outcome they just created, not be moved off it.
      const isRevision = loaded.find((d) => d.pair_key === pairKey)?.decision != null;
      setActivePair(pairKey);
      record.mutate(
        { pairKey, verdict, notes: notes[pairKey] ?? "" },
        {
          onSuccess: () => {
            if (isRevision) return;
            // Every match is decided before the applicant is finished, so
            // the next match here comes before the next applicant.
            const nextMatch = firstOpen(group, pairKey);
            if (nextMatch) setActivePair(nextMatch.pair_key);
            else if (autoAdvance) advance();
          },
        },
      );
    },
    [group, loaded, record, notes, firstOpen, autoAdvance, advance],
  );

  // Keyboard review. Ignored while the reviewer is in a notes box.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "TEXTAREA" ||
          target.tagName === "INPUT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (event.metaKey || event.ctrlKey || event.altKey) return;

      switch (event.key.toLowerCase()) {
        case "p":
          decide(activePair, "not_match");
          break;
        case "f":
          decide(activePair, "match");
          break;
        case "j":
        case "arrowdown":
          event.preventDefault();
          step(1);
          break;
        case "k":
        case "arrowup":
          event.preventDefault();
          step(-1);
          break;
        default:
          return;
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [decide, step, activePair]);

  // Applicants with a match: those are the ones with something to review.
  const matched = groups.filter((g) => g.pairs.length > 0);
  const total = matched.length;
  const decided = matched.filter(isComplete).length;

  if (queue.isLoading) {
    return <p className="dim">Loading matches...</p>;
  }
  if (queue.isError) {
    return <ErrorNotice error={queue.error} />;
  }

  const loadError = details.find((d) => d.isError)?.error;

  return (
    <>
      <div className="row" style={{ marginBottom: 14 }}>
        <div>
          <h1>Review Matches</h1>
          <p className="lede" style={{ marginBottom: 0 }}>
            Outcomes are recorded as you make them. There is no save step.
          </p>
        </div>
        <div className="spacer" />

        {FEATURE_RUNS && (
          <label className="row" style={{ gap: 6, fontSize: 12.5 }}>
            <span className="dim">Run</span>
            <select
              value={runFilter ?? ""}
              onChange={(event) =>
                setRunFilter(event.target.value ? Number(event.target.value) : null)
              }
            >
              <option value="">All runs</option>
              {(runs.data ?? []).map((run) => (
                <option key={run.run_id} value={run.run_id}>
                  Run {run.run_id}
                </option>
              ))}
            </select>
          </label>
        )}

        <ResultsDownload decided={decided} total={total} />
      </div>

      <NewCycle />

      <LatestUploadNotice changed={changed} on={latestOnly} onToggle={applyLatestOnly} />

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <div className="row" style={{ gap: 12 }}>
            <strong>
              Reviewed {decided} of {total} applicants
            </strong>
            <Meter done={decided} total={total} />
            <span className="faint" style={{ fontSize: 12.5 }}>
              an applicant is reviewed once every match has a Pass or Fail
              &mdash; applicants with no match pass the check and are not counted
            </span>
          </div>
          <div className="row" style={{ gap: 14 }}>
            <SaveBanner record={record} groups={groups} />
            <label className="row" style={{ gap: 6, fontSize: 12.5 }}>
              <input
                type="checkbox"
                checked={autoAdvance}
                onChange={(event) => {
                  const value = event.target.checked;
                  setAutoAdvance(value);
                  try {
                    localStorage.setItem(AUTO_ADVANCE_KEY, value ? "1" : "0");
                  } catch {
                    // Preference simply will not persist.
                  }
                }}
              />
              <span className="dim">Next applicant when done</span>
            </label>
            <span className="faint mono" style={{ fontSize: 12 }}>
              p pass &middot; f fail &middot; j/k move
            </span>
          </div>
        </div>
      </div>

      <div className="review">
        <aside className="card rail">
          <div className="card-head" style={{ paddingBottom: 8 }}>
            <h2>Applicants</h2>
            <div className="row sort-control" style={{ gap: 6 }}>
              <label className="row" style={{ gap: 6 }}>
                <span className="dim">Sort</span>
                <select
                  value={sort}
                  onChange={(event) => applySort(event.target.value as ApplicantSort)}
                >
                  {(Object.keys(SORT_LABEL) as ApplicantSort[]).map((key) => (
                    <option key={key} value={key}>
                      {SORT_LABEL[key]}
                    </option>
                  ))}
                </select>
              </label>
              {sort !== "queue" && (
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={!sortStale}
                  title={
                    sortStale
                      ? "Some applicants have been reviewed since the list was sorted"
                      : "The list is in order"
                  }
                  onClick={() => applySort(sort)}
                >
                  Re-sort
                </button>
              )}
            </div>
          </div>
          {changed.length > 0 && (
            <div className="filters" role="group" aria-label="Filter by upload">
              <button
                type="button"
                className={`filter-chip latest-chip${latestOnly ? " on" : ""}`}
                aria-pressed={latestOnly}
                onClick={() => applyLatestOnly(!latestOnly)}
              >
                <span className="change-tag change-new" aria-hidden="true">
                  New
                </span>
                From latest upload <span className="count">{changed.length}</span>
              </button>
            </div>
          )}
          <ListFilterBar groups={scoped} filter={listFilter} onChange={applyListFilter} />
          <FilterBar groups={onListShown} filter={filter} onChange={applyFilter} />
          {filter === "low" && (
            <BulkPassBar key={listFilter} groups={visible} runId={runFilter} />
          )}
          <QueueRail groups={visible} currentKey={currentKey} onPick={open} />
        </aside>

        <section>
          {group && <OutcomeCard group={group} />}
          {loadError && <ErrorNotice error={loadError} />}
          {group?.unmatched && <UnmatchedCard applicant={group.unmatched} />}
          {group && group.pairs.length > 0 && (
            <div className="matches">
              {group.pairs.map((summary, matchIndex) => {
                const detail = details[matchIndex]?.data;
                return (
                  <div
                    key={summary.pair_key}
                    className="match"
                    onClick={() => setActivePair(summary.pair_key)}
                  >
                    {group.pairs.length > 1 && (
                      <p className="match-label">
                        Match {matchIndex + 1} of {group.pairs.length}
                      </p>
                    )}
                    {!detail ? (
                      <p className="dim">Loading match...</p>
                    ) : (
                      <>
                        <PairCompare pair={detail} />
                        <DecisionBar
                          pair={detail}
                          record={record}
                          notes={notes[summary.pair_key] ?? ""}
                          onNotesChange={(value) =>
                            setNotes((old) => ({ ...old, [summary.pair_key]: value }))
                          }
                          onDecide={(verdict) => decide(summary.pair_key, verdict)}
                          active={activePair === summary.pair_key}
                        />
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          {!groups.length && (
            <div className="card">
              <p className="empty">
                Nothing flagged in this run. Nothing to review.
              </p>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
