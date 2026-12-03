"""The tests that decide whether this architecture works.

Everything here goes through real HTTP against a real Postgres as the real
application role. If any of these start failing, stop and fix it before
anything else — a leak here is the whole product.
"""

from tests.conftest import CLIENT_A, CLIENT_B, MATTER_A, MATTER_B


class TestTenantIsolation:
    def test_firm_sees_only_its_own_matters(self, client, auth_a, auth_b):
        a = client.get("/v1/matters", headers=auth_a).json()
        b = client.get("/v1/matters", headers=auth_b).json()

        assert [m["matter_number"] for m in a] == ["971240"]
        assert [m["matter_number"] for m in b] == ["883311"]

    def test_fetching_another_firms_matter_by_id_is_a_404(self, client, auth_a):
        """Not 403. A matter in another tenant must be indistinguishable
        from one that does not exist, or the endpoint becomes an oracle
        for which Brief Nos. exist elsewhere on the platform."""
        resp = client.get(f"/v1/matters/{MATTER_B}", headers=auth_a)
        assert resp.status_code == 404

    def test_firm_sees_only_its_own_clients(self, client, auth_a, auth_b):
        a = client.get("/v1/clients", headers=auth_a).json()
        b = client.get("/v1/clients", headers=auth_b).json()

        assert [c["name"] for c in a] == ["Bharat Dalit Sevak Sangh"]
        assert [c["name"] for c in b] == ["Acme Industries"]

    def test_cannot_attach_a_matter_to_another_firms_client(self, client, auth_a):
        """The composite FK on (tenant_id, client_id) is what stops this.
        A single-column FK would have allowed it, because FK checks do not
        respect RLS."""
        resp = client.post(
            "/v1/matters",
            headers=auth_a,
            json={
                "client_id": str(CLIENT_B),
                "matter_number": "999001",
                "short_title": "Cross-tenant attempt",
            },
        )
        assert resp.status_code == 400

    def test_new_matter_is_visible_to_its_own_firm_only(self, client, auth_a, auth_b):
        created = client.post(
            "/v1/matters",
            headers=auth_a,
            json={
                "client_id": str(CLIENT_A),
                "matter_number": "971241",
                "short_title": "Second brief",
            },
        )
        assert created.status_code == 201

        assert len(client.get("/v1/matters", headers=auth_a).json()) == 2
        assert len(client.get("/v1/matters", headers=auth_b).json()) == 1


class TestAuthentication:
    def test_login_works_despite_rls_on_users(self, client):
        """`users` has RLS and login has no tenant context yet. This only
        passes because auth_lookup_user() is SECURITY DEFINER and `users`
        is not FORCEd — see the RLS notes in the architecture doc."""
        resp = client.post(
            "/v1/auth/login", json={"email": "anil@firma.in", "password": "correct-horse-battery-staple"}
        )
        assert resp.status_code == 200
        assert resp.json()["access_token"]

    def test_wrong_password_is_rejected(self, client):
        resp = client.post("/v1/auth/login", json={"email": "anil@firma.in", "password": "wrong"})
        assert resp.status_code == 401

    def test_unknown_email_is_rejected_the_same_way(self, client):
        """Identical status and body to a wrong password, so the endpoint
        does not confirm which addresses have accounts."""
        wrong_pw = client.post(
            "/v1/auth/login", json={"email": "anil@firma.in", "password": "wrong"}
        )
        no_user = client.post(
            "/v1/auth/login", json={"email": "nobody@nowhere.in", "password": "wrong"}
        )
        assert no_user.status_code == wrong_pw.status_code == 401
        assert no_user.json() == wrong_pw.json()

    def test_no_token_is_rejected(self, client):
        assert client.get("/v1/matters").status_code == 401

    def test_garbage_token_is_rejected(self, client):
        resp = client.get("/v1/matters", headers={"Authorization": "Bearer not.a.jwt"})
        assert resp.status_code == 401


class TestMatterNumber:
    def test_duplicate_brief_no_is_a_409_not_a_500(self, client, auth_a):
        """Brief No. is typed in by the user, so a collision is ordinary
        form validation."""
        body = {
            "client_id": str(CLIENT_A),
            "matter_number": "971240",  # already seeded
            "short_title": "Duplicate",
        }
        resp = client.post("/v1/matters", headers=auth_a, json=body)
        assert resp.status_code == 409
        assert "971240" in resp.json()["detail"]

    def test_same_brief_no_is_fine_in_a_different_firm(self, client, auth_b):
        """Uniqueness is per tenant, not global. Two firms numbering their
        own briefs must not collide with each other."""
        resp = client.post(
            "/v1/matters",
            headers=auth_b,
            json={
                "client_id": str(CLIENT_B),
                "matter_number": "971240",
                "short_title": "Same number, different firm",
            },
        )
        assert resp.status_code == 201


class TestSections:
    def test_litigation_matter_offers_the_full_reference_taxonomy(self, client, auth_a):
        sections = client.get(f"/v1/matters/{MATTER_A}/sections", headers=auth_a).json()
        assert len(sections) == 20
        assert sections[0] == "High Court Orders"
        assert "Brief Return" in sections
        # Dropped deliberately — see architecture-decisions.md.
        assert "Merged Matters" not in sections
        assert "Voice Files" not in sections
        assert "Mumbai Briefs" not in sections

    def test_non_litigation_matter_offers_a_different_list(self, client, auth_b):
        sections = client.get(f"/v1/matters/{MATTER_B}/sections", headers=auth_b).json()
        assert "Agreements & Contracts" in sections
        assert "High Court Orders" not in sections
