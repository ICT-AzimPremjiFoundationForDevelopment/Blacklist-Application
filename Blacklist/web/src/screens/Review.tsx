import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  APPLICANT_OUTCOME_LABEL,
  NO_MATCH_LABEL,
  applicantOutcome,
  hasClassifiedAlert,
  needsClassifiedCheck,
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
import { allowedVerdicts, isDecided, isMatchVerdict, noteRequired, VERDICT_LABEL } from "../api/types";
import type { PairDetail, Verdict } from "../api/types";
import { ClassifiedChangePanel, ClassifiedLostPanel } from "../components/ClassifiedChange";
import DecisionBar from "../components/DecisionBar";
import DecisionClash from "../components/DecisionClash";
import type { Clash } from "../components/DecisionClash";
import { ApiError } from "../api/client";
import DownloadButton from "../components/DownloadButton";
import NewCycle from "../components/NewCycle";
import { displayDay, ErrorNotice, formatCount, Meter } from "../components/Layout";
import { FEATURE_BULK_PASS_BLACKLIST, FEATURE_NEW_ROUND, FEATURE_RUNS } from "../features";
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
  if (record.isError && record.error instanceof ApiError && record.error.status === 409) {
    return (
      <span className="save-state failed" role="alert">
        {where} not saved: someone else decided it first. See the match.
      </span>
    );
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
        No one on the classified list has a matching score of 30 or more for
        this applicant. There is nothing to review.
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
  const policy = verdicts.filter((v) => v === "policy").length;
  const passed = verdicts.filter((v) => v === "not_match").length;
  const count = group.pairs.length;
  const left = count - failed - policy - passed;
  const rest = left ? ` Please decide the other ${left} too, so every match has a decision.` : "";
  const of = (n: number) => `${n} of ${count} ${count === 1 ? "match" : "matches"} ${n === 1 ? "is" : "are"}`;

  let detail: string;
  if (outcome === "fail") {
    detail =
      `${of(failed)} marked Fail.` +
      (policy ? ` ${policy} ${policy === 1 ? "is" : "are"} marked Proceed as per policy.` : "") +
      rest;
  } else if (outcome === "policy") {
    detail =
      `${of(policy)} marked Proceed as per policy. This means the applicant is the ` +
      "listed student, and the final decision is made outside this app." +
      rest;
  } else if (outcome === "pass") {
    detail = count === 1 ? "The match is marked Pass." : `All ${count} matches are marked Pass.`;
  } else {
    detail =
      `${of(passed)} marked Pass so far. The applicant passes only if every match ` +
      "is marked Pass.";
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
 * included only with FEATURE_BULK_PASS_BLACKLIST on; otherwise only Greylist.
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
          (p.list_type === "grey" || FEATURE_BULK_PASS_BLACKLIST),
      ),
    )
    .filter((pairs) => pairs.length > 0);
  const pairKeys = open.flat().map((p) => p.pair_key);
  /** "Low" with the flag on; "Low Greylist" without it. */
  const kind = FEATURE_BULK_PASS_BLACKLIST ? "Low" : "Low Greylist";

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
              Mark them all as Pass in one step.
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
  const noMatch = changed.filter((g) => g.pairs.length === 0).length;
  const parts = [
    fresh > 0 && `${formatCount(fresh)} new ${plural(fresh, "applicant", "applicants")}`,
    updated > 0 &&
      `${formatCount(updated)} ${plural(updated, "applicant", "applicants")} with changed details`,
  ].filter(Boolean);
  return (
    <p className="notice latest-notice" role="status">
      <span>
        Latest upload added {parts.join(" and ")}.{" "}
        {formatCount(noMatch)} {plural(noMatch, "has", "have")} no matches.{" "}
        {formatCount(toReview)} {plural(toReview, "has", "have")} matches still to review.
      </span>
      <button type="button" className="btn btn-sm" onClick={() => onToggle(!on)}>
        {on ? "Show all matches pending review" : "Show new matches"}
      </button>
    </p>
  );
}

/**
 * Applicants with a decision whose classified entry has since changed: a
 * match to decide again, or an earlier match that is gone. Shown while there
 * are any, with a switch to show only them.
 */
function ClassifiedChangeNotice({
  alerted,
  on,
  onToggle,
}: {
  alerted: ApplicantGroup[];
  on: boolean;
  onToggle: (next: boolean) => void;
}) {
  if (!alerted.length) return null;
  const toCheck = alerted.filter(needsClassifiedCheck);
  const pairs = toCheck.flatMap((g) => g.pairs.filter((p) => p.classified_change?.needs_recheck));
  const details = pairs.filter((p) => p.classified_change!.kind !== "list").length;
  const moved = pairs.filter((p) => p.classified_change!.kind !== "fields").length;
  const lost = alerted.reduce((sum, g) => sum + g.classified_lost.length, 0);
  const parts = [
    details > 0 && `${formatCount(details)} with changed details`,
    moved > 0 && `${formatCount(moved)} moved between the Greylist and the Blacklist`,
  ].filter(Boolean);
  return (
    <p className="notice classified-notice" role="alert">
      <span>
        {toCheck.length > 0 && (
          <>
            <strong>
              The classified list changed for {formatCount(toCheck.length)}{" "}
              {plural(toCheck.length, "applicant", "applicants")} who already had a decision.
            </strong>{" "}
            {formatCount(pairs.length)} {plural(pairs.length, "match needs", "matches need")} checking
            again: {parts.join(" and ")}.{" "}
          </>
        )}
        {lost > 0 &&
          `${formatCount(lost)} earlier ${plural(lost, "match is", "matches are")} no longer shown because the classified entry was removed or no longer matches.`}
      </span>
      <button type="button" className="btn btn-sm" onClick={() => onToggle(!on)}>
        {on ? "Show all applicants" : "Show these applicants"}
      </button>
    </p>
  );
}

function ResultsDownload({ decided, total }: { decided: number; total: number }) {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const today = displayDay(new Date());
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
            : `Every applicant reviewed so far (${formatCount(decided)} of ${formatCount(total)}), plus applicants with no matches, with the decision on each match`
        }
        disabled={backwards}
        onDownload={() => exportApplicantResults(from, to)}
      >
        Download
      </DownloadButton>
    </div>
  );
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
  /**
   * Everyone, only the applicants the latest upload brought in or changed, or
   * only those whose classified entry changed after a decision.
   */
  const [scope, setScope] = useState<"all" | "latest" | "classified">("all");
  const latestOnly = scope === "latest";
  const classifiedOnly = scope === "classified";
  const groups = useMemo(
    () =>
      groupByApplicant(
        queue.data?.pairs ?? [],
        queue.data?.unmatched ?? [],
        queue.data?.classified_lost ?? [],
      ),
    [queue.data],
  );
  const changed = useMemo(() => groups.filter((g) => g.change !== null), [groups]);
  const alerted = useMemo(() => groups.filter(hasClassifiedAlert), [groups]);
  /** The applicants in a scope; the other filters apply within it. */
  const inScope = useCallback(
    (next: "all" | "latest" | "classified") =>
      next === "latest" ? changed : next === "classified" ? alerted : groups,
    [groups, changed, alerted],
  );
  const scoped = inScope(scope);
  /** The applicants the list filter leaves; the bucket counts are taken from these. */
  const onListShown = useMemo(() => applyFilters(scoped, listFilter, "all"), [scoped, listFilter]);
  const [sort, setSort] = useState<ApplicantSort>("pending-score");
  /**
   * The sort order, taken when the sort is chosen and kept while reviewing:
   * re-sorting live would move an applicant out from under the reviewer the
   * moment they decided it. Re-sort takes a fresh one.
   */
  const [ranks, setRanks] = useState<Map<string, number> | null>(null);
  /** The match whose Fail or Proceed as per policy waits on the second-match prompt. */
  const [pendingFail, setPendingFail] = useState<{
    key: string;
    verdict: Verdict;
    replaceVersion?: number;
  } | null>(null);
  /** A save refused because a colleague decided the match after it was opened here. */
  const [clash, setClash] = useState<Clash | null>(null);
  /** The match whose decision was blocked because its note was missing. */
  const [noteMissing, setNoteMissing] = useState<{ key: string; verdict: Verdict } | null>(
    null,
  );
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
  const details = usePairs(pairKeys, runFilter, queue.data?.latest_run_id ?? null);
  const loaded = details
    .map((d) => d.data)
    .filter((d): d is PairDetail => d !== undefined);

  /** The first match of this applicant still without a Pass or Fail. */
  const firstOpen = useCallback(
    (target: ApplicantGroup, skip?: string) =>
      target.pairs.find(
        (p) => p.pair_key !== skip && !isDecided(p.verdict),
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
    (list: ListFilter, bucket: ApplicantFilter, next: "all" | "latest" | "classified") => {
      setListFilter(list);
      setFilter(bucket);
      setScope(next);
      const shown = applyFilters(inScope(next), list, bucket);
      if (shown.some((g) => g.applicant_key === currentKey)) return;
      const target = shown.find((g) => !isComplete(g)) ?? shown[0];
      if (target) open(target);
    },
    [inScope, currentKey, open],
  );
  const applyFilter = useCallback(
    (next: ApplicantFilter) => showFiltered(listFilter, next, scope),
    [showFiltered, listFilter, scope],
  );
  const applyLatestOnly = useCallback(
    (next: boolean) => showFiltered(listFilter, filter, next ? "latest" : "all"),
    [showFiltered, listFilter, filter],
  );
  const applyClassifiedOnly = useCallback(
    (next: boolean) => showFiltered(listFilter, filter, next ? "classified" : "all"),
    [showFiltered, listFilter, filter],
  );
  const applyListFilter = useCallback(
    (next: ListFilter) => showFiltered(next, filter, scope),
    [showFiltered, filter, scope],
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
  // against one match cannot follow the reviewer onto another. When a
  // recorded note changes -- a colleague's decision arriving with the
  // 30-second refresh -- a box is updated only if the reviewer has not typed
  // in it: their own words are never replaced under them.
  const notesSignature = loaded
    .map((d) => `${d.pair_key}:${d.decision?.notes ?? ""}`)
    .join("|");
  const recordedNotes = useRef<Record<string, string>>({});
  useEffect(() => {
    const incoming = Object.fromEntries(
      loaded.map((d) => [d.pair_key, d.decision?.notes ?? ""]),
    );
    setNotes((typed) =>
      Object.fromEntries(
        Object.entries(incoming).map(([key, recorded]) => {
          const box = typed[key];
          const untouched = box === undefined || box === (recordedNotes.current[key] ?? "");
          return [key, untouched ? recorded : box];
        }),
      ),
    );
    recordedNotes.current = incoming;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notesSignature]);

  // The prompt belongs to the open applicant; moving on dismisses it.
  useEffect(() => {
    setPendingFail(null);
    setNoteMissing(null);
    setClash(null);
  }, [currentKey]);

  /**
   * This applicant's other matches already found to be them -- Fail or
   * Proceed as per policy -- as "Match 1: Name (Fail)".
   */
  const otherFails = useCallback(
    (pairKey: string) =>
      (group?.pairs ?? []).flatMap((p, i) =>
        p.pair_key !== pairKey && p.verdict && isMatchVerdict(p.verdict)
          ? [`Match ${i + 1}: ${p.blacklist_name} (${VERDICT_LABEL[p.verdict]})`]
          : [],
      ),
    [group],
  );

  const decide = useCallback(
    /**
     * `replaceVersion`: the reviewer chose "Replace" on a clash, so the
     * decision on record at that version is replaced on purpose.
     */
    (pairKey: string | null, verdict: Verdict, confirmed = false, replaceVersion?: number) => {
      if (!pairKey || !group) return;
      const listType = group.pairs.find((p) => p.pair_key === pairKey)?.list_type ?? "black";
      // Not offered here (the A key on a Blacklist match): nothing to do.
      if (!allowedVerdicts(listType).includes(verdict)) return;
      const secondMatch = isMatchVerdict(verdict) && !confirmed && otherFails(pairKey).length > 0;
      // A required note that is missing blocks the save. A second match has
      // its own prompt, which asks for the note itself.
      if (noteRequired(listType, verdict) && !(notes[pairKey] ?? "").trim() && !secondMatch) {
        setActivePair(pairKey);
        setNoteMissing({ key: pairKey, verdict });
        return;
      }
      setNoteMissing(null);
      if (secondMatch) {
        const already = isMatchVerdict(group.pairs.find((p) => p.pair_key === pairKey)?.verdict);
        // Already a match with its reason recorded: re-recording (a changed
        // note, say) needs no second asking.
        if (!(already && (notes[pairKey] ?? "").trim())) {
          setActivePair(pairKey);
          setPendingFail({ key: pairKey, verdict, replaceVersion });
          return;
        }
      }
      setPendingFail(null);
      setClash(null);
      // Revising an outcome is not progress through the queue, so it does not
      // move on. A reviewer who went back to change a match wants to see the
      // superseded outcome they just created, not be moved off it.
      const isRevision = loaded.find((d) => d.pair_key === pairKey)?.decision != null;
      setActivePair(pairKey);
      // Which decision this screen showed: the save is refused, not applied
      // over it, if a colleague has decided since.
      const expectedVersion =
        replaceVersion ?? loaded.find((d) => d.pair_key === pairKey)?.decision_version;
      record.mutate(
        { pairKey, verdict, notes: notes[pairKey] ?? "", expectedVersion },
        {
          onError: (error) => {
            const body = error instanceof ApiError ? (error.body as Record<string, unknown> | null) : null;
            if (error instanceof ApiError && error.status === 409 && body?.code === "decision_changed") {
              setClash({
                pairKey,
                verdict,
                current: (body.current as Clash["current"]) ?? null,
                currentVersion: Number(body.current_version ?? 0),
              });
            }
          },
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
    [group, loaded, record, notes, firstOpen, autoAdvance, advance, otherFails],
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
        case "a":
          decide(activePair, "policy");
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
      <div className="row page-head">
        <div>
          <h1>Review Matches</h1>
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

      <ClassifiedChangeNotice alerted={alerted} on={classifiedOnly} onToggle={applyClassifiedOnly} />

      <LatestUploadNotice changed={changed} on={latestOnly} onToggle={applyLatestOnly} />

      <div className="card progress-card">
        <div className="card-head">
          <div className="row" style={{ gap: 12 }}>
            <strong>
              Reviewed {formatCount(decided)} of {formatCount(total)} applicants
            </strong>
            <Meter done={decided} total={total} />
            <span className="faint" style={{ fontSize: 12.5 }}>
              An applicant counts as reviewed when each of their matches is marked
              Pass, Fail or Proceed as per policy. Applicants with no matches are
              not counted.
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
              P Pass &middot; F Fail &middot; A Proceed as per policy &middot; J/K
              next/previous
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
          {(changed.length > 0 || alerted.length > 0) && (
            <div className="filters" role="group" aria-label="Filter by upload">
              {alerted.length > 0 && (
                <button
                  type="button"
                  className={`filter-chip latest-chip${classifiedOnly ? " on" : ""}`}
                  aria-pressed={classifiedOnly}
                  onClick={() => applyClassifiedOnly(!classifiedOnly)}
                >
                  <span className="change-tag change-classified" aria-hidden="true">
                    Changed
                  </span>
                  Classified entry changed <span className="count">{alerted.length}</span>
                </button>
              )}
              {changed.length > 0 && (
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
              )}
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
          {group && <ClassifiedLostPanel items={group.classified_lost} />}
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
                    data-pair-key={summary.pair_key}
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
                        {/* First, so it is seen before the comparison it changes. */}
                        {detail.classified_change && (
                          <ClassifiedChangePanel change={detail.classified_change} />
                        )}
                        <PairCompare pair={detail} />
                        {clash?.pairKey === summary.pair_key && (
                          <DecisionClash
                            clash={clash}
                            busy={record.isPending}
                            onKeep={() => {
                              setClash(null);
                              record.reset();
                            }}
                            onReplace={() =>
                              decide(summary.pair_key, clash.verdict, false, clash.currentVersion)
                            }
                          />
                        )}
                        <DecisionBar
                          pair={detail}
                          record={record}
                          notes={notes[summary.pair_key] ?? ""}
                          onNotesChange={(value) => {
                            setNotes((old) => ({ ...old, [summary.pair_key]: value }));
                            if (value.trim() && noteMissing?.key === summary.pair_key) {
                              setNoteMissing(null);
                            }
                          }}
                          noteMissing={
                            noteMissing?.key === summary.pair_key ? noteMissing.verdict : null
                          }
                          onDecide={(verdict) => decide(summary.pair_key, verdict)}
                          active={activePair === summary.pair_key}
                          failCheck={
                            pendingFail?.key === summary.pair_key
                              ? {
                                  verdict: pendingFail.verdict,
                                  others: otherFails(summary.pair_key),
                                }
                              : null
                          }
                          onConfirmFail={() =>
                            pendingFail &&
                            decide(
                              summary.pair_key,
                              pendingFail.verdict,
                              true,
                              pendingFail.replaceVersion,
                            )
                          }
                          onCancelFail={() => setPendingFail(null)}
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
                No matches found. There is nothing to review.
              </p>
            </div>
          )}
        </section>
      </div>

      {FEATURE_NEW_ROUND && <NewCycle />}
    </>
  );
}
