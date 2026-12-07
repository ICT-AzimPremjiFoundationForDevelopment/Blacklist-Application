import type { DateCheck } from "../api/types";
import { formatCount } from "./Layout";

const PROBLEM_LABEL: Record<DateCheck["problems"][number]["kind"], string> = {
  unreadable: "not in dd-mm-yyyy format",
  future: "in the future",
  too_early: "before 1900",
};

function rowList(rows: number[], count: number): string {
  const listed = rows.join(", ");
  const more = count - rows.length;
  return `${rows.length === 1 ? "row" : "rows"} ${listed}${
    more > 0 ? ` and ${formatCount(more)} more` : ""
  }`;
}

/**
 * The date-of-birth check from the upload, for the current file. Warns; never
 * blocks -- the file was accepted, and a bad date costs only that row its
 * date evidence in matching.
 */
export default function DateCheckNotice({ check }: { check: DateCheck | null }) {
  if (!check) return null;

  if (check.column === null) {
    return (
      <div className="card-body">
        <p className="notice notice-warn" role="status">
          No date of birth column was found in this file, so screening will match
          without dates of birth. If the file has one, give it a heading such as
          "Date of Birth" or "DOB" and upload it again.
        </p>
      </div>
    );
  }

  if (!check.problems.length) {
    return (
      <div className="card-body">
        <p className="faint date-check-ok">
          Dates of birth: {formatCount(check.checked)} checked, all readable
          {check.blank > 0 && <>, {formatCount(check.blank)} blank</>}.
        </p>
      </div>
    );
  }

  const unreadable = check.problems.some((p) => p.kind === "unreadable");
  return (
    <div className="card-body">
      <div className="notice notice-warn" role="status">
        <strong>Some dates of birth need checking.</strong> The file was accepted.
        <ul>
          {check.problems.map((problem) => (
            <li key={problem.kind}>
              {formatCount(problem.count)} {PROBLEM_LABEL[problem.kind]}:{" "}
              <span className="mono">{rowList(problem.rows, problem.count)}</span>
            </li>
          ))}
        </ul>
        {unreadable && (
          <p>
            Rows with an unreadable date are screened without a date of birth,
            so their matches are weaker.
          </p>
        )}
        <p>
          Correct these cells (dd-mm-yyyy, for example 05-03-1990) and upload the
          file again.
        </p>
      </div>
    </div>
  );
}
