"""invitations

Revision ID: 2f7c91ab4d30
Revises: 1152163cbc31
Create Date: 2026-12-29

A firm can now have more than one person in it. Until this existed,
registration created an admin and there was no way to add anybody else —
so the role column was real and the role *gate* on deleting a document
was never exercised by anyone.

HAND-WRITTEN, like every migration here. Autogenerate sees the table and
the plain indexes; it cannot see the RLS policy, FORCE, or the partial
unique index below, and would drop them on the next generated migration
if they were not written here.

Note what is NOT in this table: the invitation token. It is a JWT we
sign, carrying the tenant id and the row id, so accepting an invitation
needs no new SECURITY DEFINER function — the signature yields a
trustworthy tenant id and the read becomes an ordinary scoped one. The
row holds only the invitation's state, which is what makes a link
revocable.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "2f7c91ab4d30"
down_revision: str | None = "1152163cbc31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE invitations (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id   UUID NOT NULL REFERENCES tenants(id),
            email       CITEXT NOT NULL,
            role        user_role NOT NULL DEFAULT 'attorney',
            invited_by  UUID NOT NULL,
            expires_at  TIMESTAMPTZ NOT NULL,
            accepted_at TIMESTAMPTZ,
            revoked_at  TIMESTAMPTZ,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT invitations_tenant_id_id_key UNIQUE (tenant_id, id),
            CONSTRAINT fk_invitations_invited_by
                FOREIGN KEY (tenant_id, invited_by) REFERENCES users (tenant_id, id)
        )
    """)

    # One live invitation per address per firm. Partial, because an
    # accepted or revoked invitation must not block a fresh one — a
    # colleague who lost the link needs to be invited again.
    op.execute("""
        CREATE UNIQUE INDEX uq_invitations_pending
            ON invitations (tenant_id, email)
         WHERE accepted_at IS NULL AND revoked_at IS NULL
    """)
    op.execute("CREATE INDEX idx_invitations_tenant ON invitations (tenant_id)")

    # FORCE, like every tenant-scoped table. `users` is the sole exception
    # and this is not it: nothing reads invitations without tenant context,
    # because the token supplies the context before the read.
    op.execute("ALTER TABLE invitations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE invitations FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant_isolation_invitations ON invitations
            USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
    """)

    # The app role must be granted on every NEW table. The deployment
    # grant is `GRANT ... ON ALL TABLES`, which covers only the tables
    # that existed when it ran — a table added later is invisible to
    # lawit_app, and the failure is a permission error in production that
    # no test on a superuser dev cluster would ever show. Conditional
    # because a local cluster usually has no lawit_app role at all.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lawit_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON invitations TO lawit_app;
            END IF;
        END
        $$
    """)


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation_invitations ON invitations")
    op.execute("DROP TABLE IF EXISTS invitations")
