import { LIST_TYPE_LABEL, VERDICT_LABEL } from "../api/types";
import type { FieldCompare, PreviousVersion as Previous, PriorOutcome } from "../api/types";
import { formatWhen } from "./Layout";

const FIELD_LABEL: Record<FieldCompare["field"], string> = {
  name: "Name",
  father: "Father",
  mother: "Mother",
  dob: "Date of birth",
  mobile: "Mobile",
};

// As in DecisionBar: a Pass (not_match) is coloured as good news, a Fail
// (match) as bad.
const VERDICT_TAG: Record<PriorOutcome["verdict"], string> = {
  not_match: "tag-match",
  match: "tag-not_match",
  policy: "tag-policy",
  unsure: "tag-unsure",
};

function Outcome({ entry, withName }: { entry: PriorOutcome; withName: boolean }) {
  return (
    <li>
      <span className={`tag ${VERDICT_TAG[entry.verdict]}`}>{VERDICT_LABEL[entry.verdict]}</span>
      {withName && (
        <span>
          against {entry.blacklist_name}{" "}
          <span className="faint">({LIST_TYPE_LABEL[entry.list_type]})</span>
        </span>
      )}
      <span className="faint">{entry.reviewer || "Unknown reviewer"}</span>
      <span className="faint mono">{formatWhen(entry.decided_at)}</span>
      {entry.notes && <span className="dim">&ldquo;{entry.notes}&rdquo;</span>}
    </li>
  );
}

/**
 * What an earlier version of this applicant was judged to be, and what has
 * changed since. Shown as context only: the outcome for the data in front of
 * the reviewer is still theirs to give.
 */
export default function PreviousVersion({ previous }: { previous: Previous }) {
  return (
    <div className="card-body history" style={{ marginTop: 0 }}>
      <span className="label-caps">
        Previous version &mdash; admission ID {previous.admission_key}, run{" "}
        {previous.previous_run_id}
      </span>

      {previous.changes.length > 0 ? (
        <ol>
          {previous.changes.map((change) => (
            <li key={change.field}>
              <span>{FIELD_LABEL[change.field]}</span>
              <span className="faint">{change.before ?? "not provided"}</span>
              <span className="faint">&rarr;</span>
              <span>{change.after ?? "not provided"}</span>
            </li>
          ))}
        </ol>
      ) : (
        <p className="faint" style={{ margin: "6px 0 0", fontSize: 12.5 }}>
          Only spacing or formatting changed.
        </p>
      )}

      {previous.same_entry.length > 0 && (
        <>
          <span className="label-caps" style={{ marginTop: 10 }}>
            Earlier outcome against this classified record
          </span>
          <ol>
            {previous.same_entry.map((entry) => (
              <Outcome key={entry.run_id + entry.decided_at} entry={entry} withName={false} />
            ))}
          </ol>
        </>
      )}

      {previous.elsewhere.length > 0 && (
        <>
          <span className="label-caps" style={{ marginTop: 10 }}>
            Earlier outcomes against records this version no longer matches
          </span>
          <ol>
            {previous.elsewhere.map((entry) => (
              <Outcome key={entry.run_id + entry.decided_at + entry.blacklist_name} entry={entry} withName />
            ))}
          </ol>
        </>
      )}

      {previous.same_entry.length === 0 && previous.elsewhere.length === 0 && (
        <p className="faint" style={{ margin: "6px 0 0", fontSize: 12.5 }}>
          No outcome was recorded for the earlier version.
        </p>
      )}
    </div>
  );
}
