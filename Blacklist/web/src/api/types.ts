/**
 * The API contract. Every type here is served by the backend; the review
 * types are api/routes/review.py.
 */

export type Role = "Blacklist Owner" | "Admission Team";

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
  started_at: string | null;
  finished_at: string | null;
}

export interface Run {
  run_id: number;
  created_at: string | null;
  list_count: number | null;
  new_count: number | null;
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

export type Verdict = "match" | "not_match" | "unsure";
export type Bucket = "strong" | "medium" | "low";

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
  bucket: Bucket;
  total: number;
  admission_name: string;
  blacklist_name: string;
  /** The current outcome, or null when this pair is still outstanding. */
  verdict: Verdict | null;
}

export interface PairDetail extends PairSummary {
  coverage: number;
  rank: number;
  fields: FieldCompare[];
  contradictions: string[];
  flags: string[];
  admission_row: number;
  admission_key: string | null;
  blacklist_row: number;
  blacklist_key: string | null;
  /** Current outcome. */
  decision: Decision | null;
  /** Superseded outcomes, newest first. Kept, never erased. */
  history: Decision[];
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
  pairs: PairSummary[];
}
