import { Link } from "react-router-dom";

import { exportOutcomes, exportRun, useRuns } from "../api/hooks";
import DownloadButton from "../components/DownloadButton";
import { ErrorNotice, formatWhen, Meter, Tag } from "../components/Layout";

export default function Runs() {
  const runs = useRuns();
  const anyDecided = (runs.data ?? []).some((run) => run.decided > 0);

  return (
    <>
      <h1>Runs</h1>
      <p className="lede">
        Every completed screening. Matches from later screenings are added to
        the end of Review Matches, so the order a reviewer sees never changes
        under them.
      </p>
      <p className="lede" style={{ marginTop: -10 }}>
        Three different downloads: <strong>Pending</strong> is the matches
        still without a decision, <strong>Reviewed</strong> is every match
        that has one, and <strong>Confirmed</strong> is only the matches marked
        as the same person.
      </p>

      <div className="card">
        <div className="card-head">
          <h2>Completed</h2>
          <div className="row" style={{ gap: 6 }}>
            <span className="dim" style={{ fontSize: 12.5 }}>
              All runs:
            </span>
            <DownloadButton
              title="Every reviewed match across all screenings, each match once"
              disabled={!anyDecided}
              onDownload={() => exportOutcomes("reviewed", null)}
            >
              Reviewed
            </DownloadButton>
            <DownloadButton
              title="Every match marked as the same person, across all screenings"
              disabled={!anyDecided}
              onDownload={() => exportOutcomes("confirmed", null)}
            >
              Confirmed
            </DownloadButton>
          </div>
        </div>

        <div className="scroll-x">
          <table>
            <thead>
              <tr>
                <th>Run</th>
                <th>When</th>
                <th>Records</th>
                <th>Flagged</th>
                <th>Buckets</th>
                <th>Reviewed</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(runs.data ?? []).map((run) => (
                <tr key={run.run_id}>
                  <td className="mono">{run.run_id}</td>
                  <td className="dim">{formatWhen(run.created_at)}</td>
                  <td className="mono dim">
                    {run.new_count} new
                    {run.scored_count !== null && run.scored_count !== run.new_count && (
                      <span title="The rest had not changed since an earlier screening">
                        {" "}({run.scored_count} screened)
                      </span>
                    )}
                    <br />
                    {run.list_count} list
                  </td>
                  <td className="mono">{run.pair_count ?? 0}</td>
                  <td>
                    <div className="row" style={{ gap: 5 }}>
                      <Tag kind="strong">{run.buckets.strong}</Tag>
                      <Tag kind="medium">{run.buckets.medium}</Tag>
                      <Tag kind="low">{run.buckets.low}</Tag>
                    </div>
                  </td>
                  <td style={{ minWidth: 150 }}>
                    <div className="row" style={{ gap: 8 }}>
                      <Meter done={run.decided} total={run.pair_count ?? 0} />
                      <span className="mono faint">
                        {run.decided}/{run.pair_count ?? 0}
                      </span>
                    </div>
                  </td>
                  <td>
                    <div
                      className="row"
                      style={{ gap: 6, justifyContent: "flex-end" }}
                    >
                      <Link className="btn btn-sm" to="/review">
                        Review
                      </Link>
                      <DownloadButton
                        title="The matches still without a decision"
                        onDownload={() => exportRun(run.run_id, "pending")}
                      >
                        Pending
                      </DownloadButton>
                      <DownloadButton
                        title="Every reviewed match, with decision, reviewer and time"
                        disabled={!run.decided}
                        onDownload={() => exportRun(run.run_id, "reviewed")}
                      >
                        Reviewed
                      </DownloadButton>
                      <DownloadButton
                        title="Only the matches marked as the same person"
                        disabled={!run.decided}
                        onDownload={() => exportRun(run.run_id, "confirmed")}
                      >
                        Confirmed
                      </DownloadButton>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {runs.data && !runs.data.length && (
          <p className="empty">No screenings yet.</p>
        )}
        <ErrorNotice error={runs.error} />
      </div>
    </>
  );
}
