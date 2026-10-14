import { useRef, useState } from "react";

import {
  downloadFile,
  useActivate,
  useFiles,
  usePreview,
  useUpload,
} from "../api/hooks";
import {
  ErrorNotice,
  formatBytes,
  formatWhen,
  Tag,
} from "../components/Layout";

/** Blacklist Owner only. The Admission Team has no endpoint here at all. */
export default function BlacklistFiles() {
  const files = useFiles("blacklist", true);
  const upload = useUpload("blacklist");
  const activate = useActivate();
  const input = useRef<HTMLInputElement | null>(null);
  const [previewing, setPreviewing] = useState<number | null>(null);
  const preview = usePreview("blacklist", previewing);

  return (
    <>
      <h1>Blacklist</h1>
      <p className="lede">
        The reference list. Exactly one version is active, and that is the one
        every scoring run uses &mdash; the Admission Team cannot choose a
        different one.
      </p>

      <div className="card">
        <div className="card-head">
          <h2>Versions</h2>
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
              {upload.isPending ? "Uploading..." : "Upload a version"}
            </button>
          </div>
        </div>

        {upload.isError && (
          <div className="card-body">
            <ErrorNotice error={upload.error} />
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
                <th>By</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(files.data ?? []).map((file) => (
                <tr key={file.file_id}>
                  <td>
                    {file.original_name}{" "}
                    {file.is_active && <Tag kind="match">active</Tag>}
                    <br />
                    <span className="mono faint">{file.sha256.slice(0, 16)}</span>
                  </td>
                  <td className="mono">{file.row_count ?? "--"}</td>
                  <td className="mono">{formatBytes(file.byte_size)}</td>
                  <td className="dim">{formatWhen(file.uploaded_at)}</td>
                  <td className="dim">{file.uploaded_by_email}</td>
                  <td>
                    <div className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                      {!file.is_active && (
                        <button
                          className="btn btn-sm"
                          onClick={() => activate.mutate(file.file_id)}
                          disabled={activate.isPending}
                        >
                          Make active
                        </button>
                      )}
                      <button
                        className="btn btn-sm"
                        onClick={() =>
                          setPreviewing(
                            previewing === file.file_id ? null : file.file_id,
                          )
                        }
                      >
                        {previewing === file.file_id ? "Hide" : "View"}
                      </button>
                      <button
                        className="btn btn-sm"
                        onClick={() =>
                          downloadFile(`/api/blacklist-files/${file.file_id}/download`)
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
          <p className="empty">
            No blacklist uploaded yet. Runs cannot start until one is active.
          </p>
        )}
        <ErrorNotice error={files.error} />
      </div>

      {previewing !== null && (
        <div className="card" style={{ marginTop: 16 }}>
          <div className="card-head">
            <h2>{preview.data?.original_name ?? "Preview"}</h2>
            {preview.data?.truncated && (
              <span className="faint" style={{ fontSize: 12.5 }}>
                first {preview.data.rows.length} of {preview.data.row_count} rows
                &mdash; download the file for the rest
              </span>
            )}
          </div>
          {preview.isLoading && <div className="card-body dim">Loading...</div>}
          <ErrorNotice error={preview.error} />
          {preview.data && (
            <div className="scroll-x">
              <table>
                <thead>
                  <tr>
                    {preview.data.columns.map((column) => (
                      <th key={column}>{column}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {preview.data.rows.map((row, index) => (
                    <tr key={index}>
                      {preview.data!.columns.map((column) => (
                        <td key={column} className="mono">
                          {row[column] === null || row[column] === undefined ? (
                            <span className="faint">--</span>
                          ) : (
                            String(row[column])
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </>
  );
}
