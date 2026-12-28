"""Looking a case up on the court record.

eCourts has no public API for third parties — it is deliberately built to
resist programmatic access — so this goes through a commercial aggregator.
**No vendor has been chosen yet** (eCourtsIndia.com and Vakeel360 are the
candidates, pending pricing), so the shape here is provider-agnostic and
ships with a fixture provider that dev and tests use.

Same pattern as app/storage.py: one protocol, a real implementation and a
local one, so no code path differs between environments except where the
data comes from.

Everything a provider returns is third-party data. It is written into
tenant-scoped tables, so it is bounded and typed on the way in — never
passed through raw.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

from app.config import get_settings
from app.exceptions import LookupUnavailable

logger = logging.getLogger("lawit.casetracking")
settings = get_settings()

# Court records are small. Anything longer is malformed or hostile, and
# these land in TEXT columns that have no limit of their own.
MAX_FIELD = 500
MAX_HEARINGS = 500
MAX_ORDERS = 500


def _clean(value: Any, limit: int = MAX_FIELD) -> str | None:
    """Third-party string into something safe to store."""
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] or None


def _as_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            continue
    logger.info("unparseable_date_from_provider")
    return None


@dataclass(frozen=True)
class HearingRecord:
    # The aggregator's own id where it gives one; the sync hashes the
    # natural fields when it does not. Either way this is what makes the
    # nightly poll idempotent.
    external_id: str
    hearing_date: date
    purpose: str | None = None
    judge: str | None = None
    status: str | None = None


@dataclass(frozen=True)
class OrderRecord:
    external_id: str
    order_date: date
    title: str | None = None
    source_pdf_url: str | None = None


@dataclass(frozen=True)
class CaseRecord:
    """What the court holds. Every field optional but the CNR — portals are
    inconsistent and a half-filled record is still worth importing."""

    cnr: str
    case_type: str | None = None
    case_number: str | None = None
    case_year: str | None = None
    filing_date: date | None = None
    petitioner: str | None = None
    respondent: str | None = None
    court: str | None = None
    bench: str | None = None
    district: str | None = None
    stage: str | None = None
    side: str | None = None
    act: str | None = None
    judge: str | None = None
    hearings: list[HearingRecord] = field(default_factory=list)
    orders: list[OrderRecord] = field(default_factory=list)

    @property
    def cause_title(self) -> str:
        """What a lawyer would call the case. Used as short_title on import
        because `matters.short_title` is NOT NULL and nobody types one when
        importing."""
        if self.petitioner and self.respondent:
            return f"{self.petitioner} v. {self.respondent}"
        return self.petitioner or self.respondent or f"Case {self.cnr}"

    @property
    def court_case_number(self) -> str | None:
        """e.g. "WP/12950/2026" — the number the COURT assigned.

        Used as `matters.matter_number` on import. That is not a breach of
        "never derive matter_number": the rule forbids *generating* a
        sequence of our own, and this is an identifier that already exists
        on the court record. The lawyer can replace it with their firm's
        Brief No. afterwards.
        """
        if not (self.case_number and self.case_year):
            return None
        prefix = (self.case_type or "CASE").upper().replace(" ", "")[:12]
        return f"{prefix}/{self.case_number}/{self.case_year}"


class CaseLookup(Protocol):
    def by_cnr(self, cnr: str) -> CaseRecord | None: ...


class FixtureLookup:
    """Dev and test provider. Knows one case.

    Deliberately returns None for everything else, so the not-found path —
    the one a lawyer hits when their matter was filed last week and has not
    reached the portal — is the default rather than the exception.
    """

    KNOWN_CNR = "MHAU01-001234-2026"

    def by_cnr(self, cnr: str) -> CaseRecord | None:
        if cnr.strip().upper() != self.KNOWN_CNR:
            return None
        return CaseRecord(
            cnr=self.KNOWN_CNR,
            case_type="Writ Petition",
            case_number="12950",
            case_year="2026",
            filing_date=date(2026, 10, 6),
            petitioner="Bharat Dalit Sevak Sangh",
            respondent="State of Maharashtra & 3 ors.",
            court="Bombay High Court",
            bench="Aurangabad",
            district="Aurangabad",
            stage="Pre-admission",
            side="civil",
            act="Constitution of India, Art. 226",
            judge="Justice S. Deshpande",
            hearings=[
                HearingRecord("h-2026-12-11", date(2026, 12, 11), "For admission",
                              "Justice S. Deshpande", "Listed"),
                HearingRecord("h-2026-11-14", date(2026, 11, 14), "For admission",
                              "Justice S. Deshpande", "Adjourned"),
            ],
            orders=[
                OrderRecord("o-2026-11-14", date(2026, 11, 14), "Interim order",
                            "https://example.invalid/orders/2026-11-14.pdf"),
                OrderRecord("o-2026-10-02", date(2026, 10, 2), "Daily order",
                            "https://example.invalid/orders/2026-10-02.pdf"),
            ],
        )


class AggregatorLookup:
    """HTTP provider for a commercial eCourts aggregator.

    The request is made with a hard timeout: this runs inside a user's
    request, and an aggregator that hangs must become a fast, clear error
    rather than a held worker thread.

    `_to_record` maps the vendor's JSON. It is written against a plausible
    generic shape and **must be rewritten against the chosen vendor's
    actual response** — see gap 36. That is the only part of this file a
    vendor decision changes.
    """

    def __init__(self, base_url: str, api_key: str, timeout: float = 8.0):
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout

    def by_cnr(self, cnr: str) -> CaseRecord | None:
        import httpx

        try:
            resp = httpx.get(
                f"{self._base_url}/case",
                params={"cnr": cnr},
                headers={"Authorization": f"Bearer {self._api_key}"},
                timeout=self._timeout,
            )
        except httpx.HTTPError as exc:
            # Never surface the vendor's message: it can carry the URL and
            # the key. The lawyer gets "try again or enter it yourself".
            logger.warning("aggregator_unreachable type=%s", type(exc).__name__)
            raise LookupUnavailable from exc

        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            logger.warning("aggregator_error status=%s", resp.status_code)
            raise LookupUnavailable

        try:
            return self._to_record(cnr, resp.json())
        except Exception as exc:
            logger.exception("aggregator_response_unparseable")
            raise LookupUnavailable from exc

    @staticmethod
    def _to_record(cnr: str, payload: dict[str, Any]) -> CaseRecord:
        # PROVISIONAL mapping — rewrite for the chosen vendor.
        hearings = [
            HearingRecord(
                external_id=_clean(h.get("id"), 120) or f"h-{_as_date(h.get('date'))}",
                hearing_date=_as_date(h.get("date")),
                purpose=_clean(h.get("purpose")),
                judge=_clean(h.get("judge")),
                status=_clean(h.get("status")),
            )
            for h in (payload.get("hearings") or [])[:MAX_HEARINGS]
            if _as_date(h.get("date"))
        ]
        orders = [
            OrderRecord(
                external_id=_clean(o.get("id"), 120) or f"o-{_as_date(o.get('date'))}",
                order_date=_as_date(o.get("date")),
                title=_clean(o.get("title")),
                source_pdf_url=_clean(o.get("pdf_url"), 2000),
            )
            for o in (payload.get("orders") or [])[:MAX_ORDERS]
            if _as_date(o.get("date"))
        ]
        side = (_clean(payload.get("side")) or "").lower()
        return CaseRecord(
            cnr=cnr.strip().upper(),
            case_type=_clean(payload.get("case_type")),
            case_number=_clean(payload.get("case_number"), 40),
            case_year=_clean(payload.get("case_year"), 8),
            filing_date=_as_date(payload.get("filing_date")),
            petitioner=_clean(payload.get("petitioner")),
            respondent=_clean(payload.get("respondent")),
            court=_clean(payload.get("court")),
            bench=_clean(payload.get("bench")),
            district=_clean(payload.get("district")),
            stage=_clean(payload.get("stage")),
            side=side if side in {"civil", "criminal"} else None,
            act=_clean(payload.get("act")),
            judge=_clean(payload.get("judge")),
            hearings=hearings,
            orders=orders,
        )


def get_case_lookup() -> CaseLookup:
    """The fixture provider until an aggregator is configured."""
    if settings.aggregator_base_url and settings.aggregator_api_key:
        return AggregatorLookup(
            settings.aggregator_base_url,
            settings.aggregator_api_key,
            settings.aggregator_timeout_seconds,
        )
    return FixtureLookup()
