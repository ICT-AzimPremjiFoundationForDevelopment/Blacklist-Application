import { useRef, useState } from "react";

import {
  useDeleteFile,
  useFiles,
  usePreview,
  useUpload,
} from "../api/hooks";
import {
  DeleteButton,
  ErrorNotice,
  formatBytes,
  formatWhen,
  Tag,
} from "../components/Layout";
import DateCheckNotice from "../components/DateCheckNotice";

/**
 * Blacklist Owner only. The Admission Team has no endpoint here at all.
 *
 * There is one classified file. An upload replaces it and is active at once,
 * so choosing a file while one is already there asks first.
 */
export default function BlacklistFiles() {
  const files = useFiles("blacklist", true);
  const upload = useUpload("blacklist");
  const remove = useDeleteFile("blacklist");
  const input = useRef<HTMLInputElement | null>(null);
  const [previewing, setPreviewing] = useState<number | null>(null);
  const preview = usePreview("blacklist", previewing);
  const current = files.data?.[0] ?? null;
  const [replacing, setReplacing] = useState<File | null>(null);

  const send = (file: File) =>
    upload.mutate(file, { onSuccess: () => setPreviewing(null) });

  return (
    <>
      <h1>Classified list</h1>

      <div className="card">
        <div className="card-head">
          <h2>Classified file</h2>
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
              disabled={upload.isPending || replacing !== null}
            >
              {upload.isPending ? "Uploading..." : "Upload Classified File"}
            </button>
          </div>
        </div>

        {replacing && current && (
          <div className="card-body replace-confirm">
            <span>
              Replace <strong>{current.original_name}</strong> with{" "}
              <strong>{replacing.name}</strong>? All screening from now on will
              use the new file. The Admission Team will be told that the list has
              changed.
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

        {(upload.isError || remove.isError) && (
          <div className="card-body">
            <ErrorNotice error={upload.error ?? remove.error} />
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
                      <DeleteButton
                        // It is the only file, so deleting it leaves none.
                        prompt="Delete the classified file? Screening cannot start until a new one is uploaded."
                        onDelete={() =>
                          remove.mutate(file.file_id, {
                            onSuccess: () =>
                              previewing === file.file_id && setPreviewing(null),
                          })
                        }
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
          <p className="empty">
            No classified file uploaded yet. Screening cannot start until one is uploaded.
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
                shown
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
