"""Platform administration, for the founder. Run on the server:

    python -m app.admin tenants list
    python -m app.admin tenants storage
    python -m app.admin fields add <tenant> --name "Court fee" --type number
    python -m app.admin jobs failed

Deliberately a CLI and **not** routes in the API. A platform admin has to
read across tenants, and the only way to do that over HTTP would be a path
that bypasses tenant context behind a JWT claim — i.e. behind application
logic, which is exactly what RLS exists so as not to trust. One bug there
and the isolation the whole design rests on is gone. A CLI has no network
surface and no auth to get wrong.

It connects as the OWNER, like the job worker, because it legitimately
works across tenants.

SCOPING, and this is the part that bites: every tenant-scoped query here
sets tenant context AND carries an explicit `tenant_id` predicate. Both,
deliberately.

FORCE ROW LEVEL SECURITY binds a table's owner — but NOT a superuser, who
bypasses RLS whatever the policies say. In production `lawit_owner` is an
ordinary role (RDS never grants a real superuser), so RLS would scope these
reads. On a local cluster the owner is usually `postgres`, which is a
superuser, and RLS scopes nothing at all.

So a CLI that leaned on RLS alone would work in production and silently
operate across every tenant in development — and `fields remove` would
delete matching rows from every firm on the platform. The explicit
predicate is what actually scopes the query; the context is the backstop.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from app.config import get_settings
from app.models import FieldType, MatterType

settings = get_settings()


def _engine() -> Engine:
    return create_engine(settings.migration_database_url, pool_pre_ping=True)


@contextmanager
def _as_tenant(engine: Engine, tenant_id: UUID) -> Iterator[Session]:
    """A session scoped to one tenant — same SET LOCAL discipline as a
    request, because FORCE RLS binds the owner too."""
    with Session(engine) as session:
        session.execute(
            text("SELECT set_config('app.current_tenant', :t, true)"),
            {"t": str(tenant_id)},
        )
        yield session


def _tenants(engine: Engine) -> list[tuple[UUID, str]]:
    """`tenants` has no RLS — it is the root of the hierarchy — so this one
    table reads without context."""
    with Session(engine) as s:
        return [
            (r.id, r.name)
            for r in s.execute(
                text("SELECT id, name FROM tenants ORDER BY created_at")
            )
        ]


def _resolve(engine: Engine, needle: str) -> tuple[UUID, str]:
    """Find a tenant by id, id prefix, or part of its name."""
    rows = _tenants(engine)
    exact = [r for r in rows if str(r[0]) == needle]
    if exact:
        return exact[0]
    matches = [
        r
        for r in rows
        if str(r[0]).startswith(needle.lower()) or needle.lower() in r[1].lower()
    ]
    if not matches:
        sys.exit(f"No tenant matches {needle!r}. Try: tenants list")
    if len(matches) > 1:
        names = ", ".join(f"{n} ({str(i)[:8]})" for i, n in matches)
        sys.exit(f"{needle!r} matches several tenants: {names}")
    return matches[0]


def _table(rows: list[list[str]], headers: list[str]) -> None:
    if not rows:
        print("(none)")
        return
    widths = [
        max(len(headers[i]), max(len(r[i]) for r in rows)) for i in range(len(headers))
    ]
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    print(line)
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(str(c).ljust(widths[i]) for i, c in enumerate(r)))


def _mb(n: int) -> str:
    if n < 1024**2:
        return f"{n / 1024:.0f} KB"
    if n < 1024**3:
        return f"{n / 1024**2:.1f} MB"
    return f"{n / 1024**3:.2f} GB"


# -- tenants ---------------------------------------------------------------


def cmd_tenants_list(args: argparse.Namespace) -> None:
    engine = _engine()
    rows = []
    for tid, name in _tenants(engine):
        # Users is ENABLE but not FORCE, so the owner reads it directly.
        with Session(engine) as s:
            users = s.execute(
                text("SELECT count(*) FROM users WHERE tenant_id = :t"), {"t": tid}
            ).scalar()
        # Matters is FORCEd — context required.
        with _as_tenant(engine, tid) as s:
            matters = s.execute(
                text("SELECT count(*) FROM matters WHERE tenant_id = :t"), {"t": tid}
            ).scalar()
            docs = s.execute(
                text("""
                    SELECT count(*) FROM documents
                     WHERE tenant_id = :t AND NOT is_deleted
                """),
                {"t": tid},
            ).scalar()
        rows.append([str(tid)[:8], name, str(users), str(matters), str(docs)])
    _table(rows, ["id", "firm", "users", "briefs", "docs"])


def cmd_tenants_storage(args: argparse.Namespace) -> None:
    """What each firm is actually storing.

    This is the number the storage-quota decision rests on — see the cost
    model in architecture-decisions.md. Deleted documents still count:
    their bytes survive the ~30-day recovery window.
    """
    engine = _engine()
    rows, total = [], 0
    for tid, name in _tenants(engine):
        with _as_tenant(engine, tid) as s:
            live = s.execute(
                text("""
                    SELECT coalesce(sum(v.size_bytes), 0)
                      FROM document_versions v
                      JOIN documents d ON d.id = v.document_id
                     WHERE v.tenant_id = :t AND NOT d.is_deleted
                """),
                {"t": tid},
            ).scalar()
            pending = s.execute(
                text("""
                    SELECT coalesce(sum(v.size_bytes), 0)
                      FROM document_versions v
                      JOIN documents d ON d.id = v.document_id
                     WHERE v.tenant_id = :t AND d.is_deleted
                """),
                {"t": tid},
            ).scalar()
        total += live + pending
        rows.append([name, _mb(live), _mb(pending), _mb(live + pending)])
    _table(rows, ["firm", "live", "awaiting purge", "total"])
    print(f"\nAll firms: {_mb(total)}")


# -- field definitions -----------------------------------------------------


def cmd_fields_list(args: argparse.Namespace) -> None:
    engine = _engine()
    tid, name = _resolve(engine, args.tenant)
    with _as_tenant(engine, tid) as s:
        rows = [
            [r.matter_type, r.field_name, r.field_type, "yes" if r.is_required else ""]
            for r in s.execute(
                text("""
                    SELECT matter_type, field_name, field_type, is_required
                      FROM field_definitions WHERE tenant_id = :t
                     ORDER BY matter_type, sort_order
                """),
                {"t": tid},
            )
        ]
    print(f"{name}\n")
    _table(rows, ["matter type", "field", "type", "required"])


def cmd_fields_add(args: argparse.Namespace) -> None:
    """Add a custom field for one firm.

    This is the escape hatch CLAUDE.md describes as "configured manually by
    the founder" — until now that meant writing SQL by hand.
    """
    engine = _engine()
    tid, name = _resolve(engine, args.tenant)
    with _as_tenant(engine, tid) as s:
        s.execute(
            text("""
                INSERT INTO field_definitions
                    (tenant_id, matter_type, field_name, field_type,
                     is_required, sort_order)
                VALUES (:t, :mt, :fn, :ft, :req, :sort)
            """),
            {
                "t": tid,
                "mt": args.matter_type,
                "fn": args.name,
                "ft": args.type,
                "req": args.required,
                "sort": args.sort,
            },
        )
        s.commit()
    print(f"Added {args.name!r} ({args.type}) to {name} for {args.matter_type}.")


def cmd_fields_remove(args: argparse.Namespace) -> None:
    engine = _engine()
    tid, name = _resolve(engine, args.tenant)
    with _as_tenant(engine, tid) as s:
        n = s.execute(
            text("""
                DELETE FROM field_definitions
                 WHERE tenant_id = :t AND field_name = :fn AND matter_type = :mt
            """),
            {"t": tid, "fn": args.name, "mt": args.matter_type},
        ).rowcount
        s.commit()
    # Values already stored in matters.custom_fields are untouched — the
    # definition only drives validation and the form.
    print(
        f"Removed {n} definition(s) from {name}. "
        "Values already in custom_fields are left alone."
    )


# -- jobs ------------------------------------------------------------------


def cmd_jobs_failed(args: argparse.Namespace) -> None:
    """Jobs that gave up. A stuck extraction is otherwise invisible to
    everyone, including the lawyer whose document is not searchable."""
    with Session(_engine()) as s:
        rows = [
            [str(r.id)[:8], r.job_type, str(r.attempts), (r.last_error or "")[:70]]
            for r in s.execute(
                text("""
                    SELECT id, job_type, attempts, last_error FROM jobs
                     WHERE status = 'failed' ORDER BY updated_at DESC LIMIT :n
                """),
                {"n": args.limit},
            )
        ]
    _table(rows, ["id", "type", "tries", "last error"])


def cmd_jobs_stuck(args: argparse.Namespace) -> None:
    """Claimed by a worker that then died. The reaper in the worker loop
    sweeps these, but only while a worker is running."""
    with Session(_engine()) as s:
        rows = [
            [str(r.id)[:8], r.job_type, str(r.locked_at)]
            for r in s.execute(
                text("""
                    SELECT id, job_type, locked_at FROM jobs
                     WHERE status = 'processing'
                       AND locked_at < now() - interval '15 minutes'
                     ORDER BY locked_at
                """)
            )
        ]
    _table(rows, ["id", "type", "locked since"])


def cmd_jobs_retry(args: argparse.Namespace) -> None:
    with Session(_engine()) as s:
        n = s.execute(
            text("""
                UPDATE jobs SET status = 'pending', attempts = 0,
                                locked_at = NULL, last_error = NULL
                 WHERE id::text LIKE :p AND status IN ('failed', 'processing')
            """),
            {"p": f"{args.job_id}%"},
        ).rowcount
        s.commit()
    print(f"Requeued {n} job(s).")


# -- users -----------------------------------------------------------------


def cmd_users_list(args: argparse.Namespace) -> None:
    engine = _engine()
    tid, name = _resolve(engine, args.tenant)
    with Session(engine) as s:
        rows = [
            [r.email, r.full_name, r.role, "" if r.is_active else "disabled"]
            for r in s.execute(
                text("""
                    SELECT email, full_name, role, is_active FROM users
                     WHERE tenant_id = :t ORDER BY created_at
                """),
                {"t": tid},
            )
        ]
    print(f"{name}\n")
    _table(rows, ["email", "name", "role", ""])


def cmd_users_set_active(args: argparse.Namespace) -> None:
    """Disabling a user stops new logins. It does NOT revoke a token they
    already hold — there is no revocation, so an active session survives
    until it expires (up to 12 hours)."""
    with Session(_engine()) as s:
        n = s.execute(
            text("UPDATE users SET is_active = :a WHERE email = :e"),
            {"a": args.active, "e": args.email},
        ).rowcount
        s.commit()
    if not n:
        sys.exit(f"No user with email {args.email!r}.")
    state = "enabled" if args.active else "disabled"
    print(f"{args.email} {state}.")
    if not args.active:
        print("Any token they already hold stays valid until it expires.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m app.admin", description="Platform administration."
    )
    sub = p.add_subparsers(dest="group", required=True)

    t = sub.add_parser("tenants", help="firms on the platform").add_subparsers(
        dest="cmd", required=True
    )
    t.add_parser("list", help="every firm, with counts").set_defaults(
        fn=cmd_tenants_list
    )
    t.add_parser("storage", help="what each firm is storing").set_defaults(
        fn=cmd_tenants_storage
    )

    f = sub.add_parser("fields", help="per-firm custom fields").add_subparsers(
        dest="cmd", required=True
    )
    fl = f.add_parser("list")
    fl.add_argument("tenant")
    fl.set_defaults(fn=cmd_fields_list)

    fa = f.add_parser("add")
    fa.add_argument("tenant")
    fa.add_argument("--name", required=True)
    fa.add_argument("--type", required=True, choices=[e.value for e in FieldType])
    fa.add_argument(
        "--matter-type", default=MatterType.litigation.value,
        choices=[e.value for e in MatterType], dest="matter_type",
    )
    fa.add_argument("--required", action="store_true")
    fa.add_argument("--sort", type=int, default=0)
    fa.set_defaults(fn=cmd_fields_add)

    fr = f.add_parser("remove")
    fr.add_argument("tenant")
    fr.add_argument("--name", required=True)
    fr.add_argument(
        "--matter-type", default=MatterType.litigation.value,
        choices=[e.value for e in MatterType], dest="matter_type",
    )
    fr.set_defaults(fn=cmd_fields_remove)

    j = sub.add_parser("jobs", help="background queue").add_subparsers(
        dest="cmd", required=True
    )
    jf = j.add_parser("failed")
    jf.add_argument("--limit", type=int, default=20)
    jf.set_defaults(fn=cmd_jobs_failed)
    j.add_parser("stuck").set_defaults(fn=cmd_jobs_stuck)
    jr = j.add_parser("retry")
    jr.add_argument("job_id", help="full id or a prefix")
    jr.set_defaults(fn=cmd_jobs_retry)

    u = sub.add_parser("users", help="people inside a firm").add_subparsers(
        dest="cmd", required=True
    )
    ul = u.add_parser("list")
    ul.add_argument("tenant")
    ul.set_defaults(fn=cmd_users_list)
    ud = u.add_parser("disable")
    ud.add_argument("email")
    ud.set_defaults(fn=cmd_users_set_active, active=False)
    ue = u.add_parser("enable")
    ue.add_argument("email")
    ue.set_defaults(fn=cmd_users_set_active, active=True)

    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
