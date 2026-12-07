"""Constraints the API cannot reach.

Composite foreign keys on `(tenant_id, parent_id)` are the second line of
defence behind RLS: FK checks run with the referencing table's privileges
and ignore row-level security, so a single-column FK would let an
application bug link one tenant's row to another tenant's parent.

Over HTTP that can never be demonstrated — RLS hides the other tenant's
row first, so the endpoint returns 404 from the policy and the constraint
is never consulted. These tests therefore run as the OWNER, in raw SQL,
which is the only way to put the question to the database directly.

They replace `test_cannot_attach_a_matter_to_another_firms_client`, which
was the only coverage of this rule until the clients entity was removed.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.conftest import MATTER_A, MATTER_B, TENANT_A, TENANT_B


def _user_of(conn, tenant_id):
    return conn.execute(
        text("SELECT id FROM users WHERE tenant_id = :t LIMIT 1"), {"t": tenant_id}
    ).scalar()


class TestCompositeForeignKeys:
    def test_document_cannot_point_at_another_tenants_matter(self, owner_engine):
        """Tenant A's document, tenant B's matter. The composite FK on
        (tenant_id, matter_id) is the only thing that refuses this."""
        with owner_engine.begin() as conn:
            with pytest.raises(IntegrityError) as exc:
                conn.execute(
                    text("""
                        INSERT INTO documents
                            (tenant_id, matter_id, section_name, file_name, created_by)
                        VALUES (:ta, :mb, 'Orders', 'smuggled.pdf', :ua)
                    """),
                    {"ta": TENANT_A, "mb": MATTER_B, "ua": _user_of(conn, TENANT_A)},
                )
        assert "foreign key" in str(exc.value).lower()

    def test_version_cannot_point_at_another_tenants_document(self, owner_engine):
        with owner_engine.begin() as conn:
            doc_id = conn.execute(
                text("""
                    INSERT INTO documents
                        (tenant_id, matter_id, section_name, file_name, created_by)
                    VALUES (:tb, :mb, 'Orders', 'theirs.pdf', :ub)
                    RETURNING id
                """),
                {"tb": TENANT_B, "mb": MATTER_B, "ub": _user_of(conn, TENANT_B)},
            ).scalar()

        with owner_engine.begin() as conn:
            with pytest.raises(IntegrityError) as exc:
                conn.execute(
                    text("""
                        INSERT INTO document_versions
                            (tenant_id, document_id, version_number, storage_key,
                             mime_type, size_bytes, uploaded_by)
                        VALUES (:ta, :doc, 1, 'k', 'application/pdf', 1, :ua)
                    """),
                    {"ta": TENANT_A, "doc": doc_id, "ua": _user_of(conn, TENANT_A)},
                )
        assert "foreign key" in str(exc.value).lower()

    def test_litigation_details_cannot_cross_tenants(self, owner_engine):
        with owner_engine.begin() as conn:
            with pytest.raises(IntegrityError) as exc:
                conn.execute(
                    text("""
                        INSERT INTO litigation_details (matter_id, tenant_id, hc_no)
                        VALUES (:mb, :ta, '12950')
                    """),
                    {"mb": MATTER_B, "ta": TENANT_A},
                )
        assert "foreign key" in str(exc.value).lower()

    def test_the_same_insert_succeeds_within_one_tenant(self, owner_engine):
        """Proves the tests above fail for the tenant mismatch and not
        because the statement is malformed."""
        with owner_engine.begin() as conn:
            doc_id = conn.execute(
                text("""
                    INSERT INTO documents
                        (tenant_id, matter_id, section_name, file_name, created_by)
                    VALUES (:ta, :ma, 'Orders', 'ours.pdf', :ua)
                    RETURNING id
                """),
                {"ta": TENANT_A, "ma": MATTER_A, "ua": _user_of(conn, TENANT_A)},
            ).scalar()
        assert doc_id is not None


class TestClientsAreGone:
    def test_the_table_no_longer_exists(self, owner_engine):
        with owner_engine.begin() as conn:
            assert conn.execute(text("SELECT to_regclass('public.clients')")).scalar() is None

    def test_matters_has_no_client_column(self, owner_engine):
        with owner_engine.begin() as conn:
            cols = conn.execute(
                text("""
                    SELECT column_name FROM information_schema.columns
                     WHERE table_name = 'matters'
                """)
            ).scalars().all()
        assert "client_id" not in cols

    def test_a_brief_needs_only_a_number_and_a_title(self, client, auth_a):
        """The point of removing the entity: creating a brief takes two
        fields, which is what the case-tracking workflow needs."""
        resp = client.post(
            "/v1/matters",
            headers=auth_a,
            json={"matter_number": "990001", "short_title": "Bare minimum"},
        )
        assert resp.status_code == 201
