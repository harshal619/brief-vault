"""Document storage, versioning, extraction, deletion and search."""

import io
import zipfile

import pytest
from sqlalchemy import text
from sqlmodel import Session

from app.models import ExtractionStatus
from app.services import jobs
from app.storage import sanitise_filename
from tests.conftest import MATTER_A, MATTER_B


def _docx(body: str) -> bytes:
    """A minimal real .docx — docx2txt reads actual OOXML, not a stub."""
    doc = (
        '<?xml version="1.0"?><w:document '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{body}</w:t></w:r></w:p></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
            'package/2006/content-types"><Default Extension="xml" '
            'ContentType="application/xml"/></Types>',
        )
    return buf.getvalue()


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _upload(client, auth, *, matter_id=MATTER_A, name="brief.txt",
            content=b"petition text", mime="text/plain", document_id=None):
    data = {"matter_id": str(matter_id), "section_name": "High Court Orders"}
    if document_id:
        data["document_id"] = str(document_id)
    return client.post(
        "/v1/documents", headers=auth, data=data, files={"file": (name, content, mime)}
    )


def _run_jobs(owner_engine, storage):
    """Drain the queue the way the real worker does."""
    with Session(owner_engine) as session:
        while jobs.run_one(session, storage=storage):
            pass


class TestUpload:
    def test_upload_creates_a_document(self, client, auth_a):
        resp = _upload(client, auth_a)
        assert resp.status_code == 201
        assert resp.json()["file_name"] == "brief.txt"

    def test_bytes_land_in_storage_not_postgres(self, client, auth_a, owner_engine):
        _upload(client, auth_a, content=b"the actual file bytes")
        with owner_engine.begin() as conn:
            key = conn.execute(text("SELECT storage_key FROM document_versions")).scalar()
            cols = conn.execute(
                text("""SELECT column_name FROM information_schema.columns
                         WHERE table_name = 'document_versions'""")
            ).scalars().all()
        assert key  # object reference, not content
        assert "content" not in cols and "data" not in cols

    def test_upload_to_another_firms_matter_is_refused(self, client, auth_a):
        assert _upload(client, auth_a, matter_id=MATTER_B).status_code == 404

    def test_checksum_and_size_are_recorded(self, client, auth_a):
        import hashlib

        content = b"x" * 5000
        resp = _upload(client, auth_a, content=content)
        doc_id = resp.json()["id"]
        versions = client.get(f"/v1/documents/{doc_id}/versions", headers=auth_a).json()
        assert versions[0]["size_bytes"] == 5000
        assert versions[0]["checksum"] == hashlib.sha256(content).hexdigest()


class TestVersioning:
    def test_reupload_adds_a_version_and_keeps_the_old_one(self, client, auth_a):
        doc_id = _upload(client, auth_a, content=b"first draft").json()["id"]
        _upload(client, auth_a, content=b"second draft", document_id=doc_id)

        versions = client.get(f"/v1/documents/{doc_id}/versions", headers=auth_a).json()
        assert [v["version_number"] for v in versions] == [2, 1]

    def test_each_version_gets_its_own_storage_key(self, client, auth_a, owner_engine):
        """Never overwrite: v1's object must still be there after v2."""
        doc_id = _upload(client, auth_a, content=b"first").json()["id"]
        _upload(client, auth_a, content=b"second", document_id=doc_id)
        with owner_engine.begin() as conn:
            keys = conn.execute(
                text("SELECT storage_key FROM document_versions ORDER BY version_number")
            ).scalars().all()
        assert len(set(keys)) == 2
        assert "/v1_" in keys[0] and "/v2_" in keys[1]

    def test_current_version_points_at_the_newest(self, client, auth_a):
        doc_id = _upload(client, auth_a, content=b"first").json()["id"]
        _upload(client, auth_a, content=b"second", document_id=doc_id)
        current = client.get(f"/v1/documents/{doc_id}", headers=auth_a).json()[
            "current_version_id"
        ]
        versions = client.get(f"/v1/documents/{doc_id}/versions", headers=auth_a).json()
        assert current == versions[0]["id"]


class TestExtraction:
    def test_text_file_becomes_searchable(self, client, auth_a, storage, owner_engine):
        _upload(client, auth_a, content=b"interim injunction granted", mime="text/plain")
        _run_jobs(owner_engine, storage)
        with owner_engine.begin() as conn:
            row = conn.execute(
                text("SELECT extraction_status, extracted_text FROM document_versions")
            ).one()
        assert row.extraction_status == ExtractionStatus.indexed.value
        assert "injunction" in row.extracted_text

    def test_docx_text_is_extracted(self, client, auth_a, storage, owner_engine):
        _upload(client, auth_a, name="b.docx", content=_docx("arbitration clause"),
                mime=DOCX_MIME)
        _run_jobs(owner_engine, storage)
        with owner_engine.begin() as conn:
            row = conn.execute(
                text("SELECT extraction_status, extracted_text FROM document_versions")
            ).one()
        assert row.extraction_status == ExtractionStatus.indexed.value
        assert "arbitration" in row.extracted_text

    def test_image_is_flagged_scanned_not_failed(self, client, auth_a, storage, owner_engine):
        """The v1 reality: no OCR, so this is unsearchable — but it is
        stored, listed, and marked honestly rather than dropped."""
        _upload(client, auth_a, name="scan.png", content=b"\x89PNG\r\n\x1a\n fake",
                mime="image/png")
        _run_jobs(owner_engine, storage)
        with owner_engine.begin() as conn:
            status = conn.execute(
                text("SELECT extraction_status FROM document_versions")
            ).scalar()
        assert status == ExtractionStatus.not_searchable_scanned.value

    def test_corrupt_pdf_fails_without_killing_the_worker(
        self, client, auth_a, storage, owner_engine
    ):
        _upload(client, auth_a, name="broken.pdf", content=b"not really a pdf",
                mime="application/pdf")
        _run_jobs(owner_engine, storage)
        with owner_engine.begin() as conn:
            status = conn.execute(
                text("SELECT extraction_status FROM document_versions")
            ).scalar()
            job = conn.execute(text("SELECT status FROM jobs")).scalar()
        assert status in {
            ExtractionStatus.failed.value,
            ExtractionStatus.not_searchable_scanned.value,
        }
        assert job == "completed"  # handled, not left stuck

    def test_upload_enqueues_rather_than_blocking(self, client, auth_a, owner_engine):
        _upload(client, auth_a)
        with owner_engine.begin() as conn:
            row = conn.execute(text("SELECT job_type, status FROM jobs")).one()
            status = conn.execute(
                text("SELECT extraction_status FROM document_versions")
            ).scalar()
        assert row.job_type == "extract_text"
        assert row.status == "pending"
        assert status == ExtractionStatus.pending.value


class TestDownload:
    def test_download_returns_a_short_lived_url(self, client, auth_a):
        doc_id = _upload(client, auth_a).json()["id"]
        resp = client.get(f"/v1/documents/{doc_id}/download", headers=auth_a)
        assert resp.status_code == 200
        assert resp.json()["url"]

    def test_url_actually_serves_the_bytes(self, client, auth_a):
        doc_id = _upload(client, auth_a, content=b"privileged content").json()["id"]
        url = client.get(f"/v1/documents/{doc_id}/download", headers=auth_a).json()["url"]
        assert client.get(url).content == b"privileged content"

    def test_a_forged_token_is_refused(self, client):
        assert client.get("/v1/documents/content/not.a.token").status_code == 403

    def test_download_is_audited(self, client, auth_a, owner_engine):
        doc_id = _upload(client, auth_a).json()["id"]
        client.get(f"/v1/documents/{doc_id}/download", headers=auth_a)
        with owner_engine.begin() as conn:
            actions = conn.execute(
                text("SELECT action FROM audit_log ORDER BY created_at")
            ).scalars().all()
        assert "download" in actions

    def test_another_firm_cannot_download(self, client, auth_a, auth_b):
        doc_id = _upload(client, auth_a).json()["id"]
        assert client.get(f"/v1/documents/{doc_id}/download", headers=auth_b).status_code == 404


class TestSoftDelete:
    def test_delete_hides_but_keeps_the_row_and_object(
        self, client, auth_a, owner_engine, storage
    ):
        doc_id = _upload(client, auth_a).json()["id"]
        assert client.delete(f"/v1/documents/{doc_id}", headers=auth_a).status_code == 204

        assert client.get(f"/v1/documents/{doc_id}", headers=auth_a).status_code == 404
        with owner_engine.begin() as conn:
            row = conn.execute(
                text("SELECT is_deleted, deleted_at FROM documents WHERE id = :i"),
                {"i": doc_id},
            ).one()
            key = conn.execute(text("SELECT storage_key FROM document_versions")).scalar()
        assert row.is_deleted and row.deleted_at is not None
        assert storage.open(key)  # bytes survive the recovery window

    def test_restore_brings_it_back(self, client, auth_a):
        doc_id = _upload(client, auth_a).json()["id"]
        client.delete(f"/v1/documents/{doc_id}", headers=auth_a)
        assert client.post(f"/v1/documents/{doc_id}/restore", headers=auth_a).status_code == 200
        assert client.get(f"/v1/documents/{doc_id}", headers=auth_a).status_code == 200

    def test_deleted_documents_drop_out_of_listings(self, client, auth_a):
        doc_id = _upload(client, auth_a).json()["id"]
        client.delete(f"/v1/documents/{doc_id}", headers=auth_a)
        listed = client.get(f"/v1/documents?matter_id={MATTER_A}", headers=auth_a).json()
        assert listed == []


class TestSearch:
    def test_finds_by_content(self, client, auth_a, storage, owner_engine):
        _upload(client, auth_a, name="a.txt", content=b"writ of mandamus filed")
        _run_jobs(owner_engine, storage)
        hits = client.get("/v1/documents/search?q=mandamus", headers=auth_a).json()
        assert len(hits) == 1
        assert hits[0]["matched"] == "content"

    def test_finds_by_filename_fragment(self, client, auth_a):
        """The half that carries v1: most uploads are scans with no text
        layer, so name search is what actually works."""
        _upload(client, auth_a, name="WP-1234-2026-petition.pdf", content=b"x")
        hits = client.get("/v1/documents/search?q=WP-1234", headers=auth_a).json()
        assert len(hits) == 1
        assert hits[0]["matched"] == "name"

    def test_search_is_tenant_scoped(self, client, auth_a, auth_b, storage, owner_engine):
        _upload(client, auth_a, name="confidential-merger.txt", content=b"secret deal")
        _run_jobs(owner_engine, storage)
        assert client.get("/v1/documents/search?q=merger", headers=auth_b).json() == []
        assert client.get("/v1/documents/search?q=secret", headers=auth_b).json() == []

    def test_deleted_documents_are_not_searchable(self, client, auth_a):
        doc_id = _upload(client, auth_a, name="withdrawn-plea.pdf", content=b"x").json()["id"]
        client.delete(f"/v1/documents/{doc_id}", headers=auth_a)
        assert client.get("/v1/documents/search?q=withdrawn", headers=auth_a).json() == []


class TestPurge:
    def test_purge_removes_only_documents_past_the_window(
        self, client, auth_a, owner_engine, storage
    ):
        keep = _upload(client, auth_a, name="recent.txt").json()["id"]
        old = _upload(client, auth_a, name="old.txt").json()["id"]
        client.delete(f"/v1/documents/{keep}", headers=auth_a)
        client.delete(f"/v1/documents/{old}", headers=auth_a)

        with owner_engine.begin() as conn:
            # Age one deletion past the 30-day recovery window.
            conn.execute(
                text("UPDATE documents SET deleted_at = now() - interval '31 days' "
                     "WHERE id = :i"),
                {"i": old},
            )
            conn.execute(
                text("INSERT INTO jobs (job_type, payload) VALUES ('purge_deleted', '{}')")
            )
        _run_jobs(owner_engine, storage)

        with owner_engine.begin() as conn:
            remaining = conn.execute(text("SELECT id FROM documents")).scalars().all()
        assert str(old) not in [str(r) for r in remaining]
        assert str(keep) in [str(r) for r in remaining]


class TestFilenameSanitisation:
    @pytest.mark.parametrize(
        "raw,must_not_contain",
        [
            ("../../etc/passwd", ".."),
            ("a/b/c.pdf", "/"),
            ("brief\n\rnotes.pdf", "\n"),
        ],
    )
    def test_dangerous_names_cannot_forge_a_key(self, raw, must_not_contain):
        assert must_not_contain not in sanitise_filename(raw)

    def test_long_names_are_truncated(self):
        assert len(sanitise_filename("x" * 500 + ".pdf")) <= 95

    def test_extension_survives(self):
        assert sanitise_filename("Writ Petition (DB).pdf").endswith(".pdf")

    def test_unnameable_file_still_gets_a_key(self):
        assert sanitise_filename("***") == "file"
