import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ApiError, token as tokenStore } from "../api/client";
import { invitations as inviteApi } from "../api/endpoints";
import { useAuth } from "../auth/AuthContext";
import { Wordmark } from "../app/Wordmark";
import "./People.css";

/** Redeeming an invitation. Reachable with no session — the person has no
 *  account yet, which is the whole point. The tenant comes from the
 *  signature on the token in the URL, never from anything typed here. */
export function AcceptInvite() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { adopt } = useAuth();
  const token = params.get("token") ?? "";

  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const preview = useQuery({
    queryKey: ["invite-preview", token],
    queryFn: () => inviteApi.preview(token),
    enabled: Boolean(token),
    retry: false,
  });

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await inviteApi.accept({
        token,
        full_name: fullName.trim(),
        password,
      });
      // Accepting signs them straight in; being bounced to a login form
      // right after choosing a password is pointless friction.
      tokenStore.set(res.access_token);
      adopt();
      navigate("/", { replace: true });
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Could not accept this invitation.",
      );
    } finally {
      setBusy(false);
    }
  }

  if (!token || preview.isError) {
    const message =
      preview.error instanceof ApiError
        ? preview.error.message
        : "This invitation link is not valid.";
    return (
      <div className="accept">
        <div className="accept__card">
          <Wordmark />
          <h1>This link cannot be used</h1>
          <p className="accept__intro">
            {/* The server's messages carry no trailing stop, so one is
                added here rather than running two sentences together. */}
            {token ? message.replace(/\.?$/, ".") : "The link is missing its invitation."}{" "}
            Ask whoever invited you to send a new one.
          </p>
          <a className="btn btn--secondary accept__btn" href="/">
            Go to sign in
          </a>
        </div>
      </div>
    );
  }

  if (preview.isPending) {
    return (
      <div className="accept">
        <div className="accept__card">
          <Wordmark />
          <p className="accept__intro">Checking the invitation…</p>
        </div>
      </div>
    );
  }

  return (
    <div className="accept">
      <div className="accept__card">
        <Wordmark />
        <h1>Join {preview.data.firm_name}</h1>
        <p className="accept__intro">
          You have been invited as {preview.data.role === "admin" ? "an" : "a"}{" "}
          {preview.data.role === "attorney" ? "advocate" : preview.data.role}.
          Choose a password — nobody at the firm sees it.
        </p>

        {error && <p className="form-error">{error}</p>}

        <form onSubmit={submit}>
          <div className="accept__field">
            <label htmlFor="accept-email">Email address</label>
            {/* Fixed by the invitation. Letting it be edited would mean
                the address the admin invited is not the one that joins. */}
            <input id="accept-email" value={preview.data.email} disabled />
          </div>
          <div className="accept__field">
            <label htmlFor="accept-name">Your full name</label>
            <input
              id="accept-name"
              required
              maxLength={200}
              autoComplete="name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
            />
          </div>
          <div className="accept__field">
            <label htmlFor="accept-password">Password</label>
            <input
              id="accept-password"
              type="password"
              required
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <span className="accept__hint">
              At least 10 characters. Length matters more than symbols — a
              phrase you will remember beats a short one with punctuation.
            </span>
          </div>
          <button type="submit" className="btn btn--primary accept__btn" disabled={busy}>
            {busy ? "Joining…" : "Join the firm"}
          </button>
        </form>
      </div>
    </div>
  );
}
