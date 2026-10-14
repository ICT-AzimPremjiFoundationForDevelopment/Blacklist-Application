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

## SQLite is not optional for the engine

`namematch/db.py` uses the `sqlite3` module directly, not SQLAlchemy. The
API's own tables would move to Postgres by changing
`NAMEMATCH_DATABASE_URL`, but **the engine would not follow** -- moving the
whole system means porting `namematch/db.py`, which is real work and not a
configuration change. `api/engine_db.py:sqlite_file()` is the one place that
refuses to pretend otherwise, and everything calling into the engine goes
through it.

## Entra ID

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
