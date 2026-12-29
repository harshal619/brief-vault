---
name: lawit-implementation
description: Implementation standards for the Law-IT platform — layering, per-endpoint checklist, database, security, observability and testing rules. Read before writing or reviewing any backend code in this repo. Update it whenever a rule is decided or a gap is closed.
---

# Law-IT Implementation Rules

CLAUDE.md says **what must be true** (the architectural invariants).
This file says **how we build** — the standards every piece of code is held
to, and the checklist a change is reviewed against.

**This file is living.** When a decision is made, write it here. When a gap
in "Known gaps" is closed, move it out. A rule that exists only in a
conversation will be forgotten by the next person, including a future
version of whoever wrote it.

---

## 1. Layering

Decided after reviewing a Clean Architecture skill against this codebase.
We take the part that earns its keep and skip the rest.

**Do:**
- **Business logic lives in `app/services/`**, not in routers. Routers do
  HTTP: parse, call a service, shape a response. If an endpoint contains a
  rule, a lock, or more than one write, it belongs in a service.
- **Raise domain exceptions from services** (`DuplicateMatterNumber`,
  `MatterNotFound`), and map them to HTTP in one app-level handler.
  Services must not import `fastapi`.
- **Separate request/response DTOs from table models.** Never return a
  SQLModel table class from an endpoint — it leaks `hashed_password`,
  `tenant_id` and every column added later, and welds the API contract to
  the schema.

**Do not:**
- **No repository pattern.** No `IRepository`/`Repository` pairs.
- **No separate domain entities with `_to_entity` mappers.**
- **No `dependency-injector`.** FastAPI's `Depends` is our DI.
- **No async SQLAlchemy.** Sync, with `def` endpoints in FastAPI's
  threadpool. Revisit only when a streaming AI endpoint actually ships.

**Why:** Clean Architecture assumes a dumb, replaceable database. Ours is
the opposite by design — tenant isolation, cross-tenant referential
integrity, uniqueness and append-only audit are all enforced *in Postgres*
precisely because application code cannot be trusted with them. Layers that
pretend the database is a detail would misrepresent where our rules live,
and a DI container that hides session creation would obscure the single
most security-critical line in the codebase.

---

## 2. Every endpoint checklist

Run this before considering any endpoint done.

- [ ] **Session comes from `Depends(get_session)`.** Never construct a
      `Session`. Never import `engine` outside `app/db.py`.
- [ ] **Collection endpoints are paginated.** `limit` (default 50, max 200)
      and `offset`, with a total count. Adding this later is a breaking
      change for every client.
- [ ] **Every string field has `max_length`.** Postgres `TEXT` has no limit;
      without one, a field accepts megabytes. Storage is our main cost
      driver — unbounded text is both an abuse and a cost vector.
- [ ] **Route is under `/v1/`.** `/health` and `/ready` are the exceptions —
      a probe URL that moves with an API version is a probe that breaks.
- [ ] **Another tenant's resource returns 404, never 403.** A 403 confirms
      the row exists, turning the endpoint into an oracle for what other
      firms hold.
- [ ] **Mutations and document reads write an `audit_log` row**, inside the
      same tenant transaction. See §3.
- [ ] **Errors are domain exceptions**, not inline `HTTPException`.
- [ ] **No privileged data in error messages.** Never surface a raw driver
      error: `psycopg` puts row values in its messages, and our rows are
      privileged client material.

---

## 3. Audit logging

Non-negotiable, and the justification for having no per-matter access
control. If this is not written, the flat access model is indefensible.

- Write an `audit_log` row for every `create`, `update`, `delete`,
  `download`, and for **every document `view`**.
- Write it in the **same transaction** as the action, so an action can never
  exist without its audit entry.
- `audit_log` is **append-only**. Never `UPDATE`, never `DELETE`. The RLS
  policies and the `REVOKE` enforce this; do not add a `FOR ALL` policy.
- Put identifying context in `metadata` (the JSONB column, mapped as `meta`
  in Python), not in a prose message.

---

## 4. Database

- **Composite foreign keys** on `(tenant_id, parent_id)` between
  tenant-scoped tables. Never single-column. FK checks ignore RLS.
- **RLS policies compare against**
  `NULLIF(current_setting('app.current_tenant', true), '')::uuid`, in that
  exact shape. Verified: after a `SET LOCAL`, the GUC reads back as `''`,
  not NULL, and `''::uuid` raises.
- **`FORCE ROW LEVEL SECURITY` on every tenant-scoped table except `users`.**
  Verified: under FORCE, a `SECURITY DEFINER` function owned by a
  non-superuser reads zero rows, so `auth_lookup_user()` would return
  nothing and login would be impossible. Do not "tidy up" that exception.
- **Every migration that creates a table GRANTs on it.** The deployment
  grant is `GRANT ... ON ALL TABLES`, which covers only what existed when
  it ran. A table added later is invisible to `lawit_app`, and the
  failure is a permission error in production that a dev cluster running
  as superuser never shows. Guard the grant with a `pg_roles` check so it
  is a no-op where the role does not exist.
- **Alembic autogenerate cannot see** RLS policies, FORCE, functions,
  extensions, or expression/partial indexes — and will emit `DROP` for
  things it does not understand. Hand-write the security layer and read
  every generated migration before applying it.
- **Migrations are the only way a database gets built.** If a step lives
  in the README instead, a fresh environment — a test run, CI, a new
  machine — cannot be created from the code. `CREATE EXTENSION` was a
  README step until 29 Dec 2026 and that is exactly how it was found:
  the test database could not be built.
- **`updated_at` needs a trigger**, not just a default. ORM-level `onupdate`
  misses the job worker and any raw SQL.
- **Soft delete only.** Set `is_deleted`/`deleted_at`, keep the row and the
  S3 object for ~30 days. Hard purge happens in a background job, never
  inline with a request.
- **Never derive `matters.matter_number`.** It is typed in by the user,
  opaque and non-sequential. A duplicate is form validation, never a 500.
- **`document_versions.version_number`** is assigned as `max + 1` under a
  row lock on the parent document (`SELECT ... FOR UPDATE`), or concurrent
  uploads collide.

---

## 5. Security

- **The app connects as `lawit_app`, which owns nothing.** Postgres does not
  enforce RLS against a table's owner, and that bypass is completely
  silent. `validate_for_production()` must refuse to start otherwise.
- **`auth_lookup_user()` is the only `SECURITY DEFINER` function** and the
  only read without tenant context. Do not widen what it returns. Do not
  add a second one.
- **Cap passwords at 72 bytes** (reject, or SHA-256 pre-hash). bcrypt
  silently ignores everything past byte 72, so two passphrases sharing a
  72-byte prefix both authenticate.
- **Rate limiting and account lockout are different things. Do not merge
  them.**
  - *Request-rate shaping belongs at the gateway* (WAF / ALB / CloudFront).
    By the time a request reaches the app it has cost a worker thread, a
    pooled connection and a query — an app cannot defend itself against
    volume. Never add a per-IP limiter in application code: it duplicates
    the gateway and misfires behind a load balancer, where
    `request.client.host` is the balancer and one counter would lock out
    every tenant at once.
  - *Per-account failure lockout belongs in the app*, because a gateway
    counts requests but does not know whether a login FAILED and cannot
    key on an email inside a JSON body. Credential stuffing — thousands of
    botnet IPs sending one request each at one account — is invisible to a
    per-IP limiter and visible only to us.
- **The failure counter is checked before the bcrypt verify**, so a
  locked-out attempt costs one indexed query rather than ~100ms of hashing.
- **S3 buckets are never public.** Files reach the browser only through a
  short-lived presigned URL, issued after an app-level permission check.
- **Sanitise anything user-supplied that enters a storage key.** Filenames
  carry slashes, unicode and unbounded length, and they land in S3 access
  logs — which means privileged matter names in CloudTrail.
- **`tenant_id` always comes from the signed token**, never from a request
  body or query parameter.

---

## 6. Observability

- **Structured logging with a request id** on every request, propagated into
  service calls. GlitchTip (self-hosted, Sentry-SDK-compatible) is the error
  sink.
- **One global exception handler** that logs the real error and returns a
  generic message, redacting driver output.
- **Liveness and readiness are different.** `/health` may be shallow;
  readiness must actually check the database, or a load balancer will keep
  routing to an instance whose pool is dead.
- **Never log document text, extracted content, or full request bodies.**
  Metadata only. This is privileged material.

---

## 7. Testing

- **Anything touching RLS is tested against real Postgres.** Never SQLite,
  never a mocked session. RLS does not exist outside Postgres, so a mock
  makes every isolation test pass vacuously.
- **The suite owns its database and builds it itself.** `<dev>_test`,
  created, migrated and granted on first run; `pytest` on a clean
  checkout needs nothing but a running Postgres. It refuses any database
  whose name does not end in `_test`, because it truncates every table —
  pointed at the development database it destroys whatever you were
  working on, which is what used to happen.
- **A broken test database is rebuilt, not reported.** It is disposable
  by definition. Asking a developer to repair one by hand before they can
  run the suite is a worse failure than losing it.
- **Every table is cleared before every test, and the list is discovered,
  never written down.** A hand-maintained list stops covering a table the
  day someone adds one, and the symptom — tests that pass alone and fail
  together, or pass for the wrong reason — is expensive to trace. The
  foreign keys are read from the catalogue and topologically sorted, so
  the delete order is not maintained by hand either.
- **DELETE, not TRUNCATE.** TRUNCATE takes an ACCESS EXCLUSIVE lock and
  rewrites files per table; measured across this suite it was twice as
  slow, because these tables hold a handful of rows each.
- **Tests exercise the app as `lawit_app`, over real HTTP.** Seeding may use
  the owner connection; assertions must not.
- **Every new tenant-scoped table gets an isolation test**: tenant A cannot
  read, write, or foreign-key to tenant B's row.
- **A table-level isolation assertion must use the APP connection.** The
  owner connection is a superuser on a local cluster, and a superuser
  bypasses RLS entirely — the assertion would pass with no policy
  present. Assert the negative *and* the positive, so an empty result
  cannot be an empty table.
- **Test the failure, not just the success.** The valuable assertions here
  are the 404s, the rejected writes and the refused foreign keys.

---

## 8. Known gaps

Open items, tracked so they are not rediscovered. Close one → delete it and
note the rule above.

Closed 2026-12-29:

- Gap 39 (a firm could only ever have one user). Invitations exist:
  `POST /v1/invitations` (admin), a link the admin sends by hand, and an
  unauthenticated accept path. The role gate on deleting a document is
  now exercised by a real non-admin rather than only by a test.

- Gap 32 (no role enforcement). `DELETE /v1/documents/{id}` now requires
  `admin`, checked in `app/services/documents.soft_delete` and covered by
  `tests/test_document_roles.py`. It is the only destructive endpoint.
  The refusal is 403, not 404 — see the rule in §13.
- Gap 29 (frontend not started) for documents: the expanded view, the
  full brief form, the upload screen and search all exist. eCourts sync
  remains not started.

Closed 2026-12-03 (gaps 1–6, 7–10 folded in), covered by
`tests/test_hardening.py` — 40 tests passing:

- Audit writes live in `app/services/`, in the action's own transaction.
- `updated_at` has both ORM `onupdate` and a BEFORE UPDATE trigger; a test
  asserts every table with the column also has the trigger.
- Every DTO field is bounded, plus a 2MB request body cap in middleware.
- Passwords are capped at 72 **bytes**, measured in bytes not characters.
- Login is throttled per email and per IP, Postgres-backed.
- `validate_for_production` parses the URL username instead of substring
  matching.
- Structured logging with a request id on every response; one handler for
  domain errors and one that redacts everything else.
- `/health` (liveness) and `/ready` (checks the database) are separate.
- Collection endpoints paginate, capped at 200.

| # | Gap | Severity | Status |
|---|---|---|---|
| 30 | No email verification on signup, so addresses are unverified and nothing limits bulk tenant creation. Gateway rate limiting plus verification is the answer; neither exists | Medium | Open |
| 31 | Password blocklist is 10 hardcoded entries, not a breach corpus | Low | Open |
| 34 | `matters.matter_number` is NOT NULL and two rule files say never to derive it — but nobody types a Brief No. on an eCourts import. Needs a stated exception: derived from the CNR on import, user-entered otherwise | High | Open |
| 35 | `matters.short_title` NOT NULL and `documents.section_name` NOT NULL still block a fully fields-free workflow. Derive the title from the cause title on import; default the section to something like "Documents" | Medium | Open |
| 36 | **No aggregator signed.** Pricing researched (see architecture doc) and eCourtsIndia is the recommendation, but nothing is contracted. The import routes are gated off, so this blocks a feature rather than breaking one. `AggregatorLookup`'s endpoint path, auth scheme and response mapping are all guesses against a real API nobody has read | Medium | Open |
| 38 | **One question moves API cost by 10×**, unanswered: does `Case Refresh` return case data, or only trigger a re-scrape needing a `Case Detail`? ₹200 of free signup credits settle it. Do this before any sales conversation | Medium | Open |
| 42 | **No way to change a role or disable a user from the app.** The CLI can disable; nothing can promote an attorney to admin or demote one. A firm whose only admin leaves is stuck | Medium | Open |
| 43 | **Invitations are not emailed.** The admin copies a link and sends it themselves. Fine for a handful of colleagues, and the thing to fix alongside gap 30 (no email verification) when email exists at all | Low | Accepted for v1 |
| 40 | `X-Content-Type-Options: nosniff` is set on the LocalStorage content route only. An S3 presigned GET has no `Response*` override for it, so on S3 it must be written as object metadata at upload time | Medium | Open |
| 41 | PDF preview is **unverified**. The headless browser used for checks paints no PDF at all, sandboxed or not, so the preview pane was confirmed working for text and not for PDFs. Open one in a real browser before launch | Medium | Open |
| 13 | `custom_fields` never validated against `field_definitions` | Medium | Open |
| 14 | No token revocation or logout; 12-hour JWT | Medium | Open |
| 15 | No CI pipeline; `ruff` is configured in pyproject.toml but has never been run | Medium | Open |
| 16 | Alembic lacks `compare_server_default=True` | Low | Open |
| 17 | Connection pool unconfigured against RDS t3.micro's ~85 limit | Low | Open |

| 19 | `login_attempts` grows forever; needs a purge job alongside the soft-delete purge | Low | Open |
| 20 | Upload streams through the API; presigned PUT is the upgrade when 20MB files hurt | Low | Accepted for v1 |
| 21 | Storage keys embed the filename, so matter names reach S3 access logs and CloudTrail | Medium | Open |
| 22 | A presigned URL, once minted, is usable and shareable until it expires — audit records the minting, not the use | Low | Accepted (short TTL) |
| 23 | `purge_deleted` has no scheduler; it runs only when a job row is inserted | Medium | Open |
| 24 | **No gateway exists.** No WAF, ALB or nginx in front of the app, so nothing does request-rate shaping. "The gateway handles it" is correct and also means it is not done | High | Open |
| 25 | `X-Forwarded-For` is not handled, so `client_ip` on `login_attempts` records the load balancer once one exists | Medium | Open |
| 26 | Account lockout is itself a DoS vector — an attacker who knows a lawyer's email can lock them out. Raising the threshold to 50 reduces accidental lockouts but does NOT fix this; CAPTCHA-after-N is the real answer | Medium | Open |
| 27 | No deployment artifact: no systemd units for app and worker, no deploy script, no CI pipeline. Decided against containers for v1 (see architecture doc), so this is the path that has to exist instead | High | Open |
| 29 | eCourts sync not started. The frontend now covers briefs, documents, upload and search — see §14 | — | Partly |

Settled, do not re-litigate (reasoning in architecture-decisions.md):

- **No Docker for v1** — venv plus systemd on one EC2. Containerising only
  production would split dev and prod rather than unify them, and our
  system-dependency surface is too thin to need it. Revisit when OCR ships
  (Tesseract), at multi-instance, or if Docker becomes available locally.
  This is *not* a decision about the edge — a gateway is still required.

## 10. Onboarding & auth paths

- **Exactly one `SECURITY DEFINER` function exists** (`auth_lookup_user`).
  Registration deliberately does not add a second: `tenants` has no RLS, so
  the tenant row is inserted with no context, and the same transaction then
  adopts that tenant id via `set_config` — after which inserting the first
  user is an ordinary tenant-scoped write the policy approves on its own
  terms. Prefer this ordering trick over a new bypass, always.
- **Password policy lives in `app/services/onboarding.validate_password`**,
  not in a DTO, so registration and any future password-change route apply
  it identically. Length over composition (NIST SP 800-63B) — no "must
  contain a symbol" rules, which push people toward `Passw0rd!`.
- **Never enforce a password minimum on login.** See the comment in
  `routers/auth.py`: it locks out accounts predating a policy change and
  turns short attempts into a distinguishable response.
- **Registration failures must leave nothing behind** — no orphan tenant
  from a weak password or a duplicate email. Both are tested.
- **Signup errors must not reveal where an address is registered.** Email
  is unique portal-wide, so "taken" can mean "taken at another firm";
  distinguishing the two would leak which firms use the product.

## 15. Invitations and roles

- **Accepting an invitation adds no SECURITY DEFINER function.** The
  invitee has no session, so there is no tenant context to read the
  `invitations` row with. The link carries a JWT **we** signed holding the
  tenant id and the row id; verifying our own signature yields a tenant
  id the transaction may adopt with `set_config`, after which the read is
  ordinary and the policy approves it on its own terms. Same ordering
  trick as registration. There is still exactly one definer function.
- **This is not a loophole in "tenant_id always comes from the signed
  token".** It comes from a token we signed. A tenant id taken from a
  request body or a query string is still forbidden.
- **Every token carries a `typ` claim and every reader checks it.**
  Access tokens and invitation tokens are signed with the same key. An
  invitation link travels by email or WhatsApp and is far more exposed
  than a session token — without the check, holding one would be holding
  a session. Tested in both directions.
- **The token is never stored.** It is shown to the admin once. A token
  we could re-display is a token sitting in the database waiting to be
  read; losing it means revoking and re-inviting, which is the cheaper
  failure.
- **The row holds state, not a secret** — expired, revoked, accepted.
  That state is what makes a leaked link revocable rather than permanent,
  and `SELECT ... FOR UPDATE` on accept is what stops two people
  redeeming one link into a unique-violation 500.
- **The invitee chooses their own password.** An admin who sets it knows
  it. The email is fixed by the invitation and not editable on the accept
  form, or the address invited is not the address that joins.
- **Default the role to `attorney`, never `admin`.** Handing over
  administration should be a deliberate choice, not what happens when a
  field is omitted.
- **A refused invitation says why** — used, withdrawn, expired. Unlike
  another firm's brief, there is nothing to hide: only the holder of the
  link reaches that message, and it is the difference between asking for
  a new one and giving up.
- **Listing colleagues is not role-gated.** Reads are flat inside a firm
  by design. Inviting, revoking and deleting documents are.

---

## 11. Platform administration

- **The founder's tools are a CLI (`python -m app.admin`), not API routes.**
  A platform admin reads across tenants, and over HTTP that means a path
  bypassing tenant context behind a JWT claim — behind application logic,
  which is what RLS exists so as not to trust. A CLI has no network surface
  and no auth to get wrong.
- **Scope every tenant-scoped query with an explicit `tenant_id` predicate,
  not with RLS.** `FORCE ROW LEVEL SECURITY` binds a non-superuser owner,
  which is production (`lawit_owner` on RDS). It does **not** bind a
  superuser, which is what a local cluster usually runs as. A tool leaning
  on RLS alone is correctly scoped in production and platform-wide in
  development — and `fields remove` would have deleted from every firm.
  Set the context anyway: it is the backstop, the predicate is the scope.
- **Refuse an ambiguous tenant rather than guessing.** `_resolve` exits if
  a fragment matches two firms; picking one silently edits the wrong
  firm's configuration.
- **Say what a command does not do.** Disabling a user blocks the next
  sign-in and does not revoke a token they already hold — the CLI prints
  that, because it is the only moment an operator would notice.

## 12. Case import

- **Import is optional, and every failure path must prove it.** Not found,
  aggregator down, already imported — in each case the lawyer must still be
  able to enter the brief by hand and keep using documents. There are tests
  for exactly that; do not let them rot.
- **"Not found" is a normal branch, not an error.** Freshly filed matters
  take days to reach the portal. The message says so and points at manual
  entry rather than implying the user mistyped.
- **Preview writes nothing.** Lookup and create are separate calls because
  a lookup that silently created a brief would be surprising and awkward to
  undo — and because every lookup costs a paid API call.
- **`matter_number` on import is the COURT's case number**, e.g.
  `WRITPETITION/12950/2026`. This is not a breach of "never derive
  matter_number": that rule forbids generating a sequence of our own, and
  this is an identifier the court already assigned. The lawyer can replace
  it with their firm's Brief No.
- **Every provider response is third-party data.** Clean and bound every
  field before it reaches a TEXT column, and cap list lengths.
- **Never surface an aggregator's error text.** It can carry the endpoint
  and the API key. Log the type, return our own message.
- **The lookup call has a hard timeout.** It sits inside a user request; an
  aggregator that hangs must become a fast error, not a held worker thread.
- **Re-sync upserts on `external_id`.** The job runs against the same case
  repeatedly; a plain INSERT would duplicate the whole history every poll.
- **Sync touches only `case_hearings` and `case_orders`** — the court's
  record. It never overwrites a field the lawyer has typed.
- **Refresh when the brief is opened, never on a nightly poll of
  everything.** Throttled to at most once per case per day. Cost then
  scales with engagement rather than inventory: ~300 calls per tenant per
  month instead of 2,400, roughly ₹15–165 against ₹120–1,320. The sync job
  being enqueued once at import and not rescheduled is therefore the
  intended design, not a missing scheduler — it was briefly logged as gap
  37 and that was wrong. Reasoning and figures in architecture-decisions.md.
- **The import routes are gated off** unless `AGGREGATOR_BASE_URL` and
  `AGGREGATOR_API_KEY` are both set, returning 404. Without them the lookup
  falls back to a fixture, and a fixture that creates real-looking briefs
  with invented parties and hearing dates has no business being reachable
  in a legal product. Briefs are added by hand until a vendor is signed.
- **Do not write a scraper against a court portal.** A High Court form was
  found serving CNR lookups with no captcha; its `_token` and `form_secret`
  fields are the anti-automation control, and replaying them is the IT Act
  question the architecture doc defers to a lawyer. It also covers one
  court, and at ~₹40/tenant/month an aggregator is cheaper than a fortnight
  of scraper upkeep.

## 13. Documents

- **There is no client entity.** A brief is top level; a storage key is
  `tenant/matter/documents/doc/v{n}_file`. Gap 33 closed 7 Dec 2026 — the
  `client_id NOT NULL` that blocked case-tracking users is gone.
- **Changing the storage key shape is a pre-launch-only move.** S3 keys are
  immutable, so a rename is a copy: after launch this needs a job that
  copies every object and repoints every `document_versions` row, not an
  edit to `build_storage_key`.

- **Re-upload never overwrites.** It adds a `document_versions` row with its
  own storage key. No object is ever replaced, so history stays intact.
- **Bytes are written to storage before the row is committed.** A stored
  object with no row is recoverable garbage; a row pointing at an object
  that was never written is a broken document the user can see and cannot
  open.
- **`version_number` is `max + 1` under `SELECT ... FOR UPDATE`** on the
  parent document. Without the lock, concurrent uploads collide.
- **Extraction is a background job**, never inline — a large PDF takes
  seconds to parse and the upload must not wait on it.
- **A scanned PDF is `not_searchable_scanned`, not `failed`.** It means "we
  looked, there was nothing to read." It is also the OCR upgrade path:
  those are the rows to reprocess when OCR ships.
- **Extraction never raises.** An unreadable file must not take down the
  upload or the worker.
- **pdfplumber, not PyMuPDF.** PyMuPDF is AGPL-3.0; for a commercial SaaS
  that means open-sourcing the product or buying a licence.
- **Sanitise every filename entering a storage key.** They arrive with
  slashes, newlines, unicode and no length limit; unsanitised they can
  forge key prefixes. The original is preserved in `documents.file_name`.
- **Delete is always soft.** The row and the object both survive the
  ~30-day window. `purge_deleted` is the only code that destroys bytes,
  and it never runs on a user request.
- **Deleting a document requires `admin`; reading does not.** The check
  lives in the service, so the UI can only ever decide what to draw. The
  refusal is **403, not the 404 we give for another firm's row**: 404
  hides existence, and here existence is not the secret — the brief is
  theirs and the action is not. Conflating them would tell a lawyer their
  own document had vanished.
- **A preview is a third party's file rendered in our page.** `text/html`
  is deliberately not previewable: a correspondence folder can hold an
  .html attachment from anyone. Text is framed with `sandbox=""`; a PDF
  is not, because the sandbox attribute disables the browser's own PDF
  viewer and a blank pane is worse than no pane. The compensating control
  is `nosniff` on the content route plus never previewing HTML.
- **The worker connects as the owner, not `lawit_app`.** It legitimately
  works across tenants, setting `SET LOCAL` per job from the job's own
  `tenant_id`. This is why `jobs` has no RLS.

---

## 14. Frontend

Added 29 Dec 2026, after the first pass diverged from the mocks: a brief
form missing most of its fields, no edit path, and an upload screen that
could not choose a section. The rules below are what the mocks were
actually saying.

- **The mock is the specification.** If a screen was designed, build what
  it shows before improving on it. A field that exists in the schema and
  in the design but not in the form is a missing feature, not a
  simplification.
- **Every stored field is reachable from the interface.** All thirty
  columns of `litigation_details` are on the brief form, grouped, and the
  form is one component in two modes — create and edit — so the two can
  never drift apart.
- **Create and edit use the same component.** Separate ones diverge within
  a week.
- **Edits are PATCH, and send only what changed.** A form that PUTs its
  whole state will wipe a field someone else filled in.
- **A list row shows what the lawyer needs to decide whether to open it**:
  name, section, version, size, and whether its text is searchable. That
  last one is not an internal detail — with OCR off it is the honest
  statement of why a search missed the file.
- **Say "scanned · name search only", never "failed".** A scanned PDF is
  not an error; it is a file we could not read text from, and it is
  perfectly usable.
- **Show all twenty sections, empty ones included.** The filing structure
  is what a lawyer migrating from the reference product is looking for.
  Twenty do not fit as tabs, so they are a vertical rail.
- **A presigned URL is minted for one document, when asked for.** Never
  eagerly for a list: the URL is live the moment it exists.
- **Types in `api/types.ts` mirror the response models by hand.** Change
  both in the same commit.
- **The design tokens are the palette.** A hex value outside
  `styles/tokens.css` is a mistake.

---

## 9. Deferred by decision, not oversight

Do not build these without asking. They were deliberate scope cuts — see
the reasoning in architecture-decisions.md.

OCR · any AI feature · Langfuse · billing and invoicing · a self-service
custom-field or section-template builder · our own eCourts scraper ·
multi-AZ, read replicas, caching, load balancer (premature below ~50
tenants) · per-matter access control · sharding
