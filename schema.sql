-- =================================================================
-- Legal Document & Matter Management Platform — Core Schema
-- Target: Postgres 15+ (RDS)
-- =================================================================

-- -----------------------------------------------------------------
-- 0. DATABASE SETTINGS & ROLES
--
-- TIMEZONE: timestamps are TIMESTAMPTZ and are always stored as UTC
-- internally, but the session timezone decides what CURRENT_DATE and
-- date_trunc() mean. This is an India-only product and every DATE
-- column here (opened_date, hearing_date, order_date) is an Indian
-- local date — a hearing listed for the 14th is the 14th in Delhi.
-- On RDS the default session timezone is UTC, which would make
-- CURRENT_DATE return *yesterday* between 00:00 and 05:30 IST.
--
--   ALTER DATABASE <dbname> SET timezone = 'Asia/Kolkata';
--
-- ROLES: Postgres does NOT enforce RLS against a table's owner. If the
-- application connects as the role that owns these tables, every policy
-- in section 10 is silently skipped and tenant isolation does not exist
-- — with no error to warn you. Two roles are therefore required:
--
--   lawit_owner  — owns the tables, runs migrations, never serves requests
--   lawit_app    — the FastAPI connection; owns nothing, holds DML grants only
--
-- Section 10 additionally applies FORCE ROW LEVEL SECURITY so that even
-- the owner is subject to the policies. Create the roles out-of-band
-- (they are environment-specific), then:
--
--   GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO lawit_app;
--   REVOKE UPDATE, DELETE ON audit_log FROM lawit_app;
--
-- ON ALL TABLES covers only the tables that exist when it runs. A table
-- added by a later migration is invisible to lawit_app until it is
-- granted — and the failure is a permission error in production that a
-- dev cluster running as superuser would never show. Every migration
-- that creates a table therefore grants on it explicitly.
-- -----------------------------------------------------------------

-- -----------------------------------------------------------------
-- 1. EXTENSIONS
-- -----------------------------------------------------------------
CREATE EXTENSION IF NOT EXISTS pgcrypto;   -- gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS citext;     -- case-insensitive email matching
CREATE EXTENSION IF NOT EXISTS pg_trgm;    -- substring search on names/titles

-- -----------------------------------------------------------------
-- 2. ENUM TYPES
-- -----------------------------------------------------------------
CREATE TYPE user_role          AS ENUM ('admin', 'attorney', 'staff');
CREATE TYPE matter_type_enum   AS ENUM ('litigation', 'non_litigation');
CREATE TYPE matter_status_enum AS ENUM ('open', 'on_hold', 'closed');
CREATE TYPE field_type_enum    AS ENUM ('text', 'textarea', 'number', 'date', 'select');
CREATE TYPE extraction_status_enum AS ENUM ('pending', 'indexed', 'not_searchable_scanned', 'failed');
CREATE TYPE audit_action_enum  AS ENUM ('view', 'create', 'update', 'delete', 'download');
CREATE TYPE job_status_enum    AS ENUM ('pending', 'processing', 'completed', 'failed');
CREATE TYPE party_role_enum    AS ENUM ('petitioner', 'respondent');
CREATE TYPE matter_side_enum   AS ENUM ('civil', 'criminal');

-- -----------------------------------------------------------------
-- 3. TENANTS & USERS
--
-- CROSS-TENANT FOREIGN KEYS: foreign key checks run with the privileges
-- of the referencing table and do not respect RLS, so a plain
-- `REFERENCES matters(id)` lets an application bug point one tenant's row
-- at another tenant's parent. Every tenant-scoped table therefore carries
-- UNIQUE (tenant_id, id) and every FK between them is composite on
-- (tenant_id, parent_id). That makes a cross-tenant link impossible at the
-- database level rather than merely unlikely.
-- -----------------------------------------------------------------
CREATE TABLE tenants (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    email           CITEXT NOT NULL,
    hashed_password TEXT NOT NULL,
    full_name       TEXT NOT NULL,
    role            user_role NOT NULL DEFAULT 'attorney',
    is_active       BOOLEAN NOT NULL DEFAULT true,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Email is unique across the WHOLE portal, not per tenant. Login
    -- happens before any tenant is known, so the address must by itself
    -- identify which tenant to open. Cost: an advocate working across two
    -- firms needs two addresses. This is the easy direction to reverse —
    -- relaxing to per-tenant later is a one-line drop; tightening later
    -- would mean reconciling live collisions.
    UNIQUE (email),
    UNIQUE (tenant_id, id)
);

-- The ONLY sanctioned way to read a row before tenant context exists.
-- Login cannot set app.current_tenant until it knows the tenant, and
-- FORCE RLS blocks even the owner, so authentication needs this one
-- narrow door. Returns auth columns only — never widen it, and never add
-- a second SECURITY DEFINER function without a comparably hard reason.
-- Must be owned by lawit_owner, and `users` must stay un-FORCEd for this to
-- read anything at all — see the note above the users policy in section 10.
CREATE FUNCTION auth_lookup_user(p_email CITEXT)
RETURNS TABLE (id UUID, tenant_id UUID, hashed_password TEXT)
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT u.id, u.tenant_id, u.hashed_password
      FROM users u
     WHERE u.email = p_email
       AND u.is_active;
$$;

-- -----------------------------------------------------------------
-- 3b. INVITATIONS
-- How a firm gets a second person. Registration creates one admin; every
-- other user arrives through here.
--
-- NOTE WHAT IS NOT IN THIS TABLE: the invitation token. It is a JWT the
-- application signs, carrying the tenant id and this row's id. The person
-- accepting has no session, so there is no tenant context to read this
-- row with — and rather than add a second SECURITY DEFINER function,
-- verifying our own signature yields a tenant id the request may adopt,
-- after which the read is an ordinary scoped one. Same ordering trick as
-- registration (section 3), no new bypass.
--
-- The row therefore holds only the invitation's STATE. That is what makes
-- a link that has leaked revocable instead of permanent.
--
-- Both token types are signed with the same key, so each carries a `typ`
-- claim and every reader checks it. Without that, an invitation link —
-- which travels by email and is far more exposed than a session — would
-- be accepted as a bearer token.
-- -----------------------------------------------------------------
CREATE TABLE invitations (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   UUID NOT NULL REFERENCES tenants(id),
    email       CITEXT NOT NULL,
    role        user_role NOT NULL DEFAULT 'attorney',
    invited_by  UUID NOT NULL,
    -- Belt and braces with the token's own exp: the database keeps its
    -- own say in how long an invitation lives.
    expires_at  TIMESTAMPTZ NOT NULL,
    accepted_at TIMESTAMPTZ,
    revoked_at  TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, invited_by) REFERENCES users (tenant_id, id)
);
-- One LIVE invitation per address per firm. Partial, because an accepted
-- or revoked one must not block a fresh invitation to the same colleague.
CREATE UNIQUE INDEX uq_invitations_pending
    ON invitations (tenant_id, email)
 WHERE accepted_at IS NULL AND revoked_at IS NULL;
CREATE INDEX idx_invitations_tenant ON invitations (tenant_id);

-- -----------------------------------------------------------------
-- 4. MATTERS
-- "Matter" = what the reference product calls a "Brief".
--
-- There is NO client entity. It was removed on 7 Dec 2026: a brief is top
-- level, identified by its own number and title and — for litigation — by
-- the parties in litigation_details. The cost, accepted knowingly: a
-- non-litigation matter has no record of whose it is beyond its title.
-- -----------------------------------------------------------------
CREATE TABLE matters (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id),
    matter_type             matter_type_enum NOT NULL DEFAULT 'non_litigation',
    -- "Brief No." — entered by the user, not generated by us. The reference
    -- product shows it as a free-text field holding opaque, non-sequential
    -- values of varying length (e.g. 971240 converted from 9403970), so it
    -- stays TEXT and we never try to derive the next one. A duplicate is a
    -- validation error on the form ("Brief No. already in use"), not a 500.
    matter_number           TEXT NOT NULL,
    short_title             TEXT NOT NULL,
    status                  matter_status_enum NOT NULL DEFAULT 'open',
    assigned_advocate_id    UUID,
    related_matter_id       UUID,   -- "Merged Matters" link
    converted_from_matter_id UUID,  -- "Converted From" — temp brief -> permanent number
    cnr                     TEXT,                           -- litigation only; eCourts Case Number Record
    opened_date             DATE NOT NULL DEFAULT CURRENT_DATE,  -- "Brief Date"; IST, see section 0
    closed_date             DATE,
    custom_fields           JSONB NOT NULL DEFAULT '{}'::jsonb,  -- true one-offs beyond litigation_details below
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, assigned_advocate_id)     REFERENCES users   (tenant_id, id),
    FOREIGN KEY (tenant_id, related_matter_id)        REFERENCES matters (tenant_id, id),
    FOREIGN KEY (tenant_id, converted_from_matter_id) REFERENCES matters (tenant_id, id)
);

-- A given court case (CNR) should map to one matter per tenant
CREATE UNIQUE INDEX uq_matters_tenant_cnr ON matters (tenant_id, cnr) WHERE cnr IS NOT NULL;
CREATE UNIQUE INDEX uq_matters_tenant_number ON matters (tenant_id, matter_number);
CREATE INDEX idx_matters_custom_fields ON matters USING GIN (custom_fields);
-- Substring search on the matter title (see document_versions.search_vector
-- for why names are indexed separately from document content).
CREATE INDEX idx_matters_short_title_trgm ON matters USING GIN (short_title gin_trgm_ops);

-- Associate Advocates (multi-select in the reference screenshots)
CREATE TABLE matter_advocates (
    matter_id   UUID NOT NULL,
    user_id     UUID NOT NULL,
    tenant_id   UUID NOT NULL REFERENCES tenants(id),
    PRIMARY KEY (matter_id, user_id),
    FOREIGN KEY (tenant_id, matter_id) REFERENCES matters (tenant_id, id),
    FOREIGN KEY (tenant_id, user_id)   REFERENCES users   (tenant_id, id)
);
CREATE INDEX idx_matter_advocates_tenant ON matter_advocates (tenant_id);

-- -----------------------------------------------------------------
-- 4b. LITIGATION DETAILS
-- A 1:1 extension of matters, populated only when matter_type =
-- 'litigation'. Keeps these structured, searchable, HC/SC-specific
-- fields off the universal matters table (where they'd be null
-- for every non-litigation matter) while still giving them real
-- typed columns and indexes — these are exactly the fields the
-- reference tool's search screen filters by, so JSONB would have
-- made them needlessly awkward to query.
-- -----------------------------------------------------------------
CREATE TABLE litigation_details (
    matter_id               UUID PRIMARY KEY,
    tenant_id               UUID NOT NULL REFERENCES tenants(id),
    hc_type                 TEXT,       -- e.g. "Writ Petition (DB)"
    hc_no                   TEXT,
    hc_year                 TEXT,
    stamp_no                TEXT,
    stamp_year              TEXT,
    sc_type                 TEXT,
    sc_no                   TEXT,
    diary_no                TEXT,
    matter_year             TEXT,
    party_role              party_role_enum,     -- "P/R"
    advocate_on_record      TEXT,
    is_counsel_matter       BOOLEAN,
    counsel_details         TEXT,
    website_status          TEXT,                -- e.g. "PRE-ADMISSION" — stage, varies by court
    website_status_as_on    DATE,
    registered_mobile       TEXT,                -- for eCourts SMS/registration, not the client's main contact
    district                TEXT,
    petitioner              TEXT,
    respondent              TEXT,
    respondent_count        INT,
    opposing_advocates      TEXT,
    brief_note_status       TEXT,                -- e.g. "Not Prepared"
    territorial_bench       TEXT,
    side                    matter_side_enum,
    -- NOTE: "the physical brief has been scanned into the system". Unrelated
    -- to document_versions.extraction_status = 'not_searchable_scanned',
    -- which means "this PDF carries no text layer".
    is_scanned              BOOLEAN,
    act                     TEXT,
    instructing_advocate    TEXT,
    noc_status              TEXT,
    brief_return_ack        TEXT,
    case_link               TEXT,
    FOREIGN KEY (tenant_id, matter_id) REFERENCES matters (tenant_id, id)
);
CREATE INDEX idx_litigation_details_tenant ON litigation_details (tenant_id);
CREATE INDEX idx_litigation_details_hc_stamp ON litigation_details (tenant_id, hc_no, stamp_no);

-- -----------------------------------------------------------------
-- 5. FIELD DEFINITIONS
-- Validates matters.custom_fields. For now, YOU configure these
-- rows per tenant directly (no self-service UI yet) — see the
-- custom-fields discussion: this is the escape hatch, not a
-- full form-builder.
-- -----------------------------------------------------------------
CREATE TABLE field_definitions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    matter_type     matter_type_enum NOT NULL,
    field_name      TEXT NOT NULL,
    field_type      field_type_enum NOT NULL,
    allowed_values  JSONB,              -- populated when field_type = 'select'
    is_required     BOOLEAN NOT NULL DEFAULT false,
    sort_order      INT NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, matter_type, field_name)
);

-- -----------------------------------------------------------------
-- 6. DOCUMENTS & VERSIONS
-- Files live in S3; only metadata and extracted text live here.
-- Every re-upload creates a new document_versions row, never
-- overwrites one (see: version history decision).
--
-- section_name is a plain category tag on the document itself —
-- not a separate entity. The list of categories a matter offers
-- (e.g. "Pleadings", "Orders", "Correspondence") lives in
-- application code, keyed by matter_type (see DEFAULT_SECTIONS).
-- The UI shows that fixed list as tabs/folders — including ones
-- with zero documents yet — by combining the default list with
-- any distinct section_name values already used on that matter
-- (covers one-off custom categories a lawyer typed in).
-- -----------------------------------------------------------------
CREATE TABLE documents (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES tenants(id),
    matter_id           UUID NOT NULL,
    section_name        TEXT NOT NULL,
    file_name           TEXT NOT NULL,
    current_version_id  UUID,   -- FK added below, after document_versions exists
    created_by          UUID NOT NULL,
    is_deleted          BOOLEAN NOT NULL DEFAULT false,
    deleted_at          TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, matter_id)  REFERENCES matters (tenant_id, id),
    FOREIGN KEY (tenant_id, created_by) REFERENCES users   (tenant_id, id)
);
CREATE INDEX idx_documents_matter_section ON documents (tenant_id, matter_id, section_name);
-- Filename search. Lawyers type fragments ("WP 1234"), which trigram
-- handles and tsvector does not. It also has to live here rather than in
-- search_vector below, because a generated column can only read its own
-- row and file_name is on this table.
CREATE INDEX idx_documents_file_name_trgm ON documents USING GIN (file_name gin_trgm_ops);

CREATE TABLE document_versions (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES tenants(id),
    document_id         UUID NOT NULL,
    -- Assigned by the application as max(version_number) + 1. Take a row
    -- lock on the parent document first (SELECT ... FROM documents WHERE
    -- id = $1 FOR UPDATE) or two concurrent uploads both compute the same
    -- number and one fails on the unique constraint below.
    version_number      INT NOT NULL,
    storage_key         TEXT NOT NULL,  -- tenant_x/matter_y/documents/doc_id/v{n}_{filename}
    mime_type           TEXT NOT NULL,
    size_bytes          BIGINT NOT NULL,
    checksum            TEXT,
    extraction_status   extraction_status_enum NOT NULL DEFAULT 'pending',
    extracted_text      TEXT,
    -- A tsvector cannot exceed 1MB, and this is a STORED generated column,
    -- so an oversized value would raise at INSERT and fail the whole upload.
    -- Capping the input at 600k characters keeps it comfortably under the
    -- ceiling: long documents lose only their tail from the index instead of
    -- being rejected outright. extracted_text itself is never truncated.
    search_vector       TSVECTOR GENERATED ALWAYS AS
                           (to_tsvector('english', left(coalesce(extracted_text, ''), 600000))) STORED,
    uploaded_by         UUID NOT NULL,
    uploaded_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, version_number),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, document_id) REFERENCES documents (tenant_id, id),
    FOREIGN KEY (tenant_id, uploaded_by) REFERENCES users     (tenant_id, id)
);
CREATE INDEX idx_document_versions_search ON document_versions USING GIN (search_vector);

ALTER TABLE documents
    ADD CONSTRAINT fk_documents_current_version
    FOREIGN KEY (tenant_id, current_version_id) REFERENCES document_versions (tenant_id, id);

-- -----------------------------------------------------------------
-- 7. LITIGATION CASE TRACKING
-- Populated by the background sync job polling the eCourts
-- aggregator (eCourtsIndia.com / Vakeel360), keyed off matters.cnr.
-- Non-critical path: if this sync fails, document features
-- must keep working unaffected.
--
-- IDEMPOTENCY: the job re-reads the same hearings and orders on every
-- poll, so it must be able to recognise what it already stored or it
-- will insert a fresh copy each night. external_id is that key — the
-- aggregator's own identifier for the row where it provides one, else a
-- deterministic hash the job computes over the row's natural fields.
-- Writes go through INSERT ... ON CONFLICT DO UPDATE, never plain INSERT.
-- -----------------------------------------------------------------
CREATE TABLE case_hearings (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    matter_id       UUID NOT NULL,
    external_id     TEXT NOT NULL,      -- aggregator id, or hash(hearing_date, purpose, judge)
    hearing_date    DATE NOT NULL,
    purpose         TEXT,
    judge           TEXT,
    status          TEXT,               -- as reported by the aggregator
    synced_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, matter_id) REFERENCES matters (tenant_id, id)
);
CREATE UNIQUE INDEX uq_case_hearings_external ON case_hearings (tenant_id, matter_id, external_id);
CREATE INDEX idx_case_hearings_matter ON case_hearings (tenant_id, matter_id, hearing_date);

CREATE TABLE case_orders (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES tenants(id),
    matter_id           UUID NOT NULL,
    external_id         TEXT NOT NULL,  -- aggregator id, or hash(order_date, title)
    order_date          DATE NOT NULL,
    title               TEXT,
    source_pdf_url      TEXT,                           -- aggregator's copy
    stored_document_id  UUID,                            -- once pulled into a matter's "Orders" section
    synced_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, matter_id)          REFERENCES matters   (tenant_id, id),
    FOREIGN KEY (tenant_id, stored_document_id) REFERENCES documents (tenant_id, id)
);
CREATE UNIQUE INDEX uq_case_orders_external ON case_orders (tenant_id, matter_id, external_id);
CREATE INDEX idx_case_orders_matter ON case_orders (tenant_id, matter_id, order_date);

-- -----------------------------------------------------------------
-- 8. AUDIT LOG
-- Append-only: see the split policies in section 10. The application
-- role can read and insert, never update or delete.
-- -----------------------------------------------------------------
CREATE TABLE audit_log (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   UUID NOT NULL REFERENCES tenants(id),
    user_id     UUID,
    action      audit_action_enum NOT NULL,
    entity_type TEXT NOT NULL,     -- 'document', 'matter', 'client', etc.
    entity_id   UUID NOT NULL,
    metadata    JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id)
);
CREATE INDEX idx_audit_log_tenant_entity ON audit_log (tenant_id, entity_type, entity_id);
-- Logging every 'view' makes this the largest table in the database.
-- Retention is a decision, not a build: pick a window (2 years is a
-- reasonable default for a legal product) and add a purge job before the
-- table gets large. Partitioning is premature until then.

-- -----------------------------------------------------------------
-- 9. BACKGROUND JOBS (simple Postgres-polling queue — no Redis/SQS yet)
-- -----------------------------------------------------------------
CREATE TABLE jobs (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   UUID REFERENCES tenants(id),   -- NULL for platform-wide jobs
    job_type    TEXT NOT NULL,                 -- 'extract_text', 'sync_case_status', etc.
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    status      job_status_enum NOT NULL DEFAULT 'pending',
    attempts    INT NOT NULL DEFAULT 0,
    max_attempts INT NOT NULL DEFAULT 5,       -- give up after this many, stop retrying forever
    locked_at   TIMESTAMPTZ,                   -- set when a worker claims the row
    last_error  TEXT,                          -- why the most recent attempt failed
    run_after   TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_jobs_status_run_after ON jobs (status, run_after);
-- A worker that dies mid-job leaves status = 'processing' forever and the
-- document stuck at extraction_status = 'pending'. A reaper sweeps rows
-- where status = 'processing' AND locked_at < now() - interval '15 minutes'
-- back to 'pending'. Claim rows with FOR UPDATE SKIP LOCKED.
CREATE INDEX idx_jobs_stuck ON jobs (locked_at) WHERE status = 'processing';

-- -----------------------------------------------------------------
-- 10. ROW-LEVEL SECURITY
-- Pattern: every tenant-scoped table checks tenant_id against a
-- session variable the app sets per-request with
-- `SET LOCAL app.current_tenant = '<uuid>'` inside the request's
-- transaction (SET LOCAL, not SET — a plain SET leaks across pooled
-- connections).
--
-- NULLIF(current_setting(..., true), '') is required in that exact shape.
-- The missing_ok form alone is not enough: once a GUC has been SET LOCAL in
-- a session, later transactions that do not set it read back an EMPTY STRING
-- rather than NULL, and ''::uuid raises "invalid input syntax for type uuid".
-- On a pooled connection that means every request which forgot to set tenant
-- context errors instead of simply seeing nothing. NULLIF folds both the
-- unset and the empty case to NULL, the policy then matches no rows, and the
-- request returns empty. (Fail-closed either way — but one of them is a bug.)
--
-- FORCE is applied to every table so that the policies bind the table
-- owner too. Without it, an app connecting as the owner bypasses RLS
-- entirely and silently — see section 0 on roles.
-- -----------------------------------------------------------------
ALTER TABLE matters ENABLE ROW LEVEL SECURITY;
ALTER TABLE matters FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_matters ON matters
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_documents ON documents
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

ALTER TABLE document_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_document_versions ON document_versions
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

ALTER TABLE case_hearings ENABLE ROW LEVEL SECURITY;
ALTER TABLE case_hearings FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_case_hearings ON case_hearings
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

ALTER TABLE case_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE case_orders FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_case_orders ON case_orders
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

-- users is the ONE table that is ENABLE but deliberately not FORCE.
-- Verified by experiment: under FORCE, a SECURITY DEFINER function owned by
-- a non-superuser owner reads 0 rows — RLS binds the definer too, so
-- auth_lookup_user() would return nothing and login could never succeed.
-- The usual escape is a BYPASSRLS owner, but only a true superuser can grant
-- that attribute and RDS never gives you one. Leaving users unforced lets the
-- owner-defined function read, while lawit_app (not the owner) stays fully
-- constrained by the policy below. The owner only ever runs migrations.
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_users ON users
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

ALTER TABLE field_definitions ENABLE ROW LEVEL SECURITY;
ALTER TABLE field_definitions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_field_definitions ON field_definitions
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

ALTER TABLE litigation_details ENABLE ROW LEVEL SECURITY;
ALTER TABLE litigation_details FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_litigation_details ON litigation_details
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

ALTER TABLE invitations ENABLE ROW LEVEL SECURITY;
ALTER TABLE invitations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_invitations ON invitations
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

ALTER TABLE matter_advocates ENABLE ROW LEVEL SECURITY;
ALTER TABLE matter_advocates FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_matter_advocates ON matter_advocates
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

-- audit_log is split rather than FOR ALL: the application may read its own
-- tenant's entries and append new ones, but must not be able to rewrite or
-- erase history. With no UPDATE or DELETE policy, RLS denies both by
-- default; the REVOKE in section 0 is belt-and-braces and guards against
-- someone adding a FOR ALL policy here later.
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log FORCE ROW LEVEL SECURITY;
CREATE POLICY audit_log_select ON audit_log FOR SELECT
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);
CREATE POLICY audit_log_insert ON audit_log FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

-- NOTE: jobs is intentionally omitted above — it's processed by an
-- internal worker, not queried through the per-request tenant context.
-- Apply the same policy pattern to it if that changes later.
