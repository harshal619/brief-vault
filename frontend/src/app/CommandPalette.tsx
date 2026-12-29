import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { documents as docsApi, matters as mattersApi } from "../api/endpoints";
import "./CommandPalette.css";

/** Search over everything the firm can see, briefs and documents together.
 *
 *  Two halves, as the schema has them: briefs match by title or Brief No.
 *  through a trigram index, documents by file name OR extracted content.
 *  A result says which it was, because with OCR off a scanned brief can
 *  only ever match by name and a lawyer should know that is what happened.
 */
export function CommandPalette(props: { open: boolean; onClose: () => void }) {
  const { open, onClose } = props;
  const navigate = useNavigate();
  const [raw, setRaw] = useState("");
  const [q, setQ] = useState("");
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  // Debounced: each keystroke would otherwise be a trigram scan and a
  // full-text query against every document in the firm.
  useEffect(() => {
    const t = setTimeout(() => setQ(raw.trim()), 180);
    return () => clearTimeout(t);
  }, [raw]);

  useEffect(() => {
    if (open) {
      setRaw("");
      setQ("");
      setCursor(0);
      inputRef.current?.focus();
    }
  }, [open]);

  const enabled = open && q.length >= 2;

  const briefs = useQuery({
    queryKey: ["palette-briefs", q],
    queryFn: () => mattersApi.list({ q, limit: 6 }),
    enabled,
  });
  const docs = useQuery({
    queryKey: ["palette-docs", q],
    queryFn: () => docsApi.search(q),
    enabled,
  });

  type Item = { key: string; to: string; title: string; meta: string; kind: string };

  const items = useMemo<Item[]>(() => {
    const out: Item[] = [];
    for (const b of briefs.data ?? [])
      out.push({
        key: `b-${b.id}`,
        to: `/briefs/${b.id}`,
        title: b.short_title,
        meta: `Brief ${b.matter_number}`,
        kind: "Brief",
      });
    for (const d of (docs.data ?? []).slice(0, 8))
      out.push({
        key: `d-${d.id}`,
        to: `/briefs/${d.matter_id}/documents`,
        title: d.file_name,
        meta: `${d.section_name} · matched by ${d.matched}`,
        kind: "Document",
      });
    return out;
  }, [briefs.data, docs.data]);

  useEffect(() => setCursor(0), [items.length]);

  if (!open) return null;

  function go(item: Item) {
    navigate(item.to);
    onClose();
  }

  function onKey(e: React.KeyboardEvent) {
    if (e.key === "Escape") return onClose();
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setCursor((c) => Math.min(c + 1, Math.max(items.length - 1, 0)));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setCursor((c) => Math.max(c - 1, 0));
    } else if (e.key === "Enter" && items[cursor]) {
      e.preventDefault();
      go(items[cursor]);
    }
  }

  const searching = enabled && (briefs.isPending || docs.isPending);

  return (
    <div className="palette__scrim" onMouseDown={onClose} role="presentation">
      <div
        className="palette"
        role="dialog"
        aria-modal="true"
        aria-label="Search"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <input
          ref={inputRef}
          className="palette__input"
          type="text"
          placeholder="Search briefs and documents…"
          value={raw}
          onChange={(e) => setRaw(e.target.value)}
          onKeyDown={onKey}
        />

        <div className="palette__results">
          {!enabled && (
            <p className="palette__hint">
              Type at least two characters. Briefs match on title and Brief
              No.; documents on file name, and on their text where there is
              any to read.
            </p>
          )}
          {searching && <p className="palette__hint">Searching…</p>}
          {enabled && !searching && items.length === 0 && (
            <p className="palette__hint">Nothing matches “{q}”.</p>
          )}

          {items.map((it, i) => (
            <button
              key={it.key}
              type="button"
              className={`palette__item${i === cursor ? " palette__item--on" : ""}`}
              onMouseEnter={() => setCursor(i)}
              onClick={() => go(it)}
            >
              <span className="palette__kind">{it.kind}</span>
              <span className="palette__text">
                <span className="palette__title">{it.title}</span>
                <span className="palette__meta">{it.meta}</span>
              </span>
            </button>
          ))}
        </div>

        <footer className="palette__foot">
          <kbd>↑</kbd>
          <kbd>↓</kbd> to move <kbd>↵</kbd> to open <kbd>esc</kbd> to close
        </footer>
      </div>
    </div>
  );
}
