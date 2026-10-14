import { useRef } from "react";

import {
  downloadFile,
  useFiles,
  useJobs,
  useStartRun,
  useUpload,
} from "../api/hooks";
import type { Job } from "../api/types";
import {
  ErrorNotice,
  formatBytes,
  formatWhen,
  Meter,
  Tag,
} from "../components/Layout";

function JobRow({ job }: { job: Job }) {
  const label: Record<Job["state"], string> = {
    queued: "low",
    running: "medium",
    done: "match",
    failed: "not_match",
  };
  return (
    <tr>
      <td className="mono">{job.job_id}</td>
      <td>
        <Tag kind={label[job.state]}>{job.state}</Tag>
      </td>
      <td style={{ minWidth: 180 }}>
        {job.state === "running" || job.state === "queued" ? (
          <div className="row" style={{ gap: 8 }}>
            <Meter done={job.progress_done} total={job.progress_total} />
            <span className="mono faint">
              {job.progress_done}/{job.progress_total}
            </span>
          </div>
        ) : job.state === "failed" ? (
          <span className="dim">{job.error}</span>
        ) : (
          <span className="mono dim">run {job.run_id}</span>
        )}
      </td>
      <td className="dim">{formatWhen(job.created_at)}</td>
    </tr>
  );
}

/** Admission Team only, and only their own uploads. */
export default function AdmissionFiles() {
  const files = useFiles("admission", true);
  const upload = useUpload("admission");
  const startRun = useStartRun();
  const jobs = useJobs();
  const input = useRef<HTMLInputElement | null>(null);

  return (
    <>
      <h1>Admissions</h1>
      <p className="lede">
        Upload a batch and score it against the active blacklist. Scoring runs
        in the background &mdash; a large batch takes minutes, and you can
        leave the page.
      </p>

      <div className="card">
        <div className="card-head">
          <h2>Your uploads</h2>
          <div className="row">
            <input
              ref={input}
              type="file"
              accept=".xlsx,.xlsm"
              style={{ display: "none" }}
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) upload.mutate(file);
                event.target.value = "";
              }}
            />
            <button
              className="btn btn-primary"
              onClick={() => input.current?.click()}
              disabled={upload.isPending}
            >
              {upload.isPending ? "Uploading..." : "Upload admissions"}
            </button>
          </div>
        </div>

        {(upload.isError || startRun.isError) && (
          <div className="card-body">
            <ErrorNotice error={upload.error ?? startRun.error} />
          </div>
        )}

        <div className="scroll-x">
          <table>
            <thead>
              <tr>
                <th>File</th>
                <th>Rows</th>
                <th>Size</th>
                <th>Uploaded</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(files.data ?? []).map((file) => (
                <tr key={file.file_id}>
                  <td>
                    {file.original_name}
                    <br />
                    <span className="mono faint">{file.sha256.slice(0, 16)}</span>
                  </td>
                  <td className="mono">{file.row_count ?? "--"}</td>
                  <td className="mono">{formatBytes(file.byte_size)}</td>
                  <td className="dim">{formatWhen(file.uploaded_at)}</td>
                  <td>
                    <div className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                      <button
                        className="btn btn-sm btn-primary"
                        onClick={() => startRun.mutate(file.file_id)}
                        disabled={startRun.isPending}
                      >
                        Score against blacklist
                      </button>
                      <button
                        className="btn btn-sm"
                        onClick={() =>
                          downloadFile(`/api/admission-files/${file.file_id}/download`)
                        }
                      >
                        Download
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {files.data && !files.data.length && (
          <p className="empty">Nothing uploaded yet.</p>
        )}
        <ErrorNotice error={files.error} />
      </div>

      {!!jobs.data?.length && (
        <div className="card" style={{ marginTop: 16 }}>
          <div className="card-head">
            <h2>Scoring jobs</h2>
            <span className="faint" style={{ fontSize: 12.5 }}>
              progress is counted in admission records
            </span>
          </div>
          <div className="scroll-x">
            <table>
              <thead>
                <tr>
                  <th>Job</th>
                  <th>State</th>
                  <th>Progress</th>
                  <th>Started</th>
                </tr>
              </thead>
              <tbody>
                {jobs.data.map((job) => (
                  <JobRow key={job.job_id} job={job} />
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}
