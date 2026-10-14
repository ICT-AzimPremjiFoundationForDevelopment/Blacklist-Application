import { useEffect, useRef } from "react";

import type { Bucket, PairSummary, Verdict } from "../api/types";

/** Bucket, shown as a letter as well as a colour. */
const BUCKET_LETTER: Record<Bucket, string> = {
  strong: "S",
  medium: "M",
  low: "L",
};

/**
 * Verdict, shown as a glyph as well as a colour.
 *
 * The palette reuses the same red for `strong` and `not_match`, and the same
 * amber for `medium` and `unsure`, so hue alone cannot carry both signals in
 * one row -- the shape is what distinguishes them.
 */
const VERDICT_GLYPH: Record<Verdict, string> = {
  match: "✓", // check
  not_match: "✗", // ballot x
  unsure: "?",
};

const VERDICT_LABEL: Record<Verdict, string> = {
  match: "match",
  not_match: "not a match",
  unsure: "unsure",
};

/**
 * The queue, in its fixed order.
 *
 * Positions are server-assigned and never renumbered, so this list renders
 * them verbatim rather than using the array index -- a gap in the numbers is
 * information (a filtered run), not a bug to paper over.
 */
export default function QueueRail({
  pairs,
  currentKey,
  onPick,
}: {
  pairs: PairSummary[];
  currentKey: string | null;
  onPick: (pair: PairSummary) => void;
}) {
  const currentRef = useRef<HTMLButtonElement | null>(null);

  // Keep the open pair visible when it changes by keyboard rather than click.
  useEffect(() => {
    currentRef.current?.scrollIntoView({ block: "nearest" });
  }, [currentKey]);

  return (
    <div className="rail-list">
      {pairs.map((pair) => {
        const isCurrent = pair.pair_key === currentKey;
        return (
          <button
            key={pair.pair_key}
            ref={isCurrent ? currentRef : null}
            type="button"
            className={[
              "rail-item",
              `b-${pair.bucket}`,
              isCurrent ? "current" : "",
              pair.verdict ? "done" : "",
            ]
              .filter(Boolean)
              .join(" ")}
            onClick={() => onPick(pair)}
            aria-current={isCurrent ? "true" : undefined}
            title={
              `${pair.admission_name} vs ${pair.blacklist_name} — ` +
              `${pair.bucket}, ${pair.total.toFixed(1)}` +
              (pair.verdict ? ` — ${VERDICT_LABEL[pair.verdict]}` : "")
            }
          >
            <span className="pos">{pair.queue_position}</span>
            <span className="bucket-mark" aria-label={pair.bucket}>
              {BUCKET_LETTER[pair.bucket]}
            </span>
            <span className="who">
              <span className="who-name">{pair.admission_name}</span>
              <br />
              <span className="faint" style={{ fontSize: 11.5 }}>
                {pair.blacklist_name}
              </span>
            </span>
            <span
              className={`verdict-mark${pair.verdict ? ` v-${pair.verdict}` : ""}`}
              aria-label={
                pair.verdict ? VERDICT_LABEL[pair.verdict] : "not yet reviewed"
              }
            >
              {pair.verdict ? VERDICT_GLYPH[pair.verdict] : "·"}
            </span>
          </button>
        );
      })}
      {!pairs.length && <p className="empty">No flagged pairs.</p>}
    </div>
  );
}
