"""Domain exceptions.

Services raise these; one handler in main.py turns them into HTTP. Nothing
in app/services/ imports fastapi, so business rules stay testable without a
request and reusable from the job worker.

`message` is client-visible and must never carry privileged data — no row
values, no driver output, no indication of whether an account exists.
"""


class DomainError(Exception):
    status_code = 500
    message = "Internal error"

    def __init__(self, message: str | None = None):
        if message is not None:
            self.message = message
        super().__init__(self.message)


class NotAuthenticated(DomainError):
    status_code = 401
    message = "Not authenticated"


class InvalidCredentials(DomainError):
    status_code = 401
    # Deliberately identical for a wrong password and an unknown address,
    # so the endpoint cannot be used to enumerate who has an account.
    message = "Incorrect email or password"


class TooManyAttempts(DomainError):
    status_code = 429
    message = "Too many attempts. Try again later."


class PasswordTooLong(DomainError):
    status_code = 422
    # bcrypt ignores everything past byte 72, so a longer password would be
    # silently truncated. Reject rather than quietly weaken it.
    message = "Password must be at most 72 bytes"


class WeakPassword(DomainError):
    status_code = 422
    message = "Password does not meet requirements"


class EmailAlreadyRegistered(DomainError):
    status_code = 409
    # Email is unique portal-wide, so this also fires when the address is
    # registered at a DIFFERENT firm. The message must not distinguish the
    # two — doing so would reveal which firms use the product.
    message = "That email address cannot be registered"


class ImportDisabled(DomainError):
    # 404 rather than 503: with no aggregator configured the feature does
    # not exist for this deployment, it is not temporarily down.
    status_code = 404
    message = "Importing from eCourts is not available"


class CaseNotFound(DomainError):
    status_code = 404
    # NOT an error in the usual sense. A matter filed days ago has not
    # reached the portal yet; the lawyer enters it by hand instead, and the
    # message says so rather than implying they got something wrong.
    message = (
        "No case matched that number. Freshly filed matters take a few days "
        "to appear on eCourts — you can enter the brief yourself and add the "
        "CNR later."
    )


class LookupUnavailable(DomainError):
    status_code = 503
    # The aggregator is down or slow. Import is optional, so this must never
    # look like the product is broken.
    message = (
        "Could not reach eCourts just now. Try again, or enter the brief "
        "yourself — nothing else is affected."
    )


class MatterAlreadyImported(DomainError):
    status_code = 409
    message = "That case is already a brief here"

    def __init__(self, matter_id=None):
        self.matter_id = matter_id
        super().__init__()


class NotPermitted(DomainError):
    status_code = 403
    # Distinct from the 404 we give for another tenant's row. That hides
    # existence; this one admits the brief is yours and says the action is
    # not. Conflating them would mislead the user about their own data.
    message = "Only an administrator can do that"


class NotFound(DomainError):
    status_code = 404
    message = "Not found"


class MatterNotFound(NotFound):
    # Also raised for another tenant's matter. A 403 would confirm the row
    # exists, turning the endpoint into an oracle for other firms' briefs.
    message = "Matter not found"


class DocumentNotFound(NotFound):
    # Covers another tenant's document, a soft-deleted one, and one that
    # never existed. Indistinguishable from outside, on purpose.
    message = "Document not found"


class DuplicateMatterNumber(DomainError):
    status_code = 409

    def __init__(self, matter_number: str):
        super().__init__(f"Brief No. {matter_number!r} is already in use")


class RequestTooLarge(DomainError):
    status_code = 413
    message = "Request body too large"


class InvitationNotUsable(DomainError):
    status_code = 410  # Gone: it existed, or looked like it did, and is over.

    # Unlike a 404 on another firm's brief, saying why is right here. The
    # only person who can reach this holds the link, so "already used" and
    # "expired" tell them nothing they could not infer — and telling them
    # is the difference between asking for a new invitation and giving up.
    def __init__(self, reason: str = "This invitation is no longer valid"):
        super().__init__(reason)


class AlreadyInFirm(DomainError):
    status_code = 409
    message = "That address is already on this firm"
