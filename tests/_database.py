"""Point the test suite at its own database, and build it.

Tests truncate every table between cases. Pointed at the development
database that destroys whatever you were working with — the account you
signed in as, the briefs you uploaded — which is a bad trade for a test
run, and it happened repeatedly before this existed.

So the suite gets `<dev database>_test`, created on first run, migrated to
head and granted the same way a real environment is. The dev database is
never opened by a test.

This module is imported at the very top of conftest, BEFORE anything from
`app`. The app reads its URLs through a cached Settings object, so the
environment has to be right before the first read rather than patched
afterwards.
"""

import os
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit

import sqlalchemy

# The suffix is also the safety catch: nothing here will touch a database
# whose name does not end in it.
SUFFIX = "_test"


def _database(url: str) -> str:
    return urlsplit(url).path.lstrip("/")


def _with_database(url: str, name: str) -> str:
    return urlunsplit(urlsplit(url)._replace(path=f"/{name}"))


def configure() -> tuple[str, str]:
    """Rewrite DATABASE_URL and MIGRATION_DATABASE_URL to the test database.

    Returns (app_url, owner_url). Call before importing anything from app.
    """
    # Settings() rather than get_settings(): reading the dev configuration
    # must not populate the cache that the app will later read from.
    from app.config import Settings, get_settings

    base = Settings()
    dev_name = _database(base.database_url)

    # An explicit TEST_DATABASE_URL wins, for CI or a separate cluster.
    override = os.environ.get("TEST_DATABASE_URL")
    test_name = _database(override) if override else dev_name + SUFFIX

    if not test_name.endswith(SUFFIX):
        raise RuntimeError(
            f"Refusing to run tests against {test_name!r}: the test database "
            f"name must end in {SUFFIX!r}. Tests truncate every table."
        )
    if test_name == dev_name:
        raise RuntimeError("Refusing to run tests against the development database")

    app_url = _with_database(base.database_url, test_name)
    owner_url = _with_database(base.migration_database_url, test_name)

    os.environ["DATABASE_URL"] = app_url
    os.environ["MIGRATION_DATABASE_URL"] = owner_url
    # The dev values may already have been read by something importing
    # app.config first; drop anything cached so the app sees the test URLs.
    get_settings.cache_clear()
    return app_url, owner_url


def build(owner_url: str) -> None:
    """Bring the test database to head, from whatever state it is in.

    Including no state at all, and including a broken one. A test database
    is disposable by definition, so anything migrations cannot reconcile
    is rebuilt rather than reported — a developer should never be asked to
    repair a database by hand before they can run the suite.
    """
    name = _database(owner_url)
    # CREATE DATABASE cannot run inside a transaction, and we cannot
    # connect to a database that does not exist yet — so this goes through
    # the cluster's maintenance database.
    maintenance = sqlalchemy.create_engine(
        _with_database(owner_url, "postgres"), isolation_level="AUTOCOMMIT"
    )
    with maintenance.connect() as conn:
        _ensure_role(conn)
        exists = conn.execute(
            sqlalchemy.text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}
        ).scalar()
        # Identifiers cannot be bound as parameters anywhere below. The
        # name comes from our own configuration, never from input, and the
        # suffix check in configure() has already constrained it.
        if exists and not _is_coherent(owner_url):
            # Tables present but no migration history, or a chain that
            # does not apply: this cannot be migrated forward and is not
            # worth a developer's afternoon.
            _drop(conn, name)
            exists = False
        if not exists:
            conn.execute(sqlalchemy.text(f'CREATE DATABASE "{name}"'))
        # Every DATE in this product is an Indian local date. Without this
        # the test database resolves CURRENT_DATE under UTC and dates roll
        # back a day before 05:30 IST — the tests would disagree with the
        # dev database for five and a half hours each night.
        conn.execute(sqlalchemy.text(f"ALTER DATABASE \"{name}\" SET timezone = 'Asia/Kolkata'"))
    maintenance.dispose()

    # In-process alembic would inherit this module's already-imported
    # modules and config; a subprocess picks up the environment we just
    # set, cleanly, exactly as a developer running it by hand would.
    done = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        # One rebuild, then give up. Retrying forever would hide a genuine
        # fault in the migrations themselves, which is the one failure here
        # that a developer does need to see.
        maintenance = sqlalchemy.create_engine(
            _with_database(owner_url, "postgres"), isolation_level="AUTOCOMMIT"
        )
        with maintenance.connect() as conn:
            _drop(conn, name)
            conn.execute(sqlalchemy.text(f'CREATE DATABASE "{name}"'))
            conn.execute(
                sqlalchemy.text(f"ALTER DATABASE \"{name}\" SET timezone = 'Asia/Kolkata'")
            )
        maintenance.dispose()
        done = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            capture_output=True,
            text=True,
        )
    if done.returncode != 0:
        # Alembic's own stderr says what is wrong (a missing extension, a
        # broken revision chain). Surfacing it beats a bare CalledProcessError
        # that sends the reader looking in the wrong place.
        raise RuntimeError(
            f"Could not migrate the test database {name!r}:\n{done.stderr or done.stdout}"
        )
    _grant(owner_url)


def _is_coherent(owner_url: str) -> bool:
    """Does this database have a migration history alembic can continue?

    A database with tables but no alembic_version is the state a half-run
    bootstrap leaves behind. Migrating it fails on the first CREATE TABLE,
    which reads as a broken migration rather than a broken database.
    """
    engine = sqlalchemy.create_engine(owner_url)
    try:
        with engine.connect() as conn:
            tables = conn.execute(
                sqlalchemy.text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema = 'public'"
                )
            ).scalar()
            if not tables:
                return True  # Empty: migrations will build it from nothing.
            stamped = conn.execute(
                sqlalchemy.text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = 'alembic_version'"
                )
            ).scalar()
            return bool(stamped)
    finally:
        engine.dispose()


def _drop(conn, name: str) -> None:
    """Drop the test database, disconnecting anything still attached.

    WITH (FORCE) needs Postgres 13+; the explicit terminate keeps this
    working on older clusters and on a connection the suite itself left
    open a moment ago.
    """
    conn.execute(
        sqlalchemy.text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = :n AND pid <> pg_backend_pid()"
        ),
        {"n": name},
    )
    conn.execute(sqlalchemy.text(f'DROP DATABASE IF EXISTS "{name}"'))


def _ensure_role(conn) -> None:
    """Create lawit_app if the cluster has never been bootstrapped.

    The role is cluster-wide, so this is a no-op on any machine that has
    run scripts/bootstrap_roles.sql. It exists so that `pytest` works on a
    clean checkout with nothing but a running Postgres — the suite should
    not fail with a permission error and a README reference.
    """
    if conn.execute(
        sqlalchemy.text("SELECT 1 FROM pg_roles WHERE rolname = 'lawit_app'")
    ).scalar():
        return
    try:
        conn.execute(sqlalchemy.text("CREATE ROLE lawit_app LOGIN"))
    except sqlalchemy.exc.ProgrammingError:
        # Not a superuser, or another process won the race. Either way the
        # grants below will be skipped and the failure, if any, will be a
        # clear one from the first query rather than from here.
        pass


def _grant(owner_url: str) -> None:
    """The same grants as scripts/bootstrap_roles.sql.

    Grants are per-database even though the role is cluster-wide, so a new
    database starts with none of them. Skipped where the role does not
    exist, which is how a cluster that has never been bootstrapped behaves.
    """
    engine = sqlalchemy.create_engine(owner_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        if not conn.execute(
            sqlalchemy.text("SELECT 1 FROM pg_roles WHERE rolname = 'lawit_app'")
        ).scalar():
            return
        for statement in (
            "GRANT USAGE ON SCHEMA public TO lawit_app",
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO lawit_app",
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lawit_app",
            # audit_log is append-only.
            "REVOKE UPDATE, DELETE ON audit_log FROM lawit_app",
            "GRANT EXECUTE ON FUNCTION auth_lookup_user(CITEXT) TO lawit_app",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO lawit_app",
        ):
            conn.execute(sqlalchemy.text(statement))
    engine.dispose()
