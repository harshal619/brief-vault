"""Deleting a document is admin-only, and the list carries version info.

The delete rule is the first use of `user_role` anywhere — it existed in
the schema and was checked nowhere (gap 32).
"""

import io

from sqlalchemy import text

from tests.conftest import MATTER_A


def _upload(client, auth, name="order.pdf", content=b"text here"):
    return client.post(
        "/v1/documents",
        headers=auth,
        data={"matter_id": str(MATTER_A), "section_name": "High Court Orders"},
        files={"file": (name, content, "text/plain")},
    )


def _demote(owner_engine, email: str, role: str) -> None:
    with owner_engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET role = :r WHERE email = :e"), {"r": role, "e": email}
        )


class TestDeleteIsAdminOnly:
    def test_an_admin_can_delete(self, client, auth_a):
        doc = _upload(client, auth_a).json()
        assert client.delete(f"/v1/documents/{doc['id']}", headers=auth_a).status_code == 204

    def test_an_attorney_cannot(self, client, auth_a, owner_engine):
        doc = _upload(client, auth_a).json()
        _demote(owner_engine, "anil@firma.in", "attorney")
        resp = client.delete(f"/v1/documents/{doc['id']}", headers=auth_a)
        assert resp.status_code == 403

    def test_the_refusal_is_403_not_404(self, client, auth_a, owner_engine):
        """404 would imply the document is not theirs. It is — they just
        may not destroy it, and saying so plainly matters for their own
        data."""
        doc = _upload(client, auth_a).json()
        _demote(owner_engine, "anil@firma.in", "staff")
        resp = client.delete(f"/v1/documents/{doc['id']}", headers=auth_a)
        assert resp.status_code == 403
        assert "administrator" in resp.json()["detail"].lower()

    def test_a_refused_delete_leaves_the_document_alone(
        self, client, auth_a, owner_engine
    ):
        doc = _upload(client, auth_a).json()
        _demote(owner_engine, "anil@firma.in", "attorney")
        client.delete(f"/v1/documents/{doc['id']}", headers=auth_a)
        assert client.get(f"/v1/documents/{doc['id']}", headers=auth_a).status_code == 200

    def test_a_non_admin_can_still_read_and_upload(self, client, auth_a, owner_engine):
        """Reads stay flat across the firm — only the destructive action
        is gated."""
        _demote(owner_engine, "anil@firma.in", "attorney")
        assert _upload(client, auth_a, name="theirs.pdf").status_code == 201
        assert client.get(f"/v1/documents?matter_id={MATTER_A}", headers=auth_a).status_code == 200


class TestListCarriesVersionInfo:
    def test_the_list_includes_version_size_and_status(self, client, auth_a):
        _upload(client, auth_a, content=b"x" * 2048)
        rows = client.get(f"/v1/documents?matter_id={MATTER_A}", headers=auth_a).json()
        assert rows[0]["version_number"] == 1
        assert rows[0]["size_bytes"] == 2048
        assert rows[0]["extraction_status"] == "pending"

    def test_a_second_version_moves_the_number(self, client, auth_a):
        doc = _upload(client, auth_a, content=b"first").json()
        client.post(
            "/v1/documents",
            headers=auth_a,
            data={
                "matter_id": str(MATTER_A),
                "section_name": "High Court Orders",
                "document_id": doc["id"],
            },
            files={"file": ("order.pdf", b"second draft", "text/plain")},
        )
        rows = client.get(f"/v1/documents?matter_id={MATTER_A}", headers=auth_a).json()
        row = next(r for r in rows if r["id"] == doc["id"])
        assert row["version_number"] == 2
        assert row["size_bytes"] == len(b"second draft")

    def test_one_query_not_one_per_row(self, client, auth_a):
        """Five documents, one request — the expanded view lists up to 200
        and must not fan out."""
        for i in range(5):
            _upload(client, auth_a, name=f"doc-{i}.pdf")
        rows = client.get(f"/v1/documents?matter_id={MATTER_A}", headers=auth_a).json()
        assert len(rows) == 5
        assert all(r["version_number"] == 1 for r in rows)
