import { Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import { SignIn } from "./auth/SignIn";
import { Shell } from "./app/Shell";
import { Home } from "./briefs/Home";
import { BriefForm } from "./briefs/BriefForm";
import { BriefOverview } from "./briefs/BriefOverview";
import { Upload } from "./briefs/Upload";
import { Documents } from "./briefs/Documents";
import { People } from "./firm/People";
import { AcceptInvite } from "./firm/AcceptInvite";

function RequireAuth({ children }: { children: React.ReactNode }) {
  const { isAuthenticated } = useAuth();
  return isAuthenticated ? <>{children}</> : <Navigate to="/signin" replace />;
}

function Routed() {
  const { isAuthenticated } = useAuth();
  return (
    <Routes>
      {/* Outside RequireAuth, and declared before the catch-all: someone
          accepting an invitation has no account yet, and a redirect to
          sign-in would throw away the token in the URL. Rendered even
          when a session exists — the link may be for a different
          person at the same machine. */}
      <Route path="/invite" element={<AcceptInvite />} />
      <Route
        path="/signin"
        element={isAuthenticated ? <Navigate to="/" replace /> : <SignIn />}
      />
      <Route
        path="/"
        element={
          <RequireAuth>
            <Shell />
          </RequireAuth>
        }
      >
        <Route index element={<Home />} />
        <Route path="briefs/new" element={<BriefForm mode="create" />} />
        <Route path="briefs/:id/edit" element={<BriefForm mode="edit" />} />
        <Route path="briefs/:id" element={<BriefOverview />} />
        <Route path="briefs/:id/upload" element={<Upload />} />
        <Route path="briefs/:id/documents" element={<Documents />} />
        <Route path="people" element={<People />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <Routed />
    </AuthProvider>
  );
}
