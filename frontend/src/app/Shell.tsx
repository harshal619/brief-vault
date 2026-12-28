import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { matters as mattersApi } from "../api/endpoints";
import { useAuth } from "../auth/AuthContext";
import { Wordmark } from "./Wordmark";
import "./Shell.css";

/** Relative time, in the words a lawyer would use. */
function when(iso: string | null): string {
  if (!iso) return "";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 7) return `${days} days ago`;
  if (days < 14) return "last week";
  return new Date(iso).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
  });
}

export function Shell() {
  const { signOut } = useAuth();
  const navigate = useNavigate();

  // Flat, most recently opened first. There is no client entity to nest
  // under, so search carries more of the navigation than it would in a tree.
  const briefs = useQuery({
    queryKey: ["matters"],
    queryFn: () => mattersApi.list(50),
  });

  return (
    <div className="shell">
      <header className="topbar">
        <Wordmark />
        <button
          type="button"
          className="topbar__search"
          onClick={() => navigate("/search")}
        >
          <svg
            width="15"
            height="15"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <span>Search briefs and documents…</span>
          <kbd>⌘K</kbd>
        </button>
        <button type="button" className="btn btn--secondary" onClick={signOut}>
          Sign out
        </button>
      </header>

      <div className="shell__body">
        <nav className="sidebar" aria-label="Briefs">
          <NavLink to="/" end className="sidebar__link">
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z" />
            </svg>
            Home
          </NavLink>

          <NavLink to="/briefs/new" className="sidebar__new btn btn--primary">
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.4"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <path d="M12 5v14" />
              <path d="M5 12h14" />
            </svg>
            New brief
          </NavLink>

          <p className="section-label sidebar__heading">Recent briefs</p>

          {briefs.isPending && <p className="sidebar__note">Loading…</p>}

          {briefs.isError && (
            <p className="sidebar__note sidebar__note--error">
              Could not load briefs.
            </p>
          )}

          {briefs.data?.length === 0 && (
            <p className="sidebar__note">
              No briefs yet. <NavLink to="/briefs/new">Add the first one.</NavLink>
            </p>
          )}

          {briefs.data?.map((m) => (
            <NavLink
              key={m.id}
              to={`/briefs/${m.id}`}
              className={({ isActive }) =>
                `sidebar__brief${isActive ? " sidebar__brief--active" : ""}`
              }
            >
              <span className="sidebar__brief-title">{m.short_title}</span>
              <span className="sidebar__brief-sub">
                Brief {m.matter_number}
                {m.opened_date && ` · ${when(m.opened_date)}`}
              </span>
            </NavLink>
          ))}
        </nav>

        <main className="shell__main">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
