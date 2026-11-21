# Review UI

React + TypeScript + Vite. Talks to the FastAPI app over `/api`, with the
session carried by the httpOnly cookie the API sets -- this code never holds a
token, which is why an XSS bug in a dependency cannot lift a credential.

```
cp .env.example .env.local
npm install
npm run dev            # http://localhost:5173
```

With `VITE_API_MOCK=0` requests go through the Vite proxy to the API at
`http://127.0.0.1:8000`, which needs the API and the worker running (see
`api/README.md`). `VITE_API_MOCK=1` serves a fixture API from
`src/api/mock.ts` in the browser instead -- handy for UI work, but it has no
upload or scoring handlers, so those screens fail under it.

## Screens

| Route | Role | What it does |
|---|---|---|
| `/review` | Admission Team | Review Matches, the review queue. Below. |
| `/admissions` | Admission Team | Upload a batch, start a run, watch job progress, delete an upload made by mistake |
| `/blacklist` | Blacklist Owner | Upload versions, mark one active, view, delete an inactive one |
| `/runs` | both | Completed runs, bucket counts, review progress, workbook export. Hidden unless `VITE_FEATURE_RUNS=1` |

`RoleGate` hides a screen the signed-in user has no role for. That is
rendering only -- every endpoint enforces its own role in `api/deps.py`, so
typing a URL gets a 403 from the API rather than data.

## How the review queue meets the four rules

**Each outcome is saved as it is recorded.** There is no save button in the
app. Pressing a verdict *is* the save: `useRecordDecision` fires a `PUT`,
updates the rail optimistically so the reviewer never waits on the network,
and rolls back with the error surfaced if it fails. It retries twice, so a
dropped connection does not cost an outcome. The queue header says what
happened to the last one -- `Saved position 42 -- match`, or the failure with
the position named and a Retry.

That banner is queue-level, not attached to the open pair, and that was a
correction: scoped to the pair it was worse than useless, because with
advance-on-record the reviewer has already moved on by the time the save
resolves, so the confirmation flashed on a pair it did not describe.

**Fixed order, resumed where it was left.** `queue_position` is counted
server-side along a fixed order -- runs oldest first, each in review-workbook
order -- and never renumbered; the rail renders those numbers verbatim rather
than array indices, so a gap is information rather than a bug (a pair already
listed by an earlier run). Later runs have higher positions, so they append
and never interleave. The queue is shared by the whole Admission Team, so
everyone sees the same numbers.

Resume prefers the last position the reviewer actually opened (localStorage)
and falls back to the server's `resume_position`, which is the first
outstanding pair. The server's answer is right for a queue worked front to
back; the remembered one is right for a reviewer who went back to re-read pair
12 and closed the tab. **This is per-browser** -- following a reviewer between
devices needs a server-side column, listed below.

**Progress counts flagged pairs only.** `Reviewed 42 of 118`, where the
denominator is the number of flagged pairs. Admissions with no candidate never
enter the queue, so they are not counted -- they represent no work. Revising
an existing outcome does not increment it.

**A changed outcome keeps the previous one.** The decision panel shows the
current outcome and, under it, `Superseded (n) -- kept, not erased`, each with
its reviewer and timestamp. Revising deliberately does *not* auto-advance: a
reviewer who went back to change pair 12 wants to see the superseded outcome
they just created, not be moved off it.

Keyboard: `p` Pass (not the same person), `f` Fail (same person), `j`/`k` or
arrows to move. Pass and Fail are stored as `not_match` and `match`, so the
API, database and workbook are unchanged.
Ignored while the cursor is in the notes box.

## Notes are committed deliberately

Typing a note does not save on every keystroke -- outcomes are appended rather
than overwritten, so that would be one stored outcome per character. A note
typed before a verdict is saved with it; changing a note afterwards offers
`Record note against "<verdict>"`, which appends a new outcome, as it should.

## Backend

The contract is `src/api/types.ts`; the endpoints are
[api/routes/review.py](../api/routes/review.py). Outcome history lives in the
engine's `decision_history` table, appended on every change, with `decisions`
kept as the one-row-per-pair current outcome that the exports read.

Not built: resume across devices, which would need a per-reviewer
`last_position` (or reading it off the audit log). localStorage covers one
browser.

`mock.ts` is only imported by `client.ts`, and only when `VITE_API_MOCK=1`.
