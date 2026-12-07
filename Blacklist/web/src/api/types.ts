/**
 * The API contract. Every type here is served by the backend; the review
 * types are api/routes/review.py.
 */

export type Role = "Blacklist Owner" | "Admission Team";

/**
 * What users see for each role. The values above are what the API sends and
 * checks, so they stay; only the displayed name changes.
 */
export const ROLE_LABEL: Record<Role, string> = {
  "Blacklist Owner": "Classified List Owner",
  "Admission Team": "Admission Team",
};

export interface Session {
  subject: string;
  email: string;
  display_name: string | null;
  /**
   * The single role this session is acting under -- empty while someone
   * entitled to both has not chosen. Blacklist Owner and Admission Team are
   * never held at once: the Admission Team adjudicates matches, so one person
   * holding both could add a blacklist entry and then adjudicate a match
   * against it unreviewed.
   */
  roles: Role[];
  /** Everything the directory entitles them to. */
  available_roles: Role[];
  role_choice_required: boolean;
}

export interface UploadedFile {
  file_id: number;
  kind: "blacklist" | "admission";
  original_name: string;
  sha256: string;
  byte_size: number;
  row_count: number | null;
  sheet_name: string | null;
  uploaded_by_email: string;
  uploaded_at: string;
  is_active: boolean;
  /** Null for a file uploaded before the check existed, or unreadable. */
  date_check: DateCheck | null;
}

/**
 * The upload's date-of-birth check. A warning only: the file is accepted
 * either way. Rows are the numbers Excel shows; no cell contents are sent.
 */
export interface DateCheck {
  /** The header read as date of birth, or null when none was found. */
  column: string | null;
  /** Non-blank date cells. */
  checked: number;
  blank: number;
  year_only: number;
  problems: {
    kind: "unreadable" | "future" | "too_early";
    count: number;
    /** The first few row numbers; `count` may be larger. */
    rows: number[];
  }[];
}

/** The classified-list version runs score against. Never its name or rows. */
export interface BlacklistStatus {
  active: {
    /** The active file's id, as runs name it in blacklist_file_id. */
    version: number;
    activated_at: string;
    row_count: number | null;
  } | null;
}

export type JobState = "queued" | "running" | "done" | "failed";

export interface Job {
  job_id: number;
  state: JobState;
  admission_file_id: number;
  blacklist_file_id: number;
  run_id: number | null;
  progress_done: number;
  progress_total: number;
  error: string | null;
  created_at: string;
  /** Who started the run: their name, else their email. Null if unknown. */
  created_by_name: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface Run {
  run_id: number;
  created_at: string | null;
  list_count: number | null;
  new_count: number | null;
  /**
   * Of new_count, the applicants scored in this run. The rest were unchanged
   * since an earlier run, whose results stand. Null for runs from before
   * carry-over, which scored everyone.
   */
  scored_count: number | null;
  pair_count: number | null;
  buckets: { strong: number; medium: number; low: number };
  decided: number;
  blacklist_file_id: number;
  admission_file_id: number;
}

export interface FilePreview {
  file_id: number;
  original_name: string;
  columns: string[];
  rows: Record<string, string | number | boolean | null>[];
  row_count: number | null;
  truncated: boolean;
}

// ===========================================================================
// Review
// ===========================================================================

export type Verdict = "match" | "not_match" | "unsure" | "policy";

/**
 * What reviewers see for each stored verdict. The stored values are unchanged
 * so the API, the database and the review workbook keep working: a pair that
 * passes is `not_match`, one that fails is `match`. `unsure` can no longer be
 * recorded from the UI but older outcomes may still carry it.
 */
export const VERDICT_LABEL: Record<Verdict, string> = {
  not_match: "Pass",
  match: "Fail",
  unsure: "Unsure",
  policy: "Proceed as per policy",
};

/**
 * Outcomes that say the applicant IS the classified entry: Fail, and Proceed
 * as per policy -- a match whose decision is taken outside this application.
 */
export function isMatchVerdict(v: Verdict | null | undefined): boolean {
  return v === "match" || v === "policy";
}

/**
 * The outcomes a reviewer may choose for a match. Proceed as per policy is for
 * Greylist matches only; a Blacklist match is a Pass or a Fail. The server
 * holds the same rule (api/routes/review.py).
 */
export function allowedVerdicts(listType: ListType): Verdict[] {
  return listType === "grey" ? ["not_match", "match", "policy"] : ["not_match", "match"];
}

/**
 * Whether choosing `verdict` needs a note. Blacklist: Pass. Greylist: Pass or
 * Proceed as per policy. Fail never does (a second match for one applicant
 * has its own rule). Bulk Pass on Low matches is exempt. Same rule as the server.
 */
export function noteRequired(listType: ListType, verdict: Verdict): boolean {
  if (verdict === "not_match") return true;
  return listType === "grey" && verdict === "policy";
}

/** A Pass, Fail or Proceed as per policy: the match has its outcome. */
export function isDecided(v: Verdict | null | undefined): boolean {
  return v === "match" || v === "not_match" || v === "policy";
}

export type Bucket = "strong" | "medium" | "low";

/** What reviewers see. The stored value stays `strong` for the API, database and workbook. */
export const BUCKET_LABEL: Record<Bucket, string> = { strong: "high", medium: "medium", low: "low" };

/** The classified list splits into a Black list and a Grey list. A record with no label is Black. */
export type ListType = "black" | "grey";

export const LIST_TYPE_LABEL: Record<ListType, string> = {
  black: "Match with Blacklisted student",
  grey: "Match with Greylisted student",
};

/** One recorded outcome. Never mutated: a change appends a new one. */
export interface Decision {
  verdict: Verdict;
  reviewer: string;
  /** Null for outcomes imported from a review workbook, which carry a name only. */
  reviewer_email: string | null;
  decided_at: string;
  notes: string | null;
}

/** One field, both sides, as the review workbook lays it out. */
export interface FieldCompare {
  field: "name" | "father" | "mother" | "dob" | "mobile";
  admission: string | null;
  blacklist: string | null;
  /** Points earned of this field's weight; null when neither side had it. */
  score: number | null;
  weight: number | null;
  /** dob_tier / mobile_tier, where the engine produces one. */
  tier: string | null;
  contradicts: boolean;
}

/** A row in the queue rail: enough to render the list, not the comparison. */
export interface PairSummary {
  pair_key: string;
  /**
   * Fixed 1-based position, assigned when the run is created and stable for
   * the life of the pair. Later runs append, so positions are never
   * renumbered and never interleaved.
   */
  queue_position: number;
  run_id: number;
  /** The applicant this pair belongs to; pairs sharing it are that applicant's matches. */
  applicant_key: string;
  bucket: Bucket;
  total: number;
  admission_name: string;
  blacklist_name: string;
  /** Which classified list the matched record is on. */
  list_type: ListType;
  /** The current outcome, or null when this pair is still outstanding. */
  verdict: Verdict | null;
  /** Queue only: what the latest scoring did to this applicant. */
  change?: ApplicantChange | null;
  /** Queue only: the classified entry changed after a decision on it. */
  classified_change?: ClassifiedChangeSummary | null;
}

/**
 * "new": the latest upload brought this applicant in for the first time.
 * "updated": they were known, and the latest upload changed their details.
 */
export type ApplicantChange = "new" | "updated";

/** What the classified file says about a listing. Null where it says nothing. */
export interface ListingDetails {
  spoc_reference: string | null;
  created_by: string | null;
  created_date: string | null;
  last_modified_by: string | null;
  last_modified_date: string | null;
  reason: string | null;
  comments: string | null;
  campus: string | null;
}

/** In the order the classified file's columns are listed in. */
export const LISTING_LABEL: Record<keyof ListingDetails, string> = {
  spoc_reference: "SPOC reference",
  created_by: "Created By",
  created_date: "Created Date",
  last_modified_by: "Last Modified By",
  last_modified_date: "Last Modified Date",
  reason: "Reason",
  comments: "Comments",
  campus: "Campus",
};

export interface PairDetail extends PairSummary {
  coverage: number;
  /**
   * What every field's points were multiplied by: 1 normally, less when too
   * little information could be compared. Null from runs that predate it.
   */
  confidence: number | null;
  rank: number;
  fields: FieldCompare[];
  contradictions: string[];
  flags: string[];
  admission_row: number;
  admission_key: string | null;
  blacklist_row: number;
  blacklist_key: string | null;
  /** The classified record's listing details. */
  listing: ListingDetails;
  /** Current outcome. */
  decision: Decision | null;
  /**
   * Which outcome this screen shows (0: none yet). Sent back when deciding,
   * so a colleague's decision made since is caught rather than replaced.
   */
  decision_version: number;
  /** Superseded outcomes, newest first. Kept, never erased. */
  history: Decision[];
  /** Earlier versions of this applicant, when their data has changed since. */
  previous: PreviousVersion | null;
  /** The classified entry changed after a decision on its earlier version. */
  classified_change?: ClassifiedChange | null;
}

/** "Blacklist" or "Greylist": a list's name, for sentences. */
export const LIST_TYPE_NAME: Record<ListType, string> = { black: "Blacklist", grey: "Greylist" };

/** One comparison field on a classified entry, before and after a change. */
export interface FieldChange {
  field: FieldCompare["field"];
  before: string | null;
  after: string | null;
}

/** What kind of change: comparison fields, a move between lists, or both. */
export type ClassifiedChangeKind = "fields" | "list" | "both";

/** Queue only: the classified entry behind this match changed after a decision. */
export interface ClassifiedChangeSummary {
  kind: ClassifiedChangeKind;
  /** True until someone decides this match again, after the change. */
  needs_recheck: boolean;
}

/** The classified entry behind a match changed after a decision on its earlier version. */
export interface ClassifiedChange extends ClassifiedChangeSummary {
  fields: FieldChange[];
  list_type_before: ListType;
  list_type_after: ListType;
  /** The decision made against the earlier version of the entry. */
  earlier: Decision;
  /** The screening that brought the change in. */
  changed_in_run: number;
}

/**
 * An earlier decision whose classified entry was removed, or changed so that
 * it no longer matches the applicant. Nothing is left to decide.
 */
export interface ClassifiedLost {
  /** The applicant's admission ID. */
  applicant_key: string;
  blacklist_key: string;
  blacklist_name: string;
  /** The list the entry was on when it was decided. */
  list_type: ListType;
  reason: "removed" | "no_longer_matches";
  /** For no_longer_matches: what changed on the entry. */
  fields: FieldChange[];
  list_type_after: ListType | null;
  earlier: Decision;
}

/** An outcome recorded against an earlier version of the applicant. */
export interface PriorOutcome extends Decision {
  run_id: number;
  blacklist_name: string;
  blacklist_key: string | null;
  list_type: ListType;
  bucket: Bucket;
  total: number;
}

/**
 * The same admission ID was scored before with different data. Context for
 * the reviewer only: these outcomes judged data that has since changed, so
 * none of them is carried over as this version's outcome.
 */
export interface PreviousVersion {
  admission_key: string;
  previous_run_id: number;
  /** Fields that differ from the most recent earlier version. */
  changes: { field: FieldCompare["field"]; before: string | null; after: string | null }[];
  /** Outcomes against the same classified record as this pair. */
  same_entry: PriorOutcome[];
  /** Outcomes against classified records this version no longer matches. */
  elsewhere: PriorOutcome[];
}

/** An applicant nothing on the classified list came close to: No Match - BL Check Passed. */
export interface UnmatchedApplicant {
  applicant_key: string;
  run_id: number;
  /** What the latest scoring did to this applicant. */
  change?: ApplicantChange | null;
  admission_name: string;
  admission_row: number;
  admission_key: string | null;
  /** The applicant's values exactly as submitted; null where not provided. */
  fields: Record<FieldCompare["field"], string | null>;
  /** Earlier versions of this applicant, when their data has changed since. */
  previous: PreviousVersion | null;
}

/** A fresh start for the team's shared review. See api/routes/cycles.py. */
export interface ReviewCycle {
  cycle_id: number;
  started_at: string;
  started_by: string;
  reason: string;
}

/**
 * The current review cycle, and what starting a new one would archive --
 * the warning shown before anyone confirms.
 */
export interface CycleSummary {
  /** Null before the first new cycle was ever started. */
  cycle: ReviewCycle | null;
  /** The runs a new cycle would archive. Sent back when starting one. */
  run_ids: number[];
  applicants: number;
  /** Every match decided Pass or Fail. */
  applicants_reviewed: number;
  /** At least one match still without a Pass or Fail. */
  applicants_open: number;
  /** Nothing on the classified list came close. */
  applicants_unmatched: number;
  matches_decided: number;
  matches_open: number;
  /** Everyone who recorded an outcome in this cycle. */
  reviewers: string[];
  /** Queued or running scoring jobs; a new cycle waits for them. */
  open_jobs: number;
}

export interface ReviewQueue {
  /** Null when the queue spans every run the caller can see. */
  run_id: number | null;
  /**
   * Flagged pairs only. Admissions with no flagged pair are absent, because
   * they represent no work -- so `total` is the denominator shown to the user.
   */
  total: number;
  decided: number;
  /**
   * Where to drop the reviewer in. The first outstanding pair in queue order,
   * so a queue worked front to back resumes exactly where it was left.
   */
  resume_position: number;
  /** The run whose new and updated applicants are tagged. */
  latest_run_id?: number | null;
  pairs: PairSummary[];
  /** Applicants with no match. Not counted in `total`: there is nothing to review. */
  unmatched: UnmatchedApplicant[];
  /** Earlier decisions whose classified entry was removed or no longer matches. */
  classified_lost?: ClassifiedLost[];
}
