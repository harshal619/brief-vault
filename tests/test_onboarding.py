"""Self-serve registration.

The interesting assertions here are the isolation ones: a firm that signs
itself up must land in its own tenant with no visibility of anyone else,
without any administrator having touched the database.
"""

import pytest
from sqlalchemy import text

from tests.conftest import MATTER_A

GOOD = {
    "firm_name": "Rao & Associates",
    "full_name": "Priya Rao",
    "email": "new@firmc.in",
    "password": "a-reasonably-long-passphrase",
}


def _register(client, **overrides):
    return client.post("/v1/auth/register", json={**GOOD, **overrides})


class TestRegistration:
    def test_a_firm_can_sign_itself_up(self, client):
        resp = _register(client)
        assert resp.status_code == 201
        assert resp.json()["access_token"]
        assert resp.json()["tenant_id"]

    def test_the_returned_token_works_immediately(self, client):
        token = _register(client).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/v1/matters", headers=headers).status_code == 200

    def test_the_first_user_is_an_admin(self, client, owner_engine):
        _register(client)
        with owner_engine.begin() as conn:
            role = conn.execute(
                text("SELECT role FROM users WHERE email = :e"), {"e": GOOD["email"]}
            ).scalar()
        assert role == "admin"

    def test_they_can_log_in_afterwards(self, client):
        _register(client)
        resp = client.post(
            "/v1/auth/login",
            json={"email": GOOD["email"], "password": GOOD["password"]},
        )
        assert resp.status_code == 200


class TestNewFirmIsIsolated:
    """Registration writes to a tenant-scoped table with no tenant context
    to start from. These prove it lands in the right tenant anyway."""

    def test_new_firm_sees_none_of_the_existing_data(self, client):
        token = _register(client).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/v1/matters", headers=headers).json() == []
        assert client.get("/v1/clients", headers=headers).json() == []

    def test_new_firm_cannot_reach_an_existing_matter(self, client):
        token = _register(client).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get(f"/v1/matters/{MATTER_A}", headers=headers).status_code == 404

    def test_existing_firm_does_not_see_the_new_one(self, client, auth_a):
        _register(client)
        assert len(client.get("/v1/clients", headers=auth_a).json()) == 1

    def test_the_user_is_attached_to_the_new_tenant(self, client, owner_engine):
        tenant_id = _register(client).json()["tenant_id"]
        with owner_engine.begin() as conn:
            row = conn.execute(
                text("SELECT tenant_id FROM users WHERE email = :e"), {"e": GOOD["email"]}
            ).scalar()
        assert str(row) == tenant_id


class TestPasswordPolicy:
    def test_short_passwords_are_refused(self, client):
        resp = _register(client, password="short1")
        assert resp.status_code == 422

    def test_obvious_passwords_are_refused(self, client):
        assert _register(client, password="password1").status_code == 422

    def test_a_long_passphrase_with_no_symbols_is_fine(self, client):
        """No composition rules: NIST SP 800-63B advises against them, and
        they push people toward Passw0rd!"""
        assert _register(client, password="correct horse battery staple").status_code == 201

    def test_the_bcrypt_ceiling_still_applies(self, client):
        assert _register(client, password="a" * 73).status_code == 422

    def test_a_rejected_registration_creates_no_tenant(self, client, owner_engine):
        """The tenant row is inserted before the password is... it must
        not be. A failed signup must leave nothing behind."""
        _register(client, password="short1")
        with owner_engine.begin() as conn:
            count = conn.execute(
                text("SELECT count(*) FROM tenants WHERE name = :n"),
                {"n": GOOD["firm_name"]},
            ).scalar()
        assert count == 0


class TestDuplicateEmail:
    def test_the_same_address_cannot_register_twice(self, client):
        assert _register(client).status_code == 201
        assert _register(client).status_code == 409

    def test_an_address_already_at_another_firm_is_refused(self, client):
        """Email is unique portal-wide, so this is cross-tenant."""
        resp = _register(client, email="anil@firma.in")
        assert resp.status_code == 409

    def test_the_message_does_not_confirm_where_it_is_registered(self, client):
        """Distinguishing 'taken here' from 'taken at another firm' would
        reveal which firms use the product."""
        _register(client)
        mine = _register(client).json()["detail"]
        other = _register(client, email="anil@firma.in").json()["detail"]
        assert mine == other

    def test_a_failed_duplicate_leaves_no_orphan_tenant(self, client, owner_engine):
        _register(client)
        before = _count_tenants(owner_engine)
        _register(client)  # 409
        assert _count_tenants(owner_engine) == before


def _count_tenants(engine) -> int:
    with engine.begin() as conn:
        return conn.execute(text("SELECT count(*) FROM tenants")).scalar()
