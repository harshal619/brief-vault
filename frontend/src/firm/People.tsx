import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { invitations as inviteApi, people as peopleApi } from "../api/endpoints";
import type { UserRole } from "../api/types";
import { useMe } from "../auth/useMe";
import "./People.css";

const ROLES: { value: UserRole; label: string; note: string }[] = [
  {
    value: "attorney",
    label: "Advocate",
    note: "Full access to every brief and document. Cannot delete documents or invite people.",
  },
  {
    value: "staff",
    label: "Staff",
    note: "Same access to briefs and documents. For clerks and typists.",
  },
  {
    value: "admin",
    label: "Administrator",
    note: "Everything above, plus deleting documents and inviting colleagues.",
  },
];

function roleLabel(r: UserRole): string {
  return ROLES.find((x) => x.value === r)?.label ?? r;
}

export function People() {
  const qc = useQueryClient();
  const me = useMe();
  const isAdmin = me.data?.role === "admin";

  const [email, setEmail] = useState("");
  const [role, setRole] = useState<UserRole>("attorney");
  const [error, setError] = useState<string | null>(null);
  // The invite link, held only in this component's state. It is shown
  // once because the server never stores it — see the service.
  const [link, setLink] = useState<{ email: string; url: string } | null>(null);
  const [copied, setCopied] = useState(false);

  const members = useQuery({ queryKey: ["people"], queryFn: peopleApi.list });
  const pending = useQuery({
    queryKey: ["invitations"],
    queryFn: inviteApi.list,
    // Not an admin: the endpoint would answer 403, so do not ask.
    enabled: isAdmin,
  });

  const invite = useMutation({
    mutationFn: () => inviteApi.create(email.trim(), role),
    onSuccess: (res) => {
      setLink({
        email: res.invitation.email,
        url: `${window.location.origin}/invite?token=${encodeURIComponent(res.token)}`,
      });
      setEmail("");
      setCopied(false);
      setError(null);
      qc.invalidateQueries({ queryKey: ["invitations"] });
    },
    onError: (e) =>
      setError(e instanceof ApiError ? e.message : "Could not create that invitation."),
  });

  const revoke = useMutation({
    mutationFn: (id: string) => inviteApi.revoke(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["invitations"] }),
    onError: (e) =>
      setError(e instanceof ApiError ? e.message : "Could not withdraw that invitation."),
  });

  async function copy() {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link.url);
      setCopied(true);
    } catch {
      // Clipboard access can be refused. The link is on screen and
      // selectable, so this is a missing convenience, not a failure.
      setCopied(false);
    }
  }

  return (
    <div className="people">
      <header className="people__head">
        <h1>People</h1>
        <p className="muted">
          Everyone here sees every brief and every document. Who did what is
          recorded in the audit trail rather than gated — only deleting a
          document and inviting a colleague need an administrator.
        </p>
      </header>

      {error && <p className="form-error">{error}</p>}

      {isAdmin && (
        <section className="card people__invite">
          <h2 className="section-label">Invite a colleague</h2>
          <form
            className="invite__form"
            onSubmit={(e) => {
              e.preventDefault();
              if (email.trim()) invite.mutate();
            }}
          >
            <div className="invite__field">
              <label htmlFor="invite-email">Email address</label>
              <input
                id="invite-email"
                type="email"
                required
                maxLength={320}
                value={email}
                placeholder="colleague@chambers.in"
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div className="invite__field">
              <label htmlFor="invite-role">Role</label>
              <select
                id="invite-role"
                value={role}
                onChange={(e) => setRole(e.target.value as UserRole)}
              >
                {ROLES.map((r) => (
                  <option key={r.value} value={r.value}>
                    {r.label}
                  </option>
                ))}
              </select>
            </div>
            <button type="submit" className="btn btn--primary" disabled={invite.isPending}>
              {invite.isPending ? "Creating…" : "Create invitation"}
            </button>
          </form>
          <p className="invite__note muted">
            {ROLES.find((r) => r.value === role)?.note}
          </p>
          <p className="invite__note muted">
            We do not send email yet, so you send the link yourself. They
            choose their own password — you never see it.
          </p>

          {link && (
            <div className="invite__link">
              <p>
                <strong>Send this to {link.email}.</strong> It works once, and
                expires in seven days. It is not shown again — withdraw and
                re-invite if it is lost.
              </p>
              <div className="invite__linkrow">
                <input readOnly value={link.url} onFocus={(e) => e.target.select()} />
                <button type="button" className="btn btn--secondary" onClick={copy}>
                  {copied ? "Copied" : "Copy"}
                </button>
              </div>
            </div>
          )}
        </section>
      )}

      {isAdmin && (
        <section className="card">
          <h2 className="section-label people__label">Pending invitations</h2>
          {pending.isPending && <p className="pad muted">Loading…</p>}
          {pending.data?.length === 0 && (
            <p className="pad muted">No invitations are outstanding.</p>
          )}
          {pending.data?.map((i) => (
            <div key={i.id} className="person">
              <span className="person__text">
                <span className="person__name">{i.email}</span>
                <span className="person__meta">
                  {roleLabel(i.role)} · expires{" "}
                  {new Date(i.expires_at).toLocaleDateString("en-IN", {
                    day: "numeric",
                    month: "short",
                  })}
                </span>
              </span>
              <button
                type="button"
                className="person__action"
                onClick={() => revoke.mutate(i.id)}
                disabled={revoke.isPending}
              >
                Withdraw
              </button>
            </div>
          ))}
        </section>
      )}

      <section className="card">
        <h2 className="section-label people__label">In this firm</h2>
        {members.isPending && <p className="pad muted">Loading…</p>}
        {members.data?.map((u) => (
          <div key={u.id} className="person">
            <span className="person__text">
              <span className="person__name">
                {u.full_name}
                {u.id === me.data?.id && <span className="chip person__you">you</span>}
              </span>
              <span className="person__meta">
                {u.email} · {roleLabel(u.role)}
                {!u.is_active && " · disabled"}
              </span>
            </span>
          </div>
        ))}
      </section>
    </div>
  );
}
