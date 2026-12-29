import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { matters as mattersApi } from "../api/endpoints";
import type { MatterType } from "../api/types";
import { GROUPS, MATTER_LEVEL } from "./fields";
import type { FieldDef } from "./fields";
import "./BriefForm.css";

type Values = Record<string, string | boolean | null>;

const LABELS: Record<string, string> = {
  open: "Open",
  on_hold: "On hold",
  closed: "Closed",
  civil: "Civil",
  criminal: "Criminal",
  petitioner: "Petitioner",
  respondent: "Respondent",
};

/** Flatten a detail response into one map, so the form does not care which
 *  table a field came from. */
function toValues(m: Record<string, unknown> | undefined): Values {
  if (!m) return {};
  const lit = (m.litigation ?? {}) as Record<string, unknown>;
  const out: Values = {};
  for (const [k, v] of Object.entries({ ...m, ...lit })) {
    if (k === "litigation") continue;
    out[k] = typeof v === "boolean" ? v : v == null ? "" : String(v);
  }
  return out;
}

export function BriefForm({ mode }: { mode: "create" | "edit" }) {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const editing = mode === "edit";

  const existing = useQuery({
    queryKey: ["matter", id],
    queryFn: () => mattersApi.get(id),
    enabled: editing,
  });

  const [values, setValues] = useState<Values>({});
  const [type, setType] = useState<MatterType | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  // Seed once from the server, then leave the user's typing alone.
  if (editing && existing.data && !loaded) {
    setValues(toValues(existing.data as unknown as Record<string, unknown>));
    setType(existing.data.matter_type);
    setLoaded(true);
  }

  const matterType: MatterType = type ?? "litigation";
  const set = (name: string, v: string | boolean) =>
    setValues((prev) => ({ ...prev, [name]: v }));

  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      editing ? mattersApi.update(id, body) : mattersApi.create(body as never),
    onSuccess: (m) => {
      qc.invalidateQueries({ queryKey: ["matters"] });
      qc.invalidateQueries({ queryKey: ["matter", m.id] });
      navigate(`/briefs/${m.id}`);
    },
    onError: (e) =>
      setError(e instanceof ApiError ? e.message : "Could not save the brief."),
  });

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);

    const matter: Record<string, unknown> = { matter_type: matterType };
    const litigation: Record<string, unknown> = {};

    for (const group of GROUPS) {
      // A non-litigation brief never sends court or party fields.
      if (group.litigation && matterType !== "litigation") continue;
      for (const f of group.fields) {
        const raw = values[f.name];
        const target = MATTER_LEVEL.has(f.name) ? matter : litigation;
        if (f.kind === "checkbox") {
          if (raw === true) target[f.name] = true;
          continue;
        }
        const str = typeof raw === "string" ? raw.trim() : "";
        if (!str) continue;
        target[f.name] = f.kind === "number" ? Number(str) : str;
      }
    }
    if (Object.keys(litigation).length) matter.litigation = litigation;
    save.mutate(matter);
  }

  if (editing && existing.isPending) return <p className="pad muted">Loading…</p>;
  if (editing && existing.isError)
    return <p className="pad muted">Could not load this brief.</p>;

  const visible = GROUPS.filter(
    (g) => !g.litigation || matterType === "litigation",
  );
  const optionalCount =
    visible.reduce((n, g) => n + g.fields.length, 0) - 2;

  return (
    <form className="briefform" onSubmit={onSubmit}>
      <header className="briefform__bar">
        <button
          type="button"
          className="iconbtn"
          aria-label="Back"
          onClick={() => navigate(-1)}
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m15 6-6 6 6 6" /></svg>
        </button>
        <div className="briefform__title">
          <h1>{editing ? "Edit brief" : "New brief"}</h1>
          <p>
            2 required fields · {optionalCount} optional
            {matterType !== "litigation" && " · court and party fields hidden"}
          </p>
        </div>
        <button type="button" className="btn btn--secondary" onClick={() => navigate(-1)}>
          Cancel
        </button>
        <button type="submit" className="btn btn--primary" disabled={save.isPending}>
          {save.isPending ? "Saving…" : editing ? "Save changes" : "Create brief"}
        </button>
      </header>

      <div className="briefform__body">
        {/* Type sits above the groups because it decides which exist. */}
        <section className="card briefform__group">
          <h2>Type</h2>
          <div className="briefform__types">
            {(["litigation", "non_litigation"] as MatterType[]).map((t) => (
              <button
                key={t}
                type="button"
                className={`seg${matterType === t ? " seg--on" : ""}`}
                onClick={() => setType(t)}
              >
                {t === "litigation" ? "Litigation" : "Non-litigation"}
              </button>
            ))}
          </div>
        </section>

        {visible.map((group) => (
          <section key={group.title} className="card briefform__group">
            <h2>{group.title}</h2>
            {group.intro && <p className="briefform__intro">{group.intro}</p>}
            <div className="briefform__grid">
              {group.fields.map((f) => (
                <Field
                  key={f.name}
                  def={f}
                  value={values[f.name]}
                  onChange={(v) => set(f.name, v)}
                />
              ))}
            </div>
          </section>
        ))}

        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}

        <p className="briefform__foot">
          Need a field that isn't here? Practice-specific fields are configured
          per firm — ask for a custom field.
        </p>
      </div>
    </form>
  );
}

function Field({
  def,
  value,
  onChange,
}: {
  def: FieldDef;
  value: string | boolean | null | undefined;
  onChange: (v: string | boolean) => void;
}) {
  const span = def.span ?? 1;

  if (def.kind === "checkbox") {
    return (
      <div className="briefform__cell briefform__check" style={{ gridColumn: `span ${span}` }}>
        <input
          id={def.name}
          type="checkbox"
          checked={value === true}
          onChange={(e) => onChange(e.target.checked)}
        />
        <label htmlFor={def.name}>{def.label}</label>
      </div>
    );
  }

  return (
    <div className="briefform__cell" style={{ gridColumn: `span ${span}` }}>
      <label htmlFor={def.name}>
        {def.label}
        {def.required && <span className="req"> *</span>}
      </label>
      {def.kind === "select" ? (
        <select
          id={def.name}
          value={typeof value === "string" ? value : ""}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">Not selected</option>
          {def.options?.map((o) => (
            <option key={o} value={o}>
              {LABELS[o] ?? o}
            </option>
          ))}
        </select>
      ) : (
        <input
          id={def.name}
          type={def.kind ?? "text"}
          required={def.required}
          maxLength={def.maxLength}
          placeholder={def.placeholder}
          value={typeof value === "string" ? value : ""}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
      {def.hint && <p className="briefform__hint">{def.hint}</p>}
    </div>
  );
}
