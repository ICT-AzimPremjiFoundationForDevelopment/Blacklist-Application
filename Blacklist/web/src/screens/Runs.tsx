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
        Every completed scoring run. Pairs from later runs are appended to
        Review Matches rather than mixed into earlier ones, so the order a
        reviewer sees never shifts under them.
      </p>
      <p className="lede" style={{ marginTop: -10 }}>
        Three different downloads: <strong>Pending</strong> is the worklist of
        pairs still awaiting an outcome, <strong>Reviewed</strong> is every
        pair that has one, and <strong>Confirmed</strong> is only those called
        the same person.
      </p>

      <div className="card">
        <div className="card-head">
          <h2>Completed</h2>
          <div className="row" style={{ gap: 6 }}>
            <span className="dim" style={{ fontSize: 12.5 }}>
              All runs:
            </span>
            <DownloadButton
              title="Every reviewed pair across all runs, each pair once"
              disabled={!anyDecided}
              onDownload={() => exportOutcomes("reviewed", null)}
            >
              Reviewed
            </DownloadButton>
            <DownloadButton
              title="Every pair confirmed as the same person, across all runs"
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
                      <span title="The rest were unchanged since an earlier run">
                        {" "}({run.scored_count} scored)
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
                        title="The pairs still awaiting an outcome"
                        onDownload={() => exportRun(run.run_id, "pending")}
                      >
                        Pending
                      </DownloadButton>
                      <DownloadButton
                        title="Every reviewed pair, with verdict, reviewer and timestamp"
                        disabled={!run.decided}
                        onDownload={() => exportRun(run.run_id, "reviewed")}
                      >
                        Reviewed
                      </DownloadButton>
                      <DownloadButton
                        title="Only the pairs confirmed as the same person"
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
          <p className="empty">No runs yet.</p>
        )}
        <ErrorNotice error={runs.error} />
      </div>
    </>
  );
}
