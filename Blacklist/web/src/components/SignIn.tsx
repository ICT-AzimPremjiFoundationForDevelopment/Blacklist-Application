import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { ENTRA_LOGIN_PATH, useAuthProvider, useDevSignIn } from "../api/hooks";
import { ROLE_LABEL } from "../api/types";
import type { Role } from "../api/types";
import { ErrorNotice } from "./Layout";

const ALL_ROLES: Role[] = ["Blacklist Owner", "Admission Team"];

/**
 * Why the API sent the browser back here, keyed by the fixed codes in
 * api/routes/auth_routes.py. Only these codes are shown -- the URL is
 * user-editable, so free text from it is never rendered.
 */
const SIGN_IN_ERRORS: Record<string, string> = {
  no_role:
    "Your Microsoft account signed in, but it has not been given access to " +
    "this application. Ask an administrator to add you to the Blacklist " +
    "Owner or Admission Team group.",
  login_failed:
    "Microsoft sign-in did not complete. Try again; if it keeps failing, " +
    "contact your administrator.",
};

/**
 * Sign-in. With Entra configured on the API this is one button: a redirect
 * to `/api/auth/login`, Microsoft's sign-in, and back to the app, with the
 * browser never holding a token. Otherwise it is the development form.
 */
export default function SignIn() {
  const provider = useAuthProvider();
  const [params] = useSearchParams();
  const error = SIGN_IN_ERRORS[params.get("error") ?? ""];

  return (
    <div className="shell">
      <main>
        <div className="signin card">
          <div className="card-head">
            <h2>Sign in</h2>
          </div>
          <div className="card-body">
            {error && (
              <p className="notice notice-error" role="alert">
                {error}
              </p>
            )}
            {provider.isLoading ? (
              <p className="dim">Loading...</p>
            ) : provider.data === "entra" ? (
              <MicrosoftSignIn />
            ) : (
              <DevSignIn />
            )}
          </div>
        </div>
      </main>
    </div>
  );
}

function MicrosoftSignIn() {
  const [leaving, setLeaving] = useState(false);
  return (
    <>
      <p className="lede">
        Sign in with your organisation's Microsoft account.
      </p>
      {/* A plain navigation, not fetch(): the API answers with a redirect to
          Microsoft, which only a top-level page load can follow. */}
      <a
        className="btn btn-primary btn-microsoft"
        href={ENTRA_LOGIN_PATH}
        aria-disabled={leaving}
        onClick={() => setLeaving(true)}
      >
        <MicrosoftLogo />
        {leaving ? "Redirecting to Microsoft..." : "Sign in with Microsoft"}
      </a>
    </>
  );
}

function MicrosoftLogo() {
  return (
    <svg width="16" height="16" viewBox="0 0 21 21" aria-hidden="true">
      <rect x="1" y="1" width="9" height="9" fill="#f25022" />
      <rect x="11" y="1" width="9" height="9" fill="#7fba00" />
      <rect x="1" y="11" width="9" height="9" fill="#00a4ef" />
      <rect x="11" y="11" width="9" height="9" fill="#ffb900" />
    </svg>
  );
}

/**
 * Sign-in for the dev auth provider. There is deliberately no password
 * field: the dev provider trusts headers and refuses to run outside debug,
 * so there is nothing to authenticate against.
 */
function DevSignIn() {
  const [email, setEmail] = useState("admissions@example.org");
  const [roles, setRoles] = useState<Role[]>(["Admission Team"]);
  const signIn = useDevSignIn();

  return (
    <>
      <p className="lede">
        Development sign-in. With Entra configured this is replaced by a
        redirect to your organisation's login.
      </p>

      <form
        onSubmit={(event) => {
          event.preventDefault();
          signIn.mutate({ email, roles });
        }}
      >
        <label className="field">
          <span>Email</span>
          <input
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
          />
        </label>

        <div className="field">
          <span>Groups</span>
          <div className="checks">
            {ALL_ROLES.map((role) => (
              <label key={role}>
                <input
                  type="checkbox"
                  checked={roles.includes(role)}
                  onChange={(event) =>
                    setRoles((current) =>
                      event.target.checked
                        ? [...current, role]
                        : current.filter((r) => r !== role),
                    )
                  }
                />
                {ROLE_LABEL[role]}
              </label>
            ))}
          </div>
        </div>

        <ErrorNotice error={signIn.error} />

        <button
          className="btn btn-primary"
          type="submit"
          disabled={signIn.isPending || !roles.length}
          style={{ marginTop: 8 }}
        >
          {signIn.isPending ? "Signing in..." : "Sign in"}
        </button>
        {!roles.length && (
          <p className="faint" style={{ marginTop: 8, fontSize: 12.5 }}>
            An account in neither group is refused by the API, which is
            worth seeing at least once -- untick both and try.
          </p>
        )}
        {roles.length > 1 && (
          <p className="faint" style={{ marginTop: 8, fontSize: 12.5 }}>
            Both groups is allowed here on purpose: the server issues a
            session acting as neither role and asks you to pick one. That
            refusal is only reachable if this screen lets you try it.
          </p>
        )}
      </form>
    </>
  );
}
