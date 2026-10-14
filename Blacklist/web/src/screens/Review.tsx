import { useCallback, useEffect, useMemo, useState } from "react";

import {
  exportOutcomes,
  useQueueData,
  useRecordDecision,
  usePair,
  useRuns,
} from "../api/hooks";
import type { PairSummary, Verdict } from "../api/types";
import DecisionBar from "../components/DecisionBar";
import DownloadButton from "../components/DownloadButton";
import { ErrorNotice, Meter } from "../components/Layout";
import PairCompare from "../components/PairCompare";
import QueueRail from "../components/QueueRail";

/**
 * Where a reviewer was last left off.
 *
 * The server supplies `resume_position`, which is the first *outstanding*
 * pair -- correct for a queue worked front to back. But a reviewer who went
 * back to re-read pair 12 and then closed the tab expects pair 12, not pair
 * 43, so the last pair actually opened is remembered here too and wins.
 *
 * This is per-browser. Making it follow a reviewer between devices needs a
 * column on the server; see web/README.md.
 */
const positionKey = (runId: number | null) => `nm.review.pos.${runId ?? "all"}`;

function readPosition(runId: number | null): number | null {
  try {
    const raw = localStorage.getItem(positionKey(runId));
    const value = raw ? Number(raw) : NaN;
    return Number.isFinite(value) ? value : null;
  } catch {
    return null;
  }
}

function writePosition(runId: number | null, position: number) {
  try {
    localStorage.setItem(positionKey(runId), String(position));
  } catch {
    // Private browsing. Resume falls back to the server's position.
  }
}

const AUTO_ADVANCE_KEY = "nm.review.autoadvance";

/**
 * What happened to the last outcome recorded.
 *
 * Queue-level rather than attached to the open pair, because with
 * advance-on-record the reviewer is already on the next pair by the time the
 * save resolves. Naming the position is what makes it usable: a failure has
 * to say *which* outcome did not save, or the reviewer cannot go back to it.
 */
function SaveBanner({
  record,
  pairs,
}: {
  record: ReturnType<typeof useRecordDecision>;
  pairs: PairSummary[];
}) {
  const pairKey = record.variables?.pairKey;
  if (!pairKey) return null;
  const position = pairs.find((p) => p.pair_key === pairKey)?.queue_position;
  const where = position ? `position ${position}` : "that pair";

  if (record.isPending) {
    return <span className="save-state saving">Saving {where}...</span>;
  }
  if (record.isError) {
    return (
      <span className="save-state failed" role="alert">
        {where} not saved: {record.error.message}
        <button
          className="btn btn-sm"
          onClick={() => record.mutate(record.variables!)}
          style={{ marginLeft: 8 }}
        >
          Retry
        </button>
      </span>
    );
  }
  if (record.isSuccess) {
    return (
      <span className="save-state saved">
        Saved {where} &mdash; {record.variables?.verdict}
      </span>
    );
  }
  return null;
}

export default function Review() {
  const [runFilter, setRunFilter] = useState<number | null>(null);
  const [currentKey, setCurrentKey] = useState<string | null>(null);
  // Owned here rather than in DecisionBar so that a mouse click and a
  // keyboard shortcut record exactly the same thing.
  const [notes, setNotes] = useState("");
  const [autoAdvance, setAutoAdvance] = useState(() => {
    try {
      return localStorage.getItem(AUTO_ADVANCE_KEY) !== "0";
    } catch {
      return true;
    }
  });

  const runs = useRuns();
  const queue = useQueueData(runFilter, true);
  const pair = usePair(currentKey, runFilter);
  const record = useRecordDecision(runFilter);

  const pairs = useMemo(() => queue.data?.pairs ?? [], [queue.data]);

  // Land on the resume position once the queue arrives, and whenever the run
  // filter changes. Deliberately not dependent on `pairs` identity, so a
  // refetch after recording an outcome does not yank the reviewer back.
  useEffect(() => {
    if (!queue.data || !queue.data.pairs.length) return;
    const remembered = readPosition(runFilter);
    const target =
      queue.data.pairs.find((p) => p.queue_position === remembered) ??
      queue.data.pairs.find(
        (p) => p.queue_position === queue.data!.resume_position,
      ) ??
      queue.data.pairs[0]!;
    setCurrentKey(target.pair_key);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runFilter, queue.data?.run_id, queue.data?.pairs.length]);

  const open = useCallback(
    (next: PairSummary) => {
      setCurrentKey(next.pair_key);
      writePosition(runFilter, next.queue_position);
    },
    [runFilter],
  );

  const index = pairs.findIndex((p) => p.pair_key === currentKey);

  const step = useCallback(
    (delta: number) => {
      if (index < 0) return;
      const next = pairs[index + delta];
      if (next) open(next);
    },
    [index, pairs, open],
  );

  /** The next pair still outstanding, searching forward then wrapping. */
  const advance = useCallback(() => {
    if (index < 0) return;
    const after = pairs.slice(index + 1).find((p) => p.verdict === null);
    const target = after ?? pairs[index + 1];
    if (target) open(target);
  }, [index, pairs, open]);

  // Reset the notes box when the open pair changes, so a note typed against
  // one pair cannot follow the reviewer onto the next.
  useEffect(() => {
    setNotes(pair.data?.decision?.notes ?? "");
  }, [pair.data?.pair_key, pair.data?.decision?.notes]);

  const decide = useCallback(
    (verdict: Verdict) => {
      if (!currentKey) return;
      // Revising an outcome is not progress through the queue, so it does not
      // advance. A reviewer who went back to change pair 12 wants to see the
      // superseded outcome they just created, not be moved off it.
      const isRevision = pair.data?.decision != null;
      record.mutate(
        { pairKey: currentKey, verdict, notes },
        { onSuccess: () => autoAdvance && !isRevision && advance() },
      );
    },
    [currentKey, record, notes, autoAdvance, advance, pair.data?.decision],
  );

  // Keyboard review. Ignored while the reviewer is in the notes box.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "TEXTAREA" ||
          target.tagName === "INPUT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (event.metaKey || event.ctrlKey || event.altKey) return;

      switch (event.key.toLowerCase()) {
        case "m":
          decide("match");
          break;
        case "n":
          decide("not_match");
          break;
        case "u":
          decide("unsure");
          break;
        case "j":
        case "arrowdown":
          event.preventDefault();
          step(1);
          break;
        case "k":
        case "arrowup":
          event.preventDefault();
          step(-1);
          break;
        default:
          return;
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [decide, step]);

  const total = queue.data?.total ?? 0;
  const decided = queue.data?.decided ?? 0;

  if (queue.isLoading) {
    return <p className="dim">Loading the queue...</p>;
  }
  if (queue.isError) {
    return <ErrorNotice error={queue.error} />;
  }

  return (
    <>
      <div className="row" style={{ marginBottom: 14 }}>
        <div>
          <h1>Review queue</h1>
          <p className="lede" style={{ marginBottom: 0 }}>
            Outcomes are recorded as you make them. There is no save step.
          </p>
        </div>
        <div className="spacer" />

        <label className="row" style={{ gap: 6, fontSize: 12.5 }}>
          <span className="dim">Run</span>
          <select
            value={runFilter ?? ""}
            onChange={(event) =>
              setRunFilter(event.target.value ? Number(event.target.value) : null)
            }
          >
            <option value="">All runs</option>
            {(runs.data ?? []).map((run) => (
              <option key={run.run_id} value={run.run_id}>
                Run {run.run_id}
              </option>
            ))}
          </select>
        </label>

        <div className="row" style={{ gap: 6, marginLeft: 14 }}>
          <span className="dim" style={{ fontSize: 12.5 }}>
            Download
          </span>
          <DownloadButton
            title={`Every reviewed pair${runFilter === null ? " across all runs" : ` in run ${runFilter}`}, with verdict, reviewer and timestamp`}
            disabled={!decided}
            onDownload={() => exportOutcomes("reviewed", runFilter)}
          >
            Reviewed
          </DownloadButton>
          <DownloadButton
            title={`Only the pairs confirmed as the same person${runFilter === null ? ", across all runs" : ` in run ${runFilter}`}`}
            disabled={!decided}
            onDownload={() => exportOutcomes("confirmed", runFilter)}
          >
            Confirmed
          </DownloadButton>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <div className="row" style={{ gap: 12 }}>
            <strong>
              Reviewed {decided} of {total}
            </strong>
            <Meter done={decided} total={total} />
            <span className="faint" style={{ fontSize: 12.5 }}>
              flagged pairs only &mdash; admissions with no candidate are not
              counted
            </span>
          </div>
          <div className="row" style={{ gap: 14 }}>
            <SaveBanner record={record} pairs={pairs} />
            <span className="faint mono" style={{ fontSize: 12 }}>
              m match &middot; n not a match &middot; u unsure &middot; j/k move
            </span>
          </div>
        </div>
      </div>

      <div className="review">
        <aside className="card rail">
          <div className="card-head" style={{ paddingBottom: 8 }}>
            <h2>Queue</h2>
            <span className="faint" style={{ fontSize: 12 }}>
              fixed order
            </span>
          </div>
          <div
            className="row"
            style={{
              gap: 10,
              padding: "0 14px 10px",
              fontSize: 11.5,
              borderBottom: "1px solid var(--border)",
            }}
          >
            <span className="b-strong">
              <span className="bucket-mark" style={{ padding: "0 3px" }}>
                S
              </span>{" "}
              <span className="dim">strong</span>
            </span>
            <span className="b-medium">
              <span className="bucket-mark" style={{ padding: "0 3px" }}>
                M
              </span>{" "}
              <span className="dim">medium</span>
            </span>
            <span className="b-low">
              <span className="bucket-mark" style={{ padding: "0 3px" }}>
                L
              </span>{" "}
              <span className="dim">low</span>
            </span>
          </div>
          <QueueRail pairs={pairs} currentKey={currentKey} onPick={open} />
        </aside>

        <section>
          {pair.isLoading && <p className="dim">Loading pair...</p>}
          {pair.isError && <ErrorNotice error={pair.error} />}
          {pair.data && (
            <>
              <PairCompare pair={pair.data} />
              <DecisionBar
                pair={pair.data}
                record={record}
                notes={notes}
                onNotesChange={setNotes}
                onDecide={decide}
                autoAdvance={autoAdvance}
                onAutoAdvanceChange={(value) => {
                  setAutoAdvance(value);
                  try {
                    localStorage.setItem(AUTO_ADVANCE_KEY, value ? "1" : "0");
                  } catch {
                    // Preference simply will not persist.
                  }
                }}
              />
            </>
          )}
          {!pairs.length && (
            <div className="card">
              <p className="empty">
                Nothing flagged in this run. Nothing to review.
              </p>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
