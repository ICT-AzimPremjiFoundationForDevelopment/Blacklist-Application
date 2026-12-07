import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";

import { USE_MOCK } from "../api/client";
import { mockColleagueDecides, resetMock, seedMockProgress } from "../api/mock";
import {
  useBlacklistStatus,
  useRuns,
  useSelectRole,
  useSession,
  useSignOut,
} from "../api/hooks";
import { FEATURE_RUNS } from "../features";
import ThemeSwitch from "./ThemeSwitch";
import { ROLE_LABEL } from "../api/types";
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

/**
 * Delete, asked twice. The first click only arms it, so a slip of the mouse
 * on a busy row cannot remove a file.
 */
export function DeleteButton({
  onDelete,
  disabled,
  prompt = "Delete this file?",
}: {
  onDelete: () => void;
  disabled?: boolean;
  /** The question asked on the second step. */
  prompt?: string;
}) {
  const [armed, setArmed] = useState(false);
  if (!armed) {
    return (
      <button className="btn btn-sm btn-danger" onClick={() => setArmed(true)} disabled={disabled}>
        Delete
      </button>
    );
  }
  return (
    <>
      <span className="dim" style={{ fontSize: 12.5 }}>
        {prompt}
      </span>
      <button
        className="btn btn-sm btn-danger"
        onClick={() => {
          setArmed(false);
          onDelete();
        }}
        disabled={disabled}
      >
        Yes, delete
      </button>
      <button className="btn btn-sm" onClick={() => setArmed(false)}>
        Cancel
      </button>
    </>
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

/**
 * Every time is shown in India Standard Time, whatever the viewer's computer
 * is set to, so the whole team reads the same clock. Must match the server's
 * NAMEMATCH_TIMEZONE (namematch/clock.py).
 */
export const DISPLAY_TIME_ZONE = "Asia/Kolkata";
const DISPLAY_TIME_ZONE_LABEL = "IST";

export function formatWhen(iso: string | null | undefined): string {
  if (!iso) return "--";
  // Times without an offset are UTC from the API; engine times carry +05:30.
  const marked = /([zZ]|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`;
  const date = new Date(marked);
  if (Number.isNaN(date.getTime())) return iso;
  return `${date.toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: DISPLAY_TIME_ZONE,
  })} ${DISPLAY_TIME_ZONE_LABEL}`;
}

/** YYYY-MM-DD of `date` in IST, as a date input expects. */
export function displayDay(date: Date): string {
  // en-CA formats as YYYY-MM-DD.
  return date.toLocaleDateString("en-CA", { timeZone: DISPLAY_TIME_ZONE });
}

/** A count with Indian digit grouping, e.g. 1,00,000. */
export function formatCount(n: number): string {
  return n.toLocaleString("en-IN");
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
            {ROLE_LABEL[role]}
          </option>
        ))}
      </select>
    </label>
  );
}

function readSeen(key: string): number | null {
  try {
    const raw = localStorage.getItem(key);
    return raw === null ? null : Number(raw);
  } catch {
    return null;
  }
}

function writeSeen(key: string, version: number) {
  try {
    localStorage.setItem(key, String(version));
  } catch {
    // Not remembered; the notice comes back next visit, which is harmless.
  }
}

/**
 * A bar pinned under the top bar. It publishes its height as --notice-h, so
 * the other sticky parts of the page (the Review rail) sit below it.
 */
function NoticeBar({ children }: { children: React.ReactNode }) {
  const bar = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const node = bar.current;
    if (!node) return;
    const root = document.documentElement.style;
    const observer = new ResizeObserver(() =>
      root.setProperty("--notice-h", `${node.offsetHeight}px`),
    );
    observer.observe(node);
    return () => {
      observer.disconnect();
      root.removeProperty("--notice-h");
    };
  }, []);
  return (
    <div ref={bar} className="list-notice" role="status">
      {children}
    </div>
  );
}

/**
 * Tells the Admission Team the classified list has changed since they last
 * looked. Applicant lists already scored were checked against the earlier
 * version, so they need scoring again.
 *
 * "Last looked" is the version they dismissed the notice for, kept per
 * person in this browser. Before they have dismissed one it is the version
 * the latest run used, so a change made before their first visit still shows.
 */
function ClassifiedListNotice({ subject }: { subject: string }) {
  const status = useBlacklistStatus(true);
  const runs = useRuns(true);
  const storageKey = `nm.blacklistSeen.${subject}`;
  const [seen, setSeen] = useState(() => readSeen(storageKey));
  const location = useLocation();
  const active = status.data?.active;
  const firstVersion = runs.data && !runs.data.length ? active?.version : undefined;

  // Nothing scored yet, so there is nothing to compare with: what is active
  // now is the starting point, remembered so that the next change shows.
  useEffect(() => {
    if (seen === null && firstVersion !== undefined) {
      writeSeen(storageKey, firstVersion);
      setSeen(firstVersion);
    }
  }, [seen, firstVersion, storageKey]);

  if (!status.data || !runs.data || active === undefined) return null;
  const baseline = seen ?? runs.data[0]?.blacklist_file_id ?? null;

  if (!active) {
    if (baseline === null) return null;
    return (
      <NoticeBar>
        <span>
          <strong>No classified list is available.</strong> Screening can start
          once the Classified List Owner uploads one.
        </span>
      </NoticeBar>
    );
  }
  if (active.version === baseline) return null;

  const dismiss = () => {
    writeSeen(storageKey, active.version);
    setSeen(active.version);
  };
  return (
    <NoticeBar>
      <span>
        <strong>The classified list was updated</strong> on{" "}
        {formatWhen(active.activated_at)}.
        {active.row_count !== null && <> It now has {formatCount(active.row_count)} names.</>}{" "}
        Applicants screened before this date were screened against the old list.
        Screen the applicant list again to find matches in the updated list.
      </span>
      <span className="row" style={{ gap: 6 }}>
        {location.pathname !== "/admissions" && (
          <Link className="btn btn-sm btn-primary" to="/admissions">
            Go to Upload
          </Link>
        )}
        <button className="btn btn-sm" onClick={dismiss}>
          Got it
        </button>
      </span>
    </NoticeBar>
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
          <button
            className="btn btn-sm"
            title="A colleague records Fail on the match on screen; your screen is not told until you decide it, or the 30-second refresh"
            onClick={() => {
              // The match being decided on screen, else the first one shown.
              const match =
                document.querySelector(".decide-active")?.closest<HTMLElement>("[data-pair-key]") ??
                document.querySelector<HTMLElement>("[data-pair-key]");
              mockColleagueDecides(match?.dataset.pairKey ?? null);
            }}
          >
            Colleague decides this match
          </button>
        </div>
      )}

      <header className="topbar">
        <span className="brand">Applicant Screening</span>
        <nav className="nav">
          {isAdmission && (
            <>
              <NavLink to="/review" className={({ isActive }) => (isActive ? "active" : "")}>
                Review Matches
              </NavLink>
              <NavLink to="/admissions" className={({ isActive }) => (isActive ? "active" : "")}>
                Upload
              </NavLink>
            </>
          )}
          {isOwner && (
            <NavLink to="/blacklist" className={({ isActive }) => (isActive ? "active" : "")}>
              Classified list
            </NavLink>
          )}
          {FEATURE_RUNS && (
            <NavLink to="/runs" className={({ isActive }) => (isActive ? "active" : "")}>
              Runs
            </NavLink>
          )}
        </nav>
        <div className="whoami">
          <ThemeSwitch />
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

      {isAdmission && session && <ClassifiedListNotice key={session.subject} subject={session.subject} />}

      <main>
        <Outlet />
      </main>
    </div>
  );
}
