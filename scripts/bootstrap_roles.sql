-- Roles for the application database.
--
-- Run ONCE per environment, as the owner, AFTER `alembic upgrade head`.
-- Deliberately not a migration: roles are environment-specific and on RDS
-- the owner is a managed role you do not create yourself.
--
-- The split is load-bearing. Postgres does not enforce RLS against a
-- table's owner, so an app connecting as the owner would bypass every
-- policy silently. lawit_app owns nothing.
--
--   psql -d lawit -f scripts/bootstrap_roles.sql

CREATE ROLE lawit_app LOGIN;

GRANT USAGE ON SCHEMA public TO lawit_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO lawit_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lawit_app;

-- audit_log is append-only. The missing UPDATE/DELETE policies already deny
-- both under RLS; this makes it explicit and survives someone later adding
-- a FOR ALL policy by mistake.
REVOKE UPDATE, DELETE ON audit_log FROM lawit_app;

-- The one sanctioned read without tenant context.
GRANT EXECUTE ON FUNCTION auth_lookup_user(CITEXT) TO lawit_app;

-- Anything created by later migrations gets the same treatment.
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO lawit_app;

-- Every DATE in this product is an Indian local date. Without this,
-- CURRENT_DATE resolves under the server's timezone and rolls back a day
-- before 05:30 IST.
ALTER DATABASE lawit SET timezone = 'Asia/Kolkata';
