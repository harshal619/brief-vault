"""Test fixtures.

These tests run against a real Postgres, not a mock or SQLite. The whole
point is to exercise RLS, and RLS does not exist outside Postgres — an
in-memory database would make every isolation test pass vacuously.

Seeding happens as the OWNER (superuser locally), because RLS hides rows
from the app role by design. The app itself is always exercised as
lawit_app, through real HTTP requests.
"""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.config import get_settings
from app.main import app
from app.security import hash_password

settings = get_settings()

TENANT_A = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")

PASSWORD = "correct-horse-battery-staple"


@pytest.fixture(scope="session")
def owner_engine():
    return create_engine(settings.migration_database_url)


@pytest.fixture(scope="function", autouse=True)
def seed(owner_engine):
    """Two firms with one client and one matter each."""
    pw = hash_password(PASSWORD)
    with owner_engine.begin() as conn:
        # Order matters: children first.
        for table in (
            "case_orders", "case_hearings", "document_versions", "documents",
            "litigation_details", "matter_advocates", "audit_log", "matters",
            "clients", "field_definitions", "jobs", "login_attempts",
            "users", "tenants",
        ):
            conn.execute(text(f"DELETE FROM {table}"))

        for tid, name in ((TENANT_A, "Firm A"), (TENANT_B, "Firm B")):
            conn.execute(
                text("INSERT INTO tenants (id, name) VALUES (:id, :name)"),
                {"id": tid, "name": name},
            )

        conn.execute(
            text("""
                INSERT INTO users (id, tenant_id, email, hashed_password, full_name, role)
                VALUES (:ia, :ta, 'anil@firma.in',  :pw, 'Anil Anturkar', 'admin'),
                       (:ib, :tb, 'priya@firmb.in', :pw, 'Priya Rao',     'admin')
            """),
            {
                "ia": UUID("a0000000-0000-0000-0000-000000000001"),
                "ib": UUID("b0000000-0000-0000-0000-000000000001"),
                "ta": TENANT_A, "tb": TENANT_B, "pw": pw,
            },
        )
        conn.execute(
            text("""
                INSERT INTO clients (id, tenant_id, name)
                VALUES (:ca, :ta, 'Bharat Dalit Sevak Sangh'),
                       (:cb, :tb, 'Acme Industries')
            """),
            {
                "ca": UUID("a1000000-0000-0000-0000-000000000001"),
                "cb": UUID("b1000000-0000-0000-0000-000000000001"),
                "ta": TENANT_A, "tb": TENANT_B,
            },
        )
        conn.execute(
            text("""
                INSERT INTO matters (id, tenant_id, client_id, matter_number,
                                     short_title, matter_type)
                VALUES (:ma, :ta, :ca, '971240', 'Writ Petition - Sangh', 'litigation'),
                       (:mb, :tb, :cb, '883311', 'Acme contract review', 'non_litigation')
            """),
            {
                "ma": UUID("a2000000-0000-0000-0000-000000000001"),
                "mb": UUID("b2000000-0000-0000-0000-000000000001"),
                "ca": UUID("a1000000-0000-0000-0000-000000000001"),
                "cb": UUID("b1000000-0000-0000-0000-000000000001"),
                "ta": TENANT_A, "tb": TENANT_B,
            },
        )
    yield


@pytest.fixture(scope="session")
def storage(tmp_path_factory):
    """LocalStorage rooted in a temp dir, so tests never touch a bucket."""
    from app.storage import LocalStorage

    return LocalStorage(str(tmp_path_factory.mktemp("storage")))


@pytest.fixture(autouse=True)
def _use_test_storage(storage):
    """Point the app's storage dependency at the temp backend."""
    from app.main import app
    from app.storage import get_storage

    app.dependency_overrides[get_storage] = lambda: storage
    yield
    app.dependency_overrides.pop(get_storage, None)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _token(client: TestClient, email: str) -> str:
    resp = client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


@pytest.fixture
def auth_a(client):
    """Headers for Anil at Firm A."""
    return {"Authorization": f"Bearer {_token(client, 'anil@firma.in')}"}


@pytest.fixture
def auth_b(client):
    """Headers for Priya at Firm B."""
    return {"Authorization": f"Bearer {_token(client, 'priya@firmb.in')}"}


MATTER_A = UUID("a2000000-0000-0000-0000-000000000001")
MATTER_B = UUID("b2000000-0000-0000-0000-000000000001")
CLIENT_A = UUID("a1000000-0000-0000-0000-000000000001")
CLIENT_B = UUID("b1000000-0000-0000-0000-000000000001")
