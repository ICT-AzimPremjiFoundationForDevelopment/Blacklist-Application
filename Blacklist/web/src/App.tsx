import { Navigate, Route, Routes, useLocation } from "react-router-dom";

import { ApiError } from "./api/client";
import { SIGN_IN_PATH, useSession } from "./api/hooks";
import { ROLE_LABEL } from "./api/types";
import type { Role } from "./api/types";
import Layout from "./components/Layout";
import RoleChooser from "./components/RoleChooser";
import SignIn from "./components/SignIn";
import { FEATURE_RUNS } from "./features";
import AdmissionFiles from "./screens/AdmissionFiles";
import BlacklistFiles from "./screens/BlacklistFiles";
import Review from "./screens/Review";
import Runs from "./screens/Runs";

/**
 * Hides a screen the signed-in user has no role for.
 *
 * Rendering only, not security. Every endpoint enforces its own role
 * server-side (api/deps.py), so someone who types the URL gets a 403 from the
 * API rather than data. This exists so the nav is not a list of dead ends.
 */
function RoleGate({
  need,
  children,
}: {
  need: Role;
  children: React.ReactNode;
}) {
  const { data: session } = useSession();
  if (!session) return null;
  if (!session.roles.includes(need)) {
    return (
      <div className="card">
        <p className="empty">
          This screen is for the <strong>{ROLE_LABEL[need]}</strong> role.
        </p>
      </div>
    );
  }
  return <>{children}</>;
}

export default function App() {
  const session = useSession();
  const location = useLocation();

  if (session.isLoading) {
    return (
      <div className="shell">
        <main>
          <p className="dim">Loading...</p>
        </main>
      </div>
    );
  }

  const notSignedIn =
    !session.data ||
    (session.error instanceof ApiError && session.error.isUnauthenticated);
  if (notSignedIn) {
    // Sign-in has its own URL, so signing out (or arriving signed out) does
    // not leave the address bar naming a screen that is not being shown.
    return location.pathname === SIGN_IN_PATH ? (
      <SignIn />
    ) : (
      <Navigate to={SIGN_IN_PATH} replace />
    );
  }

  // Signed in, entitled to both roles, acting as neither. The session can do
  // nothing until a role is chosen, so there is no app to show yet.
  if (session.data.role_choice_required) return <RoleChooser />;

  const home = session.data.roles.includes("Admission Team")
    ? "/review"
    : "/blacklist";

  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<Navigate to={home} replace />} />
        <Route
          path="/review"
          element={
            <RoleGate need="Admission Team">
              <Review />
            </RoleGate>
          }
        />
        <Route
          path="/admissions"
          element={
            <RoleGate need="Admission Team">
              <AdmissionFiles />
            </RoleGate>
          }
        />
        <Route
          path="/blacklist"
          element={
            <RoleGate need="Blacklist Owner">
              <BlacklistFiles />
            </RoleGate>
          }
        />
        {FEATURE_RUNS && <Route path="/runs" element={<Runs />} />}
        <Route path="*" element={<Navigate to={home} replace />} />
      </Route>
    </Routes>
  );
}
