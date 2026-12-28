"""Creating a brief from the court record.

Two steps, deliberately separate: `preview` looks the case up and returns
what would come across without writing anything, and `import_case` creates
the matter. The UI shows the preview as a "Found on eCourts" card before
the lawyer commits, and a lookup that silently created a brief would be
both surprising and hard to undo.

Import is OPTIONAL. Everything here is a shortcut past the manual form;
nothing in the product requires a case to exist on the portal.
"""

import logging
from uuid import UUID

from psycopg import errors as pg_errors
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.exceptions import CaseNotFound, MatterAlreadyImported
from app.models import (
    AuditAction,
    CaseHearing,
    CaseOrder,
    LitigationDetail,
    Matter,
    MatterSide,
    MatterType,
    User,
)
from app.services import audit, jobs
from app.services.casetracking import CaseLookup, CaseRecord

logger = logging.getLogger("lawit.import")


def preview(lookup: CaseLookup, *, cnr: str) -> CaseRecord:
    """Look the case up. Writes nothing."""
    record = lookup.by_cnr(cnr)
    if record is None:
        # Not an error condition. A matter filed last week has not reached
        # the portal yet, and the lawyer enters it by hand instead.
        raise CaseNotFound
    return record


def import_case(
    session: Session, user: User, lookup: CaseLookup, *, cnr: str
) -> Matter:
    """Create a matter, its litigation detail and its court history."""
    record = preview(lookup, cnr=cnr)

    existing = session.exec(select(Matter).where(Matter.cnr == record.cnr)).first()
    if existing is not None:
        # uq_matters_tenant_cnr would catch this anyway; checking first
        # lets the UI offer to open the brief rather than show an error.
        raise MatterAlreadyImported(existing.id)

    matter = Matter(
        tenant_id=user.tenant_id,
        matter_type=MatterType.litigation,
        # The COURT's case number, not one we invented. See
        # CaseRecord.court_case_number for why that is not "deriving".
        matter_number=record.court_case_number or record.cnr,
        short_title=record.cause_title,
        cnr=record.cnr,
        opened_date=record.filing_date,
    )
    session.add(matter)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        if isinstance(exc.orig, pg_errors.UniqueViolation):
            # Two tabs, same CNR; or the firm already uses that Brief No.
            raise MatterAlreadyImported(None) from exc
        raise

    session.add(
        LitigationDetail(
            matter_id=matter.id,
            tenant_id=user.tenant_id,
            hc_type=record.case_type,
            hc_no=record.case_number,
            hc_year=record.case_year,
            matter_year=record.case_year,
            petitioner=record.petitioner,
            respondent=record.respondent,
            territorial_bench=record.bench,
            district=record.district,
            website_status=record.stage,
            website_status_as_on=record.filing_date,
            act=record.act,
            side=MatterSide(record.side) if record.side else None,
        )
    )

    _write_history(session, user.tenant_id, matter.id, record)

    # Keep it current from here. Non-critical path: if this job never runs,
    # the brief and its documents work exactly the same.
    jobs.enqueue(
        session,
        job_type="sync_case_status",
        tenant_id=user.tenant_id,
        payload={"matter_id": str(matter.id)},
    )
    audit.record(
        session,
        tenant_id=user.tenant_id,
        user_id=user.id,
        action=AuditAction.create,
        entity_type="matter",
        entity_id=matter.id,
        imported_from="ecourts",
        cnr=record.cnr,
        hearings=len(record.hearings),
        orders=len(record.orders),
    )
    session.flush()
    session.refresh(matter)
    logger.info("case_imported matter_id=%s hearings=%s orders=%s",
                matter.id, len(record.hearings), len(record.orders))
    return matter


def _write_history(
    session: Session, tenant_id: UUID, matter_id: UUID, record: CaseRecord
) -> None:
    """Upsert hearings and orders.

    ON CONFLICT, never plain INSERT: this runs on import AND on every poll
    of the sync job, so without it each poll would re-insert the previous
    poll's rows.
    """
    for h in record.hearings:
        session.execute(
            pg_insert(CaseHearing.__table__)
            .values(
                tenant_id=tenant_id, matter_id=matter_id, external_id=h.external_id,
                hearing_date=h.hearing_date, purpose=h.purpose, judge=h.judge,
                status=h.status,
            )
            .on_conflict_do_update(
                index_elements=["tenant_id", "matter_id", "external_id"],
                set_={"hearing_date": h.hearing_date, "purpose": h.purpose,
                      "judge": h.judge, "status": h.status},
            )
        )
    for o in record.orders:
        session.execute(
            pg_insert(CaseOrder.__table__)
            .values(
                tenant_id=tenant_id, matter_id=matter_id, external_id=o.external_id,
                order_date=o.order_date, title=o.title,
                source_pdf_url=o.source_pdf_url,
            )
            .on_conflict_do_update(
                index_elements=["tenant_id", "matter_id", "external_id"],
                set_={"order_date": o.order_date, "title": o.title,
                      "source_pdf_url": o.source_pdf_url},
            )
        )


def resync(session: Session, lookup: CaseLookup, matter: Matter) -> int:
    """Refresh one matter's hearings and orders. Used by the sync job.

    Returns how many rows were considered. Touches nothing the lawyer has
    typed — only `case_hearings` and `case_orders`, which belong to the
    court record rather than to them.
    """
    if not matter.cnr:
        return 0
    record = lookup.by_cnr(matter.cnr)
    if record is None:
        logger.info("resync_no_record matter_id=%s", matter.id)
        return 0
    _write_history(session, matter.tenant_id, matter.id, record)
    return len(record.hearings) + len(record.orders)
