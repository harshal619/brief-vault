"""Matter endpoints. HTTP only — the logic is in app.services.matters."""

from datetime import date
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from app.services.casetracking import CaseRecord

from app.deps import CaseLookupDep, CurrentUser, DbSession, ImportEnabled
from app.models import MatterStatus, MatterType
from app.services import import_case
from app.services import matters as service

router = APIRouter(prefix="/matters", tags=["matters"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


class MatterCreate(BaseModel):
    # "Brief No." — opaque and user-supplied, so bounded rather than typed.
    matter_number: str = Field(min_length=1, max_length=64)
    short_title: str = Field(min_length=1, max_length=500)
    matter_type: MatterType = MatterType.non_litigation
    cnr: Optional[str] = Field(default=None, max_length=64)
    opened_date: Optional[date] = None


class MatterRead(BaseModel):
    id: UUID
    matter_number: str
    short_title: str
    matter_type: MatterType
    status: MatterStatus
    cnr: Optional[str]
    opened_date: Optional[date]


class HearingPreview(BaseModel):
    hearing_date: date
    purpose: Optional[str]
    judge: Optional[str]
    status: Optional[str]


class CasePreview(BaseModel):
    """What the court holds, before anything is written."""

    cnr: str
    cause_title: str
    suggested_matter_number: Optional[str]
    case_type: Optional[str]
    case_number: Optional[str]
    case_year: Optional[str]
    filing_date: Optional[date]
    petitioner: Optional[str]
    respondent: Optional[str]
    court: Optional[str]
    bench: Optional[str]
    stage: Optional[str]
    hearing_count: int
    order_count: int
    next_hearing: Optional[HearingPreview]

    @classmethod
    def of(cls, r: CaseRecord) -> "CasePreview":
        upcoming = sorted(
            (h for h in r.hearings if h.hearing_date >= date.today()),
            key=lambda h: h.hearing_date,
        )
        return cls(
            cnr=r.cnr,
            cause_title=r.cause_title,
            suggested_matter_number=r.court_case_number,
            case_type=r.case_type,
            case_number=r.case_number,
            case_year=r.case_year,
            filing_date=r.filing_date,
            petitioner=r.petitioner,
            respondent=r.respondent,
            court=r.court,
            bench=r.bench,
            stage=r.stage,
            hearing_count=len(r.hearings),
            order_count=len(r.orders),
            next_hearing=HearingPreview(**vars(upcoming[0])) if upcoming else None,
        )


class ImportRequest(BaseModel):
    # 16 characters in practice; bounded rather than pattern-matched
    # because formats vary by court and a wrong reject is worse than a
    # lookup that returns nothing.
    cnr: str = Field(min_length=4, max_length=40)


# NOTE: these two must be registered BEFORE /{matter_id}. FastAPI matches
# in order, and "import" would otherwise be parsed as a matter UUID and
# 422 before reaching here.
@router.get("/import/preview", response_model=CasePreview)
def preview_import(
    _: ImportEnabled,
    lookup: CaseLookupDep,
    user: CurrentUser,
    cnr: str = Query(min_length=4, max_length=40),
):
    """Look a case up without creating anything.

    Every call here costs an aggregator request, so it is a deliberate
    user action rather than something the UI fires while typing.
    """
    return CasePreview.of(import_case.preview(lookup, cnr=cnr))


@router.post("/import", response_model=MatterRead, status_code=status.HTTP_201_CREATED)
def create_from_import(
    body: ImportRequest, _: ImportEnabled, session: DbSession,
    user: CurrentUser, lookup: CaseLookupDep,
):
    return import_case.import_case(session, user, lookup, cnr=body.cnr)


@router.get("", response_model=list[MatterRead])
def list_matters(
    session: DbSession, user: CurrentUser, limit: Limit = 50, offset: Offset = 0
):
    return service.list_matters(session, user, limit=limit, offset=offset)


@router.post("", response_model=MatterRead, status_code=status.HTTP_201_CREATED)
def create_matter(body: MatterCreate, session: DbSession, user: CurrentUser):
    return service.create_matter(session, user, **body.model_dump(exclude_none=True))


@router.get("/{matter_id}", response_model=MatterRead)
def get_matter(matter_id: UUID, session: DbSession, user: CurrentUser):
    return service.get_matter(session, user, matter_id)


@router.get("/{matter_id}/sections", response_model=list[str])
def list_sections(matter_id: UUID, session: DbSession, user: CurrentUser):
    return service.sections_for_matter(session, user, matter_id)
