import { useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { documents as docsApi, matters as mattersApi } from "../api/endpoints";
import "./Upload.css";

type Mode = "new" | "version";

function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

/** What we can say about a file before it is uploaded. Whether a PDF
 *  really carries a text layer is only known after extraction runs, so
 *  this is deliberately hedged rather than stated. */
function note(f: File): string {
  if (f.type === "application/pdf") return "PDF · searchable only if it has a text layer";
  if (f.name.endsWith(".docx")) return "Text will be extracted";
  if (f.type.startsWith("image/")) return "Image · findable by name, not by content";
  return "Findable by name";
}

export function Upload() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);

  const [mode, setMode] = useState<Mode>("new");
  const [section, setSection] = useState<string>("");
  const [replaces, setReplaces] = useState<string>("");
  const [queue, setQueue] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [done, setDone] = useState(0);

  const sections = useQuery({
    queryKey: ["sections", id],
    queryFn: () => mattersApi.sections(id),
  });
  const existing = useQuery({
    queryKey: ["documents", id, "__all__"],
    queryFn: () => docsApi.list(id),
  });

  const chosenSection = section || sections.data?.[0] || "";

  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      // One request per file — the API takes a single file, and uploading
      // in sequence keeps a 20MB queue from opening six sockets at once.
      setDone(0);
      for (const file of files) {
        await docsApi.upload({
          matterId: id,
          sectionName: chosenSection,
          file,
          documentId: mode === "version" ? replaces : undefined,
        });
        setDone((n) => n + 1);
      }
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["documents", id] });
      qc.invalidateQueries({ queryKey: ["sections", id] });
      navigate(`/briefs/${id}`);
    },
  });

  function add(files: FileList | null) {
    if (!files) return;
    setQueue((q) => [...q, ...Array.from(files)]);
  }

  const versionTarget = existing.data?.find((d) => d.id === replaces);
  const canUpload =
    queue.length > 0 &&
    chosenSection &&
    (mode === "new" || (replaces && queue.length === 1));

  return (
    <div className="upload">
      <header className="briefform__bar">
        <button
          type="button"
          className="iconbtn"
          aria-label="Back to the brief"
          onClick={() => navigate(`/briefs/${id}`)}
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m15 6-6 6 6 6" /></svg>
        </button>
        <div className="briefform__title">
          <h1>Add documents</h1>
          <p>
            {upload.isPending
              ? `Uploading ${done + 1} of ${queue.length}…`
              : "Filed under the section you choose"}
          </p>
        </div>
        <button
          type="button"
          className="btn btn--secondary"
          onClick={() => navigate(`/briefs/${id}`)}
        >
          Cancel
        </button>
        <button
          type="button"
          className="btn btn--primary"
          disabled={!canUpload || upload.isPending}
          onClick={() => upload.mutate(queue)}
        >
          {upload.isPending
            ? "Uploading…"
            : queue.length
              ? `Upload ${queue.length} file${queue.length > 1 ? "s" : ""}`
              : "Upload"}
        </button>
      </header>

      <div className="upload__body">
        <section className="card upload__card">
          <div className="upload__row">
            <div>
              <label htmlFor="section">Section</label>
              <select
                id="section"
                value={chosenSection}
                onChange={(e) => setSection(e.target.value)}
              >
                {sections.data?.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="mode">These files are</label>
              <select
                id="mode"
                value={mode}
                onChange={(e) => {
                  setMode(e.target.value as Mode);
                  setReplaces("");
                }}
              >
                <option value="new">New documents</option>
                <option value="version">A new version of an existing document</option>
              </select>
            </div>
          </div>

          {mode === "version" && (
            <div className="upload__version">
              <label htmlFor="replaces">Replaces</label>
              <select
                id="replaces"
                value={replaces}
                onChange={(e) => setReplaces(e.target.value)}
              >
                <option value="">Choose a document…</option>
                {existing.data?.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.file_name} — {d.section_name}
                  </option>
                ))}
              </select>
              {/* The strongest rule in the schema, and the one a user would
                  otherwise assume the opposite of. */}
              <p className="upload__hint">
                The existing file is <strong>not</strong> replaced. It gains a new
                version, and every earlier one stays downloadable.
              </p>
              {queue.length > 1 && (
                <p className="form-error" role="alert">
                  A new version replaces one document, so choose a single file.
                </p>
              )}
            </div>
          )}
        </section>

        <section className="card upload__card">
          <div
            className={`dropzone${dragging ? " dropzone--over" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              add(e.dataTransfer.files);
            }}
          >
            <span className="dropzone__glyph" aria-hidden="true">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 16V4" /><path d="m7 9 5-5 5 5" /><path d="M5 20h14" /></svg>
            </span>
            <p className="dropzone__lead">
              Drop files, or{" "}
              <button type="button" className="linkish" onClick={() => inputRef.current?.click()}>
                browse
              </button>
            </p>
            <p className="dropzone__sub">
              PDF, DOCX, images · up to 100 MB each · several at once
            </p>
            <input
              ref={inputRef}
              type="file"
              multiple={mode === "new"}
              className="visually-hidden"
              onChange={(e) => {
                add(e.target.files);
                e.target.value = "";
              }}
            />
          </div>

          {queue.length > 0 && (
            <ul className="queue">
              {queue.map((f, i) => (
                <li key={`${f.name}-${i}`} className="queue__item">
                  <span className="doc__icon" aria-hidden="true">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" /><path d="M14 3v5h5" /></svg>
                  </span>
                  <span className="queue__text">
                    <span className="queue__name">{f.name}</span>
                    <span className="queue__meta">
                      {bytes(f.size)} · {note(f)}
                    </span>
                  </span>
                  <button
                    type="button"
                    className="doc__action"
                    aria-label={`Remove ${f.name}`}
                    disabled={upload.isPending}
                    onClick={() => setQueue((q) => q.filter((_, n) => n !== i))}
                  >
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M18 6 6 18" /><path d="m6 6 12 12" /></svg>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        {upload.isError && (
          <p className="form-error" role="alert">
            {upload.error instanceof ApiError
              ? upload.error.message
              : "Upload failed."}
            {done > 0 && ` ${done} file(s) were uploaded before this.`}
          </p>
        )}

        <p className="upload__foot">
          {mode === "version" && versionTarget
            ? `${versionTarget.file_name} will gain a new version.`
            : "Text is pulled out in the background after upload, so you do not wait for it. Scanned files without a text layer stay findable by name."}
        </p>
      </div>
    </div>
  );
}
