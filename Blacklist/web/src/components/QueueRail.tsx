import { useEffect, useRef } from "react";

import {
  APPLICANT_OUTCOME_LABEL,
  CHANGE_LABEL,
  NO_MATCH_LABEL,
  bestScore,
  filterKey,
  groupOutcome,
  hasClassifiedAlert,
  isComplete,
  onList,
} from "../api/applicants";
import type {
  ApplicantFilter,
  ApplicantGroup,
  ApplicantOutcome,
  ListFilter,
} from "../api/applicants";
import { BUCKET_LABEL } from "../api/types";
import { isDecided } from "../api/types";
import type { ListType } from "../api/types";

const LIST_FILTER_LABEL: Record<ListType, string> = {
  black: "Match with Blacklist",
  grey: "Match with Greylist",
};

/**
 * The classified-list filters, above the buckets, so a reviewer can take one
 * list's matches first. An applicant with matches on both lists is under both.
 * Clicking the active one again shows everyone.
 */
export function ListFilterBar({
  groups,
  filter,
  onChange,
}: {
  groups: ApplicantGroup[];
  filter: ListFilter;
  onChange: (next: ListFilter) => void;
}) {
  return (
    <div className="filters list-filters" role="group" aria-label="Filter by classified list">
      {(Object.keys(LIST_FILTER_LABEL) as ListType[]).map((list) => {
        const count = groups.filter((g) => onList(g, list)).length;
        return (
          <button
            key={list}
            type="button"
            className={`filter-chip list-chip-${list}${filter === list ? " on" : ""}`}
            aria-pressed={filter === list}
            aria-label={`${LIST_FILTER_LABEL[list]}, ${count}`}
            onClick={() => onChange(filter === list ? "all" : list)}
          >
            <span className="list-swatch" aria-hidden="true" />
            {LIST_FILTER_LABEL[list]} <span className="count">{count}</span>
          </button>
        );
      })}
    </div>
  );
}

/** Bucket, shown as a letter as well as a colour. */
const FILTER_LETTER: Record<Exclude<ApplicantFilter, "all">, string> = {
  strong: "H",
  medium: "M",
  low: "L",
  none: "N",
};

export const FILTER_LABEL: Record<Exclude<ApplicantFilter, "all">, string> = {
  ...BUCKET_LABEL,
  none: NO_MATCH_LABEL,
};

/** Shorter text for the filter buttons, so they fit the rail; the full label is on hover. */
const CHIP_LABEL: Record<Exclude<ApplicantFilter, "all">, string> = {
  ...BUCKET_LABEL,
  none: "No matches",
};

/**
 * Applicant outcome, shown as a glyph as well as a colour.
 *
 * The palette reuses the same red for `strong` (High) and Fail, and the same
 * amber for `medium` and pending, so hue alone cannot carry both signals in
 * one row -- the shape is what distinguishes them.
 */
const OUTCOME_GLYPH: Record<ApplicantOutcome, string> = {
  pass: "✓", // check
  fail: "✗", // ballot x
  policy: "!", // a match, decided outside the application
  pending: "", // the empty ring is the mark
};

/** The verdict-mark colour classes are keyed by the stored verdict. */
const OUTCOME_CLASS: Record<ApplicantOutcome, string> = {
  pass: " v-not_match",
  fail: " v-match",
  policy: " v-policy",
  pending: "",
};

/**
 * The bucket filters, which double as the legend: High, Medium, Low and
 * No Match. Clicking the active one again shows everyone.
 */
export function FilterBar({
  groups,
  filter,
  onChange,
}: {
  groups: ApplicantGroup[];
  filter: ApplicantFilter;
  onChange: (next: ApplicantFilter) => void;
}) {
  const counts: Record<Exclude<ApplicantFilter, "all">, number> = {
    strong: 0,
    medium: 0,
    low: 0,
    none: 0,
  };
  for (const group of groups) counts[filterKey(group)] += 1;

  return (
    <div className="filters" role="group" aria-label="Filter applicants">
      <button
        type="button"
        className={`filter-chip${filter === "all" ? " on" : ""}`}
        aria-pressed={filter === "all"}
        onClick={() => onChange("all")}
      >
        All <span className="count">{groups.length}</span>
      </button>
      {(Object.keys(FILTER_LETTER) as Exclude<ApplicantFilter, "all">[]).map((key) => (
        <button
          key={key}
          type="button"
          className={`filter-chip b-${key}${filter === key ? " on" : ""}`}
          aria-pressed={filter === key}
          aria-label={`${FILTER_LABEL[key]}, ${counts[key]}`}
          title={FILTER_LABEL[key]}
          onClick={() => onChange(filter === key ? "all" : key)}
        >
          <span className="bucket-mark" style={{ padding: "0 3px" }}>
            {FILTER_LETTER[key]}
          </span>
          {CHIP_LABEL[key]} <span className="count">{counts[key]}</span>
        </button>
      ))}
    </div>
  );
}

/**
 * The applicants, one row each, in a fixed order.
 *
 * A matched applicant is numbered by the server-assigned position of their
 * first match, and positions are never renumbered -- so a gap in the numbers
 * is information (a second match, or a filter), not a bug to paper over.
 * Applicants with no match follow, unnumbered: they have no place in the
 * queue because there is nothing to review.
 */
export default function QueueRail({
  groups,
  currentKey,
  onPick,
}: {
  groups: ApplicantGroup[];
  currentKey: string | null;
  onPick: (group: ApplicantGroup) => void;
}) {
  const currentRef = useRef<HTMLButtonElement | null>(null);

  // Keep the open applicant visible when it changes by keyboard rather than click.
  useEffect(() => {
    currentRef.current?.scrollIntoView({ block: "nearest" });
  }, [currentKey]);

  return (
    <div className="rail-list">
      {groups.map((group) => {
        const isCurrent = group.applicant_key === currentKey;
        const key = filterKey(group);
        const best = group.pairs[0];
        const outcome = groupOutcome(group);
        const decided = group.pairs.filter((p) => isDecided(p.verdict)).length;
        const many = group.pairs.length > 1;
        const score = bestScore(group);
        const partial = outcome !== "pending" && !!best && !isComplete(group);

        let second: string;
        if (!best) second = NO_MATCH_LABEL;
        else if (many) second = `${group.pairs.length} matches · ${decided} of ${group.pairs.length} decided`;
        else second = best.blacklist_name;

        return (
          <button
            key={group.applicant_key}
            ref={isCurrent ? currentRef : null}
            type="button"
            className={[
              "rail-item",
              `b-${key}`,
              isCurrent ? "current" : "",
              // An unmatched applicant needs no review, but is not dimmed as
              // reviewed: nobody has looked at them.
              best && isComplete(group) ? "done" : "",
            ]
              .filter(Boolean)
              .join(" ")}
            onClick={() => onPick(group)}
            aria-current={isCurrent ? "true" : undefined}
            title={
              `${group.admission_name} — ` +
              (!best
                ? NO_MATCH_LABEL
                : many
                  ? `${group.pairs.length} matches, best ${BUCKET_LABEL[best.bucket]} ${best.total.toFixed(1)}`
                  : `vs ${best.blacklist_name}, ${BUCKET_LABEL[best.bucket]} ${best.total.toFixed(1)}`) +
              ` — ${APPLICANT_OUTCOME_LABEL[outcome]}`
            }
          >
            <span className="pos">{group.queue_position ?? ""}</span>
            <span className="bucket-mark" aria-label={FILTER_LABEL[key]}>
              {FILTER_LETTER[key]}
            </span>
            <span className="who">
              <span className="who-name">{group.admission_name}</span>
              {group.change && (
                <span
                  className={`change-tag change-${group.change}`}
                  title={
                    group.change === "new"
                      ? "First brought in by the latest upload"
                      : "Details changed in the latest upload"
                  }
                >
                  {CHANGE_LABEL[group.change]}
                </span>
              )}
              {hasClassifiedAlert(group) && (
                <span
                  className="change-tag change-classified"
                  title="The classified entry behind a decision on this applicant changed"
                >
                  Classified entry changed
                </span>
              )}
              <br />
              <span className="faint" style={{ fontSize: 11.5 }}>
                {second}
              </span>
            </span>
            <span
              className="rail-score"
              aria-label={score === null ? undefined : `${many ? "best match score" : "match score"} ${score.toFixed(1)}`}
              title={many ? "Best match score" : "Match score"}
            >
              {score === null ? "" : score.toFixed(1)}
            </span>
            <span
              // A Fail (or Proceed as per policy) settles the outcome before
              // every match is decided, but the applicant is not reviewed
              // until they all are -- the sort and the progress count say so.
              // A solid mark would read as done, so an open one is outlined.
              className={`verdict-mark${OUTCOME_CLASS[outcome]}${
                partial ? " partial" : ""
              }`}
              aria-label={
                outcome === "pending"
                  ? "not yet decided"
                  : partial
                    ? `${APPLICANT_OUTCOME_LABEL[outcome]} so far, ${decided} of ${group.pairs.length} matches decided`
                    : APPLICANT_OUTCOME_LABEL[outcome]
              }
              title={
                partial
                  ? `${APPLICANT_OUTCOME_LABEL[outcome]} so far. ${group.pairs.length - decided} more to decide.`
                  : undefined
              }
            >
              {OUTCOME_GLYPH[outcome]}
            </span>
          </button>
        );
      })}
      {!groups.length && <p className="empty">No applicants in this filter.</p>}
    </div>
  );
}
