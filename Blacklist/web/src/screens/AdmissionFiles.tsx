import { useRef, useState } from "react";

import {
  useDeleteFile,
  useFiles,
  useJobs,
  useStartRun,
  useUpload,
} from "../api/hooks";
import type { Job } from "../api/types";
import {
  DeleteButton,
  ErrorNotice,
  formatBytes,
  formatWhen,
  Meter,
  Tag,
} from "../components/Layout";

function JobRow({ job, fileName }: { job: Job; fileName: string | undefined }) {
  const label: Record<Job["state"], string> = {
    queued: "low",
    running: "medium",
    done: "match",
    failed: "not_match",
  };
  return (
    <tr>
      <td className="mono">{job.job_id}</td>
      <td>{fileName ?? <span className="faint">file {job.admission_file_id}</span>}</td>
      <td>
        <Tag kind={label[job.state]}>{job.state}</Tag>
      </td>
      <td style={{ minWidth: 180 }}>
        {job.state === "queued" && job.progress_done === 0 ? (
          // Scoring is done by a separate worker process. A job that never
          // leaves this state means that process is not running.
          <span className="dim">waiting for the scoring worker to pick this up</span>
        ) : job.state === "running" || job.state === "queued" ? (
          <div className="row" style={{ gap: 8 }}>
            <Meter done={job.progress_done} total={job.progress_total} />
            <span className="mono faint">
              {job.progress_done}/{job.progress_total}
            </span>
          </div>
        ) : job.state === "failed" ? (
          <span className="dim">{job.error}</span>
        ) : (
          <span className="dim">scored &mdash; ready in Review Matches</span>
        )}
      </td>
      <td className="dim">{formatWhen(job.created_at)}</td>
    </tr>
  );
}

/**
 * Admission Team only. There is one applicant file for the whole team: an
 * upload replaces it, so choosing a file while one is already there asks first.
 */
export default function AdmissionFiles() {
  const files = useFiles("admission", true);
  const upload = useUpload("admission");
  const startRun = useStartRun();
  const remove = useDeleteFile("admission");
  const jobs = useJobs();
  const input = useRef<HTMLInputElement | null>(null);
  /** The file whose scoring was just asked for, until the request settles. */
  const [starting, setStarting] = useState<number | null>(null);
  const [started, setStarted] = useState<string | null>(null);
  const scoring = new Set(
    (jobs.data ?? [])
      .filter((j) => j.state === "queued" || j.state === "running")
      .map((j) => j.admission_file_id),
  );
  const fileName = (id: number) => files.data?.find((f) => f.file_id === id)?.original_name;
  const current = files.data?.[0] ?? null;
  const [replacing, setReplacing] = useState<File | null>(null);
  /** The server refuses a new file while one is being scored. */
  const busy = scoring.size > 0;
  const send = (file: File) => {
    setStarted(null);
    upload.mutate(file);
  };

  const score = (fileId: number) => {
    setStarting(fileId);
    setStarted(null);
    startRun.mutate(fileId, {
      onSuccess: () => setStarted(fileName(fileId) ?? "the file"),
      onSettled: () => setStarting(null),
    });
  };

  return (
    <>
      <h1>Applicant list</h1>
      <p className="lede">
        Upload the applicant file and score it against the classified list. There
        is one file for the whole team: a new upload replaces it. When it is
        scored, only new applicants and those whose details changed are scored
        again; everyone else keeps their review. Scoring runs in the background,
        and you can leave the page.
      </p>

      <div className="card">
        <div className="card-head">
          <h2>Applicant file</h2>
          <div className="row">
            <input
              ref={input}
              type="file"
              accept=".xlsx,.xlsm"
              style={{ display: "none" }}
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) current ? setReplacing(file) : send(file);
                event.target.value = "";
              }}
            />
            <button
              className="btn btn-primary"
              onClick={() => input.current?.click()}
              disabled={upload.isPending || replacing !== null || busy}
              title={busy ? "Wait for the current scoring job to finish" : undefined}
            >
              {upload.isPending ? "Uploading..." : "Upload Applicant File"}
            </button>
          </div>
        </div>

        {replacing && current && (
          <div className="card-body replace-confirm">
            <span>
              Replace <strong>{current.original_name}</strong> with{" "}
              <strong>{replacing.name}</strong>? Once the new file is scored, Review
              Matches shows only the applicants in it. Reviews of applicants whose
              details are unchanged are kept; applicants left out of the new file
              are removed from Review Matches.
            </span>
            <span className="row" style={{ gap: 6 }}>
              <button
                className="btn btn-sm btn-primary"
                onClick={() => {
                  send(replacing);
                  setReplacing(null);
                }}
              >
                Replace
              </button>
              <button className="btn btn-sm" onClick={() => setReplacing(null)}>
                Cancel
              </button>
            </span>
          </div>
        )}

        {started && !startRun.isError && (
          <div className="card-body">
            <p className="notice" role="status">
              Scoring started for <strong>{started}</strong>. Progress is shown under
              Scoring jobs below; the matches appear in Review Matches when it finishes.
            </p>
          </div>
        )}

        {(upload.isError || startRun.isError || remove.isError) && (
          <div className="card-body">
            <ErrorNotice error={upload.error ?? startRun.error ?? remove.error} />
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
                  <td className="dim">
                    {formatWhen(file.uploaded_at)}
                    <br />
                    <span className="faint">{file.uploaded_by_email}</span>
                  </td>
                  <td>
                    <div className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                      <button
                        className="btn btn-sm btn-primary"
                        onClick={() => score(file.file_id)}
                        disabled={starting !== null || scoring.has(file.file_id)}
                      >
                        {starting === file.file_id
                          ? "Starting..."
                          : scoring.has(file.file_id)
                            ? "Scoring..."
                            : "Score against classified list"}
                      </button>
                      <DeleteButton
                        onDelete={() => remove.mutate(file.file_id)}
                        disabled={remove.isPending}
                      />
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
              progress is counted in applicant records
            </span>
          </div>
          <div className="scroll-x">
            <table>
              <thead>
                <tr>
                  <th>Job</th>
                  <th>File</th>
                  <th>State</th>
                  <th>Progress</th>
                  <th>Started</th>
                </tr>
              </thead>
              <tbody>
                {jobs.data.map((job) => (
                  <JobRow key={job.job_id} job={job} fileName={fileName(job.admission_file_id)} />
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}
