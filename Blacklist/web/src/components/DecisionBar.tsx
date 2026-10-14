import type { RecordDecision } from "../api/hooks";
import type { Decision, PairDetail, Verdict } from "../api/types";
import { formatWhen } from "./Layout";

const VERDICTS: { value: Verdict; label: string; key: string }[] = [
  { value: "match", label: "Match", key: "M" },
  { value: "not_match", label: "Not a match", key: "N" },
  { value: "unsure", label: "Unsure", key: "U" },
];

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
 * header instead, where it says which position was saved.
 */
export default function DecisionBar({
  pair,
  record,
  notes,
  onNotesChange,
  onDecide,
  autoAdvance,
  onAutoAdvanceChange,
}: {
  pair: PairDetail;
  record: RecordDecision;
  notes: string;
  onNotesChange: (value: string) => void;
  onDecide: (verdict: Verdict) => void;
  autoAdvance: boolean;
  onAutoAdvanceChange: (value: boolean) => void;
}) {
  const saved = pair.decision;
  const notesChanged = (saved?.notes ?? "") !== notes;

  return (
    <section className="decide" aria-label="Record an outcome">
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
              {option.label}
              <kbd>{option.key}</kbd>
            </button>
          ))}
        </div>

        <div className="spacer" />

        <label className="row" style={{ gap: 6, fontSize: 12.5 }}>
          <input
            type="checkbox"
            checked={autoAdvance}
            onChange={(event) => onAutoAdvanceChange(event.target.checked)}
          />
          <span className="dim">Advance after recording</span>
        </label>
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
                Record note against &ldquo;{saved.verdict}&rdquo;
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
      <span className={`tag tag-${entry.verdict}`}>{entry.verdict}</span>
      <span className={current ? "" : "faint"}>{entry.reviewer}</span>
      <span className="faint mono">{formatWhen(entry.decided_at)}</span>
      {entry.notes && <span className="dim">&ldquo;{entry.notes}&rdquo;</span>}
    </li>
  );
}
