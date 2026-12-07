import { VERDICT_LABEL } from "../api/types";
import type { Decision, Verdict } from "../api/types";
import { formatWhen } from "./Layout";

export interface Clash {
  pairKey: string;
  /** What this reviewer tried to record. */
  verdict: Verdict;
  /** What is on record now: someone else's decision, made after this screen loaded. */
  current: Decision | null;
  /** Send this to replace it on purpose. */
  currentVersion: number;
}

/**
 * A colleague decided this match after it was opened here, so this save was
 * refused rather than silently replacing theirs. The reviewer chooses: keep
 * the decision on record, or replace it knowingly (which is audited). Their
 * note is kept either way.
 */
export default function DecisionClash({
  clash,
  onKeep,
  onReplace,
  busy,
}: {
  clash: Clash;
  onKeep: () => void;
  onReplace: () => void;
  busy: boolean;
}) {
  const theirs = clash.current;
  const who = theirs ? theirs.reviewer || theirs.reviewer_email || "Another reviewer" : null;
  const same = theirs?.verdict === clash.verdict;
  return (
    <div className="clash-alert" role="alert">
      <strong className="clash-title">
        Not saved: {who ?? "someone else"} decided this match after you opened it.
      </strong>
      {theirs && (
        <p>
          {who} marked it <strong>{VERDICT_LABEL[theirs.verdict]}</strong> on{" "}
          {formatWhen(theirs.decided_at)}
          {theirs.notes ? (
            <> &mdash; &ldquo;{theirs.notes}&rdquo;</>
          ) : (
            <>
              <span className="faint"> (no note)</span>.
            </>
          )}
        </p>
      )}
      <p>
        You chose <strong>{VERDICT_LABEL[clash.verdict]}</strong>
        {same ? ", the same decision" : ""}. Your note is kept.
      </p>
      <div className="clash-actions">
        <button type="button" className="btn btn-primary" onClick={onKeep} disabled={busy}>
          Keep {who ? `${who}'s` : "their"} decision
        </button>
        <button type="button" className="btn" onClick={onReplace} disabled={busy}>
          Replace with {same ? "mine" : VERDICT_LABEL[clash.verdict]}
        </button>
      </div>
    </div>
  );
}
