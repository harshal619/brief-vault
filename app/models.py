"""SQLModel definitions — the source of truth for tables, columns and keys.

Mirrors schema.sql, which stays as the readable reference. What is NOT here,
because Alembic cannot generate it, lives hand-written in the initial
migration: RLS policies, FORCE, auth_lookup_user(), extensions, and the
GIN/trigram/partial indexes.

Every tenant-scoped table carries UNIQUE (tenant_id, id) and every foreign
key between them is composite on (tenant_id, parent_id). FK checks ignore
RLS, so a single-column FK would let a bug link rows across tenants.
"""

from datetime import date, datetime
from enum import Enum
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlmodel import Field, SQLModel

# --------------------------------------------------------------------------
# Enums
# --------------------------------------------------------------------------


class UserRole(str, Enum):
    admin = "admin"
    attorney = "attorney"
    staff = "staff"


class MatterType(str, Enum):
    litigation = "litigation"
    non_litigation = "non_litigation"


class MatterStatus(str, Enum):
    open = "open"
    on_hold = "on_hold"
    closed = "closed"


class FieldType(str, Enum):
    text = "text"
    textarea = "textarea"
    number = "number"
    date = "date"
    select = "select"


class ExtractionStatus(str, Enum):
    pending = "pending"
    indexed = "indexed"
    not_searchable_scanned = "not_searchable_scanned"
    failed = "failed"


class AuditAction(str, Enum):
    view = "view"
    create = "create"
    update = "update"
    delete = "delete"
    download = "download"


class JobStatus(str, Enum):
    pending = "pending"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class PartyRole(str, Enum):
    petitioner = "petitioner"
    respondent = "respondent"


class MatterSide(str, Enum):
    civil = "civil"
    criminal = "criminal"


def _enum(py_enum: type[Enum], name: str, **kw: Any) -> Column:
    return Column(
        SAEnum(py_enum, name=name, values_callable=lambda e: [m.value for m in e]),
        **kw,
    )


def _pk() -> Any:
    return Field(
        default_factory=uuid4,
        sa_column=Column(
            PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
        ),
    )


def _created() -> Any:
    return Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()")),
    )


def _updated() -> Any:
    """An updated_at that actually updates.

    `onupdate` covers writes through the ORM. A BEFORE UPDATE trigger
    (see the updated_at migration) covers the job worker and raw SQL,
    which bypass SQLAlchemy entirely. Both are needed — without the
    trigger, updated_at silently equals created_at forever.
    """
    return Field(
        default=None,
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=text("now()"),
            onupdate=func.now(),
        ),
    )


# --------------------------------------------------------------------------
# Tenants & users
# --------------------------------------------------------------------------


class Tenant(SQLModel, table=True):
    __tablename__ = "tenants"

    id: UUID = _pk()
    name: str = Field(sa_column=Column(Text, nullable=False))
    created_at: Optional[datetime] = _created()


class User(SQLModel, table=True):
    __tablename__ = "users"
    __table_args__ = (
        # Portal-wide, NOT per tenant: login resolves the tenant from the
        # email alone, because no tenant is known before authentication.
        UniqueConstraint("email", name="users_email_key"),
        UniqueConstraint("tenant_id", "id", name="users_tenant_id_id_key"),
    )

    id: UUID = _pk()
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    )
    email: str = Field(sa_column=Column(CITEXT, nullable=False))
    hashed_password: str = Field(sa_column=Column(Text, nullable=False))
    full_name: str = Field(sa_column=Column(Text, nullable=False))
    role: UserRole = Field(
        default=UserRole.attorney,
        sa_column=_enum(UserRole, "user_role", nullable=False, server_default="attorney"),
    )
    is_active: bool = Field(
        default=True, sa_column=Column(Boolean, nullable=False, server_default=text("true"))
    )
    created_at: Optional[datetime] = _created()


# --------------------------------------------------------------------------
# Matters
#
# There is no client entity. A brief is top level — identified by its own
# number and title, and for litigation by the parties in litigation_details.
# Removed 7 Dec 2026; see architecture-decisions.md for what that costs.
# --------------------------------------------------------------------------


class Matter(SQLModel, table=True):
    __tablename__ = "matters"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="matters_tenant_id_id_key"),
        ForeignKeyConstraint(
            ["tenant_id", "assigned_advocate_id"], ["users.tenant_id", "users.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "related_matter_id"], ["matters.tenant_id", "matters.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "converted_from_matter_id"], ["matters.tenant_id", "matters.id"]
        ),
    )

    id: UUID = _pk()
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    )
    matter_type: MatterType = Field(
        default=MatterType.non_litigation,
        sa_column=_enum(
            MatterType, "matter_type_enum", nullable=False, server_default="non_litigation"
        ),
    )
    # "Brief No." — typed in by the user, opaque and non-sequential.
    # Never derive "the next one"; a duplicate is a validation error.
    matter_number: str = Field(sa_column=Column(Text, nullable=False))
    short_title: str = Field(sa_column=Column(Text, nullable=False))
    status: MatterStatus = Field(
        default=MatterStatus.open,
        sa_column=_enum(MatterStatus, "matter_status_enum", nullable=False, server_default="open"),
    )
    assigned_advocate_id: Optional[UUID] = Field(
        default=None, sa_column=Column(PGUUID(as_uuid=True))
    )
    related_matter_id: Optional[UUID] = Field(default=None, sa_column=Column(PGUUID(as_uuid=True)))
    converted_from_matter_id: Optional[UUID] = Field(
        default=None, sa_column=Column(PGUUID(as_uuid=True))
    )
    cnr: Optional[str] = Field(default=None, sa_column=Column(Text))
    opened_date: Optional[date] = Field(
        default=None,
        sa_column=Column(Date, nullable=False, server_default=text("CURRENT_DATE")),
    )
    closed_date: Optional[date] = Field(default=None, sa_column=Column(Date))
    custom_fields: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    created_at: Optional[datetime] = _created()
    updated_at: Optional[datetime] = _updated()


class MatterAdvocate(SQLModel, table=True):
    __tablename__ = "matter_advocates"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "matter_id"], ["matters.tenant_id", "matters.id"]),
        ForeignKeyConstraint(["tenant_id", "user_id"], ["users.tenant_id", "users.id"]),
    )

    matter_id: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), primary_key=True))
    user_id: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), primary_key=True))
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False, index=True)
    )


class LitigationDetail(SQLModel, table=True):
    """1:1 extension of matters, populated only for litigation matters."""

    __tablename__ = "litigation_details"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "matter_id"], ["matters.tenant_id", "matters.id"]),
    )

    matter_id: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), primary_key=True))
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False, index=True)
    )
    hc_type: Optional[str] = Field(default=None, sa_column=Column(Text))
    hc_no: Optional[str] = Field(default=None, sa_column=Column(Text))
    hc_year: Optional[str] = Field(default=None, sa_column=Column(Text))
    stamp_no: Optional[str] = Field(default=None, sa_column=Column(Text))
    stamp_year: Optional[str] = Field(default=None, sa_column=Column(Text))
    sc_type: Optional[str] = Field(default=None, sa_column=Column(Text))
    sc_no: Optional[str] = Field(default=None, sa_column=Column(Text))
    diary_no: Optional[str] = Field(default=None, sa_column=Column(Text))
    matter_year: Optional[str] = Field(default=None, sa_column=Column(Text))
    party_role: Optional[PartyRole] = Field(
        default=None, sa_column=_enum(PartyRole, "party_role_enum")
    )
    advocate_on_record: Optional[str] = Field(default=None, sa_column=Column(Text))
    is_counsel_matter: Optional[bool] = Field(default=None, sa_column=Column(Boolean))
    counsel_details: Optional[str] = Field(default=None, sa_column=Column(Text))
    website_status: Optional[str] = Field(default=None, sa_column=Column(Text))
    website_status_as_on: Optional[date] = Field(default=None, sa_column=Column(Date))
    registered_mobile: Optional[str] = Field(default=None, sa_column=Column(Text))
    district: Optional[str] = Field(default=None, sa_column=Column(Text))
    petitioner: Optional[str] = Field(default=None, sa_column=Column(Text))
    respondent: Optional[str] = Field(default=None, sa_column=Column(Text))
    respondent_count: Optional[int] = Field(default=None, sa_column=Column(Integer))
    opposing_advocates: Optional[str] = Field(default=None, sa_column=Column(Text))
    brief_note_status: Optional[str] = Field(default=None, sa_column=Column(Text))
    territorial_bench: Optional[str] = Field(default=None, sa_column=Column(Text))
    side: Optional[MatterSide] = Field(default=None, sa_column=_enum(MatterSide, "matter_side_enum"))
    # "the physical brief has been scanned in" — unrelated to
    # document_versions.extraction_status = 'not_searchable_scanned'.
    is_scanned: Optional[bool] = Field(default=None, sa_column=Column(Boolean))
    act: Optional[str] = Field(default=None, sa_column=Column(Text))
    instructing_advocate: Optional[str] = Field(default=None, sa_column=Column(Text))
    noc_status: Optional[str] = Field(default=None, sa_column=Column(Text))
    brief_return_ack: Optional[str] = Field(default=None, sa_column=Column(Text))
    case_link: Optional[str] = Field(default=None, sa_column=Column(Text))


class FieldDefinition(SQLModel, table=True):
    __tablename__ = "field_definitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "matter_type", "field_name", name="field_definitions_key"),
    )

    id: UUID = _pk()
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    )
    matter_type: MatterType = Field(
        sa_column=_enum(MatterType, "matter_type_enum", nullable=False)
    )
    field_name: str = Field(sa_column=Column(Text, nullable=False))
    field_type: FieldType = Field(sa_column=_enum(FieldType, "field_type_enum", nullable=False))
    allowed_values: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    is_required: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default=text("false"))
    )
    sort_order: int = Field(
        default=0, sa_column=Column(Integer, nullable=False, server_default=text("0"))
    )


# --------------------------------------------------------------------------
# Documents & versions
# --------------------------------------------------------------------------


class Document(SQLModel, table=True):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="documents_tenant_id_id_key"),
        ForeignKeyConstraint(["tenant_id", "matter_id"], ["matters.tenant_id", "matters.id"]),
        ForeignKeyConstraint(["tenant_id", "created_by"], ["users.tenant_id", "users.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "current_version_id"],
            ["document_versions.tenant_id", "document_versions.id"],
            name="fk_documents_current_version",
            use_alter=True,
        ),
    )

    id: UUID = _pk()
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    )
    matter_id: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), nullable=False))
    # Plain category tag, not a foreign key. See app.constants.DEFAULT_SECTIONS.
    section_name: str = Field(sa_column=Column(Text, nullable=False))
    file_name: str = Field(sa_column=Column(Text, nullable=False))
    current_version_id: Optional[UUID] = Field(
        default=None, sa_column=Column(PGUUID(as_uuid=True))
    )
    created_by: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), nullable=False))
    is_deleted: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default=text("false"))
    )
    deleted_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    created_at: Optional[datetime] = _created()
    updated_at: Optional[datetime] = _updated()


class DocumentVersion(SQLModel, table=True):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_number", name="document_versions_doc_ver_key"),
        UniqueConstraint("tenant_id", "id", name="document_versions_tenant_id_id_key"),
        ForeignKeyConstraint(
            ["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "uploaded_by"], ["users.tenant_id", "users.id"]),
    )

    id: UUID = _pk()
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    )
    document_id: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), nullable=False))
    # Assigned as max+1 under a row lock on the parent document — see
    # app.services.documents.next_version_number.
    version_number: int = Field(sa_column=Column(Integer, nullable=False))
    storage_key: str = Field(sa_column=Column(Text, nullable=False))
    mime_type: str = Field(sa_column=Column(Text, nullable=False))
    size_bytes: int = Field(sa_column=Column(BigInteger, nullable=False))
    checksum: Optional[str] = Field(default=None, sa_column=Column(Text))
    extraction_status: ExtractionStatus = Field(
        default=ExtractionStatus.pending,
        sa_column=_enum(
            ExtractionStatus, "extraction_status_enum", nullable=False, server_default="pending"
        ),
    )
    extracted_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    # Capped at 600k chars: a tsvector cannot exceed 1MB and this is STORED,
    # so an oversized value would fail the whole upload.
    search_vector: Optional[Any] = Field(
        default=None,
        sa_column=Column(
            TSVECTOR,
            Computed(
                "to_tsvector('english', left(coalesce(extracted_text, ''), 600000))",
                persisted=True,
            ),
        ),
    )
    uploaded_by: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), nullable=False))
    uploaded_at: Optional[datetime] = _created()


# --------------------------------------------------------------------------
# Litigation case tracking (populated by the aggregator sync job)
# --------------------------------------------------------------------------


class CaseHearing(SQLModel, table=True):
    __tablename__ = "case_hearings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "matter_id", "external_id", name="uq_case_hearings_external"),
        ForeignKeyConstraint(["tenant_id", "matter_id"], ["matters.tenant_id", "matters.id"]),
    )

    id: UUID = _pk()
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    )
    matter_id: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), nullable=False))
    # Aggregator's id, or a deterministic hash the job computes. Without it
    # every poll re-inserts the previous poll's rows.
    external_id: str = Field(sa_column=Column(Text, nullable=False))
    hearing_date: date = Field(sa_column=Column(Date, nullable=False))
    purpose: Optional[str] = Field(default=None, sa_column=Column(Text))
    judge: Optional[str] = Field(default=None, sa_column=Column(Text))
    status: Optional[str] = Field(default=None, sa_column=Column(Text))
    synced_at: Optional[datetime] = _created()


class CaseOrder(SQLModel, table=True):
    __tablename__ = "case_orders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "matter_id", "external_id", name="uq_case_orders_external"),
        ForeignKeyConstraint(["tenant_id", "matter_id"], ["matters.tenant_id", "matters.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "stored_document_id"], ["documents.tenant_id", "documents.id"]
        ),
    )

    id: UUID = _pk()
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    )
    matter_id: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), nullable=False))
    external_id: str = Field(sa_column=Column(Text, nullable=False))
    order_date: date = Field(sa_column=Column(Date, nullable=False))
    title: Optional[str] = Field(default=None, sa_column=Column(Text))
    source_pdf_url: Optional[str] = Field(default=None, sa_column=Column(Text))
    stored_document_id: Optional[UUID] = Field(
        default=None, sa_column=Column(PGUUID(as_uuid=True))
    )
    synced_at: Optional[datetime] = _created()


# --------------------------------------------------------------------------
# Audit log & jobs
# --------------------------------------------------------------------------


class AuditLog(SQLModel, table=True):
    """Append-only. The app may insert and read; never update or delete."""

    __tablename__ = "audit_log"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "user_id"], ["users.tenant_id", "users.id"]),
    )

    id: UUID = _pk()
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    )
    user_id: Optional[UUID] = Field(default=None, sa_column=Column(PGUUID(as_uuid=True)))
    action: AuditAction = Field(sa_column=_enum(AuditAction, "audit_action_enum", nullable=False))
    entity_type: str = Field(sa_column=Column(Text, nullable=False))
    entity_id: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), nullable=False))
    meta: dict = Field(
        default_factory=dict,
        sa_column=Column("metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    created_at: Optional[datetime] = _created()


class Job(SQLModel, table=True):
    """Polled queue. Deliberately has no RLS — the worker runs outside
    per-request tenant context. Claim rows with FOR UPDATE SKIP LOCKED."""

    __tablename__ = "jobs"

    id: UUID = _pk()
    tenant_id: Optional[UUID] = Field(
        default=None,
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id")),
    )
    job_type: str = Field(sa_column=Column(Text, nullable=False))
    payload: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    status: JobStatus = Field(
        default=JobStatus.pending,
        sa_column=_enum(JobStatus, "job_status_enum", nullable=False, server_default="pending"),
    )
    attempts: int = Field(
        default=0, sa_column=Column(Integer, nullable=False, server_default=text("0"))
    )
    max_attempts: int = Field(
        default=5, sa_column=Column(Integer, nullable=False, server_default=text("5"))
    )
    locked_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    run_after: Optional[datetime] = _created()
    created_at: Optional[datetime] = _created()
    updated_at: Optional[datetime] = _updated()


class LoginAttempt(SQLModel, table=True):
    """Throttling record for the login endpoint.

    Deliberately NOT tenant-scoped and has no RLS: login happens before any
    tenant is known, so there is no context to scope it by.

    Postgres-backed rather than in-memory because the counter has to hold
    across app instances and restarts — and we have no Redis by design.
    It doubles as the failed-login trail, which a legal product wants
    regardless.
    """

    __tablename__ = "login_attempts"

    id: UUID = _pk()
    email: str = Field(sa_column=Column(CITEXT, nullable=False))
    client_ip: Optional[str] = Field(default=None, sa_column=Column(Text))
    succeeded: bool = Field(sa_column=Column(Boolean, nullable=False))
    attempted_at: Optional[datetime] = _created()


class Invitation(SQLModel, table=True):
    """An offer to join a firm, redeemable once.

    Tenant-scoped with RLS like everything else, which raises the obvious
    question: the person accepting is not signed in, so how is the row ever
    read? The answer is the same ordering trick registration uses — no
    second SECURITY DEFINER function. The invite link carries a JWT *we*
    signed, holding the tenant id and this row's id. Verifying the
    signature yields a trustworthy tenant id, the transaction adopts it
    with set_config, and reading this row is then an ordinary scoped read
    the policy approves on its own terms.

    That is why there is no token column here. The token is a signed
    claim, not a stored secret; this row holds only its *state* — expired,
    revoked, or already used — which is what makes a leaked link
    revocable rather than permanent.
    """

    __tablename__ = "invitations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="invitations_tenant_id_id_key"),
        ForeignKeyConstraint(
            ["tenant_id", "invited_by"],
            ["users.tenant_id", "users.id"],
            name="fk_invitations_invited_by",
        ),
    )

    id: UUID = _pk()
    tenant_id: UUID = Field(
        sa_column=Column(PGUUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    )
    email: str = Field(sa_column=Column(CITEXT, nullable=False))
    role: UserRole = Field(
        default=UserRole.attorney,
        sa_column=_enum(UserRole, "user_role", nullable=False, server_default="attorney"),
    )
    invited_by: UUID = Field(sa_column=Column(PGUUID(as_uuid=True), nullable=False))
    # Belt and braces with the JWT's own exp. The token could in principle
    # be minted with a longer life by a future bug; this column is the
    # database's own say in how long an invitation lives.
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    accepted_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    revoked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    created_at: Optional[datetime] = _created()
