# Law-IT

Multi-tenant document & matter management for Indian solo/small-firm lawyers.
Documents attached to the **brief** they belong to, alongside that brief's
court record — numbers, parties, hearings and orders. Not generic folders.

Read [CLAUDE.md](CLAUDE.md) for the non-negotiable rules and
[architecture-decisions.md](architecture-decisions.md) for why they exist.
[schema.sql](schema.sql) is a readable reference for the database — the
SQLModel classes in `app/models.py` are the source of truth.

---

## Running it locally

**Requires** PostgreSQL 15+, Python 3.12+, Node 20+. There is no Docker
dependency, and that is deliberate — see the packaging decision in the
architecture doc.

### First time only

**1 · A Postgres cluster in your own user space.** No installer service, no
admin rights, no password. Delete the folder to undo it.

```bash
initdb -D .pgdata -U postgres --auth=trust --encoding=UTF8
```

**2 · Start it on port 5433**, away from any default install.

```bash
pg_ctl -D .pgdata -o "-p 5433" -l .pgdata/server.log start
```

**3 · Database and extensions.** All three are contrib extensions bundled
with Postgres; none needs compiling.

```bash
psql -h 127.0.0.1 -p 5433 -U postgres -c "CREATE DATABASE lawit"
```

The extensions (`pgcrypto`, `citext`, `pg_trgm`) are created by the first
migration, so there is nothing to run by hand here.

**4 · Backend dependencies.**

```bash
python -m venv .venv && ./.venv/Scripts/python -m pip install -e ".[dev]"
```

**5 · Schema, then roles — in that order**, because the roles script grants
on tables that have to exist first.

```bash
./.venv/Scripts/python -m alembic upgrade head
```

```bash
psql -h 127.0.0.1 -p 5433 -U postgres -d lawit -f scripts/bootstrap_roles.sql
```

**6 · Environment files.** Both are committed as `.env.example` and contain
no secrets.

```bash
cp .env.example .env && cp frontend/.env.example frontend/.env
```

**7 · Frontend dependencies.**

```bash
npm --prefix frontend install
```

### Every day

Three things, in this order. Postgres does not survive a reboot, and the
backend will hang rather than fail cleanly if it is down.

```bash
pg_ctl -D .pgdata -o "-p 5433" -l .pgdata/server.log start
```

```bash
./.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
```

```bash
npm --prefix frontend run dev
```

| | |
|---|---|
| App | http://localhost:5173 |
| API docs | http://127.0.0.1:8000/docs |
| Readiness (checks the database) | http://127.0.0.1:8000/ready |

Stop Postgres with `pg_ctl -D .pgdata stop`. Your data stays.

### Getting an account

There is no seed user — registration is self-serve, so make one through the
app at **http://localhost:5173**, or from the command line:

```bash
curl -s -X POST http://127.0.0.1:8000/v1/auth/register -H "Content-Type: application/json" -d '{"firm_name":"Test Chambers","full_name":"Your Name","email":"you@example.in","password":"a-reasonably-long-passphrase"}'
```

Passwords need 10 characters and at most 72 **bytes** — that is bcrypt's
ceiling, and Devanagari hits it at 24 characters.

Registration creates an **admin**. Everyone else joins by invitation:
**People** in the sidebar, create one, and send the link yourself — we do
not send email yet. The link works once and lasts seven days, the invitee
picks their own password, and the default role is advocate, not admin.

Your account survives a test run — the suite has its own database.

### Tests

**They do not touch your development database.** The suite builds and uses
`lawit_test`, creating it, migrating it and granting on it on first run —
so `pytest` works on a clean checkout with nothing but a running Postgres.
It truncates every table between cases, which is why it needs a database
of its own. Point it somewhere else with `TEST_DATABASE_URL`; it refuses
any database whose name does not end in `_test`.

A test database is disposable, so if migrations cannot be applied to it,
it is dropped and rebuilt rather than reported — you should never have to
repair a database by hand before running the suite.

They run against the real Postgres above, never a mock, because RLS does
not exist outside Postgres and a mocked session makes every isolation test
pass for the wrong reason. They truncate and reseed as they go, so expect
your own test data to disappear.

```bash
./.venv/Scripts/python -m pytest
```

### Administering the platform

Tenants, custom fields, jobs and users are managed from a CLI rather than
API routes — anything reading across tenants would need a path that
bypasses tenant context, which is the one thing RLS exists not to trust.

```bash
./.venv/Scripts/python -m app.admin tenants list
```

```bash
./.venv/Scripts/python -m app.admin tenants storage
```

```bash
./.venv/Scripts/python -m app.admin jobs failed
```

`python -m app.admin --help` lists the rest.

### When something is wrong

**Everything hangs, or the backend never becomes ready.** Postgres is
almost certainly down — it stops when the machine sleeps or restarts. The
client retries rather than failing fast, so it looks like a hang.

```bash
psql -h 127.0.0.1 -p 5433 -U postgres -d lawit -c "select 'up'"
```

**`vite build` fails with "Cannot find native binding".** A known npm bug
with optional dependencies. Install the platform binding for your machine
explicitly:

```bash
npm --prefix frontend install -D @rolldown/binding-win32-x64-msvc
```

**The app loads but every request fails.** Check `VITE_API_URL` in
`frontend/.env` matches where uvicorn is listening, and that the origin is
in `cors_origins` in `app/config.py`.

---

## Layout

| Path | What it holds |
|---|---|
| `app/db.py` | Engine and **the only place tenant context is set**. Nothing else opens a session. |
| `app/models.py` | All 13 tables. Composite `(tenant_id, parent_id)` FKs throughout. |
| `app/deps.py` | Identity from the token, and the tenant-scoped session every endpoint receives. |
| `app/services/` | All business logic. Raises domain exceptions; imports no `fastapi`. |
| `app/routers/` | HTTP only — `auth`, `matters`, `documents`. There is no client entity. |
| `app/storage.py` | S3 and a local backend behind one protocol. Buckets are never public. |
| `app/admin.py` | Founder CLI. Scopes by explicit `tenant_id`, never by RLS alone. |
| `app/constants.py` | `DEFAULT_SECTIONS` — the reference product's taxonomy. |
| `migrations/versions/` | Autogenerated tables **plus a hand-written security layer**. |
| `scripts/bootstrap_roles.sql` | Role split and grants. Run once per environment. |
| `frontend/src/api/` | The only code that talks to the API. |
| `frontend/src/styles/tokens.css` | Every colour in the product. A hex anywhere else is a mistake. |
| `tests/test_tenant_isolation.py` | The tests that decide whether the architecture works. |

## Three things that will bite you

All three were found by running code, not reading it. None is visible by
inspection, and each is recorded at length in the architecture doc.

**The app must connect as `lawit_app`.** Postgres does not enforce RLS
against a table's owner. Connect as the owner and every policy is skipped
silently, with no error. `validate_for_production()` refuses to start if
`DATABASE_URL` is not the app role.

**`users` is `ENABLE` but not `FORCE`, deliberately.** Under `FORCE`, a
`SECURITY DEFINER` function owned by a non-superuser reads zero rows, so
`auth_lookup_user()` returns nothing and nobody can log in. Do not "tidy
this up" by adding `FORCE`.

**A superuser bypasses RLS entirely, `FORCE` or not.** Production's owner
is an ordinary role, so policies bind it; a local cluster usually runs as
`postgres`, where they bind nothing. Anything that reads across tenants —
the admin CLI, a migration, a one-off script — must scope with an explicit
`tenant_id` predicate. RLS is the backstop, not the mechanism.

## Not built yet

The eCourts aggregator sync (built but [gated off](implementation-rules.md)
until a vendor is signed), email of any kind — including invitations, which
are copied links — changing a user's role after the fact, and any
deployment artifact.

PDF preview is built but **unverified**: the headless browser used for
checks paints no PDF at all, so open one in a real browser before
trusting it.

OCR, AI, billing, and a self-service field builder are deliberate scope
cuts — see the deferred list in CLAUDE.md before building any of them.
