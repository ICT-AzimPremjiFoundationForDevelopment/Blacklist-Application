# Web layer

Wraps the `namematch` engine with identity, roles, attributed uploads and an
audit trail. The engine is unchanged and still works from the CLI; this layer
calls `namematch.pipeline` rather than reimplementing any scoring.

## What is built

Steps 1-5 of the plan:

- Pinned environment (`pyproject.toml`, `.venv`), with `rapidfuzz` now a hard
  dependency rather than an optional speedup
- The API's own tables under Alembic: `uploaded_files`, `run_files`, `jobs`,
  `audit_log`, `sessions`, `app_users`
- Identity and storage behind swappable ports, because hosting is undecided
- Role-guarded upload / list / download / preview for both roles, with every
  action -- including every refusal -- audited
- Queued scoring runs: `POST /api/runs` enqueues, `python -m api.worker`
  executes, `GET /api/jobs/{id}` reports progress
- The shared review queue: `GET /api/review/queue`, `GET /api/review/pairs/{key}`
  and `PUT /api/review/pairs/{key}/decision`, with outcome history kept

Not built yet: blocking in the scorer (step 6).

## The review queue

`api/routes/review.py`, Admission Team only. The queue is **shared**: every
member sees every run that completed through the API, so the runs list and
its exports are shared too. Jobs and admission uploads stay the submitter's.

Positions are not stored. They are counted along a fixed order -- runs oldest
first, each in review-workbook order -- which pairs never leave once
written, so a position never changes and a later run appends. A `pair_key`
names two people, not two rows, so a pair re-flagged by a later run is listed
once, at its first position.

### Two reviewers deciding the same match

The queue is shared, so two reviewers can have the same match open. A
decision is never silently replaced by someone who had not seen it:

- `GET /api/review/pairs/{key}` returns `decision_version`: which decision is
  current (the newest `decision_history.history_id` in this review round; 0
  while undecided).
- `PUT .../decision` takes `{"expected_version": N}`, the version the screen
  showed. If a decision was recorded since, it is refused with **409**,
  `{"detail": {"code": "decision_changed", "message", "current", "current_version"}}`,
  and audited as `denied`. The screen then offers **Keep their decision** or
  **Replace with mine**, which saves again with `expected_version` =
  `current_version`. The audit row of a decision that replaces a colleague's
  records `replaced_reviewer` and `replaced_verdict`.
- The same reviewer sending exactly the decision already on record (a
  retried request) is not a clash: nothing is written twice.
- Saves on one applicant are taken one at a time: the endpoint locks the
  applicant's record (`namematch.db.lock_applicant`) before checking, so two
  clicks at the same instant give one 200 and one 409, and the second-Fail
  note rule cannot be slipped by two reviewers failing two matches at once.
  Bulk Pass takes the same lock and re-reads each match before passing it.
- `expected_version` is optional: a caller that omits it (a script, the CLI)
  keeps the old last-decision-wins behaviour.

The web app also refreshes the queue and the open matches every 30 seconds
while the page is visible, and when the reviewer returns to the tab, so
colleagues' decisions show up without a reload. A note being typed is never
replaced by the refresh.

### Applicants are known by admission ID

Every admission file must carry an admission ID column -- a header such as
"Admission ID" or "Application No" -- with a unique, non-blank ID per row.
The upload is refused otherwise (422, naming the rows), and the worker checks
again.

A run scores only the applicants that need it. One whose data (name, father,
mother, DOB, mobile, compared after normalisation) and scoring basis (the
classified list's contents plus the scoring config) both match their latest
version in a visible run is **carried over**: not scored, not stored again,
and their earlier pairs and outcomes stand. `runs.scored_count` says how many
were scored; `new_count` is still everyone in the file.

An applicant scored again becomes their latest version, and the earlier
version's pairs leave the queue and the results (`superseded_records`) --
leaving gaps in the positions, as repeats do. Re-scored because the list or
config changed, their data is the same, so their pairs keep the same
`pair_key` and their outcomes carry over. Re-scored because their data
changed, their pairs are new and undecided, and `previous` on the pair (and
on an unmatched applicant) shows the earlier version: which fields changed,
its outcome against the same classified record, and outcomes against records
this version no longer matches. That is context, never this pair's outcome.

The queue and the results group by admission ID (`applicant_key`). Runs from
before admission IDs were required fall back to the data fingerprint.

An outcome belongs to the `pair_key`. `namematch.db.record_decision` writes
it to `decisions` (the current outcome, one row per pair, which every export
joins) and appends it to `decision_history`, so a changed outcome keeps the
one it replaced. Repeating the current outcome exactly writes nothing, so a
retried request is not a second decision. The workbook import goes through
the same function. Decisions made before history existed are backfilled into
it once, the first time the engine opens the file.

Reading is audited as well as deciding -- `review.queue`, `review.pair_view`,
`review.decide` -- and a request for a key that is not in the queue is audited
as denied, since that is what probing the blacklist through it looks like.

### Starting over: review cycles

`api/routes/cycles.py`, Admission Team only. `GET /api/review/cycle` returns
the current cycle and what starting a new one would archive (runs,
applicants reviewed / open / unmatched, decisions and who made them, open
jobs). `POST /api/review/cycle` with `{"reason": "...", "run_ids": [...]}`
starts a new cycle **for the whole team**, because the queue is shared.

**The web app hides this by default.** The review-round line and the "Start a
new review round" control under the review queue only appear when the web
app is built with `VITE_FEATURE_NEW_ROUND=1`. Otherwise IT starts a new round
from the command line, below. The API endpoints are unchanged.

#### Starting a new review round from the command line (IT)

Run it where the API runs, from the project folder, with the same environment
as the API (`.env`, `NAMEMATCH_DB_URL`, ...) so it opens the same database. On
Cloud Run, run it as a job from the same image with the same env vars and
Cloud SQL connection as the API service.

```
# 1. See the current round and what a new one would archive. Changes nothing.
.venv\Scripts\python -m api.cycle status

# 2. Start a new round. Shows the same summary, then asks you to type "yes".
.venv\Scripts\python -m api.cycle start --reason "2027 admissions" ^
    --email it.person@example.org --by "IT Person"

# Unattended (scripts, Cloud Run job): skip the question with --yes.
.venv\Scripts\python -m api.cycle start --reason "..." --email ... --yes
```

| Option | Required | Meaning |
|---|---|---|
| `--reason` | yes | Why the round is starting; up to 500 characters. Shown and audited. |
| `--email` | yes | Who is starting it; recorded as "started by" and in the audit log. |
| `--by` | no | Their name as shown in the app (default: the email). |
| `--yes` | no | Don't ask for confirmation. |

Exit status: `0` started (or status shown), `1` refused or cancelled, `2` bad
arguments. It is refused, and nothing changes, when:

- a screening is still queued or running (wait for it to finish);
- there is nothing to archive (no screening in the current round);
- a screening finished while the confirmation question was open (run it
  again so you see what will be archived).

It runs the same checks and writes the same records as the endpoint
(`check_start` and `start_new_cycle` in `cycles.py`). The audit row
`cycle.start` has actor `cli:<operating-system user>`, the given email, and
user agent `command line`. Before starting a round, the team may want to
download the results from the Review screen: archived results leave the app.

A new cycle archives. It doesn't delete anything:

- `run_files.cycle_id` ties each run to a cycle, and `visible_run_ids` only
  returns the current cycle's runs. So the queue, the results, the runs list,
  the exports and carry-over all start empty, and the next upload is scored
  in full.
- `decisions` (the current-outcome cache) is emptied, so no earlier outcome
  pre-fills a pair. Every outcome stays in `decision_history`.
  `review_cycles.history_floor` marks where the cycle began, and history
  shown, exported or compared against in `record_decision` starts after it.

It is refused with 409 when a scoring job is queued or running, when there
is nothing to archive, or when `run_ids` differs from the current runs (a
colleague's run landed after the warning was shown). A reason is required.
The audit row `cycle.start` records it with the archived counts.

Runs that existed before the first cycle have a null `cycle_id`. Apply the
`e5b2d9c81f40_review_cycles` migration (`alembic upgrade head`) to an
existing database before deploying.

## Running it locally

Two processes. The worker is separate because scoring takes minutes and must
not occupy a request.

```
cp .env.example .env
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m uvicorn api.main:app --reload
.venv\Scripts\python -m api.worker                   # in a second terminal
```

There is no login page yet. The dev auth provider takes identity from request
headers, so sign in with a POST to the callback:

```
curl -X POST http://127.0.0.1:8000/api/auth/callback ^
  -H "X-Dev-Email: owner@example.org" ^
  -H "X-Dev-Roles: Blacklist Owner" -c cookies.txt

curl -F file=@"Blacklist/sample_list.xlsx" ^
  http://127.0.0.1:8000/api/blacklist-files -b cookies.txt
```

Roles are `Blacklist Owner` and `Admission Team`; pass both comma-separated to
hold both. A role name that is not one of those two is a 400 rather than a
silent denial, because a typo'd role and a correct refusal otherwise look
identical.

## The two ports

**Identity** (`api/auth/`). `build_provider()` returns either the
header-trusting `dev` provider or `entra`. The dev provider is refused unless
`NAMEMATCH_DEBUG=1`, and that check lives in `auth/__init__.py` rather than in
the provider, so importing the dev module in a test cannot switch it on in a
deployed process. `check_production()` is a second, independent guard that
stops the app booting on an unsafe combination.

**Storage** (`api/storage/`). `local` writes content-addressed objects to
disk. `blob` raises `NotImplementedError` with the four methods to implement;
note that `local_path()` must produce a real file, because the engine reads
workbooks through pandas by path.

## Hosting on Cloud Run

One image (`Dockerfile`) serves three roles; only the command differs:

| Role | Cloud Run resource | Command |
|---|---|---|
| API + web app | service | default (`uvicorn ... --proxy-headers`) |
| Scoring worker | worker pool, 1 instance | `python -m api.worker` |
| Migrations | job, run before each deploy | `alembic upgrade head` |
| New review round | job, run when the Admission Team asks | `python -m api.cycle start --reason "..." --email ... --yes` |

- **Web app.** The image builds `web/` and the API serves `web/dist` from
  the same origin, so the session cookie needs no cross-site handling.
  Client-side routes (`/review`, `/signin`, ...) get `index.html`; unknown
  `/api/...` paths stay JSON 404s. `VITE_*` flags are build args -- they are
  baked into the bundle and cannot be changed by runtime env vars.
- **Storage.** `NAMEMATCH_STORAGE_BACKEND=gcs` with
  `NAMEMATCH_STORAGE_GCS_BUCKET`. Credentials are the service account's
  (Application Default Credentials). `local_path()` downloads to `/tmp`,
  which on Cloud Run is memory, so size instance memory for the largest
  workbooks. Install with `pip install -e .[api,gcp]`.
- **HTTPS.** Cloud Run terminates TLS; uvicorn runs with `--proxy-headers`
  so the Entra redirect URI is built as `https://`.
- **Database.** Set `NAMEMATCH_DATABASE_URL` to Cloud SQL, through the Unix
  socket Cloud Run mounts with `--add-cloudsql-instances`:
  `postgresql+psycopg://USER:PASSWORD@/DBNAME?host=/cloudsql/PROJECT:REGION:INSTANCE`.
  Keep the whole URL in Secret Manager -- it holds the password. Never deploy
  with it blank: the SQLite default would live in the container and vanish
  with it.

## The job queue

`POST /api/runs` takes only `{"admission_file_id": N}` and returns 202 with a
job to poll. The blacklist is **not** a parameter: a run uses whichever
version a Blacklist Owner marked active. A second submit of the same file
against the same blacklist is a 409 naming the existing job, because scoring
is measured in minutes and a double-click should not spend them twice.

The worker claims a job with an `UPDATE ... WHERE state = 'queued'` and checks
the row count, so two workers racing cannot both win. On startup it fails any
job left `running` for more than six hours -- that job's worker was killed and
nothing is going to finish it, so leaving it `running` just makes the
submitter wait forever.

Progress is reported through a callback passed into `pipeline.run_match`,
counted in new records rather than comparisons so the number means something
to a person watching a bar. Each report is its own short transaction. That
works on SQLite because the engine commits each of its writes immediately and
holds no transaction across the scoring loop -- verified by a live run where
the API served 80 progress polls while a 404,808-comparison run was in flight.

Measured on the reference machine, 202 x 2004 records:

```
  0.4s  running      0/2004
  2.0s  running     50/2004
 ...
 27.6s  done      2004/2004      157 pairs: 38 strong, 32 medium, 87 low
```

### What rapidfuzz actually bought

Less than the earlier estimate. Same machine, same inputs:

| backend | comparisons | time | per comparison |
|---|---|---|---|
| pure Python | 400,000 | 44.3 s | 111 us |
| rapidfuzz | 404,808 | 27.6 s | 68 us |

**1.6x end to end**, not the 10-20x guessed from the library's own ~50x claim
for the similarity call -- string comparison is simply not where most of the
time goes. The scores are identical either way (checked across 1,839 real
token pairs: zero differences).

That makes step 6 more important, not less. Re-projecting 2,000 x 50,000
records at the measured 68 us: about **1.9 hours** unblocked, against roughly
**9 minutes** with the ~92% candidate reduction the blocking measurements
showed. The asymptote is the problem, and only blocking changes it.

## Three downloads, and why they are separate

`export_review` is a **worklist**: by default it omits anything already
decided, which is right for handing a reviewer their queue and exactly wrong
as a record of the result. It was the only download on the Runs screen, under
the label "Workbook", next to a "Reviewed 42 of 118" progress bar -- so it
read as the finished output while actually being the opposite.

| Endpoint | Contains | CLI |
|---|---|---|
| `GET /api/runs/{id}/export` | pairs still awaiting an outcome; `?include_decided=1` widens it | `namematch export` |
| `GET /api/runs/{id}/reviewed` | every pair with an outcome, plus reviewer, timestamp and notes | `namematch reviewed` |
| `GET /api/runs/{id}/confirmed` | only `verdict = 'match'` -- the artifact someone outside the review team acts on | `namematch results --out` |
| `GET /api/outcomes/reviewed`, `/api/outcomes/confirmed` | the same two files across every run, each pair once (from the earliest run that flagged it), with a `run_id` column | -- |

The two outcome workbooks are written by `excel.write_outcomes_workbook` and
are deliberately **not** styled like the review export: no decision dropdown,
no tinted input cells. Those say "type here", and editing one of these files
changes nothing, because `import-decisions` reads the review workbook. Columns
are outcome-first, since these are read to find out what was decided rather
than to decide anything.

When an outcome has been changed, the one it replaced is listed on a History
sheet, from `decision_history`; the Outcomes sheet stays one row per pair.

## Why `run_files` instead of columns on `runs`

`namematch.db.connect()` runs its entire `SCHEMA` through `executescript()` on
every connection, so the engine re-asserts its own tables constantly. Adding
columns to `runs` would leave the engine's idea of its schema and Alembic's
both partly right and neither authoritative. The link from a run to its files
and the person who started it is therefore a side table keyed on `run_id`, and
the seam between the two schemas is one join rather than a shared table
definition. `tests/` does not cover this; it was verified by running
`alembic upgrade head`, then opening the same file with
`namematch.db.connect()`, and confirming both sets of tables survive and join.

## One database, SQLite or Postgres

`NAMEMATCH_DATABASE_URL` names one database for the API's tables and the
engine's. Blank means the SQLite file the CLI uses; deployed it is Postgres
(`postgresql+psycopg://...`, with `pip install -e .[postgres]`). The CLI takes
either too: `--db match.db` or `--db postgresql+psycopg://...`.

`namematch/db.py` is SQLAlchemy Core: its tables are `Table` objects (so one
definition builds them on either database) and its queries are `text()` with
named parameters, written in SQL both accept. Where the two differ it says so:

- **Upserts** go through `_upsert()`, which emits each dialect's own
  `ON CONFLICT`. It also drops repeated keys within one batch, because
  Postgres refuses to update the same row twice in a statement where SQLite's
  old `INSERT OR REPLACE` let the last one win.
- **Ids** are `RETURNING`ed, and record inserts are one multi-row statement
  per batch rather than a round trip each -- tens of thousands of list
  records over a network connection would otherwise take minutes.
- **`ROUND`** goes through `NUMERIC`: Postgres has no two-argument `ROUND` for
  floating point.
- **IDs are never reused** on either (`sqlite_autoincrement`, Postgres
  sequences); "latest version" queries depend on that.

**Schema.** Alembic migration `c4e1f0a2d7b3` creates the engine's tables from
`namematch.db.metadata` itself, so a fresh Postgres is built by the migration
job before anything connects. `connect()` still creates missing tables and
adds columns an older SQLite file lacks, so the CLI needs no migration step.

**Testing against Postgres.** `test_postgres_dialect.py` compiles the tables
and upserts for Postgres with no server. The full suite runs on Postgres with
`NAMEMATCH_TEST_DATABASE_URL=postgresql+psycopg://...` pointing at a database
used only for this -- every table in it is dropped before each test.

## Entra ID

With the `entra` provider the sign-in screen shows one "Sign in with
Microsoft" button: `GET /api/auth/login` redirects to Microsoft, which
returns the browser to `/api/auth/callback`. That callback sets the session
cookie and redirects to `/` (the app routes by role, or shows the role
chooser). A refusal redirects to `/signin?error=no_role` or
`?error=login_failed` -- fixed codes only, never the provider's message. The
dev provider's callback still answers JSON, because the app's own `fetch()`
calls it.

The OIDC code flow runs server-side and the browser receives only an opaque
session cookie -- see the module docstring in `auth/entra.py` for why a token
in `localStorage` is the wrong choice for this data. Roles come from security
group **object ids**, configured rather than matched on display name.

**This path is unverified.** It is written against the documented protocol but
needs a tenant and an app registration, which do not exist yet. The dev
provider is what the test suite exercises. Treat the first run against a real
tenant as the point where this is tested, and check specifically: the group
claim actually arrives, and the overage case (a user in too many groups, where
Entra sends a Graph pointer instead of the group list) is handled -- that one
is coded to fail loudly rather than grant no roles, because silently granting
nothing reads exactly like a legitimate denial.

## Access control notes

Role checks are server-side dependencies on each route (`api/deps.py`). The
React app decides what to *render*; these decide what is permitted.

### One role at a time

The two roles are never held simultaneously. The Admission Team adjudicates
matches, so one person holding both could add a blacklist entry, upload an
admission, and adjudicate the match against their own entry with no second
pair of eyes.

A user the directory puts in both groups gets a session issued **acting as
neither** -- `sessions.roles` is empty, which makes the session inert, because
`require_role()` denies every guarded endpoint on an empty set. They choose
via `POST /api/auth/select-role`, and that one role is the only thing in the
session. The alternative -- a session holding both with an "active" flag
beside them -- was rejected: it leaves a both-role session in existence, and
one mistake in one guard grants both.

`sessions.available_roles` holds what the directory entitles them to, so the
choice can be re-offered without going back to the identity provider.
Switching is allowed, and audited as `auth.select_role` with the previous
role, so moving between the two is never silent.

**Be clear about what this does and does not buy.** It is not a wall: a
both-group user can switch role, or sign out and back in. What it guarantees
is that every action is attributable to exactly one role, and that changing
role is a deliberate, logged act. The real barrier is the directory -- set
these up as mutually exclusive groups or access packages in Entra, and treat
this check as the backstop that makes a misconfiguration visible.

One operational consequence: nobody can act in both roles at once, so cover
during leave has to come from a second person in the group rather than from
one person holding both.

Two further deliberate choices worth keeping:

- **The Admission Team has no blacklist endpoint at all.** A run uses whichever
  version a Blacklist Owner marked active, so they never need to list blacklist
  files and cannot pick an older version to probe against.
- **A team member sees only their own admission uploads**, and another
  member's file id returns 404 rather than 403, so ids cannot be enumerated.
  The review queue is shared, but it only ever holds pairs from admission
  files someone actually submitted and scored, so the pair view stays bounded
  to people who applied.

With full-pair visibility the Admission Team can read blacklist values for
anyone who matches. The file-level split stops bulk export, not gradual
enumeration -- `audit_log` is what makes that boundary observable, so nothing
in the application updates or deletes a row in it.
