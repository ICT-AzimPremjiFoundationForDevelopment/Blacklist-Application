import type { RecordDecision } from "../api/hooks";
import { allowedVerdicts, VERDICT_LABEL } from "../api/types";
import type { Decision, PairDetail, Verdict } from "../api/types";
import { formatWhen } from "./Layout";

/**
 * Pass = the two people are not the same; Fail = they are. Proceed as per
 * policy = they are, and the decision is taken outside this application.
 */
const VERDICTS: { value: Verdict; key: string }[] = [
  { value: "not_match", key: "P" },
  { value: "match", key: "F" },
  { value: "policy", key: "A" },
];

/** Tag colour per verdict: Pass is green and Fail red, the reverse of the raw values. */
const VERDICT_TAG: Record<Verdict, string> = {
  not_match: "tag-match",
  match: "tag-not_match",
  unsure: "tag-unsure",
  policy: "tag-policy",
};

/**
 * Recording an outcome.
 *
 * There is no save button, by design: pressing a verdict is the save. The
 * state line to the right of the buttons is the only feedback, and it is
 * there so "nothing is lost if the browser closes" is something the reviewer
 * can see rather than something they have to trust.
 *
 * Notes and the recording itself are owned by the Review screen, not here.
 * They were local to this component once, which meant a click recorded the
 * outcome but did not advance while the keyboard shortcut did both -- the
 * same action behaving differently depending on how it was triggered.
 *
 * The save indicator is not here either. Scoped to the open pair it was
 * worse than useless: with advance-on-record the reviewer has already moved
 * on by the time the outcome is confirmed, so the confirmation flashed on a
 * pair it did not describe, or never appeared at all. It lives in the queue
 * header instead, where it names the applicant and match that was saved.
 */
export default function DecisionBar({
  pair,
  record,
  notes,
  onNotesChange,
  onDecide,
  active,
  failCheck = null,
  onConfirmFail,
  onCancelFail,
  noteMissing = null,
}: {
  pair: PairDetail;
  record: RecordDecision;
  notes: string;
  onNotesChange: (value: string) => void;
  onDecide: (verdict: Verdict) => void;
  /** The match the P and F keys act on. */
  active: boolean;
  /**
   * Set while a Fail or Proceed as per policy here waits for confirmation:
   * the outcome asked for, and the applicant's other matches already found
   * to be them, as "Match 1: Name (Fail)". Null otherwise.
   */
  failCheck?: { verdict: Verdict; others: string[] } | null;
  onConfirmFail?: () => void;
  onCancelFail?: () => void;
  /** Set when a decision here was blocked for want of a note: the one asked for. */
  noteMissing?: Verdict | null;
}) {
  const saved = pair.decision;
  // Proceed as per policy is offered for Greylist matches only.
  const options = VERDICTS.filter((v) => allowedVerdicts(pair.list_type).includes(v.value));
  const notesHint =
    pair.list_type === "grey"
      ? "Explain why you made this decision (required for Pass or Proceed as per policy)"
      : "Explain why you made this decision (required for Pass)";
  const notesChanged = (saved?.notes ?? "") !== notes;

  return (
    <section
      className={`decide${active ? " decide-active" : ""}`}
      aria-label={`Record an outcome for the match with ${pair.blacklist_name}`}
    >
      <div className="row">
        <div className="verdicts">
          {options.map((option) => (
            <button
              key={option.value}
              type="button"
              className={`verdict-btn${
                saved?.verdict === option.value ? ` on-${option.value}` : ""
              }`}
              onClick={() => onDecide(option.value)}
              disabled={record.isPending}
              aria-pressed={saved?.verdict === option.value}
            >
              {VERDICT_LABEL[option.value]}
              {active && <kbd>{option.key}</kbd>}
            </button>
          ))}
        </div>
      </div>

      {failCheck && (
        <SecondFail
          others={failCheck.others}
          verdict={failCheck.verdict}
          notes={notes}
          onNotesChange={onNotesChange}
          pending={record.isPending}
          onConfirm={() => onConfirmFail?.()}
          onCancel={() => onCancelFail?.()}
        />
      )}

      <div style={{ marginTop: 10, display: failCheck ? "none" : undefined }}>
        <textarea
          className="notes"
          placeholder={notesHint}
          value={notes}
          onChange={(event) => onNotesChange(event.target.value)}
          aria-invalid={noteMissing ? true : undefined}
          aria-describedby={noteMissing ? `note-missing-${pair.pair_key}` : undefined}
        />
        {noteMissing && (
          <p
            id={`note-missing-${pair.pair_key}`}
            className="notice notice-error"
            role="alert"
            style={{ margin: "6px 0 0" }}
          >
            Add a note to explain why you chose {VERDICT_LABEL[noteMissing]}. The
            decision has not been saved.
          </p>
        )}
        {notesChanged && (
          <div className="row" style={{ marginTop: 6 }}>
            <span className="faint" style={{ fontSize: 12.5 }}>
              {saved
                ? "Note not saved yet."
                : "The note is saved when you choose a decision."}
            </span>
            {saved && (
              <button
                className="btn btn-sm"
                onClick={() => onDecide(saved.verdict)}
                disabled={record.isPending}
              >
                Save note with &ldquo;{VERDICT_LABEL[saved.verdict]}&rdquo;
              </button>
            )}
          </div>
        )}
      </div>

      {saved && (
        <div className="history">
          <span className="label-caps">Current decision</span>
          <ol>
            <HistoryRow entry={saved} current />
          </ol>

          {pair.history.length > 0 && (
            <>
              <span className="label-caps" style={{ marginTop: 10 }}>
                Earlier decisions ({pair.history.length})
              </span>
              <ol>
                {pair.history.map((entry, index) => (
                  <HistoryRow key={`${entry.decided_at}-${index}`} entry={entry} />
                ))}
              </ol>
            </>
          )}
        </div>
      )}
    </section>
  );
}

/**
 * One applicant is at most one person, so a second match -- Fail or Proceed as
 * per policy -- is right only when the classified list holds the same student
 * twice: listed by two campuses, or with a typo in one entry. Asked before it
 * is recorded, with a note required so the reason is on record and the
 * duplicate can be cleaned up. The server refuses it without a note too.
 */
function SecondFail({
  others,
  verdict,
  notes,
  onNotesChange,
  pending,
  onConfirm,
  onCancel,
}: {
  others: string[];
  verdict: Verdict;
  notes: string;
  onNotesChange: (value: string) => void;
  pending: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const hasNote = notes.trim().length > 0;
  const label = VERDICT_LABEL[verdict];
  return (
    <div className="second-fail" role="alertdialog" aria-labelledby="second-fail-title">
      <strong id="second-fail-title">
        This applicant is already marked as a match for {others.join(", ")}.
      </strong>
      <span>
        Mark this as &ldquo;{label}&rdquo; only if both classified entries are the
        same student listed twice, and add a note saying why.
      </span>
      <textarea
        className="notes"
        autoFocus
        placeholder="Required. For example: same student listed by two campuses."
        value={notes}
        onChange={(event) => onNotesChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape") onCancel();
        }}
      />
      <div className="row" style={{ gap: 8 }}>
        <button
          type="button"
          className="btn btn-danger"
          disabled={!hasNote || pending}
          title={hasNote ? undefined : "Add a note first"}
          onClick={onConfirm}
        >
          {pending ? "Saving..." : `Same student listed twice: mark as ${label}`}
        </button>
        <button type="button" className="btn" disabled={pending} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}

function HistoryRow({
  entry,
  current = false,
}: {
  entry: Decision;
  current?: boolean;
}) {
  return (
    <li>
      <span className={`tag ${VERDICT_TAG[entry.verdict]}`}>
        {VERDICT_LABEL[entry.verdict]}
      </span>
      <span className={current ? "" : "faint"}>
        {entry.reviewer || entry.reviewer_email || "Unknown reviewer"}
      </span>
      <span className="faint mono">{formatWhen(entry.decided_at)}</span>
      {entry.notes && <span className="dim">&ldquo;{entry.notes}&rdquo;</span>}
    </li>
  );
}
