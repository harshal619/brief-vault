"""Native text extraction. No OCR — that is a deliberate v1 scope cut.

Only born-digital files yield text: DOCX, and PDFs that already carry a
text layer. A scanned PDF has no text layer, and that is NOT a failure —
it is `not_searchable_scanned`, a distinct state that records "we looked,
there was nothing to read." It is also the upgrade path: when OCR ships,
those are exactly the rows to reprocess.

pdfplumber (MIT) rather than PyMuPDF: PyMuPDF is AGPL-3.0, which for a
commercial SaaS means open-sourcing the product or buying a licence.
"""

import logging
from typing import BinaryIO

from app.models import ExtractionStatus

logger = logging.getLogger("lawit.extraction")

# Beyond this a tsvector risks the 1MB ceiling; the generated column caps
# at 600k characters anyway, so storing much more just bloats the row.
MAX_EXTRACTED_CHARS = 600_000

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TEXT_MIMES = {"text/plain", "text/markdown"}


def _extract_pdf(fileobj: BinaryIO) -> str:
    import pdfplumber

    parts: list[str] = []
    with pdfplumber.open(fileobj) as pdf:
        for page in pdf.pages:
            parts.append(page.extract_text() or "")
            if sum(len(p) for p in parts) > MAX_EXTRACTED_CHARS:
                break
    return "\n".join(parts)


def _extract_docx(fileobj: BinaryIO) -> str:
    import docx2txt

    return docx2txt.process(fileobj) or ""


def extract(fileobj: BinaryIO, mime_type: str) -> tuple[ExtractionStatus, str | None]:
    """Return the status to store and the text, if any.

    Never raises: an unreadable file must not take down the upload or the
    worker. A genuine parse failure is `failed`; a file we were never going
    to read (an image, a spreadsheet) is also recorded honestly rather than
    pretended to be indexed.
    """
    try:
        if mime_type == PDF_MIME:
            text = _extract_pdf(fileobj)
            if not text.strip():
                # The important branch. A scanned brief lands here, and it
                # must never be silently dropped or marked failed.
                return ExtractionStatus.not_searchable_scanned, None
        elif mime_type == DOCX_MIME:
            text = _extract_docx(fileobj)
        elif mime_type in TEXT_MIMES:
            text = fileobj.read().decode("utf-8", errors="replace")
        else:
            # Images, spreadsheets, audio. Nothing to read, and no OCR.
            return ExtractionStatus.not_searchable_scanned, None
    except Exception:
        # Log the type, never the content — this is privileged material.
        logger.exception("extraction_failed mime=%s", mime_type)
        return ExtractionStatus.failed, None

    text = text[:MAX_EXTRACTED_CHARS].strip()
    if not text:
        return ExtractionStatus.not_searchable_scanned, None
    return ExtractionStatus.indexed, text
