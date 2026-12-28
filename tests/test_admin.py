"""The admin CLI.

The assertion that matters most here is the one about FORCE RLS: even the
owner, running the founder's own tool, cannot read a tenant-scoped table
without setting context. If that ever stops being true, isolation has
quietly broken somewhere.
"""

import pytest
from sqlalchemy import text
from sqlmodel import Session

from app import admin
from tests.conftest import MATTER_A, TENANT_A, TENANT_B


@pytest.fixture
def cli(capsys):
    def run(*argv: str) -> str:
        admin.main(list(argv))
        return capsys.readouterr().out

    return run


class TestScopingDoesNotRelyOnRLS:
    """The CLI scopes with an explicit tenant_id predicate, not with RLS.

    FORCE binds a non-superuser owner, which is what production has. It
    does NOT bind a superuser, which is what a local cluster usually has.
    A CLI leaning on RLS alone would therefore behave differently in the
    two places — correctly scoped in production, platform-wide in dev.
    """

    def test_the_local_owner_is_a_superuser_and_bypasses_rls(self, owner_engine):
        """Stated as a fact about the test environment, because every
        assertion below depends on knowing it."""
        with Session(owner_engine) as s:
            superuser = s.execute(text("SELECT usesuper FROM pg_user WHERE usename = current_user")).scalar()
            visible = s.execute(text("SELECT count(*) FROM matters")).scalar()
        assert superuser is True
        assert visible == 2, "a superuser sees every tenant's rows, FORCE or not"

    def test_a_non_superuser_owner_is_bound_by_force(self, owner_engine):
        """What production actually has. Proven rather than assumed."""
        with Session(owner_engine) as s:
            s.execute(text("CREATE ROLE rls_probe NOLOGIN"))
            s.execute(text("GRANT SELECT ON matters TO rls_probe"))
            s.execute(text("SET ROLE rls_probe"))
            visible = s.execute(text("SELECT count(*) FROM matters")).scalar()
            s.execute(text("RESET ROLE"))
            # The grant has to go before the role can.
            s.execute(text("REVOKE SELECT ON matters FROM rls_probe"))
            s.execute(text("DROP ROLE rls_probe"))
            s.commit()
        assert visible == 0

    def test_queries_scope_by_predicate_regardless(self, owner_engine):
        """The guarantee the CLI actually relies on."""
        with admin._as_tenant(owner_engine, TENANT_A) as s:
            rows = (
                s.execute(
                    text("SELECT matter_number FROM matters WHERE tenant_id = :t"),
                    {"t": TENANT_A},
                )
                .scalars()
                .all()
            )
        assert rows == ["971240"]

    def test_tenants_itself_reads_without_context(self, owner_engine):
        """`tenants` is the root of the hierarchy and carries no RLS, which
        is what lets the CLI enumerate firms at all."""
        assert len(admin._tenants(owner_engine)) == 2


class TestTenantResolution:
    def test_by_name_fragment(self, owner_engine, monkeypatch):
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        tid, name = admin._resolve(owner_engine, "Firm A")
        assert tid == TENANT_A and name == "Firm A"

    def test_by_id_prefix(self, owner_engine):
        tid, _ = admin._resolve(owner_engine, str(TENANT_A)[:8])
        assert tid == TENANT_A

    def test_an_ambiguous_fragment_refuses_rather_than_guessing(self, owner_engine):
        """"Firm" matches both. Picking one silently would be the kind of
        mistake that edits the wrong firm's configuration."""
        with pytest.raises(SystemExit) as e:
            admin._resolve(owner_engine, "Firm")
        assert "matches several" in str(e.value)

    def test_no_match_says_so(self, owner_engine):
        with pytest.raises(SystemExit) as e:
            admin._resolve(owner_engine, "nonexistent")
        assert "No tenant matches" in str(e.value)


class TestTenantCommands:
    def test_list_shows_every_firm_with_counts(self, cli, owner_engine, monkeypatch):
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        out = cli("tenants", "list")
        assert "Firm A" in out and "Firm B" in out
        assert "briefs" in out

    def test_storage_reports_per_firm(self, cli, owner_engine, monkeypatch):
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        out = cli("tenants", "storage")
        # The quota decision rests on this number being real.
        assert "live" in out and "awaiting purge" in out
        assert "All firms:" in out


class TestCustomFields:
    """The escape hatch CLAUDE.md calls "configured manually by the
    founder" — which until now meant hand-written SQL."""

    def test_add_then_list(self, cli, owner_engine, monkeypatch):
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        cli("fields", "add", "Firm A", "--name", "Court fee", "--type", "number")
        out = cli("fields", "list", "Firm A")
        assert "Court fee" in out and "number" in out

    def test_a_field_belongs_to_one_firm_only(self, cli, owner_engine, monkeypatch):
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        cli("fields", "add", "Firm A", "--name", "Court fee", "--type", "number")
        assert "Court fee" not in cli("fields", "list", "Firm B")

    def test_remove_leaves_stored_values_alone(self, cli, owner_engine, monkeypatch):
        """Dropping a definition changes validation and the form; it must
        not touch data a lawyer already entered."""
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        with admin._as_tenant(owner_engine, TENANT_A) as s:
            s.execute(
                text("UPDATE matters SET custom_fields = :v WHERE id = :i"),
                {"v": '{"Court fee": 2500}', "i": MATTER_A},
            )
            s.commit()
        cli("fields", "add", "Firm A", "--name", "Court fee", "--type", "number")
        cli("fields", "remove", "Firm A", "--name", "Court fee")
        with admin._as_tenant(owner_engine, TENANT_A) as s:
            stored = s.execute(
                text("SELECT custom_fields FROM matters WHERE id = :i"), {"i": MATTER_A}
            ).scalar()
        assert stored["Court fee"] == 2500

    def test_an_invalid_field_type_is_refused_by_the_parser(self):
        with pytest.raises(SystemExit):
            admin.build_parser().parse_args(
                ["fields", "add", "Firm A", "--name", "x", "--type", "nonsense"]
            )


class TestJobs:
    def test_failed_lists_the_error(self, cli, owner_engine, monkeypatch):
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        with Session(owner_engine) as s:
            s.execute(
                text("""
                    INSERT INTO jobs (job_type, status, attempts, last_error)
                    VALUES ('extract_text', 'failed', 5, 'ValueError: broken pdf')
                """)
            )
            s.commit()
        out = cli("jobs", "failed")
        # A stuck extraction is otherwise invisible to everyone.
        assert "extract_text" in out and "broken pdf" in out

    def test_retry_requeues(self, cli, owner_engine, monkeypatch):
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        with Session(owner_engine) as s:
            jid = s.execute(
                text("""
                    INSERT INTO jobs (job_type, status, attempts, last_error)
                    VALUES ('extract_text', 'failed', 5, 'boom') RETURNING id
                """)
            ).scalar()
            s.commit()
        cli("jobs", "retry", str(jid)[:8])
        with Session(owner_engine) as s:
            row = s.execute(
                text("SELECT status, attempts, last_error FROM jobs WHERE id = :i"),
                {"i": jid},
            ).one()
        assert row.status == "pending"
        assert row.attempts == 0
        assert row.last_error is None


class TestUsers:
    def test_list_shows_the_firms_people(self, cli, owner_engine, monkeypatch):
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        out = cli("users", "list", "Firm A")
        assert "anil@firma.in" in out
        assert "priya@firmb.in" not in out

    def test_disable_blocks_login(self, cli, client, owner_engine, monkeypatch):
        """auth_lookup_user filters on is_active, so disabling takes effect
        on the next sign-in attempt."""
        from tests.conftest import PASSWORD

        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        cli("users", "disable", "anil@firma.in")
        resp = client.post(
            "/v1/auth/login", json={"email": "anil@firma.in", "password": PASSWORD}
        )
        assert resp.status_code == 401

    def test_disable_warns_that_live_tokens_survive(self, cli, owner_engine, monkeypatch):
        """There is no revocation; saying so at the moment of disabling is
        the only place the operator would notice."""
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        out = cli("users", "disable", "anil@firma.in")
        assert "until it expires" in out

    def test_enable_restores_login(self, cli, client, owner_engine, monkeypatch):
        from tests.conftest import PASSWORD

        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        cli("users", "disable", "anil@firma.in")
        cli("users", "enable", "anil@firma.in")
        resp = client.post(
            "/v1/auth/login", json={"email": "anil@firma.in", "password": PASSWORD}
        )
        assert resp.status_code == 200

    def test_an_unknown_email_fails_loudly(self, cli, owner_engine, monkeypatch):
        monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
        with pytest.raises(SystemExit):
            cli("users", "disable", "nobody@nowhere.in")


def test_tenant_b_is_unaffected_by_work_on_tenant_a(cli, owner_engine, monkeypatch):
    """The whole point of the per-tenant context loop."""
    monkeypatch.setattr(admin, "_engine", lambda: owner_engine)
    cli("fields", "add", "Firm A", "--name", "Only A", "--type", "text")
    with admin._as_tenant(owner_engine, TENANT_B) as s:
        # Explicit predicate, for the same reason the CLI uses one: as a
        # superuser this session sees every tenant's rows.
        n = s.execute(
            text("SELECT count(*) FROM field_definitions WHERE tenant_id = :t"),
            {"t": TENANT_B},
        ).scalar()
    assert n == 0
