"""updated_at trigger and login throttle

Revision ID: 8ba0339a9720
Revises: 0de05f45fb9f
Create Date: 2026-12-03

HAND-CORRECTED. Autogenerate produced 15 destructive operations here,
trying to DROP every index and foreign key the previous migration created
by hand — the trigram indexes, the GIN search index, the partial jobs
index, the composite current_version FK. It cannot see them in the model
metadata, so it concluded they were removed.

This is the exact failure CLAUDE.md and implementation-rules.md warn about.
Everything below is deliberate; the drops were deleted.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "8ba0339a9720"
down_revision: str | None = "0de05f45fb9f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Tables carrying updated_at. The ORM's onupdate covers writes through
# SQLAlchemy; this trigger covers the job worker and any raw SQL, which
# bypass it entirely. Without the trigger, updated_at silently equals
# created_at forever.
_UPDATED_AT_TABLES = ("clients", "matters", "documents", "jobs")


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$
    """)
    for table in _UPDATED_AT_TABLES:
        op.execute(f"""
            CREATE TRIGGER trg_{table}_updated_at
            BEFORE UPDATE ON {table}
            FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """)

    # Login throttling. Deliberately NOT tenant-scoped and no RLS: login
    # happens before any tenant is known. Postgres-backed rather than
    # in-memory so the counter survives restarts and holds across app
    # instances — we have no Redis by design.
    op.create_table(
        "login_attempts",
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column("email", postgresql.CITEXT(), nullable=False),
        sa.Column("client_ip", sa.Text(), nullable=True),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column(
            "attempted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    # Partial on failures only: the throttle never counts successes, and
    # successful logins are the overwhelming majority of rows.
    op.execute("""
        CREATE INDEX idx_login_attempts_email_time
            ON login_attempts (email, attempted_at DESC)
            WHERE NOT succeeded
    """)
    op.execute("""
        CREATE INDEX idx_login_attempts_ip_time
            ON login_attempts (client_ip, attempted_at DESC)
            WHERE NOT succeeded
    """)


def downgrade() -> None:
    op.drop_table("login_attempts")
    for table in _UPDATED_AT_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_updated_at ON {table}")
    op.execute("DROP FUNCTION IF EXISTS set_updated_at()")
