import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { matters as mattersApi } from "../api/endpoints";

export function Home() {
  const briefs = useQuery({ queryKey: ["matters"], queryFn: () => mattersApi.list({ limit: 50 }) });

  const today = new Date().toLocaleDateString("en-IN", {
    weekday: "long",
    day: "numeric",
    month: "long",
  });

  return (
    <div className="overview">
      <header className="overview__head">
        <h1>{today}</h1>
      </header>

      {/* The slot is reserved rather than hidden: when the sync ships, the
          hearings land here. An empty widget would teach people to ignore
          this spot; saying what is missing does not. */}
      <section className="card panel" style={{ marginBottom: "var(--s-4)" }}>
        <div className="panel__head">
          <h2 className="section-label">Upcoming hearings</h2>
          <span className="chip chip--warn">Not connected</span>
        </div>
        <div className="panel__body panel__body--empty">
          <p>
            Hearing dates and daily orders sync from a third-party eCourts
            aggregator. None is configured yet, so briefs are added and
            maintained by hand.
          </p>
        </div>
      </section>

      <p className="section-label" style={{ marginBottom: "var(--s-2)" }}>
        Recent briefs
      </p>

      {briefs.isPending && <p className="muted">Loading…</p>}
      {briefs.isError && <p className="muted">Could not load briefs.</p>}

      {briefs.data?.length === 0 && (
        <div className="card" style={{ padding: "var(--s-6)", textAlign: "center" }}>
          <p style={{ fontWeight: 600, marginBottom: 6 }}>No briefs yet</p>
          <p className="muted" style={{ marginBottom: "var(--s-4)" }}>
            A brief needs a number and a title. Everything else is optional.
          </p>
          <Link to="/briefs/new" className="btn btn--primary">
            Add your first brief
          </Link>
        </div>
      )}

      <div style={{ display: "flex", flexDirection: "column", gap: "var(--s-2)" }}>
        {briefs.data?.map((m) => (
          <Link
            key={m.id}
            to={`/briefs/${m.id}`}
            className="card"
            style={{
              display: "flex",
              flexWrap: "wrap",
              alignItems: "center",
              gap: "var(--s-3)",
              padding: "14px var(--s-4)",
              color: "inherit",
            }}
          >
            <span style={{ flex: "1 1 240px", minWidth: 0 }}>
              <span
                style={{
                  display: "block",
                  fontSize: "14px",
                  fontWeight: 600,
                  letterSpacing: "-0.01em",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {m.short_title}
              </span>
              <span
                style={{
                  display: "block",
                  marginTop: 3,
                  fontSize: "var(--t-sm)",
                  color: "var(--text-muted)",
                }}
              >
                Brief {m.matter_number}
                {m.cnr && ` · ${m.cnr}`}
              </span>
            </span>
            <span className={m.matter_type === "litigation" ? "chip chip--accent" : "chip"}>
              {m.matter_type === "litigation" ? "Litigation" : "Non-litigation"}
            </span>
          </Link>
        ))}
      </div>
    </div>
  );
}
