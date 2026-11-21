import type { RecordDecision } from "../api/hooks";
import { VERDICT_LABEL } from "../api/types";
import type { Decision, PairDetail, Verdict } from "../api/types";
import { formatWhen } from "./Layout";

/** Pass = the two people are not the same; Fail = they are. */
const VERDICTS: { value: Verdict; key: string }[] = [
  { value: "not_match", key: "P" },
  { value: "match", key: "F" },
];

/** Tag colour per verdict: Pass is green and Fail red, the reverse of the raw values. */
const VERDICT_TAG: Record<Verdict, string> = {
  not_match: "tag-match",
  match: "tag-not_match",
  unsure: "tag-unsure",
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
}: {
  pair: PairDetail;
  record: RecordDecision;
  notes: string;
  onNotesChange: (value: string) => void;
  onDecide: (verdict: Verdict) => void;
  /** The match the P and F keys act on. */
  active: boolean;
}) {
  const saved = pair.decision;
  const notesChanged = (saved?.notes ?? "") !== notes;

  return (
    <section
      className={`decide${active ? " decide-active" : ""}`}
      aria-label={`Record an outcome for the match with ${pair.blacklist_name}`}
    >
      <div className="row">
        <div className="verdicts">
          {VERDICTS.map((option) => (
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

      <div style={{ marginTop: 10 }}>
        <textarea
          className="notes"
          placeholder="Notes (optional) -- why this outcome, for whoever reads it next"
          value={notes}
          onChange={(event) => onNotesChange(event.target.value)}
        />
        {notesChanged && (
          <div className="row" style={{ marginTop: 6 }}>
            <span className="faint" style={{ fontSize: 12.5 }}>
              {saved
                ? "Notes not yet recorded."
                : "Notes are saved with the outcome."}
            </span>
            {saved && (
              <button
                className="btn btn-sm"
                onClick={() => onDecide(saved.verdict)}
                disabled={record.isPending}
              >
                Record note against &ldquo;{VERDICT_LABEL[saved.verdict]}&rdquo;
              </button>
            )}
          </div>
        )}
      </div>

      {saved && (
        <div className="history">
          <span className="label-caps">Current outcome</span>
          <ol>
            <HistoryRow entry={saved} current />
          </ol>

          {pair.history.length > 0 && (
            <>
              <span className="label-caps" style={{ marginTop: 10 }}>
                Superseded ({pair.history.length}) &mdash; kept, not erased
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
      <span className={current ? "" : "faint"}>{entry.reviewer}</span>
      <span className="faint mono">{formatWhen(entry.decided_at)}</span>
      {entry.notes && <span className="dim">&ldquo;{entry.notes}&rdquo;</span>}
    </li>
  );
}
