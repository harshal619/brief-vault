"""Test fixtures.

These tests run against a real Postgres, not a mock or SQLite. The whole
point is to exercise RLS, and RLS does not exist outside Postgres — an
in-memory database would make every isolation test pass vacuously.

Seeding happens as the OWNER (superuser locally), because RLS hides rows
from the app role by design. The app itself is always exercised as
lawit_app, through real HTTP requests.

It runs against its OWN database — `<dev database>_test`, built on first
run — because every test truncates every table. See tests/_database.py.
"""

# Before any `app` import: the app reads its database URLs through a
# cached Settings object, so the environment has to be redirected first.
from tests import _database  # noqa: E402

_APP_URL, _OWNER_URL = _database.configure()
_database.build(_OWNER_URL)

from uuid import UUID, uuid4  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_password  # noqa: E402

settings = get_settings()

TENANT_A = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")

PASSWORD = "correct-horse-battery-staple"


@pytest.fixture(scope="session")
def owner_engine():
    return create_engine(settings.migration_database_url)


@pytest.fixture(scope="session")
def _tables(owner_engine):
    """Every table to clear between tests, in an order DELETE can use.

    Discovered rather than listed. A hand-maintained list silently stops
    covering a table the day someone adds one, and the symptom is rows
    leaking between tests — which shows up as tests that pass alone and
    fail together, or worse, pass for the wrong reason.

    DELETE rather than TRUNCATE, which measured twice as slow across the
    suite: TRUNCATE takes an ACCESS EXCLUSIVE lock and rewrites files per
    table, and these tables hold a handful of rows each. DELETE needs
    children before parents, so the foreign keys are read from the
    catalogue and topologically sorted — no ordering kept by hand either.

    alembic_version is excluded: it is the migration history, not data.
    """
    with owner_engine.begin() as conn:
        names = [
            r[0]
            for r in conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                    "AND table_name <> 'alembic_version'"
                )
            )
        ]
        if not names:
            raise RuntimeError("The test database has no tables — migrations did not run")

        # child -> the parents it points at. A self-reference (matters has
        # two) is not a dependency between tables and would deadlock the
        # sort, so it is dropped.
        parents: dict[str, set[str]] = {n: set() for n in names}
        for child, parent in conn.execute(
            text("""
                SELECT con.conrelid::regclass::text, con.confrelid::regclass::text
                  FROM pg_constraint con
                  JOIN pg_class t ON t.oid = con.conrelid
                  JOIN pg_namespace ns ON ns.oid = t.relnamespace
                 WHERE con.contype = 'f' AND ns.nspname = 'public'
            """)
        ):
            if child != parent and child in parents and parent in parents:
                parents[child].add(parent)

    # Kahn's algorithm, emitting a table once nothing else depends on it:
    # children first, parents last.
    order: list[str] = []
    remaining = dict(parents)
    while remaining:
        free = sorted(
            name
            for name in remaining
            if not any(name in deps for deps in remaining.values())
        )
        if not free:
            # A cycle between two different tables. Nothing in this schema
            # has one, and if one appears the sort must be fixed rather
            # than silently producing a broken order.
            raise RuntimeError(f"Circular foreign keys among {sorted(remaining)}")
        for name in free:
            order.append(name)
            del remaining[name]
    return order


@pytest.fixture(scope="function", autouse=True)
def seed(owner_engine, _tables):
    """Two firms with one matter each, rebuilt before every test."""
    pw = hash_password(PASSWORD)
    with owner_engine.begin() as conn:
        for table in _tables:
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
                INSERT INTO matters (id, tenant_id, matter_number,
                                     short_title, matter_type)
                VALUES (:ma, :ta, '971240', 'Writ Petition - Sangh', 'litigation'),
                       (:mb, :tb, '883311', 'Acme contract review', 'non_litigation')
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
