# Project: Legal Document & Matter Management Platform

Multi-tenant SaaS for Indian solo/small-firm lawyers. Core wedge: documents
attached to the brief they belong to, alongside the court record for that
brief — numbers, parties, hearings and daily orders synced from a
third-party eCourts aggregator. Not generic folders, and not a hearing
tracker with no files in it.

There is no client entity: a brief is top level (removed 7 Dec 2026). An
earlier version of this file called the wedge "documents organized by
Client → Matter" — that is no longer what the product is.

How we build — read before writing code: @implementation-rules.md
Full rationale: @architecture-decisions.md
Database reference — NOT the source of truth: @schema.sql

The SQLModel classes under `app/models/` are authoritative for tables,
columns, indexes and foreign keys, and Alembic autogenerates migrations from
them. schema.sql is a readable reference for the whole design, including the
parts Alembic cannot see; keep it current by hand and never generate from it.
All three files live at the repo root so the references above resolve.

## Non-negotiable rules — do not violate these while generating code

- Every tenant-scoped table has `tenant_id`, with RLS both enabled and
  forced (`FORCE ROW LEVEL SECURITY`). Never write a query path that
  bypasses tenant context. The app connects as `lawit_app`, which owns
  nothing — never as the role owning the tables, because Postgres does not
  enforce RLS against a table's owner and that bypass is completely silent.
  The single exception is `users`: ENABLE but deliberately not FORCE, or
  `auth_lookup_user()` reads zero rows and nobody can log in. Verified by
  experiment — do not "fix" it by adding FORCE.
- RLS policies compare against
  `NULLIF(current_setting('app.current_tenant', true), '')::uuid`, in that
  exact shape. After any transaction that used `SET LOCAL`, the setting reads
  back as an empty string rather than NULL, and `''::uuid` throws. Without
  the NULLIF, a request that forgot to set tenant context returns a 500
  instead of simply seeing nothing.
- Foreign keys between tenant-scoped tables are composite on
  `(tenant_id, parent_id)`, never on `parent_id` alone. FK checks do not
  respect RLS, so a single-column FK lets a bug link rows across tenants.
- Tenant context MUST be set via `SET LOCAL app.current_tenant = '<uuid>'`
  inside the current request's transaction — never a plain `SET`. Connections
  are pooled; a plain SET can leak one tenant's context onto another
  tenant's request. This is the single most important rule in this codebase.
- Login resolves the tenant from the email alone: `users.email` is unique
  across the entire portal, not per tenant. The one sanctioned way to read
  any row before tenant context exists is the `auth_lookup_user()`
  SECURITY DEFINER function. Do not widen what it returns, and do not add a
  second SECURITY DEFINER function without asking.
- There are exactly TWO paths that run before tenant context exists, and
  neither adds a bypass. Registration inserts the tenant first (no RLS on
  `tenants`) and then adopts it. Accepting an invitation verifies a JWT
  **we signed** that carries the tenant id, then adopts that. Both are the
  ordering trick, not a new door — prefer it over a second SECURITY
  DEFINER function, always.
- Every token we sign carries a `typ` claim and every reader checks it.
  Access tokens and invitation tokens share a key; an invitation link
  travels by email and is far more exposed, so without the check holding
  one would be holding a session.
- A firm's second and later users arrive by invitation only, defaulting to
  `attorney`. The invitee sets their own password; the token is shown once
  and never stored. Inviting, revoking and deleting a document require
  `admin` — listing colleagues does not, because reads are flat in a firm.
- Documents are versioned, never overwritten: a re-upload creates a new
  `document_versions` row. Never UPDATE an existing version's storage_key.
- Raw file bytes live in S3 only. Postgres holds metadata and extracted
  text only — never store file blobs in the database.
- S3 buckets are never public. Every file reaches the browser through a
  short-lived presigned URL, generated only after an app-level permission
  check — never a long-lived URL, never one issued without that check.
- Deletes are soft. Set `is_deleted`/`deleted_at` and keep both the row and
  the S3 object for a ~30-day recovery window. Hard purge happens only in a
  background job, never inline with a user request.
- A brief needs only a number and a title. Every other field is optional,
  including every court field — a lawyer who only tracks cases and uploads
  files must be able to create one without filling anything in.
- `matters.custom_fields` (JSONB) is an escape hatch for one-off,
  practice-specific fields, validated against `field_definitions`. These are
  configured by the founder with `python -m app.admin fields add` — do not
  build a self-service field-definition UI yet; that's a deferred,
  validated-later feature.
- Platform administration is a CLI, never API routes. Anything that reads
  across tenants would need a path bypassing tenant context behind
  application logic, which is the one thing RLS exists not to trust. Scope
  every query in it with an explicit `tenant_id` predicate: a superuser
  owner bypasses RLS entirely, so the predicate is the scope and the
  context is only the backstop.
- `documents.section_name` is a plain text tag, not a foreign key to a
  separate entity. Default section lists per matter_type live in
  application code as `DEFAULT_SECTIONS`, not the database. Litigation
  carries the reference product's full ~20-section taxonomy (listed in the
  architecture doc) — lawyers migrating from it must find their filing
  structure intact, so do not trim it to tidy up the UI; group the tabs
  instead.
- Destructive actions are role-gated even though reads are not. Deleting a
  document requires `admin`. That is not a contradiction: it restricts a
  write, it does not hide a row. Check the role in the service layer, never
  only in the UI.
- Within a firm, every user sees every matter. There is no per-matter access
  control in v1 — `assigned_advocate_id` and `matter_advocates` record who is
  working on what, and are not permission checks. Route every matter listing
  through one query helper so a filter can be added later without hunting
  through endpoints. The audit log is what provides accountability.
- Alembic `--autogenerate` cannot see RLS policies, `FORCE`, the
  `auth_lookup_user` function, or extensions. Hand-write those in migration
  bodies, and read every generated migration for what it silently omitted or
  tried to drop.
- Every migration that creates a table must also GRANT on it. The
  deployment grant is `ON ALL TABLES`, which covers only what existed when
  it ran — a later table is invisible to `lawit_app`, and that failure
  appears only in production.
- OCR is disabled for v1. Only native text extraction (born-digital
  DOCX/PDF) feeds search via `document_versions.search_vector`. A PDF with
  no real text layer gets `extraction_status = 'not_searchable_scanned'` —
  never silently skipped or treated as a failure.
- Search has two halves, indexed differently. Document *content* goes
  through `document_versions.search_vector`, whose input is capped at 600k
  characters — a tsvector cannot exceed 1MB and the generated column would
  otherwise fail the upload. Document and matter *names* are matched by
  pg_trgm indexes on `documents.file_name` and `matters.short_title`,
  because lawyers search by fragments ("WP 1234"). Query both and merge.
- Timestamps are TIMESTAMPTZ (stored as UTC); the database session timezone
  is `Asia/Kolkata`. Every DATE column is an Indian local date — never let
  `CURRENT_DATE` resolve under UTC or dates roll back a day before 05:30 IST.
- `audit_log` is append-only. Insert and read it; never UPDATE or DELETE.
- `matters.matter_number` ("Brief No.") is typed in by the user, not
  generated by us — opaque and non-sequential. Never derive "the next one".
  A duplicate is a form validation error, never a 500.
- Importing a brief from eCourts is OPTIONAL and must stay that way: when
  the case is not on the portal, or the aggregator is down, manual entry and
  every document feature keep working unchanged. On import,
  `matters.matter_number` is the court's own case number — that is not
  "deriving" it, which the rule above forbids.
- Case tracking (`case_hearings`, `case_orders`) is populated by a
  background job calling a third-party eCourts aggregator API (not our own
  scraper — see architecture doc for why). This sync must be non-critical
  path: if it fails or the aggregator is down, document features must keep
  working normally. It must also be idempotent: write with
  `INSERT ... ON CONFLICT (tenant_id, matter_id, external_id) DO UPDATE`,
  never a plain INSERT, or every poll re-inserts the previous poll's rows.

## Stack

- Backend: FastAPI + SQLModel/SQLAlchemy + Alembic migrations
- DB: Postgres with RLS, AWS RDS, ap-south-1 (Mumbai) — not Supabase
- Storage: S3, ap-south-1 — not Lightsail block storage, not EBS
- Frontend: React + TypeScript, Vite (not Next.js — this is an
  authenticated app, not a marketing site)
- Error tracking: self-hosted GlitchTip (Sentry-SDK-compatible)
- Background jobs: a plain Postgres `jobs` table, polled — no Redis/SQS yet
- AI tracing (Langfuse): not set up yet — add only when the first AI
  feature actually ships

## Explicitly deferred — do not build speculatively

- OCR, any AI features, Langfuse
- Billing/invoicing (no Fee Type/Fee Status anywhere)
- Self-service custom-field or section-template builder UI
- Our own eCourts scraper (aggregator API only, for now)
- Multi-AZ, read replicas, caching layer, load balancer (premature below
  ~50 tenants — see scaling roadmap in architecture doc)

## When in doubt

If a task seems to call for something in the "explicitly deferred" list,
stop and ask rather than building it — these were deliberate scope cuts,
not oversights.

When a rule gets decided, or a gap in the "Known gaps" table gets closed,
update @implementation-rules.md in the same change. A rule that lives only
in a conversation is a rule that will be broken.
