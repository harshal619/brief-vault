"""Application-level constants.

DEFAULT_SECTIONS deliberately lives here and not in the database.
`documents.section_name` is a plain text tag; this is the list the UI offers
as tabs, unioned with any distinct section_name already used on a matter so
that one-off categories a lawyer typed in keep working.
"""

from app.models import MatterType

# The reference product's full taxonomy (Sample prod SS/Notes.txt), minus:
#   - "Merged Matters"  -> modelled as matters.related_matter_id, not a section
#   - "Voice Files"     -> no audio handling in v1
#   - "Mumbai Briefs"   -> firm-specific; the custom-section escape hatch covers it
#
# Do not trim this list to tidy the UI. Lawyers migrating from the reference
# tool must find their filing structure intact — that is the wedge. Group the
# tabs in the frontend instead.
LITIGATION_SECTIONS: tuple[str, ...] = (
    "High Court Orders",
    "Main Matter with Annexures",
    "C.A. and Affidavits",
    "Additional Compilation",
    "Case Law",
    "Handwritten Brief Notes",
    "Typed Brief Notes",
    "Emails Received",
    "Emails Sent",
    "Letters Received",
    "Letters Sent",
    "Requisition",
    "Appointment",
    "Dictation",
    "Filing",
    "Circulation",
    "Office Objections",
    "Admin Notes",
    "Brief Papers Received",
    "Brief Return",
)

# Our own guess — there is no reference product for non-litigation practice.
# Expect this to change once real users exist.
NON_LITIGATION_SECTIONS: tuple[str, ...] = (
    "Agreements & Contracts",
    "Drafts",
    "Client Documents",
    "Correspondence",
    "Opinions & Advice",
    "Statutory Filings",
    "Notes",
    "Admin",
)

DEFAULT_SECTIONS: dict[MatterType, tuple[str, ...]] = {
    MatterType.litigation: LITIGATION_SECTIONS,
    MatterType.non_litigation: NON_LITIGATION_SECTIONS,
}


def sections_for(matter_type: MatterType, used: list[str] | None = None) -> list[str]:
    """Default sections for a matter type, plus any custom ones already used.

    Order matters: defaults keep their curated order, and custom categories
    a lawyer typed in are appended so they never disappear from the UI.
    """
    defaults = list(DEFAULT_SECTIONS[matter_type])
    extra = [s for s in sorted(set(used or [])) if s not in defaults]
    return defaults + extra
