"""Request and response shapes for matters.

Split out of the router because there are forty of them: the brief form in
the design carries the whole of `litigation_details`, and every one is
bounded. Postgres TEXT has no length limit of its own.

`litigation` is nested rather than flattened so the payload mirrors the
1:1 extension table — and so a non-litigation brief simply omits it
instead of sending thirty nulls.
"""

from datetime import date
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.models import MatterSide, MatterStatus, MatterType, PartyRole

# Court references are short. These bounds are generous for every court
# format we have seen and still stop a megabyte landing in a TEXT column.
Short = Field(default=None, max_length=64)
Med = Field(default=None, max_length=200)
Long = Field(default=None, max_length=1000)


class LitigationFields(BaseModel):
    """Every column of litigation_details, grouped as the form groups them."""

    # Court
    hc_type: Optional[str] = Med
    hc_no: Optional[str] = Short
    hc_year: Optional[str] = Short
    stamp_no: Optional[str] = Short
    stamp_year: Optional[str] = Short
    sc_type: Optional[str] = Med
    sc_no: Optional[str] = Short
    diary_no: Optional[str] = Short
    matter_year: Optional[str] = Short
    territorial_bench: Optional[str] = Med
    district: Optional[str] = Med
    side: Optional[MatterSide] = None
    act: Optional[str] = Med

    # Parties
    party_role: Optional[PartyRole] = None
    petitioner: Optional[str] = Long
    respondent: Optional[str] = Long
    respondent_count: Optional[int] = Field(default=None, ge=0, le=100_000)
    opposing_advocates: Optional[str] = Long

    # Status & filing
    website_status: Optional[str] = Med
    website_status_as_on: Optional[date] = None
    brief_note_status: Optional[str] = Med
    noc_status: Optional[str] = Med
    brief_return_ack: Optional[str] = Med
    is_scanned: Optional[bool] = None
    case_link: Optional[str] = Field(default=None, max_length=2000)

    # People
    advocate_on_record: Optional[str] = Med
    instructing_advocate: Optional[str] = Med
    is_counsel_matter: Optional[bool] = None
    counsel_details: Optional[str] = Long
    registered_mobile: Optional[str] = Field(default=None, max_length=32)


class MatterCreate(BaseModel):
    # Only these two are required. Everything else can be filled in as the
    # matter develops — or never, which is the whole point for a lawyer who
    # only tracks cases and uploads files.
    matter_number: str = Field(min_length=1, max_length=64)
    short_title: str = Field(min_length=1, max_length=500)

    matter_type: MatterType = MatterType.non_litigation
    status: MatterStatus = MatterStatus.open
    cnr: Optional[str] = Short
    opened_date: Optional[date] = None
    assigned_advocate_id: Optional[UUID] = None
    related_matter_id: Optional[UUID] = None
    converted_from_matter_id: Optional[UUID] = None

    litigation: Optional[LitigationFields] = None


class MatterUpdate(BaseModel):
    """Every field optional: a PATCH that sets one Stamp No. must not wipe
    the other thirty-nine."""

    matter_number: Optional[str] = Field(default=None, min_length=1, max_length=64)
    short_title: Optional[str] = Field(default=None, min_length=1, max_length=500)
    matter_type: Optional[MatterType] = None
    status: Optional[MatterStatus] = None
    cnr: Optional[str] = Short
    opened_date: Optional[date] = None
    closed_date: Optional[date] = None
    assigned_advocate_id: Optional[UUID] = None
    related_matter_id: Optional[UUID] = None
    converted_from_matter_id: Optional[UUID] = None

    litigation: Optional[LitigationFields] = None


class MatterRead(BaseModel):
    """The list shape — deliberately small, because the sidebar and Home
    fetch many of these."""

    id: UUID
    matter_number: str
    short_title: str
    matter_type: MatterType
    status: MatterStatus
    cnr: Optional[str]
    opened_date: Optional[date]


class MatterDetail(MatterRead):
    """One brief, in full. `litigation` is null for a non-litigation
    matter, and for a litigation one that has no detail row yet."""

    closed_date: Optional[date] = None
    assigned_advocate_id: Optional[UUID] = None
    related_matter_id: Optional[UUID] = None
    converted_from_matter_id: Optional[UUID] = None
    litigation: Optional[LitigationFields] = None
