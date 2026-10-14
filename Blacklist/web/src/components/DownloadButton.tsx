import { useState } from "react";

/**
 * A button that runs a download and says when it fails.
 *
 * Downloads are fetched rather than linked, because the session cookie has to
 * travel with them -- so a failure would otherwise be a click that silently
 * does nothing.
 */
export default function DownloadButton({
  onDownload,
  title,
  disabled,
  children,
}: {
  onDownload: () => Promise<void>;
  title?: string;
  disabled?: boolean;
  children: React.ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      await onDownload();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <span style={{ display: "inline-flex", flexDirection: "column", gap: 4 }}>
      <button
        className="btn btn-sm"
        title={error ? `Download failed: ${error}` : title}
        disabled={disabled || busy}
        onClick={run}
      >
        {busy ? "Preparing..." : children}
      </button>
      {error && (
        <span className="notice-error" role="alert" style={{ fontSize: 11.5 }}>
          Failed: {error}
        </span>
      )}
    </span>
  );
}
