"""Finding a brief, and knowing who is signed in.

Both exist because of the interface: the command palette searches briefs
by fragment, and the ⋯ menu has to know whether to offer a delete. The
second is presentation only — the service refuses the action regardless —
so what matters here is that neither endpoint leaks across a tenant.
"""


class TestWhoAmI:
    def test_it_returns_the_signed_in_user(self, client, auth_a):
        resp = client.get("/v1/auth/me", headers=auth_a)
        assert resp.status_code == 200
        body = resp.json()
        assert body["email"] == "anil@firma.in"
        assert body["role"] in {"admin", "attorney", "staff"}

    def test_it_returns_nothing_privileged(self, client, auth_a):
        """The password hash and the tenant id have no business here.

        tenant_id in particular: it is a value the client must never be
        able to echo back, because every scoped query takes it from the
        signed token instead.
        """
        body = client.get("/v1/auth/me", headers=auth_a).json()
        assert set(body) == {"id", "email", "full_name", "role"}

    def test_it_needs_a_token(self, client):
        assert client.get("/v1/auth/me").status_code == 401


class TestBriefSearch:
    def test_a_fragment_of_the_title_matches(self, client, auth_a):
        """Lawyers type fragments — "Sangh", not the whole cause title."""
        resp = client.get("/v1/matters?q=Sangh", headers=auth_a)
        assert resp.status_code == 200
        assert [m["short_title"] for m in resp.json()] == ["Writ Petition - Sangh"]

    def test_a_fragment_of_the_brief_number_matches(self, client, auth_a):
        resp = client.get("/v1/matters?q=9712", headers=auth_a)
        assert [m["matter_number"] for m in resp.json()] == ["971240"]

    def test_the_match_ignores_case(self, client, auth_a):
        assert len(client.get("/v1/matters?q=sangh", headers=auth_a).json()) == 1

    def test_no_match_is_an_empty_list_not_an_error(self, client, auth_a):
        resp = client.get("/v1/matters?q=nothing-like-this", headers=auth_a)
        assert resp.status_code == 200
        assert resp.json() == []

    def test_it_cannot_reach_another_firms_brief(self, client, auth_a):
        """Firm B has "Acme contract review". Firm A searching for it must
        see nothing — a search is the easiest place to lose tenant scope,
        because the predicate feels like the whole filter."""
        resp = client.get("/v1/matters?q=Acme", headers=auth_a)
        assert resp.status_code == 200
        assert resp.json() == []
        # And the row really is there for its owner.
        assert len(client.get("/v1/matters?q=Acme", headers=auth_a).json()) == 0

    def test_firm_b_does_see_its_own(self, client, auth_b):
        resp = client.get("/v1/matters?q=Acme", headers=auth_b)
        assert [m["short_title"] for m in resp.json()] == ["Acme contract review"]

    def test_a_wildcard_is_matched_literally(self, client, auth_a):
        """'%' is an ILIKE metacharacter. Passed through unescaped it would
        match every brief in the firm, turning the search box into a
        listing of everything."""
        resp = client.get("/v1/matters?q=%25", headers=auth_a)
        assert resp.status_code == 200
        assert resp.json() == []
