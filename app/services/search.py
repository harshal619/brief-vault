"""Search across documents and matters.

Two halves, indexed differently and queried separately:

  content — document_versions.search_vector (tsvector + GIN)
  names   — documents.file_name and matters.short_title (trigram)

They are separate because a generated column can only read its own row, so
file_name (on `documents`) cannot join the tsvector (on
`document_versions`). Trigram is also the better tool for names: lawyers
type fragments like "WP 1234", which tsvector will not match.

In v1 the name half carries most of the weight. With OCR off, most uploads
are scans and land on `not_searchable_scanned` — see the open tension in
architecture-decisions.md.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlmodel import Session

# Below this, trigram similarity returns noise.
SIMILARITY_THRESHOLD = 0.2


def search_documents(
    session: Session, *, query: str, matter_id: UUID | None = None, limit: int = 25
) -> list[dict[str, Any]]:
    """Name and content matches, merged, best first.

    RLS scopes every row to the caller's tenant — there is no tenant_id in
    this SQL and there must not be one.
    """
    rows = session.execute(
        text("""
            WITH by_name AS (
                SELECT d.id, d.file_name, d.section_name, d.matter_id,
                       similarity(d.file_name, :q) AS score,
                       'name' AS matched
                  FROM documents d
                 WHERE NOT d.is_deleted
                   AND (CAST(:matter_id AS uuid) IS NULL OR d.matter_id = CAST(:matter_id AS uuid))
                   AND similarity(d.file_name, :q) > :threshold
            ),
            by_content AS (
                SELECT d.id, d.file_name, d.section_name, d.matter_id,
                       ts_rank(v.search_vector, websearch_to_tsquery('english', :q)) AS score,
                       'content' AS matched
                  FROM documents d
                  JOIN document_versions v ON v.id = d.current_version_id
                 WHERE NOT d.is_deleted
                   AND (CAST(:matter_id AS uuid) IS NULL OR d.matter_id = CAST(:matter_id AS uuid))
                   AND v.search_vector @@ websearch_to_tsquery('english', :q)
            ),
            merged AS (
                SELECT * FROM by_name
                UNION ALL
                SELECT * FROM by_content
            )
            SELECT DISTINCT ON (id) id, file_name, section_name, matter_id, score, matched
              FROM merged
             ORDER BY id, score DESC
             LIMIT :limit
        """),
        {
            "q": query,
            "matter_id": matter_id,
            "threshold": SIMILARITY_THRESHOLD,
            "limit": limit,
        },
    ).mappings().all()

    # DISTINCT ON needs its own ordering; sort for presentation after.
    return sorted(
        ({**r} for r in rows), key=lambda r: r["score"] or 0, reverse=True
    )
