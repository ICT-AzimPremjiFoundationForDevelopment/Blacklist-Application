import { NavLink, Outlet } from "react-router-dom";

import { USE_MOCK } from "../api/client";
import { resetMock, seedMockProgress } from "../api/mock";
import { useSelectRole, useSession, useSignOut } from "../api/hooks";
import type { Role } from "../api/types";

/** Small helpers shared across screens. */
export function Tag({ kind, children }: { kind: string; children: React.ReactNode }) {
  return <span className={`tag tag-${kind}`}>{children}</span>;
}

export function Meter({ done, total }: { done: number; total: number }) {
  const pct = total > 0 ? Math.round((done / total) * 100) : 0;
  return (
    <div
      className="meter"
      role="progressbar"
      aria-valuenow={done}
      aria-valuemin={0}
      aria-valuemax={total}
      aria-label={`${done} of ${total} reviewed`}
    >
      <span style={{ width: `${pct}%` }} />
    </div>
  );
}

export function ErrorNotice({ error }: { error: unknown }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : String(error);
  return (
    <p className="notice notice-error" role="alert">
      {message}
    </p>
  );
}

export function formatWhen(iso: string | null | undefined): string {
  if (!iso) return "--";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/**
 * Role switcher, shown only to someone entitled to more than one.
 *
 * A select rather than a toggle because the acting role is a statement about
 * what you are doing, not a setting: switching re-fetches everything, since
 * the previous data was read under the other role.
 */
function ActingAs({
  acting,
  available,
}: {
  acting: Role | undefined;
  available: Role[];
}) {
  const select = useSelectRole();
  if (available.length < 2) {
    return <span className="faint">{acting}</span>;
  }
  return (
    <label className="row" style={{ gap: 6 }}>
      <span className="faint">acting as</span>
      <select
        value={acting ?? ""}
        disabled={select.isPending}
        onChange={(event) => select.mutate(event.target.value as Role)}
      >
        {available.map((role) => (
          <option key={role} value={role}>
            {role}
          </option>
        ))}
      </select>
    </label>
  );
}

export default function Layout() {
  const { data: session } = useSession();
  const signOut = useSignOut();

  const isOwner = !!session?.roles.includes("Blacklist Owner");
  const isAdmission = !!session?.roles.includes("Admission Team");

  return (
    <div className="shell">
      {USE_MOCK && (
        <div className="mockbar">
          <strong>Mock data.</strong>
          <span>
            The review endpoints are not built server-side yet; outcomes are
            stored in this browser.
          </span>
          <button
            className="btn btn-sm"
            onClick={() => {
              seedMockProgress(42);
              location.reload();
            }}
          >
            Seed 42 outcomes
          </button>
          <button
            className="btn btn-sm"
            onClick={() => {
              resetMock();
              location.reload();
            }}
          >
            Clear outcomes
          </button>
        </div>
      )}

      <header className="topbar">
        <span className="brand">Match review</span>
        <nav className="nav">
          {isAdmission && (
            <>
              <NavLink to="/review" className={({ isActive }) => (isActive ? "active" : "")}>
                Review queue
              </NavLink>
              <NavLink to="/admissions" className={({ isActive }) => (isActive ? "active" : "")}>
                Admissions
              </NavLink>
            </>
          )}
          {isOwner && (
            <NavLink to="/blacklist" className={({ isActive }) => (isActive ? "active" : "")}>
              Blacklist
            </NavLink>
          )}
          <NavLink to="/runs" className={({ isActive }) => (isActive ? "active" : "")}>
            Runs
          </NavLink>
        </nav>
        <div className="whoami">
          <span>{session?.email}</span>
          <ActingAs
            acting={session?.roles[0]}
            available={session?.available_roles ?? []}
          />
          <button
            className="btn btn-sm"
            onClick={() => signOut.mutate()}
            disabled={signOut.isPending}
          >
            Sign out
          </button>
        </div>
      </header>

      <main>
        <Outlet />
      </main>
    </div>
  );
}
