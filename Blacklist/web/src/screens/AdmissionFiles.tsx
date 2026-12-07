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
  formatCount,
  formatWhen,
  Meter,
  Tag,
} from "../components/Layout";
import DateCheckNotice from "../components/DateCheckNotice";

const STATE_LABEL: Record<Job["state"], string> = {
  queued: "Waiting",
  running: "In progress",
  done: "Done",
  failed: "Failed",
};

function JobRow({
  job,
  fileName,
  replaced = false,
}: {
  job: Job;
  fileName: string | undefined;
  /** A finished job whose results a later run has taken over. */
  replaced?: boolean;
}) {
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
        <Tag kind={label[job.state]}>{STATE_LABEL[job.state]}</Tag>
      </td>
      <td style={{ minWidth: 180 }}>
        {job.state === "queued" && job.progress_done === 0 ? (
          // Scoring is done by a separate worker process. A job that never
          // leaves this state means that process is not running.
          <span className="dim">Waiting to start</span>
        ) : job.state === "running" || job.state === "queued" ? (
          <div className="row" style={{ gap: 8 }}>
            <Meter done={job.progress_done} total={job.progress_total} />
            <span className="mono faint">
              {formatCount(job.progress_done)} of {formatCount(job.progress_total)} screened
            </span>
          </div>
        ) : job.state === "failed" ? (
          <span className="dim">{job.error}</span>
        ) : replaced ? (
          <span className="faint">Older result. A later screening is in use.</span>
        ) : (
          <span className="dim">Done. Matches are ready in Review Matches.</span>
        )}
      </td>
      <td className="dim">{formatWhen(job.created_at)}</td>
      <td className="dim">{job.created_by_name ?? "--"}</td>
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
  const [showEarlier, setShowEarlier] = useState(false);
  // Newest first. The latest finished job is the one whose results Review
  // Matches shows; anything after it (still open, or failed since) stays in
  // view, and everything before it folds away -- except an open job, which
  // is always shown.
  const allJobs = jobs.data ?? [];
  const latestDone = allJobs.findIndex((j) => j.state === "done");
  const isOpen = (j: Job) => j.state === "queued" || j.state === "running";
  const currentJobs =
    latestDone < 0 ? allJobs : allJobs.filter((j, i) => i <= latestDone || isOpen(j));
  const earlierJobs =
    latestDone < 0 ? [] : allJobs.filter((j, i) => i > latestDone && !isOpen(j));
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
      <h1>Upload applicant list</h1>
      <p className="lede">
        Upload the applicant list, then screen it against the classified list.
        The whole team shares one applicant list. Each upload updates it.
        Screening covers only new applicants and applicants whose details have
        changed. Decisions already made for everyone else are kept. Screening
        runs in the background, so you can leave this page.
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
              title={busy ? "Wait for the current screening to finish" : undefined}
            >
              {upload.isPending ? "Uploading..." : "Upload Applicant File"}
            </button>
          </div>
        </div>

        {replacing && current && (
          <div className="card-body replace-confirm">
            <span>
              Update the applicant list with <strong>{replacing.name}</strong>? The
              list will be revised to match this file. Decisions already made are
              kept for applicants whose details have not changed, as long as the
              classified list has not changed since. New applicants and applicants
              with changed details will need screening and review. Applicants not in
              this file are hidden from Review Matches. Their decisions stay on
              record and come back if they are added again.
            </span>
            <span className="row" style={{ gap: 6 }}>
              <button
                className="btn btn-sm btn-primary"
                onClick={() => {
                  send(replacing);
                  setReplacing(null);
                }}
              >
                Update list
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
              Screening started for <strong>{started}</strong>. Follow progress under
              Screening history below. Matches will appear in Review Matches when it
              is done.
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
                            ? "Screening..."
                            : "Initiate screening"}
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

        {current && <DateCheckNotice check={current.date_check} />}

        {files.data && !files.data.length && (
          <p className="empty">Nothing uploaded yet.</p>
        )}
        <ErrorNotice error={files.error} />
      </div>

      {allJobs.length > 0 && (
        <div className="card" style={{ marginTop: 16 }}>
          <div className="card-head">
            <h2>Screening history</h2>
            <span className="faint" style={{ fontSize: 12.5 }}>
              Progress is counted in applicants
            </span>
          </div>
          <div className="scroll-x">
            <table>
              <thead>
                <tr>
                  <th>No.</th>
                  <th>File</th>
                  <th>Status</th>
                  <th>Progress</th>
                  <th>Started</th>
                  <th>Run by</th>
                </tr>
              </thead>
              <tbody>
                {currentJobs.map((job) => (
                  <JobRow key={job.job_id} job={job} fileName={fileName(job.admission_file_id)} />
                ))}
                {showEarlier &&
                  earlierJobs.map((job) => (
                    <JobRow
                      key={job.job_id}
                      job={job}
                      fileName={fileName(job.admission_file_id)}
                      replaced={job.state === "done"}
                    />
                  ))}
              </tbody>
            </table>
          </div>
          {earlierJobs.length > 0 && (
            <div className="card-body">
              <button
                type="button"
                className="btn btn-sm"
                aria-expanded={showEarlier}
                onClick={() => setShowEarlier((v) => !v)}
              >
                {showEarlier ? "Hide earlier screenings" : `Show earlier screenings this review round (${earlierJobs.length})`}
              </button>
            </div>
          )}
        </div>
      )}
    </>
  );
}
