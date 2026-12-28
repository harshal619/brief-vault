import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { matters as mattersApi } from "../api/endpoints";
import type { MatterType } from "../api/types";

export function NewBrief() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [type, setType] = useState<MatterType>("litigation");
  const [error, setError] = useState<string | null>(null);

  const create = useMutation({
    mutationFn: mattersApi.create,
    onSuccess: (m) => {
      qc.invalidateQueries({ queryKey: ["matters"] });
      navigate(`/briefs/${m.id}`);
    },
    onError: (e) =>
      setError(e instanceof ApiError ? e.message : "Could not create the brief."),
  });

  function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const d = new FormData(e.currentTarget);
    setError(null);
    create.mutate({
      matter_number: String(d.get("matter_number")).trim(),
      short_title: String(d.get("short_title")).trim(),
      matter_type: type,
      cnr: (String(d.get("cnr")).trim() || null) as string | null,
    });
  }

  return (
    <div className="overview" style={{ maxWidth: 680 }}>
      <header className="overview__head">
        <h1>New brief</h1>
        <span className="muted">2 required fields</span>
      </header>

      <form className="card" style={{ padding: "var(--s-5)" }} onSubmit={onSubmit}>
        <p className="muted" style={{ marginBottom: "var(--s-4)", lineHeight: 1.55 }}>
          Only the number and the title are needed. Everything else can be
          filled in as the matter develops — or never.
        </p>

        <div style={{ display: "grid", gap: "var(--s-4)" }}>
          <div>
            <label htmlFor="matter_number">
              Brief No. <span style={{ color: "var(--danger)" }}>*</span>
            </label>
            <input
              id="matter_number"
              name="matter_number"
              required
              maxLength={64}
              placeholder="971240"
            />
            {/* Opaque and non-sequential: it is the firm's own reference,
                never generated here. */}
            <p className="muted" style={{ marginTop: 6, fontSize: "var(--t-sm)" }}>
              Your firm's own reference, exactly as you write it elsewhere.
            </p>
          </div>

          <div>
            <label htmlFor="short_title">
              Title <span style={{ color: "var(--danger)" }}>*</span>
            </label>
            <input
              id="short_title"
              name="short_title"
              required
              maxLength={500}
              placeholder="Writ Petition — Sangh v. State"
            />
          </div>

          <div>
            <label htmlFor="type-litigation">Type</label>
            <div style={{ display: "flex", gap: "var(--s-2)" }}>
              <button
                id="type-litigation"
                type="button"
                className={`seg${type === "litigation" ? " seg--on" : ""}`}
                style={{ flex: 1, height: 36 }}
                onClick={() => setType("litigation")}
              >
                Litigation
              </button>
              <button
                type="button"
                className={`seg${type === "non_litigation" ? " seg--on" : ""}`}
                style={{ flex: 1, height: 36 }}
                onClick={() => setType("non_litigation")}
              >
                Non-litigation
              </button>
            </div>
          </div>

          {/* Court fields are meaningless for a contract review, so they
              only appear for litigation — matter_type, made visible. */}
          {type === "litigation" && (
            <div>
              <label htmlFor="cnr">
                CNR <span className="muted" style={{ fontWeight: 400 }}>— optional</span>
              </label>
              <input id="cnr" name="cnr" maxLength={64} placeholder="MHAU01-001234-2026" />
              <p className="muted" style={{ marginTop: 6, fontSize: "var(--t-sm)" }}>
                Printed on any order or filing receipt. It is what will connect
                this brief to the court record once the sync is switched on.
              </p>
            </div>
          )}
        </div>

        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}

        <div style={{ display: "flex", gap: "var(--s-2)", marginTop: "var(--s-5)" }}>
          <button type="submit" className="btn btn--primary" disabled={create.isPending}>
            {create.isPending ? "Creating…" : "Create brief"}
          </button>
          <button
            type="button"
            className="btn btn--secondary"
            onClick={() => navigate(-1)}
          >
            Cancel
          </button>
        </div>
      </form>
    </div>
  );
}
