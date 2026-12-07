# namematch

Match a batch of new records against a reference list on **name, father's
name, mother's name, date of birth and mobile number**, score each candidate
pair against a transparent rubric, bucket the results **strong / medium /
low**, and persist inputs, scores and reviewer decisions to SQLite.

Built for the case where the reference list is **sparse**: not everyone has a
father's name, a mother's name, a DOB or a phone number. Fields absent on
either side are redistributed and the score is scaled by a coverage
confidence factor, so a record carrying only a name and a DOB is still usable
without claiming the certainty of one carrying all five.

## Install

```bash
pip install -r requirements.txt
```

`rapidfuzz` is optional but worth it: the package falls back to a pure-Python
Jaro-Winkler with identical results, roughly 30-50x slower. 400,000
comparisons take ~35s on the fallback and ~1s with `rapidfuzz`.

## Folders

Inputs are picked up by convention, so the routine run takes no file
arguments at all:

```
Blacklist/        the reference list       -> newest file wins
New Admissions/   the records to check     -> newest file wins
Results/          every workbook written by the tool
```

"Newest" is by file modification time, so dropping this month's export into
`New Admissions/` is all it takes; older files stay put as history. Excel's
`~$` lock files are ignored. The folders sit in the current directory, or
under `NAMEMATCH_ROOT` if that is set.

A path given on the command line always overrides discovery, and an `--out`
carrying its own directory is written exactly where it says.

## Use

```bash
# 1. score and persist -- newest file from each input folder,
#    review workbook to Results/review_run<N>.xlsx
python -m namematch run --db match.db

# ...or name the files explicitly
python -m namematch run reference_list.xlsx new_users.xlsx \
    --db match.db --out review.xlsx

# 2. reviewers fill the 'decision' column in the workbook, then
python -m namematch import-decisions review_run1.xlsx --db match.db

# 3. what was confirmed
python -m namematch results --db match.db

# re-export only what is still undecided
python -m namematch export --db match.db --out review_round2.xlsx
```

`import-decisions` also looks in `Results/` when given a bare filename, so the
name printed by `run` can be pasted straight back in.

Column headers are auto-detected, so the two spreadsheets need not agree with
each other. `run` prints the detected mapping and **per-field coverage on both
sides** — read that number before anything else. A field present in 4% of the
master list is not pulling weight, and tells you where backfilling would pay.

Override any column when detection guesses wrong:

```bash
python -m namematch run list.xlsx new.xlsx \
    --list-name-col "Name of Person" --new-name-col full_name \
    --list-mother-col "Mother Name" --new-mobile-col "Contact Number"
```

Ad-hoc scoring of two records, for when a reviewer disagrees with the engine:

```bash
python -m namematch inspect "Ramesh Kumar" "R. Kumar" \
    --father-a "Suresh Kumar" --mother-a "Sita Devi" --mother-b "Sita Devi" \
    --dob-a 15/08/1987 --dob-b 15/08/1987 \
    --mobile-a "+91 98860 12345" --mobile-b "09886012345"
```

Try it on generated data first — the sample master list is deliberately sparse:

```bash
python make_sample_data.py   # writes into Blacklist/ and New Admissions/
python -m namematch run --db demo.db
python evaluate_sample.py --db demo.db
```

## The rubric

100 points across five fields, weighted by **discriminating power** rather than
by availability. Current weights were set on 30 Nov 2026 (previously
28 / 24 / 20 / 14 / 14), with date of birth now the leading field.

| Field | Points | Comparator | Why this weight |
|---|---|---|---|
| name | 30 | IDF-weighted token-set Jaro-Winkler | the anchor; without it there is nothing to compare |
| DOB | 40 | tiered lookup | the strongest single signal: ~1 in 15,000 across an adult range, and it does not change over time |
| mobile | 10 | exact / typo / differs | near-unique (~1 in 10⁹) when right, but the field most often wrong; an exact match still promotes a pair (see below), which matters more than its points |
| father | 10 | same as name | corroborates rather than identifies |
| mother | 10 | same as name | same, and survives marriage where father's name sometimes does not |

Father and mother share one IDF fit, since parent-name token frequencies come
from the same population. Together they are worth two-thirds of the person's
own name: they support a match but do not separate siblings.

The weights live in `config.py` (`Weights`). Changing them changes every score,
so the next screening re-scores every applicant rather than carrying earlier
results over, and decisions are not carried over either.

**DOB tiers** (fraction of the DOB weight, and points at the full 40):
exact 1.0 → 40 · day/month transposed 0.9 → 36 · same year and month, day
within 3 → 0.7 → 28 · year only 0.333 → 13.3 · one side a 01-January
placeholder, years agree 0.2 → 8 · years differ by one 0.167 → 6.7 ·
otherwise 0.

Two records both reading `01-01-1986` are treated as **year-level** evidence,
not an exact match, even though the dates are literally equal. In Indian data
those are usually two enrolment placeholders sharing a birth year rather than
two people born on New Year's Day. Genuine 1 January births are penalised by
this; it is the safer direction to be wrong in.

**Mobile is asymmetric evidence.** Agreement is very strong — it can promote a
pair on its own. Disagreement is weak, because numbers churn, families share a
handset and one person often has two. A differing mobile therefore contributes
a small amount of contradiction weight and **never vetoes alone**.

Normalisation handles `+91` / `0` prefixes, spaces and hyphens, Excel numeric
cells, and two numbers in one cell (best tier across the cross product). It
rejects landlines written with an STD code — `080-2555 1234` would otherwise
strip to a plausible-looking 10-digit mobile — and discards filler numbers
(`9999999999`, `1234567890`, all-same-digit), which are the single most
damaging mobile failure mode: one filler matches every other record carrying
the same filler.

**Buckets** (shown to reviewers as High / Medium / Low; set 2 Dec 2026 at the
Admission Team's request; previously Medium above 60, Low 45 to 60):

| Bucket | Score |
|---|---|
| strong (High) | above 75 |
| medium (Medium) | above 50, up to and including 75 |
| low (Low) | 30 up to and including 50 |
| dropped | below 30: not stored, not shown for review |

75 itself is Medium and 50 itself is Low. The cut-offs live in `config.py`
(`Buckets`). Caps and promotions (below) can move a pair to another bucket
whatever its score.

The Low floor of 30 is deliberately wide. On the sample below it brings in
many pairs that share only a surname with a classified entry that has no date
of birth, so expect a long Low list in which few pairs are real matches.

## Sparse fields: the coverage model

Pro-rata redistribution alone would let a two-field comparison score a flat
100. So the score is the weighted agreement across the fields present on
**both** sides, multiplied by a confidence factor:

```
coverage   = (weight of shared fields) / 100
confidence = min(1, (coverage / target_coverage) ** coverage_gamma)
```

With the defaults (`target_coverage` 0.60, `coverage_gamma` 0.5, a square root):

| Shared fields | Coverage | Confidence |
|---|---|---|
| all five | 1.00 | 1.00 |
| name + DOB + mobile | 0.80 | 1.00 |
| name + DOB + father (or mother) | 0.80 | 1.00 |
| name + DOB | 0.70 | 1.00 |
| name + mobile | 0.40 | 0.82 |
| name + father (or mother) | 0.40 | 0.82 |
| name only | 0.30 | 0.71 |

With the current weights, name + DOB alone (0.70) clears the 0.60 target, so a
master record carrying only those two is scored at full confidence and can
reach `strong` when both match exactly. Records without a DOB are the ones held
back: name + mobile or name + one parent loses about a fifth of every field's
points. Raise `target_coverage` if your list is mostly complete and you want
sparse records held back harder; lower it if everything is piling up in
`medium`.

In the web app, a match whose scores were reduced this way says so under the
comparison: "All scores are reduced because only X% of the matching
information is available."

Both numbers are surfaced per pair: the review workbook has a `coverage`
column, and `raw_total` in the database holds the score before the factor.

## Contradictions, not one-off vetoes

Disagreements are counted and weighted, so two weak ones can together outweigh
a good name match while one alone cannot.

| Contradiction | Weight | Reasoning |
|---|---|---|
| gender differs | 2.0 | rarely recorded wrongly; close to decisive |
| DOB years differ by more than 1 | 1.5 | both dates real, neither a placeholder |
| father's names differ | 1.0 | both present, similarity below 0.55 |
| mother's names differ | 1.0 | same |
| mobile differs | 0.5 | churn and shared handsets are normal |

**Veto** at total weight ≥ 2.0, or on any single contradiction when the
person's own name is below 0.90 similar. Above that name threshold a single
contradiction goes to **review instead of being dropped**: identical names with
one contradicting detail is either relatives or a data-entry error, and a human
should decide which.

**An exact mobile offsets up to 1.5 of contradiction weight** — the same
handset with a mistyped DOB is more likely one person than two. It explicitly
cannot offset **gender**, because two people sharing a phone is precisely the
case that must still be dropped.

**Caps** (bucket lowered despite the score):

- `capped_no_structured_evidence` — no DOB or mobile agreement that genuinely
  discriminates. Names alone never auto-accept. Weak DOB tiers
  (`placeholder_year`, `year_off_by_one`) do not count here.
- `capped_common_tokens` — every matched name token is ubiquitous (Kumar,
  Devi, Singh) **and** both sides still have distinguishing tokens that failed
  to match. "Ramesh Kumar" vs "Mahesh Kumar".
- `capped_low_coverage` — coverage below 0.40 (with the current weights: a
  name with nothing else, which is capped at medium).

**Promotions** (bucket raised), all requiring **zero contradictions**, offset or
not — an auto-accept needs the absence of disagreement, not merely its excuse:

- `promoted_mobile_exact` — same number plus name ≥ 0.90 similar.
- `promoted_mobile_and_dob` — same number and exact DOB.
- `promoted_exact_dob` — exact DOB, name and every present parent field
  ≥ 0.95, **every matched token** individually ≥ 0.95, nothing left unmatched.
  The per-token check exists because a weighted average can clear the
  threshold while the token that actually identifies the person matched poorly.

## Normalisation

Both sides go through identical code. Raw values are never overwritten —
reviewers see what was submitted, not what the folder made of it.

1. **Structural** — Unicode NFC, strip combining marks, casefold, punctuation
   to spaces, collapse whitespace.
2. **Honorifics and relationship markers** — Shri, Smt, Kum, Late, Dr, Thiru,
   S/o, D/o, W/o, putra, bin. `Md` and `Mohd` are deliberately **not** treated
   as honorifics; they abbreviate Muhammad, and deleting them destroys the only
   distinguishing token in many records. They fold to a canonical form instead.
3. **Transliteration folding** — `aa→a`, `th→t`, `sh→s`, `ksh→x`, `w→v`,
   doubled consonants collapsed, one trailing schwa or aspiration dropped.
   Krishna / Krishnaa / Krishn → `krisn`. Vishwanath / Viswanath → `visvanat`.
   Ramesh and Rameshwar stay correctly distinct.
   The folded form is a **match key only** and is never shown to a human. It is
   used via `max(raw, folded × 0.97)`, so folding can only help, raw agreement
   always outranks folded agreement, and any pair that leaned on it is flagged
   `fold_assisted`.
4. **Tokens as a bag, not a sequence** — Indian names have no reliable
   given/surname order. "K. Ramesh" and "Ramesh Kumar K" are the same person,
   so tokens are matched by greedy assignment, never position by position.
5. **Initials tracked separately** — two agreeing initials earn full credit;
   an initial against a full token earns half.
6. **IDF token weighting** — Kumar, Devi, Bai, Singh, Reddy and Sharma appear
   so often they carry almost no identifying information. Each token is
   weighted by `log(N / count)` fitted over **both** sides of your actual data,
   rather than against a hardcoded stoplist. This single step does more for
   accuracy than any clever string metric.
7. **Parent-column swap detection** — spreadsheets get the father and mother
   columns transposed. If the crossed pairing scores materially better than the
   direct one, it is used and the pair is flagged `parent_fields_swapped`.
   Scoring zero on both is the wrong answer.

Phonetic algorithms (Soundex, Metaphone, NYSIIS) are deliberately **not** used:
they are tuned for Anglo-European names and perform poorly on Indian ones.

## Calibration

The numbers in `config.py` are a starting point, not a truth.

```bash
python -m namematch write-config --out namematch.config.json
# edit, then
python -m namematch run --config namematch.config.json --db match.db
```

The loop:

1. **Read the field-coverage table first.** If `mother` is present in 4% of
   your master list, its 10 points are mostly theoretical, and the honest move
   is either to backfill or to reweight.
2. **First run, review everything down to the Low floor (30).** At this volume that is one
   afternoon, and it tells you where the real boundary sits.
3. **Plot two histograms of the score** — true matches and non-matches, from
   reviewer verdicts. You want a visible valley between the humps; set the
   bands at its edges. No valley means the comparator is the problem, not the
   thresholds.
4. **Look at what sits just below the reject line.** Missed matches at 55 tell
   you which field is underweighted.
5. **Add every reviewer disagreement to `LABELLED_PAIRS`** in
   `tests/test_namematch.py`. That fixture is simultaneously the regression
   guard and the calibration set. Several of its labels have been corrected
   because the engine was right and the label was wrong; expect that, and
   record the reasoning in the comment when it happens.

On the generated sample — 60 planted duplicates among 2,000 near-complete new
records, against a 200-row master list with 80% DOB, 57% father, 35% mobile
and 30% mother coverage — with the current weights and buckets (measured
2 Dec 2026):

| Bucket | True duplicates | Cumulative recall | Precision in bucket |
|---|---|---|---|
| strong | 43 | 72% | 100% |
| medium | 15 | 97% | 20% |
| low | 2 | **100%** | 0.4% |
| not surfaced | 0 | | |

606 review rows for 60 true duplicates, across 498 of the 2,000 applicants.
The Low floor of 30 catches the one duplicate the previous floor of 45 missed:
an applicant recorded with initials only ("D. Desai", mother "M. Devi") and a
01-January placeholder DOB, at 43.3. The cost is the queue: with the previous
cut-offs (Medium above 60, Low from 45) the same run gives 127 rows and 59 of
60 duplicates. Of the 479 extra rows, about 330 compare the name alone: the
classified entry has no DOB, father, mother or mobile, and almost none of them
are real matches. A floor of 40 would also have caught all 60, in 183 rows.
Check the Low list's size on your own data after the first screening. **Your real numbers will be worse**, because the sample's
corruptions are synthetic and independent.

To reproduce, run `make_sample_data.py`, `python -m namematch run` and
`evaluate_sample.py` (see Use, above).

## Persistence

SQLite, five tables: `runs`, `records`, `pairs`, `decisions`, `token_idf`.

`pairs` stores per-field scores and similarities, `coverage`, `confidence`,
`raw_total`, the contradiction list and its weight, every flag, and
`detail_json` — which tokens matched, which did not, the effective field
weights, the mobile numbers considered. Enough to reconstruct any score without
re-running.

The important design point is `pair_key`: a hash of the two records'
**normalised identities** (now including mother and mobile), not of their row
numbers or database ids. Re-upload the same spreadsheets next month and
reviewer decisions re-attach to the same logical pairs, so nobody
re-adjudicates work already done.

The applicant's own identity across runs is their **admission ID**, which
the new-records file must carry (unique, non-blank; a header like "Admission
ID" is detected ahead of any other ID column). `run` scores only applicants
who are new, whose data changed, or who were last scored against a different
list or config; the rest are carried over and `run` reports how many.

## Known limits

- **Married women's records.** One dataset may hold the father's name where the
  other holds the husband's. Adding mother's name helps materially here —
  a mother's name does not change with marriage — but where only the father
  column exists on both sides the problem remains. Widen the review band, and
  consider treating a female record with a father mismatch as `father_missing`
  rather than as a contradiction.
- **Mobile recycling.** Indian numbers are reassigned after a dormancy period.
  A shared number is strong evidence, but on an old master list it can be
  evidence about the *previous* subscriber. If your list is more than a few
  years old, lower `mobile` weight and `mobile_exact_contradiction_credit`.
- **Shared family handsets.** One household number across several records will
  generate mutual candidates. The gender carve-out catches some of these; the
  rest need the review queue.
- **Folding over-collapses sometimes.** Because similarity takes the max of raw
  and folded, an over-collapse can raise a score it should not. The
  `fold_assisted` flag exists so reviewers catch these. `fold_b_to_v` is off by
  default: it collapses Bishnu/Vishnu correctly and Bala/Vala wrongly.
- **Hand-tuned weights.** This approximates Fellegi-Sunter, which derives
  weights from `m` (agreement given a match) and `u` (agreement given a
  non-match) per field. IDF weighting is a cheap stand-in for the `u` side.
  With a few hundred labelled pairs you cannot estimate `m` and `u` reliably,
  so hand-tuning plus a wide review band is the right call — but past tens of
  thousands of records, move to
  [Splink](https://moj-analytical-services.github.io/splink/).
- **No blocking stage.** The full cross product is compared, which removes a
  class of "the blocking key lost the pair" bug but scales quadratically. At
  5,000 × 500 that is fine. Beyond ~10⁸ comparisons, block on birth year or
  mobile prefix and union the candidate sets from more than one key.
- **Not an identity verification system.** It tells you two records probably
  describe the same person. It does not tell you that the person in front of
  you is that person.

## Layout

```
namematch/
  config.py      weights, thresholds, contradiction weights, folding toggles
  normalise.py   Unicode, honorifics, folding, DOB parsing, mobile parsing
  similarity.py  Jaro-Winkler, rapidfuzz fast path + pure-Python fallback
  scoring.py     IDF weighting, comparators, coverage, contradictions, buckets
  db.py          SQLite schema and persistence
  excel.py       column auto-detection; formatted review workbook
  pipeline.py    orchestration and field-coverage reporting
  cli.py         command line interface
tests/
  test_namematch.py   19 tests + LABELLED_PAIRS calibration fixture
make_sample_data.py    generate demo spreadsheets (sparse master list)
evaluate_sample.py     recall/precision against the planted duplicates
```

`score_pair` is a pure function — no I/O, no state — which is what lets the
fixture file serve as both regression guard and calibration set.
