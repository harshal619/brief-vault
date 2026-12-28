import { useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { documents as docsApi, matters as mattersApi } from "../api/endpoints";
import type { Document } from "../api/types";
import "./BriefOverview.css";

const ALL = "__all__";

function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

export function BriefOverview() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const [section, setSection] = useState<string>(ALL);

  const brief = useQuery({
    queryKey: ["matter", id],
    queryFn: () => mattersApi.get(id),
  });
  const sections = useQuery({
    queryKey: ["sections", id],
    queryFn: () => mattersApi.sections(id),
    enabled: Boolean(id),
  });
  const docs = useQuery({
    queryKey: ["documents", id, section],
    queryFn: () => docsApi.list(id, section === ALL ? undefined : section),
    enabled: Boolean(id),
  });

  const upload = useMutation({
    mutationFn: (file: File) =>
      docsApi.upload({
        matterId: id,
        // Uploading while a section filter is active files it there —
        // the common case needs no choice at all.
        sectionName: section === ALL ? (sections.data?.[0] ?? "Admin") : section,
        file,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["documents", id] });
      qc.invalidateQueries({ queryKey: ["sections", id] });
    },
  });

  async function download(doc: Document) {
    // The presigned URL is minted now, after the permission check, rather
    // than eagerly for every row in the list.
    const { url } = await docsApi.downloadUrl(doc.id);
    window.open(url.startsWith("http") ? url : `${import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8000"}${url}`, "_blank");
  }

  if (brief.isPending) return <p className="pad muted">Loading…</p>;
  if (brief.isError) {
    const err = brief.error;
    return (
      <p className="pad muted">
        {err instanceof ApiError && err.notFound
          ? "That brief does not exist, or belongs to another firm."
          : "Could not load this brief."}
      </p>
    );
  }

  const m = brief.data;
  const litigation = m.matter_type === "litigation";

  return (
    <div className="overview">
      <header className="overview__head">
        <h1>{m.short_title}</h1>
        <span className="muted">
          Brief {m.matter_number}
          {m.opened_date && ` · opened ${m.opened_date}`}
        </span>
      </header>

      <div className="band">
        {/* Detail on the left: what the case IS, before what is scheduled. */}
        <section className="card panel">
          <div className="panel__head">
            <h2 className="section-label">Brief detail</h2>
          </div>
          <div className="panel__body">
            <dl className="fields">
              <div>
                <dt>Type</dt>
                <dd>{litigation ? "Litigation" : "Non-litigation"}</dd>
              </div>
              <div>
                <dt>Status</dt>
                <dd className="fields__status">
                  <span aria-hidden="true" className="dot" />
                  {m.status.replace("_", " ")}
                </dd>
              </div>
              <div>
                <dt>Brief No.</dt>
                <dd>{m.matter_number}</dd>
              </div>
              <div>
                <dt>CNR</dt>
                <dd>{m.cnr ?? <span className="muted">Not set</span>}</dd>
              </div>
            </dl>
          </div>
          <p className="panel__foot">
            Court fields live on the brief form — <a href="#edit">view all</a>
          </p>
        </section>

        {/* Hearings on the right, and honest about being empty: no
            aggregator is configured, so there is nothing to sync. */}
        <section className="card panel">
          <div className="panel__head">
            <h2 className="section-label">Hearings &amp; orders</h2>
            <span className="chip chip--warn">Not connected</span>
          </div>
          <div className="panel__body panel__body--empty">
            <p>
              Hearing dates and daily orders come from an eCourts aggregator.
              None is configured yet, so this stays empty — nothing else is
              affected.
            </p>
            {!m.cnr && litigation && (
              <p className="muted">
                This brief has no CNR. Adding one is what connects it to the
                court record when the sync is switched on.
              </p>
            )}
          </div>
        </section>
      </div>

      <section className="card docs">
        <div className="docs__head">
          <h2 className="section-label">Documents</h2>

          <div className="docs__filters">
            <button
              type="button"
              className={`seg${section === ALL ? " seg--on" : ""}`}
              onClick={() => setSection(ALL)}
            >
              All
            </button>
            {sections.data?.slice(0, 4).map((s) => (
              <button
                key={s}
                type="button"
                className={`seg${section === s ? " seg--on" : ""}`}
                onClick={() => setSection(s)}
              >
                {s}
              </button>
            ))}
            {sections.data && sections.data.length > 4 && (
              <>
                <label className="visually-hidden" htmlFor="more-sections">
                  More sections
                </label>
                <select
                  id="more-sections"
                  className="seg seg--select"
                  value={sections.data.slice(0, 4).includes(section) ? "" : section}
                  onChange={(e) => e.target.value && setSection(e.target.value)}
                >
                  <option value="">More ({sections.data.length - 4})…</option>
                  {sections.data.slice(4).map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </>
            )}
          </div>

          <label className="btn btn--primary docs__add">
            {upload.isPending ? "Uploading…" : "Add document"}
            <input
              type="file"
              className="visually-hidden"
              disabled={upload.isPending}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) upload.mutate(f);
                e.target.value = "";
              }}
            />
          </label>
        </div>

        {upload.isError && (
          <p className="form-error" role="alert">
            {upload.error instanceof ApiError
              ? upload.error.message
              : "Upload failed."}
          </p>
        )}

        <div className="docs__list">
          {docs.isPending && <p className="pad muted">Loading…</p>}

          {docs.data?.length === 0 && (
            <p className="pad muted">
              {section === ALL
                ? "No documents yet. Add the first one above."
                : `Nothing filed under ${section} yet.`}
            </p>
          )}

          {docs.data?.map((d) => (
            <div key={d.id} className="doc">
              <span className="doc__icon" aria-hidden="true">
                <svg
                  width="15"
                  height="15"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.9"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
                  <path d="M14 3v5h5" />
                </svg>
              </span>
              <span className="doc__text">
                <span className="doc__name">{d.file_name}</span>
                <span className="doc__meta">{d.section_name}</span>
              </span>
              <button
                type="button"
                className="doc__action"
                aria-label={`Download ${d.file_name}`}
                onClick={() => download(d)}
              >
                <svg
                  width="15"
                  height="15"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M12 3v12" />
                  <path d="m7 11 5 5 5-5" />
                  <path d="M5 21h14" />
                </svg>
              </button>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

export { bytes };
