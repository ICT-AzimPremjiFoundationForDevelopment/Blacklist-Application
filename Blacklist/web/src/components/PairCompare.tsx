import { BUCKET_LABEL, LISTING_LABEL, LIST_TYPE_LABEL } from "../api/types";
import type { FieldCompare, ListingDetails, PairDetail } from "../api/types";
import { Tag } from "./Layout";
import PreviousVersion from "./PreviousVersion";

const FIELD_LABEL: Record<FieldCompare["field"], string> = {
  name: "Name",
  father: "Father",
  mother: "Mother",
  dob: "Date of birth",
  mobile: "Mobile",
};

/** Case and spacing do not matter: "Deepa KUMAR" and "deepa  kumar" are the same text. */
function sameText(a: string | null, b: string | null): boolean {
  const norm = (s: string) => s.trim().replace(/\s+/g, " ").toLowerCase();
  return Boolean(a && b) && norm(a!) === norm(b!);
}

/**
 * The two values agree exactly. Date of birth and mobile say so through the
 * engine's tier; the name fields have no tier, so their text is compared.
 */
function isExact(field: FieldCompare): boolean {
  if (field.tier !== null) return field.tier === "exact";
  return sameText(field.admission, field.blacklist);
}

function Value({ text }: { text: string | null }) {
  if (text === null || text === "") {
    return <span className="value missing">not provided</span>;
  }
  return <span className="value">{text}</span>;
}

/**
 * Who listed the student, when and why, from the classified file. The Black
 * or Grey list is not repeated here: the banner above the table says it.
 */
/** Short facts first, then the two free-text fields across the card, then the audit trail. */
const LISTING_ORDER: (keyof ListingDetails)[] = [
  "spoc_reference",
  "campus",
  "reason",
  "comments",
  "created_by",
  "created_date",
  "last_modified_by",
  "last_modified_date",
];

function ListingDetailsTable({ listing }: { listing: ListingDetails }) {
  const keys = LISTING_ORDER;
  const any = keys.some((key) => listing[key]);
  return (
    // Collapsed by default: the match itself is what the reviewer decides on.
    <details className="listing-details">
      <summary>
        <h3>Classified Student Listing Details</h3>
      </summary>
      {any ? (
        <dl>
          {keys.map((key) => (
            <div key={key} className={key === "reason" || key === "comments" ? "wide" : undefined}>
              <dt>{LISTING_LABEL[key]}</dt>
              <dd>
                <Value text={listing[key]} />
              </dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="faint" style={{ margin: 0, fontSize: 12.5 }}>
          The classified file has no listing details for this record.
        </p>
      )}
    </details>
  );
}

/**
 * The two records side by side, one field per row.
 *
 * Laid out the way the review workbook is -- admission value, blacklist
 * value, then that field's score -- so a reviewer comparing two cells is
 * looking at adjacent columns rather than scrolling between two blocks.
 * Fields run in weight order, which is the order the engine returns them.
 */
export default function PairCompare({ pair }: { pair: PairDetail }) {
  return (
    <div className="card">
      <div className="card-head">
        <div className="headline">
          <span className="dim">Overall matching score</span>
          <span className="total">{Number(pair.total.toFixed(1))}</span>
          <span className="dim">out of 100</span>
          <Tag kind={pair.bucket}>{BUCKET_LABEL[pair.bucket]}</Tag>
          <span className="dim">
            Matching information available: {Math.round(pair.coverage * 100)}%
          </span>
        </div>
      </div>

      <div className={`list-banner list-${pair.list_type}`} role="status">
        {LIST_TYPE_LABEL[pair.list_type]}
      </div>

      <div className="scroll-x">
        <table className="compare">
          <thead>
            <tr>
              <th>Field</th>
              <th>Applicant List</th>
              <th>
                Classified List{" "}
                <span className="faint" style={{ fontWeight: 400 }}>
                  ({pair.list_type === "grey" ? "Grey" : "Black"} list)
                </span>
              </th>
              <th className="score-head" style={{ textAlign: "right" }}>Score</th>
            </tr>
          </thead>
          <tbody>
            {pair.fields.map((field) => {
              const exact = isExact(field);
              return (
              <tr
                key={field.field}
                className={
                  [field.contradicts && "contradicts", exact && "exact"]
                    .filter(Boolean)
                    .join(" ") || undefined
                }
              >
                <td className="field-name">
                  {FIELD_LABEL[field.field]}
                  {exact ? (
                    <>
                      <br />
                      <span className="tag tag-exact">exact</span>
                    </>
                  ) : (
                    field.tier &&
                    field.tier !== "none" && (
                      <>
                        <br />
                        <span className="tag tag-flag">{field.tier}</span>
                      </>
                    )
                  )}
                </td>
                <td>
                  <Value text={field.admission} />
                </td>
                <td>
                  <Value text={field.blacklist} />
                </td>
                <td className="score" style={{ textAlign: "right" }}>
                  {field.score === null ? (
                    <span className="faint">--</span>
                  ) : (
                    <>
                      {field.score.toFixed(1)}
                      <span className="faint"> / {field.weight?.toFixed(1)}</span>
                    </>
                  )}
                </td>
              </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Every field's points are scaled down when little could be compared,
          so even an exact match can show less than its maximum. Say why. */}
      {pair.confidence !== null && pair.confidence !== undefined && pair.confidence < 1 && (
        <p className="score-note">
          All scores are reduced because only {Math.round(pair.coverage * 100)}% of the
          matching information is available.
        </p>
      )}

      {/* Older servers do not send it. */}
      {pair.listing && <ListingDetailsTable listing={pair.listing} />}

      <div className="card-body" style={{ borderTop: "1px solid var(--border)" }}>
        <div className="row" style={{ gap: 6 }}>
          {pair.contradictions.length > 0 && (
            <>
              <span className="dim" style={{ fontSize: 12.5 }}>
                Contradictions:
              </span>
              {pair.contradictions.map((c) => (
                <span key={c} className="tag tag-not_match">
                  {c}
                </span>
              ))}
            </>
          )}
          {pair.flags.map((flag) => (
            <span key={flag} className="tag tag-flag">
              {flag}
            </span>
          ))}
          {!pair.contradictions.length && !pair.flags.length && (
            <span className="faint" style={{ fontSize: 12.5 }}>
              No contradictions or flags.
            </span>
          )}
        </div>

        <p className="mono faint" style={{ margin: "10px 0 0", fontSize: 12 }}>
          applicant row {pair.admission_row}
          {pair.admission_key && ` (id ${pair.admission_key})`} · classified row{" "}
          {pair.blacklist_row}
          {pair.blacklist_key && ` (id ${pair.blacklist_key})`} · pair{" "}
          {pair.pair_key.slice(0, 12)}
        </p>
      </div>

      {pair.previous && <PreviousVersion previous={pair.previous} />}
    </div>
  );
}
