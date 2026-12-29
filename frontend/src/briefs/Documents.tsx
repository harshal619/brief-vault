import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, absoluteUrl } from "../api/client";
import { documents as docsApi, matters as mattersApi } from "../api/endpoints";
import type { Document, ExtractionStatus } from "../api/types";
import { useMe } from "../auth/useMe";
import "./Documents.css";

const ALL = "__all__";
// The list endpoint caps at 200. Asking for the lot in one request is what
// makes the section counts and the in-brief filter instant; when a brief
// actually reaches the cap the UI says so rather than quietly truncating.
const PAGE = 200;

function bytes(n: number | null): string {
  if (n == null) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

/** What the extraction status means to a lawyer, not to us. "Scanned"
 *  is not a failure — it is "we looked, there was no text to read", and
 *  the file is still perfectly usable. */
function searchability(s: ExtractionStatus | null): { label: string; tone: string } {
  switch (s) {
    case "indexed":
      return { label: "searchable", tone: "ok" };
    case "not_searchable_scanned":
      return { label: "scanned · name search only", tone: "warn" };
    case "pending":
      return { label: "indexing…", tone: "muted" };
    case "failed":
      return { label: "could not be read", tone: "warn" };
    default:
      return { label: "", tone: "muted" };
  }
}

/* What can be shown in place. text/html is deliberately absent: a
   lawyer's correspondence folder can hold an .html attachment from
   anyone, and rendering one is the only case here that could run as a
   page rather than be displayed as a file. It downloads instead. */
const PREVIEWABLE = /^(application\/pdf|image\/|text\/plain)/;

export function Documents() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const me = useMe();

  const [section, setSection] = useState<string>(ALL);
  const [filter, setFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const brief = useQuery({ queryKey: ["matter", id], queryFn: () => mattersApi.get(id) });
  const sections = useQuery({
    queryKey: ["sections", id],
    queryFn: () => mattersApi.sections(id),
    enabled: Boolean(id),
  });
  const docs = useQuery({
    queryKey: ["documents", id, "all"],
    queryFn: () => docsApi.list(id, undefined, PAGE),
    enabled: Boolean(id),
  });

  const counts = useMemo(() => {
    const m = new Map<string, number>();
    for (const d of docs.data ?? []) m.set(d.section_name, (m.get(d.section_name) ?? 0) + 1);
    return m;
  }, [docs.data]);

  const visible = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return (docs.data ?? []).filter(
      (d) =>
        (section === ALL || d.section_name === section) &&
        (!q || d.file_name.toLowerCase().includes(q)),
    );
  }, [docs.data, section, filter]);

  // Keep a selection only while it is still on screen, so changing section
  // never leaves the preview showing a document the list no longer offers.
  useEffect(() => {
    if (selectedId && !visible.some((d) => d.id === selectedId)) setSelectedId(null);
  }, [visible, selectedId]);

  const selected = visible.find((d) => d.id === selectedId) ?? null;

  const remove = useMutation({
    mutationFn: (docId: string) => docsApi.remove(docId),
    onSuccess: () => {
      setSelectedId(null);
      setMenuOpen(false);
      qc.invalidateQueries({ queryKey: ["documents", id] });
    },
    onError: (e) =>
      setError(e instanceof ApiError ? e.message : "Could not delete that document."),
  });

  if (brief.isPending) return <p className="pad muted">Loading…</p>;
  if (brief.isError) return <p className="pad muted">Could not load this brief.</p>;
  const m = brief.data;

  const railSections = sections.data ?? [];
  const atCap = (docs.data?.length ?? 0) >= PAGE;

  return (
    <div className="dv">
      <header className="dv__head">
        <Link to={`/briefs/${id}`} className="dv__back">
          ← {m.short_title}
        </Link>
        <h1>Documents</h1>
        <span className="muted">
          {docs.data?.length ?? 0}
          {atCap && "+"} in this brief
        </span>
        <Link to={`/briefs/${id}/upload`} className="btn btn--primary dv__add">
          Add documents
        </Link>
      </header>

      {error && <p className="form-error dv__error">{error}</p>}

      <div className="dv__body">
        {/* The full section taxonomy, vertical — twenty entries do not fit
            as tabs, and a lawyer migrating from the old tool needs to see
            their whole filing structure, empty sections included. */}
        <nav className="dv__rail" aria-label="Sections">
          <button
            type="button"
            className={`rail__item${section === ALL ? " rail__item--on" : ""}`}
            onClick={() => setSection(ALL)}
          >
            <span className="rail__name">All documents</span>
            <span className="rail__count">{docs.data?.length ?? 0}</span>
          </button>
          <hr className="rail__rule" />
          {railSections.map((s) => (
            <button
              key={s}
              type="button"
              className={`rail__item${section === s ? " rail__item--on" : ""}`}
              onClick={() => setSection(s)}
            >
              <span className="rail__name">{s}</span>
              <span className={`rail__count${counts.get(s) ? "" : " rail__count--zero"}`}>
                {counts.get(s) ?? 0}
              </span>
            </button>
          ))}
        </nav>

        <section className="dv__list" aria-label="Documents">
          <div className="dv__filter">
            <label className="visually-hidden" htmlFor="dv-filter">
              Filter by file name
            </label>
            <input
              id="dv-filter"
              type="search"
              placeholder={`Filter ${section === ALL ? "all documents" : section}…`}
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          </div>

          {docs.isPending && <p className="pad muted">Loading…</p>}
          {!docs.isPending && visible.length === 0 && (
            <p className="pad muted">
              {filter
                ? `No file name here matches “${filter}”.`
                : section === ALL
                  ? "No documents yet."
                  : `Nothing filed under ${section} yet.`}
            </p>
          )}

          {visible.map((d) => {
            const s = searchability(d.extraction_status);
            return (
              <button
                key={d.id}
                type="button"
                className={`row${d.id === selectedId ? " row--on" : ""}`}
                onClick={() => {
                  setSelectedId(d.id);
                  setMenuOpen(false);
                  setError(null);
                }}
              >
                <span className="row__name">{d.file_name}</span>
                <span className="row__meta">
                  {d.section_name}
                  {d.version_number != null && ` · v${d.version_number}`}
                  {` · ${bytes(d.size_bytes)}`}
                  {s.label && (
                    <>
                      {" · "}
                      <span className={`row__tag row__tag--${s.tone}`}>{s.label}</span>
                    </>
                  )}
                </span>
              </button>
            );
          })}

          {atCap && (
            <p className="pad muted">
              Showing the first {PAGE}. Narrow by section to see the rest.
            </p>
          )}
        </section>

        <aside className="dv__preview" aria-label="Preview">
          {!selected ? (
            <div className="preview__empty muted">
              <p>Select a document to preview it here.</p>
            </div>
          ) : (
            <Preview
              doc={selected}
              canDelete={me.data?.role === "admin"}
              menuOpen={menuOpen}
              onToggleMenu={() => setMenuOpen((v) => !v)}
              onDelete={() => remove.mutate(selected.id)}
              deleting={remove.isPending}
            />
          )}
        </aside>
      </div>
    </div>
  );
}

function Preview(props: {
  doc: Document;
  canDelete: boolean;
  menuOpen: boolean;
  onToggleMenu: () => void;
  onDelete: () => void;
  deleting: boolean;
}) {
  const { doc, canDelete, menuOpen, onToggleMenu, onDelete, deleting } = props;
  const [confirming, setConfirming] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  const versions = useQuery({
    queryKey: ["versions", doc.id],
    queryFn: () => docsApi.versions(doc.id),
  });

  // Minted per selection, not per list — a presigned URL is live the
  // moment it exists, so it is only ever created for the one document the
  // user actually opened.
  const inline = useQuery({
    queryKey: ["inline", doc.id],
    queryFn: () => docsApi.downloadUrl(doc.id, { inline: true }),
    enabled: PREVIEWABLE.test(doc.mime_type ?? ""),
    staleTime: 2 * 60 * 1000,
  });

  useEffect(() => setConfirming(false), [doc.id]);

  useEffect(() => {
    if (!menuOpen) return;
    function away(e: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) onToggleMenu();
    }
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [menuOpen, onToggleMenu]);

  async function download(version?: number) {
    const { url } = await docsApi.downloadUrl(doc.id, { version });
    window.open(absoluteUrl(url), "_blank");
  }

  return (
    <>
      <div className="preview__head">
        <div className="preview__title">
          <h2>{doc.file_name}</h2>
          <span className="muted">
            {doc.section_name}
            {doc.version_number != null && ` · version ${doc.version_number}`}
          </span>
        </div>
        <button type="button" className="btn btn--secondary" onClick={() => download()}>
          Download
        </button>
        <div className="preview__menu" ref={menuRef}>
          <button
            type="button"
            className="btn btn--secondary btn--icon"
            aria-label="More actions"
            aria-expanded={menuOpen}
            onClick={onToggleMenu}
          >
            ⋯
          </button>
          {menuOpen && (
            <div className="menu" role="menu">
              <button type="button" role="menuitem" onClick={() => download()}>
                Download current version
              </button>
              {canDelete ? (
                confirming ? (
                  <button
                    type="button"
                    role="menuitem"
                    className="menu__danger"
                    disabled={deleting}
                    onClick={onDelete}
                  >
                    {deleting ? "Deleting…" : "Confirm delete"}
                  </button>
                ) : (
                  <button
                    type="button"
                    role="menuitem"
                    className="menu__danger"
                    onClick={() => setConfirming(true)}
                  >
                    Delete document
                  </button>
                )
              ) : (
                // Shown rather than hidden: a blank space would read as a
                // missing feature. The API refuses this for anyone but an
                // admin regardless of what is drawn here.
                <span className="menu__note">Only an administrator can delete</span>
              )}
            </div>
          )}
        </div>
      </div>

      {confirming && canDelete && (
        <p className="preview__warn">
          Deleting keeps the file for about 30 days before it is destroyed.
          Every version goes with it.
        </p>
      )}

      <div className="preview__pane">
        {inline.data ? (
          <iframe
            title={`Preview of ${doc.file_name}`}
            src={absoluteUrl(inline.data.url)}
            // Text is sandboxed to an opaque origin; a PDF is not, because
            // the sandbox attribute disables the browser's built-in PDF
            // viewer and a blank pane is worse than no pane. What keeps
            // that safe is upstream: text/html is not previewable at all,
            // and the content route sends X-Content-Type-Options: nosniff
            // so a mislabelled file cannot be sniffed into a page.
            sandbox={doc.mime_type?.startsWith("text/") ? "" : undefined}
            // A plain-text document otherwise renders in the browser's own
            // dark default, which looks like a different application.
            style={{ colorScheme: "light" }}
          />
        ) : inline.isPending && PREVIEWABLE.test(doc.mime_type ?? "") ? (
          <p className="pad muted">Opening…</p>
        ) : (
          <div className="preview__nopreview muted">
            <p>No preview for this file type.</p>
            <p>{doc.mime_type ?? "unknown type"} · {bytes(doc.size_bytes)}</p>
          </div>
        )}
      </div>

      <div className="preview__versions">
        <h3 className="section-label">Version history</h3>
        {versions.isPending && <p className="muted">Loading…</p>}
        {versions.data?.map((v) => (
          <div key={v.id} className="ver">
            <span className="ver__n">v{v.version_number}</span>
            <span className="ver__meta">
              {bytes(v.size_bytes)}
              {v.uploaded_at && ` · ${new Date(v.uploaded_at).toLocaleDateString()}`}
            </span>
            <button type="button" className="ver__get" onClick={() => download(v.version_number)}>
              Download
            </button>
          </div>
        ))}
        <p className="muted preview__note">
          A re-upload adds a version. Nothing is ever replaced, so every
          earlier file stays downloadable.
        </p>
      </div>
    </>
  );
}
