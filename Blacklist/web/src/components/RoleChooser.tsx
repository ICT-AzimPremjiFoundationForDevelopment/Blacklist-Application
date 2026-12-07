import { useSelectRole, useSession, useSignOut } from "../api/hooks";
import { ROLE_LABEL } from "../api/types";
import type { Role } from "../api/types";
import { ErrorNotice } from "./Layout";

const WHAT_EACH_ROLE_DOES: Record<Role, string> = {
  "Blacklist Owner":
    "Upload, view and delete the classified list. Applicants are screened against the latest upload.",
  "Admission Team":
    "Upload applicant lists, start screening and review matches.",
};

/**
 * Shown to someone the directory entitles to both roles.
 *
 * They are signed in but acting as nothing, and every guarded endpoint denies
 * that session until a role is chosen here. The two are kept apart because the
 * Admission Team adjudicates matches: one person holding both could add a
 * blacklist entry, upload an admission, and adjudicate the match against
 * their own entry with nobody else involved.
 *
 * This does not stop them choosing the other role later -- they can, and the
 * switch is recorded. What it buys is that every action is attributable to one
 * role, and changing roles is deliberate rather than invisible.
 */
export default function RoleChooser() {
  const { data: session } = useSession();
  const select = useSelectRole();
  const signOut = useSignOut();

  if (!session) return null;

  return (
    <div className="shell">
      <main>
        <div className="signin card">
          <div className="card-head">
            <h2>Choose a role</h2>
            <span className="faint" style={{ fontSize: 12.5 }}>
              {session.email}
            </span>
          </div>
          <div className="card-body">
            <p className="lede">
              Your account is in both groups. These roles are kept separate, so
              pick the one you are working as. You can change it later; the
              change is recorded.
            </p>

            <ErrorNotice error={select.error} />

            <div className="checks" style={{ gap: 10 }}>
              {session.available_roles.map((role) => (
                <button
                  key={role}
                  className="btn"
                  // .btn is nowrap for one-line buttons; these carry a
                  // description that must wrap inside the card.
                  style={{ textAlign: "left", padding: "11px 13px", whiteSpace: "normal" }}
                  onClick={() => select.mutate(role)}
                  disabled={select.isPending}
                >
                  <strong>{ROLE_LABEL[role]}</strong>
                  <br />
                  <span className="dim" style={{ fontSize: 12.5 }}>
                    {WHAT_EACH_ROLE_DOES[role]}
                  </span>
                </button>
              ))}
            </div>

            <button
              className="btn btn-sm"
              style={{ marginTop: 16 }}
              onClick={() => signOut.mutate()}
              disabled={signOut.isPending}
            >
              Sign out
            </button>
          </div>
        </div>
      </main>
    </div>
  );
}
