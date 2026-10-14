import { useState } from "react";

import { useDevSignIn } from "../api/hooks";
import type { Role } from "../api/types";
import { ErrorNotice } from "./Layout";

const ALL_ROLES: Role[] = ["Blacklist Owner", "Admission Team"];

/**
 * Sign-in for the dev auth provider.
 *
 * This whole screen disappears once Entra is configured: the real flow is a
 * redirect to `/api/auth/login` and back, with the browser never holding a
 * token. There is deliberately no password field here -- the dev provider
 * trusts headers and refuses to run outside debug, so there is nothing to
 * authenticate against.
 */
export default function SignIn() {
  const [email, setEmail] = useState("admissions@example.org");
  const [roles, setRoles] = useState<Role[]>(["Admission Team"]);
  const signIn = useDevSignIn();

  return (
    <div className="shell">
      <main>
        <div className="signin card">
          <div className="card-head">
            <h2>Sign in</h2>
          </div>
          <div className="card-body">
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
                      {role}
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
          </div>
        </div>
      </main>
    </div>
  );
}
