import { LIST_TYPE_NAME, VERDICT_LABEL } from "../api/types";
import type { ClassifiedChange, ClassifiedLost, Decision, FieldChange } from "../api/types";
import { formatWhen } from "./Layout";

const FIELD_LABEL: Record<FieldChange["field"], string> = {
  name: "Name",
  father: "Father",
  mother: "Mother",
  dob: "Date of birth",
  mobile: "Mobile",
};

function Changes({ fields }: { fields: FieldChange[] }) {
  if (!fields.length) return null;
  return (
    <ol className="classified-fields">
      {fields.map((change) => (
        <li key={change.field}>
          <span>{FIELD_LABEL[change.field]}</span>
          <span className="faint">{change.before ?? "not provided"}</span>
          <span className="faint" aria-hidden="true">
            &rarr;
          </span>
          <span>{change.after ?? "not provided"}</span>
        </li>
      ))}
    </ol>
  );
}

function Earlier({ decision }: { decision: Decision }) {
  return (
    <p className="classified-earlier">
      Earlier decision: <strong>{VERDICT_LABEL[decision.verdict]}</strong> by{" "}
      {decision.reviewer || decision.reviewer_email || "Unknown reviewer"} on{" "}
      {formatWhen(decision.decided_at)}
      {decision.notes && <> &mdash; &ldquo;{decision.notes}&rdquo;</>}
    </p>
  );
}

/**
 * Shown on a match whose classified entry changed after a decision was made
 * against the earlier version of it. Amber until someone decides the match
 * again; after that it stays as a quiet record of what changed.
 */
export function ClassifiedChangePanel({ change }: { change: ClassifiedChange }) {
  const moved = change.list_type_before !== change.list_type_after;
  const carried = change.kind === "list";
  return (
    <div
      className={`classified-alert${change.needs_recheck ? "" : " resolved"}`}
      role={change.needs_recheck ? "alert" : "note"}
    >
      <strong className="classified-alert-title">
        {change.needs_recheck
          ? "The classified entry changed after this match was decided. Check it again."
          : "The classified entry changed after an earlier decision. This match has been decided again since."}
      </strong>
      {moved && (
        <p>
          Moved from the <strong>{LIST_TYPE_NAME[change.list_type_before]}</strong> to the{" "}
          <strong>{LIST_TYPE_NAME[change.list_type_after]}</strong>.
        </p>
      )}
      <Changes fields={change.fields} />
      <Earlier decision={change.earlier} />
      {change.needs_recheck && (
        <p className="classified-next">
          {carried
            ? "The earlier decision is still recorded. Record a decision again to confirm or change it."
            : "This match has no decision yet. Record a new decision."}
          {moved &&
            change.list_type_after === "black" &&
            change.earlier.verdict === "policy" &&
            " Proceed as per policy is not available on the Blacklist: choose Pass or Fail."}
        </p>
      )}
    </div>
  );
}

/**
 * Earlier decisions for this applicant whose classified entry was removed,
 * or changed so that it no longer matches. There is nothing left to decide,
 * but a Fail that disappeared should not go unnoticed.
 */
export function ClassifiedLostPanel({ items }: { items: ClassifiedLost[] }) {
  if (!items.length) return null;
  return (
    <div className="classified-alert" role="alert">
      <strong className="classified-alert-title">
        {items.length === 1
          ? "An earlier match is no longer shown because its classified entry changed."
          : `${items.length} earlier matches are no longer shown because their classified entries changed.`}
      </strong>
      {items.map((item) => (
        <div key={item.blacklist_key} className="classified-lost">
          <p>
            <strong>{item.blacklist_name || `Entry ${item.blacklist_key}`}</strong>{" "}
            <span className="faint">
              ({LIST_TYPE_NAME[item.list_type]}, classified ID {item.blacklist_key})
            </span>{" "}
            {item.reason === "removed"
              ? "was removed from the classified list."
              : "changed and no longer matches this applicant."}
          </p>
          {item.list_type_after && item.list_type_after !== item.list_type && (
            <p>
              Moved from the <strong>{LIST_TYPE_NAME[item.list_type]}</strong> to the{" "}
              <strong>{LIST_TYPE_NAME[item.list_type_after]}</strong>.
            </p>
          )}
          <Changes fields={item.fields} />
          <Earlier decision={item.earlier} />
        </div>
      ))}
    </div>
  );
}
