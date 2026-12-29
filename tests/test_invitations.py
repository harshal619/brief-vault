"""Inviting a colleague, and accepting.

The interesting assertions here are the refusals. Accepting runs with no
session at all — the tenant comes from a token we signed — so the tests
that matter are the ones proving that token cannot be bent: used twice,
used after revocation, used as a login, or used to reach another firm.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from sqlalchemy import text

from app.config import get_settings
from app.security import create_access_token, create_invite_token
from tests.conftest import TENANT_A, TENANT_B

settings = get_settings()


def invite(client, auth, email="junior@firma.in", role="attorney"):
    resp = client.post("/v1/invitations", headers=auth, json={"email": email, "role": role})
    assert resp.status_code == 201, resp.text
    return resp.json()


class TestCreating:
    def test_an_admin_can_invite(self, client, auth_a):
        body = invite(client, auth_a)
        assert body["invitation"]["email"] == "junior@firma.in"
        assert body["token"]

    def test_the_default_role_is_not_admin(self, client, auth_a):
        """Leaving the field out must not hand over administration."""
        resp = client.post("/v1/invitations", headers=auth_a, json={"email": "x@firma.in"})
        assert resp.json()["invitation"]["role"] == "attorney"

    def test_inviting_an_existing_colleague_is_refused(self, client, auth_a):
        resp = client.post(
            "/v1/invitations", headers=auth_a, json={"email": "anil@firma.in"}
        )
        assert resp.status_code == 409

    def test_two_live_invitations_to_one_address_are_refused(self, client, auth_a):
        invite(client, auth_a)
        resp = client.post(
            "/v1/invitations", headers=auth_a, json={"email": "junior@firma.in"}
        )
        assert resp.status_code == 409

    def test_it_needs_a_token(self, client):
        assert client.post("/v1/invitations", json={"email": "x@firma.in"}).status_code == 401


class TestListingAndRevoking:
    def test_a_pending_invitation_is_listed(self, client, auth_a):
        invite(client, auth_a)
        rows = client.get("/v1/invitations", headers=auth_a).json()
        assert [r["email"] for r in rows] == ["junior@firma.in"]

    def test_another_firm_sees_none_of_it(self, client, auth_a, auth_b):
        invite(client, auth_a)
        assert client.get("/v1/invitations", headers=auth_b).json() == []

    def test_revoking_removes_it_from_the_list(self, client, auth_a):
        body = invite(client, auth_a)
        assert (
            client.delete(
                f"/v1/invitations/{body['invitation']['id']}", headers=auth_a
            ).status_code
            == 204
        )
        assert client.get("/v1/invitations", headers=auth_a).json() == []

    def test_another_firm_cannot_revoke_it(self, client, auth_a, auth_b):
        """404, not 403. A 403 would confirm the invitation exists."""
        body = invite(client, auth_a)
        resp = client.delete(f"/v1/invitations/{body['invitation']['id']}", headers=auth_b)
        assert resp.status_code == 404

    def test_a_revoked_address_can_be_invited_again(self, client, auth_a):
        """The unique index is partial for exactly this case — a colleague
        who lost the link has to be invitable a second time."""
        body = invite(client, auth_a)
        client.delete(f"/v1/invitations/{body['invitation']['id']}", headers=auth_a)
        assert client.post(
            "/v1/invitations", headers=auth_a, json={"email": "junior@firma.in"}
        ).status_code == 201


class TestAccepting:
    def test_preview_names_the_firm_without_a_session(self, client, auth_a):
        token = invite(client, auth_a)["token"]
        resp = client.get("/v1/invitations/accept", params={"token": token})
        assert resp.status_code == 200
        body = resp.json()
        assert body["email"] == "junior@firma.in"
        assert body["firm_name"]

    def test_accepting_creates_a_working_account(self, client, auth_a):
        token = invite(client, auth_a)["token"]
        resp = client.post(
            "/v1/invitations/accept",
            json={"token": token, "full_name": "Junior Advocate", "password": "a-long-enough-passphrase"},
        )
        assert resp.status_code == 201
        access = resp.json()["access_token"]
        me = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
        assert me.status_code == 200
        assert me.json()["role"] == "attorney"

    def test_the_new_account_sees_the_firms_briefs(self, client, auth_a):
        """Reads are flat inside a firm — that is the access model."""
        token = invite(client, auth_a)["token"]
        access = client.post(
            "/v1/invitations/accept",
            json={"token": token, "full_name": "Junior", "password": "a-long-enough-passphrase"},
        ).json()["access_token"]
        rows = client.get("/v1/matters", headers={"Authorization": f"Bearer {access}"}).json()
        assert [r["short_title"] for r in rows] == ["Writ Petition - Sangh"]

    def test_the_new_account_cannot_see_another_firm(self, client, auth_a):
        token = invite(client, auth_a)["token"]
        access = client.post(
            "/v1/invitations/accept",
            json={"token": token, "full_name": "Junior", "password": "a-long-enough-passphrase"},
        ).json()["access_token"]
        rows = client.get("/v1/matters?q=Acme", headers={"Authorization": f"Bearer {access}"}).json()
        assert rows == []

    def test_one_link_cannot_be_used_twice(self, client, auth_a):
        token = invite(client, auth_a)["token"]
        first = {"token": token, "full_name": "Junior", "password": "a-long-enough-passphrase"}
        assert client.post("/v1/invitations/accept", json=first).status_code == 201
        second = {"token": token, "full_name": "Impostor", "password": "another-long-passphrase"}
        resp = client.post("/v1/invitations/accept", json=second)
        assert resp.status_code == 410

    def test_a_revoked_link_stops_working(self, client, auth_a):
        body = invite(client, auth_a)
        client.delete(f"/v1/invitations/{body['invitation']['id']}", headers=auth_a)
        resp = client.post(
            "/v1/invitations/accept",
            json={"token": body["token"], "full_name": "J", "password": "a-long-enough-passphrase"},
        )
        assert resp.status_code == 410

    def test_a_weak_password_is_refused_and_leaves_no_user(self, client, auth_a):
        """The invitation must survive, or a typo burns the link."""
        token = invite(client, auth_a)["token"]
        resp = client.post(
            "/v1/invitations/accept",
            json={"token": token, "full_name": "J", "password": "short"},
        )
        assert resp.status_code == 422
        # Still usable.
        assert client.post(
            "/v1/invitations/accept",
            json={"token": token, "full_name": "J", "password": "a-long-enough-passphrase"},
        ).status_code == 201


class TestTheTokenItself:
    def test_a_forged_token_is_refused(self, client):
        forged = jwt.encode(
            {"inv": str(uuid4()), "tid": str(TENANT_A), "typ": "invite",
             "exp": datetime.now(UTC) + timedelta(days=1)},
            "not-the-real-secret",
            algorithm=settings.jwt_algorithm,
        )
        resp = client.get("/v1/invitations/accept", params={"token": forged})
        assert resp.status_code == 410

    def test_an_expired_token_is_refused(self, client, auth_a):
        invitation_id = invite(client, auth_a)["invitation"]["id"]
        stale = create_invite_token(invitation_id, TENANT_A, ttl_days=-1)
        resp = client.get("/v1/invitations/accept", params={"token": stale})
        assert resp.status_code == 410

    def test_an_access_token_is_not_an_invitation(self, client, auth_a):
        """Both are signed with the same key. Only the type claim separates
        them, and this is the test that keeps it honest."""
        access = create_access_token(uuid4(), TENANT_A)
        resp = client.get("/v1/invitations/accept", params={"token": access})
        assert resp.status_code == 410

    def test_an_invitation_token_is_not_a_session(self, client, auth_a):
        """The dangerous direction: an invite link travels by email and is
        far more exposed than a session token."""
        token = invite(client, auth_a)["token"]
        resp = client.get("/v1/matters", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 401

    def test_a_token_cannot_be_pointed_at_another_firm(self, client, auth_a):
        """The tenant id is inside the signature, so re-aiming it means
        re-signing it — which needs the key."""
        invitation_id = invite(client, auth_a)["invitation"]["id"]
        wrong_firm = create_invite_token(invitation_id, TENANT_B, ttl_days=7)
        resp = client.get("/v1/invitations/accept", params={"token": wrong_firm})
        # Correctly signed, but firm B holds no such row: RLS sees nothing.
        assert resp.status_code == 410


class TestRoleGate:
    @pytest.fixture
    def attorney_auth(self, client, auth_a):
        """A real non-admin, created the way the product creates one."""
        token = invite(client, auth_a, email="junior@firma.in")["token"]
        access = client.post(
            "/v1/invitations/accept",
            json={"token": token, "full_name": "Junior", "password": "a-long-enough-passphrase"},
        ).json()["access_token"]
        return {"Authorization": f"Bearer {access}"}

    def test_an_attorney_cannot_invite(self, client, attorney_auth):
        resp = client.post(
            "/v1/invitations", headers=attorney_auth, json={"email": "another@firma.in"}
        )
        assert resp.status_code == 403

    def test_an_attorney_cannot_list_invitations(self, client, attorney_auth):
        assert client.get("/v1/invitations", headers=attorney_auth).status_code == 403

    def test_an_attorney_cannot_revoke(self, client, auth_a, attorney_auth):
        body = invite(client, auth_a, email="third@firma.in")
        resp = client.delete(
            f"/v1/invitations/{body['invitation']['id']}", headers=attorney_auth
        )
        assert resp.status_code == 403


class TestIsolationAtTheTable:
    def test_firm_b_cannot_read_firm_as_invitation_row(self, client, auth_a):
        """The table's own RLS, not the endpoint's. Every tenant-scoped
        table gets this test.

        Through the APP connection deliberately. The owner connection is a
        superuser on a local cluster, and a superuser bypasses RLS
        entirely — the assertion would pass without a policy existing.
        """
        from app.db import tenant_session

        invite(client, auth_a)
        with tenant_session(TENANT_B) as session:
            assert session.execute(text("SELECT id FROM invitations")).fetchall() == []
        # And firm A does see its own, so the empty result above is the
        # policy working rather than the table being empty.
        with tenant_session(TENANT_A) as session:
            assert session.execute(text("SELECT id FROM invitations")).fetchall() != []

    def test_an_invitation_cannot_be_foreign_keyed_across_tenants(self, owner_engine):
        """invited_by is composite on (tenant_id, invited_by), so firm B
        cannot name firm A's admin as the inviter."""
        import sqlalchemy
        with owner_engine.begin() as conn:
            conn.execute(
                text("SELECT set_config('app.current_tenant', :t, false)"),
                {"t": str(TENANT_B)},
            )
            with pytest.raises(sqlalchemy.exc.IntegrityError):
                conn.execute(
                    text("""
                        INSERT INTO invitations (tenant_id, email, role, invited_by, expires_at)
                        VALUES (:tb, 'x@y.in', 'attorney', :ua, now() + interval '7 days')
                    """),
                    {"tb": str(TENANT_B), "ua": "a0000000-0000-0000-0000-000000000001"},
                )


class TestListingPeople:
    def test_a_firm_sees_its_own_people(self, client, auth_a):
        rows = client.get("/v1/users", headers=auth_a).json()
        assert [r["email"] for r in rows] == ["anil@firma.in"]

    def test_it_never_returns_a_password_hash(self, client, auth_a):
        """The table model has one. The DTO must not."""
        rows = client.get("/v1/users", headers=auth_a).json()
        assert set(rows[0]) == {
            "id", "email", "full_name", "role", "is_active", "created_at"
        }

    def test_an_accepted_invitation_shows_up_as_a_colleague(self, client, auth_a):
        token = invite(client, auth_a)["token"]
        client.post(
            "/v1/invitations/accept",
            json={"token": token, "full_name": "Junior", "password": "a-long-enough-passphrase"},
        )
        rows = client.get("/v1/users", headers=auth_a).json()
        assert sorted(r["email"] for r in rows) == ["anil@firma.in", "junior@firma.in"]

    def test_another_firms_people_are_invisible(self, client, auth_b):
        rows = client.get("/v1/users", headers=auth_b).json()
        assert [r["email"] for r in rows] == ["priya@firmb.in"]

    def test_it_needs_a_token(self, client):
        assert client.get("/v1/users").status_code == 401
