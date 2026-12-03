"""Tests for the high-severity gaps closed on 2026-12-03.

Each class corresponds to a numbered gap in implementation-rules.md. If one
of these fails, the rule it protects has been broken — do not weaken the
test to make it pass.
"""

import time

import pytest
from sqlalchemy import text

from app.config import DEV_JWT_SECRET, Settings
from app.exceptions import PasswordTooLong
from app.security import hash_password, verify_password
from app.services import auth as auth_service
from tests.conftest import CLIENT_A, MATTER_A, PASSWORD, TENANT_A


class TestAuditLog:
    """Gap 1. The justification for having no per-matter access control."""

    def test_creating_a_matter_writes_an_audit_row(self, client, auth_a, owner_engine):
        client.post(
            "/v1/matters",
            headers=auth_a,
            json={
                "client_id": str(CLIENT_A),
                "matter_number": "971299",
                "short_title": "Audited brief",
            },
        )
        with owner_engine.begin() as conn:
            rows = conn.execute(
                text("SELECT action, entity_type, metadata FROM audit_log")
            ).all()
        assert len(rows) == 1
        assert rows[0].action == "create"
        assert rows[0].entity_type == "matter"
        assert rows[0].metadata["matter_number"] == "971299"

    def test_viewing_a_matter_is_recorded(self, client, auth_a, owner_engine):
        client.get(f"/v1/matters/{MATTER_A}", headers=auth_a)
        with owner_engine.begin() as conn:
            actions = conn.execute(text("SELECT action FROM audit_log")).scalars().all()
        assert actions == ["view"]

    def test_listing_is_not_audited(self, client, auth_a, owner_engine):
        """Auditing every list would bury the entries that matter."""
        client.get("/v1/matters", headers=auth_a)
        with owner_engine.begin() as conn:
            count = conn.execute(text("SELECT count(*) FROM audit_log")).scalar()
        assert count == 0

    def test_audit_row_carries_the_acting_user_and_tenant(
        self, client, auth_a, owner_engine
    ):
        client.get(f"/v1/matters/{MATTER_A}", headers=auth_a)
        with owner_engine.begin() as conn:
            row = conn.execute(text("SELECT tenant_id, user_id FROM audit_log")).one()
        assert str(row.tenant_id) == str(TENANT_A)
        assert row.user_id is not None

    def test_a_failed_action_leaves_no_audit_row(self, client, auth_a, owner_engine):
        """The log records what happened, not what was attempted — the
        audit write shares the action's transaction."""
        resp = client.post(
            "/v1/matters",
            headers=auth_a,
            json={
                "client_id": str(CLIENT_A),
                "matter_number": "971240",  # duplicate, will 409
                "short_title": "Doomed",
            },
        )
        assert resp.status_code == 409
        with owner_engine.begin() as conn:
            count = conn.execute(text("SELECT count(*) FROM audit_log")).scalar()
        assert count == 0


class TestUpdatedAt:
    """Gap 2. Every updated_at used to equal created_at forever."""

    def test_trigger_moves_updated_at_on_raw_sql_update(self, owner_engine):
        """Raw SQL bypasses the ORM entirely, which is why the trigger
        exists alongside onupdate."""
        with owner_engine.begin() as conn:
            before = conn.execute(
                text("SELECT updated_at FROM clients WHERE id = :i"), {"i": CLIENT_A}
            ).scalar()
            time.sleep(0.01)
            conn.execute(
                text("UPDATE clients SET name = 'Renamed' WHERE id = :i"), {"i": CLIENT_A}
            )
            after = conn.execute(
                text("SELECT updated_at FROM clients WHERE id = :i"), {"i": CLIENT_A}
            ).scalar()
        assert after > before

    def test_every_table_with_updated_at_has_a_trigger(self, owner_engine):
        with owner_engine.begin() as conn:
            with_column = set(
                conn.execute(
                    text("""
                        SELECT table_name FROM information_schema.columns
                         WHERE column_name = 'updated_at' AND table_schema = 'public'
                    """)
                ).scalars().all()
            )
            with_trigger = set(
                conn.execute(
                    text("""
                        SELECT c.relname FROM pg_trigger t
                          JOIN pg_class c ON c.oid = t.tgrelid
                         WHERE NOT t.tgisinternal AND t.tgname LIKE '%updated_at'
                    """)
                ).scalars().all()
            )
        assert with_column == with_trigger, f"missing trigger: {with_column - with_trigger}"


class TestInputLimits:
    """Gap 3. Postgres TEXT has no limit; without max_length a field
    accepts megabytes, and storage is our main cost driver."""

    def test_oversized_title_is_rejected(self, client, auth_a):
        resp = client.post(
            "/v1/matters",
            headers=auth_a,
            json={
                "client_id": str(CLIENT_A),
                "matter_number": "971298",
                "short_title": "x" * 10_000,
            },
        )
        assert resp.status_code == 422

    def test_oversized_client_name_is_rejected(self, client, auth_a):
        resp = client.post("/v1/clients", headers=auth_a, json={"name": "x" * 10_000})
        assert resp.status_code == 422

    def test_empty_title_is_rejected(self, client, auth_a):
        resp = client.post(
            "/v1/matters",
            headers=auth_a,
            json={"client_id": str(CLIENT_A), "matter_number": "9", "short_title": ""},
        )
        assert resp.status_code == 422


class TestBcryptCeiling:
    """Gap 4. bcrypt ignores everything past byte 72."""

    def test_hashing_an_overlong_password_is_refused(self):
        with pytest.raises(PasswordTooLong):
            hash_password("a" * 73)

    def test_shared_72_byte_prefix_does_not_authenticate(self):
        """The actual danger: without the cap, these two would both
        verify against the same hash."""
        hashed = hash_password("a" * 72)
        assert verify_password("a" * 72, hashed) is True
        assert verify_password("a" * 72 + "DIFFERENT", hashed) is False

    def test_multibyte_passwords_are_measured_in_bytes(self):
        """Devanagari hits the 72-byte ceiling at 24 characters, not 72."""
        with pytest.raises(PasswordTooLong):
            hash_password("अ" * 25)  # 3 bytes each = 75

    def test_login_rejects_overlong_password_at_the_boundary(self, client):
        resp = client.post(
            "/v1/auth/login", json={"email": "anil@firma.in", "password": "a" * 73}
        )
        assert resp.status_code == 422


class TestLoginThrottle:
    """Gap 5. Per-ACCOUNT lockout — deliberately not rate limiting, which
    is the gateway's job. Threshold is lowered here so the test does not
    spend 50 bcrypt verifies proving an off-by-one."""

    @pytest.fixture(autouse=True)
    def _low_threshold(self, monkeypatch):
        monkeypatch.setattr(auth_service, "MAX_FAILURES_PER_EMAIL", 3)

    def _fail(self, client, email="anil@firma.in"):
        return client.post("/v1/auth/login", json={"email": email, "password": "wrongpass"})

    def test_repeated_failures_are_eventually_throttled(self, client):
        codes = [self._fail(client).status_code for _ in range(5)]
        assert 429 in codes, "credential stuffing was never stopped"
        assert codes[0] == 401, "throttled before any attempt was made"

    def test_throttle_applies_to_unknown_addresses_too(self, client):
        """Locking only real accounts would make the lockout itself an
        enumeration oracle."""
        codes = [self._fail(client, "nobody@nowhere.in").status_code for _ in range(5)]
        assert 429 in codes

    def test_one_account_lockout_does_not_affect_another(self, client):
        """The regression this guards: a per-IP counter would see both
        users behind one load-balancer address and lock out the whole
        platform at once."""
        for _ in range(5):
            self._fail(client, "anil@firma.in")
        assert self._fail(client, "anil@firma.in").status_code == 429
        # Different account, same source address — must still be served.
        assert self._fail(client, "priya@firmb.in").status_code == 401

    def test_failures_are_recorded_even_though_login_raised(self, client, owner_engine):
        """The session rolls back on exception, so this only works because
        the attempt is committed before the raise."""
        self._fail(client)
        with owner_engine.begin() as conn:
            count = conn.execute(
                text("SELECT count(*) FROM login_attempts WHERE NOT succeeded")
            ).scalar()
        assert count == 1

    def test_a_valid_login_still_works_below_the_threshold(self, client):
        self._fail(client)
        resp = client.post(
            "/v1/auth/login", json={"email": "anil@firma.in", "password": PASSWORD}
        )
        assert resp.status_code == 200


class TestConfigGuard:
    """Gap 6. The guard protecting our most critical invariant."""

    def test_owner_connection_is_refused(self):
        s = Settings(
            database_url="postgresql+psycopg://postgres@127.0.0.1:5433/lawit",
            jwt_secret="a" * 40,
            debug=False,
        )
        with pytest.raises(RuntimeError, match="lawit_app"):
            s.validate_for_production()

    def test_substring_lookalike_is_also_refused(self):
        """The old check did `'lawit_app' in url`, which this URL passes
        while still connecting as the owner."""
        s = Settings(
            database_url="postgresql+psycopg://postgres@127.0.0.1:5433/lawit_app_db",
            jwt_secret="a" * 40,
            debug=False,
        )
        with pytest.raises(RuntimeError, match="lawit_app"):
            s.validate_for_production()

    def test_dev_jwt_secret_is_refused(self):
        s = Settings(
            database_url="postgresql+psycopg://lawit_app@127.0.0.1:5433/lawit",
            jwt_secret=DEV_JWT_SECRET,
            debug=False,
        )
        with pytest.raises(RuntimeError, match="development default"):
            s.validate_for_production()

    def test_correct_production_config_passes(self):
        s = Settings(
            database_url="postgresql+psycopg://lawit_app@127.0.0.1:5433/lawit",
            jwt_secret="a" * 40,
            debug=False,
        )
        s.validate_for_production()


class TestPaginationAndErrors:
    def test_limit_is_honoured(self, client, auth_a):
        for n in range(3):
            client.post(
                "/v1/matters",
                headers=auth_a,
                json={
                    "client_id": str(CLIENT_A),
                    "matter_number": f"97130{n}",
                    "short_title": f"Brief {n}",
                },
            )
        assert len(client.get("/v1/matters?limit=2", headers=auth_a).json()) == 2

    def test_limit_above_the_cap_is_rejected(self, client, auth_a):
        assert client.get("/v1/matters?limit=5000", headers=auth_a).status_code == 422

    def test_every_response_carries_a_request_id(self, client, auth_a):
        resp = client.get("/v1/matters", headers=auth_a)
        assert resp.headers.get("x-request-id")

    def test_readiness_checks_the_database(self, client):
        assert client.get("/ready").json() == {"status": "ready"}
