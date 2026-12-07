import { isDecided } from "./types";
import type {
  ApplicantChange,
  Bucket,
  ClassifiedLost,
  ListType,
  PairSummary,
  UnmatchedApplicant,
  Verdict,
} from "./types";

/**
 * One applicant and every classified-list match flagged against them.
 *
 * The queue is served pair by pair; the reviewer works applicant by
 * applicant. Each match gets its own Pass or Fail, and the applicant's
 * outcome follows from them (see applicantOutcome). An applicant with no
 * match at all has nothing to review and has passed the check.
 */
export interface ApplicantGroup {
  applicant_key: string;
  /**
   * The queue position of the applicant's first match, used as its number.
   * Null for an applicant with no match, who has no place in the queue.
   */
  queue_position: number | null;
  admission_name: string;
  /** Best match first: the order the server lists them in. Empty when unmatched. */
  pairs: PairSummary[];
  /** Set when nothing on the classified list came close. */
  unmatched: UnmatchedApplicant | null;
  /** New or updated in the latest upload; null when carried over. */
  change: ApplicantChange | null;
  /** Earlier decisions whose classified entry was removed or no longer matches. */
  classified_lost: ClassifiedLost[];
}

/** A match of this applicant needs deciding again: its classified entry changed. */
export function needsClassifiedCheck(group: ApplicantGroup): boolean {
  return group.pairs.some((p) => p.classified_change?.needs_recheck);
}

/** Anything about this applicant's classified entries the reviewer should see. */
export function hasClassifiedAlert(group: ApplicantGroup): boolean {
  return needsClassifiedCheck(group) || group.classified_lost.length > 0;
}

export const CHANGE_LABEL: Record<ApplicantChange, string> = {
  new: "New",
  updated: "Updated",
};

export type ApplicantOutcome = "pass" | "fail" | "policy" | "pending";

export const APPLICANT_OUTCOME_LABEL: Record<ApplicantOutcome, string> = {
  pass: "Pass",
  fail: "Fail",
  policy: "Proceed as per policy",
  pending: "Pending",
};

export const NO_MATCH_LABEL = "No matches found";

/**
 * Fail as soon as any match is a Fail. Pass only when every match is a Pass.
 * Anything else -- a match not yet decided, or an older "unsure" -- is still
 * pending.
 */
export function applicantOutcome(verdicts: (Verdict | null)[]): ApplicantOutcome {
  if (verdicts.some((v) => v === "match")) return "fail";
  // A match too, decided outside the application. Fail, the stricter, wins.
  if (verdicts.some((v) => v === "policy")) return "policy";
  if (verdicts.length > 0 && verdicts.every((v) => v === "not_match")) return "pass";
  return "pending";
}

export function groupOutcome(group: ApplicantGroup): ApplicantOutcome {
  return group.unmatched ? "pass" : applicantOutcome(group.pairs.map((p) => p.verdict));
}

/** Every match has a Pass or Fail. Trivially true with no match to decide. */
export function isComplete(group: ApplicantGroup): boolean {
  return group.pairs.every((p) => isDecided(p.verdict));
}

/**
 * Matched applicants in queue order -- each sits where their first match
 * does -- then applicants with no match, in the order the server lists them.
 */
export function groupByApplicant(
  pairs: PairSummary[],
  unmatched: UnmatchedApplicant[] = [],
  lost: ClassifiedLost[] = [],
): ApplicantGroup[] {
  const groups = new Map<string, ApplicantGroup>();
  for (const pair of pairs) {
    const existing = groups.get(pair.applicant_key);
    if (existing) {
      existing.pairs.push(pair);
      existing.change = existing.change === "updated" ? "updated" : (pair.change ?? existing.change);
    } else {
      groups.set(pair.applicant_key, {
        applicant_key: pair.applicant_key,
        queue_position: pair.queue_position,
        admission_name: pair.admission_name,
        pairs: [pair],
        unmatched: null,
        change: pair.change ?? null,
        classified_lost: [],
      });
    }
  }
  for (const applicant of unmatched) {
    if (groups.has(applicant.applicant_key)) continue;
    groups.set(applicant.applicant_key, {
      applicant_key: applicant.applicant_key,
      queue_position: null,
      admission_name: applicant.admission_name,
      pairs: [],
      unmatched: applicant,
      change: applicant.change ?? null,
      classified_lost: [],
    });
  }
  for (const item of lost) {
    groups.get(item.applicant_key)?.classified_lost.push(item);
  }
  return [...groups.values()];
}

/** What the applicant list can be narrowed to. */
export type ApplicantFilter = "all" | Bucket | "none";

/** A matched applicant is filed under their best match's bucket. */
export function filterKey(group: ApplicantGroup): Exclude<ApplicantFilter, "all"> {
  return group.pairs[0]?.bucket ?? "none";
}

/** Which classified list the applicant list can be narrowed to. */
export type ListFilter = "all" | ListType;

/** An applicant is on a list's filter if any of their matches is on that list. */
export function onList(group: ApplicantGroup, list: ListType): boolean {
  return group.pairs.some((p) => p.list_type === list);
}

/** The list filter first, then the bucket filter within it. */
export function applyFilters(
  groups: ApplicantGroup[],
  list: ListFilter,
  bucket: ApplicantFilter,
): ApplicantGroup[] {
  return groups.filter(
    (g) =>
      (list === "all" || onList(g, list)) && (bucket === "all" || filterKey(g) === bucket),
  );
}

/** The applicant's highest match score; null with no match. */
export function bestScore(group: ApplicantGroup): number | null {
  return group.pairs.length ? Math.max(...group.pairs.map((p) => p.total)) : null;
}

/** The order the applicant list can be shown in. */
export type ApplicantSort =
  | "pending-score"
  | "score-desc"
  | "score-asc"
  | "pending-first"
  | "reviewed-first"
  | "name-asc"
  | "queue";

export const SORT_LABEL: Record<ApplicantSort, string> = {
  "pending-score": "Not reviewed first, score high to low",
  "score-desc": "Score: high to low",
  "score-asc": "Score: low to high",
  "pending-first": "Not reviewed first",
  "reviewed-first": "Reviewed first",
  "name-asc": "Name: A to Z",
  queue: "Default order",
};

/**
 * Where each applicant goes under a sort, by their review status and score at
 * the time of sorting. No Match applicants have no score and need no review,
 * so they go last under every sort. Ties keep queue order.
 */
export function sortRanks(groups: ApplicantGroup[], sort: ApplicantSort): Map<string, number> {
  const status = (g: ApplicantGroup) => {
    if (sort === "pending-score" || sort === "pending-first") return isComplete(g) ? 1 : 0;
    if (sort === "reviewed-first") return isComplete(g) ? 0 : 1;
    return 0;
  };
  const score = (g: ApplicantGroup) => {
    const best = bestScore(g) ?? 0;
    if (sort === "pending-score" || sort === "score-desc") return -best;
    if (sort === "score-asc") return best;
    return 0;
  };
  const order = groups
    .map((g, index) => ({ g, index }))
    .sort((a, b) => {
      if (sort === "queue") return a.index - b.index;
      const none = Number(!!a.g.unmatched) - Number(!!b.g.unmatched);
      const name =
        sort === "name-asc"
          ? a.g.admission_name.localeCompare(b.g.admission_name, "en", { sensitivity: "base" })
          : 0;
      return (
        none || name || status(a.g) - status(b.g) || score(a.g) - score(b.g) || a.index - b.index
      );
    });
  return new Map(order.map(({ g }, rank) => [g.applicant_key, rank]));
}
