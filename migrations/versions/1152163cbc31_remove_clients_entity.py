"""remove clients entity

Revision ID: 1152163cbc31
Revises: 8ba0339a9720
Create Date: 2026-12-07

Briefs become top level. There is no client record any more: a matter is
identified by its own number, title and — for litigation — the parties in
litigation_details.

HAND-WRITTEN, like every migration here. Autogenerate cannot see the RLS
policy on `clients` or any of the indexes created by hand in the initial
migration, and left to itself would drop the trigram and GIN indexes it
does not understand.

Order matters: the composite FK references the column, the column
references the table, so they come off in that order.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "1152163cbc31"
down_revision: str | None = "8ba0339a9720"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. The composite (tenant_id, client_id) FK into clients.
    op.execute("ALTER TABLE matters DROP CONSTRAINT matters_tenant_id_client_id_fkey")

    # 2. The index that existed to serve "all matters for this client".
    op.execute("DROP INDEX IF EXISTS idx_matters_tenant_client")

    # 3. The column itself.
    op.execute("ALTER TABLE matters DROP COLUMN client_id")

    # 4. The table's RLS policy, then the table. DROP TABLE would take the
    #    policy, the index and the updated_at trigger with it, but dropping
    #    the policy explicitly keeps this readable as the inverse of the
    #    initial migration.
    op.execute("DROP POLICY IF EXISTS tenant_isolation_clients ON clients")
    op.execute("DROP INDEX IF EXISTS idx_clients_tenant")
    op.execute("DROP TABLE clients")


def downgrade() -> None:
    # Deliberately irreversible. Recreating an empty `clients` table and a
    # nullable client_id would restore the shape and none of the data, and
    # matters.client_id was NOT NULL — so there is no value to put back.
    # A downgrade that silently succeeds here would be a lie.
    raise NotImplementedError(
        "Dropping clients is one-way: the rows and every matter's client_id "
        "are gone. Restore from a backup taken before this migration."
    )
