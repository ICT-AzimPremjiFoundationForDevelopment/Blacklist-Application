/**
 * An in-browser stand-in for the API.
 *
 * The review endpoints do not exist server-side yet, so this exists to make
 * the screens real and reviewable now. Two things make it worth more than a
 * pile of static fixtures:
 *
 *   - Decisions are written to localStorage, so immediate-save, resume and
 *     outcome history are genuinely exercised. Record a few outcomes, reload,
 *     and the queue comes back where it was.
 *   - Outcomes are appended, never overwritten, matching the agreed rule that
 *     a changed outcome keeps the previous one with its reviewer and time.
 *
 * Delete this file once the real endpoints land. Nothing imports it except
 * client.ts, and only when VITE_API_MOCK=1.
 */

import { FEATURE_BULK_PASS_BLACKLIST } from "../features";
import { NO_MATCH_LABEL, groupByApplicant, isComplete } from "./applicants";
import type { ApplicantGroup } from "./applicants";
import type {
  CycleSummary,
  Decision,
  FieldCompare,
  Job,
  ListingDetails,
  ListType,
  PairDetail,
  PairSummary,
  PreviousVersion,
  ReviewQueue,
  Role,
  Run,
  Session,
  UnmatchedApplicant,
  UploadedFile,
  Verdict,
} from "./types";

const STORE_KEY = "nm.mock.v1";

interface Store {
  session: Session | null;
  /** pair_key -> outcomes, oldest first. The last is the current one. */
  decisions: Record<string, Decision[]>;
  /** The classified file uploaded in the mock, which replaced the fixture one. */
  uploads?: UploadedFile[];
  /** The active classified-list version; null once it has been deleted. */
  activeBlacklist?: number | null;
  /** file_id -> when it was last made active. */
  activatedAt?: Record<string, string>;
  /** The latest review cycle started in the mock. */
  cycle?: CycleSummary["cycle"];
}

function load(): Store {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (raw) return JSON.parse(raw) as Store;
  } catch {
    // Private browsing, or cleared site data. Start fresh.
  }
  return { session: null, decisions: {} };
}

function save(store: Store) {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(store));
  } catch {
    // Nothing to do; the mock simply will not remember across reloads.
  }
}

let store = load();

// ---------------------------------------------------------------------------
// Fixture data, generated deterministically so positions are stable
// ---------------------------------------------------------------------------

function rng(seed: number) {
  let state = seed;
  return () => {
    state = (state * 1103515245 + 12345) & 0x7fffffff;
    return state / 0x7fffffff;
  };
}

const FIRST = [
  "Ramesh", "Lakshmi", "Priya", "Arun", "Geeta", "Imran", "Sunil", "Mary",
  "Nazir", "Deepa", "Krishna", "Usha", "Farhan", "Rekha", "Sanjay", "Pushpa",
  "Manoj", "Shivakumar", "Chandrashekar", "Elizabeth", "Prathap", "Sandhya",
];
const LAST = [
  "Kumar", "Naidu", "Sharma", "Hegde", "Nair", "Reddy", "Patil", "Shetty",
  "Khan", "Singh", "Rao", "Desai", "Gowda", "Menon", "Ansari", "Mukherjee",
];
/** A plausible transliteration variant, so pairs look like real near-matches. */
function vary(name: string, r: () => number): string {
  const moves: ((s: string) => string)[] = [
    (s) => s.replace(/a$/, "aa"),
    (s) => s.replace(/^(.)(.)/, "$1i$2"),
    (s) => s.replace(/sh/i, "s"),
    (s) => s.replace(/v/i, "w"),
    (s) => s.slice(0, -1),
    (s) => `${s[0]}.`,
    (s) => s.toUpperCase(),
  ];
  const move = moves[Math.floor(r() * moves.length)]!;
  return move(name) || name;
}

function dob(r: () => number): string {
  const day = 1 + Math.floor(r() * 28);
  const month = 1 + Math.floor(r() * 12);
  const year = 1955 + Math.floor(r() * 50);
  return `${String(day).padStart(2, "0")}/${String(month).padStart(2, "0")}/${year}`;
}

function mobile(r: () => number): string {
  return `9${Math.floor(r() * 900000000 + 100000000)}`;
}

interface Seeded {
  summary: PairSummary;
  detail: Omit<PairDetail, "decision" | "history" | "verdict" | "previous">;
}

/** Listing details for a mock classified record; every fifth has none. */
function mockListing(position: number): ListingDetails {
  const r = rng(7919 * position);
  const pick = <T,>(items: T[]) => items[Math.floor(r() * items.length)]!;
  if (position % 5 === 0) {
    return {
      spoc_reference: null, created_by: null, created_date: null, last_modified_by: null,
      last_modified_date: null, reason: null, comments: null, campus: null,
    };
  }
  const people = ["Anitha R.", "Suresh K.", "Meera Pillai", "Rahul Desai"];
  const day = (month: number) =>
    `2025-${String(month).padStart(2, "0")}-${String(1 + Math.floor(r() * 28)).padStart(2, "0")}`;
  const created = 1 + Math.floor(r() * 6);
  const modified = r() < 0.6;
  return {
    spoc_reference: `SPOC-${String(1000 + Math.floor(r() * 9000))}`,
    created_by: pick(people),
    created_date: day(created),
    last_modified_by: modified ? pick(people) : null,
    last_modified_date: modified ? `${day(created + 1 + Math.floor(r() * 5))} 1${Math.floor(r() * 8)}:30` : null,
    reason: pick([
      "Misconduct during the previous programme",
      "Fee default",
      "Submitted forged documents",
      "Asked to be withdrawn by the sponsoring partner",
    ]),
    comments: r() < 0.5 ? pick(["Reviewed by the campus committee.", "Escalated to the registrar.", "Follow up with the SPOC before admitting."]) : null,
    campus: pick(["Bengaluru", "Bhopal", "Dehradun", "Kalaburagi", "Udham Singh Nagar"]),
  };
}

function buildPairs(): Seeded[] {
  const r = rng(20261001);
  const out: Seeded[] = [];
  let position = 0;

  // Run 1 (86 pairs), then run 2 (32 pairs) appended -- never interleaved.
  for (const [runId, count] of [
    [1, 86],
    [2, 32],
  ] as const) {
    for (let i = 0; i < count; i += 1) {
      position += 1;
      const first = FIRST[Math.floor(r() * FIRST.length)]!;
      const last = LAST[Math.floor(r() * LAST.length)]!;
      const admissionName = `${first} ${last}`;
      const blacklistName =
        r() < 0.25 ? admissionName : `${vary(first, r)} ${vary(last, r)}`;

      // Each field is decided ONCE, and its value, score and tier are all
      // derived from that decision.
      //
      // They used to be three independent draws from the generator, which
      // produced rows the engine could never produce: a blacklist mobile that
      // was absent while the tier beside it read "exact". compare_mobile()
      // and compare_dob() both return ("missing", 0.0) the moment either side
      // is empty, so a tier naming a comparison can only appear where there
      // was something to compare.
      const fatherA = `${FIRST[Math.floor(r() * FIRST.length)]} ${last}`;
      const motherA = r() < 0.3 ? null : `${FIRST[Math.floor(r() * FIRST.length)]} ${last}`;
      const dobA = r() < 0.2 ? null : dob(r);
      const mobileA = r() < 0.15 ? null : mobile(r);

      // The tier and the fraction of the weight earned are decided together,
      // because a tier names the outcome of a comparison: "exact" cannot
      // coexist with a zero score, and neither can appear at all unless both
      // sides had a value.
      let dobB: string | null = null;
      let dobSim = 0;
      let dobTier = "missing";
      if (dobA) {
        const draw = r();
        if (draw < 0.35) {
          dobB = dobA;
          dobSim = 1;
          dobTier = "exact";
        } else if (draw < 0.5) {
          // Same year, different day and month: the engine's year_only tier.
          dobB = `01/01/${dobA.split("/")[2]}`;
          dobSim = 0.4;
          dobTier = "year_only";
        }
      }

      let mobileB: string | null = null;
      let mobileSim = 0;
      let mobileTier = "missing";
      if (mobileA) {
        const draw = r();
        if (draw < 0.3) {
          mobileB = mobileA;
          mobileSim = 1;
          mobileTier = "exact";
        } else if (draw < 0.45) {
          // One digit out, credited at cfg.mobile_typo_credit (0.6).
          mobileB =
            mobileA.slice(0, -1) + String((Number(mobileA.slice(-1)) + 1) % 10);
          mobileSim = 0.6;
          mobileTier = "typo";
        } else if (draw < 0.6) {
          mobileB = mobile(r);
          mobileSim = 0;
          mobileTier = "differs";
        }
      }

      // Drawn once: `parentSim` consumes random numbers, so drawing inside a
      // rebuild would hand back different people each time and the fixture
      // would stop being deterministic.
      const fatherB = fatherA && r() < 0.6 ? vary(fatherA, r) : null;
      const motherB = motherA && r() < 0.4 ? vary(motherA, r) : null;
      const fatherContradicts = Boolean(fatherA && fatherB) && r() < 0.08;
      const fatherSim = fatherContradicts ? r() * 0.25 : 0.5 + r() * 0.5;
      const motherSim = 0.5 + r() * 0.5;
      let nameSim = 0.45 + r() * 0.55;

      // Base weights, and how much of each was earned as a fraction. Weights
      // are redistributed over the fields actually present, which is why a
      // real row can read "33.1 / 28": in the project's own Vipin/viipin
      // pair only name and mobile were comparable, so name's effective weight
      // was 28/48*100 = 58.3, and 33.14 of that was earned. The pair's total
      // is then just the sum of the field scores -- 33.14 + 22.36 = 55.5,
      // exactly as the engine recorded it.
      const base = { name: 28, father: 14, mother: 14, dob: 24, mobile: 20 };
      const present = {
        name: true,
        father: Boolean(fatherA && fatherB),
        mother: Boolean(motherA && motherB),
        dob: Boolean(dobA && dobB),
        mobile: Boolean(mobileA && mobileB),
      };
      const comparableWeight = (
        Object.keys(base) as (keyof typeof base)[]
      ).reduce((sum, k) => sum + (present[k] ? base[k] : 0), 0);
      const coverage = comparableWeight / 100;
      const effective = (k: keyof typeof base) =>
        present[k] ? (base[k] / comparableWeight) * 100 : base[k];

      const earned = (k: keyof typeof base, sim: number) =>
        present[k] ? Number((sim * effective(k)).toFixed(2)) : 0;

      const buildFields = (): FieldCompare[] => [
        {
          field: "name",
          admission: admissionName,
          blacklist: blacklistName,
          score: earned("name", nameSim),
          weight: Number(effective("name").toFixed(2)),
          tier: null,
          contradicts: false,
        },
        {
          field: "father",
          admission: fatherA,
          blacklist: fatherB,
          score: earned("father", fatherSim),
          weight: Number(effective("father").toFixed(2)),
          tier: null,
          contradicts: fatherContradicts,
        },
        {
          field: "mother",
          admission: motherA,
          blacklist: motherB,
          score: earned("mother", motherSim),
          weight: Number(effective("mother").toFixed(2)),
          tier: null,
          contradicts: false,
        },
        {
          field: "dob",
          admission: dobA,
          blacklist: dobB,
          score: earned("dob", dobSim),
          weight: Number(effective("dob").toFixed(2)),
          tier: dobTier,
          contradicts: false,
        },
        {
          field: "mobile",
          admission: mobileA,
          blacklist: mobileB,
          score: earned("mobile", mobileSim),
          weight: Number(effective("mobile").toFixed(2)),
          tier: mobileTier,
          contradicts: false,
        },
      ];

      const sumOf = (set: FieldCompare[]) =>
        set.reduce((sum, f) => sum + (f.score ?? 0), 0);

      // A pair scoring below the low threshold of 45 would have been dropped
      // by the engine and never reach a review queue, so lift the name
      // agreement until it would have been surfaced.
      while (sumOf(buildFields()) < 45.5 && nameSim < 1) {
        nameSim = Math.min(1, nameSim + 0.02);
      }

      const finalFields = buildFields();
      const total = Number(sumOf(finalFields).toFixed(2));
      const bucket = total >= 85 ? "strong" : total >= 60 ? "medium" : "low";

      const contradictions = finalFields
        .filter((f) => f.contradicts)
        .map((f) => f.field);
      const flags: string[] = [];
      for (const f of finalFields) {
        if (f.field !== "name" && (f.admission === null || f.blacklist === null)) {
          flags.push(`${f.field}_missing`);
        }
      }
      if (coverage < 0.5) flags.push("low_coverage");

      // Every fourth pair from the Blue list. From position, not from r(), so
      // the rest of the generated data stays as it was.
      const listType: ListType = position % 4 === 0 ? "blue" : "black";

      out.push({
        summary: {
          pair_key: `mock${String(position).padStart(4, "0")}`,
          queue_position: position,
          run_id: runId,
          applicant_key: `applicant${String(position).padStart(4, "0")}`,
          bucket,
          total: Number(total.toFixed(2)),
          admission_name: admissionName,
          blacklist_name: blacklistName,
          list_type: listType,
          verdict: null,
        },
        detail: {
          pair_key: `mock${String(position).padStart(4, "0")}`,
          queue_position: position,
          run_id: runId,
          applicant_key: `applicant${String(position).padStart(4, "0")}`,
          bucket,
          total: Number(total.toFixed(2)),
          admission_name: admissionName,
          blacklist_name: blacklistName,
          list_type: listType,
          coverage: Number(coverage.toFixed(2)),
          rank: 1,
          // finalFields, not an earlier build: the name agreement is raised
          // until the pair clears the low threshold, and pushing the
          // pre-adjustment rows would leave the headline total describing
          // scores the table does not show.
          fields: finalFields,
          contradictions,
          flags,
          admission_row: 2 + position,
          admission_key: `U${String(1000 + position).padStart(5, "0")}`,
          blacklist_row: 2 + Math.floor(r() * 200),
          blacklist_key: String(1 + Math.floor(r() * 200)),
          listing: mockListing(position),
        },
      });
    }
  }

  // Every seventh pair is a second match for the applicant before it: same
  // applicant, a different classified-list record. Applied after generation,
  // so the random stream -- and every other pair -- is unchanged.
  for (let i = 6; i < out.length; i += 7) {
    const prev = out[i - 1]!;
    const pair = out[i]!;
    if (prev.summary.run_id !== pair.summary.run_id) continue;
    const byField = new Map(prev.detail.fields.map((f) => [f.field, f.admission]));
    for (const target of [pair.summary, pair.detail]) {
      target.applicant_key = prev.summary.applicant_key;
      target.admission_name = prev.summary.admission_name;
    }
    Object.assign(pair.detail, {
      rank: 2,
      admission_row: prev.detail.admission_row,
      admission_key: prev.detail.admission_key,
      fields: pair.detail.fields.map((f) => ({ ...f, admission: byField.get(f.field) ?? null })),
    });
  }

  // The real pair from the project's own data, so the screen can be checked
  // against something known rather than only against generated noise.
  const real = out[11]!;
  real.summary.admission_name = "Vipin Vijayan";
  real.summary.blacklist_name = "viipin";
  real.summary.bucket = "low";
  real.summary.total = 55.5;
  Object.assign(real.detail, {
    admission_name: "Vipin Vijayan",
    blacklist_name: "viipin",
    bucket: "low",
    total: 55.5,
    coverage: 0.48,
    admission_key: "U01080",
    admission_row: 2002,
    blacklist_key: "1",
    blacklist_row: 2,
    contradictions: [],
    flags: ["dob_missing", "father_missing", "mother_missing"],
    // Scores and weights exactly as the engine recorded them. Only name and
    // mobile were comparable, so the 48 points of base weight they carry are
    // redistributed to 100: name 28/48*100 = 58.33, mobile 20/48*100 = 41.67.
    // 33.14 + 22.36 = 55.50, which is the pair's total.
    fields: [
      { field: "name", admission: "Vipin Vijayan", blacklist: "viipin", score: 33.14, weight: 58.33, tier: null, contradicts: false },
      { field: "father", admission: "Vijayan", blacklist: null, score: 0, weight: 14, tier: null, contradicts: false },
      { field: "mother", admission: null, blacklist: null, score: 0, weight: 14, tier: null, contradicts: false },
      { field: "dob", admission: null, blacklist: null, score: 0, weight: 24, tier: "missing", contradicts: false },
      { field: "mobile", admission: "9447281376", blacklist: "9447281375", score: 22.36, weight: 41.67, tier: "typo", contradicts: false },
    ] satisfies FieldCompare[],
  });

  return out;
}

/** Applicants nothing on the classified list came close to. Own generator, so the pairs are unchanged. */
function buildUnmatched(): UnmatchedApplicant[] {
  const r = rng(20261103);
  const out: UnmatchedApplicant[] = [];
  for (const [runId, count] of [
    [1, 40],
    [2, 14],
  ] as const) {
    for (let i = 0; i < count; i += 1) {
      const n = out.length + 1;
      const first = FIRST[Math.floor(r() * FIRST.length)]!;
      const last = LAST[Math.floor(r() * LAST.length)]!;
      out.push({
        applicant_key: `unmatched${String(n).padStart(4, "0")}`,
        run_id: runId,
        admission_name: `${first} ${last}`,
        admission_row: 300 + n,
        admission_key: `U${String(3000 + n).padStart(5, "0")}`,
        fields: {
          name: `${first} ${last}`,
          father: `${FIRST[Math.floor(r() * FIRST.length)]} ${last}`,
          mother: r() < 0.3 ? null : `${FIRST[Math.floor(r() * FIRST.length)]} ${last}`,
          dob: r() < 0.2 ? null : dob(r),
          mobile: r() < 0.15 ? null : mobile(r),
        },
        previous: null,
      });
    }
  }
  return out;
}

const PAIRS = buildPairs();
const UNMATCHED = buildUnmatched();

// One run-2 applicant whose mobile was corrected since run 1, so the
// "Previous version" panel has something to show in mock mode.
const PREVIOUS = new Map<string, PreviousVersion>();
{
  const edited = PAIRS.find((p) => p.summary.run_id === 2);
  if (edited) {
    const mobileField = edited.detail.fields.find((f) => f.field === "mobile");
    PREVIOUS.set(edited.summary.pair_key, {
      admission_key: edited.detail.admission_key ?? "U01080",
      previous_run_id: 1,
      changes: [{ field: "mobile", before: "9447281301", after: mobileField?.admission ?? null }],
      same_entry: [
        {
          verdict: "match",
          reviewer: "A. Reviewer",
          reviewer_email: "reviewer@example.org",
          decided_at: "2026-10-02T11:04:00",
          notes: "Same DOB and mobile.",
          run_id: 1,
          blacklist_name: edited.summary.blacklist_name,
          blacklist_key: edited.detail.blacklist_key,
          list_type: edited.summary.list_type,
          bucket: edited.summary.bucket,
          total: edited.summary.total,
        },
      ],
      elsewhere: [],
    });
  }
}
const BY_KEY = new Map(PAIRS.map((p) => [p.summary.pair_key, p]));

/** Counted from the pairs, so the Runs screen agrees with the queue. */
function bucketCountsFor(runId: number) {
  const counts = { strong: 0, medium: 0, low: 0 };
  for (const pair of PAIRS) {
    if (pair.summary.run_id === runId) counts[pair.summary.bucket] += 1;
  }
  return counts;
}

function pairCountFor(runId: number) {
  return PAIRS.filter((p) => p.summary.run_id === runId).length;
}

const FILES: UploadedFile[] = [
  {
    file_id: 1,
    kind: "blacklist",
    original_name: "sample_list.xlsx",
    sha256: "c1f328713d57aa41b2c0d9e8f7a6b5c4d3e2f1a0b9c8d7e6f5a4b3c2d1e0f9a8",
    byte_size: 24_576,
    row_count: 202,
    sheet_name: "Sheet1",
    uploaded_by_email: "owner@example.org",
    uploaded_at: "2026-09-29T09:14:00Z",
    is_active: true,
  },
  {
    file_id: 2,
    kind: "admission",
    original_name: "sample_new.xlsx",
    sha256: "a0b9c8d7e6f5a4b3c2d1e0f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b9",
    byte_size: 148_992,
    row_count: 2004,
    sheet_name: "Sheet1",
    uploaded_by_email: "admissions@example.org",
    uploaded_at: "2026-09-30T11:02:00Z",
    is_active: false,
  },
];

// Uploads and activations made in the mock are kept, so switching to the
// Admission Team -- or reloading -- still sees the version made active.
FILES.push(...(store.uploads ?? []));
if (store.activeBlacklist !== undefined) {
  for (const f of FILES) {
    if (f.kind === "blacklist") f.is_active = f.file_id === store.activeBlacklist;
  }
}

const RUNS: Run[] = [
  {
    run_id: 1,
    created_at: "2026-09-30T11:05:12Z",
    list_count: 202,
    new_count: 2004,
    scored_count: 2004,
    pair_count: pairCountFor(1),
    buckets: bucketCountsFor(1),
    decided: 0,
    blacklist_file_id: 1,
    admission_file_id: 2,
  },
  {
    run_id: 2,
    created_at: "2026-10-01T08:41:03Z",
    list_count: 202,
    new_count: 640,
    // Run 2 re-submitted the same admissions: most were unchanged.
    scored_count: 118,
    pair_count: pairCountFor(2),
    buckets: bucketCountsFor(2),
    decided: 0,
    blacklist_file_id: 1,
    admission_file_id: 2,
  },
];

/** A started job runs for MOCK_SCORING_MS, after a moment in the queue. */
const MOCK_SCORING_MS = 6000;

function advanceJob(job: Job) {
  if (job.state !== "queued" && job.state !== "running") return;
  const elapsed = Date.now() - new Date(job.created_at!).getTime() - 1000;
  if (elapsed < 0) return;
  job.state = "running";
  job.started_at ??= new Date().toISOString();
  job.progress_done = Math.min(
    job.progress_total,
    Math.round((elapsed / MOCK_SCORING_MS) * job.progress_total),
  );
  if (job.progress_done >= job.progress_total) {
    job.state = "done";
    job.finished_at = new Date().toISOString();
  }
}

const JOBS: Job[] = [
  {
    job_id: 2,
    state: "done",
    admission_file_id: 2,
    blacklist_file_id: 1,
    run_id: 2,
    progress_done: 640,
    progress_total: 640,
    error: null,
    created_at: "2026-10-01T08:40:00Z",
    started_at: "2026-10-01T08:40:02Z",
    finished_at: "2026-10-01T08:41:03Z",
  },
];

// ---------------------------------------------------------------------------
// Request handling
// ---------------------------------------------------------------------------

function json(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function current(pairKey: string): Decision | null {
  const list = store.decisions[pairKey];
  return list && list.length ? list[list.length - 1]! : null;
}

function queue(runId: number | null): ReviewQueue {
  const pairs: PairSummary[] = PAIRS.filter(
    (p) => runId === null || p.summary.run_id === runId,
  )
    // Queue order is position, always. Fixed when the run was created, and
    // later runs have higher positions, so they append rather than interleave.
    .sort((a, b) => a.summary.queue_position - b.summary.queue_position)
    .map((p) => ({
      ...p.summary,
      verdict: current(p.summary.pair_key)?.verdict ?? null,
      change: changeOf(p.summary.run_id, PREVIOUS.has(p.summary.pair_key)),
    }));

  const outstanding = pairs.find((p) => p.verdict === null);
  return {
    run_id: runId,
    latest_run_id: LATEST_RUN,
    total: pairs.length,
    decided: pairs.filter((p) => p.verdict !== null).length,
    // Falls back to the last pair when everything is decided, so the reviewer
    // lands on a real pair rather than an empty screen.
    resume_position:
      outstanding?.queue_position ?? pairs[pairs.length - 1]?.queue_position ?? 1,
    pairs,
    unmatched: UNMATCHED.filter((u) => runId === null || u.run_id === runId).map((u) => ({
      ...u,
      change: changeOf(u.run_id, false),
    })),
  };
}

/** The mock's latest run brought its applicants in; one of them was edited. */
const LATEST_RUN = Math.max(...PAIRS.map((p) => p.summary.run_id));

function changeOf(runId: number, edited: boolean): "new" | "updated" | null {
  if (runId !== LATEST_RUN) return null;
  return edited ? "updated" : "new";
}

export async function mockFetch(
  input: RequestInfo | URL,
  init: RequestInit = {},
): Promise<Response> {
  const url = typeof input === "string" ? input : input.toString();
  const [path, search = ""] = url.split("?");
  const params = new URLSearchParams(search);
  const method = (init.method ?? "GET").toUpperCase();

  // A little latency, so loading and saving states are visible rather than
  // theoretical.
  await new Promise((resolve) => setTimeout(resolve, 120));

  if (path === "/api/health") {
    return json({ status: "ok", auth_provider: "mock", storage_backend: "mock" });
  }

  if (path === "/api/auth/callback" && method === "POST") {
    const headers = new Headers(init.headers);
    const email = headers.get("X-Dev-Email") ?? "";
    const available = (headers.get("X-Dev-Roles") ?? "")
      .split(",")
      .map((r) => r.trim())
      .filter(Boolean) as Role[];
    if (!email) return json({ detail: "dev login needs an email" }, 400);
    if (!available.length) {
      return json(
        { detail: "Your account is not a member of either application group." },
        403,
      );
    }
    // One entitlement needs no question; two means the session is issued
    // acting as neither, and can do nothing until a role is chosen.
    store.session = {
      subject: `mock:${email}`,
      email,
      display_name: email,
      roles: available.length === 1 ? available : [],
      available_roles: available,
      role_choice_required: available.length > 1,
    };
    save(store);
    return json(store.session);
  }

  if (path === "/api/auth/select-role" && method === "POST") {
    if (!store.session) return json({ detail: "not signed in" }, 401);
    const body = JSON.parse(String(init.body ?? "{}")) as { role?: Role };
    const known: Role[] = ["Blacklist Owner", "Admission Team"];
    if (!body.role || !known.includes(body.role)) {
      return json({ detail: `role must be one of: ${known.join(", ")}` }, 422);
    }
    if (!store.session.available_roles.includes(body.role)) {
      return json({ detail: `your account is not a member of '${body.role}'` }, 403);
    }
    store.session = {
      ...store.session,
      roles: [body.role],
      role_choice_required: false,
    };
    save(store);
    return json(store.session);
  }

  if (path === "/api/auth/logout" && method === "POST") {
    store.session = null;
    save(store);
    return json({ detail: "signed out" });
  }

  if (path === "/api/auth/me") {
    return store.session
      ? json(store.session)
      : json({ detail: "not signed in" }, 401);
  }

  if (!store.session) return json({ detail: "not signed in" }, 401);
  const roles = store.session.roles;
  const isOwner = roles.includes("Blacklist Owner");
  const isAdmission = roles.includes("Admission Team");

  if (path === "/api/blacklist-files" && method === "POST") {
    if (!isOwner) return json({ detail: "requires role: Blacklist Owner" }, 403);
    const file = (init.body as FormData).get("file") as File;
    const row: UploadedFile = {
      file_id: Math.max(0, ...FILES.map((f) => f.file_id)) + 1,
      kind: "blacklist",
      original_name: file.name,
      sha256: Array.from({ length: 64 }, () => Math.floor(Math.random() * 16).toString(16)).join(""),
      byte_size: file.size,
      // The mock does not open the workbook, so it cannot count the rows.
      row_count: null,
      sheet_name: null,
      uploaded_by_email: store.session.email,
      uploaded_at: new Date().toISOString(),
      // The only classified file, so active at once; it replaces the last one.
      is_active: true,
    };
    for (let i = FILES.length - 1; i >= 0; i--) {
      if (FILES[i]!.kind === "blacklist") FILES.splice(i, 1);
    }
    FILES.push(row);
    store.uploads = [row];
    store.activeBlacklist = row.file_id;
    store.activatedAt = { ...store.activatedAt, [row.file_id]: row.uploaded_at };
    save(store);
    return json(row, 201);
  }

  const activateMatch = /^\/api\/blacklist-files\/(\d+)\/activate$/.exec(path ?? "");
  if (activateMatch && method === "POST") {
    if (!isOwner) return json({ detail: "requires role: Blacklist Owner" }, 403);
    const fileId = Number(activateMatch[1]);
    const row = FILES.find((f) => f.kind === "blacklist" && f.file_id === fileId);
    if (!row) return json({ detail: "no such file" }, 404);
    for (const f of FILES) if (f.kind === "blacklist") f.is_active = f === row;
    store.activeBlacklist = fileId;
    store.activatedAt = { ...store.activatedAt, [fileId]: new Date().toISOString() };
    save(store);
    return json(row);
  }

  if (path === "/api/blacklist-files") {
    if (!isOwner) return json({ detail: "requires role: Blacklist Owner" }, 403);
    return json(FILES.filter((f) => f.kind === "blacklist"));
  }

  if (path === "/api/blacklist-status") {
    const row = FILES.find((f) => f.kind === "blacklist" && f.is_active);
    return json({
      active: row
        ? {
            version: row.file_id,
            activated_at: store.activatedAt?.[row.file_id] ?? row.uploaded_at,
            row_count: row.row_count,
          }
        : null,
    });
  }

  if (path === "/api/admission-files" && method === "POST") {
    if (!isAdmission) return json({ detail: "requires role: Admission Team" }, 403);
    const file = (init.body as FormData).get("file") as File;
    const row: UploadedFile = {
      file_id: Math.max(0, ...FILES.map((f) => f.file_id)) + 1,
      kind: "admission",
      original_name: file.name,
      sha256: Array.from({ length: 64 }, () => Math.floor(Math.random() * 16).toString(16)).join(""),
      byte_size: file.size,
      // The mock does not open the workbook, so it cannot count the rows.
      row_count: null,
      sheet_name: null,
      uploaded_by_email: store.session.email,
      uploaded_at: new Date().toISOString(),
      is_active: false,
    };
    // One applicant file for the whole team: an upload replaces it.
    for (let i = FILES.length - 1; i >= 0; i--) {
      if (FILES[i]!.kind === "admission") FILES.splice(i, 1);
    }
    FILES.push(row);
    return json(row, 201);
  }

  if (path === "/api/admission-files") {
    if (!isAdmission) return json({ detail: "requires role: Admission Team" }, 403);
    return json(FILES.filter((f) => f.kind === "admission"));
  }

  // A fixture file comes back on reload; an upload made in the mock does not.
  const deleteMatch = /^\/api\/(blacklist|admission)-files\/(\d+)$/.exec(path ?? "");
  if (deleteMatch && method === "DELETE") {
    const kind = deleteMatch[1]!;
    if (kind === "blacklist" ? !isOwner : !isAdmission) {
      return json({ detail: "forbidden" }, 403);
    }
    const index = FILES.findIndex(
      (f) => f.kind === kind && f.file_id === Number(deleteMatch[2]),
    );
    if (index < 0) return json({ detail: "no such file" }, 404);
    const [removed] = FILES.splice(index, 1);
    if (store.uploads?.some((f) => f.file_id === removed!.file_id)) {
      store.uploads = store.uploads.filter((f) => f.file_id !== removed!.file_id);
    }
    if (removed!.is_active) store.activeBlacklist = null;
    save(store);
    return new Response(null, { status: 204 });
  }

  // Starting a run queues a job that counts up and finishes, like the
  // server's worker. The mock cannot score, so no new matches appear: the
  // review queue stays the fixture one.
  if (path === "/api/runs" && method === "POST") {
    if (!isAdmission) return json({ detail: "requires role: Admission Team" }, 403);
    const body = JSON.parse(String(init.body ?? "{}")) as { admission_file_id?: number };
    const file = FILES.find(
      (f) => f.kind === "admission" && f.file_id === body.admission_file_id,
    );
    if (!file) return json({ detail: "no such file" }, 404);
    const list = FILES.find((f) => f.kind === "blacklist" && f.is_active);
    if (!list) {
      return json(
        {
          detail:
            "no blacklist version is active. A Blacklist Owner has to upload " +
            "the classified file before applicant lists can be scored.",
        },
        409,
      );
    }
    const open = JOBS.find(
      (j) =>
        j.admission_file_id === file.file_id &&
        j.blacklist_file_id === list.file_id &&
        (j.state === "queued" || j.state === "running"),
    );
    if (open) {
      return json(
        { detail: `this file is already queued against the active blacklist as job ${open.job_id}` },
        409,
      );
    }
    const job: Job = {
      job_id: Math.max(0, ...JOBS.map((j) => j.job_id)) + 1,
      state: "queued",
      admission_file_id: file.file_id,
      blacklist_file_id: list.file_id,
      run_id: null,
      progress_done: 0,
      progress_total: file.row_count ?? 500,
      error: null,
      created_at: new Date().toISOString(),
      started_at: null,
      finished_at: null,
    };
    JOBS.unshift(job);
    return json(job, 202);
  }

  if (path === "/api/runs") {
    return json(RUNS.map((r) => ({ ...r, decided: queue(r.run_id).decided })));
  }

  if (path === "/api/jobs") {
    for (const job of JOBS) advanceJob(job);
    return json(JOBS);
  }

  const runMatch = /^\/api\/runs\/(\d+)$/.exec(path ?? "");
  if (runMatch) {
    const runId = Number(runMatch[1]);
    const run = RUNS.find((r) => r.run_id === runId);
    if (!run) return json({ detail: "no such run" }, 404);
    return json({ ...run, decided: queue(runId).decided });
  }

  // --- exports --------------------------------------------------------------
  //
  // CSV, not xlsx: writing a real workbook in the browser would mean pulling
  // in a spreadsheet library purely to serve throwaway fixture data. The
  // columns and the row selection are the same as the server's, so the shape
  // of each file is faithful even though the format is not.
  const exportMatch = /^\/api\/runs\/(\d+)\/(export|reviewed|confirmed)$/.exec(path ?? "");
  if (exportMatch) {
    const runId = Number(exportMatch[1]);
    const kind = exportMatch[2];
    if (!RUNS.some((r) => r.run_id === runId)) {
      return json({ detail: "no such run" }, 404);
    }

    const all = queue(runId).pairs;
    const rows = all
      .map((summary) => ({ summary, current: current(summary.pair_key) }))
      .filter(({ current: decision }) =>
        kind === "export"
          ? decision === null
          : kind === "confirmed"
            ? decision?.verdict === "match"
            : decision !== null,
      );

    const header = [
      "verdict", "reviewer", "decided_at", "notes",
      "bucket", "total", "admission_name", "blacklist_name",
      "queue_position", "pair_key",
    ];
    const escape = (v: unknown) => {
      const s = v === null || v === undefined ? "" : String(v);
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const body = rows.map(({ summary, current: d }) =>
      [
        d?.verdict ?? "", d?.reviewer ?? "", d?.decided_at ?? "", d?.notes ?? "",
        summary.bucket, summary.total, summary.admission_name,
        summary.blacklist_name, summary.queue_position, summary.pair_key,
      ].map(escape).join(","),
    );
    const name =
      kind === "export"
        ? `review_run${runId}`
        : `${kind}_run${runId}`;

    return new Response([header.join(","), ...body].join("\r\n"), {
      status: 200,
      headers: {
        "Content-Type": "text/csv",
        // The app saves whatever filename the server suggests, so the
        // extension tells the truth about what this actually is.
        "Content-Disposition": `attachment; filename="${name}.mock.csv"`,
      },
    });
  }

  // --- review ---------------------------------------------------------------

  // One row per applicant. CSV here; the real server sends an .xlsx with a
  // second sheet of the decision on each match.
  if (path === "/api/review/results") {
    if (!isAdmission) return json({ detail: "requires role: Admission Team" }, 403);
    const from = params.get("from") ?? "";
    const to = params.get("to") ?? "";
    const ranged = Boolean(from || to);
    if (from && to && from > to) return json({ detail: "the from date is after the to date" }, 422);
    // The local calendar day of the applicant's latest decision.
    const reviewedOn = (g: ApplicantGroup) => {
      const times = g.pairs.map((p) => current(p.pair_key)?.decided_at ?? "").sort();
      const last = times.at(-1);
      if (!last) return "";
      const d = new Date(last);
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    };
    // Same rules as the server: reviewed applicants only, No Match only without a range.
    const groups = groupByApplicant(queue(null).pairs, ranged ? [] : UNMATCHED).filter((g) => {
      if (g.unmatched) return true;
      if (!isComplete(g)) return false;
      const day = reviewedOn(g);
      return (!from || day >= from) && (!to || day <= to);
    });
    if (!groups.length) {
      return json(
        { detail: ranged ? "no applicants were reviewed in this date range" : "no applicants have been reviewed yet" },
        404,
      );
    }
    const escape = (value: unknown) => `"${String(value ?? "").replace(/"/g, '""')}"`;
    const rows = groups.map((g) => {
      const failed = g.pairs.filter((p) => p.verdict === "match").length;
      // The newest note across this applicant's matches. Mock timestamps all
      // come from this one writer, so they sort as time.
      const notes = g.pairs
        .map((p) => current(p.pair_key))
        .filter((d): d is Decision => !!d?.notes)
        .sort((a, b) => (a.decided_at ?? "").localeCompare(b.decided_at ?? ""));
      const comments = g.unmatched ? NO_MATCH_LABEL : (notes.at(-1)?.notes ?? "");
      return [g.admission_name, failed ? "Fail" : "Pass", comments, g.pairs.length, failed, g.unmatched ? "" : reviewedOn(g)]
        .map(escape)
        .join(",");
    });
    return new Response(
      [
        ["Applicant", "Review Outcome", "Comments", "Matches", "Failed matches", "Reviewed on"].join(","),
        ...rows,
      ].join("\r\n"),
      {
        status: 200,
        headers: {
          "Content-Type": "text/csv",
          "Content-Disposition": `attachment; filename="applicant_results${ranged ? `_${from || "start"}_to_${to || "today"}` : ""}.mock.csv"`,
        },
      },
    );
  }

  // The mock cannot archive its fixture runs, so a new cycle here only
  // clears the outcomes -- enough to see the warning and the empty review.
  if (path === "/api/review/cycle") {
    if (!isAdmission) return json({ detail: "requires role: Admission Team" }, 403);
    if (method === "POST") {
      const body = JSON.parse(String(init.body ?? "{}")) as { reason?: string };
      if (!body.reason?.trim()) {
        return json({ detail: "a reason is required to start a new review cycle" }, 422);
      }
      store.decisions = {};
      store.cycle = {
        cycle_id: (store.cycle?.cycle_id ?? 0) + 1,
        started_at: new Date().toISOString(),
        started_by: store.session?.display_name ?? "A Reviewer",
        reason: body.reason.trim(),
      };
      save(store);
    }
    const all = queue(null);
    const byApplicant = new Map<string, (Verdict | null)[]>();
    for (const p of all.pairs) {
      byApplicant.set(p.applicant_key, [...(byApplicant.get(p.applicant_key) ?? []), p.verdict]);
    }
    const done = (v: Verdict | null) => v === "match" || v === "not_match";
    const reviewed = [...byApplicant.values()].filter((vs) => vs.every(done)).length;
    const summary: CycleSummary = {
      cycle: store.cycle ?? null,
      run_ids: RUNS.map((r) => r.run_id).sort((a, b) => a - b),
      applicants: byApplicant.size + all.unmatched.length,
      applicants_reviewed: reviewed,
      applicants_open: byApplicant.size - reviewed,
      applicants_unmatched: all.unmatched.length,
      matches_decided: all.pairs.filter((p) => done(p.verdict)).length,
      matches_open: all.pairs.filter((p) => !done(p.verdict)).length,
      reviewers: [
        ...new Set(
          Object.values(store.decisions).flatMap((list) => list.map((d) => d.reviewer)),
        ),
      ].sort(),
      open_jobs: JOBS.filter((j) => j.state === "queued" || j.state === "running").length,
    };
    return json(summary, method === "POST" ? 201 : 200);
  }

  if (path === "/api/review/queue") {
    if (!isAdmission) return json({ detail: "requires role: Admission Team" }, 403);
    const raw = params.get("run_id");
    return json(queue(raw ? Number(raw) : null));
  }

  const pairMatch = /^\/api\/review\/pairs\/([^/]+)$/.exec(path ?? "");
  if (pairMatch) {
    const seeded = BY_KEY.get(pairMatch[1]!);
    if (!seeded) return json({ detail: "no such pair" }, 404);
    const all = store.decisions[seeded.summary.pair_key] ?? [];
    const detail: PairDetail = {
      ...seeded.detail,
      verdict: current(seeded.summary.pair_key)?.verdict ?? null,
      decision: all.length ? all[all.length - 1]! : null,
      // Newest first, current one excluded: these are the superseded ones.
      history: all.slice(0, -1).reverse(),
      previous: PREVIOUS.get(seeded.summary.pair_key) ?? null,
    };
    return json(detail);
  }

  const decisionMatch = /^\/api\/review\/pairs\/([^/]+)\/decision$/.exec(path ?? "");
  if (decisionMatch && method === "PUT") {
    if (!isAdmission) return json({ detail: "requires role: Admission Team" }, 403);
    const key = decisionMatch[1]!;
    if (!BY_KEY.has(key)) return json({ detail: "no such pair" }, 404);

    const body = JSON.parse(String(init.body ?? "{}")) as {
      verdict: Verdict;
      notes?: string | null;
    };
    if (!["match", "not_match", "unsure"].includes(body.verdict)) {
      return json({ detail: `unknown verdict ${body.verdict}` }, 422);
    }

    const decision: Decision = {
      verdict: body.verdict,
      reviewer: store.session.display_name ?? store.session.email,
      reviewer_email: store.session.email,
      decided_at: new Date().toISOString(),
      notes: body.notes?.trim() ? body.notes.trim() : null,
    };
    // Appended. The previous outcome is kept with its reviewer and time.
    store.decisions[key] = [...(store.decisions[key] ?? []), decision];
    save(store);
    return json(decision, 200);
  }

  if (path === "/api/review/bulk-pass" && method === "POST") {
    if (!isAdmission) return json({ detail: "requires role: Admission Team" }, 403);
    const body = JSON.parse(String(init.body ?? "{}")) as { pair_keys?: string[] };
    if (!Array.isArray(body.pair_keys) || !body.pair_keys.length) {
      return json({ detail: "pair_keys is empty" }, 422);
    }
    // Same rules as the server: only an undecided Low match is passed.
    const passed: string[] = [];
    const skipped: Record<string, string> = {};
    const decidedAt = new Date().toISOString();
    for (const key of new Set(body.pair_keys)) {
      const seeded = BY_KEY.get(key);
      if (!seeded) skipped[key] = "not_found";
      else if (seeded.summary.bucket !== "low") skipped[key] = "not_low";
      // The mock stands in for the server's flag with the client's.
      else if (seeded.summary.list_type !== "blue" && !FEATURE_BULK_PASS_BLACKLIST)
        skipped[key] = "blacklist";
      else if (current(key)) skipped[key] = "decided";
      else {
        store.decisions[key] = [
          ...(store.decisions[key] ?? []),
          {
            verdict: "not_match",
            reviewer: store.session.display_name ?? store.session.email,
            reviewer_email: store.session.email,
            decided_at: decidedAt,
            notes: "Bulk Pass: low-score match",
          },
        ];
        passed.push(key);
      }
    }
    save(store);
    return json({ passed, skipped }, 200);
  }

  return json({ detail: `mock has no handler for ${method} ${path}` }, 404);
}

// Reachable from the devtools console and from a browser-driven check. In
// this mode the mock *is* the API, and it is only wired into client.ts's
// request() -- so calling window.fetch('/api/...') would bypass it entirely
// and hit the dev-server proxy to a backend that may not be running.
if (import.meta.env.VITE_API_MOCK === "1") {
  (window as unknown as Record<string, unknown>).__mockFetch = mockFetch;
}

/** Used by the dev tools panel to make the fixture state easy to reset. */
export function resetMock() {
  store = { session: store.session, decisions: {} };
  save(store);
}

export function seedMockProgress(count: number) {
  const verdicts: Verdict[] = ["match", "not_match", "unsure"];
  const decisions: Record<string, Decision[]> = {};
  PAIRS.slice(0, count).forEach((p, index) => {
    decisions[p.summary.pair_key] = [
      {
        verdict: verdicts[index % 3]!,
        reviewer: store.session?.display_name ?? "A Reviewer",
        reviewer_email: store.session?.email ?? "reviewer@example.org",
        decided_at: new Date(Date.now() - (count - index) * 60_000).toISOString(),
        notes: null,
      },
    ];
  });
  store = { session: store.session, decisions };
  save(store);
}
