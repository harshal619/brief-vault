import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError } from "../api/client";
import { useAuth } from "./AuthContext";
import { Wordmark } from "../app/Wordmark";
import "./SignIn.css";

type Mode = "signin" | "register";

export function SignIn() {
  const { signIn, register } = useAuth();
  const navigate = useNavigate();
  const [mode, setMode] = useState<Mode>("signin");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    setBusy(true);
    setError(null);
    try {
      if (mode === "signin") {
        await signIn(String(data.get("email")), String(data.get("password")));
      } else {
        await register({
          firm_name: String(data.get("firm_name")),
          full_name: String(data.get("full_name")),
          email: String(data.get("email")),
          password: String(data.get("password")),
        });
      }
      navigate("/", { replace: true });
    } catch (err) {
      // The backend's messages are written to be shown: it never says
      // whether an address exists, and a weak password explains itself.
      setError(err instanceof ApiError ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  const registering = mode === "register";

  return (
    <main className="signin">
      <div className="signin__card card">
        <Wordmark />
        <h1 className="signin__title">
          {registering ? "Create your firm" : "Sign in"}
        </h1>
        <p className="signin__sub">
          {registering
            ? "You will be the administrator. Other people at the firm can be added afterwards."
            : "Your files and your case status in one place."}
        </p>

        <form onSubmit={onSubmit} className="signin__form">
          {registering && (
            <>
              <div>
                <label htmlFor="firm_name">Firm name</label>
                <input id="firm_name" name="firm_name" required maxLength={300} />
              </div>
              <div>
                <label htmlFor="full_name">Your name</label>
                <input id="full_name" name="full_name" required maxLength={200} />
              </div>
            </>
          )}

          <div>
            <label htmlFor="email">Email</label>
            <input
              id="email"
              name="email"
              type="email"
              autoComplete="username"
              required
              maxLength={320}
            />
          </div>

          <div>
            <label htmlFor="password">Password</label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete={registering ? "new-password" : "current-password"}
              required
              // 72 bytes is bcrypt's ceiling. Deliberately no minimum on
              // sign-in: a minimum there would lock out anyone whose
              // password predates a policy change.
              maxLength={72}
            />
            {registering && (
              <p className="signin__hint">
                At least 10 characters. Length matters more than symbols — a
                short phrase you can remember beats <code>Passw0rd!</code>
              </p>
            )}
          </div>

          {error && (
            <p className="form-error" role="alert">
              {error}
            </p>
          )}

          <button type="submit" className="btn btn--primary" disabled={busy}>
            {busy ? "Working…" : registering ? "Create firm" : "Sign in"}
          </button>
        </form>

        <p className="signin__switch">
          {registering ? "Already have an account? " : "New firm? "}
          <button
            type="button"
            className="linkish"
            onClick={() => {
              setMode(registering ? "signin" : "register");
              setError(null);
            }}
          >
            {registering ? "Sign in" : "Create an account"}
          </button>
        </p>
      </div>
    </main>
  );
}
