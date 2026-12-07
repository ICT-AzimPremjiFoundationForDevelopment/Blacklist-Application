import { useState } from "react";

import { exportApplicantResults, useCycle, useStartCycle } from "../api/hooks";
import type { CycleSummary } from "../api/types";
import DownloadButton from "./DownloadButton";
import { ErrorNotice, formatWhen } from "./Layout";

const MAX_REASON = 500;

function plural(n: number, one: string, many: string) {
  return `${n} ${n === 1 ? one : many}`;
}

/**
 * The current review cycle, and starting a new one: a clean slate for the
 * whole Admission Team.
 *
 * Starting one is two steps. The first shows a warning that counts exactly
 * what will be archived -- including a colleague's work and any review left
 * unfinished -- and offers the results download before it is gone from view.
 * The second needs a reason, which goes to the audit log.
 */
export default function NewCycle() {
  const [open, setOpen] = useState(false);
  const cycle = useCycle(true);
  const data = cycle.data;
  const hasWork = Boolean(data?.run_ids.length);

  return (
    <div className="cycle">
      <div className="cycle-line">
        <span className="dim">
          {data?.cycle ? (
            <>
              Current review round: started {formatWhen(data.cycle.started_at)} by{" "}
              {data.cycle.started_by} (<em>{data.cycle.reason}</em>)
            </>
          ) : (
            "Current review round: started with the first upload"
          )}
        </span>
        {!open && (
          <button
            type="button"
            className="btn btn-sm btn-quiet"
            disabled={!hasWork}
            title={
              hasWork
                ? "For a new admissions round. Archives all matches and decisions so far and empties Review Matches."
                : "Nothing to archive yet"
            }
            onClick={() => {
              cycle.refetch();
              setOpen(true);
            }}
          >
            Start a new review round...
          </button>
        )}
      </div>
      {open && data && <Warning summary={data} onClose={() => setOpen(false)} />}
      <ErrorNotice error={cycle.error} />
    </div>
  );
}

function Warning({ summary, onClose }: { summary: CycleSummary; onClose: () => void }) {
  const start = useStartCycle();
  const [reason, setReason] = useState("");
  const trimmed = reason.trim();
  const waiting = summary.open_jobs > 0;
  const downloadable = summary.applicants_reviewed + summary.applicants_unmatched > 0;

  return (
    <div className="cycle-warning" role="alertdialog" aria-labelledby="cycle-warning-title">
      <strong id="cycle-warning-title" className="cycle-warning-title">
        Start a new review round for the whole Admission Team?
      </strong>

      <p>This will archive:</p>
      <ul>
        <li>{plural(summary.run_ids.length, "screening", "screenings")}</li>
        <li>
          {plural(summary.applicants, "applicant", "applicants")}:{" "}
          {summary.applicants_reviewed} reviewed, {summary.applicants_open} still to
          review, {summary.applicants_unmatched} with no matches
        </li>
        <li>
          {plural(summary.matches_decided, "match decision", "match decisions")}
          {summary.reviewers.length > 0 && <> by {summary.reviewers.join(", ")}</>}
        </li>
      </ul>
      <p>
        After this, Review Matches and the results download will be empty for
        everyone. The next applicant list will be screened from the start, and
        earlier decisions will <strong>not</strong> be reused. Archived decisions
        stay on record but are no longer shown here.
      </p>

      {summary.applicants_open > 0 && (
        <p className="notice notice-error">
          {plural(summary.applicants_open, "applicant still has", "applicants still have")}{" "}
          {plural(summary.matches_open, "match", "matches")} without a decision. Their
          review will stay unfinished.
        </p>
      )}
      {waiting && (
        <p className="notice notice-error">
          A screening is still in progress. Wait for it to finish before you start
          a new review round.
        </p>
      )}

      {downloadable && (
        <div className="row" style={{ gap: 8 }}>
          <span className="dim">Keep a copy of the results first:</span>
          <DownloadButton
            title="Every applicant reviewed so far, plus those with No Match"
            onDownload={() => exportApplicantResults()}
          >
            Download results
          </DownloadButton>
        </div>
      )}

      <label className="cycle-reason">
        <span>Reason (required, saved in the audit log)</span>
        <textarea
          rows={2}
          maxLength={MAX_REASON}
          value={reason}
          placeholder="e.g. 2027-28 admissions round"
          onChange={(event) => setReason(event.target.value)}
          disabled={start.isPending}
        />
      </label>

      <div className="row" style={{ gap: 8 }}>
        <button
          type="button"
          className="btn btn-danger"
          disabled={!trimmed || waiting || start.isPending}
          onClick={() =>
            start.mutate(
              { reason: trimmed, runIds: summary.run_ids },
              { onSuccess: onClose },
            )
          }
        >
          {start.isPending ? "Archiving..." : "Archive and start new round"}
        </button>
        <button type="button" className="btn" disabled={start.isPending} onClick={onClose}>
          Cancel
        </button>
      </div>
      <ErrorNotice error={start.error} />
    </div>
  );
}
