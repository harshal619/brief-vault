# Architecture Decisions

Context for *why* the rules in CLAUDE.md exist. Read this when a decision
seems arbitrary before second-guessing it — most of these resolve a
specific tension that came up during planning.

## Target market & positioning

Solo/small-firm lawyers in India, self-serve. Wedge vs. generic cloud
storage (Drive/Dropbox) and vs. existing tools like LIBRA: documents
attached to the brief they belong to, alongside that brief's court record.

**The wedge was restated on 7 Dec 2026**, when the client entity was
removed. It used to read "legal-specific organization (Client → Matter →
Document), not case-tracking as the primary value prop". Two things moved:
the hierarchy lost a level, and case tracking stopped being a secondary
feature. The honest sentence now is *your files and your case status in one
place* — which is the claim the case-tracking segment responds to, and
which the chambers segment also gets.

### Removing the client entity (7 Dec 2026)

- **Briefs are top level.** No `clients` table, no `client_id`. A matter is
  identified by its own number and title, and for litigation by the parties
  in `litigation_details`.
- **Why:** the create path demanded a client before a brief could exist,
  which blocked the whole case-tracking workflow — a lawyer importing a case
  from eCourts has a cause title and no client record. `client_id NOT NULL`
  was the single largest obstacle to the empty state being valid.
- **A denormalised `client_name` text column was considered and rejected.**
  It would have kept "show me everything for Acme" working through a trigram
  index at the cost of one column. Rejected deliberately in favour of the
  simpler model.
- **The cost, accepted knowingly:** a non-litigation matter now has no
  record of whose it is beyond its title. A contract lawyer with forty Acme
  matters is relying on naming discipline and free-text search. Litigation
  is unaffected — petitioner and respondent are structured fields.
- **Reversing this needs a migration**, not a toggle. Adding `client_name`
  later is cheap; reconstructing which brief belonged to which client is
  not, because that information will never have been recorded.
- **Storage keys changed shape** from `tenant/client/matter/...` to
  `tenant/matter/...`. That was only safe because nothing had shipped. The
  same change after launch would need a copy-and-repoint job over every
  object in the bucket — S3 keys are immutable, so a rename is a copy.

## Multi-tenancy & hosting

- **Multi-tenant, not dedicated-per-customer infrastructure.** Dedicated
  servers only make sense once a customer's size/contract justifies the
  ops overhead — reserve that for a future Enterprise tier.
- **Tenant isolation via Postgres Row-Level Security**, not app-code-only
  filtering. RLS enforces isolation at the database level regardless of
  application bugs.
- **India hosting (AWS ap-south-1 / Mumbai)** — a trust signal, not a legal
  requirement. *Correction to an earlier version of this doc:* the DPDP Act
  has no general localization mandate and never did. Section 16, carried
  into operation by Rule 15 of the 2025 Rules (notified 13 Nov 2025), uses a
  **negative list**: cross-border transfers are permitted unless the
  government notifies a restricted country, and no such list has been
  published. The cross-border tranche takes effect around May 2027. So
  Mumbai hosting will most likely never be legally compelled — we do it
  because Indian advocates handling privileged client material care where it
  physically sits, and because sectoral regulators (RBI, SEBI, IRDAI) can
  still impose their own overlays. Do not write GDPR-style transfer
  machinery for this; India asks a different question.
- **Supabase was considered and rejected.** It would have given us
  Postgres + RLS + Auth + Storage out of the box, but: (1) Supabase Cloud
  has no India data region (US/EU/Japan/HIPAA-Oregon only), and (2) more
  importantly, Supabase was blocked in India by a government order under
  Section 69A from Feb 24 to Mar 3, 2026 — AWS Mumbai infrastructure
  itself was unaffected, only Supabase's own domain was blocked at the
  ISP level. For a legal product, an 8-day total inaccessibility event
  outside our control is an unacceptable risk. We run our own stack
  directly on AWS instead. *(Re-verified Nov 2026: the order was issued
  24 Feb 2026 under Section 69A and access was restored 3 Mar 2026 once it
  was rescinded. Reasons were never made public — 69A orders are
  confidential by default, which is precisely the problem: there was no
  warning and no recourse.)*
- **AWS Lightsail was considered and rejected** for the same reason it
  looked appealing (cost): its managed database has a low scaling
  ceiling, its object storage lacks S3's lifecycle-tiering flexibility
  (which our storage cost model depends on long-term), and the cost
  savings vs. plain EC2+RDS+S3 are marginal at our current scale anyway.

## Storage architecture

- Files in S3 (ap-south-1), metadata/extracted text in Postgres — never
  store file blobs in the database.
- Storage key structure encodes the hierarchy even though the DB does
  the actual lookups: `tenant_x/matter_y/documents/doc_id/v{n}_{filename}`.
  (The client segment went with the entity on 7 Dec 2026.)
- Every re-upload is a new `document_versions` row — never overwrite.
  Don't rely on S3's native object versioning; it's clumsy to query.
- Access only via short-lived presigned URLs, generated after an
  app-level permission check. Buckets are never public.
- Soft-delete with a recovery window (~30 days) before hard purge.
- Lifecycle tiering (Standard → IA → Glacier as matters age) is the main
  lever for controlling storage cost growth over time — plan for this
  even if not implemented on day one.

## Search & OCR

- OCR is disabled for v1 — explicitly cut to simplify and ship faster.
  Self-hosting Tesseract was the planned approach if/when it's turned on
  (a per-page commercial OCR API would have cost ~₹9,400/month per
  tenant at our usage volume — avoid that path entirely).
- Native text extraction (DOCX via mammoth/docx2txt, PDF via
  pdfplumber/PyMuPDF reading the existing text layer) stays on — it's
  nearly free and protects the "documents are findable" value prop for
  anything born-digital.
- A PDF is checked for a real text layer on upload; if none is found
  (scanned image), it's flagged `not_searchable_scanned`, not silently
  dropped. This flag is also the upgrade path for when OCR ships later.
- Full-text search uses Postgres `tsvector`/GIN index — no Elasticsearch
  at this scale.
- **Open tension, stated plainly: in v1, most uploads will not be
  searchable by content.** The cost model below assumes ~20MB average file
  size, which is wildly high for born-digital DOCX/PDF — that number only
  makes sense if the bulk of what lawyers upload is scanned, and the
  reference product's *Voice Files*, *Dictation* and *Mumbai Briefs*
  (scanned briefs) sections confirm it. With OCR off, those land on
  `not_searchable_scanned`. "Documents are findable" is the wedge, so v1
  leans much harder on *name* search than on content search: trigram
  indexes on `documents.file_name` and `matters.short_title` carry most of
  the load, and the structured `litigation_details` fields carry the rest.
  Content search is a bonus for the born-digital minority until OCR ships.
  Do not let this drift back into "search works, mostly" — it does not.
- The `tsvector` input is capped at 600k characters. A tsvector cannot
  exceed 1MB, and because `search_vector` is a STORED generated column an
  oversized value raises at INSERT and fails the whole upload. Long
  documents lose only their tail from the index; `extracted_text` is kept
  whole.

## Backend/frontend stack

- **FastAPI**, not Django — chosen specifically for async/streaming
  ergonomics (relevant to future AI features that stream responses),
  despite Django's free admin panel being a real loss. SQLModel preferred
  for less boilerplate, with plain SQLAlchemy available for complex
  queries.
- **React + TypeScript (Vite)**, not Next.js — this is an authenticated
  internal tool, not a marketing site, so SSR/SEO machinery is unneeded
  overhead.
- RLS tenant context is set per-request via a FastAPI dependency that
  runs `SET LOCAL app.current_tenant = '<uuid>'` — SET LOCAL specifically,
  because connection pooling means a plain SET can leak tenant context
  across requests.

## Schema design (see schema.sql for the actual DDL)

- `matters` stays universal and lean (works for both litigation and
  non-litigation practice) — `matter_type` enum distinguishes them.
- `litigation_details` is a 1:1 extension table, populated only for
  litigation matters, holding the structured/searchable court-specific
  fields (CNR, HC No., Stamp No., P/R, etc.) pulled directly from a real
  reference product's screenshots. These got real typed columns, not
  JSONB, because the reference tool's own search screen filters by them.
- `matters.custom_fields` (JSONB) + `field_definitions` table is the
  escape hatch for genuinely tenant-specific one-offs beyond the known
  litigation_details set — manually configured per tenant for now, not
  self-service.
- Sections are NOT a separate entity/table. `documents.section_name` is
  a plain text category tag. The set of default sections per matter_type
  lives in application code as a constant. This was simplified down from
  an earlier, over-engineered `section_templates` table design after
  review feedback — don't reintroduce that complexity without a concrete
  need (e.g., genuinely divergent per-tenant section customization).
  **That concrete need has now partly appeared**, and it is still not a
  reason to build the table: the reference product's section list includes
  `btnScannedBriefsMumbai` ("Mumbai Briefs"), which is plainly one firm's
  local category. The escape hatch already covers it — the UI unions the
  default list with any distinct `section_name` values already used on a
  matter, so a lawyer typing a custom category gets a tab for it. Treat
  that union as load-bearing, not incidental.
- **DEFAULT_SECTIONS, litigation** (the reference product's taxonomy from
  `Sample prod SS/Notes.txt`, minus three): High Court Orders; Main Matter
  with Annexures; C.A. and Affidavits; Additional Compilation; Case Law;
  Handwritten Brief Notes; Typed Brief Notes; Emails Received; Emails Sent;
  Letters Received; Letters Sent; Requisition; Appointment; Dictation;
  Filing; Circulation; Office Objections; Admin Notes; Brief Papers
  Received; Brief Return.
  Dropped from the reference set: *Merged Matters* (modelled as
  `matters.related_matter_id`, not a section), *Voice Files* (no audio
  handling in v1), *Mumbai Briefs* (firm-specific — the escape hatch above).
  Keep all twenty. Lawyers migrating from the reference tool must find their
  filing structure intact; trimming the list to tidy the UI would attack the
  wedge. Group the tabs in the UI instead.
- **DEFAULT_SECTIONS, non-litigation** (our own, no reference to copy):
  Agreements & Contracts; Drafts; Client Documents; Correspondence;
  Opinions & Advice; Statutory Filings; Notes; Admin. Expect this one to
  change once real non-litigation users exist — it is a guess, unlike the
  litigation list.
- `matters.related_matter_id` = "Merged Matters" (two court cases
  consolidated). `matters.converted_from_matter_id` = a temporary brief
  becoming a permanent one. These are distinct relationships, not the
  same field, despite both being matter-to-matter self-references.
- Billing/invoicing (Fee Type, Fee Status seen in the reference product)
  was deliberately excluded — out of scope for v1 by design, not an
  oversight.

## Litigation case tracking

- "Complete case tracking" (CNR, hearing dates, daily orders) was added
  to the roadmap but creates a tension with the "broader than just
  litigation lawyers" target market — resolved via `matter_type`, so
  non-litigation matters simply don't carry these fields.
- eCourts (the Indian government's official portal) has no public API
  for third parties — it's deliberately built to resist bulk/programmatic
  access (captchas, fragmented per-court interfaces).
- **Decision: integrate with a third-party aggregator API**
  (eCourtsIndia.com or Vakeel360 — get real pricing quotes before
  committing) rather than building our own scraper.
- Building an in-house scraper was explicitly considered and deferred:
  it offers no real differentiation (every competitor already does this
  via the same public data), carries a continuous maintenance burden
  across 25+ High Courts and 700+ district courts, and — most
  importantly — touches a genuine legal question (eCourts' anti-scraping
  measures are deliberate) that needs a real legal opinion before any
  engineering investment, not something to route around technically.
  If revisited, treat as a separately funded bet post-revenue, not part
  of core v1.
- The sync job must be non-critical path — document management must work
  even if the aggregator has an outage.

### eCourts import as an optional create path (decided 3 Dec 2026)

A second kind of user surfaced in conversation and changes the weight of
this integration: advocates who look their case up on the government
portal, keep a record of it, watch the orders, and upload documents —
maintaining **no fields at all**. They are a much larger population than
the chambers the reference product was built for.

- **They are not a second product. They are the empty state of this one.**
  A matter with no Brief No., no client and no court fields is a coherent
  matter; the lawyer fills fields later, or never. Treating them as a
  separate product would double the surface area for one developer.
- **Import is offered, never required.** Search by CNR or case number: if
  the court has the case, ~14 fields and the order history come across; if
  it does not — freshly filed matters take days to appear — the lawyer
  enters the brief by hand, exactly as before, and adds the CNR when it
  shows up. The not-found path must read as a normal option, not a failure.
- **Import is a better create flow for the chambers segment too.** Nobody
  wants to type HC No., Stamp No., parties, bench and act when a CNR
  lookup fills them from the court's own record, more accurately than a
  typist would. This is one build serving both.
- **The sync stays non-critical path, but it is no longer deferrable.**
  For this segment the aggregator is the acquisition channel as well as a
  feature, so "choose a vendor once we have pricing" has become a
  dependency a whole segment rests on. Reliability and SLA now matter as
  much as price.
- **The cost model has no line for aggregator API calls** — only storage.
  Under this segment, API calls are the dominant variable cost and scale
  with cases rather than gigabytes. Model it before pricing anything.
- **Open question, not resolved by engineering:** whether this segment
  pays. Free hearing-alert tools exist; status alone is close to a
  commodity. The defensible claim is *case files and case status in one
  place*. That needs ten conversations with real advocates, not more
  design.
- **It also puts the wedge in question.** "Documents organised by Client →
  Matter" assumes a client. This segment may never create one. If they are
  the volume, the product's sentence is closer to "your files attached to
  your live case status" — which drives the landing page as much as the
  schema.

### Aggregator pricing, and how often we poll (researched 28 Dec 2026)

**Only eCourtsIndia publishes prices.** Vakeel360, Surepass, Attestr,
LegalKart and LegitQuest are all quote-on-request, which for a solo founder
means a sales call before you can even cost the thing.

eCourtsIndia, per request, INR, charged on success only, **+18% GST**:

| Endpoint | Base (Enterprise) | PAYG (3×) |
|---|---|---|
| Case refresh | 0.05 | 0.15 |
| Case detail | 0.50 | 1.50 |
| Case search | 0.20 | 0.60 |
| Order PDF | 1.25 | 3.75 |
| Cause list search | 1.00 | 3.00 |

Plans: prepaid PAYG from ₹1,000, or Enterprise Monthly ₹10,000 + GST for
10,000 credits at base rate (no rollover). **₹200 free credits on signup, no
card.** Coverage claimed: Supreme Court, 25 High Courts with benches, 600+
district courts, NCLT/CAT/consumer forums. Polling only — no webhooks
documented. Rate limit up to 50,000/day. A 99.9% SLA is mentioned but not
tied to a plan or backed by credits.

One unverified figure worth checking directly: a comparison blog puts
Vakeel360 at ₹2,000 setup plus **₹2–5 per call**, which would be 40–100×
eCourtsIndia's refresh rate and disqualifying on its own.

**Decision: refresh when the brief is opened, not on a nightly poll.**
Throttled to at most once per case per day. The point is that cost then
scales with *engagement* rather than *inventory* — a lawyer with 80 active
matters opens five to ten of them on a working day.

| Model | Calls/tenant/month | Cost (base) |
|---|---|---|
| Nightly poll, all 80 cases | 2,400 | ₹120 – ₹1,320 |
| **Refresh on open (~10/day)** | **~300** | **₹15 – ₹165** |
| Import once, never refresh | ~80 once | ₹40 one-time |

- **Import-once was rejected.** Indian court dates move constantly;
  adjournments are the norm. A snapshot goes stale within weeks, and a
  confidently-wrong hearing date on the brief overview is worse than no
  date at all.
- **The range inside each row is one unanswered question**, and it moves
  cost by 10×: does `Case Refresh` (₹0.05) return the data, or only trigger
  a re-scrape that then needs a `Case Detail` (₹0.50)? Neither of the
  vendor's pages says. **The ₹200 free credits settle it in an afternoon** —
  do that before any sales conversation.
- **"Synced N hours ago" stops being decoration** under this model. It is
  the honest statement of how current the data is, and the UI already has
  the line.
- **Notifications are the one thing this cannot do.** "Tomorrow's hearing
  was adjourned" needs knowing before the lawyer looks. We have no
  notification system in v1, so that cost is not carried yet — and when it
  is built it needs nightly polling only for cases with a hearing in the
  next few days, not all 80.

### Why we are not calling the courts directly

- **Official access exists and is not open to us.** NJDG publishes an Open
  API, but access is limited to Central and State Government users with
  departmental IDs and access keys — 19 central and 55 state users.
  Anything beyond the public portal goes through a written application to
  the e-Committee, or to the relevant High Court for one state's data.
  Worth applying for; not a path to a product next month.
- **A High Court portal was found serving CNR lookups over a plain POST
  form with no captcha.** It is not an API. The form carries `_token`
  (Laravel's CSRF token) and `form_secret`, both per-session nonces whose
  only purpose is to ensure the request came from a browser that just
  loaded the page. No captcha means they chose a cheaper lock, not that the
  door is open.
- **Not pursued, for three reasons, in order of weight:**
  1. Harvesting and replaying those tokens defeats a technical access
     control on a government system. That is the Section 43/66 IT Act
     question this document already deferred to a real legal opinion.
     Finding the lock cheap does not answer it.
  2. It covered **one court**. 25+ High Courts and 700+ district courts
     each have their own site, form, token scheme and HTML, breaking
     independently — exactly the maintenance burden already identified.
  3. **It does not even save money.** At ~₹40/tenant/month, 100 tenants is
     roughly ₹50,000/year. A fortnight of scraper upkeep costs more than
     that, and it recurs. What an aggregator sells is maintenance and legal
     exposure; the data itself is public.

**Status: no vendor signed.** The import path is built and gated off (see
the rules file). Next steps are commercial, not engineering: spend the free
credits to answer the refresh question, and apply to the e-Committee.

## Observability

- **GlitchTip** (self-hosted, Sentry-SDK-compatible) for error tracking,
  chosen over self-hosted Sentry specifically because Sentry's resource
  requirements (16GB+ RAM, 40+ containers) are wildly disproportionate to
  our server size.
- **Langfuse** (LLM-specific tracing) deliberately not set up yet — no
  AI calls exist in v1 to trace. Self-host it (not Langfuse Cloud, which
  has no India region) the day the first AI feature ships. Avoid
  capturing full prompt/completion content containing privileged
  document text by default — log metadata, not full content.

## Cost model assumptions (for sanity-checking infra decisions)

- Reference usage profile: 50 matters/month/tenant, 30 files/matter,
  ~20MB average file size (~30GB new storage per tenant per month).
- Start on a single small EC2 instance + RDS (db.t3.micro-class) + S3 —
  do not pre-provision for scale not yet reached.
- **Storage cost grows while revenue per tenant stays flat.** 30GB/month
  compounds to ~1TB per tenant after three years, roughly $27/month on S3
  Standard in Mumbai — plausibly more than a solo practitioner pays for the
  whole product — and versions are never deleted, so it only ever goes up.
  Lifecycle tiering to Glacier brings that to about $4, which is why it is
  the main technical lever. But the *real* lever is commercial: a per-tenant
  storage quota with paid overage. Nothing needs building now —
  `sum(size_bytes)` over `document_versions` already gives a tenant's
  footprint whenever we want to act. The one irreversible mistake is on the
  pricing page: **never advertise unlimited storage.** Taking a quota away
  from existing customers is far harder than starting with a generous one.
- Scaling roadmap, staged by tenant count. (Reconstructed — the original
  breakdown lived in a lost conversation. Treat the thresholds as
  indicative, the ordering as deliberate.)
  1. **~1-10 tenants.** Single small EC2 + db.t3.micro RDS + S3. Jobs run
     as a polled worker on the same box. No load balancer.
  2. **~10-50 tenants.** Vertical resize first — it is cheap, boring and
     buys a surprising amount. Move the job worker to its own process.
  3. **~50-150 tenants.** Load balancer with two app instances, a real
     queue if the `jobs` table starts showing contention, and a read
     replica once reporting queries interfere with writes.
  4. **~150+ tenants.** Multi-AZ RDS for availability rather than
     performance, plus a caching layer if profiling justifies one.
  5. **Only if genuinely forced.** Reconsider sharding. RLS plus a single
     Postgres handles far more than instinct suggests; crossing this line
     costs more than it usually saves.
  Everything from stage 3 on is in the "do not build speculatively" list in
  CLAUDE.md. The staging exists so nobody pre-provisions for stage 4 while
  serving nine tenants.

## Access control within a firm

- **Everyone in a firm sees every matter. There is no per-matter access
  control in v1.** RLS gives tenant isolation; inside the tenant it is flat.
- Rationale: the target customer is a 2-5 person chamber where everyone
  already handles everyone's files, and the reference product shows no sign
  of per-matter restriction. Matter-level ACLs would be overhead nobody
  asked for, and a mis-assignment would make a lawyer's own work vanish.
- `assigned_advocate_id` and `matter_advocates` record **who is working on
  what**. They are not permission checks and must not quietly become one.
- Accountability comes from `audit_log` instead of gatekeeping — who viewed
  or downloaded which document, append-only, un-editable by the app.
- This is deliberately the easy direction to reverse. Every matter listing
  goes through a single query helper so a filter can be introduced in one
  place. Revisit when a firm large enough to want conflict walls shows up —
  that is a real signal, not a hypothetical.

## Migrations & the source of truth

- **SQLModel classes under `app/models/` are authoritative** for tables,
  columns, indexes and foreign keys. Alembic autogenerates from them.
- **schema.sql is a reference document, not the source of truth.** It stays
  readable and current by hand because it is the only place the whole design
  — security layer included — can be read end to end. Nothing is generated
  from it.
- **The security layer is hand-written in migration bodies.** Alembic
  `--autogenerate` cannot see RLS policies, `FORCE ROW LEVEL SECURITY`, the
  `auth_lookup_user` function, or extensions. Worse, it will cheerfully
  generate migrations that drop things it does not understand, so every
  generated migration gets read before it is applied.

## Packaging & deployment

- **No containers for v1.** A Python venv plus two systemd units (app and
  job worker) on a single EC2 instance, per stage 1 of the scaling roadmap.
- **The deciding reason is the development machine.** Docker cannot be
  installed on it. The main argument for containers is that the same
  artifact runs in dev and prod — but containerising only production would
  *split* dev and prod rather than unify them, which inverts the benefit
  and makes a production bug harder to reproduce locally, not easier.
- **The second usual argument does not apply either.** Containers earn
  their keep by pinning system-level dependencies, and our surface is
  unusually thin: Python, pure-Python packages, and psycopg's binary
  wheels. No native toolchain, no system libraries. Precisely *because*
  OCR is cut from v1 there is no Tesseract — the one dependency that would
  make the case obvious.
- On a `t3.micro`, the Docker daemon also costs 100–200MB of a 1GB box, and
  systemd running two units is simpler than a container runtime on a single
  host.
- **The app is kept container-ready regardless**, and already is: config
  comes from the environment, files live in S3, the job queue is in
  Postgres, logs go to stdout. Nothing holds local state a container would
  break. A Dockerfile stays a short step away rather than a rewrite.
- **Revisit when any of these happen:**
  1. **OCR ships** — Tesseract plus its language data is a real system
     dependency, and that is the moment containers pay for themselves.
  2. **More than one app instance** behind a load balancer (roadmap
     stage 3).
  3. **Docker becomes available on the dev machine**, which removes the
     dev/prod split objection entirely.
- **Independent of the gateway decision.** Request-rate shaping needs a WAF
  or ALB in front of the app, and that is just as necessary with a venv
  deployment as with containers. Do not treat "we are not dockerising" as
  "we have no edge."
- CI can build images without Docker on the developer's machine, so that
  is never the blocker if the decision changes.

## Verified RLS behaviour (tested, not assumed)

Both of these were found by running the schema against Postgres 19 and
would have shipped as live bugs otherwise. Neither is visible by inspection.

- **`FORCE ROW LEVEL SECURITY` binds `SECURITY DEFINER` functions too.** A
  definer function owned by a non-superuser reads **zero rows** from a forced
  table. Under the original design `auth_lookup_user()` returned nothing and
  login was impossible. The usual escape is a `BYPASSRLS` owner, but only a
  true superuser can grant that attribute and RDS never gives you one — so
  `users` is `ENABLE` without `FORCE`, and every other table keeps `FORCE`.
  `lawit_app` is not the owner, so the request path stays fully constrained.
- **`current_setting('app.current_tenant', true)` returns an empty string,
  not NULL.** Once a GUC has been `SET LOCAL` in a session, later
  transactions that do not set it read back `''`, and `''::uuid` raises
  rather than yielding NULL. On a pooled connection every request that
  forgot to set tenant context would 500. All policies use
  `NULLIF(current_setting('app.current_tenant', true), '')::uuid`.
- Confirmed working by the same run: cross-tenant reads return nothing,
  cross-tenant writes are refused by policy, cross-tenant foreign keys are
  refused by the composite FKs, `audit_log` rejects DELETE, a 1.2M-character
  document indexes without failing its upload, and a duplicate email is
  rejected portal-wide.
